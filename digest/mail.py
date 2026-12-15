"""Lecture des nouveaux mails en IMAP, strictement en lecture seule.

- Le dossier est ouvert avec EXAMINE (select readonly=True) : le serveur refuse
  toute modification (drapeaux, deplacement, suppression).
- Les messages sont lus avec BODY.PEEK[] : meme sur un serveur laxiste, aucun
  drapeau \\Seen n'est pose.
- Aucune commande d'ecriture (STORE, COPY, MOVE, EXPUNGE, APPEND) n'est utilisee.

L'avancement est suivi par UID (etat dans STATE_DIR) : un mail n'est considere
comme traite qu'apres l'envoi reussi du resume (cf __main__.py).
"""

from __future__ import annotations

import email
import imaplib
import re
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

from .textutil import clean_text, html_to_text, truncate

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class MailError(Exception):
    pass


@dataclass
class Mail:
    uid: int
    sender: str
    to: str
    subject: str
    date: datetime | None
    body: str
    attachments: list[str] = field(default_factory=list)
    truncated: bool = False
    bulk: bool = False    # en-tete List-Unsubscribe : envoi en nombre (newsletter, pub...)


@dataclass
class FetchResult:
    mails: list[Mail]
    omitted: int          # mails nouveaux mais non detailles (au-dela de max_mails)
    uidvalidity: int
    last_uid: int         # plus grand UID vu (= nouvel etat apres envoi reussi)


def _header(msg, name: str) -> str:
    try:
        value = msg.get(name, "")
        return re.sub(r"\s+", " ", str(value)).strip()
    except Exception:
        return ""


def _content(part) -> str:
    try:
        return part.get_content()
    except Exception:  # charset inconnu ou encodage casse
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")


def extract_body(msg: EmailMessage, bulk: bool = False) -> str:
    part = None
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:
        part = None
    if part is None:
        return ""
    text = _content(part)
    if part.get_content_type() == "text/html":
        text = html_to_text(text)
    return clean_text(text, keep_quotes=bulk)


def parse_message(uid: int, raw: bytes, max_chars: int, truncated: bool = False,
                  max_chars_bulk: int = 0) -> Mail:
    msg = email.message_from_bytes(raw, policy=policy.default)
    bulk = bool(_header(msg, "List-Unsubscribe"))
    if bulk:
        max_chars = max(max_chars, max_chars_bulk)
    date = None
    try:
        date = parsedate_to_datetime(_header(msg, "Date"))
        if date is not None and date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
    except Exception:
        date = None
    attachments = []
    try:
        for part in msg.iter_attachments():
            name = part.get_filename()
            if name:
                attachments.append(re.sub(r"\s+", " ", name)[:120])
    except Exception:
        pass
    return Mail(
        uid=uid,
        sender=_header(msg, "From")[:200],
        to=_header(msg, "To")[:200],
        subject=_header(msg, "Subject")[:300],
        date=date,
        body=truncate(extract_body(msg, bulk), max_chars),
        attachments=attachments[:10],
        truncated=truncated,
        bulk=bulk,
    )


def _quote_mailbox(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _check(typ: str, data, what: str):
    if typ != "OK":
        detail = b" ".join(d for d in data if isinstance(d, bytes))[:200]
        raise MailError(f"IMAP {what} : {typ} {detail!r}")


def _imap_date(d: datetime) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def fetch_new_mails(cfg, state: dict, now: datetime | None = None,
                    since: datetime | None = None) -> FetchResult:
    """Mails arrives depuis le dernier passage (state), ou depuis `since` si l'etat est vide."""
    now = now or datetime.now(timezone.utc)
    ctx = ssl.create_default_context()
    try:
        imap = imaplib.IMAP4_SSL(cfg.imap_host, cfg.imap_port, ssl_context=ctx, timeout=60)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailError(f"connexion IMAP a {cfg.imap_host}:{cfg.imap_port} impossible : {exc}") from exc
    try:
        try:
            imap.login(cfg.imap_user, cfg.imap_password)
        except imaplib.IMAP4.error as exc:
            raise MailError("authentification IMAP refusee (identifiant ou mot de passe d'application)") from exc

        typ, data = imap.select(_quote_mailbox(cfg.imap_folder), readonly=True)
        _check(typ, data, f"EXAMINE {cfg.imap_folder}")
        _, validity = imap.response("UIDVALIDITY")
        uidvalidity = int(validity[0]) if validity and validity[0] else 0

        cutoff = None
        if state.get("uidvalidity") == uidvalidity and state.get("last_uid"):
            last_uid = int(state["last_uid"])
            typ, data = imap.uid("SEARCH", None, f"UID {last_uid + 1}:*")
        else:
            # Premier passage (ou dossier recree cote serveur) : fenetre glissante.
            last_uid = 0
            cutoff = since or now - timedelta(hours=cfg.first_run_hours)
            typ, data = imap.uid("SEARCH", None, "SINCE", _imap_date(cutoff))
        _check(typ, data, "SEARCH")
        uids = sorted({int(u) for u in (data[0] or b"").split() if int(u) > last_uid})

        if not uids:
            return FetchResult([], 0, uidvalidity, last_uid)

        selected = uids[-cfg.max_mails:] if cfg.max_mails > 0 else []
        omitted = len(uids) - len(selected)
        mails: list[Mail] = []
        for uid in selected:
            typ, data = imap.uid("FETCH", str(uid), f"(BODY.PEEK[]<0.{cfg.max_fetch_bytes}>)")
            _check(typ, data, f"FETCH {uid}")
            raw = next((item[1] for item in data if isinstance(item, tuple)), None)
            if raw is None:
                continue
            mail = parse_message(uid, raw, cfg.max_chars_per_mail,
                                 truncated=len(raw) >= cfg.max_fetch_bytes,
                                 max_chars_bulk=cfg.max_chars_per_newsletter)
            if cutoff and mail.date and mail.date < cutoff:
                continue  # SINCE n'a qu'une granularite au jour
            mails.append(mail)
        return FetchResult(mails, omitted, uidvalidity, max(uids))
    finally:
        try:
            imap.logout()
        except Exception:
            pass
