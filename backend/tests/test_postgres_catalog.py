from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import asyncpg
import pytest

from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.postgres import PostgresEngine
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.sources.sql_extract import SqlExtractor, object_to_source, source_key

ADMIN_DSN = os.environ.get(
    "OSSIE_TEST_ADMIN_DSN", "postgresql://ossie:ossie@127.0.0.1:5432/postgres"
)

SEED = """
CREATE SCHEMA app;
CREATE SCHEMA prive;
CREATE TYPE app.statut AS ENUM ('actif', 'inactif');
CREATE TABLE app.client (
  id uuid PRIMARY KEY,
  nom varchar(50) NOT NULL,
  age integer,
  solde numeric(10,2),
  etat app.statut NOT NULL DEFAULT 'actif',
  tags text[],
  cree timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE app.client IS 'Un client.';
COMMENT ON COLUMN app.client.nom IS 'Nom complet.';
CREATE TABLE app.commande (
  id bigint PRIMARY KEY,
  client_id uuid NOT NULL REFERENCES app.client(id),
  ref varchar(20) UNIQUE
);
CREATE VIEW app.vue_cmd AS SELECT c.id, c.ref FROM app.commande c;
CREATE TABLE prive.secret (id int PRIMARY KEY);
"""


def _params(dsn: str, dbname: str) -> tuple[dict[str, str], str]:
    parts = urlsplit(dsn)
    params = {
        "host": parts.hostname or "127.0.0.1",
        "port": str(parts.port or 5432),
        "database": dbname,
        "username": parts.username or "",
        "tls": "disable",
    }
    return params, parts.password or ""


@pytest.fixture
async def catalog_db() -> AsyncIterator[str]:
    dbname = f"test_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(ADMIN_DSN)
    await admin.execute(f'CREATE DATABASE "{dbname}"')
    await admin.close()
    base = ADMIN_DSN.rsplit("/", 1)[0]
    try:
        conn = await asyncpg.connect(f"{base}/{dbname}")
        await conn.execute(SEED)
        await conn.close()
        yield dbname
    finally:
        admin = await asyncpg.connect(ADMIN_DSN)
        await admin.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        await admin.close()


async def _read(dbname: str, *, schemas=None, exclusions=None):
    params, password = _params(ADMIN_DSN, dbname)
    return await PostgresEngine().read_catalog(
        params, password, schemas=schemas, exclusions=exclusions
    )


async def test_lit_tables_vues_et_types(catalog_db: str) -> None:
    read = await _read(catalog_db)
    by_name = {f"{o.schema}.{o.name}": o for o in read.objects}
    client = by_name["app.client"]
    assert client.kind == "table"
    assert client.description == "Un client."
    assert client.primary_key == ("id",)
    cols = {c.name: c for c in client.columns}
    assert cols["id"].schema == {"type": "string", "format": "uuid", "x-db-type": "uuid"}
    assert cols["nom"].schema["maxLength"] == 50 and cols["nom"].required
    assert cols["nom"].description == "Nom complet."
    assert cols["age"].required is False
    assert cols["etat"].schema["enum"] == ["actif", "inactif"]
    assert cols["tags"].schema["type"] == "array"
    assert cols["cree"].schema["format"] == "date-time"
    # Vue + dépendance.
    vue = by_name["app.vue_cmd"]
    assert vue.kind == "view"
    assert "app.commande" in vue.depends_on


async def test_clefs_primaire_unique_etrangere(catalog_db: str) -> None:
    read = await _read(catalog_db)
    commande = next(o for o in read.objects if o.name == "commande")
    assert commande.primary_key == ("id",)
    assert ("ref",) in commande.unique_keys
    fk = commande.foreign_keys[0]
    assert fk.columns == ("client_id",)
    assert (fk.ref_schema, fk.ref_object, fk.ref_columns) == ("app", "client", ("id",))


async def test_schemas_inclus_et_exclus(catalog_db: str) -> None:
    only_app = await _read(catalog_db, schemas=["app"])
    assert {o.schema for o in only_app.objects} == {"app"}
    sans_prive = await _read(catalog_db, exclusions=["prive"])
    assert "prive" not in {o.schema for o in sans_prive.objects}
    assert "app" in {o.schema for o in sans_prive.objects}


async def test_ajout_de_lignes_ne_change_pas_le_checksum(catalog_db: str) -> None:
    before = {source_key(o): object_to_source(o) for o in (await _read(catalog_db)).objects}
    base = ADMIN_DSN.rsplit("/", 1)[0]
    conn = await asyncpg.connect(f"{base}/{catalog_db}")
    await conn.execute("INSERT INTO app.client (id, nom) VALUES (gen_random_uuid(), 'x')")
    await conn.close()
    after = {source_key(o): object_to_source(o) for o in (await _read(catalog_db)).objects}
    assert before == after  # structure seule : les données ne comptent pas


