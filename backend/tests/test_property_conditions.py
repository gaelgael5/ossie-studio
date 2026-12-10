"""Condition d'affichage d'une propriété (ticket docflow 10b654fa, epic « Property grid -
Affichage conditionnel d'une propriété ») : expression JSLT sur l'objet entier, stockée
dans `proprietes.<propriété>.condition` du fichier d'extension du schéma, mêmes règles
pour un type de la cartographie et pour le modèle d'un référentiel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.errors import ApiError
from ossie_studio.property_conditions import (
    ConditionError,
    check_conditions,
    evaluate_condition,
    hidden_by_conditions,
    record_of,
)
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import (
    model_path,
    model_settings_after,
    read_model_settings,
    values_path,
    write_model_settings,
)
from ossie_studio.referentiels.values import dump_values
from tests.conftest import bootstrap_admin, create_plain_user
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_space_rights import _as, _attach, _profile, _space, _user_in_team

OBSOLETE = '$.statut == "obsolete"'
COND = {"condition": OBSOLETE}

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "required: [statut]\n"
    "properties:\n  statut:\n    type: string\n    enum: [actif, obsolete]\n"
    "  date_decommissionnement:\n    type: string\n    format: date\n"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / type_path("app")).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / type_path("app")).write_text(APP, encoding="utf-8")
    return tmp_path


def test_evaluation() -> None:
    """Critère 2 : `obsolete` affichée, `actif` cachée ; absent ou null : cachée ; une
    valeur qui n'est ni vraie ni fausse est une erreur ; l'entrée est l'objet vu par la
    grille (propriétés à la racine, clé, nom et documentation d'un objet de carto)."""
    assert evaluate_condition(OBSOLETE, {"statut": "obsolete"}) is True
    assert evaluate_condition(OBSOLETE, {"statut": "actif"}) is False
    assert evaluate_condition("$.absent", {}) is False
    with pytest.raises(ConditionError, match="vrai ou faux"):
        evaluate_condition("$.statut", {"statut": "actif"})
    with pytest.raises(ConditionError, match="ligne 1"):
        evaluate_condition("$.statut ==", {})
    record = record_of({"statut": "actif", "nom": "propre"}, {"cle": "A1", "nom": "base", "x": 1})
    assert record == {"cle": "A1", "nom": "propre", "statut": "actif"}
    assert evaluate_condition('$.cle == "A1"', record) is True


def test_proprietes_cachees() -> None:
    settings = {"date_decommissionnement": COND, "note": {"condition": "$.x"}, "a": {}}
    hidden, errors = hidden_by_conditions(settings, {"statut": "actif", "x": 3})
    assert hidden == ["date_decommissionnement"]
    assert list(errors) == ["note"]


def test_controles() -> None:
    """Critères 3 et 4 : expression mal formée refusée avec le message du moteur ;
    condition sur une propriété obligatoire refusée."""
    check_conditions({"d": COND}, [])
    with pytest.raises(ApiError) as exc:
        check_conditions({"d": {"condition": "$.statut =="}}, [])
    assert exc.value.code == "property_condition_syntax"
    assert exc.value.args_dict["property"] == "d"
    assert "ligne 1" in exc.value.args_dict["message"]
    with pytest.raises(ApiError) as exc:
        check_conditions({"statut": COND}, ["statut"])
    assert exc.value.code == "property_condition_required"
    # Inchangée : pas recompilée (une condition déjà enregistrée ne bloque pas le reste).
    old = {"d": {"condition": "$.statut =="}}
    check_conditions(old, [], old)


def test_type_de_carto(root: Path) -> None:
    """Critère 1 : la condition est enregistrée dans le fichier d'extension ; une
    propriété renommée la garde ; retirée, elle la perd."""
    save_type(
        root,
        parse_type("app", APP),
        create=False,
        settings={"date_decommissionnement": COND},
    )
    assert read_cartographie(root).settings["app"] == {"date_decommissionnement": COND}
    renamed = APP.replace("date_decommissionnement", "fin")
    save_type(root, parse_type("app", renamed), create=False)
    assert read_cartographie(root).settings["app"] == {"fin": COND}
    with pytest.raises(ApiError) as exc:
        save_type(root, parse_type("app", renamed), create=False, settings={"statut": COND})
    assert exc.value.code == "property_condition_required"
    with pytest.raises(ApiError) as exc:
        save_type(
            root, parse_type("app", renamed), create=False, settings={"fin": {"condition": "$."}}
        )
    assert exc.value.code == "property_condition_syntax"
    assert read_cartographie(root).settings["app"] == {"fin": COND}


NOTES: dict[str, Any] = {
    "title": "Notes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {
        "code": {"type": "string"},
        "statut": {"type": "string"},
        "fin": {"type": "string"},
    },
}
REF_FILES = {
    model_path("notes"): dump_model(NOTES),
    values_path("notes"): dump_values(NOTES, [{"code": "a", "statut": "actif"}]),
}


