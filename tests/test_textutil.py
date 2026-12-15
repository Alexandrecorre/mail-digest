import unittest

from digest.textutil import (clean_text, html_to_text, split_by_bytes, split_by_chars,
                             strip_links, strip_markdown, truncate)


class TextUtilTest(unittest.TestCase):
    def test_html_to_text_skips_scripts_and_styles(self):
        html = ("<html><head><title>T</title><style>.a{}</style></head><body>"
                "<p>Bonjour</p><script>alert(1)</script><ul><li>un</li><li>deux</li></ul></body></html>")
        text = clean_text(html_to_text(html))
        self.assertIn("Bonjour", text)
        self.assertIn("- un", text)
        self.assertNotIn("alert", text)
        self.assertNotIn(".a{}", text)

    def test_clean_text_shortens_urls_and_drops_quotes(self):
        text = ("Voir https://www.example.com/a/b?c=d pour le detail.\n"
                "> ancienne citation\n"
                "Merci​ !\n\n\n\nFin\n"
                "Le lun. 1 déc. 2026, Paul a écrit :\nhistorique")
        out = clean_text(text)
        self.assertIn("[lien example.com]", out)
        self.assertNotIn("ancienne citation", out)
        self.assertNotIn("historique", out)
        self.assertNotIn("​", out)
        self.assertNotIn("\n\n\n", out)

    def test_truncate(self):
        self.assertEqual(truncate("court", 10), "court")
        out = truncate("mot " * 100, 50)
        self.assertTrue(out.endswith("(suite tronquée)"))
        self.assertLess(len(out), 80)

    def test_split_by_bytes_respects_limit_and_keeps_words(self):
        text = "\n\n".join(["Phrase numéro %d, avec des accents éàü." % i * 3 for i in range(200)])
        chunks = split_by_bytes(text, 500)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c.encode("utf-8")), 500)
        self.assertEqual(" ".join(" ".join(chunks).split()), " ".join(text.split()))

    def test_split_handles_giant_word(self):
        chunks = split_by_chars("a" * 25, 10)
        self.assertEqual(["a" * 10, "a" * 10, "a" * 5], chunks)

    def test_split_keeps_lines_whole(self):
        lines = [f"• ligne {i}. Suite" for i in range(20)]
        chunks = split_by_chars("\n".join(lines), 60)
        self.assertEqual("\n".join(chunks).split("\n"), lines)

    def test_split_short_text_single_chunk(self):
        self.assertEqual(split_by_chars("Bonjour.", 4000), ["Bonjour."])

    def test_strip_links(self):
        out = strip_links("• **Banque** : [votre compte](https://evil.example/x) https://a.example/b")
        self.assertEqual(out, "• **Banque** : votre compte [lien a.example]")

    def test_strip_markdown(self):
        out = strip_markdown("## Titre\n**Important** : `code` et *mot*\n* item")
        self.assertEqual(out, "Titre\nImportant : code et mot\n- item")


if __name__ == "__main__":
    unittest.main()
