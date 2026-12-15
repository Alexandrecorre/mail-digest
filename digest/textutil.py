"""Nettoyage du texte des mails et decoupage pour la synthese vocale / Discord."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

_SKIP_TAGS = {"script", "style", "head", "title", "noscript", "template", "svg"}
_BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "table", "section", "article", "header", "footer",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "hr",
}
# Caracteres invisibles souvent utilises pour masquer du texte ou du pistage.
_INVISIBLE = re.compile("[­​-‏‪-‮⁠-⁤﻿]")
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_REPLY_HEADER = re.compile(
    r"^(le .{0,120} a écrit\s*:|on .{0,120} wrote\s*:|-{2,}\s*(original message|message d'origine)\s*-{2,})",
    re.IGNORECASE,
)


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HTMLToText()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # HTML tres casse : on retombe sur un retrait brutal des balises
        return re.sub(r"<[^>]+>", " ", markup)
    return "".join(parser.parts)


def _short_url(match: re.Match) -> str:
    host = urlsplit(match.group(0)).hostname or "lien"
    return f"[lien {host.removeprefix('www.')}]"


def clean_text(text: str, keep_quotes: bool = False) -> str:
    """Texte lisible et compact : sans liens complets, citations ni blancs superflus.

    keep_quotes : pour les newsletters, ou « Untel a écrit : » et « > » font partie de
    l'article et n'annoncent pas l'historique d'une conversation."""
    text = html.unescape(text)
    text = _INVISIBLE.sub("", text)
    text = _URL.sub(_short_url, text)
    lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if not keep_quotes and _REPLY_HEADER.match(stripped):
            break  # historique de la conversation : deja resume les jours precedents
        if not keep_quotes and stripped.startswith(">"):
            continue
        lines.append(re.sub(r"[ \t ]+", " ", stripped))
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > limit * 0.8:
        cut = cut[:space]
    return cut.rstrip() + " […] (suite tronquée)"


def strip_markdown(text: str) -> str:
    """Retire la mise en forme Markdown que la voix lirait telle quelle."""
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|`)", "", text)
    text = re.sub(r"(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)", "", text)
    text = re.sub(r"^\s*[*•]\s+", "- ", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def strip_links(text: str) -> str:
    """Retire tout lien cliquable (le recapitulatif vient de mails non fiables)."""
    text = re.sub(r"\[([^\]\n]*)\]\([^)\n]*\)", r"\1", text)  # lien masque Markdown
    return _URL.sub(_short_url, text)


def _split_units(text: str, fits) -> list[str]:
    """Decoupe en paragraphes, puis lignes, phrases et mots, jusqu'a ce que chaque morceau tienne."""
    chunks: list[str] = []
    current = ""

    def flush():
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    def add(piece: str, sep: str):
        nonlocal current
        candidate = f"{current}{sep}{piece}" if current else piece
        if fits(candidate):
            current = candidate
            return
        flush()
        if fits(piece):
            current = piece
            return
        # Morceau trop long a lui seul : on descend d'un niveau.
        if sep == "\n\n":
            for line in piece.split("\n"):
                add(line, "\n")
        elif sep == "\n":
            for sentence in re.split(r"(?<=[.!?…])\s+", piece):
                add(sentence, " ")
        else:
            for word in piece.split(" "):
                if not fits(word):  # mot geant (ne devrait pas arriver apres clean_text)
                    while word:
                        n = len(word)
                        while n > 1 and not fits(word[:n]):
                            n -= 1
                        add(word[:n], " ")
                        word = word[n:]
                else:
                    add(word, " ")

    for paragraph in re.split(r"\n\s*\n", text):
        if paragraph.strip():
            add(paragraph.strip(), "\n\n")
    flush()
    return chunks


def split_by_bytes(text: str, max_bytes: int) -> list[str]:
    """Morceaux d'au plus max_bytes octets UTF-8 (limite de l'API Google TTS : 5000)."""
    return _split_units(text, lambda s: len(s.encode("utf-8")) <= max_bytes)


def split_by_chars(text: str, max_chars: int) -> list[str]:
    """Morceaux d'au plus max_chars caracteres (Discord : 2000 par message)."""
    return _split_units(text, lambda s: len(s) <= max_chars)
