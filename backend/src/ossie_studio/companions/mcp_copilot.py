"""Ce que le moteur Copilot reçoit pour les MCP supplémentaires (ticket e1c4c9ae).

`with_external_mcp` enveloppe `copilot.session_options` : les options d'une session sans
MCP supplémentaire sont exactement celles d'avant, et le MCP d'Ossie-studio (`ossie`)
n'est jamais remplacé ni modifié. Pour chaque MCP supplémentaire de la session
(`SessionSpec.extra_mcp`, déjà filtré par `mcp_session.py`) :

- un serveur **HTTP distant** de plus dans `mcp.servers`, sous son nom de session, avec
  l'accès de la personne en en-tête et, comme liste d'outils, **les seuls outils
  cochés** par l'administrateur (jamais « * ») ;
- le contrôle des permissions revérifie chaque appel : outil non coché, refusé, même si
  le moteur ou le serveur le présente ; sinon la décision revient à `spec.confirm`
  (lecture seule marquée par l'administrateur : oui ; le reste : confirmation dans le
  volet). Tout ce qui ne vient pas d'un MCP supplémentaire connu de la session repart
  vers le contrôle d'origine, qui ne laisse passer que les outils d'Ossie-studio.

- quand un de ces MCP refuse l'accès en cours de session, le moteur demande un jeton à
  son hôte (`mcp.on_auth_request`) : un jeton renouvelé pour une connexion OAuth, une
  annulation sinon (`external_auth_handler`).

L'indication « lecture seule » que le serveur donne d'un outil (`request.read_only`)
n'est pas lue : elle n'est pas fiable.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import structlog
from copilot.rpc import PermissionDecisionApproveOnce, PermissionDecisionReject

from ossie_studio.companions.mcp_net import url_key
from ossie_studio.companions.mcp_session import external_instructions
from ossie_studio.companions.runtime import (
    Confirmer,
    ExternalMcp,
    ExternalToolRequest,
    SessionSpec,
)

log = structlog.get_logger(__name__)

OptionsBuilder = Callable[[SessionSpec], dict[str, Any]]
PermissionHandler = Callable[[Any, Any], Awaitable[Any]]
AuthHandler = Callable[[Any, Any], Awaitable[dict[str, Any]]]


def server_config(server: ExternalMcp) -> dict[str, Any]:
    """Déclaration du serveur pour le moteur : HTTP distant, outils cochés seulement."""
    config: dict[str, Any] = {
        "type": "http",
        "url": server.url,
        "tools": sorted(server.tools),
    }
    if server.token is not None:
        config["headers"] = {"Authorization": f"Bearer {server.token.reveal()}"}
    return config


def external_permission_handler(
    base: PermissionHandler, confirm: Confirmer, servers: Mapping[str, ExternalMcp]
) -> PermissionHandler:
    async def on_request(request: Any, invocation: Any) -> Any:
        name = getattr(request, "server_name", None)
        server = servers.get(name) if isinstance(name, str) else None
        if getattr(request, "kind", None) != "mcp" or server is None:
            return await base(request, invocation)
        tool = str(request.tool_name).removeprefix(f"{server.name}-")
        if tool not in server.tools:
            return PermissionDecisionReject(
                feedback="This tool is not allowed by the Ossie-studio administrator."
            )
        ask = ExternalToolRequest(
            tool,
            dict(request.args or {}),
            str(request.tool_call_id or f"{server.name}-{tool}"),
            server=server.name,
        )
        if await confirm(ask):
            return PermissionDecisionApproveOnce()
        return PermissionDecisionReject(feedback="The user refused this call.")

    return on_request


def external_auth_handler(servers: Mapping[str, ExternalMcp]) -> AuthHandler:
    """Réponse au moteur quand un MCP lui refuse l'accès en cours de session et qu'il
    demande un jeton à son hôte (`mcp.on_auth_request` du SDK).

    Pour un MCP supplémentaire branché par OAuth, on redonne un jeton **renouvelé** (le
    jeton de renouvellement gardé côté serveur) ; jamais de parcours interactif d'ici.
    Dans tous les autres cas — serveur inconnu de la session, accès par jeton saisi,
    adresse qui n'est pas celle du MCP branché, renouvellement impossible — la demande
    est annulée : le moteur fait sans ce MCP, la session continue."""

    async def on_auth_request(request: Any, _context: Any) -> dict[str, Any]:
        cancelled: dict[str, Any] = {"kind": "cancelled"}
        if not isinstance(request, Mapping):
            return cancelled
        name, url = request.get("serverName"), request.get("serverUrl")
        server = servers.get(name) if isinstance(name, str) else None
        if server is None or server.renew is None or not isinstance(url, str):
            return cancelled
        if url_key(url) != url_key(server.url):
            # Le jeton d'une personne ne part que vers le MCP pour lequel il a été
            # obtenu.
            log.warning("companion_mcp_auth_request_refused", server=server.name)
            return cancelled
        try:
            token = await server.renew()
        except Exception as exc:
            log.warning("companion_mcp_auth_renew_failed", server=name, error=type(exc).__name__)
            return cancelled
        if token is None:
            return cancelled
        return {"kind": "token", "accessToken": token.reveal(), "tokenType": "Bearer"}

    return on_auth_request


def with_external_mcp(build: OptionsBuilder) -> OptionsBuilder:
    """Ajoute aux options d'une session ses MCP supplémentaires (voir le module)."""

    @functools.wraps(build)
    def session_options(spec: SessionSpec) -> dict[str, Any]:
        options = build(spec)
        declared: dict[str, Any] = options["mcp"]["servers"]
        added: dict[str, ExternalMcp] = {}
        for server in spec.extra_mcp:
            # Un nom déjà pris — celui du MCP d'Ossie-studio en premier lieu — n'est
            # jamais remplacé ; un MCP sans outil coché n'est pas branché.
            if server.name in declared or server.name in added or not server.tools:
                continue
            added[server.name] = server
        if not added:
            return options
        for name, server in added.items():
            declared[name] = server_config(server)
        # Un MCP qui refuse l'accès en cours de session : jeton renouvelé pour une
        # connexion OAuth, demande annulée sinon (jamais laissée sans réponse).
        options["mcp"].setdefault("on_auth_request", external_auth_handler(added))
        permissions = options["permissions"]
        options["permissions"] = {
            **permissions,
            "on_request": external_permission_handler(
                permissions["on_request"], spec.confirm, added
            ),
        }
        message = options["system_message"]
        options["system_message"] = {
            **message,
            "content": f"{message['content']}\n\n{external_instructions(list(added.values()))}",
        }
        return options

    return session_options
