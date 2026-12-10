"""Faux service au protocole OpenAI Chat Completions, pour éprouver le moteur « OpenAI et
compatibles » (ticket a9f3cfea) sans vraie clé.

`FakeOpenAI` répond à `POST <adresse>/chat/completions`, en flux SSE ou non, et garde
chaque requête reçue (chemin, en-têtes, corps) : c'est lui qui montre quelle clé, quel
en-tête d'identité, quel modèle, quels outils et quelles consignes le moteur envoie
réellement. Un tour dont le dernier message de la personne contient `CALL <outil> <json>`
reçoit une demande d'outil ; après le résultat de l'outil, une réponse texte qui le
recopie (`RESULT …`). Il écoute sur 127.0.0.1 seulement (`fake_anthropic.serving`).

`TraceTrap` est une adresse qui ne doit jamais rien recevoir : on y fait pointer ce qui,
sans les garde-fous du moteur, partirait chez OpenAI (exportateur de traces, client par
défaut du SDK).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp


def _chunk(model: str, delta: dict[str, Any], finish: str | None = None) -> str:
    data = {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(data)}\n\n"


def _text_stream(model: str, text: str) -> Iterator[str]:
    yield _chunk(model, {"role": "assistant", "content": ""})
    # Deux fragments : le moteur doit les relayer au fil de l'eau, puis le message entier.
    middle = len(text) // 2
    yield _chunk(model, {"content": text[:middle]})
    yield _chunk(model, {"content": text[middle:]})
    yield _chunk(model, {}, "stop")
    yield "data: [DONE]\n\n"


def _tool_stream(model: str, calls: list[tuple[str, str, str]]) -> Iterator[str]:
    """Une demande d'outils : (identifiant, nom, arguments) par appel, tous dans la même
    réponse (appels parallèles)."""
    yield _chunk(model, {"role": "assistant", "content": None})
    for index, (call_id, name, arguments) in enumerate(calls):
        call = {
            "index": index,
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        }
        yield _chunk(model, {"tool_calls": [call]})
    yield _chunk(model, {}, "tool_calls")
    yield "data: [DONE]\n\n"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def _pending_call(messages: list[dict[str, Any]]) -> str | None:
    """Le « CALL … » du dernier message de la personne, s'il n'a pas encore reçu sa demande
    d'outil (aucun message de l'assistant après lui)."""
    for message in reversed(messages):
        role = message.get("role")
        if role in ("assistant", "tool"):
            return None
        if role == "user":
            text = _text(message.get("content"))
            return text.partition("CALL ")[2].strip() if "CALL " in text else None
    return None


@dataclass
class FakeOpenAI:
    """`refuse` : (statut, message) à rendre à chaque requête au lieu d'une réponse (clé
    refusée, plafond atteint…). `no_tools` : refuser toute requête qui porte des outils,
    comme un modèle local qui ne sait pas en appeler."""

    requests: list[dict[str, Any]] = field(default_factory=list)
    refuse: tuple[int, str] | None = None
    # Adresse vers laquelle rediriger chaque requête (307, qui garde le corps).
    redirect_to: str = ""
    no_tools: bool = False
    reply: str = "pong"
    # Identifiant donné à chaque appel d'outil au lieu d'un identifiant unique : vide, ou le
    # même pour tous, comme le font certains services compatibles.
    call_id: str | None = None

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{path:path}", self._handle, methods=["GET", "POST"])])

    async def _handle(self, request: Request) -> Response:
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        self.requests.append(
            {"path": request.url.path, "headers": dict(request.headers), "body": body}
        )
        if self.redirect_to:
            return Response(status_code=307, headers={"location": self.redirect_to})
        if self.refuse is not None:
            status, text = self.refuse
            return JSONResponse({"error": {"message": text, "type": "error"}}, status_code=status)
        if self.no_tools and body.get("tools"):
            error = {"message": "registry.ollama.ai/library/tiny does not support tools"}
            return JSONResponse({"error": error}, status_code=400)
        if not request.url.path.endswith("/chat/completions"):
            return JSONResponse({"error": {"message": "not found"}}, status_code=404)
        stream = self._stream(body)
        if body.get("stream"):
            return StreamingResponse(stream, media_type="text/event-stream")
        return JSONResponse({"error": {"message": "stream expected"}}, status_code=400)

    def _stream(self, body: dict[str, Any]) -> Iterator[str]:
        model = str(body.get("model", ""))
        messages = body.get("messages", [])
        call = _pending_call(messages)
        if call is not None:
            # « CALL a {…} && b {…} » : plusieurs appels dans la même réponse.
            calls: list[tuple[str, str, str]] = []
            for index, step in enumerate(call.split(" && ")):
                name, _, arguments = step.strip().partition(" ")
                given = self.call_id
                call_id = f"call_{len(self.requests)}_{index}" if given is None else given
                calls.append((call_id, name, arguments or "{}"))
            yield from _tool_stream(model, calls)
            return
        results: list[str] = []
        for message in reversed(messages):
            if message.get("role") != "tool":
                break
            results.insert(0, _text(message.get("content")))
        if results:
            yield from _text_stream(model, "RESULT " + " | ".join(results))
            return
        yield from _text_stream(model, self.reply)

    def completions(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["path"].endswith("/chat/completions")]


@dataclass
class TraceTrap:
    """Une adresse qui note tout ce qu'elle reçoit et ne devrait rien recevoir."""

    hits: list[str] = field(default_factory=list)

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{path:path}", self._handle, methods=["GET", "POST"])])

    async def _handle(self, request: Request) -> Response:
        self.hits.append(f"{request.method} {request.url.path}")
        return JSONResponse({}, status_code=200)


@dataclass
class SlowMcp:
    """Faux MCP d'Ossie avec un outil lent (`slow_thing`, qui attend `release`) et un outil
    de lecture rapide : de quoi abandonner un tour pendant un appel d'outil en cours."""

    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)

    def app(self) -> ASGIApp:
        server = MCPServer("fake-ossie-slow")

        @server.tool()
        async def slow_thing() -> str:
            """Take a long time."""
            self.started.set()
            await self.release.wait()
            return "slow done"

        @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
        def read_thing(key: str) -> str:
            """Read a thing."""
            return f"thing {key}"

        app: ASGIApp = server.streamable_http_app(stateless_http=True, json_response=True)
        return app
