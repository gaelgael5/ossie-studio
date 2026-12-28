"""Secrets : propriétaire (ticket docflow 8b109524), sans partage (ticket b8e6820c).

- un secret sans propriétaire est un secret de l'application : seul l'administrateur de
  l'instance le choisit ;
- chacun crée, voit, modifie et supprime ses secrets (« Mes secrets »), sans capacité ;
- personne ne voit, ne choisit ni ne modifie le secret d'un autre, par l'API non plus ;
- aucun secret ne se partage (le partage et les cibles ne sont plus : `test_secret_choice.py`) ;
- supprimer une personne supprime ses secrets.

Le jeton de flux d'une surveillance est éprouvé dans `test_branch_watch.py`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.crypto import SecretValue
from ossie_studio.imports.rest import SECRET_AUTH
from ossie_studio.models import User
from ossie_studio.secretstore.access import db_usable_secret, secret_actor
from ossie_studio.secretstore.categories import PERSONAL_CATEGORIES, SECRET_CATEGORIES
from ossie_studio.secretstore.service import resolve_secret_value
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
from tests.space_connection_helpers import insert_bare_space
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD

PASSWORD = "motdepasse-solide"
VALEUR = "jeton-personnel-tres-secret-4242"
VALEUR_ADMIN = "jeton-de-l-administrateur-7777"
# La catégorie des secrets personnels de ces tests : le jeton d'un serveur MCP, que les
# compagnons acceptent au nom d'une personne. Les secrets d'API ne sont plus personnels
# (ticket 06e4a2f2 : un import cite une connexion d'API de l'espace).
PERSONNELLE = "mcp_token"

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
    http: AsyncClient, slug: str, category: str = PERSONNELLE, value: str = VALEUR
) -> None:
    created = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": f"Secret {slug}", "category": category, "value": value},
    )
    assert created.status_code == 201, created.text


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


# --- Critère 1 : un secret de l'application, à l'administrateur de l'instance seulement ----


async def test_secret_de_l_application_visible_et_utilisable_par_l_administrateur_seulement(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    wire_fake_idp(app, fake_github_app())
    await _admin_secret(admin, "ancien", "github", GOOD_TOKEN)
    ana = await join("ana@example.org")
    await _space(app)

    # L'administrateur le voit, le choisit et s'en sert.
    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert [(s["slug"], s["used_by"]) for s in listed] == [("ancien", 0)]
    assert [c["slug"] for c in await _choices(admin, "application", "github")] == ["ancien"]
    connection = await admin.post(
        "/api/connections",
        json={
            "label": "GitHub",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "ancien",
            "space_id": str(SPACE),
        },
    )
    assert connection.status_code == 201, connection.text
    async with app.state.pool.acquire() as conn:
        value = await resolve_secret_value(conn, app.state.crypto, "ancien")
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
        json={"slug": "jeton-ana", "label": "Mon jeton", "category": PERSONNELLE, "value": VALEUR},
    )
    assert created.status_code == 201, created.text
    assert set(created.json()) == {"slug", "label", "category", "updated_at"}
    row = await db_fetchrow(app, "SELECT * FROM secrets WHERE slug = 'jeton-ana'")
    assert row is not None
    assert row["owner_id"] == (await _user(app, "ana@example.org")).id
    assert VALEUR.encode() not in row["value_encrypted"]

    listing = await ana.get("/api/me/secrets")
    assert [(s["slug"], s["label"]) for s in listing.json()["secrets"]] == [
        ("jeton-ana", "Mon jeton")
    ]
    chosen = await _choices(ana, "person", PERSONNELLE)
    assert [(c["slug"], c["mine"]) for c in chosen] == [("jeton-ana", True)]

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


def test_les_secrets_d_api_ne_sont_plus_des_secrets_personnels() -> None:
    # Ticket 06e4a2f2 : un import par API cite une connexion d'API de l'espace, qui porte
    # son propre secret. Un secret d'API personnel ne servirait plus à rien.
    assert set(PERSONAL_CATEGORIES) <= set(SECRET_CATEGORIES)
    assert not set(SECRET_AUTH) & set(PERSONAL_CATEGORIES)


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
        json={"slug": "jeton-ana", "label": "À Bob", "category": PERSONNELLE, "value": "valeur-x"},
    )
    assert taken.status_code == 409
    assert taken.json() == {"error": "secret_slug_taken", "error_args": {"slug": "jeton-ana"}}
    for answer in [*answers, taken]:
        assert VALEUR not in answer.text

    row = await db_fetchrow(app, "SELECT * FROM secrets")
    assert row is not None
    assert (row["label"], row["category"]) == ("Secret jeton-ana", PERSONNELLE)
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
        await admin.delete("/api/secrets/jeton-ana"),
        await admin.delete("/api/me/secrets/jeton-ana"),
    ):
        assert (answer.status_code, answer.json()) == _not_found("jeton-ana")
    assert await _clear(app, "jeton-ana") == VALEUR
    assert (
        await db_fetchval(app, "SELECT owner_id FROM secrets")
        == (await _user(app, "ana@example.org")).id
    )


# --- Critère 3 : un secret de l'application ne se donne à personne d'autre ----------------


async def test_secret_de_l_application_ni_choisi_ni_modifie_par_une_autre_personne(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Le partage n'est plus (ticket b8e6820c) : un secret de l'administrateur n'est
    proposé à personne d'autre, et lui seul le modifie."""
    await _admin_secret(admin, "commun")
    ana = await join("ana@example.org")
    for usage in ("person", "application"):
        assert await _choices(ana, usage) == []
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

    # L'administrateur, lui, le modifie, le choisit et le supprime.
    replaced = await admin.put("/api/secrets/commun/value", json={"value": "valeur-changee"})
    assert replaced.status_code == 200, replaced.text
    assert await _clear(app, "commun") == "valeur-changee"
    for usage in ("person", "application"):
        chosen = await _choices(admin, usage)
        assert [(c["slug"], c["mine"]) for c in chosen] == [("commun", False)]
        assert "valeur-changee" not in json.dumps(chosen) and "value" not in chosen[0]
    assert (await admin.delete("/api/secrets/commun")).status_code == 204


