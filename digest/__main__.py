"""Briefing vocal quotidien des mails.

    python -m digest                 passage normal (lancé chaque matin)
    python -m digest --dry-run       lit les mails et affiche le résumé : ni voix, ni
                                     Discord, état inchangé
    python -m digest --test-discord  envoie un message texte de test
    python -m digest --test-voice "Bonjour"
                                     synthèse + message vocal Discord de test (sans mail ni Claude)
    python -m digest --list-voices   voix Google disponibles pour TTS_LANGUAGE

Code de sortie : 0 si le briefing (ou l'absence de mail) a été envoyé, 1 sinon.
Le résultat du passage est écrit dans STATE_DIR/last_run.json (lu par le script
hôte qui publie les métriques Prometheus).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import discord, tts
from .config import ConfigError, load_config
from .mail import fetch_new_mails
from .summarize import french_date, summarize


def log(msg: str) -> None:
    print(f"[mail-digest] {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {msg}", flush=True)


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def run(cfg, dry_run: bool) -> dict:
    tz = ZoneInfo(cfg.timezone)
    now = datetime.now(tz)
    state_file = cfg.state_dir / "state.json"
    state = _read_json(state_file)

    fetched = fetch_new_mails(cfg, state)
    report = {"mails": len(fetched.mails), "omitted": fetched.omitted}
    log(f"{len(fetched.mails)} nouveau(x) mail(s) a resumer, {fetched.omitted} non detaille(s)")

    if not fetched.mails and not fetched.omitted:
        if dry_run:
            print("(aucun nouveau mail)")
        elif cfg.send_when_empty:
            discord.send_message(cfg, f"☀️ Briefing du {french_date(now)} : aucun nouveau mail.")
            log("message 'aucun mail' envoye")
    else:
        text, meta = summarize(cfg, fetched.mails, fetched.omitted, now, tz)
        report.update(summary_chars=len(text), **meta)
        log(f"resume obtenu ({len(text)} caracteres, modele {meta['model']})")
        if dry_run:
            print("\n" + text + "\n")
        else:
            voices = tts.synthesize_all(cfg, text)
            total = len(fetched.mails) + fetched.omitted
            caption = f"☀️ Briefing mails du {french_date(now)} — {total} mail(s)"
            # En-tete (visible dans la notification), puis la voix, puis le texte.
            discord.send_message(cfg, caption)
            for i, audio in enumerate(voices, 1):
                suffix = f" ({i}/{len(voices)})" if len(voices) > 1 else ""
                discord.send_voice(cfg, audio, caption + suffix)
            log(f"{len(voices)} message(s) vocal(aux) envoye(s)")
            if cfg.send_text:
                discord.send_message(cfg, text)

    if not dry_run:
        # Les mails ne sont "consommes" qu'apres un envoi reussi : en cas d'echec,
        # ils seront repris dans le briefing suivant.
        _write_json(state_file, {"uidvalidity": fetched.uidvalidity, "last_uid": fetched.last_uid,
                                 "updated_at": now.isoformat()})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mail-digest", description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--test-discord", action="store_true")
    group.add_argument("--test-voice", metavar="TEXTE")
    group.add_argument("--list-voices", action="store_true")
    args = parser.parse_args(argv)

    if args.dry_run:
        parts = ("imap", "claude")
    elif args.test_discord:
        parts = ("discord",)
    elif args.test_voice:
        parts = ("tts", "discord")
    elif args.list_voices:
        parts = ("tts",)
    else:
        parts = ("imap", "claude", "tts", "discord")
    try:
        cfg = load_config(parts)
    except ConfigError as exc:
        log(f"ERREUR de configuration : {exc}")
        return 1

    try:
        if args.test_discord:
            discord.send_message(cfg, "✅ mail-digest : test d'envoi Discord réussi.")
            log("message de test envoye")
            return 0
        if args.test_voice:
            for audio in tts.synthesize_all(cfg, args.test_voice):
                discord.send_voice(cfg, audio, "🔊 mail-digest : test de voix")
            log("message vocal de test envoye")
            return 0
        if args.list_voices:
            print("\n".join(tts.list_voices(cfg)))
            return 0
    except Exception as exc:
        log(f"ECHEC : {exc}")
        return 1

    started = time.time()
    last_run = cfg.state_dir / "last_run.json"
    try:
        report = run(cfg, args.dry_run)
        status = 1
    except Exception as exc:  # message deja sans secret (cf http.py, mail.py)
        log(f"ECHEC : {type(exc).__name__}: {exc}")
        report, status = {"error": f"{type(exc).__name__}: {exc}"[:500]}, 0
        if not args.dry_run and cfg.discord_bot_token and "Discord" not in str(exc):
            try:
                discord.send_message(cfg, "⚠️ Le briefing mails de ce matin a échoué. "
                                           "Les mails seront repris demain (détails dans "
                                           "journalctl -u mail-digest sur vps-outils).")
            except Exception as exc2:
                log(f"notification d'echec impossible : {exc2}")
    if not args.dry_run:
        report.update(status=status, finished_at=int(time.time()),
                      duration_seconds=round(time.time() - started, 1))
        try:
            _write_json(last_run, report)
        except OSError as exc:
            log(f"ATTENTION : ecriture de {last_run} impossible : {exc}")
    return 0 if status else 1


if __name__ == "__main__":
    sys.exit(main())
