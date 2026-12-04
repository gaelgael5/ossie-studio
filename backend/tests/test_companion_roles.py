"""Catalogue des rôles d'agent (ticket 35bdf5ea) : créer, modifier, supprimer un rôle ;
libellé vide, en doublon ou trop long refusé avec un code ; suppression qui vide le
choix des personnes (par la base) et dit combien ; droits ; journal ; sessions en cours
jamais touchées."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.roles import DESCRIPTION_MAX, INSTRUCTIONS_MAX, LABEL_MAX
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, login
from tests.test_companions import (
    FakeRuntime,
    _accept,
    _browser,
    _events,
    _person,
    _ready,
    _say,
)

ROLES = "/api/admin/companion-roles"

CONSIGNES = (
    "# Rédacteur\n\nTu écris de façon **concise**.\n\n- une idée par phrase\n- pas de jargon"
)


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _admin(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)


async def _create(client: AsyncClient, label: str, **fields: str) -> dict[str, Any]:
    response = await client.post(ROLES, json={"label": label, **fields})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _listed(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(ROLES)
    assert response.status_code == 200, response.text
    roles: list[dict[str, Any]] = response.json()["roles"]
    return roles


async def _choose(
    app: FastAPI, user_id: uuid.UUID, role_id: str, personal_instructions: str = ""
) -> None:
    """Le choix d'une personne, tel que la page de personnalisation l'écrira (ticket
    89ec7140) : ici, directement en base."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_personalizations (user_id, role_id, personal_instructions) "
            "VALUES ($1, $2, $3)",
            user_id,
            uuid.UUID(role_id),
            personal_instructions,
        )


async def _personalization(app: FastAPI, user_id: uuid.UUID) -> asyncpg.Record | None:
    async with app.state.pool.acquire() as conn:
        row: asyncpg.Record | None = await conn.fetchrow(
            "SELECT role_id, personal_instructions FROM companion_personalizations "
            "WHERE user_id = $1",
            user_id,
        )
    return row


# --- Créer, modifier, supprimer --------------------------------------------------------


async def test_catalogue_vide_par_defaut_avec_ses_bornes(client: AsyncClient) -> None:
    await _admin(client)
    body = (await client.get(ROLES)).json()
    assert body == {
        "roles": [],
        "limits": {"label": 80, "description": 300, "instructions": 20_000},
    }
    assert (LABEL_MAX, DESCRIPTION_MAX, INSTRUCTIONS_MAX) == (80, 300, 20_000)


async def test_creer_modifier_supprimer_un_role(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(
        client, "Rédacteur technique", description="Écrit la documentation", instructions=CONSIGNES
    )
    assert created["label"] == "Rédacteur technique"
    assert created["description"] == "Écrit la documentation"
    assert created["instructions"] == CONSIGNES
    assert created["users"] == 0
    assert await _listed(client) == [created]

    response = await client.put(
        f"{ROLES}/{created['id']}",
        json={"label": "Rédacteur", "description": "", "instructions": "Tu écris court."},
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert (updated["id"], updated["label"]) == (created["id"], "Rédacteur")
    assert (updated["description"], updated["instructions"]) == ("", "Tu écris court.")
    assert updated["updated_at"] > created["updated_at"]
    assert await _listed(client) == [updated]
    assert (await client.get(f"{ROLES}/{created['id']}")).json() == updated

    response = await client.delete(f"{ROLES}/{created['id']}")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "users": 0}
    assert await _listed(client) == []


async def test_les_roles_sont_listes_par_libelle(client: AsyncClient) -> None:
    await _admin(client)
    for label in ("relecteur", "Architecte", "analyste"):
        await _create(client, label)
    # Sans tenir compte de la casse.
    assert [role["label"] for role in await _listed(client)] == [
        "analyste",
        "Architecte",
        "relecteur",
    ]


async def test_les_consignes_gardent_leur_mise_en_forme(client: AsyncClient) -> None:
    """Du Markdown, rendu tel quel par l'API (jamais transformé en HTML) : seuls les
    fins de ligne et les blancs autour sont unifiés."""
    await _admin(client)
    texte = "\r\n# Titre\r\n\r\n    code indenté\r\n<script>alert(1)</script>\r\n\r\n"
    created = await _create(client, "Brut", instructions=texte)
    assert created["instructions"] == "# Titre\n\n    code indenté\n<script>alert(1)</script>"


async def test_role_sans_description_ni_consignes_accepte(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client, "Vide")
    assert (created["description"], created["instructions"]) == ("", "")


# --- Libellé ---------------------------------------------------------------------------


@pytest.mark.parametrize("label", ["", "   ", "\n\t "])
async def test_libelle_vide_refuse(client: AsyncClient, label: str) -> None:
    await _admin(client)
    response = await client.post(ROLES, json={"label": label, "instructions": CONSIGNES})
    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_request",
        "error_args": {"fields": ["companion_role_label_required"]},
    }
    assert await _listed(client) == []

    # À la modification aussi : le rôle garde son libellé.
    role = await _create(client, "Analyste")
    response = await client.put(f"{ROLES}/{role['id']}", json={"label": label})
    assert response.status_code == 400
    assert response.json()["error_args"]["fields"] == ["companion_role_label_required"]
    assert [r["label"] for r in await _listed(client)] == ["Analyste"]


