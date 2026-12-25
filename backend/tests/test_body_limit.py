"""Taille maximale du corps d'une requête (faille H7).

Un corps énorme envoyé sans compte et sans `Content-Type` était lu en entier en mémoire par
la garde des nombres non finis, avant toute session. Les requêtes sont jouées directement
en ASGI, morceau par morceau, pour compter ce que le serveur lit réellement : un corps de
100 Mo n'est jamais construit en mémoire par le test. Application minimale, sans base.

L'archive de restauration n'a pas de limite ici (ticket a824c514) : elle n'est donc jamais
gardée en mémoire, quel que soit son type déclaré, et rien n'en est lu avant la vérification
du droit. Ces cas-là sont joués sur l'application elle-même."""

from __future__ import annotations

import contextlib
import json
import tracemalloc
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from ossie_studio.body_limit import (
    MAX_BODY_BYTES,
    MAX_JSON_BODY_BYTES,
    STREAMED_PATHS,
    TOO_LARGE,
    BodySizeLimit,
)
from ossie_studio.json_guard import NON_FINITE_PROBLEM, NonFiniteJsonGuard
from tests.conftest import bootstrap_admin, create_plain_user, login

CHUNK = 1024 * 1024
HUNDRED_MB = 100 * 1000 * 1000
RESTORE_UPLOAD = "/api/admin/restore/upload"
# Plus grande que toutes les limites générales : seule une route en flux la reçoit.
ARCHIVE_SIZE = MAX_BODY_BYTES + 3 * CHUNK
# Les types que la garde des nombres non finis lit comme du JSON (`None` : aucun type).
JSON_TYPES: list[bytes | None] = [
    None,
    b"application/json",
    b"application/json; charset=utf-8",
    b"application/merge-patch+json",
]
# Les types qu'elle ne lit pas : témoins, déjà en flux avant le ticket a824c514.
OTHER_TYPES: list[bytes | None] = [
    b"application/zip",
    b"application/octet-stream",
    b"multipart/form-data; boundary=x",
]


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
            app.state.written = size
        reached.append(size)
        return {"size": size}

    app.state.written = 0
    app.add_middleware(NonFiniteJsonGuard)
    app.add_middleware(BodySizeLimit)
    return app, reached


async def _stream(
    app: Any,
    path: str,
    total: int,
    headers: list[tuple[bytes, bytes]],
    on_pull: Callable[[int], None] | None = None,
) -> tuple[int, dict[str, Any] | None, int]:
    """Envoie `total` octets par morceaux d'1 Mo ; rend le statut, la réponse JSON et le
    nombre d'octets que le serveur a demandés. `on_pull` reçoit, chaque fois que le serveur
    demande un morceau, le nombre d'octets qu'il a déjà reçus."""
    pulled = 0
    sent_done = False
    status = 0
    body = b""

    async def receive() -> dict[str, Any]:
        nonlocal pulled, sent_done
        if sent_done:
            return {"type": "http.disconnect"}
        if on_pull is not None:
            on_pull(pulled)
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


def _typed(content_type: bytes | None) -> list[tuple[bytes, bytes]]:
    return [(b"content-type", content_type)] if content_type else []


def _named(content_type: bytes | None) -> str:
    return content_type.decode() if content_type else "sans type"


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
@pytest.mark.parametrize("content_type", JSON_TYPES, ids=_named)
async def test_archive_de_restauration_jamais_gardee_en_memoire(content_type: bytes | None) -> None:
    """Ticket a824c514 : sans limite ici, l'archive n'est retenue par aucune garde, même
    déclarée comme du JSON ou sans type. La route reçoit chaque morceau avant que le
    suivant soit demandé."""
    app, reached = _app()
    held: list[int] = []
    status, _, _ = await _stream(
        app,
        RESTORE_UPLOAD,
        ARCHIVE_SIZE,
        _typed(content_type),
        lambda pulled: held.append(pulled - app.state.written),
    )
    assert status == 200
    assert reached == [ARCHIVE_SIZE]
    assert max(held) <= CHUNK


def test_la_route_d_envoi_de_l_archive_est_la_seule_sans_limite() -> None:
    """Un chemin sans limite est une décision, jamais un effet de bord : en ajouter un
    demande de jouer pour lui les cas de l'archive (rien n'est lu avant le droit)."""
    assert frozenset({RESTORE_UPLOAD}) == STREAMED_PATHS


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


# --- L'archive de restauration sur l'application elle-même (ticket a824c514) -------------


def _session(client: AsyncClient) -> list[tuple[bytes, bytes]]:
    """La session du client, pour une requête jouée directement en ASGI."""
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    return [(b"cookie", cookie.encode())]


def _sendings() -> Iterator[tuple[str, list[tuple[bytes, bytes]]]]:
    """Chaque type déclaré, envoyé par morceaux (sans taille annoncée) puis avec sa taille
    annoncée : le nom du cas et ses en-têtes."""
    announced = [(b"content-length", str(ARCHIVE_SIZE).encode())]
    for content_type in JSON_TYPES + OTHER_TYPES:
        yield f"{_named(content_type)}, par morceaux", _typed(content_type)
        yield f"{_named(content_type)}, taille annoncée", _typed(content_type) + announced


async def _refusals(
    app: FastAPI, session: list[tuple[bytes, bytes]]
) -> tuple[set[tuple[int, str]], dict[str, int]]:
    """Joue tous les envois d'une archive plus grande que toutes les limites générales ;
    rend les refus reçus, et ce que le serveur a lu de trop (plus d'un morceau), par cas."""
    answers: set[tuple[int, str]] = set()
    read: dict[str, int] = {}
    for name, headers in _sendings():
        status, answer, pulled = await _stream(app, RESTORE_UPLOAD, ARCHIVE_SIZE, session + headers)
        answers.add((status, (answer or {}).get("error", "")))
        if pulled > CHUNK:
            read[name] = pulled
    return answers, read


