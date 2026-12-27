from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.app import create_app
from ossie_studio.config import Settings
from tests.databases import (
    BackgroundDropper,
    WorkingDatabase,
    create_database,
    drop_leftovers,
    dsn_of,
    ensure_template,
    run_isolated,
)
from tests.passes_plugin import state, wants_fresh_database

TEST_SESSION_SECRET = "0123456789abcdef0123456789abcdef"
TEST_MASTER_KEY = "aa" * 32
OTHER_MASTER_KEY = "bb" * 32
ADMIN_EMAIL = "gael@example.org"
ADMIN_PASSWORD = "mot-de-passe-solide"


def _volumes(tmp_path: Path) -> tuple[Path, Path]:
    work = tmp_path / "work"
    sources = tmp_path / "sources"
    work.mkdir(parents=True, exist_ok=True)
    sources.mkdir(parents=True, exist_ok=True)
    return work, sources


def make_settings(tmp_path: Path, database_url: str, master_key: str = TEST_MASTER_KEY) -> Settings:
    work, sources = _volumes(tmp_path)
    return Settings(
        database_url=database_url,
        work_volume_path=work,
        sources_volume_path=sources,
        session_secret=TEST_SESSION_SECRET,
        secrets_master_key=master_key,
        # Les tests modifient la forge entre deux lectures : réalignement à chaque fois.
        git_read_follows_forge=True,
        # Les passes de validation sont lancées par les tests de la file, jamais en fond.
        validation_worker=False,
        # Les passes de surveillance des branches sont lancées par leurs tests (ccb505f1).
        branch_watch_worker=False,
        # La copie des journaux en base est vidée par ses tests (08/12/2026).
        logsink_worker=False,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture(scope="session")
def _db_leftovers_dropped() -> None:
    """Une fois par lancement, au premier test qui a besoin d'une base (jamais sinon) :
    supprime les bases laissées par un lancement interrompu (critère 12)."""
    run_isolated(drop_leftovers())


@pytest.fixture(scope="session")
def migrated_template(request: pytest.FixtureRequest, _db_leftovers_dropped: None) -> str:
    """La base modèle migrée, construite au plus une fois (ticket 1d21cf28).

    Demandée seulement par le premier test qui veut une base : un lancement de tests
    sans base ne construit rien (critère 14).
    """
    started = time.monotonic()
    name, built = run_isolated(ensure_template())
    passes = state(request.config)
    passes.template = name
    passes.template_built_seconds = time.monotonic() - started if built else None
    return name


@pytest.fixture(scope="session")
def _db_working(
    request: pytest.FixtureRequest, migrated_template: str
) -> Iterator[WorkingDatabase]:
    """La base de travail de la première passe : copiée une fois, vidée avant chaque test."""
    working = WorkingDatabase(migrated_template)
    state(request.config).working = working
    try:
        yield working
    finally:
        run_isolated(working.close())


@pytest.fixture(scope="session")
def _db_dropper() -> Iterator[BackgroundDropper]:
    dropper = BackgroundDropper()
    try:
        yield dropper
    finally:
        dropper.close()


@pytest.fixture(autouse=True)
def forge_locale() -> Iterator[None]:
    """Les tests simulent une forge par un dépôt posé sur le disque (dépôt nu, `file://`),
    que la garde des protocoles locaux de git interdit en service (ticket A6-bis). Levée
    ici pour tous les tests ; `protocoles_locaux_interdits` la remet. Contexte à part : un
    test qui appelle `monkeypatch.undo()` ne la remet pas en place."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("ossie_studio.spaces.gitcli.ALLOW_LOCAL_FORGE", True)
        yield


@pytest.fixture
def protocoles_locaux_interdits(forge_locale: None) -> Iterator[None]:
    """La garde des protocoles locaux telle qu'en service (ticket A6-bis)."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("ossie_studio.spaces.gitcli.ALLOW_LOCAL_FORGE", False)
        yield


@pytest.fixture
def legacy_symlinks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Une vue extraite avant la décision de Gael du 11/12/2026 (ticket 15e80eea) : git y
    recrée les liens symboliques poussés sur la forge. Les gardes de `tree_guard`, qui
    couvrent ces vues, se testent ainsi de bout en bout."""
    monkeypatch.setattr("ossie_studio.spaces.gitcli.CHECKOUT_OPTIONS", ())


@pytest.fixture
def _db_source(request: pytest.FixtureRequest) -> WorkingDatabase | BackgroundDropper:
    """D'où vient la base de ce test : la base de travail, ou une base neuve comme avant.

    Fixture synchrone à part : la construction du modèle ne doit pas se faire dans la
    boucle d'événements d'une fixture asynchrone.
    """
    if wants_fresh_database(request):
        request.getfixturevalue("_db_leftovers_dropped")
        return request.getfixturevalue("_db_dropper")  # type: ignore[no-any-return]
    return request.getfixturevalue("_db_working")  # type: ignore[no-any-return]


@pytest.fixture
async def test_database(
    request: pytest.FixtureRequest, _db_source: WorkingDatabase | BackgroundDropper
) -> AsyncIterator[str]:
    """Base du test, dans l'état exact d'une base qui vient d'être migrée, ou vide.

    Première passe : la base de travail, vidée et remise à l'état du modèle (ticket
    1d21cf28) ; l'application la trouve migrée et n'a rien à rejouer. Base neuve
    (deuxième passe, ``--base-neuve``, marque ``base_vierge``) : base vide créée pour ce
    seul test, où l'application joue toutes les migrations à son démarrage, comme avant ;
    elle est supprimée ensuite.
    """
    if isinstance(_db_source, WorkingDatabase):
        yield await _db_source.acquire(request.node.nodeid)
        return
    name = await create_database(None)
    try:
        yield dsn_of(name)
    finally:
        _db_source.submit(name)


@pytest.fixture
def settings(tmp_path: Path, test_database: str) -> Settings:
    return make_settings(tmp_path, test_database)


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    # Délai de démarrage porté à 60 s (défaut de LifespanManager : 5 s). Le démarrage rejoue
    # les 81 migrations sur la base neuve : ~1,8 s machine calme, ~3,7 s sous 8 démarrages
    # concurrents, et au-delà de 5 s quand la machine est très chargée — d'où des « ERROR at
    # setup » (CancelledError puis TimeoutError) au hasard de la suite (bug cc3a0304). Le
    # délai était trop court pour une opération normalement lente ; il reste borné pour
    # qu'un démarrage vraiment bloqué échoue encore au lieu de figer la suite.
    async with LifespanManager(application, startup_timeout=60):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


async def bootstrap_admin(client: AsyncClient) -> None:
    """Crée le premier administrateur via l'API d'amorçage."""
    response = await client.post(
        "/api/setup", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 200, response.text


async def create_plain_user(app: FastAPI, email: str, password: str) -> None:
    """Insère un utilisateur au rôle par défaut, directement en base."""
    from ossie_studio.models import ROLE_USER
    from ossie_studio.security import hash_password

    pool: asyncpg.Pool = app.state.pool
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO users (email, password_hash, role) VALUES ($1, $2, $3)",
            email,
            hash_password(password),
            ROLE_USER,
        )


async def key_issuer_id(conn: asyncpg.Connection) -> uuid.UUID:
    """La personne qui a émis une clé d'API de test : l'administrateur d'amorçage, créé
    directement en base s'il n'existe pas. Une clé est bornée par les droits de la
    personne qui l'a émise (ticket M1) : un administrateur les a tous."""
    found = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    if found is None:
        found = await conn.fetchval(
            "INSERT INTO users (email, password_hash, role, is_bootstrap, profile_id) "
            "VALUES ('emetteur@example.org', '', 'admin', true, "
            "(SELECT id FROM profiles WHERE is_admin)) RETURNING id"
        )
    assert isinstance(found, uuid.UUID)
    return found


