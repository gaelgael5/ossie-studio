"""Une adresse désigne le même compte quelle que soit la casse (ticket 75931cee) : l'index
unique insensible à la casse (migration 0093), ce que fait la migration devant des comptes
déjà en double, la reprise au démarrage, et la lecture tant que des doublons existent.

La connexion, l'inscription et l'OIDC dans le cas courant (pas de doublon) sont dans
`test_login.py`, `test_login_routing.py`, `test_signup_flow.py` et `test_oidc_arrival.py`.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app import create_app
from ossie_studio.oidc.claims import VerifiedClaims
from ossie_studio.oidc.linking import LinkDecision, LinkOutcome
from ossie_studio.oidc.service import resolve_federated_login
from ossie_studio.users.emails import (
    EMAIL_UNIQUE_INDEX,
    db_email_case_duplicates,
    db_ensure_email_unique_index,
    db_find_users_by_email,
)
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, make_settings

MIGRATION = (
    Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0093_users_email_lower_unique.sql"
).read_text(encoding="utf-8")
UPPER, LOWER = "Jean.Dupont@exemple.fr", "jean.dupont@exemple.fr"
PASSWORD_UPPER, PASSWORD_LOWER = "motdepasse-solide-1", "motdepasse-solide-2"


async def _index_exists(app: FastAPI) -> bool:
    return bool(await db_fetchval(app, "SELECT to_regclass($1) IS NOT NULL", EMAIL_UNIQUE_INDEX))


async def _id_of(app: FastAPI, email: str) -> uuid.UUID:
    value = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", email)
    assert isinstance(value, uuid.UUID)
    return value


async def _execute(app: FastAPI, sql: str) -> None:
    """Comme le lanceur de migrations : un script entier, sans paramètre."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(sql)


async def _case_duplicates(app: FastAPI) -> tuple[uuid.UUID, uuid.UUID]:
    """Deux comptes qui ne diffèrent que par la casse, comme dans une base d'avant l'index."""
    await _execute(app, "DROP INDEX uq_users_email_lower")
    await create_plain_user(app, UPPER, PASSWORD_UPPER)
    await create_plain_user(app, LOWER, PASSWORD_LOWER)
    return await _id_of(app, UPPER), await _id_of(app, LOWER)


def _events(out: str, event: str) -> list[dict[str, Any]]:
    entries = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    return [e for e in entries if e.get("event") == event]


# --- L'index : la base tranche -------------------------------------------------------------


async def test_la_base_refuse_un_second_compte_a_la_casse_pres(app: FastAPI) -> None:
    assert await _index_exists(app)
    await create_plain_user(app, UPPER, PASSWORD_UPPER)
    with pytest.raises(asyncpg.UniqueViolationError):
        await create_plain_user(app, "JEAN.DUPONT@exemple.fr", PASSWORD_LOWER)
    await create_plain_user(app, "jeanne.dupont@exemple.fr", PASSWORD_LOWER)
    assert await db_fetchval(app, "SELECT count(*) FROM users") == 2


# --- La migration devant des comptes déjà en double ----------------------------------------


async def test_migration_devant_des_doublons_s_abstient_sans_echouer_ni_fusionner(
    app: FastAPI,
) -> None:
    upper, lower = await _case_duplicates(app)
    await _execute(app, MIGRATION)
    assert not await _index_exists(app)
    kept = await db_fetchval(app, "SELECT array_agg(id ORDER BY created_at) FROM users")
    assert kept == [upper, lower]


async def test_migration_sans_doublon_cree_l_index(app: FastAPI) -> None:
    await _execute(app, "DROP INDEX uq_users_email_lower")
    await create_plain_user(app, UPPER, PASSWORD_UPPER)
    await _execute(app, MIGRATION)
    assert await _index_exists(app)
    with pytest.raises(asyncpg.UniqueViolationError):
        await create_plain_user(app, LOWER, PASSWORD_LOWER)


# --- Au démarrage : nommer les doublons, puis créer l'index --------------------------------


