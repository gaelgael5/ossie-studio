from __future__ import annotations

import logging
import re
import sys

import structlog

from ossie_studio import logsink

# Paramètres d'adresse qui portent un secret : le jeton de flux GitLab (ticket ccb505f1)
# ne s'envoie que dans l'adresse (`?feed_token=…`), et httpx journalise chaque requête
# avec son adresse complète.
_SECRET_QUERY = re.compile(r"(?i)\b(feed_token|private_token|access_token)=[^&\s\"']+")
_HTTP_LOGGERS = ("httpx", "httpcore")


def redact_url_secrets(text: str) -> str:
    """Le texte, avec la valeur de chaque paramètre secret d'adresse remplacée par ***."""
    return _SECRET_QUERY.sub(lambda m: f"{m.group(1)}=***", text)


class _UrlSecretFilter(logging.Filter):
    """Masque les jetons passés dans l'adresse avant qu'une ligne de journal ne parte."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact_url_secrets(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def protect_http_logs() -> None:
    """Pose (une seule fois) le masque des jetons d'adresse sur les journaux des clients
    HTTP. Appelé par `setup_logging` et par la forge qui envoie un jeton dans l'adresse."""
    for name in _HTTP_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _UrlSecretFilter) for f in logger.filters):
            logger.addFilter(_UrlSecretFilter())


# L'adresse d'une page publique de contrat porte le secret du lien (ticket a5207031) : il ne
# doit figurer dans aucun journal du serveur. Uvicorn écrit l'adresse de chaque requête
# dans son journal d'accès. Le lien d'un cliché de diagramme (ticket 713ea657) de même : son
# GUID suffit à ouvrir l'image.
_PUBLIC_LINK = re.compile(r"(/public/(?:contrats|cliches)/)[^/?#\s\"']+")
_ACCESS_LOGGERS = ("uvicorn.access", "uvicorn.error")


def redact_public_links(text: str) -> str:
    """Le texte, avec le secret de chaque adresse de page publique remplacé par ***."""
    return _PUBLIC_LINK.sub(r"\1***", text)


class _PublicLinkFilter(logging.Filter):
    """Masque le secret des pages publiques dans le message et dans chacun de ses
    arguments. Les arguments gardent leur forme : le format d'accès d'uvicorn les
    déballe un à un (client, méthode, adresse, version, statut)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_public_links(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_public_links(a) if isinstance(a, str) else a for a in record.args
            )
        return True


def protect_access_logs() -> None:
    """Pose (une seule fois) le masque des secrets de lien public sur les journaux
    d'uvicorn."""
    for name in _ACCESS_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _PublicLinkFilter) for f in logger.filters):
            logger.addFilter(_PublicLinkFilter())


def setup_logging() -> None:
    """Configure structlog : JSON hors terminal, rendu lisible en console."""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(message)s")
    protect_http_logs()
    protect_access_logs()
    renderer: structlog.typing.Processor
    # Ticket 80ff1256 : hors terminal, la pile d'un `log.exception` est mise en texte dans
    # l'événement (clé `exception`) avant la copie en base et le rendu JSON ; sans ce
    # processeur, la ligne ne portait que `"exc_info": true`. En terminal,
    # `ConsoleRenderer` met lui-même la pile en forme.
    formatting: list[structlog.typing.Processor] = []
    if sys.stderr.isatty():
        renderer = structlog.dev.ConsoleRenderer()
    else:
        formatting = [structlog.processors.format_exc_info]
        renderer = structlog.processors.JSONRenderer()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            *formatting,
            # Copie en base, quand l'administrateur l'a activée (08/12/2026) : l'événement
            # tel qu'il va sortir sur stdout.
            logsink.tap,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )
