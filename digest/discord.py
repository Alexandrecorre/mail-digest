"""Envoi vers Discord par l'API REST, avec l'identite du bot existant (Mayushii).

Uniquement de l'envoi : ce module n'ouvre pas de connexion « gateway » et ne lit
aucun message. Aucune commande ne peut donc etre envoyee a mail-digest depuis
Discord, et le bot Mayushii (qui tourne ailleurs avec le meme jeton) n'est pas
perturbe. Destination : un salon (DISCORD_CHANNEL_ID) ou, a defaut, un message
prive a DISCORD_USER_ID.

Le briefing part en « message vocal » Discord (lecteur avec forme d'onde, comme
sur mobile) : fichier OGG/Opus + drapeau IS_VOICE_MESSAGE, avec sa duree et une
forme d'onde calculees ici. Si Discord refuse ce format, repli sur une simple
piece jointe audio.
"""

from __future__ import annotations

import base64
import json
import time

from . import http
from .textutil import split_by_chars

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/Alexandrecorre/mail-digest, 1.0)"
MAX_TEXT = 1900  # limite Discord : 2000 caracteres par message
IS_VOICE_MESSAGE = 1 << 13

_channel_cache: dict[str, str] = {}


def _headers(cfg) -> dict:
    return {"Authorization": f"Bot {cfg.discord_bot_token}", "User-Agent": USER_AGENT}


def _call(fn, *args, **kw) -> dict:
    """Un seul nouvel essai en cas de limitation de debit (HTTP 429)."""
    try:
        return fn(*args, **kw)
    except http.HTTPError as exc:
        if exc.status != 429:
            raise
        time.sleep(min(exc.retry_after or 2.0, 30.0))
        return fn(*args, **kw)


def channel_id(cfg) -> str:
    if cfg.discord_channel_id:
        return cfg.discord_channel_id
    if cfg.discord_user_id not in _channel_cache:
        resp = _call(http.post_json, f"{API}/users/@me/channels",
                     {"recipient_id": cfg.discord_user_id}, headers=_headers(cfg),
                     what="Discord ouverture du message prive")
        _channel_cache[cfg.discord_user_id] = resp["id"]
    return _channel_cache[cfg.discord_user_id]


def send_message(cfg, text: str) -> None:
    url = f"{API}/channels/{channel_id(cfg)}/messages"
    for chunk in split_by_chars(text, MAX_TEXT):
        _call(http.post_json, url, {"content": chunk, "allowed_mentions": {"parse": []},
                                    "flags": 1 << 2},  # SUPPRESS_EMBEDS
              headers=_headers(cfg), what="Discord message")


def send_voice(cfg, audio: bytes, fallback_caption: str = "") -> None:
    url = f"{API}/channels/{channel_id(cfg)}/messages"
    duration, waveform = ogg_opus_info(audio)
    voice = {"flags": IS_VOICE_MESSAGE, "attachments": [{
        "id": "0", "filename": "voice-message.ogg",
        "duration_secs": round(duration, 2), "waveform": base64.b64encode(waveform).decode(),
    }]}
    try:
        _call(http.post_multipart, url, {"payload_json": json.dumps(voice)},
              {"files[0]": ("voice-message.ogg", audio, "audio/ogg")},
              headers=_headers(cfg), what="Discord message vocal", timeout=120)
        return
    except http.HTTPError as exc:
        if exc.status is None or exc.status >= 500 or exc.status in (401, 403, 404):
            raise
    # Message vocal refuse (format, drapeau) : simple piece jointe audio.
    payload = {"content": fallback_caption[:MAX_TEXT], "allowed_mentions": {"parse": []}}
    _call(http.post_multipart, url, {"payload_json": json.dumps(payload)},
          {"files[0]": ("briefing.ogg", audio, "audio/ogg")},
          headers=_headers(cfg), what="Discord piece jointe audio", timeout=120)


def ogg_opus_info(data: bytes, points: int = 256) -> tuple[float, bytes]:
    """Duree (s) et forme d'onde approximative d'un fichier OGG/Opus, sans le decoder.

    La forme d'onde (attendue par Discord : 256 octets max) est estimee par la taille
    des paquets Opus, qui suit le volume de la voix (silence = paquets minuscules).
    """
    pos, preskip, granule = 0, 0, 0
    packets: list[int] = []
    current = 0
    while pos + 27 <= len(data) and data[pos:pos + 4] == b"OggS":
        page_granule = int.from_bytes(data[pos + 6:pos + 14], "little", signed=True)
        nseg = data[pos + 26]
        lacing = data[pos + 27:pos + 27 + nseg]
        body = pos + 27 + nseg
        if data[body:body + 8] == b"OpusHead":
            preskip = int.from_bytes(data[body + 10:body + 12], "little")
        for size in lacing:
            current += size
            if size < 255:
                packets.append(current)
                current = 0
        if page_granule > 0:
            granule = page_granule
        pos = body + sum(lacing)
    audio_packets = packets[2:]  # sans les en-tetes OpusHead et OpusTags
    duration = max(0.0, (granule - preskip) / 48000)
    if not audio_packets:
        return duration, bytes(points)
    n = min(points, len(audio_packets))
    buckets = [audio_packets[i * len(audio_packets) // n:(i + 1) * len(audio_packets) // n]
               for i in range(n)]
    means = [sum(b) / len(b) for b in buckets]
    lo, hi = min(means), max(means)
    scale = (hi - lo) or 1
    return duration, bytes(int(255 * (m - lo) / scale) for m in means)
