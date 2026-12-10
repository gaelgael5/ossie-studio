"""Faux serveurs pour éprouver le vrai programme Claude Code (ticket 9ab86ed6).

- `FakeAnthropic` parle le protocole Anthropic (`POST /v1/messages`, en flux SSE) et
  garde chaque requête reçue (en-têtes et corps) : c'est lui qui montre quelle clé, quel
  en-tête d'identité, quel modèle et quels outils le moteur envoie réellement. Un tour
  dont le dernier message de la personne contient `CALL <outil> <json>` reçoit une
  demande d'outil, puis une réponse texte qui recopie le résultat de l'outil.
- `fake_mcp_app` est un serveur MCP minimal (Streamable HTTP) avec un outil de lecture
  annoté `readOnlyHint` et un outil d'écriture, qui note l'en-tête `Authorization` reçu.

Aucun des deux ne touche au réseau extérieur : tout écoute sur 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port


@asynccontextmanager
async def serving(app: ASGIApp, lifespan: str = "auto") -> AsyncIterator[str]:
    """Sert `app` sur un port libre le temps du bloc ; rend son adresse. `lifespan="off"` :
    pour l'application déjà démarrée par la fixture `app` (pas de second démarrage)."""
    port = free_port()
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", lifespan=lifespan
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 — uvicorn n'offre pas d'événement « démarré »
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def _event(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n"


def _start(model: str) -> str:
    message = {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return _event("message_start", {"type": "message_start", "message": message})


def _end(stop_reason: str) -> Iterator[str]:
    yield _event(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 1},
        },
    )
    yield _event("message_stop", {"type": "message_stop"})


def _text_stream(model: str, text: str) -> Iterator[str]:
    yield _start(model)
    yield _event(
        "content_block_start",
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    )
    yield _event(
        "content_block_delta",
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
    )
    yield _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield from _end("end_turn")


def _tool_stream(model: str, name: str, arguments: dict[str, Any], call_id: str) -> Iterator[str]:
    yield _start(model)
    block = {"type": "tool_use", "id": call_id, "name": name, "input": {}}
    yield _event(
        "content_block_start", {"type": "content_block_start", "index": 0, "content_block": block}
    )
    delta = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
    yield _event("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta})
    yield _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield from _end("tool_use")


def _blocks(messages: list[dict[str, Any]], role: str, kind: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if message.get("role") != role:
            continue
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        found.extend(b for b in content if b.get("type") == kind)
    return found


def _pending_call(messages: list[dict[str, Any]]) -> str | None:
    """Le dernier « CALL … » de la personne, s'il n'a pas encore reçu sa demande d'outil.
    Compté sur toute la conversation (un « CALL », une demande) : le moteur fusionne les
    messages qui se suivent et y déplace le texte de la personne après les résultats."""
    calls = [b["text"] for b in _blocks(messages, "user", "text") if "CALL " in b["text"]]
    asked = _blocks(messages, "assistant", "tool_use")
    if len(calls) <= len(asked):
        return None
    return calls[-1].partition("CALL ")[2].strip()


def _last_tool_result(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    results = _blocks(messages, "user", "tool_result")
    return results[-1] if results else None


@dataclass
class FakeAnthropic:
    """Faux service au protocole Anthropic ; `refuse` : (statut, type, message) à rendre
    à chaque requête au lieu d'une réponse (clé refusée, plafond atteint…)."""

    requests: list[dict[str, Any]] = field(default_factory=list)
    refuse: tuple[int, str, str] | None = None
    reply: str = "pong"

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{path:path}", self._handle, methods=["GET", "POST"])])

    async def _handle(self, request: Request) -> Response:
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        self.requests.append(
            {"path": request.url.path, "headers": dict(request.headers), "body": body}
        )
        if self.refuse is not None:
            status, kind, text = self.refuse
            error = {"type": "error", "error": {"type": kind, "message": text}}
            return JSONResponse(error, status_code=status)
        if request.url.path != "/v1/messages" or not body.get("stream"):
            return JSONResponse({"type": "error", "error": {"type": "not_found_error"}}, 404)
        return StreamingResponse(self._stream(body), media_type="text/event-stream")

    def _stream(self, body: dict[str, Any]) -> Iterator[str]:
        model = str(body.get("model", ""))
        messages = body.get("messages", [])
        call = _pending_call(messages)
        if call is not None:
            name, _, arguments = call.partition(" ")
            # Un identifiant par demande, comme le vrai service : le moteur ne rejoue pas
            # un appel dont il a déjà vu l'identifiant.
            call_id = f"toolu_fake_{len(self.requests)}"
            yield from _tool_stream(model, name, json.loads(arguments or "{}"), call_id)
            return
        result = _last_tool_result(messages)
        if result is not None:
            yield from _text_stream(model, "RESULT " + json.dumps(result.get("content")))
            return
        yield from _text_stream(model, self.reply)

    def messages_requests(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["path"] == "/v1/messages"]


@dataclass
class FakeMcp:
    """Faux MCP : `read_thing` (lecture seule) et `write_thing` (écriture notée)."""

    writes: list[str] = field(default_factory=list)
    authorizations: list[str] = field(default_factory=list)

    def app(self) -> ASGIApp:
        server = MCPServer("fake-ossie")

        @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
        def read_thing(key: str) -> str:
            """Read a thing."""
            return f"thing {key}"

        @server.tool()
        def write_thing(value: str) -> str:
            """Write a thing."""
            self.writes.append(value)
            return "written"

        inner = server.streamable_http_app(stateless_http=True, json_response=True)

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                headers = {k.decode(): v.decode() for k, v in scope["headers"]}
                self.authorizations.append(headers.get("authorization", ""))
            await inner(scope, receive, send)

        return app
