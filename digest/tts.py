"""Synthese vocale Google Cloud Text-to-Speech (API REST, cle d'API restreinte a cette API).

Sortie directe en OGG/Opus, le format des messages vocaux Discord : pas de
conversion (ni ffmpeg) necessaire. L'API limite chaque requete a 5000 octets de
texte : un resume plus long est decoupe et envoye en plusieurs messages vocaux,
qui s'enchainent dans la conversation.
"""

from __future__ import annotations

import base64

from . import http
from .textutil import split_by_bytes

API = "https://texttospeech.googleapis.com/v1"
MAX_BYTES = 4500  # marge sous la limite de 5000 octets


def synthesize(cfg, text: str) -> bytes:
    audio = {"audioEncoding": "OGG_OPUS"}
    if abs(cfg.tts_speaking_rate - 1.0) > 1e-6:
        audio["speakingRate"] = cfg.tts_speaking_rate
    payload = {
        "input": {"text": text},
        "voice": {"languageCode": cfg.tts_language, "name": cfg.tts_voice},
        "audioConfig": audio,
    }
    # Cle dans un en-tete plutot que dans l'URL (jamais dans un message d'erreur).
    resp = http.post_json(f"{API}/text:synthesize", payload,
                          headers={"X-Goog-Api-Key": cfg.tts_api_key},
                          what="Google TTS", timeout=120)
    content = resp.get("audioContent")
    if not content:
        raise http.HTTPError("Google TTS : reponse sans audio")
    return base64.b64decode(content)


def synthesize_all(cfg, text: str) -> list[bytes]:
    return [synthesize(cfg, chunk) for chunk in split_by_bytes(text, MAX_BYTES)]


def list_voices(cfg) -> list[str]:
    resp = http.request(f"{API}/voices?languageCode={cfg.tts_language}",
                        headers={"X-Goog-Api-Key": cfg.tts_api_key}, what="Google TTS voices")
    return sorted(v["name"] for v in resp.get("voices", []))