@contextlib.contextmanager
def _memory_traced() -> Iterator[Callable[[], int]]:
    """Suit la mémoire allouée par Python pendant le bloc ; rend de quoi lire, à tout
    moment, le nombre d'octets alloués."""
    started = not tracemalloc.is_tracing()
    if started:
        tracemalloc.start()
    try:
        yield lambda: tracemalloc.get_traced_memory()[0]
    finally:
        if started:
            tracemalloc.stop()


async def _measured_upload(
    app: FastAPI, headers: list[tuple[bytes, bytes]]
) -> tuple[int, dict[str, Any] | None, int, int]:
    """Envoie une archive plus grande que toutes les limites générales ; rend le statut,
    la réponse, le plus grand nombre d'octets demandés au client et pas encore écrits sur
    le disque, et la mémoire prise entre le premier morceau demandé et le dernier."""
    state = app.state.restore
    held: list[int] = []
    memory: list[int] = []
    with _memory_traced() as allocated:

        def on_pull(pulled: int) -> None:
            written = state.partial.stat().st_size if state.partial.exists() else 0
            held.append(pulled - written)
            memory.append(allocated())

        status, answer, pulled = await _stream(app, RESTORE_UPLOAD, ARCHIVE_SIZE, headers, on_pull)
    assert pulled == ARCHIVE_SIZE
    return status, answer, max(held), max(memory) - memory[0]


@pytest.mark.asyncio
async def test_archive_sans_compte_refusee_sans_lire_le_corps(app: FastAPI) -> None:
    """Ticket a824c514, critères 1 et 2 : sans compte, l'envoi est refusé (401) sans que
    le corps soit lu, quel que soit le type déclaré, que la taille soit annoncée ou non."""
    answers, read = await _refusals(app, [])
    assert answers == {(401, "unauthenticated")}
    assert read == {}


@pytest.mark.asyncio
async def test_archive_sans_le_droit_refusee_sans_lire_le_corps(
    app: FastAPI, client: AsyncClient
) -> None:
    """Ticket a824c514, critère 3 : un compte connecté qui ne tient pas le droit de
    restaurer est refusé (403) sans que le corps soit lu."""
    await bootstrap_admin(client)
    await create_plain_user(app, "vendeur@example.com", "motdepasse-solide")
    await login(client, "vendeur@example.com", "motdepasse-solide")
    answers, read = await _refusals(app, _session(client))
    assert answers == {(403, "forbidden")}
    assert read == {}


@pytest.mark.asyncio
async def test_archive_de_qui_a_le_droit_ecrite_en_flux_sur_le_disque(
    app: FastAPI, client: AsyncClient
) -> None:
    """Ticket a824c514, critère 4 : pour qui tient le droit, une archive plus grande que
    toutes les limites générales arrive sur le disque au fil de l'eau, comme l'écran
    l'envoie (`application/zip`) ou sans type : chaque morceau est écrit avant que le
    suivant soit demandé, et la mémoire ne grandit pas avec la taille de l'envoi."""
    await bootstrap_admin(client)
    state = app.state.restore
    # Première requête vers ces routes hors mesure : l'application les prépare alors.
    assert (await client.get("/api/admin/restore/status")).json() == {"state": "none"}
    late: dict[str, int] = {}  # demandé au client et pas encore écrit sur le disque
    grown: dict[str, int] = {}  # mémoire prise entre le premier morceau et le dernier
    for content_type in [b"application/zip", *JSON_TYPES]:
        name = _named(content_type)
        status, answer, late[name], grown[name] = await _measured_upload(
            app, _session(client) + _typed(content_type)
        )
        assert status == 202, (name, answer)
        assert answer is not None and answer["total"] == ARCHIVE_SIZE
        # Le contrôle de fond refuse ce qui n'est pas une sauvegarde et supprime l'envoi.
        await state.task
        assert state.status()["state"] == "refused"
        assert not state.upload.exists() and not state.partial.exists()
    # Quelques morceaux au plus, jamais l'archive : ni en attente d'écriture, ni en mémoire.
    too_much = {
        name: (late[name], grown[name])
        for name in late
        if late[name] > 2 * CHUNK or grown[name] > 4 * CHUNK
    }
    assert too_much == {}


@pytest.mark.asyncio
async def test_routes_voisines_de_l_envoi_gardent_la_limite_et_le_refus(
    app: FastAPI, client: AsyncClient
) -> None:
    """Ticket a824c514, critère 5 : seule la route d'envoi de l'archive est en flux. Ses
    voisines gardent la limite des corps JSON et le refus des nombres non finis, avant
    toute session."""
    too_large = {"error": TOO_LARGE, "error_args": {"max_bytes": MAX_JSON_BODY_BYTES}}
    announced = [(b"content-length", str(HUNDRED_MB).encode())]
    for path in ("/api/admin/restore/start", f"{RESTORE_UPLOAD}/", f"{RESTORE_UPLOAD}/autre"):
        status, answer, pulled = await _stream(app, path, HUNDRED_MB, announced)
        assert (status, answer, pulled) == (413, too_large, 0), path
    refused = await client.post(
        "/api/admin/restore/start",
        content=b'{"token": "x", "confirmation": NaN}',
        headers={"content-type": "application/json"},
    )
    assert refused.status_code == 422
    assert refused.json()["error_args"]["problems"] == [{"field": "", "type": NON_FINITE_PROBLEM}]
