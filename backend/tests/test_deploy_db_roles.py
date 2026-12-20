"""Compte de la base dans la stack d'installation (`deploy/compose.yaml`, service `db-roles`).

L'application ne se connecte plus avec le superutilisateur de la base : un superutilisateur
peut lire les fichiers du serveur et lancer des programmes (`COPY … TO PROGRAM`). Le
service ponctuel `db-roles` crée un compte propriétaire de la base, sans aucun droit
particulier, et lui transfère les objets d'une instance déjà installée. On rejoue ici son
script tel qu'il est écrit dans le compose, avec le psql du poste.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import pytest
import yaml

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import latest_version, run_migrations

from .databases import ADMIN_DSN, create_database, drop_database, dsn_of


class _ComposeLoader(yaml.SafeLoader):
    """Chargeur sûr qui lit aussi les étiquettes propres à Compose (`!reset`, `!override`)."""


def _compose_tag(loader: yaml.SafeLoader, _tag: str, node: yaml.Node) -> object:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_ComposeLoader.add_multi_constructor("!", _compose_tag)


def _load(path: Path) -> dict[str, Any]:
    data = yaml.load(path.read_text(encoding="utf-8"), _ComposeLoader)  # noqa: S506
    assert isinstance(data, dict)
    return data


DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
COMPOSE = _load(DEPLOY / "compose.yaml")
EXTERNE = _load(DEPLOY / "compose.base-externe.yaml")
SCRIPT = COMPOSE["configs"]["db-roles"]["content"]
ADMIN = urlsplit(ADMIN_DSN)

needs_psql = pytest.mark.skipif(shutil.which("psql") is None, reason="psql absent du poste")

# Objets d'un schéma de l'application dont le propriétaire n'est pas `role`.
FOREIGN_OWNED = """
SELECT 'schema ' || nspname FROM pg_namespace
 WHERE nspname NOT LIKE 'pg^_%' ESCAPE '^' AND nspname <> 'information_schema'
   AND pg_get_userbyid(nspowner) NOT IN ($1, 'pg_database_owner')
UNION ALL
SELECT 'relation ' || c.oid::regclass::text FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname NOT LIKE 'pg^_%' ESCAPE '^' AND n.nspname <> 'information_schema'
   AND pg_get_userbyid(c.relowner) <> $1
UNION ALL
SELECT 'routine ' || p.oid::regprocedure::text FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname NOT LIKE 'pg^_%' ESCAPE '^' AND n.nspname <> 'information_schema'
   AND pg_get_userbyid(p.proowner) <> $1
UNION ALL
SELECT 'type ' || t.oid::regtype::text FROM pg_type t
  JOIN pg_namespace n ON n.oid = t.typnamespace
 WHERE n.nspname NOT LIKE 'pg^_%' ESCAPE '^' AND n.nspname <> 'information_schema'
   AND pg_get_userbyid(t.typowner) <> $1
