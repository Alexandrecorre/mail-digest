import unittest
from types import SimpleNamespace
from unittest import mock

from digest import http, tellme


def cfg(url="https://t.example/api"):
    return SimpleNamespace(tellme_api_url=url, tellme_token="tok", tellme_collections="art,geographie")


class TellmeTest(unittest.TestCase):
    def test_one_card_with_token(self):
        seen = {}

        def request(url, headers=None, **kw):
            seen.update(url=url, headers=headers)
            return {"data": [{"kind": "Ville", "title": "Boston", "details": ["USA"], "text": "Texte."}]}

        with mock.patch.object(http, "request", request):
            self.assertEqual(tellme.fetch_card(cfg()), tellme.Card("Ville", "Boston", ["USA"], "Texte."))
        self.assertEqual(seen["url"], "https://t.example/api/get/briefing?nb=1&collections=art%2Cgeographie")
        self.assertEqual(seen["headers"]["Token"], "Bearer tok")

    def test_disabled_or_empty(self):
        with mock.patch.object(http, "request", return_value={"data": []}) as req:
            self.assertIsNone(tellme.fetch_card(cfg("")))
            req.assert_not_called()
            self.assertIsNone(tellme.fetch_card(cfg()))


if __name__ == "__main__":
    unittest.main()
