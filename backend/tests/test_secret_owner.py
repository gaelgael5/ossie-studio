"""Secrets : propriétaire et partage par l'administrateur (ticket docflow 8b109524).

- un secret sans propriétaire (tous ceux d'avant le ticket) reste réservé à
  l'administrateur des secrets ;
- chacun crée, voit, modifie et supprime ses secrets (« Mes secrets »), sans capacité ;
- personne ne voit, ne choisit ni ne modifie le secret d'un autre, par l'API non plus ;
- l'administrateur partage un secret sans propriétaire : tous peuvent le choisir, lui
  seul le modifie ; le partage retiré, il n'est plus proposé ni accepté ;
- supprimer une personne supprime ses secrets.

Les imports par API (usage fait au nom d'une personne) sont éprouvés dans
`test_import_rest.py`, le jeton de flux d'une surveillance dans `test_branch_watch.py`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.crypto import SecretValue
from ossie_studio.imports.rest import SECRET_AUTH
from ossie_studio.models import User
from ossie_studio.secretstore.access import resolve_secret_value_for, secret_actor
from ossie_studio.secretstore.categories import PERSONAL_CATEGORIES, SECRET_CATEGORIES
from ossie_studio.secretstore.service import SecretNotFoundError, resolve_secret_value
from tests.conftest import (
    bootstrap_admin,
    create_plain_user,
    db_fetch,
    db_fetchrow,
    db_fetchval,
    login,
    wire_fake_idp,
)
from tests.fake_forge import GOOD_TOKEN, fake_github_app
from tests.fake_idp import FakeIdP
from tests.fake_listmonk import TOKEN as LISTMONK_TOKEN
from tests.fake_listmonk import URL as LISTMONK_URL
from tests.fake_listmonk import FakeListmonk
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD

PASSWORD = "motdepasse-solide"
VALEUR = "jeton-personnel-tres-secret-4242"
VALEUR_ADMIN = "jeton-de-l-administrateur-7777"
# Faille H4 : un secret partagé ne part que vers ses cibles. Ces tests éprouvent qui peut
# choisir un secret ; `_share` lui pose pour cibles les destinations de leurs usages (où il
# part est éprouvé dans `test_secret_targets.py`).
API = "https://api.example.com"
SHARED_TARGETS = ["https://github.com", f"{PG_PARAMS['host']}:{PG_PARAMS['port']}", API]
SHARED_TARGETS += ["http://idp.test", LISTMONK_URL]
MIGRATION = (
    Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0075_secret_owner_shared.sql"
).read_text()

Join = Callable[..., Awaitable[AsyncClient]]


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


@pytest.fixture
async def join(app: FastAPI) -> AsyncIterator[Join]:
    """Ouvre la session d'une personne : sans aucune capacité, ou avec celles de `caps`."""
    opened: list[AsyncClient] = []

    async def _join(email: str, caps: Sequence[str] = ()) -> AsyncClient:
        await create_plain_user(app, email, PASSWORD)
        if caps:
            async with app.state.pool.acquire() as conn:
                profile = await conn.fetchval(
                    "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
                    email,
                    list(caps),
                )
                await conn.execute(
                    "UPDATE users SET profile_id = $2 WHERE email = $1", email, profile
                )
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        opened.append(http)
        await login(http, email, PASSWORD)
        return http

    yield _join
    for http in opened:
        await http.aclose()


async def _admin_secret(
    admin: AsyncClient,
    slug: str,
    category: str = "api_token",
    value: str = VALEUR_ADMIN,
    **more: str,
) -> None:
    created = await admin.post(
        "/api/secrets",
        json={"slug": slug, "label": f"Secret {slug}", "category": category, "value": value} | more,
    )
    assert created.status_code == 201, created.text


async def _my_secret(
    http: AsyncClient, slug: str, category: str = "api_token", value: str = VALEUR
) -> None:
    created = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": f"Secret {slug}", "category": category, "value": value},
    )
    assert created.status_code == 201, created.text


async def _share(admin: AsyncClient, slug: str, shared: bool = True) -> None:
    changed = await admin.put(f"/api/secrets/{slug}/shared", json={"shared": shared})
    assert changed.status_code == 200, changed.text
    assert changed.json()["shared"] is shared
    if shared:
        posed = await admin.put(f"/api/secrets/{slug}/targets", json={"targets": SHARED_TARGETS})
        assert posed.status_code == 200, posed.text


async def _legacy(app: FastAPI, slug: str) -> None:
    """Remet un secret dans l'état d'avant le ticket : son partage n'a jamais été réglé."""
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = NULL WHERE slug = $1", slug)


async def _choices(http: AsyncClient, usage: str = "person", category: str = "") -> list[Any]:
    answer = await http.get(
        "/api/me/secrets/choices", params={"usage": usage, "category": category}
    )
    assert answer.status_code == 200, answer.text
    listed: list[Any] = answer.json()["secrets"]
    return listed


async def _user(app: FastAPI, email: str) -> User:
    row = await db_fetchrow(app, "SELECT * FROM users WHERE email = $1", email)
    assert row is not None
    return User.from_row(row)


