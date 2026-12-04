"""Page de bienvenue à la première entrée (epic 0b93ce3a, ticket def81316) : l'état « vue »
par compte, en base ; les espaces réellement ouverts avec leur profil ; le domaine cité
seulement s'il a une règle."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.db import migrate
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.test_signup_domain_rules import _readers_team, _team

PASSWORD = "motdepasse-solide"
URL = "/api/me/bienvenue"


async def _as(app: FastAPI, client: AsyncClient, email: str) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, email, PASSWORD)
    await login(client, email, PASSWORD)


async def _join(app: FastAPI, email: str, team_id: object) -> None:
    await db_fetchval(
        app,
        "INSERT INTO user_teams (user_id, team_id, origin) "
        "SELECT id, $2, 'domain' FROM users WHERE email = $1 RETURNING user_id",
        email,
        team_id,
    )


async def test_nouvel_arrivant_voit_ses_espaces_une_seule_fois(
    app: FastAPI, client: AsyncClient
) -> None:
    team, space = await _readers_team(app)
    await db_fetchval(
        app, "INSERT INTO domain_team_rules (domain, team_id) VALUES ($1, $2) RETURNING 1",
        "exemple.fr", team,
    )  # fmt: skip
    await _as(app, client, "a@exemple.fr")
    await _join(app, "a@exemple.fr", team)
    first = await client.get(URL)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "show": True,
        "domain": "exemple.fr",
        "spaces": [{"space_id": str(space), "space": "espace-x", "profile": "Lecteur"}],
    }
    assert (await client.post(f"{URL}/vue")).json() == {"ok": True}
    # Rangé en base : un autre navigateur (nouvelle session) ne la revoit pas.
    other = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    async with other:
        await login(other, "a@exemple.fr", PASSWORD)
        assert (await other.get(URL)).json() == {"show": False, "domain": None, "spaces": []}


async def test_sans_espace_et_domaine_sans_regle(app: FastAPI, client: AsyncClient) -> None:
    await _team(app, "Autre équipe")
    await _as(app, client, "b@ailleurs.fr")
    assert (await client.get(URL)).json() == {"show": True, "domain": None, "spaces": []}


async def test_compte_d_amorcage_ne_la_voit_pas(app: FastAPI, client: AsyncClient) -> None:
    from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD

    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert (await client.get(URL)).json()["show"] is False


async def test_anonyme_refuse(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401
    assert (await client.post(f"{URL}/vue")).status_code == 401


def test_migration_marque_les_comptes_existants_vus() -> None:
    found = [m for m in migrate.file_load_migrations() if m.name == "0079_user_welcome.sql"]
    assert found and "UPDATE users SET welcome_seen_at = now();" in found[0].sql
    assert Path(migrate.MIGRATIONS_DIR / found[0].name).is_file()