@pytest.mark.parametrize(
    "doublon",
    [
        "Rédacteur technique",
        "rédacteur TECHNIQUE",
        "  Rédacteur   technique ",
        "RÉDACTEUR\ttechnique",
    ],
)
async def test_libelle_en_doublon_refuse_a_la_casse_et_aux_espaces_pres(
    client: AsyncClient, doublon: str
) -> None:
    await _admin(client)
    await _create(client, "Rédacteur technique")
    response = await client.post(ROLES, json={"label": doublon})
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "companion_role_label_taken"
    assert body["error_args"] == {"label": " ".join(doublon.split())}
    assert len(await _listed(client)) == 1

    # Renommer un autre rôle vers ce libellé est refusé de même, et ne le change pas.
    autre = await _create(client, "Analyste", instructions="Tu analyses.")
    response = await client.put(f"{ROLES}/{autre['id']}", json={"label": doublon})
    assert response.status_code == 409
    assert response.json()["error"] == "companion_role_label_taken"
    assert (await client.get(f"{ROLES}/{autre['id']}")).json() == autre


async def test_un_role_peut_changer_la_casse_de_son_propre_libelle(client: AsyncClient) -> None:
    await _admin(client)
    role = await _create(client, "rédacteur")
    response = await client.put(f"{ROLES}/{role['id']}", json={"label": "Rédacteur"})
    assert response.status_code == 200, response.text
    assert response.json()["label"] == "Rédacteur"


async def test_le_libelle_est_enregistre_sans_espaces_en_trop(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client, "  Chef   de\tprojet ", description="  sur\ndeux lignes ")
    assert created["label"] == "Chef de projet"
    assert created["description"] == "sur deux lignes"


