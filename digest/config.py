"""Configuration : reglages non secrets en variables d'environnement, secrets en fichiers.

Les secrets sont lus dans SECRETS_DIR (/run/secrets, monte en lecture seule) et ne
passent jamais par l'environnement : le sous-processus Claude ne recoit ainsi que
son propre jeton (cf summarize.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    pass


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if default is None:
        raise ConfigError(f"variable d'environnement manquante : {name}")
    return default


def _env_int(name: str, default: int) -> int:
    raw = _env(name, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} doit etre un entier (recu {raw!r})") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name, "true" if default else "false").lower()
    if raw in ("1", "true", "yes", "oui", "on"):
        return True
    if raw in ("0", "false", "no", "non", "off"):
        return False
    raise ConfigError(f"{name} doit valoir true ou false (recu {raw!r})")


def _secret(secrets_dir: Path, name: str, required: bool = True) -> str:
    path = secrets_dir / name
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value = ""
    if not value and required:
        raise ConfigError(f"secret manquant ou vide : {path}")
    return value


@dataclass(frozen=True)
class Config:
    # Boite mail (IMAP, lecture seule)
    imap_host: str
    imap_port: int
    imap_user: str
    imap_password: str
    imap_folder: str
    # Selection des mails
    max_mails: int
    max_chars_per_mail: int
    max_chars_per_newsletter: int
    max_fetch_bytes: int
    first_run_hours: int
    # Claude (abonnement, via Claude Code en mode texte seul)
    claude_bin: str
    claude_model: str
    claude_timeout: int
    claude_oauth_token: str
    voice_max_chars: int
    profile: str
    score_threshold: float
    score_weights: tuple[float, float, float]  # pertinence, interet, positivite
    # Google Text-to-Speech
    tts_api_key: str
    tts_language: str
    tts_voice: str
    tts_speaking_rate: float
    # Discord (identite du bot Mayushii) : salon, ou a defaut message prive
    discord_bot_token: str
    discord_user_id: str
    discord_channel_id: str
    send_when_empty: bool
    # Savoir du jour (tellme.run), facultatif
    tellme_api_url: str
    tellme_token: str
    tellme_collections: str
    # Divers
    state_dir: Path
    timezone: str


ALL_PARTS = ("imap", "claude", "tts", "discord")


def load_config(parts=ALL_PARTS) -> Config:
    """Charge la configuration ; seuls les secrets des parties demandees sont exiges."""
    required_env = {"IMAP_HOST": "imap", "IMAP_USER": "imap"}

    def env(name):
        # Obligatoire seulement si la partie qui l'utilise est demandee.
        return _env(name, None if required_env[name] in parts else "")

    discord_user_id = _env("DISCORD_USER_ID", "")
    discord_channel_id = _env("DISCORD_CHANNEL_ID", "")
    if "discord" in parts and not (discord_user_id or discord_channel_id):
        raise ConfigError("DISCORD_CHANNEL_ID ou DISCORD_USER_ID requis")

    secrets_dir = Path(_env("SECRETS_DIR", "/run/secrets"))
    tellme_api_url = _env("TELLME_API_URL", "").rstrip("/")
    try:
        rate = float(_env("TTS_SPEAKING_RATE", "1.0"))
    except ValueError as exc:
        raise ConfigError("TTS_SPEAKING_RATE doit etre un nombre") from exc
    try:
        threshold = float(_env("DIGEST_SCORE_THRESHOLD", "5"))
        weights = tuple(float(w) for w in _env("DIGEST_SCORE_WEIGHTS", "40,35,25").split(","))
    except ValueError as exc:
        raise ConfigError("DIGEST_SCORE_THRESHOLD / DIGEST_SCORE_WEIGHTS : nombres attendus") from exc
    if len(weights) != 3 or min(weights) < 0 or sum(weights) <= 0:
        raise ConfigError("DIGEST_SCORE_WEIGHTS : trois poids (pertinence,interet,positivite)")
    return Config(
        imap_host=env("IMAP_HOST"),
        imap_port=_env_int("IMAP_PORT", 993),
        imap_user=env("IMAP_USER"),
        imap_password=_secret(secrets_dir, "imap_password", "imap" in parts),
        imap_folder=_env("IMAP_FOLDER", "INBOX"),
        max_mails=_env_int("DIGEST_MAX_MAILS", 40),
        max_chars_per_mail=_env_int("DIGEST_MAX_CHARS_PER_MAIL", 3000),
        max_chars_per_newsletter=_env_int("DIGEST_MAX_CHARS_PER_NEWSLETTER", 20000),
        max_fetch_bytes=_env_int("DIGEST_MAX_FETCH_BYTES", 512 * 1024),
        first_run_hours=_env_int("DIGEST_FIRST_RUN_HOURS", 24),
        claude_bin=_env("CLAUDE_BIN", "claude"),
        claude_model=_env("CLAUDE_MODEL", "sonnet"),
        claude_timeout=_env_int("CLAUDE_TIMEOUT", 300),
        claude_oauth_token=_secret(secrets_dir, "claude_oauth_token", "claude" in parts),
        voice_max_chars=_env_int("DIGEST_VOICE_MAX_CHARS", 4000),
        profile=_env("DIGEST_PROFILE", "un adulte vivant en France, à l'aise avec le numérique."),
        score_threshold=threshold,
        score_weights=weights,
        tts_api_key=_secret(secrets_dir, "google_tts_api_key", "tts" in parts),
        tts_language=_env("TTS_LANGUAGE", "fr-FR"),
        tts_voice=_env("TTS_VOICE", "fr-FR-Chirp3-HD-Charon"),
        tts_speaking_rate=rate,
        discord_bot_token=_secret(secrets_dir, "discord_bot_token", "discord" in parts),
        discord_user_id=discord_user_id,
        discord_channel_id=discord_channel_id,
        send_when_empty=_env_bool("DIGEST_SEND_WHEN_EMPTY", True),
        tellme_api_url=tellme_api_url,
        tellme_token=_secret(secrets_dir, "tellme_token", bool(tellme_api_url) and "claude" in parts),
        tellme_collections=_env("TELLME_COLLECTIONS", "art,geographie"),
        state_dir=Path(_env("STATE_DIR", "/state")),
        timezone=_env("TZ", "Europe/Paris"),
    )
