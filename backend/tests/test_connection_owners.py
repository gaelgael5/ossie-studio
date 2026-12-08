"""Connexions par personne (Gael, 08/12/2026 : « quand f.uliani se connecte il voit mes
secrets et mes connexions, et moi je vois sa connexion Snowflake »).

- une connexion est à qui la crée : lui seul la voit, la teste, la supprime ;
- partagée, elle se voit et se choisit, sans se gérer ;
- un administrateur ne voit pas la connexion personnelle d'un autre ;
- une connexion sans propriétaire (reprise) est réservée aux administrateurs ;
- une connexion qu'on ne voit pas ne se choisit pas pour une source ;
- la reprise donne à chaque connexion le créateur noté au journal d'audit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from tests.conftest import db_fetchval
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, admin, join  # noqa: F401 — fixtures partagées

MIGRATION = (
    Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0092_connection_owners.sql"
).read_text()
CAPS = ["connections:read", "connections:write"]


async def _personal_pg(http: AsyncClient, slug: str, label: str) -> str:
    """Un secret personnel puis une connexion PostgreSQL ; rend l'id de la connexion."""
    secret = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": "Mot de passe", "category": "postgres", "value": PG_PASSWORD},
    )
    assert secret.status_code == 201, secret.text
    created = await http.post(
        "/api/db-connections",
        json={"label": label, "slug": slug, "engine": "postgres", "params": PG_PARAMS,
              "secret_slug": slug},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _listed(http: AsyncClient) -> dict[str, Any]:
    answer = await http.get("/api/db-connections")
    assert answer.status_code == 200, answer.text
    return {c["label"]: c for c in answer.json()["connections"]}


async def test_une_connexion_est_a_qui_la_cree_et_se_partage(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    bob = await join("bob@example.org", CAPS)
    ana_pg = await _personal_pg(ana, "pg-ana", "PG d'Ana")
    await _personal_pg(bob, "pg-bob", "PG de Bob")

    mine = await _listed(ana)
    assert list(mine) == ["PG d'Ana"]
    assert (mine["PG d'Ana"]["owner"], mine["PG d'Ana"]["can_manage"]) == ("me", True)
    # Ni Bob, ni l'administrateur ne voient la connexion d'Ana.
    assert list(await _listed(bob)) == ["PG de Bob"]
    assert await _listed(admin) == {}
    url = f"/api/db-connections/{ana_pg}"
    for attempt in (bob.get(f"{url}/schemas"), bob.post(f"{url}/test"), bob.delete(url)):
        refused = await attempt
        assert (refused.status_code, refused.json()["error"]) == (404, "db_connection_not_found")

    # Partagée : Bob la voit et la lit, sans la gérer.
    shared = await ana.put(f"{url}/shared", json={"shared": True})
    assert shared.status_code == 200, shared.text
    seen = (await _listed(bob))["PG d'Ana"]
    assert (seen["owner"], seen["shared"], seen["can_manage"]) == ("other", True, False)
    assert (await bob.get(f"{url}/schemas")).status_code == 200
    for attempt in (
        bob.post(f"{url}/test"),
        bob.delete(url),
        bob.put(f"{url}/shared", json={"shared": False}),
    ):
        assert (await attempt).status_code == 403
    assert (await ana.post(f"{url}/test")).status_code == 200


async def test_connexion_sans_proprietaire_reservee_aux_administrateurs(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    connection_id = await _personal_pg(ana, "pg-ana", "Reprise")
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE db_connections SET owner_id = NULL")
    assert await _listed(ana) == {}
    seen = (await _listed(admin))["Reprise"]
    assert (seen["owner"], seen["can_manage"]) == ("application", True)
    assert (await admin.post(f"/api/db-connections/{connection_id}/test")).status_code == 200


async def test_la_reprise_donne_le_createur_du_journal(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    connection_id = await _personal_pg(ana, "pg-ana", "PG d'Ana")
    async with app.state.pool.acquire() as conn:
        # L'état d'avant : ni propriétaire, ni partage ; puis la migration.
        await conn.execute(
            "DROP INDEX uq_db_connection; DROP INDEX uq_connection_forge_url_identity; "
            "ALTER TABLE db_connections DROP COLUMN owner_id, DROP COLUMN shared, "
            "ADD CONSTRAINT uq_db_connection UNIQUE (engine, target, identity); "
            "ALTER TABLE connections DROP COLUMN owner_id, DROP COLUMN shared, "
            "ADD CONSTRAINT uq_connection_forge_url_identity UNIQUE (forge, url, identity)"
        )
        await conn.execute(MIGRATION)
    owner = await db_fetchval(
        app, "SELECT u.email FROM db_connections c JOIN users u ON u.id = c.owner_id "
        "WHERE c.id = $1", connection_id,
    )  # fmt: skip
    assert owner == "ana@example.org"
