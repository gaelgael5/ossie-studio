"""Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
secrets et mes connexions, et moi je vois sa connexion Snowflake »).

- une connexion est à qui la crée : lui seul la voit, la teste, la supprime ;
- elle ne se partage plus (ticket d6c0e8f2) : une source ne cite qu'une connexion de son
  espace, et ce qu'une équipe partage est une connexion de l'espace ;
- l'administrateur global voit et gère la connexion personnelle d'un autre (ticket
  88bc0595) ; une autre personne ne la voit pas ;
- une connexion sans propriétaire (reprise) est réservée aux administrateurs ;
- la reprise donne à chaque connexion le créateur noté au journal d'audit.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.databases.salesforce import MODE_USER
from tests.conftest import db_fetchval
from tests.salesforce_org import CLIENT_ID, DOMAIN
from tests.space_connection_helpers import insert_bare_space, insert_space
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, _recording_github, admin, join  # noqa: F401 — fixtures partagées

MIGRATION = (
    Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0092_connection_owners.sql"
).read_text()
# Ticket 88bc0595 : une connexion personnelle se déclare dans un espace où l'on déclare
# des sources.
CAPS = ["connections:read", "connections:write", "sources:declare"]
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a005")


@pytest.fixture(autouse=True)
async def _space(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)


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
              "secret_slug": slug, "space_id": str(SPACE)},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _listed(http: AsyncClient) -> dict[str, Any]:
    answer = await http.get("/api/db-connections")
    assert answer.status_code == 200, answer.text
    return {c["label"]: c for c in answer.json()["connections"]}


async def test_une_connexion_est_a_qui_la_cree_et_ne_se_partage_pas(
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
    assert mine["PG d'Ana"]["owner"] == "me"
    # Qui voit une connexion personnelle la gère : la liste ne porte plus `can_manage`.
    assert "can_manage" not in mine["PG d'Ana"]
    # Bob ne voit pas la connexion d'Ana ; l'administrateur global la voit, comme celle
    # d'une autre personne (ticket 88bc0595).
    assert list(await _listed(bob)) == ["PG de Bob"]
    seen = await _listed(admin)
    assert sorted(seen) == ["PG d'Ana", "PG de Bob"]
    assert (seen["PG d'Ana"]["owner"], seen["PG d'Ana"]["owner_label"]) == (
        "person", "ana@example.org"
    )  # fmt: skip
    url = f"/api/db-connections/{ana_pg}"
    for attempt in (bob.get(f"{url}/schemas"), bob.post(f"{url}/test"), bob.delete(url)):
        refused = await attempt
        assert (refused.status_code, refused.json()["error"]) == (404, "db_connection_not_found")

    # Plus de partage : la route n'existe plus, la liste ne porte plus la case.
    assert (await ana.put(f"{url}/shared", json={"shared": True})).status_code == 404
    assert "shared" not in mine["PG d'Ana"]
    assert list(await _listed(bob)) == ["PG de Bob"]
    # Ana, elle, la teste et explore sa base comme avant.
    assert (await ana.post(f"{url}/test")).status_code == 200
    assert (await ana.get(f"{url}/schemas")).status_code == 200


async def test_connexion_sans_proprietaire_reservee_aux_administrateurs(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    connection_id = await _personal_pg(ana, "pg-ana", "Reprise")
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE db_connections SET owner_id = NULL, space_id = NULL")
    assert await _listed(ana) == {}
    seen = (await _listed(admin))["Reprise"]
    assert seen["owner"] == "application"
    assert "can_manage" not in seen
    assert (await admin.post(f"/api/db-connections/{connection_id}/test")).status_code == 200


async def test_la_reprise_donne_le_createur_du_journal(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    connection_id = await _personal_pg(ana, "pg-ana", "PG d'Ana")
    async with app.state.pool.acquire() as conn:
        # L'état d'avant : pas de propriétaire ; puis la migration (qui ajoute aussi la
        # colonne de partage, retirée depuis par la migration 0142).
        await conn.execute(
            "DROP INDEX uq_db_connection; DROP INDEX uq_connection_forge_url_identity; "
            "ALTER TABLE db_connections DROP COLUMN owner_id, "
            "ADD CONSTRAINT uq_db_connection UNIQUE (engine, target, identity); "
            "ALTER TABLE connections DROP COLUMN owner_id CASCADE, "
            "ADD CONSTRAINT uq_connection_forge_url_identity UNIQUE (forge, url, identity)"
        )
        await conn.execute(MIGRATION)
    owner = await db_fetchval(
        app, "SELECT u.email FROM db_connections c JOIN users u ON u.id = c.owner_id "
        "WHERE c.id = $1", connection_id,
    )  # fmt: skip
    assert owner == "ana@example.org"


async def test_supprimer_aussi_le_secret_supprime_le_secret_personnel_de_l_appelant(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    """Ticket 0c59c37d : la case « supprimer aussi le secret » ne supprimait jamais un
    secret personnel ; elle n'est proposée que si elle aura un effet."""
    ana = await join("ana@example.org", CAPS)
    first = await _personal_pg(ana, "pg-ana", "PG d'Ana")
    assert (await _listed(ana))["PG d'Ana"]["secret_deletable"] is True

    # Encore cité par une autre connexion : gardé.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO db_connections (label, slug, engine, target, params, secret_slug, "
            "identity, owner_id) SELECT 'Copie', 'copie', engine, target || '-2', params, "
            "secret_slug, identity, owner_id FROM db_connections"
        )
    copy_id = await db_fetchval(app, "SELECT id FROM db_connections WHERE label = 'Copie'")
    kept = await ana.delete(f"/api/db-connections/{copy_id}?delete_secret=true")
    assert kept.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'pg-ana'") == 1

    # Plus aucun usage : supprimé, avec sa ligne d'audit « personnelle ».
    removed = await ana.delete(f"/api/db-connections/{first}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'pg-ana'") == 0
    audit = await db_fetchval(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'secret' AND action = 'deleted' "
        "AND object_id = 'pg-ana'",
    )
    assert audit == {"personal": True}