async def test_demarrage_nomme_les_doublons_puis_cree_l_index_une_fois_resolus(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    _upper, lower = await _case_duplicates(app)
    capsys.readouterr()
    async with app.state.pool.acquire() as conn:
        assert await db_email_case_duplicates(conn) == [[UPPER, LOWER]]
        assert await db_ensure_email_unique_index(conn) is False
    assert not await _index_exists(app)
    [warned] = _events(capsys.readouterr().out, "users_email_case_duplicates")
    assert warned["groups"] == 1 and warned["emails"] == [[UPPER, LOWER]]
    assert warned["level"] == "warning"

    # Un administrateur résout le doublon : le démarrage suivant crée l'index.
    await db_fetchval(app, "DELETE FROM users WHERE id = $1", lower)
    async with app.state.pool.acquire() as conn:
        assert await db_ensure_email_unique_index(conn) is True
        assert await db_ensure_email_unique_index(conn) is True
    assert await _index_exists(app)
    out = capsys.readouterr().out
    assert len(_events(out, "users_email_unique_index_created")) == 1
    assert _events(out, "users_email_case_duplicates") == []
    with pytest.raises(asyncpg.UniqueViolationError):
        await create_plain_user(app, LOWER, PASSWORD_LOWER)


async def test_redemarrage_avec_doublons_l_application_demarre_et_les_nomme(
    tmp_path: Path, test_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_settings(tmp_path, test_database)
    first_app = create_app(settings)
    async with LifespanManager(first_app, startup_timeout=60):
        await _case_duplicates(first_app)
    capsys.readouterr()

    second_app = create_app(settings)
    async with LifespanManager(second_app, startup_timeout=60):
        [warned] = _events(capsys.readouterr().out, "users_email_case_duplicates")
        assert warned["emails"] == [[UPPER, LOWER]]
        assert not await _index_exists(second_app)
        await db_fetchval(second_app, "DELETE FROM users WHERE email = $1", LOWER)

    third_app = create_app(settings)
    async with LifespanManager(third_app, startup_timeout=60):
        assert await _index_exists(third_app)


# --- Lire tant que des doublons existent : la saisie exacte, sinon personne ----------------


async def test_recherche_saisie_exacte_d_abord_sinon_tous_les_comptes(app: FastAPI) -> None:
    upper, lower = await _case_duplicates(app)
    async with app.state.pool.acquire() as conn:
        assert [r["id"] for r in await db_find_users_by_email(conn, UPPER)] == [upper]
        assert [r["id"] for r in await db_find_users_by_email(conn, LOWER)] == [lower]
        ambiguous = await db_find_users_by_email(conn, "JEAN.DUPONT@EXEMPLE.FR")
        assert [r["id"] for r in ambiguous] == [upper, lower]
        assert await db_find_users_by_email(conn, "personne@exemple.fr") == []


async def test_connexion_avec_doublons_saisie_exacte_seulement_jamais_un_compte_au_hasard(
    client: AsyncClient, app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    await _case_duplicates(app)
    for email, password in ((UPPER, PASSWORD_UPPER), (LOWER, PASSWORD_LOWER)):
        opened = await client.post("/api/login", json={"email": email, "password": password})
        assert opened.status_code == 200, email
        assert opened.json()["user"]["email"] == email
        await client.post("/api/logout")
    # Chacun son mot de passe : celui de l'autre compte n'ouvre rien.
    crossed = await client.post("/api/login", json={"email": UPPER, "password": PASSWORD_LOWER})
    assert crossed.status_code == 401
    capsys.readouterr()
    # Ni l'un ni l'autre exactement : aucun compte n'est choisi, quel que soit le mot de passe.
    for password in (PASSWORD_UPPER, PASSWORD_LOWER):
        refused = await client.post(
            "/api/login", json={"email": "JEAN.DUPONT@EXEMPLE.FR", "password": password}
        )
        assert refused.status_code == 401
        assert refused.json()["error"] == "invalid_credentials"
    assert len(_events(capsys.readouterr().out, "login_email_ambiguous")) == 2


async def test_rattachement_oidc_avec_doublons_saisie_exacte_sinon_ambigu(app: FastAPI) -> None:
    _upper, lower = await _case_duplicates(app)
    async with app.state.pool.acquire() as conn:
        ambiguous = await resolve_federated_login(
            conn,
            "http://idp.test/realms/test",
            VerifiedClaims(subject="s30", email="JEAN.DUPONT@exemple.fr", email_verified=True),
        )
        exact = await resolve_federated_login(
            conn,
            "http://idp.test/realms/test",
            VerifiedClaims(subject="s31", email=LOWER, email_verified=True),
        )
    assert ambiguous == LinkDecision(LinkOutcome.AMBIGUOUS_EMAIL)
    assert exact == LinkDecision(LinkOutcome.LINKED_EXISTING, lower)
    assert await db_fetchval(app, "SELECT count(*) FROM users") == 2
    assert await db_fetchval(app, "SELECT count(*) FROM user_identities") == 1
