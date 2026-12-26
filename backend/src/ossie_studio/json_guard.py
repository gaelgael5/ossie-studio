"""Refus des nombres non finis (`NaN`, `Infinity`, `-Infinity`) à la lecture du JSON.

Décision de Gael (ticket c2fd0ee1) : refusés **pour toute l'API, dès la lecture du
corps**. Ces littéraux ne sont pas du JSON, mais `json.loads` (Starlette, donc FastAPI)
et `pydantic_core.from_json` (surface MCP) les acceptent ; un tel nombre passait les
validations (`nan` est un `float`, aucune borne ne l'arrête), s'écrivait `.nan` dans un
fichier du dépôt puis revenait `null` partout, sans signalement. Le navigateur ne les
envoie jamais (`JSON.stringify` écrit `null`) : seuls des scripts et des agents sont
concernés.

Alternative écartée : un contrôle par domaine (`check_object` de la cartographie le fait
déjà pour les fichiers venus de Git, ticket c2fd0ee1 du 8/12) — chaque nouvelle route
l'aurait oublié. Le refus est posé ici, une fois, devant toutes les routes et la surface
MCP ; les contrôles par domaine restent pour ce qui arrive par Git.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ossie_studio.body_limit import body_limit, is_json_body

# Type du problème rendu sous `invalid_request` (format du ticket c8d91e9d), à côté du
# `json_invalid` de FastAPI : même famille de refus (le corps n'est pas du JSON valide).
NON_FINITE_PROBLEM = "json_number_not_finite"
# Un corps trop imbriqué pour être analysé (défaut D15 de la campagne du 24/12/2026) :
# l'analyseur épuise la pile de Python (`RecursionError`), qui n'est pas une `ValueError` ;
# elle montait jusqu'au client en erreur 500. Même famille de refus, sous son nom.
TOO_DEEP_PROBLEM = "json_too_deep"
# Code JSON-RPC « Parse error » : la surface MCP garde le format de son protocole.
_JSONRPC_PARSE_ERROR = -32700
_MCP_PREFIX = "/mcp"
_METHODS_WITH_BODY = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Recherche rapide avant l'analyse : un corps qui n'a rien de tout cela n'est pas analysé
# une seconde fois. Filtre large, volontairement : `e` suivi de trois chiffres se trouve
# aussi dans un UUID ou un texte (`3e487…`), et ce corps-là est alors relu — le coût
# d'une analyse, jamais un refus à tort (l'analyse tranche). Outre les littéraux, un
# nombre qui dépasse le plus grand `float` (`1e999`, ou plus de 308 chiffres) est lu
# `inf` par les deux analyseurs : c'est le même Infinity, écrit autrement.
_SUSPECT = re.compile(rb"NaN|Infinity|[eE]\+?\d{3,}|\d{309,}")


class _NonFinite(ValueError):
    """Un nombre non fini rencontré par l'analyseur."""


def _refuse_constant(name: str) -> Any:
    raise _NonFinite(name)


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NonFinite(text)
    return value


def json_refusal(text: str | bytes) -> str | None:
    """Le type du problème d'un JSON à refuser dès la lecture : un nombre non fini hors
    d'une chaîne (`NON_FINITE_PROBLEM`), ou une imbrication que l'analyse n'a pas pu
    suivre (`TOO_DEEP_PROBLEM`) ; None sinon. Un texte illisible rend None (son refus
    appartient à l'analyseur qui le lira), sauf si l'analyse rencontre un nombre non fini
    avant l'erreur : le refus nommé vaut aussi bien. Ne lève jamais."""
    raw = text.encode("utf-8") if isinstance(text, str) else text
    if not _SUSPECT.search(raw):
        return None
    try:
        json.loads(raw, parse_constant=_refuse_constant, parse_float=_finite_float)
    except _NonFinite:
        return NON_FINITE_PROBLEM
    except ValueError:  # JSON illisible ou encodage inconnu (UnicodeDecodeError compris)
        return None
    except RecursionError:
        return TOO_DEEP_PROBLEM
    return None


def has_non_finite_number(text: str | bytes) -> bool:
    """Vrai si le JSON contient un nombre non fini hors d'une chaîne (`json_refusal`).
    Ne lève jamais : un JSON trop imbriqué pour être analysé rend faux."""
    return json_refusal(text) == NON_FINITE_PROBLEM


def non_finite_problem(field: str = "", kind: str = NON_FINITE_PROBLEM) -> dict[str, str]:
    """Le problème rendu sous `invalid_request` ; `field` nomme un champ de formulaire qui
    porte du JSON (imports), vide pour le corps entier ; `kind` : le type rendu par
    `json_refusal`."""
    return {"field": field, "type": kind}


_MCP_MESSAGES = {
    NON_FINITE_PROBLEM: "Parse error: NaN, Infinity and -Infinity are not valid JSON numbers",
    TOO_DEEP_PROBLEM: "Parse error: JSON nested too deeply",
}


def _refusal(path: str, kind: str = NON_FINITE_PROBLEM) -> JSONResponse:
    if path == _MCP_PREFIX or path.startswith(f"{_MCP_PREFIX}/"):
        error = {"code": _JSONRPC_PARSE_ERROR, "message": _MCP_MESSAGES[kind]}
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": error}, status_code=400)
    # 422 et `invalid_request`, comme les autres refus de forme du corps (ticket c8d91e9d).
    return JSONResponse(
        {"error": "invalid_request", "error_args": {"problems": [non_finite_problem("", kind)]}},
        status_code=422,
    )


class NonFiniteJsonGuard:
    """Middleware ASGI : lit le corps JSON d'une requête, le refuse s'il porte un nombre
    non fini, sinon le rend tel quel à la suite de la pile (relu morceau pour morceau
    à l'identique). Seul un corps borné par `BodySizeLimit`, posé devant, est gardé ici :
    un corps sans limite (`STREAMED_PATHS`) est rendu à sa route sans être lu, quel que
    soit son type déclaré (ticket a824c514). Posé à l'extérieur pour couvrir aussi
    `/mcp`, que la garde MCP aiguille avant le routeur de l'IHM."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") not in _METHODS_WITH_BODY
            or not is_json_body(scope)
            # Sans limite de taille, rien n'est gardé en mémoire : ce corps part en flux
            # vers sa route, qui ne le lit pas comme du JSON (aucun nombre à contrôler).
            or body_limit(scope) is None
        ):
            await self.app(scope, receive, send)
            return
        messages: list[Message] = []
        body = bytearray()
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                break
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        refused = json_refusal(bytes(body))
        if refused is not None:
            await _refusal(scope.get("path", ""), refused)(scope, receive, send)
            return
        await self.app(scope, _replay(messages, receive), send)


def _replay(messages: list[Message], receive: Receive) -> Receive:
    """Rend d'abord les messages déjà lus, puis passe la main au flux d'origine (fin de
    connexion)."""
    pending = list(messages)

    async def replayed() -> Message:
        if pending:
            return pending.pop(0)
        return await receive()

    return replayed