async def _clear(app: FastAPI, slug: str) -> str:
    """La valeur en clair d'un secret, lue en base (jamais par l'API)."""
    encrypted = await db_fetchval(app, "SELECT value_encrypted FROM secrets WHERE slug = $1", slug)
    assert isinstance(encrypted, bytes)
    revealed: str = app.state.crypto.decrypt(encrypted).reveal()
    return revealed


def _not_found(slug: str) -> tuple[int, dict[str, Any]]:
    return 404, {"error": "secret_not_found", "error_args": {"slug": slug}}


# --- Critère 1 : les secrets existants, sans migration, à l'administrateur seulement ------


async def test_migration_les_secrets_existants_restent_sans_proprietaire_ni_partage(
    app: FastAPI,
) -> None:
    await create_plain_user(app, "ana@example.org", PASSWORD)
    ana = (await _user(app, "ana@example.org")).id
    insert = (
        "INSERT INTO secrets (slug, label, category, value_encrypted{}) "
        "VALUES ($1, 'Libellé', 'github', '\\x00'{})"
    )
    async with app.state.pool.acquire() as conn:
        # La table d'avant le ticket, avec un secret dedans ; puis la migration.
        await conn.execute("ALTER TABLE secrets DROP COLUMN owner_id, DROP COLUMN shared")
        await conn.execute(insert.format("", ""), "ancien")
        await conn.execute(MIGRATION)
        row = await conn.fetchrow("SELECT * FROM secrets WHERE slug = 'ancien'")
        assert (row["owner_id"], row["shared"]) == (None, None)
        assert (row["label"], row["category"], row["value_encrypted"]) == (
            "Libellé",
            "github",
            b"\x00",
        )
        # Un secret créé ensuite : réservé à l'administrateur tant qu'il ne le partage pas.
        await conn.execute(insert.format("", ""), "nouveau")
        assert await conn.fetchval("SELECT shared FROM secrets WHERE slug = 'nouveau'") is False
        # Le secret d'une personne ne se partage pas.
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(insert.format(", owner_id, shared", ", $2, true"), "perso", ana)


