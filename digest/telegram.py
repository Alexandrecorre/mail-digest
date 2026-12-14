"""Envoi vers Telegram (API Bot), uniquement vers le chat configure.

Le bot ne lit jamais ses messages entrants (pas de getUpdates ni de webhook) :
aucune commande ne peut lui etre envoyee de l'exterieur.
"""

from __future__ import annotations

from . import http
from .textutil import split_by_chars

MAX_TEXT = 4000  # limite Telegram : 4096 caracteres par message
MAX_CAPTION = 1000


def _url(cfg, method: str) -> str:
    return f"https://api.telegram.org/bot{cfg.telegram_bot_token}/{method}"


def _check(resp: dict, what: str) -> dict:
    if not resp.get("ok"):
        raise http.HTTPError(f"Telegram {what} : {resp.get('description', 'erreur inconnue')}")
    return resp


def send_message(cfg, text: str) -> None:
    for chunk in split_by_chars(text, MAX_TEXT):
        resp = http.post_json(_url(cfg, "sendMessage"),
                              {"chat_id": cfg.telegram_chat_id, "text": chunk,
                               "disable_web_page_preview": True},
                              what="Telegram sendMessage")
        _check(resp, "sendMessage")


def send_voice(cfg, audio: bytes, caption: str = "") -> None:
    fields = {"chat_id": cfg.telegram_chat_id}
    if caption:
        fields["caption"] = caption[:MAX_CAPTION]
    resp = http.post_multipart(_url(cfg, "sendVoice"), fields,
                               {"voice": ("briefing.ogg", audio, "audio/ogg")},
                               what="Telegram sendVoice", timeout=120)
    _check(resp, "sendVoice")
