"""Règles de choix du moteur (ticket ecde63ad) : une règle pour tout le monde, une par rôle
d'agent, appliquées côté serveur à la liste des choix utilisables d'une personne — celle du
sélecteur du volet comme celle du refus à l'ouverture d'une session.

Les moteurs sont simulés (`FakeClaude`, `FakeRuntime`) : ce qui est vérifié, c'est ce que le
serveur propose, accepte, refuse et ouvre, quoi qu'envoie le navigateur.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from tests.conftest import db_fetchval
from tests.test_companion_choice import (
    CHOICE,
    CONNECTIONS,
    MODEL,
    FakeClaude,
    _accept,
    _admin,
    _ana,
    _choose,
    _connection,
)
from tests.test_companions import GOOD, FakeRuntime, _browser, _events, _link, _person, _say

RULES = "/api/admin/companion-choice-rules"
ROLES = "/api/admin/companion-roles"
PERSONALIZATION = "/api/me/companion-personalization"
AUTRE = "claude-autre"


# --- Aides ---------------------------------------------------------------------------------


@pytest.fixture
def claude(app: FastAPI) -> FakeClaude:
    fake = FakeClaude(app)
    app.state.companion_runtimes[CLAUDE] = fake
    return fake


@pytest.fixture
def copilot(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _rule(
    admin: AsyncClient,
    connections: dict[str, list[str] | None],
    *,
    copilot: bool = False,
    role_id: str | None = None,
) -> httpx.Response:
    body = {
        "role_id": role_id,
        "copilot": copilot,
        "connections": [{"connection_id": c, "models": m} for c, m in connections.items()],
    }
    return await admin.put(RULES, json=body)


async def _set_rule(
    admin: AsyncClient, connections: dict[str, list[str] | None], **kw: Any
) -> None:
    response = await _rule(admin, connections, **kw)
    assert response.status_code == 200, response.text


async def _role(admin: AsyncClient, label: str) -> str:
    response = await admin.post(ROLES, json={"label": label})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _take_role(http: AsyncClient, role_id: str | None) -> None:
    response = await http.patch(PERSONALIZATION, json={"role_id": role_id})
    assert response.status_code == 200, response.text


async def _mine(http: AsyncClient) -> dict[str, Any]:
    response = await http.get(CHOICE)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _offered(mine: dict[str, Any]) -> list[tuple[str, list[str] | None]]:
    return [(o["label"], o.get("models")) for o in mine["options"]]


async def _ana_with_copilot(app: FastAPI) -> tuple[AsyncClient, uuid.UUID]:
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    await _link(app, user_id, GOOD)
    return await _browser(app, "ana@example.org"), user_id


# --- Sans règle : rien ne change -----------------------------------------------------------


async def test_sans_regle_tout_ce_qui_est_ouvert_est_propose_copilot_compris(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    await _connection(admin, "A")
    await _connection(admin, "B", models=[])
    ana, _ = await _ana_with_copilot(app)
    mine = await _mine(ana)
    assert _offered(mine) == [("GitHub Copilot", None), ("A", [MODEL, AUTRE]), ("B", None)]
    assert mine["rule"] is None
    assert mine["imposed"] is None
    assert mine["forbidden_companions"] == []
    assert mine["personal_needed"] == []
    assert mine["none_permitted"] is False
    assert mine["stale"] is False
    # Copilot s'utilise comme avant, sans choix enregistré.
    assert _events(await _say(ana, "bonjour"))[-1]["type"] == "done"


# --- Règle pour tout le monde --------------------------------------------------------------


async def test_regle_tout_le_monde_une_connexion_un_modele_est_imposee(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    a = await _connection(admin, "A")
    await _connection(admin, "B")
    await _set_rule(admin, {a: [MODEL]})
    ana, _ = await _ana_with_copilot(app)
    mine = await _mine(ana)
    assert _offered(mine) == [("A", [MODEL])]
    assert mine["rule"] == "everyone"
    assert mine["imposed"] == {
        "companion_id": CLAUDE,
        "connection_id": a,
        "model": MODEL,
        "label": "A",
    }
    assert mine["forbidden_companions"] == [GITHUB_COPILOT]
    # L'écran enregistre le choix imposé par la route ordinaire : il est accepté.
    assert (await _choose(ana, a)).status_code == 200
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    assert claude.sessions[0].spec.model == MODEL
    after = await _mine(ana)
    assert (after["valid"], after["imposed"]["model"]) == (True, MODEL)


async def test_regle_tout_le_monde_deux_connexions_seuls_leurs_modeles_permis(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A")
    b = await _connection(admin, "B", models=[])
    await _connection(admin, "C")
    await _set_rule(admin, {a: [AUTRE, "hors-plafond"], b: None})
    ana = await _ana(app)
    mine = await _mine(ana)
    # A : la sélection, dans la limite des modèles autorisés de la connexion (le plafond) ;
    # B : tous ceux qu'elle annonce ; C : absente de la règle.
    assert _offered(mine) == [("A", [AUTRE]), ("B", None)]
    assert mine["imposed"] is None


# --- Règle d'un rôle -----------------------------------------------------------------------


async def test_regle_du_role_remplace_celle_de_tout_le_monde_et_suit_le_changement_de_role(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A")
    architecte = await _role(admin, "Architecte")
    analyste = await _role(admin, "Analyste")
    await _set_rule(admin, {a: None})
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte)
    ana = await _ana(app)
    await _person(app, "bob@example.org", ["spaces:read"])
    bob = await _browser(app, "bob@example.org")
    await _take_role(ana, architecte)
    await _take_role(bob, analyste)

    mine = await _mine(ana)
    assert (mine["rule"], mine["imposed"]["model"]) == ("role", MODEL)
    theirs = await _mine(bob)
    assert (theirs["rule"], theirs["imposed"]) == ("everyone", None)
    assert _offered(theirs) == [("A", [MODEL, AUTRE])]
    # Bob peut choisir l'autre modèle ; Ana non, quoi qu'envoie son navigateur.
    assert (await _choose(bob, a, AUTRE)).status_code == 200
    refused = await _choose(ana, a, AUTRE)
    assert (refused.status_code, refused.json()["error"]) == (409, "companion_choice_required")

    # Changer de rôle change les choix, dès la lecture suivante.
    await _take_role(ana, analyste)
    assert (await _mine(ana))["imposed"] is None
    assert (await _choose(ana, a, AUTRE)).status_code == 200


async def test_choix_devenu_interdit_refuse_au_tour_suivant_et_signale(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A")
    ana = await _ana(app)
    assert (await _choose(ana, a, AUTRE)).status_code == 200
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    await _set_rule(admin, {a: [MODEL]})
    response = await _say(ana, "encore", companion=CLAUDE)
    assert (response.status_code, response.json()["error"]) == (409, "companion_choice_required")
    assert claude.sessions[0].closed
    mine = await _mine(ana)
    assert (mine["valid"], mine["stale"]) == (False, True)
    assert mine["imposed"]["model"] == MODEL


# --- Copilot -------------------------------------------------------------------------------


async def test_copilot_non_permis_disparait_et_sa_session_est_refusee(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    a = await _connection(admin, "A")
    # Une personne d'avant le ticket : Copilot relié, aucun choix enregistré, session ouverte.
    ana, _ = await _ana_with_copilot(app)
    _events(await _say(ana, "bonjour"))
    await _set_rule(admin, {a: None})

    response = await _say(ana, "encore")
    assert (response.status_code, response.json()["error"]) == (409, "companion_choice_required")
    assert copilot.sessions[0].closed
    assert len(copilot.sessions) == 1
    mine = await _mine(ana)
    assert _offered(mine) == [("A", [MODEL, AUTRE])]
    assert mine["forbidden_companions"] == [GITHUB_COPILOT]
    # Elle utilisait Copilot sans l'avoir choisi : le volet doit dire pourquoi il change.
    assert mine["stale"] is True
    refused = await ana.put(CHOICE, json={"companion_id": GITHUB_COPILOT})
    assert (refused.status_code, refused.json()["error"]) == (409, "companion_choice_required")


async def test_copilot_seul_permis_est_impose(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    await _connection(admin, "A")
    await _set_rule(admin, {}, copilot=True)
    ana, _ = await _ana_with_copilot(app)
    mine = await _mine(ana)
    assert _offered(mine) == [("GitHub Copilot", None)]
    assert mine["imposed"] == {
        "companion_id": GITHUB_COPILOT,
        "connection_id": None,
        "model": "",
        "label": "GitHub Copilot",
    }
    assert mine["stale"] is False
    assert _events(await _say(ana, "bonjour"))[-1]["type"] == "done"


# --- Aucun choix, clé à saisir -------------------------------------------------------------


async def test_aucun_choix_permis_le_volet_le_dit(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    await _connection(admin, "A")
    await _set_rule(admin, {})
    ana, _ = await _ana_with_copilot(app)
    mine = await _mine(ana)
    assert mine["options"] == []
    assert mine["none_permitted"] is True
    assert mine["imposed"] is None


async def test_connexion_imposee_sans_cle_commune_invite_a_saisir_sa_cle(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    perso = await _connection(admin, "Mammouth", key=None, personal_keys=True)
    await _set_rule(admin, {perso: ["gemini-2.5-pro"]})
    ana = await _ana(app)
    mine = await _mine(ana)
    assert mine["options"] == []
    assert mine["personal_needed"] == [{"connection_id": perso, "label": "Mammouth"}]
    assert mine["none_permitted"] is False
    saved = await ana.put(f"/api/me/companion-keys/{perso}", json={"key": "sk-perso-0123456789"})
    assert saved.status_code == 200, saved.text
    mine = await _mine(ana)
    assert mine["personal_needed"] == []
    assert mine["imposed"]["model"] == "gemini-2.5-pro"


async def test_cle_personnelle_selection_de_noms_saisis_hors_liste_autorisee(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A", models=[MODEL], personal_keys=True)
    await _set_rule(admin, {a: ["gemini-2.5-pro"]})
    ana = await _ana(app)
    saved = await ana.put(f"/api/me/companion-keys/{a}", json={"key": "sk-perso-0123456789"})
    assert saved.status_code == 200, saved.text
    # Avec sa clé : les noms saisis dans la règle (décision 7), la liste autorisée ne vaut pas.
    assert _offered(await _mine(ana)) == [("A", ["gemini-2.5-pro"])]
    # Avec la clé commune : sélection ∩ plafond vide, la connexion n'est pas proposée.
    await _person(app, "bob@example.org", ["spaces:read"])
    bob = await _browser(app, "bob@example.org")
    assert (await _mine(bob))["options"] == []
    assert (await _choose(bob, a, MODEL)).status_code == 409


# --- Suppressions --------------------------------------------------------------------------


async def test_supprimer_un_role_supprime_sa_regle(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A")
    architecte = await _role(admin, "Architecte")
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte)
    ana = await _ana(app)
    await _take_role(ana, architecte)
    assert (await _mine(ana))["rule"] == "role"
    assert (await admin.delete(f"{ROLES}/{architecte}")).status_code == 200
    assert (await admin.get(RULES)).json()["rules"] == []
    assert await db_fetchval(app, "SELECT count(*) FROM companion_choice_rules") == 0
    mine = await _mine(ana)
    assert (mine["rule"], mine["imposed"]) == (None, None)


async def test_supprimer_une_connexion_la_retire_des_regles_apres_les_avoir_nommees(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    a = await _connection(admin, "A")
    b = await _connection(admin, "B")
    architecte = await _role(admin, "Architecte")
    await _set_rule(admin, {a: None, b: None})
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte)
    listed = {c["label"]: c for c in (await admin.get(CONNECTIONS)).json()["connections"]}
    # Ce que la confirmation de suppression nomme : la règle de tout le monde, puis les rôles.
    assert listed["A"]["rules"] == [
        {"role_id": None, "role_label": None},
        {"role_id": architecte, "role_label": "Architecte"},
    ]
    assert listed["B"]["rules"] == [{"role_id": None, "role_label": None}]
    assert (await admin.delete(f"{CONNECTIONS}/{a}")).status_code == 200
    rules = (await admin.get(RULES)).json()["rules"]
    assert [[c["label"] for c in r["connections"]] for r in rules] == [["B"], []]
    # Une règle restée vide ne vaut pas « aucune règle » : elle ne permet plus rien.
    ana = await _ana(app)
    await _take_role(ana, architecte)
    mine = await _mine(ana)
    assert (mine["rule"], mine["options"], mine["none_permitted"]) == ("role", [], True)


# --- Administration ------------------------------------------------------------------------


async def test_lecture_des_regles_pour_l_ecran(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    architecte = await _role(admin, "Architecte")
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte, copilot=True)
    await _set_rule(admin, {a: None})
    body = (await admin.get(RULES)).json()
    assert [(r["role_label"], r["copilot"], r["connections"]) for r in body["rules"]] == [
        (None, False, [{"connection_id": a, "label": "A", "models": None}]),
        ("Architecte", True, [{"connection_id": a, "label": "A", "models": [MODEL]}]),
    ]
    assert body["roles"] == [{"id": architecte, "label": "Architecte"}]
    assert [c["label"] for c in body["connections"]] == ["A"]
    assert body["connections"][0]["models"] == [MODEL, AUTRE]
    assert "key" not in str(body).replace("personal_keys", "").replace("has_key", "")


async def test_modifier_une_regle_la_remplace(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    b = await _connection(admin, "B")
    await _set_rule(admin, {a: None, b: None})
    await _set_rule(admin, {b: [MODEL]}, copilot=True)
    (rule,) = (await admin.get(RULES)).json()["rules"]
    assert (rule["copilot"], rule["connections"]) == (
        True,
        [{"connection_id": b, "label": "B", "models": [MODEL]}],
    )


async def test_supprimer_une_regle(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    await _set_rule(admin, {a: None})
    (rule,) = (await admin.get(RULES)).json()["rules"]
    assert (await admin.delete(f"{RULES}/{rule['id']}")).status_code == 200
    assert (await admin.get(RULES)).json()["rules"] == []
    missing = await admin.delete(f"{RULES}/{rule['id']}")
    assert (missing.status_code, missing.json()["error"]) == (
        404,
        "companion_choice_rule_not_found",
    )


async def test_saisies_refusees(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    empty = await _rule(admin, {a: []})
    assert empty.status_code == 400
    assert empty.json()["error_args"]["fields"] == ["companion_choice_rule_models_required"]
    bad = await _rule(admin, {a: ["x" * 201]})
    assert bad.json()["error_args"]["fields"] == ["companion_connection_model_invalid"]
    twice = await admin.put(
        RULES,
        json={
            "role_id": None,
            "copilot": False,
            "connections": [{"connection_id": a, "models": None}] * 2,
        },
    )
    assert twice.json()["error_args"]["fields"] == ["companion_choice_rule_connection_twice"]
    unknown = await _rule(admin, {str(uuid.uuid4()): None})
    assert (unknown.status_code, unknown.json()["error"]) == (404, "companion_connection_not_found")
    no_role = await _rule(admin, {a: None}, role_id=str(uuid.uuid4()))
    assert (no_role.status_code, no_role.json()["error"]) == (404, "companion_role_not_found")
    assert (await admin.get(RULES)).json()["rules"] == []


async def test_une_personne_non_administratrice_ne_lit_ni_ne_modifie_les_regles(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    await _set_rule(admin, {a: None})
    (rule,) = (await admin.get(RULES)).json()["rules"]
    ana = await _ana(app)
    assert (await ana.get(RULES)).status_code == 403
    assert (await _rule(ana, {})).status_code == 403
    assert (await ana.delete(f"{RULES}/{rule['id']}")).status_code == 403
    # Son propre choix ne lui dit que l'effet des règles, jamais leur contenu.
    mine = await _mine(ana)
    assert "rules" not in mine
    assert (await admin.get(RULES)).json()["rules"][0]["connections"][0]["models"] is None


async def test_une_entree_d_audit_par_changement_de_regle(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    a = await _connection(admin, "A")
    architecte = await _role(admin, "Architecte")
    await _set_rule(admin, {a: None}, role_id=architecte)
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte, copilot=True)
    # Rien de changé : pas de ligne.
    await _set_rule(admin, {a: [MODEL]}, role_id=architecte, copilot=True)
    (rule,) = (await admin.get(RULES)).json()["rules"]
    assert (await admin.delete(f"{RULES}/{rule['id']}")).status_code == 200
    events = (await admin.get("/api/audit", params={"type": "companion_choice_rule"})).json()[
        "events"
    ]
    assert [(e["action"], e["object_id"], e["object_label"]) for e in events] == [
        ("deleted", rule["id"], "Architecte"),
        ("updated", rule["id"], "Architecte"),
        ("created", rule["id"], "Architecte"),
    ]
    assert events[1]["detail"] == {
        "target": "role",
        "copilot": True,
        "connections": ["A"],
        "models": ["A: " + MODEL],
    }