async def test_session_en_lecture_seule(catalog_db: str) -> None:
    params, password = _params(ADMIN_DSN, catalog_db)
    conn = await PostgresEngine()._connect(params, password)
    try:
        with pytest.raises(asyncpg.PostgresError):
            await conn.execute("CREATE TABLE app.interdit (id int)")
    finally:
        await conn.close()


async def test_schemas_passent_le_validateur(catalog_db: str) -> None:
    read = await _read(catalog_db)
    files = {source_key(o): object_to_source(o) for o in read.objects}
    for obj in SqlExtractor("postgres").parse(files):
        validate_schema(load_schema(obj.schema))


async def test_base_injoignable_leve_db_engine_error() -> None:
    engine = PostgresEngine()
    params = {
        "host": "127.0.0.1",
        "port": "5432",
        "database": "nexistepas_xyz",
        "username": "ossie",
        "tls": "disable",
    }
    with pytest.raises(DbEngineError):
        await engine.read_catalog(params, "ossie", schemas=None, exclusions=None)


# --- Bug 8278c222 : seuls les schémas système sont écartés d'office -----------------------
#
# `NOT LIKE 'pg_%'` écartait tout nom commençant par « pg » suivi d'un caractère (`_` est
# un joker) : `pgi`, `pgboss`, `pg2`. PostgreSQL ne réserve que le préfixe `pg_`.


@pytest.mark.parametrize(
    ("name", "system"),
    [
        ("pgi", False),
        ("pgboss", False),
        ("pg2", False),
        ("pg", False),
        ("pgi_compta", False),
        ("app", False),
        ("pg_catalog", True),
        ("pg_toast", True),
        ("pg_temp_1", True),
        ("pg_custom", True),
        ("information_schema", True),
    ],
)
def test_is_system_schema_ne_reserve_que_le_prefixe_pg_souligne(name: str, system: bool) -> None:
    from ossie_studio.databases.postgres import is_system_schema

    assert is_system_schema(name) is system


def test_choose_schemas_signale_un_schema_demande_introuvable() -> None:
    from ossie_studio.databases.postgres import choose_schemas

    present = ["app", "pg_catalog", "pgi", "prive"]
    assert choose_schemas(present, None, None) == (["app", "pgi", "prive"], [])
    assert choose_schemas(present, None, ["prive"]) == (["app", "pgi"], [])
    assert choose_schemas(present, ["pgi", "absent", "prive"], ["prive"]) == (["pgi"], ["absent"])
    # Un schéma système demandé n'est pas lu : signalé comme introuvable, pas ignoré.
    assert choose_schemas(present, ["pg_catalog"], None) == ([], ["pg_catalog"])


async def test_schemas_commencant_par_pg_sont_collectes(catalog_db: str) -> None:
    base = ADMIN_DSN.rsplit("/", 1)[0]
    conn = await asyncpg.connect(f"{base}/{catalog_db}")
    for name in ("pgi", "pgboss", "pg2", "pg"):
        await conn.execute(f'CREATE SCHEMA "{name}"; CREATE TABLE "{name}".t (id int)')
    await conn.close()
    read = await _read(catalog_db)
    found = {o.schema for o in read.objects}
    assert {"pgi", "pgboss", "pg2", "pg", "app", "prive"} <= found
    assert not {s for s in found if s.startswith("pg_")} and "information_schema" not in found
    only = await _read(catalog_db, schemas=["pgi", "absent"])
    assert {o.schema for o in only.objects} == {"pgi"}
    assert only.errors == [("absent", "schema_not_found")]


@pytest.mark.parametrize("port", ["abc", "54a32", "0", "70000"])
async def test_port_invalide_refus_nomme_sans_connexion(port: str) -> None:
    """Ticket c0f93a50 : un port non numérique ou hors de 1 à 65535 est une erreur de
    saisie (`validation_failed`), refusée avant toute connexion ; avant, `int()` levait
    `ValueError` hors du `try` (500), et 0 ou 70000 partaient au pilote."""
    params = {"host": "127.0.0.1", "port": port, "database": "x", "username": "u"}
    with pytest.raises(DbEngineError) as exc:
        await PostgresEngine().verify(params, "secret")
    assert exc.value.code == "validation_failed"


