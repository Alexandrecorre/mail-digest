# Briefing vocal des mails : Python (bibliotheque standard seulement) + Claude Code.
FROM python:3.15-slim

# Claude Code, binaire natif telecharge depuis la source officielle et verifie par
# une empreinte EPINGLEE ICI (et non lue dans le manifeste du meme serveur).
# Bump : nouvelle version + checksum de "linux-x64" dans
#   https://downloads.claude.ai/claude-code-releases/<version>/manifest.json
ARG CLAUDE_CODE_VERSION=2.1.347
ARG CLAUDE_CODE_SHA256=4e4eea994ca6eb684ac161b897e1871aa286d900b57cd7a0a813c96cdc394fb9

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    curl -fsSL -o /usr/local/bin/claude \
      "https://downloads.claude.ai/claude-code-releases/${CLAUDE_CODE_VERSION}/linux-x64/claude"; \
    echo "${CLAUDE_CODE_SHA256}  /usr/local/bin/claude" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/claude; \
    apt-get purge -y curl; apt-get autoremove -y; rm -rf /var/lib/apt/lists/*

# Utilisateur non root (meme uid que les autres applis de l'infra).
RUN useradd --uid 10001 --create-home --home-dir /home/app --shell /usr/sbin/nologin app

WORKDIR /app
COPY digest/ /app/digest/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DISABLE_AUTOUPDATER=1 \
    STATE_DIR=/state \
    SECRETS_DIR=/run/secrets \
    TZ=Europe/Paris

USER 10001:10001
ENTRYPOINT ["python", "-m", "digest"]