async def test_supprimer_aussi_le_secret_d_une_connexion_de_forge_personnelle(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    """Ticket 0c59c37d, côté forge : même règle que pour une connexion de base."""
    _recording_github(app)
    ana = await join("ana@example.org", CAPS)
    secret = await ana.post(
        "/api/me/secrets",
        json={"slug": "gh-ana", "label": "Jeton", "category": "github", "value": "jeton-ana"},
    )
    assert secret.status_code == 201, secret.text
    created = await ana.post(
        "/api/connections",
        json={"space_id": str(SPACE),
            "label": "GH",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "gh-ana",
        },
    )
    assert created.status_code == 201, created.text
    listed = (await ana.get("/api/connections")).json()["connections"]
    assert [c["secret_deletable"] for c in listed] == [True]
    removed = await ana.delete(f"/api/connections/{created.json()['id']}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-ana'") == 0


async def test_supprimer_aussi_le_secret_ne_touche_jamais_le_secret_d_un_autre(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    ana = await join("ana@example.org", CAPS)
    connection_id = await _personal_pg(ana, "pg-ana", "Reprise")
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE db_connections SET owner_id = NULL, space_id = NULL")
    # L'administrateur (secrets:write) gère la connexion, pas le secret d'Ana.
    assert (await _listed(admin))["Reprise"]["secret_deletable"] is False
    removed = await admin.delete(f"/api/db-connections/{connection_id}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'pg-ana'") == 1


async def test_supprimer_sa_connexion_ne_coupe_pas_les_espaces_crees_avec(
    admin: AsyncClient,  # noqa: F811
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    """Ticket fd8c350e : deux espaces ont été créés avec la connexion d'Ana. Chacun en a
    reçu une copie, qui lui appartient : la connexion d'Ana ne sert donc aucun espace, sa
    suppression passe, et chaque espace garde sa connexion de dépôt et son jeton."""
    _recording_github(app)
    ana = await join("ana@example.org", CAPS)
    secret = await ana.post(
        "/api/me/secrets",
        json={"slug": "gh-ana", "label": "Jeton", "category": "github", "value": "jeton-ana"},
    )
    assert secret.status_code == 201, secret.text
    created = await ana.post(
        "/api/connections",
        json={"space_id": str(SPACE),
            "label": "GH",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "gh-ana",
        },
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["id"]
    async with app.state.pool.acquire() as conn:
        for name in ("Fusions", "Ventes"):
            await insert_space(
                conn, name=name, like=connection_id, repo_url=f"https://github.com/o/{name.lower()}"
            )
    listed = (await ana.get("/api/connections")).json()["connections"]
    # La connexion d'Ana ne sert aucun espace : la liste n'a plus de compteur d'espaces.
    assert [c["id"] for c in listed] == [connection_id]
    assert "used_by_spaces" not in listed[0]

    removed = await ana.delete(f"/api/connections/{connection_id}?delete_secret=true")
    assert removed.status_code == 204, removed.text
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-ana'") == 0
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT s.name, c.space_id = s.id AS own, c.secret_slug "
            "FROM git_spaces s JOIN connections c ON c.id = s.connection_id "
            "WHERE s.id <> $1 ORDER BY s.name",
            SPACE,
        )
        kept = await conn.fetchval(
            "SELECT count(*) FROM secrets WHERE slug = ANY($1::text[]) AND space_id IS NOT NULL",
            [r["secret_slug"] for r in rows],
        )
    assert [(r["name"], r["own"]) for r in rows] == [("Fusions", True), ("Ventes", True)]
    assert kept == 2


async def test_reconnecter_salesforce_reserve_au_proprietaire(
    app: FastAPI,
    join: Join,  # noqa: F811
) -> None:
    """« Se reconnecter » à Salesforce ouvre un parcours sur la connexion d'une personne :
    seule elle peut le faire. Une autre personne qui a les mêmes droits reçoit la réponse
    d'une connexion inconnue, et aucun parcours n'est ouvert pour elle."""
    ana = await join("ana@example.org", CAPS)
    bob = await join("bob@example.org", CAPS)
    secret = await ana.post(
        "/api/me/secrets",
        json={"slug": "sf-ana", "label": "Secret", "category": "salesforce", "value": "x"},
    )
    assert secret.status_code == 201, secret.text
    connection_id = await db_fetchval(
        app,
        "INSERT INTO db_connections (label, slug, engine, target, params, secret_slug, identity, "
        "server_version, last_status, owner_id) VALUES ('Org Acme', 'org-acme', 'salesforce', "
        "'acme.my.salesforce.com', $1, 'sf-ana', 'ana', '61.0', 'valid', "
        "(SELECT id FROM users WHERE email = 'ana@example.org')) RETURNING id",
        {"domain": DOMAIN, "client_id": CLIENT_ID, "mode": MODE_USER},
    )
    start = "/api/db-connections/salesforce/oauth/start"
    refused = await bob.post(start, json={"reconnect": str(connection_id)})
    assert (refused.status_code, refused.json()["error"]) == (404, "db_connection_not_found")
    assert await db_fetchval(app, "SELECT count(*) FROM salesforce_oauth_flows") == 0
    allowed = await ana.post(start, json={"reconnect": str(connection_id)})
    assert allowed.status_code == 200, allowed.text
    assert await db_fetchval(app, "SELECT count(*) FROM salesforce_oauth_flows") == 1