async def login(client: AsyncClient, email: str, password: str) -> None:
    response = await client.post("/api/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text


def wire_fake_idp(app: FastAPI, idp_asgi: object) -> None:
    """Branche la fabrique de client HTTP de l'app sur un faux IdP ASGI."""
    from httpx import ASGITransport, AsyncClient

    def factory() -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=idp_asgi), base_url="http://idp.test")

    app.state.http_client_factory = factory


async def db_fetch(app: FastAPI, query: str, *args: object) -> list[asyncpg.Record]:
    pool: asyncpg.Pool = app.state.pool
    async with pool.acquire() as conn:
        return await conn.fetch(query, *args)


async def db_fetchrow(app: FastAPI, query: str, *args: object) -> asyncpg.Record | None:
    pool: asyncpg.Pool = app.state.pool
    async with pool.acquire() as conn:
        return await conn.fetchrow(query, *args)


async def db_fetchval(app: FastAPI, query: str, *args: object) -> object:
    pool: asyncpg.Pool = app.state.pool
    async with pool.acquire() as conn:
        return await conn.fetchval(query, *args)


def wire_git_probe(app: FastAPI, result: object) -> None:
    """Branche une sonde git factice qui rend `result` sans toucher au dépôt."""

    async def _probe(_repo_url: str, *, username: str, token: str | None) -> object:
        return result

    app.state.git_probe = _probe
