import base64
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from digest import discord, http


def ogg_page(granule, packets, header=b""):
    """Page Ogg minimale (CRC non calcule : non verifie par le lecteur)."""
    lacing, body = [], b""
    for pkt in packets:
        n = len(pkt)
        lacing += [255] * (n // 255) + [n % 255]
        body += pkt
    return (b"OggS" + bytes(2) + granule.to_bytes(8, "little", signed=True) + bytes(12)
            + bytes([len(lacing)]) + bytes(lacing) + body)


def fake_ogg(seconds=3.0, preskip=312):
    head = b"OpusHead" + bytes([1, 1]) + preskip.to_bytes(2, "little") + bytes(7)
    pages = [ogg_page(0, [head]), ogg_page(0, [b"OpusTags" + bytes(8)])]
    # 50 paquets de 20 ms par seconde ; volume croissant puis silence
    sizes = [10 + i for i in range(100)] + [3] * int(seconds * 50 - 100)
    for i in range(0, len(sizes), 25):
        granule = preskip + (i + 25) * 960
        pages.append(ogg_page(granule, [bytes(s) for s in sizes[i:i + 25]]))
    return b"".join(pages)


def cfg(**kw):
    base = dict(discord_bot_token="tok", discord_user_id="42", discord_channel_id="")
    base.update(kw)
    return SimpleNamespace(**base)


class OggTest(unittest.TestCase):
    def test_duration_and_waveform(self):
        duration, wave = discord.ogg_opus_info(fake_ogg(3.0))
        self.assertAlmostEqual(duration, 3.0, places=2)
        self.assertEqual(len(wave), 150)          # 150 paquets < 256 points
        self.assertEqual(max(wave), 255)
        self.assertEqual(wave[-1], 0)             # fin silencieuse
        self.assertGreater(wave[90], wave[10])    # volume croissant

    def test_long_audio_has_256_points(self):
        duration, wave = discord.ogg_opus_info(fake_ogg(60.0))
        self.assertEqual(len(wave), 256)
        self.assertAlmostEqual(duration, 60.0, places=2)

    def test_garbage(self):
        self.assertEqual(discord.ogg_opus_info(b"pas un ogg"), (0.0, bytes(256)))


class SendTest(unittest.TestCase):
    def setUp(self):
        discord._channel_cache.clear()
        self.calls = []

    def fake_json(self, url, payload, headers=None, **kw):
        self.calls.append(("json", url, payload, headers))
        return {"id": "999"} if url.endswith("/users/@me/channels") else {"id": "m"}

    def test_dm_channel_opened_once_and_mentions_disabled(self):
        with mock.patch.object(http, "post_json", self.fake_json):
            discord.send_message(cfg(), "Bonjour @everyone")
            discord.send_message(cfg(), "x" * 3000)
        opened = [c for c in self.calls if c[1].endswith("/users/@me/channels")]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0][2], {"recipient_id": "42"})
        msgs = [c for c in self.calls if "/channels/999/messages" in c[1]]
        self.assertEqual(len(msgs), 3)            # 3000 caracteres -> 2 messages
        self.assertEqual(msgs[0][2]["allowed_mentions"], {"parse": []})
        self.assertEqual(msgs[0][3]["Authorization"], "Bot tok")
        self.assertIn("DiscordBot", msgs[0][3]["User-Agent"])

    def test_channel_id_takes_precedence(self):
        with mock.patch.object(http, "post_json", self.fake_json):
            discord.send_message(cfg(discord_channel_id="777"), "hi")
        self.assertEqual(len(self.calls), 1)
        self.assertIn("/channels/777/messages", self.calls[0][1])

    def test_voice_message_payload(self):
        sent = []
        with mock.patch.object(http, "post_multipart",
                               lambda url, fields, files, **kw: sent.append((fields, files)) or {}):
            discord.send_voice(cfg(discord_channel_id="777"), fake_ogg(3.0), "légende")
        payload = json.loads(sent[0][0]["payload_json"])
        self.assertEqual(payload["flags"], discord.IS_VOICE_MESSAGE)
        att = payload["attachments"][0]
        self.assertAlmostEqual(att["duration_secs"], 3.0)
        self.assertLessEqual(len(base64.b64decode(att["waveform"])), 256)
        self.assertNotIn("content", payload)      # interdit sur un message vocal
        self.assertEqual(sent[0][1]["files[0]"][0], "voice-message.ogg")

    def test_voice_rejected_falls_back_to_attachment(self):
        sent = []

        def post(url, fields, files, **kw):
            sent.append(json.loads(fields["payload_json"]))
            if len(sent) == 1:
                raise http.HTTPError("Discord : HTTP 400", 400)
            return {}
        with mock.patch.object(http, "post_multipart", post):
            discord.send_voice(cfg(discord_channel_id="777"), fake_ogg(), "légende")
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1]["content"], "légende")

    def test_auth_error_is_not_retried_as_attachment(self):
        def post(url, fields, files, **kw):
            raise http.HTTPError("Discord : HTTP 401", 401)
        with mock.patch.object(http, "post_multipart", post):
            with self.assertRaises(http.HTTPError):
                discord.send_voice(cfg(discord_channel_id="777"), fake_ogg(), "x")

    def test_rate_limit_retried_once(self):
        attempts = []

        def post(url, payload, headers=None, **kw):
            attempts.append(1)
            if len(attempts) == 1:
                raise http.HTTPError("Discord : HTTP 429", 429, 0.01)
            return {}
        with mock.patch.object(http, "post_json", post):
            discord.send_message(cfg(discord_channel_id="777"), "hi")
        self.assertEqual(len(attempts), 2)


if __name__ == "__main__":
    unittest.main()
