"""« Savoir du jour » : une fiche de tellme.run (API GET /get/briefing) pour conclure le vocal.

Facultatif (TELLME_API_URL vide = desactive) et jamais bloquant : si Tellme ne repond pas,
le briefing part sans cette rubrique.
"""

from __future__ import annotations

from typing import NamedTuple
from urllib.parse import urlencode

from . import http


class Card(NamedTuple):
    kind: str
    title: str
    details: list
    text: str


def fetch_card(cfg) -> Card | None:
    """Fiche du jour, ou None si la rubrique est desactivee ou sans fiche disponible."""
    if not cfg.tellme_api_url:
        return None
    query = urlencode({"nb": 1, "collections": cfg.tellme_collections})
    resp = http.request(f"{cfg.tellme_api_url}/get/briefing?{query}",
                        headers={"Token": f"Bearer {cfg.tellme_token}", "User-Agent": "mail-digest"},
                        timeout=20, what="Tellme")
    items = resp.get("data") or []
    if not items:
        return None
    item = items[0]
    return Card(str(item["kind"]), str(item["title"]), [str(d) for d in item.get("details") or []],
                str(item["text"])[:1500])
