"""Ce qu'une session « OpenAI et compatibles » emporte pour parler au modèle (ticket a9f3cfea) :
son propre client, et la coupure du traçage du SDK.

**Un client par session** (décision 1) : l'adresse de la connexion, la clé retenue pour la
personne, l'en-tête d'identité que la connexion nomme. Jamais le client par défaut du SDK
(`set_default_openai_key`, `set_default_openai_client`) ni une variable d'environnement : ce
sont des réglages du processus, donc partagés entre toutes les personnes.

Le client d'OpenAI lit pourtant, de lui-même, l'environnement du serveur : `OPENAI_ORG_ID`,
`OPENAI_PROJECT_ID` et surtout `OPENAI_CUSTOM_HEADERS`, dont un `Authorization` **remplaçait
la clé de la personne** (constaté avec le faux service). Les arguments du constructeur ne
permettent pas de l'en empêcher : chaque requête est donc refaite au point d'émission
(`_SessionHeaders`), sur une liste blanche d'en-têtes, avec la clé et l'identité de la
session posées en dernier. Ainsi, quoi que porte l'environnement du serveur, rien n'en part.

**Traçage coupé** (décision 3) : par défaut, le SDK envoie à OpenAI la trace de chaque
échange (messages, appels d'outils), avec la clé `OPENAI_API_KEY` du serveur s'il y en a
une. Rien ne doit partir chez OpenAI quand la connexion est Mammouth, la passerelle ou un
serveur interne. Coupé deux fois : à chaque exécution (`run_config`), et pour tout le
processus (`disable_tracing`, aucun processeur de traces) — ce dernier réglage est global,
mais il ne porte rien de propre à une personne.
"""

from __future__ import annotations

import re

import httpx2
from agents import RunConfig, set_trace_processors, set_tracing_disabled
from openai import AsyncOpenAI

from ossie_studio.companions.runtime import SessionSpec

# Reprises d'un appel refusé ou sans réponse : comme pour Claude, le volet ne doit pas rester
# muet des minutes devant une adresse injoignable.
MAX_RETRIES = 2
# Une réponse peut être longue à venir (modèle lent, file d'attente de la passerelle), la
# connexion non.
TIMEOUT = httpx2.Timeout(300.0, connect=10.0)

# Les en-têtes qui peuvent partir vers la connexion : ceux du protocole et ceux que le client
# pose pour se décrire (`x-stainless-*`). Tout autre en-tête est retiré, d'où qu'il vienne.
_PROTOCOL_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-length",
        "content-type",
        "host",
        "user-agent",
        "transfer-encoding",
        "idempotency-key",
    }
)
_CLIENT_PREFIX = "x-stainless-"

# Comme pour Claude (`claude_options.py`) : un nom d'en-tête ordinaire, et une valeur sans
# espace ni retour à la ligne, vérifiés ici, au point d'injection.
_HEADER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
_HEADER_VALUE = re.compile(r"^[\x21-\x7e]{1,320}$")


def identity_header(spec: SessionSpec) -> dict[str, str]:
    """`{nom: valeur}` de l'en-tête d'identité, ou vide si la connexion n'en nomme aucun.
    Lève `ValueError` sur une valeur qui pourrait ajouter un en-tête."""
    connection = spec.connection
    if connection is None or not connection.identity_header:
        return {}
    name, value = connection.identity_header.lower(), connection.identity_value
    if not _HEADER_NAME.fullmatch(name) or not _HEADER_VALUE.fullmatch(value):
        raise ValueError("companion_openai_identity_header_invalid")
    return {name: value}


class _SessionHeaders:
    """Crochet de requête du client HTTP de la session : liste blanche, puis la clé et
    l'identité de la session. Un crochet et non un transport : le client HTTP route une
    requête vers un mandataire par un autre transport, le crochet vaut pour toutes."""

    def __init__(self, key: str, identity: dict[str, str]) -> None:
        self._authorization = f"Bearer {key}"
        self._identity = identity

    async def __call__(self, request: httpx2.Request) -> None:
        for name in list(request.headers.keys()):
            lowered = name.lower()
            if lowered not in _PROTOCOL_HEADERS and not lowered.startswith(_CLIENT_PREFIX):
                del request.headers[name]
        request.headers["authorization"] = self._authorization
        request.headers.update(self._identity)


def session_client(spec: SessionSpec) -> AsyncOpenAI:
    """Le client de CETTE session (à fermer avec elle). Lève `ValueError` si la session n'a
    pas de connexion ou si son en-tête d'identité est irrecevable."""
    connection = spec.connection
    if connection is None or not spec.model:
        raise ValueError("companion_openai_connection_missing")
    key = spec.provider_token.reveal()
    identity = identity_header(spec)
    http = httpx2.AsyncClient(
        timeout=TIMEOUT,
        # Aucune redirection suivie : elle emporterait le message de la personne et son
        # identité vers une autre adresse que celle de la connexion.
        follow_redirects=False,
        event_hooks={"request": [_SessionHeaders(key, identity)]},
    )
    return AsyncOpenAI(
        base_url=connection.base_url,
        api_key=key,
        max_retries=MAX_RETRIES,
        http_client=http,
        default_headers=identity,
    )


def run_config() -> RunConfig:
    """Les réglages d'une exécution : traçage coupé, rien de sensible dans une trace."""
    return RunConfig(
        tracing_disabled=True,
        trace_include_sensitive_data=False,
        workflow_name="ossie-companion",
    )


def disable_tracing() -> None:
    """Aucun processeur de traces dans le processus, traçage éteint : même une exécution
    qui oublierait `run_config` n'exporterait rien."""
    set_trace_processors([])
    set_tracing_disabled(True)