class _RefusingConn:
    """Connexion ouverte dont les requêtes sont refusées par le serveur."""

    def __init__(self) -> None:
        self.closed = False

    async def fetchval(self, _sql: str) -> object:
        raise asyncpg.InsufficientPrivilegeError("permission refusée : texte du serveur")

    async def fetch(self, _sql: str) -> list[object]:
        raise asyncpg.InsufficientPrivilegeError("permission refusée : texte du serveur")

    async def close(self) -> None:
        self.closed = True


async def test_verify_requete_refusee_code_nomme_connexion_fermee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket e55b1c64, constat 1 : comme SQL Server (c0f93a50), une requête refusée
    pendant la vérification devient `db_query_failed`, connexion fermée ; avant, la
    `PostgresError` sortait brute, avec le texte du serveur."""
    conn = _RefusingConn()

    async def connect(_self: PostgresEngine, _params: dict[str, str], _pw: str) -> _RefusingConn:
        return conn

    monkeypatch.setattr(PostgresEngine, "_connect", connect)
    with pytest.raises(DbEngineError) as exc:
        await PostgresEngine().verify({"host": "h"}, "secret")
    assert exc.value.code == "db_query_failed"
    assert conn.closed
    # `from None` : ni cause ni contexte, le texte du serveur ne suit pas l'erreur.
    assert exc.value.__cause__ is None and exc.value.__suppress_context__
    assert "texte du serveur" not in str(exc.value)


async def test_list_structure_requete_refusee_code_nomme_connexion_fermee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 29c0e047, constat 3 : comme `verify` (e55b1c64), une requête refusée en
    listant les tables devient `db_query_failed`, connexion fermée ; avant, la
    `PostgresError` sortait brute, avec le texte du serveur."""
    conn = _RefusingConn()

    async def connect(_self: PostgresEngine, _params: dict[str, str], _pw: str) -> _RefusingConn:
        return conn

    monkeypatch.setattr(PostgresEngine, "_connect", connect)
    with pytest.raises(DbEngineError) as exc:
        await PostgresEngine().list_structure({"host": "h"}, "secret")
    assert exc.value.code == "db_query_failed"
    assert conn.closed
    assert exc.value.__cause__ is None and exc.value.__suppress_context__
    assert "texte du serveur" not in str(exc.value)


# --- Ticket 098123c3 (décision de Gael du 11/12/2026) : lecture du catalogue bornée ------


async def test_requete_de_catalogue_trop_longue_code_stable_et_requete_annulee(
    catalog_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une requête de catalogue qui ne rend pas échoue au bout du délai, donné au pilote
    (`command_timeout` d'asyncpg) : code `collect_catalog_timeout`, et la requête est
    annulée sur le serveur (plus rien ne tourne pour la collecte)."""
    import time

    async def slow_targets(self, conn, schemas, exclusions, read):
        await conn.fetch("SELECT pg_sleep(30) AS lente_098123c3")
        return []

    monkeypatch.setattr(PostgresEngine, "_target_schemas", slow_targets)
    params, password = _params(ADMIN_DSN, catalog_db)
    started = time.monotonic()
    with pytest.raises(DbEngineError) as exc:
        await PostgresEngine().read_catalog(
            params, password, schemas=None, exclusions=None, query_timeout=0.5
        )
    assert exc.value.code == "collect_catalog_timeout" and exc.value.__cause__ is None
    assert time.monotonic() - started < 10
    admin = await asyncpg.connect(ADMIN_DSN)
    try:
        for _ in range(50):
            running = await admin.fetchval(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE query LIKE '%lente_098123c3%' AND pid <> pg_backend_pid()"
            )
            if running == 0:
                break
            await asyncio.sleep(0.1)
    finally:
        await admin.close()
    assert running == 0


async def test_lecture_du_catalogue_delai_par_defaut_dix_minutes(
    catalog_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sans délai donné, la lecture du catalogue est bornée à 10 minutes par requête ;
    la vérification de la connexion garde son propre délai."""
    from ossie_studio.databases import postgres
    from ossie_studio.databases.base import CATALOG_QUERY_TIMEOUT_SECONDS

    assert CATALOG_QUERY_TIMEOUT_SECONDS == 600
    seen: list[object] = []
    real_connect = postgres.asyncpg.connect

    async def spy(*args: object, **kwargs: object) -> asyncpg.Connection:
        seen.append(kwargs.get("command_timeout"))
        return await real_connect(*args, **kwargs)

    monkeypatch.setattr(postgres.asyncpg, "connect", spy)
    await _read(catalog_db)
    params, password = _params(ADMIN_DSN, catalog_db)
    await PostgresEngine().verify(params, password)
    assert seen == [600, None]