async def test_secret_existant_visible_et_utilisable_par_l_administrateur_seulement(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    wire_fake_idp(app, fake_github_app())
    await _admin_secret(admin, "ancien", "github", GOOD_TOKEN)
    await _legacy(app, "ancien")
    ana = await join("ana@example.org")

    # L'administrateur le voit, le choisit et s'en sert comme avant.
    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert [(s["slug"], s["shared"], s["used_by"]) for s in listed] == [("ancien", False, 0)]
    assert [c["slug"] for c in await _choices(admin, "application", "github")] == ["ancien"]
    connection = await admin.post(
        "/api/connections",
        json={
            "label": "GitHub",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "ancien",
        },
    )
    assert connection.status_code == 201, connection.text
    async with app.state.pool.acquire() as conn:
        value = await resolve_secret_value(
            conn, app.state.crypto, "ancien", target="https://github.com"
        )
    assert value.reveal() == GOOD_TOKEN

    # Une autre personne : ni la liste de l'administrateur, ni la sienne, ni le choix.
    assert (await ana.get("/api/secrets")).status_code == 403
    assert (await ana.get("/api/me/secrets")).json()["secrets"] == []
    for usage in ("person", "application"):
        assert await _choices(ana, usage) == []
    # Ni le modifier ni le supprimer : il répond comme un slug inconnu.
    for answer in (
        await ana.put("/api/me/secrets/ancien/value", json={"value": "autre-valeur"}),
        await ana.put("/api/me/secrets/ancien/label", json={"label": "Autre"}),
        await ana.delete("/api/me/secrets/ancien"),
    ):
        assert (answer.status_code, answer.json()) == _not_found("ancien")
    unknown = await ana.delete("/api/me/secrets/inconnu")
    assert (unknown.status_code, unknown.json()) == _not_found("inconnu")
    assert await _clear(app, "ancien") == GOOD_TOKEN
    assert await db_fetchval(app, "SELECT label FROM secrets") == "Secret ancien"


# --- « Mes secrets » : chacun gère les siens, sans capacité -------------------------------


async def test_mes_secrets_creer_voir_modifier_supprimer_sans_capacite(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    created = await ana.post(
        "/api/me/secrets",
        json={"slug": "jeton-ana", "label": "Mon jeton", "category": "api_token", "value": VALEUR},
    )
    assert created.status_code == 201, created.text
    assert created.json()["shared"] is False
    row = await db_fetchrow(app, "SELECT * FROM secrets WHERE slug = 'jeton-ana'")
    assert row is not None
    assert (row["owner_id"], row["shared"]) == ((await _user(app, "ana@example.org")).id, False)
    assert VALEUR.encode() not in row["value_encrypted"]

    listing = await ana.get("/api/me/secrets")
    assert [(s["slug"], s["label"]) for s in listing.json()["secrets"]] == [
        ("jeton-ana", "Mon jeton")
    ]
    chosen = await _choices(ana, "person", "api_token")
    assert [(c["slug"], c["mine"], c["shared"]) for c in chosen] == [("jeton-ana", True, False)]

    replaced = await ana.put("/api/me/secrets/jeton-ana/value", json={"value": "nouvelle-valeur"})
    assert replaced.status_code == 200, replaced.text
    assert await _clear(app, "jeton-ana") == "nouvelle-valeur"
    renamed = await ana.put("/api/me/secrets/jeton-ana/label", json={"label": "Renommé"})
    assert renamed.json()["label"] == "Renommé"
    # Aucune réponse ne rend la valeur.
    for answer in (created, listing, replaced, renamed):
        assert VALEUR not in answer.text and "nouvelle-valeur" not in answer.text
        assert "value" not in answer.text

    assert (await ana.delete("/api/me/secrets/jeton-ana")).status_code == 204
    assert (await ana.get("/api/me/secrets")).json()["secrets"] == []
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 0


async def test_mes_secrets_eprouver_une_connexion_exige_connections_write(
    admin: AsyncClient, join: Join, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 3f0e7a70 : `verify` fait ouvrir au serveur une connexion vers l'adresse
    saisie ; sans `connections:write`, refus avant tout appel sortant."""
    from ossie_studio.databases import registry

    tried: list[str] = []
    real_get_engine = registry.get_engine

    def spy(engine: str) -> Any:
        tried.append(engine)
        return real_get_engine(engine)

    monkeypatch.setattr(registry, "get_engine", spy)

    def body(slug: str, verify: bool) -> dict[str, Any]:
        sent: dict[str, Any] = {
            "slug": slug,
            "label": slug,
            "category": "postgres",
            "value": PG_PASSWORD,
        }
        return sent | ({"verify": {"engine": "postgres", "params": PG_PARAMS}} if verify else {})

    nobody = await join("rien@example.org")
    refused = await nobody.post("/api/me/secrets", json=body("pg-rien", True))
    assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
    assert tried == []
    assert (await nobody.get("/api/me/secrets")).json()["secrets"] == []
    # Sans `verify`, ranger son secret reste ouvert à toute personne connectée.
    assert (await nobody.post("/api/me/secrets", json=body("pg-rien", False))).status_code == 201

    manager = await join("gest@example.org", ["connections:read", "connections:write"])
    verified = await manager.post("/api/me/secrets", json=body("pg-gest", True))
    assert verified.status_code == 201, verified.text
    assert tried == ["postgres"]


async def test_mes_secrets_seulement_les_categories_d_une_personne(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    body = (await ana.get("/api/me/secrets")).json()
    assert list(body["categories"]) == list(PERSONAL_CATEGORIES)
    assert list(body["category_inputs"]) == list(PERSONAL_CATEGORIES)
    # Un jeton de forge, un mot de passe de base… sont des secrets de l'application.
    for category in sorted(set(SECRET_CATEGORIES) - set(PERSONAL_CATEGORIES)):
        refused = await ana.post(
            "/api/me/secrets",
            json={"slug": "intrus", "label": "Intrus", "category": category, "value": "valeur-x"},
        )
        assert refused.status_code == 400, category
        assert refused.json()["error_args"]["fields"] == ["secret_category_not_personal"]
    unknown = await ana.post(
        "/api/me/secrets",
        json={"slug": "intrus", "label": "Intrus", "category": "inconnue", "value": "valeur-x"},
    )
    assert "secret_category_unknown" in unknown.json()["error_args"]["fields"]
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 0


def test_les_categories_d_une_personne_couvrent_les_imports_par_api() -> None:
    # Un usage fait au nom d'une personne doit pouvoir prendre son secret.
    assert set(SECRET_AUTH) <= set(PERSONAL_CATEGORIES) <= set(SECRET_CATEGORIES)


# --- Critère 2 : le secret d'un autre, ni vu, ni choisi, ni modifié -----------------------


async def test_une_personne_ne_voit_ni_ne_modifie_le_secret_d_une_autre(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    bob = await join("bob@example.org")
    await _my_secret(ana, "jeton-ana")

    assert (await bob.get("/api/me/secrets")).json()["secrets"] == []
    for usage in ("person", "application"):
        assert await _choices(bob, usage) == []
    answers = [
        await bob.put("/api/me/secrets/jeton-ana/value", json={"value": "valeur-de-bob"}),
        await bob.put("/api/me/secrets/jeton-ana/label", json={"label": "À Bob"}),
        await bob.delete("/api/me/secrets/jeton-ana"),
    ]
    for answer in answers:
        assert (answer.status_code, answer.json()) == _not_found("jeton-ana")
    # Le slug est unique dans toute la table : le refus ne dit rien d'autre du secret.
    taken = await bob.post(
        "/api/me/secrets",
        json={"slug": "jeton-ana", "label": "À Bob", "category": "api_key", "value": "valeur-x"},
    )
    assert taken.status_code == 409
    assert taken.json() == {"error": "secret_slug_taken", "error_args": {"slug": "jeton-ana"}}
    for answer in [*answers, taken]:
        assert VALEUR not in answer.text

    row = await db_fetchrow(app, "SELECT * FROM secrets")
    assert row is not None
    assert (row["label"], row["category"]) == ("Secret jeton-ana", "api_token")
    assert row["owner_id"] == (await _user(app, "ana@example.org")).id
    assert await _clear(app, "jeton-ana") == VALEUR


async def test_l_administrateur_ne_gere_pas_le_secret_d_une_personne(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    await _my_secret(ana, "jeton-ana")

    assert (await admin.get("/api/secrets")).json()["secrets"] == []
    assert (await admin.get("/api/me/secrets")).json()["secrets"] == []
    for usage in ("person", "application"):
        assert await _choices(admin, usage) == []
    for answer in (
        await admin.put("/api/secrets/jeton-ana/value", json={"value": "valeur-admin"}),
        await admin.put("/api/secrets/jeton-ana/label", json={"label": "À l'admin"}),
        await admin.put("/api/secrets/jeton-ana/shared", json={"shared": True}),
        await admin.delete("/api/secrets/jeton-ana"),
        await admin.delete("/api/me/secrets/jeton-ana"),
    ):
        assert (answer.status_code, answer.json()) == _not_found("jeton-ana")
    assert await _clear(app, "jeton-ana") == VALEUR
    assert await db_fetchval(app, "SELECT shared FROM secrets") is False


# --- Critère 3 : le partage par l'administrateur ------------------------------------------


async def test_partager_est_reserve_a_l_administrateur(admin: AsyncClient, join: Join) -> None:
    await _admin_secret(admin, "commun")
    ana = await join("ana@example.org")
    lecteur = await join("lecteur@example.org", ["secrets:read"])
    for http in (ana, lecteur):
        refused = await http.put("/api/secrets/commun/shared", json={"shared": True})
        assert refused.status_code == 403
    await _share(admin, "commun")
    assert (await admin.get("/api/secrets")).json()["secrets"][0]["shared"] is True
    unknown = await admin.put("/api/secrets/inconnu/shared", json={"shared": True})
    assert (unknown.status_code, unknown.json()) == _not_found("inconnu")


async def test_secret_partage_choisi_par_tous_modifie_par_l_administrateur_seul(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    await _admin_secret(admin, "commun")
    ana = await join("ana@example.org")
    assert await _choices(ana) == []

    await _share(admin, "commun")
    for usage in ("person", "application"):
        chosen = await _choices(ana, usage, "api_token")
        assert [(c["slug"], c["label"], c["mine"], c["shared"]) for c in chosen] == [
            ("commun", "Secret commun", False, True)
        ]
        assert VALEUR_ADMIN not in json.dumps(chosen) and "value" not in chosen[0]
    # Choisi par tous, il n'entre pas pour autant dans « Mes secrets ».
    assert (await ana.get("/api/me/secrets")).json()["secrets"] == []
    for answer in (
        await ana.put("/api/me/secrets/commun/value", json={"value": "valeur-d-ana"}),
        await ana.put("/api/me/secrets/commun/label", json={"label": "À Ana"}),
        await ana.delete("/api/me/secrets/commun"),
    ):
        assert (answer.status_code, answer.json()) == _not_found("commun")
    for answer in (
        await ana.put("/api/secrets/commun/value", json={"value": "valeur-d-ana"}),
        await ana.put("/api/secrets/commun/label", json={"label": "À Ana"}),
        await ana.delete("/api/secrets/commun"),
    ):
        assert answer.status_code == 403
    assert await _clear(app, "commun") == VALEUR_ADMIN

    # L'administrateur, lui, le modifie ; le partage est gardé.
    replaced = await admin.put("/api/secrets/commun/value", json={"value": "valeur-changee"})
    assert (replaced.status_code, replaced.json()["shared"]) == (200, True)
    assert await _clear(app, "commun") == "valeur-changee"

    # Partage retiré : plus proposé à personne d'autre.
    await _share(admin, "commun", False)
    for usage in ("person", "application"):
        assert await _choices(ana, usage) == []
    assert [c["slug"] for c in await _choices(admin)] == ["commun"]
    assert (await admin.delete("/api/secrets/commun")).status_code == 204


async def test_resolution_au_nom_d_une_personne(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """La règle d'un usage fait au nom d'une personne (`resolve_secret_value_for`) : son
    secret, un secret partagé, ou un secret sans propriétaire pour l'administrateur ; tout
    le reste est la même erreur explicite, y compris après le retrait du partage."""
    ana = await join("ana@example.org")
    await join("bob@example.org")
    await _my_secret(ana, "jeton-ana")
    await _admin_secret(admin, "commun")
    crypto = app.state.crypto

    async def value(email: str, slug: str) -> str:
        async with app.state.pool.acquire() as conn:
            actor = await secret_actor(conn, await _user(app, email))
            return (await resolve_secret_value_for(conn, crypto, slug, actor, target=API)).reveal()

    async def refused(email: str, slug: str) -> bool:
        with pytest.raises(SecretNotFoundError):
            await value(email, slug)
        return True

    admin_email = str(await db_fetchval(app, "SELECT email FROM users WHERE is_bootstrap"))
    assert await value("ana@example.org", "jeton-ana") == VALEUR
    assert await refused("bob@example.org", "jeton-ana")
    assert await refused(admin_email, "jeton-ana")
    assert await value(admin_email, "commun") == VALEUR_ADMIN
    assert await refused("ana@example.org", "commun")
    assert await refused("ana@example.org", "inconnu")
    await _share(admin, "commun")
    assert await value("ana@example.org", "commun") == VALEUR_ADMIN
    await _share(admin, "commun", False)
    assert await refused("ana@example.org", "commun")
    # Un secret d'avant le ticket n'est pas davantage lu pour une autre personne.
    await _legacy(app, "commun")
    assert await refused("ana@example.org", "commun")
    assert await value(admin_email, "commun") == VALEUR_ADMIN


# --- L'audit : chaque changement, jamais la valeur ----------------------------------------


async def test_audit_des_secrets_d_une_personne_et_du_partage(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    await _my_secret(ana, "jeton-ana")
    await ana.put("/api/me/secrets/jeton-ana/value", json={"value": "valeur-suivante"})
    await ana.put("/api/me/secrets/jeton-ana/label", json={"label": "Renommé"})
    await ana.delete("/api/me/secrets/jeton-ana")
    await _admin_secret(admin, "commun")
    await _share(admin, "commun")
    await _share(admin, "commun", False)

    rows = await db_fetch(
        app,
        "SELECT actor_label, action, object_id, object_label, detail FROM audit_log "
        "WHERE object_type = 'secret' ORDER BY id",
    )
    lines = [(r["actor_label"], r["action"], r["object_id"], r["detail"]) for r in rows]
    admin_email = await db_fetchval(app, "SELECT email FROM users WHERE is_bootstrap")
    assert lines == [
        ("ana@example.org", "created", "jeton-ana", {"category": "api_token", "personal": True}),
        ("ana@example.org", "updated", "jeton-ana", {"change": "value_replaced", "personal": True}),
        ("ana@example.org", "updated", "jeton-ana", {"change": "label", "personal": True}),
        ("ana@example.org", "deleted", "jeton-ana", {"personal": True}),
        (admin_email, "created", "commun", {"category": "api_token"}),
        (admin_email, "updated", "commun", {"change": "shared"}),
        # Faille H4 : les cibles posées par `_share`, auditées elles aussi.
        (admin_email, "updated", "commun", {"change": "targets", "targets": SHARED_TARGETS}),
        (admin_email, "updated", "commun", {"change": "unshared"}),
    ]
    assert [r["object_label"] for r in rows][-2:] == ["Secret commun", "Secret commun"]
    stored = json.dumps([dict(r) for r in rows], default=str)
    for secret in (VALEUR, "valeur-suivante", VALEUR_ADMIN):
        assert secret not in stored


# --- Le choix d'un secret, vérifié par chaque route qui en enregistre un -------------------
#
# Les objets de l'application ne prennent qu'un secret sans propriétaire que l'appelant
# peut choisir : partagé, ou n'importe lequel pour l'administrateur des secrets. Un secret
# qu'il ne peut pas choisir répond comme un slug inconnu.


async def _personal_row(app: FastAPI, email: str, slug: str, category: str) -> None:
    """Le secret d'une personne dans une catégorie de l'application : l'API ne permet pas
    de le créer ; la règle doit tenir même s'il existait."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id) "
            "VALUES ($1, 'Perso', $2, $3, (SELECT id FROM users WHERE email = $4))",
            slug,
            category,
            app.state.crypto.encrypt(SecretValue(GOOD_TOKEN)),
            email,
        )


def _connection(slug: str, label: str = "GitHub") -> dict[str, str]:
    return {"label": label, "forge": "github", "url": "https://github.com", "secret_slug": slug}


async def test_connexion_de_forge_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    wire_fake_idp(app, fake_github_app())
    await _admin_secret(admin, "gh-reserve", "github", GOOD_TOKEN)
    await _admin_secret(admin, "gh-commun", "github", GOOD_TOKEN)
    await _share(admin, "gh-commun")
    ana = await join("ana@example.org", ["connections:read", "connections:write"])
    await _personal_row(app, "ana@example.org", "gh-ana", "github")

    unknown = await ana.post("/api/connections", json=_connection("inconnu"))
    assert (unknown.status_code, unknown.json()["error"]) == (400, "connection_secret_invalid")
    # Le secret de la personne est accepté depuis les connexions par personne
    # (08/12/2026, `test_connection_owners.py`) ; celui de l'administrateur, non partagé, non.
    for slug in ("gh-reserve",):
        refused = await ana.post("/api/connections", json=_connection(slug))
        # La même réponse que pour un slug inconnu : rien ne dit que le secret existe.
        assert refused.status_code == 400
        assert refused.json() == {
            "error": "connection_secret_invalid",
            "error_args": {"slug": slug},
        }
    assert await db_fetchval(app, "SELECT count(*) FROM connections") == 0

    created = await ana.post("/api/connections", json=_connection("gh-commun"))
    assert created.status_code == 201, created.text
    connection_id = created.json()["id"]

    # Partage retiré : la connexion garde son secret (elle sert l'application), qui reste
    # accepté tant qu'il n'est pas changé ; il ne peut plus être choisi de nouveau.
    await _share(admin, "gh-commun", False)
    url = f"/api/connections/{connection_id}"
    update = {"label": "Renommée", "url": "https://github.com"}
    kept = await ana.put(url, json={**update, "secret_slug": "gh-commun"})
    assert kept.status_code == 200, kept.text
    changed = await ana.put(url, json={**update, "secret_slug": "gh-reserve"})
    assert (changed.status_code, changed.json()["error"]) == (400, "connection_secret_invalid")
    again = await ana.post("/api/connections", json=_connection("gh-commun", "Autre"))
    assert (again.status_code, again.json()["error"]) == (400, "connection_secret_invalid")
    assert await db_fetchval(app, "SELECT secret_slug FROM connections") == "gh-commun"

    # Supprimer la connexion « avec son secret » ne supprime pas le secret de
    # l'administrateur : il faut le droit de le modifier.
    removed = await ana.delete(f"/api/connections/{connection_id}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-commun'") == 1


async def test_connexion_de_base_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    await _admin_secret(admin, "pg-reserve", "postgres", PG_PASSWORD)
    ana = await join("ana@example.org", ["connections:read", "connections:write"])

    def body(slug: str) -> dict[str, Any]:
        return {"label": "PG", "engine": "postgres", "params": PG_PARAMS, "secret_slug": slug}

    unknown = await ana.post("/api/db-connections", json=body("inconnu"))
    refused = await ana.post("/api/db-connections", json=body("pg-reserve"))
    assert (refused.status_code, refused.json()) == (unknown.status_code, unknown.json())
    assert (refused.status_code, refused.json()["error"]) == (400, "db_connection_secret_invalid")

    await _share(admin, "pg-reserve")
    created = await ana.post("/api/db-connections", json=body("pg-reserve"))
    assert created.status_code == 201, created.text
    connection_id = await db_fetchval(app, "SELECT id FROM db_connections")
    removed = await ana.delete(f"/api/db-connections/{connection_id}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'pg-reserve'") == 1


async def test_connecteur_oidc_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Déclarer un connecteur OIDC, donc choisir son secret, est réservé à l'administrateur
    (`test_oidc_reglages_admin.py`) : `oidc:write` n'y choisit aucun secret, même partagé.
    Il peut retirer le connecteur, sans supprimer pour autant le secret de l'administrateur."""
    wire_fake_idp(app, FakeIdP().app())
    await _admin_secret(admin, "oidc-reserve", "oidc", "secret-du-client")
    await _share(admin, "oidc-reserve")
    ana = await join("ana@example.org", ["oidc:read", "oidc:write"])

    def body(slug: str) -> dict[str, str]:
        return {
            "label": "Mon IdP",
            "issuer": "http://idp.test/realms/test",
            "client_id": "client-x",
            "client_secret_slug": slug,
            "scopes": "openid email profile",
        }

    for slug in ("inconnu", "oidc-reserve"):
        refused = await ana.post("/api/oidc/connectors", json=body(slug))
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
    assert await db_fetchval(app, "SELECT count(*) FROM oidc_connectors") == 0

    created = await admin.post("/api/oidc/connectors", json=body("oidc-reserve"))
    assert created.status_code == 201, created.text
    connector_id = await db_fetchval(app, "SELECT id FROM oidc_connectors")
    removed = await ana.delete(f"/api/oidc/connectors/{connector_id}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'oidc-reserve'") == 1


async def test_serveur_de_mail_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Les secrets Listmonk proposés suivent le droit de les choisir (ticket 8b109524) ;
    enregistrer et tester le serveur sont réservés à l'administrateur (les mails et leurs
    jetons partent par lui, `test_signup_links.py`) : même un secret partagé ne laisse pas
    un compte de réglages y toucher, et aucun appel ne part."""
    fake = FakeListmonk()
    hosts = _recording_listmonk(app, fake)
    api_user, token = LISTMONK_TOKEN.split(":", 1)
    await _admin_secret(admin, "listmonk", "listmonk", token, username=api_user)
    ana = await join("ana@example.org", ["settings:read", "settings:write"])
    form = {"url": LISTMONK_URL, "secret_slug": "listmonk"}

    assert (await ana.get("/api/mail/server")).json()["secrets"] == []
    await _share(admin, "listmonk")
    assert (await ana.get("/api/mail/server")).json()["secrets"] == [
        {"slug": "listmonk", "label": "Secret listmonk"}
    ]
    for slug in ("listmonk", "inconnu"):
        body = {**form, "secret_slug": slug}
        assert (await ana.put("/api/mail/server", json=body)).status_code == 403
        assert (await ana.post("/api/mail/server/test", json=body)).status_code == 403
    assert hosts == []
    assert await db_fetchval(app, "SELECT count(*) FROM mail_server") == 0


def _recording_listmonk(app: FastAPI, fake: FakeListmonk) -> list[str]:
    """Branche le faux Listmonk en notant l'hôte de chaque appel sortant."""
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return fake.handler(request)

    transport = httpx.MockTransport(handler)
    app.state.http_client_factory = lambda: AsyncClient(transport=transport)
    return hosts


async def test_serveur_de_mail_secret_en_place_vers_autre_adresse_refuse_sans_appel(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Ticket 381fa462 : choisir l'adresse où part un secret, c'est le choisir. Seul
    l'administrateur enregistre et teste le serveur : un compte de réglages ne change pas
    l'adresse, et aucun appel ne part ; l'administrateur la change librement."""
    fake = FakeListmonk()
    hosts = _recording_listmonk(app, fake)
    api_user, token = LISTMONK_TOKEN.split(":", 1)
    await _admin_secret(admin, "listmonk", "listmonk", token, username=api_user)
    form = {"url": LISTMONK_URL, "secret_slug": "listmonk"}
    assert (await admin.put("/api/mail/server", json=form)).status_code == 200
    ana = await join("ana@example.org", ["settings:read", "settings:write"])
    elsewhere = {**form, "url": "https://autre.example"}

    hosts.clear()
    for body in (elsewhere, form):
        assert (await ana.post("/api/mail/server/test", json=body)).status_code == 403
        assert (await ana.put("/api/mail/server", json=body)).status_code == 403
    assert hosts == []
    assert await db_fetchval(app, "SELECT url FROM mail_server") == LISTMONK_URL

    assert (await admin.post("/api/mail/server/test", json=elsewhere)).json() == {"ok": True}
    assert hosts == ["autre.example"]
    # Partagé, le secret ne part que vers ses cibles, pour l'administrateur aussi (faille
    # H4) : une autre adresse est refusée sans appel, jusqu'à ce qu'il l'y ajoute.
    await _share(admin, "listmonk")
    hosts.clear()
    refused = (await admin.post("/api/mail/server/test", json=elsewhere)).json()
    assert refused["error"] == "secret_target_not_allowed"
    assert hosts == []
    targets = {"targets": [*SHARED_TARGETS, "https://autre.example"]}
    assert (await admin.put("/api/secrets/listmonk/targets", json=targets)).status_code == 200
    assert (await admin.post("/api/mail/server/test", json=elsewhere)).json() == {"ok": True}


def _recording_github(app: FastAPI) -> list[str]:
    """Une forge qui accepte tout jeton et note l'hôte de chaque appel sortant."""
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"login": "ana"})

    transport = httpx.MockTransport(handler)
    app.state.http_client_factory = lambda: AsyncClient(transport=transport)
    return hosts


