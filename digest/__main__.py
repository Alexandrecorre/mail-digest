"""Briefing vocal quotidien des mails.

    python -m digest                 passage normal (lancé chaque matin)
    python -m digest --dry-run       lit les mails et affiche le résumé : ni voix, ni
                                     Discord, état inchangé
    python -m digest --preview       essai complet envoyé sur Discord avec les mails depuis
                                     hier 0 h (même déjà traités), état inchangé
    python -m digest --draft         même fenêtre que --preview, mais affiche seulement : notes
                                     des sujets, texte du vocal et récapitulatif (relecture)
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
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import discord, tts
from .config import ConfigError, load_config
from .mail import fetch_new_mails
from .summarize import french_date, scores_message, summarize
from .tellme import fetch_card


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


def run(cfg, dry_run: bool = False, preview: bool = False) -> dict:
    tz = ZoneInfo(cfg.timezone)
    now = datetime.now(tz)
    state_file = cfg.state_dir / "state.json"
    if preview:
        # Essai : mails depuis hier 0 h, meme deja traites ; l'etat n'est ni lu ni modifie.
        yesterday = (now - timedelta(days=1)).date()
        fetched = fetch_new_mails(cfg, {}, since=datetime.combine(yesterday, dtime.min, tz))
    else:
        fetched = fetch_new_mails(cfg, _read_json(state_file))
    report = {"mails": len(fetched.mails), "omitted": fetched.omitted}
    log(f"{len(fetched.mails)} nouveau(x) mail(s) a resumer, {fetched.omitted} non detaille(s)")

    card = None
    try:
        card = fetch_card(cfg)
    except Exception as exc:  # rubrique facultative : le briefing part quand meme
        log(f"ATTENTION : savoir du jour indisponible : {type(exc).__name__}: {exc}")
    report["tellme_card"] = bool(card)

    prefix = "🧪 ESSAI — " if preview else ""
    has_mail = bool(fetched.mails or fetched.omitted)
    if not has_mail and not card:
        if dry_run:
            print("(aucun nouveau mail)")
        elif cfg.send_when_empty or preview:
            discord.send_message(cfg, f"{prefix}☀️ Briefing du {french_date(now)} : aucun nouveau mail.")
            log("message 'aucun mail' envoye")
    else:
        briefing, meta = summarize(cfg, fetched.mails, fetched.omitted, now, tz, card)
        report.update(voice_chars=len(briefing.voice), recap_chars=len(briefing.recap), **meta)
        log(f"resume obtenu (vocal {len(briefing.voice)} caracteres, ecrit "
            f"{len(briefing.recap)}, modele {meta['model']})")
        # Structure du briefing : 1. vocal, 2. autres mails, 3. tous les sujets et leurs notes.
        day = french_date(now)
        recap = briefing.recap or ("Rien à signaler dans vos autres mails." if has_mail
                                   else "Aucun nouveau mail.")
        texts = [f"{prefix}📬 **Vos mails — {day}**\n\n{recap}"]
        scores = scores_message(briefing, cfg.score_threshold)
        if scores:
            texts.append(f"{prefix}📊 **Sujets des newsletters — {day}**\n{scores}")
        if dry_run or preview:  # lancement manuel seulement : jamais de contenu au journal
            print("\n=== VOCAL ===\n" + (briefing.voice or "(ni sujet retenu ni savoir du jour : pas de vocal)"))
            for text in texts:
                print(f"\n=== MESSAGE ===\n{text}")
            print()
        if not dry_run:
            # Synthese avant tout envoi : si elle echoue, rien n'est envoye a moitie.
            voices = tts.synthesize_all(cfg, briefing.voice) if briefing.voice else []
            if voices:
                caption = f"{prefix}🎧 Briefing du {day}"
                discord.send_message(cfg, caption)
                for i, audio in enumerate(voices, 1):
                    suffix = f" ({i}/{len(voices)})" if len(voices) > 1 else ""
                    discord.send_voice(cfg, audio, caption + suffix)
            log(f"{len(voices)} message(s) vocal(aux) envoye(s)")
            for text in texts:
                discord.send_message(cfg, text)

    if not dry_run and not preview:
        # Les mails ne sont "consommes" qu'apres un envoi reussi : en cas d'echec,
        # ils seront repris dans le briefing suivant.
        _write_json(state_file, {"uidvalidity": fetched.uidvalidity, "last_uid": fetched.last_uid,
                                 "updated_at": now.isoformat()})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mail-digest", description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--preview", action="store_true")
    group.add_argument("--draft", action="store_true")
    group.add_argument("--test-discord", action="store_true")
    group.add_argument("--test-voice", metavar="TEXTE")
    group.add_argument("--list-voices", action="store_true")
    args = parser.parse_args(argv)

    if args.dry_run or args.draft:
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

    dry_run = args.dry_run or args.draft
    window = args.preview or args.draft
    started = time.time()
    last_run = cfg.state_dir / "last_run.json"
    try:
        report = run(cfg, dry_run, window)
        status = 1
    except Exception as exc:  # message deja sans secret (cf http.py, mail.py)
        log(f"ECHEC : {type(exc).__name__}: {exc}")
        report, status = {"error": f"{type(exc).__name__}: {exc}"[:500]}, 0
        if not dry_run and not window and cfg.discord_bot_token and "Discord" not in str(exc):
            try:
                discord.send_message(cfg, "⚠️ Le briefing mails de ce matin a échoué. "
                                           "Les mails seront repris demain (détails dans "
                                           "journalctl -u mail-digest sur vps-outils).")
            except Exception as exc2:
                log(f"notification d'echec impossible : {exc2}")
    if not dry_run and not window:
        report.update(status=status, finished_at=int(time.time()),
                      duration_seconds=round(time.time() - started, 1))
        try:
            _write_json(last_run, report)
        except OSError as exc:
            log(f"ATTENTION : ecriture de {last_run} impossible : {exc}")
    return 0 if status else 1


if __name__ == "__main__":
    sys.exit(main())