def test_modele_de_referentiel(tmp_path: Path) -> None:
    """Critère 6 : même réglage sur un modèle de référentiel."""
    for path, text in REF_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    assert model_settings_after(tmp_path, "notes", NOTES, NOTES, {"fin": COND}) == {"fin": COND}
    with pytest.raises(ApiError) as exc:
        model_settings_after(tmp_path, "notes", NOTES, NOTES, {"code": COND})
    assert exc.value.code == "property_condition_required"
    assert read_model_settings(tmp_path, "notes") == {}


def test_modele_de_referentiel_condition_suit_le_renommage(tmp_path: Path) -> None:
    # Comme les types de la cartographie (décision de Gael, ticket a8162553) : renommer
    # `statut` en `etat` dans un modèle de référentiel fait suivre la condition qui le lit,
    # sinon `$.statut` ne lit plus rien et `fin` est masquée sur toutes les valeurs.
    for path, text in REF_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    write_model_settings(tmp_path, "notes", {"fin": COND})
    props = {("etat" if k == "statut" else k): v for k, v in NOTES["properties"].items()}
    renamed = {**NOTES, "properties": props}
    after = model_settings_after(tmp_path, "notes", NOTES, renamed)
    assert after == {"fin": {"condition": '$.etat == "obsolete"'}}
    # Ce que l'écran envoie sous l'ancien nom suit de même.
    sent = model_settings_after(tmp_path, "notes", NOTES, renamed, {"fin": COND})
    assert sent == {"fin": {"condition": '$.etat == "obsolete"'}}


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {type_path("app"): APP, **REF_FILES})
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    client = api_space.client
    # « Tester sur » : affichée, cachée, ou l'erreur du moteur.
    shown = await client.post(
        "/api/jslt-condition", json={"expression": OBSOLETE, "objet": {"statut": "obsolete"}}
    )
    assert shown.json() == {"affichee": True, "erreur": None}
    hidden = await client.post(
        "/api/jslt-condition", json={"expression": OBSOLETE, "objet": {"statut": "actif"}}
    )
    assert hidden.json() == {"affichee": False, "erreur": None}
    broken = await client.post("/api/jslt-condition", json={"expression": "$.statut =="})
    assert broken.status_code == 200
    assert broken.json()["affichee"] is None
    assert "ligne 1" in broken.json()["erreur"]

    base = f"{api_space.base}/cartographie"
    detail = (await client.get(f"{base}/types/app")).json()
    saved = await client.put(
        f"{base}/types/app",
        json={"schema": detail["document"], "proprietes": {"date_decommissionnement": COND}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["proprietes"] == {"date_decommissionnement": COND}
    refused = await client.put(
        f"{base}/types/app", json={"schema": detail["document"], "proprietes": {"statut": COND}}
    )
    assert refused.status_code == 400
    assert refused.json() == {
        "error": "property_condition_required",
        "error_args": {"property": "statut"},
    }
    refs = f"{api_space.base}/referentiels"
    model = await client.put(
        f"{refs}/notes/modele", json={"model": NOTES, "proprietes": {"fin": COND}}
    )
    assert model.status_code == 200, model.text
    assert model.json()["proprietes"] == {"fin": COND}


# --- Évaluation dans les grilles (ticket b808461a) ----------------------------------------

OBJECTS = {
    "cartographie/objets/app/a1.yaml": "cle: A1\ntype: app\nnom: Boutique\nproprietes:\n"
    "  statut: actif\n  date_decommissionnement: '2027-01-01'\n",
    "cartographie/objets/app/a2.yaml": "cle: A2\ntype: app\nnom: Vieux CRM\nproprietes:\n"
    "  statut: obsolete\n",
    "cartographie/types/app.extend.yaml": "proprietes:\n  date_decommissionnement:\n"
    "    condition: '$.statut == \"obsolete\"'\n  documentation_x:\n    condition: '$.nom'\n",
    "referentiels/notes/modele.extend.yaml": "proprietes:\n  fin:\n"
    "    condition: '$.statut == \"obsolete\"'\n",
}


@pytest.fixture
async def grid_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    notes = dump_values(
        NOTES, [{"code": "a", "statut": "actif", "fin": "x"}, {"code": "b", "statut": "obsolete"}]
    )
    forge_edit(space, {type_path("app"): APP, **REF_FILES, values_path("notes"): notes, **OBJECTS})
    return space


async def test_au_chargement(grid_space: ApiSpace) -> None:
    """Critère 1 : objet `actif` : `date_decommissionnement` cachée, sa valeur reste ;
    `obsolete` : affichée. Une condition en erreur est rendue avec son message. Dans
    une liste de valeurs : les propriétés cachées par ligne."""
    client = grid_space.client
    base = f"{grid_space.base}/cartographie/objets/app"
    a1 = (await client.get(f"{base}/A1")).json()
    assert a1["conditions"]["cachees"] == ["date_decommissionnement"]
    assert a1["properties"]["date_decommissionnement"] == "2027-01-01"
    assert "vrai ou faux" in a1["conditions"]["erreurs"]["documentation_x"]
    a2 = (await client.get(f"{base}/A2")).json()
    assert a2["conditions"]["cachees"] == []
    refs = f"{grid_space.base}/referentiels"
    values = (await client.get(f"{refs}/notes/valeurs")).json()
    assert [v["code"] for v in values["values"]] == ["a", "b"]
    assert values["conditions"] == [
        {"cachees": ["fin"], "erreurs": {}},
        {"cachees": [], "erreurs": {}},
    ]


async def test_en_direct(grid_space: ApiSpace) -> None:
    """Critère 2 : l'objet en cours de saisie, évalué sans rien enregistrer."""
    conditions = {"date_decommissionnement": OBSOLETE, "note": "$.statut"}
    shown = await grid_space.client.post(
        "/api/jslt-conditions", json={"conditions": conditions, "objet": {"statut": "obsolete"}}
    )
    assert shown.json()["cachees"] == []
    assert list(shown.json()["erreurs"]) == ["note"]
    hidden = await grid_space.client.post(
        "/api/jslt-conditions", json={"conditions": conditions, "objet": {"statut": "actif"}}
    )
    assert hidden.json()["cachees"] == ["date_decommissionnement"]


async def test_routes_bornees_jamais_d_erreur_serveur(grid_space: ApiSpace) -> None:
    """Ticket f285aac7 : les deux routes ouvertes à toute personne connectée répondent par
    le message de la condition (imbrication, motif à retour arrière, expression trop
    longue), et refusent par un refus nommé trop de conditions ou un objet trop gros."""
    client = grid_space.client
    nested = "(" * 900 + "true" + ")" * 900
    deep = await client.post("/api/jslt-condition", json={"expression": nested})
    assert (deep.status_code, deep.json()) == (
        200,
        {"affichee": None, "erreur": "expression trop imbriquée"},
    )
    slow = {"expression": 'regexismatch($.s, "(a+)+$")', "objet": {"s": "a" * 24 + "!"}}
    regex = await client.post("/api/jslt-condition", json=slow)
    assert regex.status_code == 200 and "motif non admis" in regex.json()["erreur"]
    long = await client.post("/api/jslt-condition", json={"expression": "true or " * 400 + "1"})
    assert long.status_code == 200 and "expression trop longue" in long.json()["erreur"]
    live = await client.post(
        "/api/jslt-conditions", json={"conditions": {"p": nested, "q": "true"}, "objet": {}}
    )
    assert (live.status_code, live.json()) == (
        200,
        {"cachees": [], "erreurs": {"p": "expression trop imbriquée"}},
    )

    def refusal(field: str) -> tuple[int, dict[str, object]]:
        return 413, {"error": "invalid_request", "error_args": {"fields": [field]}}

    grid = {f"p{i}": '$.statut == "x"' for i in range(200)}
    full = await client.post("/api/jslt-conditions", json={"conditions": grid, "objet": {}})
    assert (full.status_code, len(full.json()["cachees"])) == (200, 200)
    many = await client.post(
        "/api/jslt-conditions", json={"conditions": {**grid, "de_trop": "true"}, "objet": {}}
    )
    assert (many.status_code, many.json()) == refusal("conditions_too_many")
    big = {"texte": "x" * 300_000}
    for path, body in (
        ("/api/jslt-condition", {"expression": "true", "objet": big}),
        ("/api/jslt-conditions", {"conditions": {"p": "true"}, "objet": big}),
    ):
        refused = await client.post(path, json=body)
        assert (refused.status_code, refused.json()) == refusal("objet_too_large")


async def test_routes_d_essai_exigent_une_lecture(client: AsyncClient, app: FastAPI) -> None:
    """Décision de Gael (ticket f285aac7) : les deux routes d'évaluation exigent la lecture
    de la cartographie ou des référentiels, tenue globalement ou par l'équipe d'un espace
    (les routes n'ont pas d'espace) ; sans elle 403, sans session 401."""
    await bootstrap_admin(client)
    calls = (
        ("/api/jslt-condition", {"expression": OBSOLETE, "objet": {"statut": "obsolete"}}),
        ("/api/jslt-conditions", {"conditions": {"fin": OBSOLETE}, "objet": {"statut": "x"}}),
    )
    space = await _space(app, "finance")
    readers = (
        ("carto@example.org", "cartographie:read"),
        ("refs@example.org", "referentiels:read"),
    )
    for email, cap in readers:
        _user_id, team = await _user_in_team(app, email, f"Equipe {cap}")
        await _attach(app, space, team, await _profile(app, f"Lecture {cap}", [cap]))
        async with _as(app, email) as reader:
            shown = await reader.post(calls[0][0], json=calls[0][1])
            assert (shown.status_code, shown.json()) == (200, {"affichee": True, "erreur": None})
            live = await reader.post(calls[1][0], json=calls[1][1])
            assert (live.status_code, live.json()["cachees"]) == (200, ["fin"])
    _user_id, team = await _user_in_team(app, "contrats@example.org", "Contrats")
    await _attach(app, space, team, await _profile(app, "Contrats", ["contrats:read"]))
    await create_plain_user(app, "rien@example.org", "motdepasse-solide")
    for email in ("rien@example.org", "contrats@example.org"):
        async with _as(app, email) as nobody:
            for path, body in calls:
                refused = await nobody.post(path, json=body)
                assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        for path, body in calls:
            assert (await anon.post(path, json=body)).status_code == 401