async def test_resolution_au_nom_d_une_personne(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """La règle d'un usage fait au nom d'une personne (`db_usable_secret`) : son secret
    pour elle, un secret de l'application pour l'administrateur de l'instance ; rien
    d'autre, et la même réponse qu'un slug inconnu."""
    ana = await join("ana@example.org")
    await join("bob@example.org")
    await _my_secret(ana, "jeton-ana")
    await _admin_secret(admin, "commun")

    async def usable(email: str, slug: str) -> str | None:
        async with app.state.pool.acquire() as conn:
            actor = await secret_actor(conn, await _user(app, email))
            secret = await db_usable_secret(conn, actor, slug)
        return None if secret is None else secret.slug

    admin_email = str(await db_fetchval(app, "SELECT email FROM users WHERE is_bootstrap"))
    assert await usable("ana@example.org", "jeton-ana") == "jeton-ana"
    assert await usable("bob@example.org", "jeton-ana") is None
    assert await usable(admin_email, "jeton-ana") is None
    assert await usable(admin_email, "commun") == "commun"
    assert await usable("ana@example.org", "commun") is None
    assert await usable("ana@example.org", "inconnu") is None


# --- L'audit : chaque changement, jamais la valeur ----------------------------------------


async def test_audit_des_secrets_d_une_personne_et_de_l_application(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    ana = await join("ana@example.org")
    await _my_secret(ana, "jeton-ana")
    await ana.put("/api/me/secrets/jeton-ana/value", json={"value": "valeur-suivante"})
    await ana.put("/api/me/secrets/jeton-ana/label", json={"label": "Renommé"})
    await ana.delete("/api/me/secrets/jeton-ana")
    await _admin_secret(admin, "commun")
    await admin.put("/api/secrets/commun/label", json={"label": "Commun"})

    rows = await db_fetch(
        app,
        "SELECT actor_label, action, object_id, object_label, detail FROM audit_log "
        "WHERE object_type = 'secret' ORDER BY id",
    )
    lines = [(r["actor_label"], r["action"], r["object_id"], r["detail"]) for r in rows]
    admin_email = await db_fetchval(app, "SELECT email FROM users WHERE is_bootstrap")
    assert lines == [
        ("ana@example.org", "created", "jeton-ana", {"category": PERSONNELLE, "personal": True}),
        ("ana@example.org", "updated", "jeton-ana", {"change": "value_replaced", "personal": True}),
        ("ana@example.org", "updated", "jeton-ana", {"change": "label", "personal": True}),
        ("ana@example.org", "deleted", "jeton-ana", {"personal": True}),
        (admin_email, "created", "commun", {"category": "api_token"}),
        (admin_email, "updated", "commun", {"change": "label"}),
    ]
    assert [r["object_label"] for r in rows][-1:] == ["Commun"]
    stored = json.dumps([dict(r) for r in rows], default=str)
    for secret in (VALEUR, "valeur-suivante", VALEUR_ADMIN):
        assert secret not in stored


# --- Le choix d'un secret, vérifié par chaque route qui en enregistre un -------------------
#
# Les objets de l'application ne prennent qu'un secret de l'application, que seul
# l'administrateur de l'instance choisit (faille H11) ; une connexion personnelle prend
# aussi le secret de la personne. Un secret que l'appelant ne peut pas choisir répond comme
# un slug inconnu.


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


# Ticket 88bc0595 : une connexion personnelle se déclare dans un espace où l'on déclare des
# sources. La connexion du dépôt de cet espace est une connexion de l'espace : les requêtes
# ci-dessous ne comptent que les connexions personnelles.
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a006")
DECLARE = ["connections:read", "connections:write", "sources:declare"]


async def _space(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)


def _connection(slug: str, label: str = "GitHub") -> dict[str, str]:
    return {
        "label": label,
        "forge": "github",
        "url": "https://github.com",
        "secret_slug": slug,
        "space_id": str(SPACE),
    }


async def test_connexion_de_forge_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    await _space(app)
    wire_fake_idp(app, fake_github_app())
    await _admin_secret(admin, "gh-reserve", "github", GOOD_TOKEN)
    ana = await join("ana@example.org", DECLARE)
    await _personal_row(app, "ana@example.org", "gh-ana", "github")

    unknown = await ana.post("/api/connections", json=_connection("inconnu"))
    assert (unknown.status_code, unknown.json()["error"]) == (400, "connection_secret_invalid")
    # Le secret de l'administrateur : la même réponse que pour un slug inconnu, rien ne
    # dit que le secret existe.
    refused = await ana.post("/api/connections", json=_connection("gh-reserve"))
    assert (refused.status_code, refused.json()) == (
        400,
        {"error": "connection_secret_invalid", "error_args": {"slug": "gh-reserve"}},
    )
    assert (
        await db_fetchval(app, "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL") == 0
    )

    # Son propre secret est accepté (connexions par personne, 08/12/2026).
    created = await ana.post("/api/connections", json=_connection("gh-ana"))
    assert created.status_code == 201, created.text
    url = f"/api/connections/{created.json()['id']}"
    update = {"label": "Renommée", "url": "https://github.com"}
    changed = await ana.put(url, json={**update, "secret_slug": "gh-reserve"})
    assert (changed.status_code, changed.json()["error"]) == (400, "connection_secret_invalid")
    assert (
        await db_fetchval(app, "SELECT secret_slug FROM connections WHERE owner_id IS NOT NULL")
        == "gh-ana"
    )

    # Supprimer la connexion « avec son secret » supprime le sien.
    removed = await ana.delete(f"{url}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-ana'") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-reserve'") == 1


async def test_connexion_qui_citait_un_secret_partage_le_garde_sans_le_rechoisir(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Après la migration 0145, une connexion d'une personne qui citait un secret partagé
    par l'administrateur le garde : modifiée sans changer de secret ni d'adresse, elle reste
    acceptée. Le secret ne peut plus être choisi de nouveau par elle, et supprimer la
    connexion « avec son secret » ne supprime pas celui de l'administrateur."""
    await _space(app)
    wire_fake_idp(app, fake_github_app())
    await _admin_secret(admin, "gh-commun", "github", GOOD_TOKEN)
    ana = await join("ana@example.org", DECLARE)
    connection_id = await db_fetchval(
        app,
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status, "
        "owner_id) VALUES ('GitHub', 'github', 'github', 'https://github.com', 'gh-commun', "
        "'ana', 'valid', (SELECT id FROM users WHERE email = 'ana@example.org')) RETURNING id",
    )
    url = f"/api/connections/{connection_id}"
    update = {"label": "Renommée", "url": "https://github.com"}
    kept = await ana.put(url, json={**update, "secret_slug": "gh-commun"})
    assert kept.status_code == 200, kept.text
    again = await ana.post("/api/connections", json=_connection("gh-commun", "Autre"))
    assert (again.status_code, again.json()["error"]) == (400, "connection_secret_invalid")
    removed = await ana.delete(f"{url}?delete_secret=true")
    assert removed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-commun'") == 1


async def test_connexion_de_base_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    await _space(app)
    await _admin_secret(admin, "pg-reserve", "postgres", PG_PASSWORD)
    ana = await join("ana@example.org", DECLARE)

    def body(slug: str) -> dict[str, Any]:
        return {
            "label": "PG",
            "engine": "postgres",
            "params": PG_PARAMS,
            "secret_slug": slug,
            "space_id": str(SPACE),
        }

    unknown = await ana.post("/api/db-connections", json=body("inconnu"))
    refused = await ana.post("/api/db-connections", json=body("pg-reserve"))
    assert (refused.status_code, refused.json()) == (unknown.status_code, unknown.json())
    assert (refused.status_code, refused.json()["error"]) == (400, "db_connection_secret_invalid")
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0

    # L'administrateur de l'instance, lui, le choisit.
    created = await admin.post("/api/db-connections", json=body("pg-reserve"))
    assert created.status_code == 201, created.text


async def test_connecteur_oidc_le_secret_doit_pouvoir_etre_choisi(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Déclarer un connecteur OIDC, donc choisir son secret, est réservé à l'administrateur
    (`test_oidc_reglages_admin.py`) : `oidc:write` n'y choisit aucun secret. Il peut
    retirer le connecteur, sans supprimer pour autant le secret de l'administrateur."""
    wire_fake_idp(app, FakeIdP().app())
    await _admin_secret(admin, "oidc-reserve", "oidc", "secret-du-client")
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
    """Les secrets Listmonk proposés suivent le droit de les choisir (ticket 8b109524) :
    aucun pour un compte de réglages. Enregistrer et tester le serveur sont réservés à
    l'administrateur (les mails et leurs jetons partent par lui, `test_signup_links.py`) :
    aucun appel ne part."""
    fake = FakeListmonk()
    hosts = _recording_listmonk(app, fake)
    api_user, token = LISTMONK_TOKEN.split(":", 1)
    await _admin_secret(admin, "listmonk", "listmonk", token, username=api_user)
    ana = await join("ana@example.org", ["settings:read", "settings:write"])
    form = {"url": LISTMONK_URL, "secret_slug": "listmonk"}

    assert (await ana.get("/api/mail/server")).json()["secrets"] == []
    assert (await admin.get("/api/mail/server")).json()["secrets"] == [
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
    nouvelle quand la personne ne peut pas le choisir. Ici, une connexion d'Ana qui citait
    un secret partagé par l'administrateur avant la migration 0145."""
    hosts = _recording_github(app)
    await _admin_secret(admin, "gh-commun", "github", GOOD_TOKEN)
    ana = await join("ana@example.org", ["connections:read", "connections:write"])
    connection_id = await db_fetchval(
        app,
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status, "
        "owner_id) VALUES ('GitHub', 'github', 'github', 'https://github.com', 'gh-commun', "
        "'ana', 'valid', (SELECT id FROM users WHERE email = 'ana@example.org')) RETURNING id",
    )
    url = f"/api/connections/{connection_id}"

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

    # L'administrateur de l'instance le choisit.
    saved = await admin.put(url, json={"client_id": "Iv1.abc", "secret_slug": "gh-app"})
    assert copilot(saved.json())["secret_slug"] == "gh-app"
    assert saved.json()["secrets"] == [{"slug": "gh-app", "label": "Secret gh-app"}]

    # Le réglage en place est gardé et reste accepté tel quel pour Ana, qui ne le choisit
    # pas : la liste ne lui en donne pas le libellé.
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
    await _my_secret(ana, "cle-ana", "github")
    await _my_secret(bob, "jeton-bob")
    await _admin_secret(admin, "commun")

    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE email = 'ana@example.org'")
        left = await conn.fetch("SELECT slug FROM secrets ORDER BY slug")
    # Les siens partent ; ceux des autres et ceux de l'administrateur restent.
    assert [r["slug"] for r in left] == ["commun", "jeton-bob"]
    # Le slug est de nouveau libre.
    await _my_secret(bob, "jeton-ana")
    async with app.state.pool.acquire() as conn:
        actor = await secret_actor(conn, await _user(app, "bob@example.org"))
        assert await db_usable_secret(conn, actor, "cle-ana") is None


async def test_supprimer_la_personne_qui_a_cree_un_secret_de_l_application_le_garde(
    admin: AsyncClient, app: FastAPI, join: Join
) -> None:
    """Un secret sans propriétaire n'appartient pas à celui qui l'a créé : il survit à
    son départ, avec les objets qui le désignent. Le délégué des secrets le crée ; seul
    l'administrateur de l'instance le choisit pour une connexion (faille H11)."""
    await _space(app)
    wire_fake_idp(app, fake_github_app())
    chef = await join(
        "chef@example.org",
        ["secrets:read", "secrets:write", "connections:write", "sources:declare"],
    )
    created = await chef.post(
        "/api/secrets",
        json={"slug": "gh", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    assert created.status_code == 201, created.text
    assert (await chef.post("/api/connections", json=_connection("gh"))).status_code == 400
    assert (await admin.post("/api/connections", json=_connection("gh"))).status_code == 201
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE email = 'chef@example.org'")
    assert (
        await db_fetchval(app, "SELECT secret_slug FROM connections WHERE owner_id IS NOT NULL")
        == "gh"
    )
    assert await db_fetchval(app, "SELECT owner_id FROM secrets WHERE slug = 'gh'") is None
    assert uuid.UUID(
        str(await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL"))
    )
