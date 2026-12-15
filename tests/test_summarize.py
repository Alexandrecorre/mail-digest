import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from digest import summarize as s
from digest.mail import Mail

TZ = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)


def cfg(claude_bin="claude"):
    return SimpleNamespace(claude_bin=claude_bin, claude_model="sonnet", claude_timeout=30,
                           claude_oauth_token="tok-claude", voice_max_chars=4000,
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
        self.assertIn(f"[VOCAL-{nonce}]", prompt)
        self.assertIn(f"<<<FIN MAIL-{nonce} n°2>>>", prompt)
        self.assertIn("(sans objet)", prompt)
        self.assertIn("Pièces jointes : a.pdf", prompt)
        self.assertIn("3 mail(s) plus ancien(s)", prompt)
        self.assertIn("13/12 19:30", prompt)  # converti en heure de Paris

    def test_command_disables_every_tool(self):
        cmd = s.claude_command(cfg())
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


class BriefingTest(unittest.TestCase):
    def parse(self, text):
        return s.parse_briefing(text, "n0", 4000)

    def test_two_parts(self):
        b = self.parse("[VOCAL-n0]\nBonjour **vous**.\n[ECRIT-n0]\n🔴 **À faire**\n• x")
        self.assertEqual(b.voice, "Bonjour vous.")
        self.assertEqual(b.recap, "🔴 **À faire**\n• x")

    def test_none_markers(self):
        self.assertEqual(self.parse("[VOCAL-n0]\nAUCUN\n[ECRIT-n0]\nAucun."), ("", ""))

    def test_bad_format_is_rejected(self):
        for text in ("Bonjour.", "[VOCAL-n0]\nBonjour", "[VOCAL-zz]\na\n[ECRIT-zz]\nb",
                     "[VOCAL-n0]\n[ECRIT-n0]\nb", "[VOCAL-n0]a[ECRIT-n0]b[ECRIT-n0]c"):
            with self.assertRaises(s.SummaryError):
                self.parse(text)


class FakeClaudeTest(unittest.TestCase):
    """Remplace le binaire claude par un script qui renvoie ce qu'il a recu."""

    def test_round_trip_with_fake_binary(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "claude"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, re, sys\n"
                "prompt = sys.stdin.read()\n"
                "n = re.search(r'\\[VOCAL-(\\w+)\\]', prompt).group(1)\n"
                "print(json.dumps({'subtype': 'success', 'is_error': False, 'num_turns': 1,\n"
                "  'permission_denials': [], 'credential_expires_at': '2027-12-01T00:00:00Z',\n"
                "  'modelUsage': {'claude-sonnet-x': {}},\n"
                "  'result': '[VOCAL-' + n + ']\\n## Briefing\\n**' + str(len(os.environ)) + '** ' + os.getcwd() + ' '\n"
                "            + ('MAIL' if 'Contenu secret' in prompt else 'VIDE')\n"
                "            + '\\n[ECRIT-' + n + ']\\nAUCUN'}))\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            briefing, meta = s.summarize(cfg(str(fake)), [mail("Contenu secret")], 0, NOW, TZ)
        text = briefing.voice
        self.assertEqual(briefing.recap, "")
        self.assertTrue(text.startswith("Briefing\n"))  # Markdown retire
        self.assertIn("MAIL", text)                      # prompt bien transmis par stdin
        self.assertIn("claude-cwd-", text)               # repertoire de travail vide dedie
        self.assertEqual(meta["model"], "claude-sonnet-x")
        self.assertEqual(meta["credential_expires_at"], "2027-12-01T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
