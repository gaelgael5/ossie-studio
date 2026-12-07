"""Lecture des modèles qu'une connexion annonce (`GET /v1/models`, ticket 4c851115).

C'est le bouton « Tester » de l'écran des connexions : il lit la liste avec la clé
saisie (ou la clé commune enregistrée), pour que l'administrateur y coche les modèles
autorisés. L'appel part du serveur, vers une adresse que l'administrateur a saisie ;
les adresses internes à la stack (`http://litellm:4000`) sont normales ici.

L'authentification dépend du protocole :

- `anthropic` : en-têtes `x-api-key` et `anthropic-version`, sur `<adresse>/v1/models`
  (le moteur Claude ajoute de même `/v1/messages`). La liste est paginée
  (`has_more`, `last_id`, `after_id`) ;
- `openai` : `Authorization: Bearer`, sur `<adresse>/models` — l'adresse d'un service
  compatible OpenAI porte d'ordinaire son « /v1 », comme celle que reçoit le SDK OpenAI.

Les deux répondent `{"data": [{"id": ...}, ...]}` ; Anthropic ajoute `display_name`.

Ni la clé ni aucun en-tête d'autorisation ne sont journalisés ; une erreur dit ce qui
s'est passé (clé refusée, injoignable, délai dépassé, liste illisible), jamais la clé.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog

from ossie_studio.companions.connections import ANTHROPIC

log = structlog.get_logger(__name__)

ANTHROPIC_VERSION = "2023-06-01"
# La page la plus longue qu'Anthropic accepte, et un plafond de pages : au-delà, la
# liste lue jusque-là est rendue.
ANTHROPIC_PAGE = 1000
MAX_PAGES = 10
# Une liste de modèles fait quelques centaines de kilo-octets au plus : au-delà, la
# réponse est abandonnée plutôt que lue.
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_MODELS = 5000

# Issues d'une lecture qui échoue (codes d'erreur de l'API, `errors.py`).
KEY_REFUSED = "companion_connection_key_refused"
UNREACHABLE = "companion_connection_unreachable"
TIMEOUT = "companion_connection_timeout"
MODELS_UNAVAILABLE = "companion_connection_models_unavailable"


class ModelsProbeError(Exception):
    """La liste n'a pas pu être lue ; `code` dit pourquoi, `status` le statut HTTP reçu
    (0 : aucune réponse)."""

    def __init__(self, code: str, status: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class AnnouncedModel:
    id: str
    # Le nom affiché par le fournisseur, s'il en donne un (Anthropic) ; sinon vide.
    display_name: str = ""


def models_url(protocol: str, base_url: str) -> str:
    return f"{base_url}/v1/models" if protocol == ANTHROPIC else f"{base_url}/models"


def auth_headers(protocol: str, key: str | None) -> dict[str, str]:
    if protocol == ANTHROPIC:
        headers = {"anthropic-version": ANTHROPIC_VERSION}
        if key:
            headers["x-api-key"] = key
        return headers
    return {"Authorization": f"Bearer {key}"} if key else {}


async def list_models(
    client_factory: Callable[[], httpx.AsyncClient],
    protocol: str,
    base_url: str,
    key: str | None,
) -> list[AnnouncedModel]:
    """Les modèles annoncés, triés par identifiant ; lève `ModelsProbeError`."""
    url = models_url(protocol, base_url)
    headers = {"Accept": "application/json", **auth_headers(protocol, key)}
    found: dict[str, AnnouncedModel] = {}
    after = ""
    async with client_factory() as client:
        for _ in range(MAX_PAGES):
            params = {"limit": str(ANTHROPIC_PAGE)} if protocol == ANTHROPIC else {}
            if after:
                params["after_id"] = after
            page = await _get_json(client, url, headers, params)
            for model in _models_of(page):
                found.setdefault(model.id, model)
            after = _next_cursor(protocol, page)
            if not after or len(found) >= MAX_MODELS:
                break
    log.info(
        "companion_connection_models_listed",
        protocol=protocol,
        host=urlsplit(base_url).hostname,
        count=len(found),
    )
    return sorted(found.values(), key=lambda m: m.id.lower())[:MAX_MODELS]


async def _get_json(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], params: dict[str, str]
) -> Any:
    host = urlsplit(url).hostname
    try:
        async with client.stream("GET", url, headers=headers, params=params) as response:
            status = response.status_code
            if status in (401, 403):
                log.info("companion_connection_key_refused", host=host, status=status)
                raise ModelsProbeError(KEY_REFUSED, status)
            if status != 200:
                log.info("companion_connection_models_unavailable", host=host, status=status)
                raise ModelsProbeError(MODELS_UNAVAILABLE, status)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    log.info("companion_connection_models_too_large", host=host)
                    raise ModelsProbeError(MODELS_UNAVAILABLE, status)
    except httpx.TimeoutException:
        log.info("companion_connection_timeout", host=host)
        raise ModelsProbeError(TIMEOUT) from None
    except httpx.TransportError as exc:
        log.info("companion_connection_unreachable", host=host, error=type(exc).__name__)
        raise ModelsProbeError(UNREACHABLE) from None
    try:
        return json.loads(bytes(body))
    except ValueError:
        log.info("companion_connection_models_unreadable", host=host)
        raise ModelsProbeError(MODELS_UNAVAILABLE, 200) from None


def _models_of(page: Any) -> list[AnnouncedModel]:
    """Les modèles d'une page ; une réponse sans liste `data` est illisible."""
    data = page.get("data") if isinstance(page, dict) else None
    if not isinstance(data, list):
        raise ModelsProbeError(MODELS_UNAVAILABLE, 200)
    models: list[AnnouncedModel] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        name = item.get("display_name")
        models.append(
            AnnouncedModel(model_id.strip(), name.strip() if isinstance(name, str) else "")
        )
    return models


def _next_cursor(protocol: str, page: Any) -> str:
    """La page suivante d'Anthropic ; vide : c'était la dernière."""
    if protocol != ANTHROPIC or not isinstance(page, dict) or page.get("has_more") is not True:
        return ""
    last = page.get("last_id")
    return last if isinstance(last, str) else ""
