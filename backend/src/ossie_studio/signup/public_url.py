"""Adresse publique de l'application (ticket 8d42cd94, epic « Inscription »).

Gael : « dans la page inscription tu ajoutes le paramétrage du domaine », rangé en base
plutôt qu'écrit dans le `.env` (qu'il aurait fallu monter en écriture dans le conteneur
et qui n'aurait pris effet qu'au redémarrage).

Ordre : la valeur de la page, sinon `PUBLIC_BASE_URL` de la configuration. Elle est
posée dans la configuration en mémoire (`app.state.settings.public_base_url`) au
démarrage et à chaque enregistrement : tous ceux qui la lisent déjà (liens des mails,
URL de retour OIDC, surface MCP) la suivent sans changer leur code. La valeur d'origine
de la configuration est gardée à part pour revenir à elle quand la page est vidée.
"""

from __future__ import annotations

import re
from typing import Any

import asyncpg

ENV_KEY = "env_public_base_url"
_URL = re.compile(r"^https?://[^\s/?#]+$")


def normalized(value: str) -> str:
    return value.strip().rstrip("/")


def is_valid(value: str) -> bool:
    """Une adresse http(s) sans chemin, ni requête : `https://studio.exemple.fr`."""
    return bool(_URL.match(value))


def configured(app: Any) -> str:
    """La valeur de la configuration (PUBLIC_BASE_URL), telle qu'au démarrage."""
    if not hasattr(app.state, ENV_KEY):
        setattr(app.state, ENV_KEY, normalized(app.state.settings.public_base_url or ""))
    return str(getattr(app.state, ENV_KEY))


def apply(app: Any, page_value: str) -> str:
    """Pose l'adresse effective dans la configuration en mémoire ; la rend."""
    effective = normalized(page_value) or configured(app)
    app.state.settings.public_base_url = effective
    return effective


async def load(app: Any, conn: asyncpg.Connection) -> None:
    """Au démarrage : la valeur de la page, si elle existe, l'emporte."""
    page = await conn.fetchval("SELECT public_url FROM signup_settings WHERE id = 1")
    apply(app, str(page or ""))
