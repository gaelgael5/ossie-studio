"""Taille maximale du corps d'une requête (faille H7).

Un corps énorme envoyé sans compte et sans `Content-Type` était lu en entier en mémoire par
la garde des nombres non finis, avant toute session. Les requêtes sont jouées directement
en ASGI, morceau par morceau, pour compter ce que le serveur lit réellement : un corps de
100 Mo n'est jamais construit en mémoire par le test. Application minimale, sans base."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from ossie_studio.body_limit import (
    MAX_BODY_BYTES,
    MAX_JSON_BODY_BYTES,
    TOO_LARGE,
    BodySizeLimit,
)
from ossie_studio.json_guard import NonFiniteJsonGuard

CHUNK = 1024 * 1024
HUNDRED_MB = 100 * 1000 * 1000


def _app() -> tuple[FastAPI, list[Any]]:
    """Mêmes intermédiaires, dans le même ordre, que `create_app`."""
    reached: list[Any] = []
    app = FastAPI()

    @app.post("/api/anything")
    async def anything(request: Request) -> dict[str, int]:
        data = await request.body()
        reached.append(len(data))
        return {"size": len(data)}

    @app.post("/api/admin/restore/upload")
    async def restore(request: Request) -> dict[str, int]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
        reached.append(size)
        return {"size": size}

    app.add_middleware(NonFiniteJsonGuard)
    app.add_middleware(BodySizeLimit)
    return app, reached


async def _stream(
    app: Any, path: str, total: int, headers: list[tuple[bytes, bytes]]
) -> tuple[int, dict[str, Any] | None, int]:
    """Envoie `total` octets par morceaux d'1 Mo ; rend le statut, la réponse JSON et le
    nombre d'octets que le serveur a demandés."""
    pulled = 0
    sent_done = False
    status = 0
    body = b""

    async def receive() -> dict[str, Any]:
        nonlocal pulled, sent_done
        if sent_done:
            return {"type": "http.disconnect"}
        size = min(CHUNK, total - pulled)
        pulled += size
        more = pulled < total
        sent_done = not more
        return {"type": "http.request", "body": b"a" * size, "more_body": more}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status, body
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("192.0.2.1", 1234),
        "server": ("example.com", 80),
    }
    await app(scope, receive, send)
    return status, (json.loads(body) if body else None), pulled


@pytest.mark.asyncio
async def test_corps_de_100_mo_sans_type_ni_taille_annoncee_coupe_a_la_lecture() -> None:
    """Critères 1 et 2 : sans `Content-Type`, sans session, envoyé en flux (chunked) ; le
    serveur s'arrête de lire juste après la limite, la route n'est jamais atteinte."""
    app, reached = _app()
    status, answer, pulled = await _stream(app, "/api/anything", HUNDRED_MB, [])
    assert status == 413
    assert answer == {"error": TOO_LARGE, "error_args": {"max_bytes": MAX_JSON_BODY_BYTES}}
    assert pulled <= MAX_JSON_BODY_BYTES + CHUNK
    assert reached == []


@pytest.mark.asyncio
async def test_taille_annoncee_trop_grande_refusee_sans_rien_lire() -> None:
    app, reached = _app()
    headers = [(b"content-length", str(HUNDRED_MB).encode())]
    status, answer, pulled = await _stream(app, "/api/anything", HUNDRED_MB, headers)
    assert status == 413
    assert answer is not None and answer["error"] == TOO_LARGE
    assert pulled == 0
    assert reached == []


@pytest.mark.asyncio
async def test_formulaire_coupe_a_la_limite_des_envois() -> None:
    app, reached = _app()
    headers = [(b"content-type", b"multipart/form-data; boundary=x")]
    total = MAX_BODY_BYTES + 5 * CHUNK
    status, answer, pulled = await _stream(app, "/api/anything", total, headers)
    assert status == 413
    assert answer == {"error": TOO_LARGE, "error_args": {"max_bytes": MAX_BODY_BYTES}}
    assert pulled <= MAX_BODY_BYTES + CHUNK
    assert reached == []


@pytest.mark.asyncio
async def test_envoi_de_fichier_sous_la_limite_passe() -> None:
    """Critère 3 : un envoi plus gros que la limite JSON mais sous celle des envois."""
    app, reached = _app()
    headers = [(b"content-type", b"application/octet-stream")]
    total = MAX_JSON_BODY_BYTES + 3 * CHUNK
    status, _, _ = await _stream(app, "/api/anything", total, headers)
    assert status == 200
    assert reached == [total]


@pytest.mark.asyncio
async def test_archive_de_restauration_lue_en_flux_sans_limite_ici() -> None:
    """L'archive de restauration part sur le disque au fil de l'eau, après la vérification
    du droit d'administration : la limite générale ne s'applique pas."""
    app, reached = _app()
    headers = [(b"content-type", b"application/octet-stream")]
    total = MAX_BODY_BYTES + 3 * CHUNK
    status, _, _ = await _stream(app, "/api/admin/restore/upload", total, headers)
    assert status == 200
    assert reached == [total]


@pytest.mark.asyncio
async def test_petit_corps_json_inchange() -> None:
    app, reached = _app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://example.com") as client:
        response = await client.post("/api/anything", json={"a": 1})
    assert response.status_code == 200
    assert reached == [len(b'{"a":1}')]


@pytest.mark.asyncio
async def test_application_refuse_le_gros_corps_sans_session(app: FastAPI) -> None:
    """L'application elle-même, sans compte : un corps sans type de 100 Mo sur une route
    d'écriture est refusé, lu au plus jusqu'à la limite."""
    status, answer, pulled = await _stream(app, "/api/login", HUNDRED_MB, [])
    assert status == 413, answer
    assert answer is not None and answer["error"] == TOO_LARGE
    assert pulled <= MAX_JSON_BODY_BYTES + CHUNK