"""


def _run_script(database: str, role: str, password: str) -> subprocess.CompletedProcess[str]:
    """Le service `db-roles` : sa commande et ses variables, superutilisateur en PGUSER."""
    service = COMPOSE["services"]["db-roles"]
    command = list(service["command"])
    command[command.index("/db-roles.sql")] = "/dev/stdin"
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PGHOST": ADMIN.hostname or "127.0.0.1",
        "PGPORT": str(ADMIN.port or 5432),
        "PGUSER": ADMIN.username or "",
        "PGPASSWORD": ADMIN.password or "",
        "PGDATABASE": database,
        "OSSIE_DB_USER": role,
        "OSSIE_DB_PASSWORD": password,
    }
    return subprocess.run(
        command, input=SCRIPT, env=env, capture_output=True, text=True, check=False, timeout=60
    )


def _role_dsn(database: str, role: str, password: str) -> str:
    return f"postgresql://{role}:{password}@{ADMIN.hostname}:{ADMIN.port or 5432}/{database}"


async def _admin(sql: str, *args: object) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


@pytest.fixture
def role() -> str:
    return f"otest_role_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def databases(role: str) -> AsyncIterator[list[str]]:
    """Bases créées par le test, supprimées avant le compte (qui en est propriétaire)."""
    created: list[str] = []
    try:
        yield created
    finally:
        for name in created:
            await drop_database(name)
        await _admin(f'DROP ROLE IF EXISTS "{role}"')


def test_le_backend_n_utilise_plus_le_superutilisateur() -> None:
    backend = COMPOSE["services"]["backend"]
    url = backend["environment"]["DATABASE_URL"]
    assert url.startswith("postgresql://${OSSIE_DB_USER:-ossie_app}:${OSSIE_DB_PASSWORD}@db:")
    assert "POSTGRES_USER" not in url and "POSTGRES_PASSWORD" not in url
    assert backend["depends_on"]["db-roles"] == {"condition": "service_completed_successfully"}
    roles = COMPOSE["services"]["db-roles"]["environment"]
    assert roles["OSSIE_DB_PASSWORD"].startswith("${OSSIE_DB_PASSWORD:?")
    # Compose interpréterait un signe dollar du script comme une variable.
    assert "$" not in SCRIPT
    # En base externe, ni `db` ni `db-roles` : le compte vient de DATABASE_URL.
    assert EXTERNE["services"]["db-roles"]["profiles"] == ["base-integree"]


def test_console_litellm_ouverte_a_la_seule_machine_par_defaut() -> None:
    litellm = COMPOSE["services"]["litellm"]
    assert litellm["ports"] == ["${LITELLM_PORT:-127.0.0.1:4000}:4000"]
    # Le backend la joint par le réseau interne, pas par le port publié.
    assert "litellm" in COMPOSE["services"]["backend"]["networks"]
    assert "litellm" in litellm["networks"]


@needs_psql
async def test_instance_existante_passe_au_compte_sans_droit_particulier(
    migrated_template: str, role: str, databases: list[str]
) -> None:
    # Une instance installée avant ce compte : tout appartient au superutilisateur.
    name = await create_database(migrated_template)
    databases.append(name)
    password = uuid.uuid4().hex
    superuser_conn = await asyncpg.connect(dsn_of(name))
    try:
        # Ce que permet le superutilisateur et que le compte de l'application ne doit pas pouvoir.
        await superuser_conn.execute("COPY (SELECT 1) TO PROGRAM 'true'")
        before = await superuser_conn.fetch(FOREIGN_OWNED, role)
    finally:
        await superuser_conn.close()
    assert before, "la base copiée devrait appartenir au superutilisateur"

    result = _run_script(name, role, password)
    assert result.returncode == 0, result.stderr

    flags = await _admin(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin"
        " FROM pg_roles WHERE rolname = $1",
        role,
    )
    assert [tuple(flags[0])] == [(False, False, False, False, False, True)]
    owner = await _admin("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1", name)
    assert owner[0][0] == role

    conn = await asyncpg.connect(_role_dsn(name, role, password))
    try:
        assert await conn.fetch(FOREIGN_OWNED, role) == []
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("COPY (SELECT 1) TO PROGRAM 'true'")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("CREATE ROLE otest_intrus")
        # Le journal d'audit reste protégé par son déclencheur, désormais au compte.
        assert (
            await conn.fetchval(
                "SELECT pg_get_userbyid(p.proowner) FROM pg_trigger t"
                " JOIN pg_proc p ON p.oid = t.tgfoid WHERE NOT t.tgisinternal LIMIT 1"
            )
            == role
        )
    finally:
        await conn.close()

    # Rejouer le service à chaque déploiement : même résultat, aucune erreur.
    again = _run_script(name, role, password)
    assert again.returncode == 0, again.stderr


@needs_psql
async def test_installation_neuve_le_compte_joue_les_migrations(
    role: str, databases: list[str]
) -> None:
    name = await create_database(None)
    databases.append(name)
    password = uuid.uuid4().hex
    result = _run_script(name, role, password)
    assert result.returncode == 0, result.stderr

    pool = await create_pool(_role_dsn(name, role, password))
    try:
        assert await run_migrations(pool) == latest_version()
        async with pool.acquire() as conn:
            assert await conn.fetch(FOREIGN_OWNED, role) == []
    finally:
        await pool.close()


@needs_psql
async def test_refuse_le_superutilisateur_comme_compte_de_l_application(
    databases: list[str],
) -> None:
    name = await create_database(None)
    databases.append(name)
    result = _run_script(name, ADMIN.username or "", uuid.uuid4().hex)
    assert result.returncode != 0
    assert "OSSIE_DB_USER" in result.stderr
    still = await _admin("SELECT rolsuper FROM pg_roles WHERE rolname = $1", ADMIN.username or "")
    assert still[0][0] is True
