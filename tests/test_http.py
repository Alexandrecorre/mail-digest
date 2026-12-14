import email
import json
import unittest
from unittest import mock

from digest import http


class FakeResp:
    def __init__(self, body=b'{"ok": true}'):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class HTTPTest(unittest.TestCase):
    def test_multipart_keeps_caller_headers_and_is_parseable(self):
        seen = {}

        def urlopen(req, timeout=None, context=None):
            seen["req"] = req
            return FakeResp()
        with mock.patch.object(http.urllib.request, "urlopen", urlopen):
            http.post_multipart("https://x/y", {"payload_json": json.dumps({"a": "é"})},
                                {"files[0]": ("v.ogg", b"OggS\x00data", "audio/ogg")},
                                headers={"Authorization": "Bot t"}, what="t")
        req = seen["req"]
        self.assertEqual(req.get_header("Authorization"), "Bot t")
        ctype = req.get_header("Content-type")
        self.assertTrue(ctype.startswith("multipart/form-data; boundary="))
        msg = email.message_from_bytes(f"Content-Type: {ctype}\r\n\r\n".encode() + req.data)
        parts = msg.get_payload()
        self.assertEqual(json.loads(parts[0].get_payload(decode=True)), {"a": "é"})
        self.assertEqual(parts[1].get_filename(), "v.ogg")
        self.assertEqual(parts[1].get_payload(decode=True), b"OggS\x00data")

    def test_http_error_has_status_and_no_url(self):
        err = http.urllib.error.HTTPError("https://api/botSECRET/x", 429, "Too Many",
                                          {"Retry-After": "1.5"}, None)
        err.read = lambda *a: b'{"message": "rate limited"}'
        with mock.patch.object(http.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(http.HTTPError) as ctx:
                http.request("https://api/botSECRET/x", what="Discord")
        self.assertEqual(ctx.exception.status, 429)
        self.assertEqual(ctx.exception.retry_after, 1.5)
        self.assertNotIn("SECRET", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
