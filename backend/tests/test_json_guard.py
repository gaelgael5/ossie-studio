"""Refus des nombres non finis à la lecture du JSON (décision de Gael, ticket c2fd0ee1).

`NaN`, `Infinity` et `-Infinity` ne sont pas du JSON ; l'analyseur de Python et celui de
pydantic les acceptent. Ils sont refusés dès la lecture du corps, pour toute l'API (422
`invalid_request`, problème `json_number_not_finite`) et pour la surface MCP (erreur
JSON-RPC « Parse error », son protocole). Application minimale, sans base."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient

from ossie_studio.body_limit import STREAMED_PATHS
from ossie_studio.errors import request_validation_handler
from ossie_studio.json_guard import (
    NON_FINITE_PROBLEM,
    TOO_DEEP_PROBLEM,
    NonFiniteJsonGuard,
    has_non_finite_number,
    json_refusal,
)

JSON = {"Content-Type": "application/json"}


def _app() -> tuple[FastAPI, list[Any]]:
    seen: list[Any] = []
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_handler)

    @app.post("/api/echo")
    async def echo(body: dict[str, Any]) -> dict[str, Any]:
        seen.append(body)
        return body

    @app.put("/api/raw")
    async def raw(request: Request) -> dict[str, int]:
        data = await request.body()
        seen.append(data)
        return {"size": len(data)}

    async def mcp(scope: Any, receive: Any, send: Any) -> None:
        seen.append("mcp")
        await send({"type": "http.response.start", "status": 202, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app.mount("/mcp", mcp)
    app.add_middleware(NonFiniteJsonGuard)
    return app, seen


async def _post(app: FastAPI, path: str, body: bytes, headers: dict[str, str] | None = None,
                method: str = "POST") -> Any:  # fmt: skip
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.request(method, path, content=body, headers=headers or JSON)


@pytest.mark.parametrize(
    "body",
    [
        b'{"v": NaN}',
        b'{"v": Infinity}',
        b'{"v": -Infinity}',
        b'{"v": [1, 2, NaN]}',
        b'{"a": {"b": {"c": -Infinity}}}',
        b"[NaN]",
    ],
)
async def test_nombre_non_fini_refuse_422_la_route_n_est_pas_appelee(body: bytes) -> None:
    app, seen = _app()
    answer = await _post(app, "/api/echo", body)
    assert answer.status_code == 422
    assert answer.json() == {
        "error": "invalid_request",
        "error_args": {"problems": [{"field": "", "type": NON_FINITE_PROBLEM}]},
    }
    assert seen == []


@pytest.mark.parametrize(
    "content_type", ["application/json; charset=utf-8", "application/merge-patch+json"]
)
async def test_variantes_du_type_json_refusees(content_type: str) -> None:
    app, seen = _app()
    answer = await _post(app, "/api/raw", b'{"v": NaN}', {"Content-Type": content_type}, "PUT")
    assert answer.status_code == 422 and seen == []


async def test_corps_sans_type_declare_lu_comme_json_refuse() -> None:
    app, seen = _app()
    answer = await _post(app, "/api/raw", b'{"v": NaN}', {}, "PUT")
    assert answer.status_code == 422 and seen == []


async def test_nan_dans_une_chaine_et_nombres_ordinaires_passent_intacts() -> None:
    app, seen = _app()
    body = b'{"t": "NaN et Infinity", "n": -0.5, "e": 1e300, "i": 3}'
    answer = await _post(app, "/api/echo", body)
    assert answer.status_code == 200
    assert seen == [{"t": "NaN et Infinity", "n": -0.5, "e": 1e300, "i": 3}]


async def test_corps_en_plusieurs_morceaux_recompose_et_relu_par_la_route() -> None:
    app, seen = _app()
    payload = b'{"t": "' + b"x" * 300_000 + b'", "v": 1}'

    async def chunks() -> Any:
        for i in range(0, len(payload), 65_536):
            yield payload[i : i + 65_536]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        answer = await client.put("/api/raw", content=chunks(), headers=JSON)
    assert answer.status_code == 200 and answer.json() == {"size": len(payload)}
    assert seen == [payload]


async def test_json_illisible_laisse_a_fastapi() -> None:
    app, seen = _app()
    answer = await _post(app, "/api/echo", b'{"v": 1')
    assert answer.status_code == 422 and seen == []
    assert answer.json()["error_args"]["problems"][0]["type"] == "json_invalid"


async def test_corps_qui_n_est_pas_du_json_non_examine() -> None:
    app, seen = _app()
    body = b"v=NaN&w=Infinity"
    answer = await _post(app, "/api/raw", body, {"Content-Type": "text/plain"}, "PUT")
    assert answer.status_code == 200 and seen == [body]


@pytest.mark.parametrize("path", sorted(STREAMED_PATHS))
@pytest.mark.parametrize(
    "content_type", [None, b"application/json", b"application/merge-patch+json"]
)
async def test_chemin_en_flux_rendu_a_sa_route_sans_etre_lu(
    path: str, content_type: bytes | None
) -> None:
    """Ticket a824c514 : un chemin en flux n'a pas de limite de taille. La garde ne lit
    donc rien de son corps, quel que soit son type déclaré : la route qui le reçoit ne le
    lit pas comme du JSON, il n'y a aucun nombre à contrôler."""
    asked = 0
    reached: list[str] = []

    async def receive() -> dict[str, Any]:
        nonlocal asked
        asked += 1
        return {"type": "http.request", "body": b'{"v": NaN}', "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        return None

    async def route(scope: Any, receive: Any, send: Any) -> None:
        reached.append(scope["path"])  # la route ne lit rien non plus

    headers = [(b"content-type", content_type)] if content_type else []
    scope = {"type": "http", "method": "POST", "path": path, "headers": headers}
    await NonFiniteJsonGuard(route)(scope, receive, send)
    assert reached == [path]
    assert asked == 0


async def test_surface_mcp_erreur_json_rpc_parse_error() -> None:
    app, seen = _app()
    body = b'{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"v": NaN}}'
    answer = await _post(app, "/mcp", body)
    assert answer.status_code == 400
    reply = answer.json()
    assert reply["jsonrpc"] == "2.0" and reply["id"] is None
    assert reply["error"]["code"] == -32700
    assert "NaN" in reply["error"]["message"]
    assert seen == []
    # Un appel MCP ordinaire passe.
    ok = await _post(app, "/mcp/", b'{"jsonrpc": "2.0", "id": 1, "method": "ping"}')
    assert ok.status_code == 202 and seen == ["mcp"]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('{"v": NaN}', True),
        ('{"v": -Infinity}', True),
        ('{"v": "NaN"}', False),
        ('{"v": 1.5}', False),
        # Dépassement : lu `inf` par les analyseurs, c'est un Infinity écrit autrement.
        ('{"v": 1e999}', True),
        ('{"v": -1E+400}', True),
        ('{"v": ' + "9" * 400 + ".5}", True),
        ('{"v": 1e300, "w": 1e-999}', False),
        ('{"v": ' + "9" * 400 + "}", False),  # entier : exact en Python, fini
        ('{"v": 1', False),  # illisible : jugé par l'analyseur qui le lira
        ('{"v": NaN', True),  # illisible aussi, mais le NaN est rencontré d'abord
        ("", False),
    ],
)
def test_has_non_finite_number(text: str, found: bool) -> None:
    assert has_non_finite_number(text) is found
    assert has_non_finite_number(text.encode()) is found


# --- Défaut D15 (campagne du 24/12/2026) : corps JSON trop imbriqué ---------------------

DEEP = b"[" * 20000 + b"]" * 20000


def _deep_body(before: bytes = b"", after: bytes = b"") -> bytes:
    return b'{"note": "e123", ' + before + b'"x": ' + DEEP + after + b"}"


def test_corps_tres_imbrique_ne_leve_jamais() -> None:
    assert has_non_finite_number(_deep_body()) is False
    assert json_refusal(_deep_body()) == TOO_DEEP_PROBLEM
    # Sans texte suspect, le corps n'est pas analysé ici : FastAPI le refusera.
    assert json_refusal(b'{"x": ' + DEEP + b"}") is None


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (_deep_body(), TOO_DEEP_PROBLEM),
        (_deep_body(before=b'"v": NaN, '), NON_FINITE_PROBLEM),
        (_deep_body(after=b', "v": NaN'), TOO_DEEP_PROBLEM),
    ],
)
async def test_corps_tres_imbrique_refuse_4xx_jamais_500(body: bytes, kind: str) -> None:
    app, seen = _app()
    answer = await _post(app, "/api/echo", body)
    assert answer.status_code == 422, answer.text
    assert answer.json()["error_args"]["problems"] == [{"field": "", "type": kind}]
    assert seen == []


async def test_corps_tres_imbrique_sans_texte_suspect_4xx() -> None:
    app, seen = _app()
    answer = await _post(app, "/api/echo", b'{"x": ' + DEEP + b"}")
    assert 400 <= answer.status_code < 500
    assert seen == []


async def test_corps_tres_imbrique_sur_la_surface_mcp() -> None:
    app, seen = _app()
    answer = await _post(app, "/mcp", _deep_body())
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == -32700
    assert seen == []