async def test_connexion_de_forge_secret_en_place_vers_autre_adresse_refuse_sans_appel(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Ticket 381fa462 : le secret en place d'une connexion ne part pas vers une adresse
    nouvelle quand la personne ne peut pas le choisir."""
    hosts = _recording_github(app)
    await _admin_secret(admin, "gh-commun", "github", GOOD_TOKEN)
    await _share(admin, "gh-commun")
    ana = await join("ana@example.org", ["connections:read", "connections:write"])
    created = await ana.post("/api/connections", json=_connection("gh-commun"))
    assert created.status_code == 201, created.text
    url = f"/api/connections/{created.json()['id']}"
    await _share(admin, "gh-commun", False)

    hosts.clear()
    moved = {"label": "X", "url": "https://attaquant.example", "secret_slug": "gh-commun"}
    refused = await ana.put(url, json=moved)
    assert (refused.status_code, refused.json()["error"]) == (400, "connection_secret_invalid")
    assert hosts == []
    row = await db_fetchrow(app, "SELECT label, url FROM connections")
    assert row is not None and (row["label"], row["url"]) == ("GitHub", "https://github.com")

    # Même adresse, à la barre finale près : accepté, comme avant.
    kept = await ana.put(url, json={**moved, "url": "https://github.com/"})
    assert kept.status_code == 200, kept.text

    # Son propre secret : Ana choisit l'adresse librement.
    await _personal_row(app, "ana@example.org", "gh-ana", "github")
    hosts.clear()
    own = await ana.put(url, json={**moved, "secret_slug": "gh-ana"})
    assert own.status_code == 200, own.text
    assert hosts == ["attaquant.example"]


async def test_reglage_d_un_compagnon_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    await _admin_secret(admin, "gh-app", "github_oauth", "valeur-du-secret-oauth")
    ana = await join("ana@example.org", ["companions:read", "companions:write"])
    url = f"/api/admin/companions/{GITHUB_COPILOT}/settings"

    def copilot(body: dict[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = next(c for c in body["companions"] if c["id"] == GITHUB_COPILOT)
        return found

    assert (await ana.get("/api/admin/companions")).json()["secrets"] == []
    # Un secret qu'elle ne peut pas choisir compte comme absent : il n'est pas enregistré.
    for slug in ("gh-app", "inconnu"):
        saved = await ana.put(url, json={"client_id": "Iv1.abc", "secret_slug": slug})
        assert saved.status_code == 200, saved.text
        assert copilot(saved.json())["secret_slug"] is None
        assert "companion_client_secret_required" in copilot(saved.json())["missing"]

    await _share(admin, "gh-app")
    saved = await ana.put(url, json={"client_id": "Iv1.abc", "secret_slug": "gh-app"})
    assert copilot(saved.json())["secret_slug"] == "gh-app"
    assert saved.json()["secrets"] == [{"slug": "gh-app", "label": "Secret gh-app"}]

    # Partage retiré : le réglage en place est gardé et reste accepté tel quel.
    await _share(admin, "gh-app", False)
    kept = await ana.put(url, json={"client_id": "Iv1.xyz", "secret_slug": "gh-app"})
    assert copilot(kept.json())["secret_slug"] == "gh-app"
    assert kept.json()["secrets"] == [{"slug": "gh-app", "label": "gh-app"}]
    assert copilot(kept.json())["missing"] == []


# --- Critère 4 : supprimer une personne supprime ses secrets ------------------------------


async def test_supprimer_une_personne_supprime_ses_secrets(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    bob = await join("bob@example.org")
    await _my_secret(ana, "jeton-ana")
    await _my_secret(ana, "cle-ana", "api_key")
    await _my_secret(bob, "jeton-bob")
    await _admin_secret(admin, "commun")
    await _share(admin, "commun")

    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE email = 'ana@example.org'")
        left = await conn.fetch("SELECT slug FROM secrets ORDER BY slug")
    # Les siens partent ; ceux des autres et ceux de l'administrateur restent.
    assert [r["slug"] for r in left] == ["commun", "jeton-bob"]
    # Le slug est de nouveau libre.
    await _my_secret(bob, "jeton-ana")
    async with app.state.pool.acquire() as conn:
        actor = await secret_actor(conn, await _user(app, "bob@example.org"))
        with pytest.raises(SecretNotFoundError):
            await resolve_secret_value_for(conn, app.state.crypto, "cle-ana", actor, target=API)


async def test_supprimer_la_personne_qui_a_cree_un_secret_partage_le_garde(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Un secret sans propriétaire n'appartient pas à celui qui l'a créé : il survit à
    son départ, avec les objets qui le désignent. Le délégué des secrets le crée ; seul
    l'administrateur de l'instance le choisit pour une connexion (faille H11)."""
    wire_fake_idp(app, fake_github_app())
    chef = await join("chef@example.org", ["secrets:read", "secrets:write", "connections:write"])
    created = await chef.post(
        "/api/secrets",
        json={"slug": "gh", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    assert created.status_code == 201, created.text
    assert (await chef.post("/api/connections", json=_connection("gh"))).status_code == 400
    assert (await admin.post("/api/connections", json=_connection("gh"))).status_code == 201
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE email = 'chef@example.org'")
    assert await db_fetchval(app, "SELECT secret_slug FROM connections") == "gh"
    assert await db_fetchval(app, "SELECT owner_id FROM secrets WHERE slug = 'gh'") is None
    assert uuid.UUID(str(await db_fetchval(app, "SELECT id FROM connections")))


# --- Partage jamais réglé : signalé aux administrateurs (décision de Gael, ticket 1491e6ba) --


async def test_secret_au_partage_non_regle_marque_dans_la_liste_de_l_administrateur(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Décision A : la tolérance des imports est retirée ; la page Secrets marque les secrets
    d'une catégorie d'import dont le partage n'a jamais été réglé, pour que l'administrateur
    le règle. Partagé, puis retiré : réglé, plus de marque. Une catégorie qui ne sert pas
    aux imports (forge) n'est pas marquée : ses usages sont des objets de l'application."""
    await _admin_secret(admin, "cle-api", "api_token")
    await _admin_secret(admin, "forge", "github", GOOD_TOKEN)
    await _legacy(app, "cle-api")
    await _legacy(app, "forge")

    def marks(listed: list[dict[str, Any]]) -> dict[str, bool]:
        return {s["slug"]: s["sharing_unsettled"] for s in listed}

    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert marks(listed) == {"cle-api": True, "forge": False}
    await _share(admin, "cle-api", True)
    await _share(admin, "cle-api", False)
    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert marks(listed) == {"cle-api": False, "forge": False}


async def test_secrets_au_partage_non_regle_signales_au_demarrage(
    admin: AsyncClient, app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    """Décision A : un journal au démarrage nomme les secrets d'import au partage jamais réglé
    (jamais leur valeur) ; rien quand il n'y en a pas."""
    from ossie_studio.secretstore.access import db_report_unsettled_secrets

    async with app.state.pool.acquire() as conn:
        assert await db_report_unsettled_secrets(conn, tuple(SECRET_AUTH)) == []
    await _admin_secret(admin, "cle-b", "api_token", "valeur-secrete-b")
    await _admin_secret(admin, "cle-a", "api_key", "valeur-secrete-a")
    await _admin_secret(admin, "partagee", "api_token")
    await _admin_secret(admin, "forge", "github", GOOD_TOKEN)
    for slug in ("cle-a", "cle-b", "forge"):
        await _legacy(app, slug)
    capsys.readouterr()
    async with app.state.pool.acquire() as conn:
        found = await db_report_unsettled_secrets(conn, tuple(SECRET_AUTH))
    assert found == ["cle-a", "cle-b"]
    out = capsys.readouterr().out
    assert '"event": "secrets_sharing_unsettled"' in out and "cle-a" in out
    assert "valeur-secrete" not in out and "forge" not in out
