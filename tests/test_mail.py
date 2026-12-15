import unittest
from datetime import datetime, timezone
from email.message import EmailMessage
from types import SimpleNamespace
from unittest import mock

from digest import mail as mailmod


def make_raw(subject="Réunion jeudi", body="Bonjour,\nRDV jeudi 10h.", html=None,
             attachment=None, date="Mon, 14 Dec 2026 08:00:00 +0100"):
    msg = EmailMessage()
    msg["From"] = "Paul Martin <paul@example.com>"
    msg["To"] = "boite@example.com"
    msg["Subject"] = subject
    msg["Date"] = date
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    if attachment:
        msg.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename=attachment)
    return msg.as_bytes()


class ParseTest(unittest.TestCase):
    def test_parse_plain_with_attachment_and_encoded_subject(self):
        m = mailmod.parse_message(7, make_raw(attachment="facture.pdf"), 1000)
        self.assertEqual(m.subject, "Réunion jeudi")
        self.assertIn("Paul Martin", m.sender)
        self.assertIn("RDV jeudi 10h", m.body)
        self.assertEqual(m.attachments, ["facture.pdf"])
        self.assertEqual(m.date.year, 2026)

    def test_parse_html_only(self):
        msg = EmailMessage()
        msg["Subject"] = "Promo"
        msg.set_content("<p>Soldes <b>-50%</b></p><script>x()</script>", subtype="html")
        m = mailmod.parse_message(1, msg.as_bytes(), 1000)
        self.assertIn("Soldes -50%", m.body)
        self.assertNotIn("x()", m.body)

    def test_parse_garbage_does_not_crash(self):
        m = mailmod.parse_message(1, b"\xff\xfe garbage \x00 without headers", 100)
        self.assertIsInstance(m.body, str)


class NewsletterTest(unittest.TestCase):
    def raw(self, bulk):
        msg = EmailMessage()
        msg["Subject"] = "Edition"
        if bulk:
            msg["List-Unsubscribe"] = "<https://n.example/u>"
        msg.set_content("Le ministre a écrit :\n> une lettre\n" + "actu " * 600)
        return msg.as_bytes()

    def test_newsletter_is_read_in_full(self):
        m = mailmod.parse_message(1, self.raw(True), 1000, max_chars_bulk=5000)
        self.assertTrue(m.bulk)
        self.assertGreater(len(m.body), 2900)
        self.assertIn("une lettre", m.body)  # citation = contenu de l'article

    def test_ordinary_mail_keeps_short_limit(self):
        m = mailmod.parse_message(1, self.raw(False), 1000, max_chars_bulk=5000)
        self.assertFalse(m.bulk)
        self.assertNotIn("une lettre", m.body)


class FakeIMAP:
    """IMAP simule : enregistre toutes les commandes pour verifier la lecture seule."""

    def __init__(self, messages, uidvalidity=42):
        self.messages = messages  # uid -> raw
        self.uidvalidity = uidvalidity
        self.calls = []

    def __call__(self, host, port, ssl_context=None, timeout=None):
        return self

    def login(self, user, pw):
        self.calls.append(("login",))
        return "OK", [b"ok"]

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [str(len(self.messages)).encode()]

    def response(self, code):
        return code, [str(self.uidvalidity).encode()]

    def uid(self, command, *args):
        self.calls.append(("uid", command) + args)
        if command == "SEARCH":
            if args[1].startswith("UID "):
                lo = int(args[1][4:].split(":")[0])
                found = [u for u in self.messages if u >= lo] or [max(self.messages)]
            else:
                found = list(self.messages)
            return "OK", [" ".join(map(str, found)).encode()]
        if command == "FETCH":
            uid = int(args[0])
            return "OK", [(f"1 (UID {uid} BODY[]<0> {{10}}".encode(), self.messages[uid]), b")"]
        raise AssertionError(f"commande IMAP inattendue : {command}")

    def logout(self):
        self.calls.append(("logout",))


def cfg(**kw):
    base = dict(imap_host="imap.example.com", imap_port=993, imap_user="u", imap_password="p",
                imap_folder="INBOX", max_mails=40, max_chars_per_mail=1000, max_chars_per_newsletter=5000,
                max_fetch_bytes=100000, first_run_hours=24)
    base.update(kw)
    return SimpleNamespace(**base)


NOW = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)


class FetchTest(unittest.TestCase):
    def fetch(self, fake, state, **kw):
        with mock.patch.object(mailmod.imaplib, "IMAP4_SSL", fake):
            return mailmod.fetch_new_mails(cfg(**kw), state, now=NOW)

    def test_read_only_and_peek(self):
        fake = FakeIMAP({5: make_raw(), 6: make_raw()})
        self.fetch(fake, {})
        self.assertIn(("select", '"INBOX"', True), fake.calls)
        commands = {c[1] for c in fake.calls if c[0] == "uid"}
        self.assertEqual(commands, {"SEARCH", "FETCH"})  # jamais STORE/COPY/MOVE/EXPUNGE
        for c in fake.calls:
            if c[:2] == ("uid", "FETCH"):
                self.assertIn("BODY.PEEK[]", c[3])
        self.assertEqual(fake.calls[-1], ("logout",))

    def test_incremental_by_uid(self):
        fake = FakeIMAP({5: make_raw(), 6: make_raw(), 7: make_raw()})
        res = self.fetch(fake, {"uidvalidity": 42, "last_uid": 6})
        self.assertEqual([m.uid for m in res.mails], [7])
        self.assertEqual(res.last_uid, 7)

    def test_nothing_new_returns_previous_uid(self):
        # "UID 8:*" renvoie quand meme le dernier message (7) : il doit etre ignore.
        fake = FakeIMAP({5: make_raw(), 7: make_raw()})
        res = self.fetch(fake, {"uidvalidity": 42, "last_uid": 7})
        self.assertEqual(res.mails, [])
        self.assertEqual(res.last_uid, 7)

    def test_uidvalidity_change_restarts_window(self):
        fake = FakeIMAP({1: make_raw(), 2: make_raw(date="Fri, 11 Dec 2026 08:00:00 +0100")})
        res = self.fetch(fake, {"uidvalidity": 1, "last_uid": 99})
        searches = [c for c in fake.calls if c[:2] == ("uid", "SEARCH")]
        self.assertEqual(searches[0][3:], ("SINCE", "13-Dec-2026"))
        self.assertEqual([m.uid for m in res.mails], [1])  # le mail du 11 est hors fenetre
        self.assertEqual(res.last_uid, 2)

    def test_since_overrides_first_run_window(self):
        fake = FakeIMAP({1: make_raw(), 2: make_raw(date="Fri, 11 Dec 2026 08:00:00 +0100")})
        with mock.patch.object(mailmod.imaplib, "IMAP4_SSL", fake):
            res = mailmod.fetch_new_mails(cfg(), {}, now=NOW,
                                          since=datetime(2026, 12, 11, tzinfo=timezone.utc))
        self.assertEqual([m.uid for m in res.mails], [1, 2])

    def test_max_mails_keeps_most_recent(self):
        fake = FakeIMAP({u: make_raw() for u in range(1, 11)})
        res = self.fetch(fake, {"uidvalidity": 42, "last_uid": 0}, max_mails=3)
        self.assertEqual([m.uid for m in res.mails], [8, 9, 10])
        self.assertEqual(res.omitted, 7)
        self.assertEqual(res.last_uid, 10)


if __name__ == "__main__":
    unittest.main()