async def test_l_unicite_du_libelle_est_tranchee_par_la_base(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    await _create(client, "Analyste")
    # Sans passer par le service : l'index refuse le doublon, casse et espaces compris.
    async with app.state.pool.acquire() as conn:
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute("INSERT INTO companion_roles (label) VALUES ($1)", "  ANALYSTE ")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("INSERT INTO companion_roles (label) VALUES ($1)", "   ")

    # Deux créations simultanées du même libellé : une seule aboutit, l'autre est
    # refusée avec le code du doublon (pas une erreur 500).
    responses = await asyncio.gather(
        client.post(ROLES, json={"label": "Relecteur"}),
        client.post(ROLES, json={"label": "relecteur"}),
    )
    assert sorted(r.status_code for r in responses) == [201, 409]
    refused = next(r for r in responses if r.status_code == 409)
    assert refused.json()["error"] == "companion_role_label_taken"
    assert len(await _listed(client)) == 2


# --- Longueurs -------------------------------------------------------------------------


async def test_longueurs_bornees_avec_un_code_par_champ(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.post(
        ROLES,
        json={
            "label": "L" * (LABEL_MAX + 1),
            "description": "d" * (DESCRIPTION_MAX + 1),
            "instructions": "c" * (INSTRUCTIONS_MAX + 1),
        },
    )
    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_request",
        "error_args": {
            "fields": [
                "companion_role_label_too_long",
                "companion_role_description_too_long",
                "companion_role_instructions_too_long",
            ]
        },
    }
    assert await _listed(client) == []

    # À la borne exacte, la saisie est acceptée.
    created = await _create(
        client,
        "L" * LABEL_MAX,
        description="d" * DESCRIPTION_MAX,
        instructions="c" * INSTRUCTIONS_MAX,
    )
    assert len(created["instructions"]) == INSTRUCTIONS_MAX

    # À la modification aussi : le rôle n'est pas changé.
    response = await client.put(
        f"{ROLES}/{created['id']}",
        json={"label": "Court", "instructions": "c" * (INSTRUCTIONS_MAX + 1)},
    )
    assert response.status_code == 400
    assert response.json()["error_args"]["fields"] == ["companion_role_instructions_too_long"]
    assert (await client.get(f"{ROLES}/{created['id']}")).json() == created


async def test_champ_inconnu_refuse(client: AsyncClient) -> None:
    """Un rôle ne porte que des consignes : ni skills, ni MCP, ni droits."""
    await _admin(client)
    for extra in ("skills", "mcp_servers", "agent_profile_id", "primitives"):
        response = await client.post(ROLES, json={"label": "Rôle", extra: []})
        assert response.status_code == 422, extra
    assert await _listed(client) == []


async def test_role_inconnu_404(client: AsyncClient) -> None:
    await _admin(client)
    missing = f"{ROLES}/{uuid.uuid4()}"
    for response in (
        await client.get(missing),
        await client.put(missing, json={"label": "Rôle"}),
        await client.delete(missing),
    ):
        assert response.status_code == 404
        assert response.json()["error"] == "companion_role_not_found"


# --- Suppression d'un rôle choisi ------------------------------------------------------


async def test_supprimer_un_role_choisi_dit_combien_et_vide_leur_choix(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur", instructions=CONSIGNES)
    autre = await _create(client, "Analyste", instructions="Tu analyses.")
    ana = await _person(app, "ana@example.org", ["spaces:read"])
    bob = await _person(app, "bob@example.org", ["spaces:read"])
    cleo = await _person(app, "cleo@example.org", ["spaces:read"])
    await _choose(app, ana, role["id"], "Je préfère le tutoiement.")
    await _choose(app, bob, role["id"])
    await _choose(app, cleo, autre["id"])

    # Ce que l'écran lit avant de confirmer : le nombre de personnes, maintenant.
    assert (await client.get(f"{ROLES}/{role['id']}")).json()["users"] == 2
    assert {r["label"]: r["users"] for r in await _listed(client)} == {
        "Rédacteur": 2,
        "Analyste": 1,
    }

    response = await client.delete(f"{ROLES}/{role['id']}")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "users": 2}

    # Leur choix est vide (la page de personnalisation leur en demandera un), leurs
    # consignes personnelles sont gardées ; le choix d'un autre rôle n'a pas bougé.
    for user_id, personal in ((ana, "Je préfère le tutoiement."), (bob, "")):
        row = await _personalization(app, user_id)
        assert row is not None
        assert row["role_id"] is None and row["personal_instructions"] == personal
    row = await _personalization(app, cleo)
    assert row is not None and str(row["role_id"]) == autre["id"]
    assert {r["label"]: r["users"] for r in await _listed(client)} == {"Analyste": 1}


async def test_supprimer_un_role_que_personne_n_a_choisi(client: AsyncClient) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur")
    assert (await client.get(f"{ROLES}/{role['id']}")).json()["users"] == 0
    assert (await client.delete(f"{ROLES}/{role['id']}")).json() == {"ok": True, "users": 0}


async def test_une_personnalisation_par_personne_qui_part_avec_son_compte(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur")
    ana = await _person(app, "ana@example.org", ["spaces:read"])
    await _choose(app, ana, role["id"])
    with pytest.raises(asyncpg.UniqueViolationError):
        await _choose(app, ana, role["id"])
    async with app.state.pool.acquire() as conn:
        # Un rôle qui n'existe pas ne se choisit pas.
        bob = await _person(app, "bob@example.org", ["spaces:read"])
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await conn.execute(
                "INSERT INTO companion_personalizations (user_id, role_id) VALUES ($1, $2)",
                bob,
                uuid.uuid4(),
            )
        await conn.execute("DELETE FROM users WHERE id = $1", ana)
    assert await _personalization(app, ana) is None
    assert (await client.get(f"{ROLES}/{role['id']}")).json()["users"] == 0


# --- Droits ----------------------------------------------------------------------------


async def test_anonyme_refuse(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur")
    anonymous = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    assert (await anonymous.get(ROLES)).status_code == 401
    assert (await anonymous.get(f"{ROLES}/{role['id']}")).status_code == 401
    assert (await anonymous.post(ROLES, json={"label": "x"})).status_code == 401
    assert (await anonymous.put(f"{ROLES}/{role['id']}", json={"label": "x"})).status_code == 401
    assert (await anonymous.delete(f"{ROLES}/{role['id']}")).status_code == 401
    assert [r["label"] for r in await _listed(client)] == ["Rédacteur"]


async def test_sans_la_capacite_ni_lecture_ni_ecriture(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur", instructions=CONSIGNES)
    await _person(app, "ana@example.org", ["settings:write", "agent_profiles:write", "users:write"])
    ana = await _browser(app, "ana@example.org")
    for response in (
        await ana.get(ROLES),
        await ana.get(f"{ROLES}/{role['id']}"),
        await ana.post(ROLES, json={"label": "Pirate"}),
        await ana.put(f"{ROLES}/{role['id']}", json={"label": "Pirate"}),
        await ana.delete(f"{ROLES}/{role['id']}"),
    ):
        assert response.status_code == 403
        assert response.json()["error"] == "forbidden"
        assert CONSIGNES not in response.text
    assert await _listed(client) == [role]


async def test_lecture_seule_voit_mais_ne_modifie_pas(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur", instructions=CONSIGNES)
    await _person(app, "ana@example.org", ["companions:read"])
    ana = await _browser(app, "ana@example.org")
    assert (await ana.get(ROLES)).json()["roles"] == [role]
    assert (await ana.get(f"{ROLES}/{role['id']}")).json() == role
    for response in (
        await ana.post(ROLES, json={"label": "Pirate"}),
        await ana.put(f"{ROLES}/{role['id']}", json={"label": "Pirate"}),
        await ana.delete(f"{ROLES}/{role['id']}"),
    ):
        assert response.status_code == 403
    assert await _listed(client) == [role]


async def test_ecriture_sans_lecture_modifie_sans_lire_le_catalogue(
    app: FastAPI, client: AsyncClient
) -> None:
    """Les deux capacités sont indépendantes, comme pour le reste du back-office."""
    await _admin(client)
    await _person(app, "ana@example.org", ["companions:write"])
    ana = await _browser(app, "ana@example.org")
    assert (await ana.get(ROLES)).status_code == 403
    assert (await ana.post(ROLES, json={"label": "Rédacteur"})).status_code == 201


# --- Journal ---------------------------------------------------------------------------


async def test_chaque_changement_est_au_journal_sans_le_texte_des_consignes(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    role = await _create(client, "Rédacteur", instructions=CONSIGNES)
    ana = await _person(app, "ana@example.org", ["spaces:read"])
    await _choose(app, ana, role["id"])
    same = {"label": "Rédacteur", "description": "", "instructions": CONSIGNES}
    # Rien ne change : pas de ligne.
    assert (await client.put(f"{ROLES}/{role['id']}", json=same)).status_code == 200
    renamed = {**same, "label": "Rédactrice", "instructions": "Tu écris court."}
    assert (await client.put(f"{ROLES}/{role['id']}", json=renamed)).status_code == 200
    assert (await client.delete(f"{ROLES}/{role['id']}")).status_code == 200
    # Un refus ne laisse pas de ligne.
    assert (await client.post(ROLES, json={"label": ""})).status_code == 400

    history = await client.get("/api/audit", params={"type": "companion_role"})
    events = history.json()["events"]
    assert [(e["action"], e["object_id"], e["object_label"]) for e in events] == [
        ("deleted", role["id"], "Rédactrice"),
        ("updated", role["id"], "Rédactrice"),
        ("created", role["id"], "Rédacteur"),
    ]
    assert events[0]["detail"] == {"users": 1}
    assert events[1]["detail"] == {
        "changed": ["label", "instructions"],
        "previous_label": "Rédacteur",
    }
    assert "concise" not in history.text and "Tu écris court." not in history.text


# --- Sessions en cours -----------------------------------------------------------------


async def test_changer_un_role_ne_ferme_ni_ne_modifie_les_sessions_en_cours(
    app: FastAPI, client: AsyncClient, fake_runtime: FakeRuntime
) -> None:
    """Les consignes d'un rôle se lisent à l'ouverture d'une session (branchement :
    ticket 89ec7140). Ici : créer, modifier ou supprimer un rôle, même choisi par la
    personne qui converse, laisse sa session ouverte et inchangée."""
    await _admin(client)
    await _accept(app)
    role = await _create(client, "Rédacteur", instructions=CONSIGNES)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        ana_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
    await _choose(app, ana_id, role["id"])
    _events(await _say(ana, "bonjour"))
    session = fake_runtime.sessions[0]
    spec = session.spec

    changed = {"label": "Rédacteur", "instructions": "Tu écris court."}
    assert (await client.put(f"{ROLES}/{role['id']}", json=changed)).status_code == 200
    _events(await _say(ana, "encore"))
    assert (await client.delete(f"{ROLES}/{role['id']}")).status_code == 200
    _events(await _say(ana, "toujours là"))

    assert len(fake_runtime.sessions) == 1
    assert not session.closed and session.spec is spec
