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


def setup_logging() -> None:
    """Configure structlog : JSON hors terminal, rendu lisible en console."""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(message)s")
    protect_http_logs()
    renderer: structlog.typing.Processor
    if sys.stderr.isatty():
        renderer = structlog.dev.ConsoleRenderer()
    else:
        renderer = structlog.processors.JSONRenderer()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            # Copie en base, quand l'administrateur l'a activée (08/12/2026) : l'événement
            # tel qu'il va sortir sur stdout.
            logsink.tap,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )
