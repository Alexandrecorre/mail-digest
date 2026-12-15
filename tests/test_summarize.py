import json
import os
import re
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from digest import summarize as s
from digest.mail import Mail
from digest.tellme import Card

TZ = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)


def cfg(claude_bin="claude"):
    return SimpleNamespace(claude_bin=claude_bin, claude_model="sonnet", claude_timeout=30,
                           claude_oauth_token="tok-claude", voice_max_chars=4000, profile="un testeur",
                           score_threshold=6.0, score_weights=(40.0, 35.0, 25.0),
                           timezone="Europe/Paris")


def mail(body="Contenu", **kw):
    base = dict(uid=1, sender="Paul <p@example.com>", to="moi", subject="Sujet",
                date=datetime(2026, 12, 13, 18, 30, tzinfo=timezone.utc), body=body)
    base.update(kw)
    return Mail(**base)


class PromptTest(unittest.TestCase):
    def test_french_date(self):
        self.assertEqual(s.french_date(NOW), "lundi 14 décembre")

    def test_prompt_wraps_mails_with_unforgeable_markers(self):
        prompt = s.build_prompt([mail(), mail(subject="", attachments=["a.pdf"])], 3, NOW, TZ, "abc123")
        nonce = "abc123"
        self.assertIn(f"<<<MAIL-{nonce} n°1>>>", prompt)
        self.assertIn(f"[SUJETS-{nonce}]", prompt)
        self.assertIn(f"<<<FIN MAIL-{nonce} n°2>>>", prompt)
        self.assertIn("(sans objet)", prompt)
        self.assertIn("Pièces jointes : a.pdf", prompt)
        self.assertIn("3 mail(s) plus ancien(s)", prompt)
        self.assertIn("13/12 19:30", prompt)  # converti en heure de Paris

    def test_command_disables_every_tool(self):
        cmd = s.claude_command(cfg(), "consignes")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(json.loads(cmd[cmd.index("--mcp-config") + 1]), {"mcpServers": {}})
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("--disable-slash-commands", cmd)
        self.assertNotIn("--dangerously-skip-permissions", cmd)

    def test_env_contains_only_claude_token(self):
        os.environ["SOME_SECRET"] = "x"
        try:
            env = s.claude_env(cfg(), "/tmp/h")
        finally:
            del os.environ["SOME_SECRET"]
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "tok-claude")
        self.assertNotIn("SOME_SECRET", env)
        self.assertEqual(set(env) - {"PATH", "HOME", "TZ", "LANG", "CLAUDE_CODE_OAUTH_TOKEN",
                                     "DISABLE_AUTOUPDATER", "DISABLE_TELEMETRY",
                                     "DISABLE_ERROR_REPORTING",
                                     "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"}, set())


class ResultTest(unittest.TestCase):
    ok = {"subtype": "success", "is_error": False, "num_turns": 1,
          "permission_denials": [], "result": "Bonjour."}

    def test_ok(self):
        self.assertEqual(s.check_result(dict(self.ok)), "Bonjour.")

    def test_rejects_tool_attempts(self):
        with self.assertRaises(s.SummaryError):
            s.check_result({**self.ok, "num_turns": 2})
        with self.assertRaises(s.SummaryError):
            s.check_result({**self.ok, "permission_denials": [{"tool_name": "Bash"}]})

    def test_rejects_errors_and_empty(self):
        with self.assertRaises(s.SummaryError):
            s.check_result({**self.ok, "is_error": True, "api_error_status": 401})
        with self.assertRaises(s.SummaryError):
            s.check_result({**self.ok, "result": "  "})


def topic(titre="Sujet", p=8, i=8, pos=8, **kw):
    return {"titre": titre, "theme": "tech", "sources": ["N"], "faits": "Des faits.",
            "pertinence": p, "interet": i, "positivite": pos, **kw}


class AnalysisTest(unittest.TestCase):
    def parse(self, text):
        return s.parse_analysis(text, "n0", cfg())

    def test_score_is_weighted_and_sorted(self):
        raw = json.dumps([topic("bas", 2, 2, 2), topic("haut", 10, 8, 4)])
        topics, recap = self.parse(f"[SUJETS-n0]\n```json\n{raw}\n```\n[ECRIT-n0]\n• **X** : y")
        self.assertEqual([(t.title, t.score) for t in topics], [("haut", 7.8), ("bas", 2.0)])
        self.assertEqual(recap, "• **X** : y")

    def test_nothing(self):
        self.assertEqual(self.parse("[SUJETS-n0]\n[]\n[ECRIT-n0]\nAucun."), ([], ""))

    def test_recap_sections_are_always_in_order(self):
        out = s.order_recap("🟠 **Alertes**\n• a\n• b\n\n🔵 **Pour info**\n• c\n\n🔴 **À faire**\n• d")
        self.assertEqual(out, "🔴 **À faire**\n• d\n\n🟠 **Alertes**\n• a\n• b\n\n🔵 **Pour info**\n• c")
        self.assertEqual(s.order_recap("• sans rubrique"), "• sans rubrique")
        self.assertEqual(s.order_recap(""), "")

    def test_bad_format_is_rejected(self):
        bad = json.dumps([topic(p=11)])
        for text in ("Bonjour.", "[SUJETS-n0]\n[]", "[SUJETS-zz]\n[]\n[ECRIT-zz]\nb",
                     "[SUJETS-n0]\npas du json\n[ECRIT-n0]\nb", "[SUJETS-n0]\n[]\n[ECRIT-n0]\n",
                     "[SUJETS-n0]\n[{}]\n[ECRIT-n0]\nb", f"[SUJETS-n0]\n{bad}\n[ECRIT-n0]\nb",
                     "[SUJETS-n0][][ECRIT-n0]b[ECRIT-n0]c"):
            with self.assertRaises(s.SummaryError):
                self.parse(text)


class SummarizeTest(unittest.TestCase):
    def run_with(self, topics, mails=None, card=None):
        prompts = []

        def fake(_cfg, system, prompt):
            prompts.append(prompt)
            m = re.search(r"\[SUJETS-(\w+)\]", prompt)
            text = (f"[SUJETS-{m[1]}]\n{json.dumps(topics)}\n[ECRIT-{m[1]}]\n• reste" if m
                    else "**Bonjour**, voici.")
            return {**ResultTest.ok, "result": text, "modelUsage": {"m": {}}}

        with mock.patch.object(s, "run_claude", fake):
            briefing, meta = s.summarize(cfg(), [mail()] if mails is None else mails, 0, NOW, TZ, card)
        return briefing, meta, prompts

    def test_only_topics_above_threshold_reach_the_voice(self):
        b, meta, prompts = self.run_with([topic("Garde"), topic("Ecarte", 3, 3, 3)])
        self.assertEqual(b.voice, "Bonjour, voici.")
        self.assertEqual(([t.title for t in b.kept], [t.title for t in b.dropped]),
                         (["Garde"], ["Ecarte"]))
        self.assertIn("Garde", prompts[1])
        self.assertNotIn("Ecarte", prompts[1])
        self.assertEqual((meta["topics"], meta["topics_kept"]), (2, 1))

    def test_no_topic_kept_means_no_voice_and_no_second_call(self):
        b, _, prompts = self.run_with([topic(p=1, i=1, pos=1)])
        self.assertEqual((b.voice, b.recap, len(prompts)), ("", "• reste", 1))


    def test_card_alone_gives_a_voice(self):
        card = Card("Ville du Monde", "Boston", ["États-Unis"], "Une ville.")
        b, _, prompts = self.run_with([topic(p=1, i=1, pos=1)], card=card)
        self.assertEqual((b.voice, len(prompts)), ("Bonjour, voici.", 2))
        self.assertIn("Boston", prompts[1])
        self.assertNotIn("actualite", prompts[1])
        b, meta, prompts = self.run_with([], mails=[], card=card)  # aucun mail : un seul appel
        self.assertEqual((b.voice, len(prompts), meta["topics"]), ("Bonjour, voici.", 1, 0))


class FakeClaudeTest(unittest.TestCase):
    """Remplace le binaire claude par un script qui renvoie ce qu'il a recu."""

    def test_round_trip_with_fake_binary(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "claude"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "print(json.dumps({'result': [sys.stdin.read(), os.getcwd(), len(os.environ),\n"
                "  sys.argv[sys.argv.index('--system-prompt') + 1]]}))\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            prompt, cwd, _, system = s.run_claude(cfg(str(fake)), "consignes", "Contenu")["result"]
        self.assertEqual((prompt, system), ("Contenu", "consignes"))
        self.assertIn("claude-cwd-", cwd)   # repertoire de travail vide dedie


if __name__ == "__main__":
    unittest.main()
