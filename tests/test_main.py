import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from digest import __main__ as app
from digest.mail import FetchResult, Mail
from digest.summarize import Briefing, Topic
from digest.tellme import Card


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "secrets").mkdir()
        (root / "state").mkdir()
        for name in ("imap_password", "claude_oauth_token", "google_tts_api_key",
                     "discord_bot_token"):
            (root / "secrets" / name).write_text("s3cret\n")
        self.state = root / "state"
        env = {"SECRETS_DIR": str(root / "secrets"), "STATE_DIR": str(self.state),
               "IMAP_HOST": "imap.example.com", "IMAP_USER": "u", "DISCORD_USER_ID": "123",
               "TZ": "Europe/Paris"}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        self.sent = []
        patches = [
            mock.patch.object(app.discord, "send_message", lambda c, t: self.sent.append(("text", t))),
            mock.patch.object(app.discord, "send_voice", lambda c, a, cap="": self.sent.append(("voice", cap))),
            mock.patch.object(app.tts, "synthesize_all", lambda c, t: [b"ogg1", b"ogg2"]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def fetched(self, n=2):
        mails = [Mail(uid=i, sender="a", to="b", subject="s", date=None, body="x")
                 for i in range(1, n + 1)]
        return FetchResult(mails, 0, 42, n)

    def test_full_run_sends_voice_then_text_and_saves_state(self):
        with mock.patch.object(app, "fetch_new_mails", return_value=self.fetched()), \
             mock.patch.object(app, "summarize", return_value=(Briefing("Actus.", "• Reste"), {"model": "m",
                               "credential_expires_at": None, "duration_ms": 1})):
            self.assertEqual(app.main([]), 0)
        self.assertEqual([k for k, _ in self.sent], ["text", "voice", "voice", "text"])
        self.assertIn("Briefing du", self.sent[0][1])
        self.assertIn("(1/2)", self.sent[1][1])
        self.assertIn("• Reste", self.sent[3][1])
        state = json.loads((self.state / "state.json").read_text())
        self.assertEqual((state["uidvalidity"], state["last_uid"]), (42, 2))
        report = json.loads((self.state / "last_run.json").read_text())
        self.assertEqual(report["status"], 1)
        self.assertEqual(report["mails"], 2)

    def run_with(self, briefing, args=()):
        meta = {"model": "m", "credential_expires_at": None, "duration_ms": 1}
        with mock.patch.object(app, "fetch_new_mails", return_value=self.fetched()) as fetch, \
             mock.patch.object(app, "summarize", return_value=(briefing, meta)):
            self.assertEqual(app.main(list(args)), 0)
        return fetch

    def test_no_newsletter_means_no_voice(self):
        self.run_with(Briefing("", "• Reste"))
        self.assertEqual([k for k, _ in self.sent], ["text"])

    def test_order_is_voice_then_mails_then_scores(self):
        kept = Topic("Manga", "culture", ["N"], "f", 8, 7, 6, 7.2)
        dropped = Topic("Séisme", "monde", ["N"], "f", 1, 4, 0, 1.8)
        self.run_with(Briefing("Actus.", "", [kept], [dropped]))
        self.assertEqual([k for k, _ in self.sent], ["text", "voice", "voice", "text", "text"])
        self.assertIn("Rien à signaler", self.sent[3][1])
        self.assertIn("✅ **7,2** Manga · *N* (P8 I7 +6)", self.sent[4][1])
        self.assertIn("▫️ **1,8** Séisme", self.sent[4][1])

    def test_tellme_card_without_any_mail_still_gives_a_voice(self):
        card = Card("Ville", "Boston", [], "Texte.")
        meta = {"model": "m", "credential_expires_at": None, "duration_ms": 1}
        with mock.patch.object(app, "fetch_new_mails", return_value=FetchResult([], 0, 42, 5)), \
             mock.patch.object(app, "fetch_card", return_value=card), \
             mock.patch.object(app, "summarize", return_value=(Briefing("Boston.", ""), meta)) as summ:
            self.assertEqual(app.main([]), 0)
        self.assertEqual(summ.call_args.args[-1], card)
        self.assertEqual([k for k, _ in self.sent], ["text", "voice", "voice", "text"])
        self.assertIn("Aucun nouveau mail", self.sent[3][1])

    def test_tellme_failure_does_not_block_the_briefing(self):
        with mock.patch.object(app, "fetch_card", side_effect=RuntimeError("HTTP 500")):
            self.run_with(Briefing("Actus.", "• Reste"))
        self.assertEqual([k for k, _ in self.sent], ["text", "voice", "voice", "text"])

    def test_draft_sends_nothing(self):
        fetch = self.run_with(Briefing("Actus.", "• Reste"), ["--draft"])
        self.assertIn("since", fetch.call_args.kwargs)
        self.assertEqual(self.sent, [])
        self.assertFalse((self.state / "state.json").exists())

    def test_preview_sends_but_keeps_state(self):
        (self.state / "state.json").write_text('{"uidvalidity": 42, "last_uid": 1}')
        fetch = self.run_with(Briefing("Actus.", "• Reste"), ["--preview"])
        self.assertEqual(fetch.call_args.args[1], {})           # etat ignore
        self.assertEqual(fetch.call_args.kwargs["since"].hour, 0)
        self.assertTrue(all("ESSAI" in t for _, t in self.sent))
        self.assertEqual(json.loads((self.state / "state.json").read_text())["last_uid"], 1)
        self.assertFalse((self.state / "last_run.json").exists())

    def test_failure_keeps_state_and_notifies(self):
        (self.state / "state.json").write_text('{"uidvalidity": 42, "last_uid": 0}')
        with mock.patch.object(app, "fetch_new_mails", return_value=self.fetched()), \
             mock.patch.object(app, "summarize", side_effect=RuntimeError("quota")):
            self.assertEqual(app.main([]), 1)
        state = json.loads((self.state / "state.json").read_text())
        self.assertEqual(state["last_uid"], 0)  # mails repris au prochain passage
        self.assertEqual(json.loads((self.state / "last_run.json").read_text())["status"], 0)
        self.assertEqual(self.sent[0][0], "text")
        self.assertIn("échoué", self.sent[0][1])

    def test_no_mail_sends_short_message(self):
        with mock.patch.object(app, "fetch_new_mails", return_value=FetchResult([], 0, 42, 5)), \
             mock.patch.object(app, "summarize") as summ:
            self.assertEqual(app.main([]), 0)
        summ.assert_not_called()  # pas d'appel a Claude inutile
        self.assertEqual(len(self.sent), 1)
        self.assertIn("aucun nouveau mail", self.sent[0][1])

    def test_dry_run_sends_nothing_and_keeps_state(self):
        with mock.patch.object(app, "fetch_new_mails", return_value=self.fetched()), \
             mock.patch.object(app, "summarize", return_value=(Briefing("Actus.", "• Reste"), {"model": "m",
                               "credential_expires_at": None, "duration_ms": 1})):
            self.assertEqual(app.main(["--dry-run"]), 0)
        self.assertEqual(self.sent, [])
        self.assertFalse((self.state / "state.json").exists())
        self.assertFalse((self.state / "last_run.json").exists())

    def test_missing_secret_is_config_error(self):
        os.remove(os.path.join(os.environ["SECRETS_DIR"], "claude_oauth_token"))
        self.assertEqual(app.main([]), 1)
        # --test-discord n'a pas besoin du jeton Claude
        self.assertEqual(app.main(["--test-discord"]), 0)

    def test_discord_destination_required(self):
        del os.environ["DISCORD_USER_ID"]
        self.assertEqual(app.main(["--test-discord"]), 1)


if __name__ == "__main__":
    unittest.main()
