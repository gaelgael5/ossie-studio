"""Contrainte d'un champ de référentiel par un autre référentiel (`x-referentiel`, ticket
f3363062, epic 80ce1589).

Gael (11/12/2026) : « je voudrais que coté referentiel on puisse avoir une contrainte vers
un autre referentiel. j'enlèverais l'enum et dans la liste de choix j'aurai le label du
referentiel. » Le cas d'exemple : Clients > Subscriptions (liste d'objets) > Plan, contraint par
Prestations (clé `code`, label `label`).

Jeux d'essai discriminants : le label de chaque prestation diffère de sa clé (« Illimité »
pour `Base`), le champ contraint est dans les éléments d'une liste, et la valeur déjà
enregistrée absente (`Flex`) n'est pas au même rang que la valeur nouvelle."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.referentiels.constraints import (
    TargetIndex,
    check_targets,
    refuse_new_absent,
    split_absent,
)
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import SEPARATOR, check_model, constrained_fields
from ossie_studio.referentiels.repo import write_referentiel
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

S = SEPARATOR

PRESTATIONS: dict[str, Any] = {
    "title": "Prestations",
    "type": "object",
    "x-key": ["code"],
    "x-label": "label",
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "label": {"type": "string"}},
}
PRESTATIONS_VALUES = [
    {"code": "Base", "label": "Illimité"},
    {"code": "Club", "label": "Essai"},
    {"code": "Mini", "label": "Standard"},
    {"code": "Premium", "label": "Premium"},
]


def _clients(type_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": "Clients",
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {
            "code": {"type": "string"},
            "nom": {"type": "string"},
            "Subscriptions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"Numero": {"type": "string"}, "Plan": type_schema},
                },
            },
        },
    }


CLIENTS = _clients({"type": "string", "x-referentiel": "prestations"})
# `Flex` a été enregistré avant que la prestation ne disparaisse (critère 5) ; il est
# au rang 1 de C01, la valeur nouvelle des tests sera au rang 0 d'un autre client.
CLIENTS_VALUES = [
    {
        "code": "C01",
        "nom": "Alpha",
        "Subscriptions": [{"Numero": "A", "Plan": "Base"}, {"Numero": "B", "Plan": "Flex"}],
    },
    {"code": "C02", "nom": "Beta", "Subscriptions": [{"Numero": "X", "Plan": "Premium"}]},
]
# L'état d'avant le ticket : une enum recopiée à la main.
ANCIENS = _clients({"type": "string", "enum": ["Base", "Club", "Premium"]})
SUCCURSALES: dict[str, Any] = {
    "title": "Succursales",
    "type": "object",
    "x-key": ["pays", "succursale"],
    "required": ["pays", "succursale"],
    "properties": {"pays": {"type": "string"}, "succursale": {"type": "string"}},
}
EQUIPES: dict[str, Any] = {
    "title": "Équipes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {
        "code": {"type": "string"},
        "parent": {"type": "string", "x-referentiel": "equipes"},
    },
}


def _write(root: Path, name: str, model: dict[str, Any], values: list[Any]) -> None:
    write_referentiel(root, name, model, values, create=True)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write(tmp_path, "prestations", PRESTATIONS, PRESTATIONS_VALUES)
    _write(tmp_path, "succursales", SUCCURSALES, [{"pays": "FR", "succursale": "LILLE"}])
    return tmp_path


# --- Modèle ---------------------------------------------------------------------------------


def test_contrainte_sur_un_champ_des_elements_d_une_liste_acceptee() -> None:
    """Critère 1 : le modèle porte la contrainte, à toute profondeur."""
    assert check_model(CLIENTS) == []
    [(parts, target, _schema)] = constrained_fields(CLIENTS)
    assert (parts, target) == (("Subscriptions", "[]", "Plan"), "prestations")


TO_PRESTATIONS = {"x-referentiel": "prestations"}


@pytest.mark.parametrize(
    ("type_schema", "code"),
    [
        # Critère 6, décision validée par Gael : pas d'enum ET de contrainte.
        ({"type": "string", "enum": ["Base"], **TO_PRESTATIONS}, "constraint_with_enum"),
        ({"type": "object", "properties": {"a": {"type": "string"}}}, "constraint_not_simple"),
        ({"type": "array", "items": {"type": "string"}}, "constraint_not_simple"),
        ({"type": "string", "x-referentiel": "Prestations!"}, "constraint_invalid"),
        ({"type": "string", "x-referentiel": ["prestations"]}, "constraint_invalid"),
    ],
)
def test_contrainte_hors_regle_refusee(type_schema: dict[str, Any], code: str) -> None:
    type_schema = {**TO_PRESTATIONS, **type_schema}
    problems = check_model(_clients(type_schema))
    assert [(p.path, p.code) for p in problems] == [(f"Subscriptions[]{S}Plan", code)]


def test_referentiel_vise_absent_compose_ou_d_un_autre_type_refuse(root: Path) -> None:
    """Critères 7 et 8 : refusés à l'enregistrement, message localisé sur le champ."""
    where = f"Subscriptions[]{S}Plan"
    ghost = _clients({"type": "string", "x-referentiel": "fantome"})
    assert [
        (p.path, p.code, p.detail) for p in check_targets(root, "clients", ghost, internal=True)
    ] == [(where, "constraint_target_unknown", "fantome")]
    composite = _clients({"type": "string", "x-referentiel": "succursales"})
    assert [p.code for p in check_targets(root, "clients", composite, internal=True)] == [
        "constraint_target_composite"
    ]
    integer = _clients({"type": "integer", "x-referentiel": "prestations"})
    assert [p.code for p in check_targets(root, "clients", integer, internal=True)] == [
        "constraint_type_mismatch"
    ]
    assert check_targets(root, "clients", CLIENTS, internal=True) == []


def test_referentiel_qui_se_vise_lui_meme_accepte(root: Path) -> None:
    """Critère 9 : permis, même à la création (le fichier n'existe pas encore)."""
    assert (
        check_model(EQUIPES) == [] and check_targets(root, "equipes", EQUIPES, internal=True) == []
    )
    # Copie profonde : le modèle partagé par les autres tests ne doit pas bouger.
    composite_self = copy.deepcopy(EQUIPES)
    composite_self.update({"x-key": ["code", "parent"], "required": ["code", "parent"]})
    composite_self["properties"]["parent"] = {"type": "string"}
    composite_self["properties"]["chef"] = {"type": "string", "x-referentiel": "equipes"}
    assert [p.code for p in check_targets(root, "equipes", composite_self, internal=True)] == [
        "constraint_target_composite"
    ]


# --- Valeurs --------------------------------------------------------------------------------


def _absent(root: Path, values: list[Any], before: list[Any]) -> tuple[list[str], list[str]]:
    index = TargetIndex(root, ("clients", CLIENTS, values))
    new, kept = split_absent(CLIENTS, values, before, index)
    return [f"{o.label} {o.field} {o.value}" for o in new], [
        f"{o.label} {o.field} {o.value}" for o in kept
    ]


def test_valeur_absente_nouvelle_ou_deja_la(root: Path) -> None:
    """Critères 3 et 5 : « déjà là » se juge par la clé de la valeur et le chemin du champ
    sans les rangs ; retirer le premier contrat de C01 ne rend pas `Flex` nouveau."""
    before = CLIENTS_VALUES
    moved = [{**CLIENTS_VALUES[0], "Subscriptions": [{"Numero": "B", "Plan": "Flex"}]}]
    assert _absent(root, moved + CLIENTS_VALUES[1:], before) == (
        [],
        [f"C01 Subscriptions[0]{S}Plan Flex"],
    )
    elsewhere = [CLIENTS_VALUES[0], {**CLIENTS_VALUES[1], "Subscriptions": [{"Plan": "Flex"}]}]
    assert _absent(root, elsewhere, before) == (
        [f"C02 Subscriptions[0]{S}Plan Flex"],
        [f"C01 Subscriptions[1]{S}Plan Flex"],
    )
    # Le label n'est pas une valeur permise (interdit du ticket) ; une valeur vide n'a rien
    # à vérifier.
    by_label = [{"code": "C03", "Subscriptions": [{"Plan": "Illimité"}, {"Plan": ""}]}]
    assert _absent(root, by_label, []) == ([f"C03 Subscriptions[0]{S}Plan Illimité"], [])
    with pytest.raises(ReferentielError) as caught:
        refuse_new_absent(root, "clients", CLIENTS, by_label, [], internal=True)
    [problem] = caught.value.problems
    assert (problem.code, problem.detail, problem.index) == (
        "value_referentiel_unknown",
        "Prestations : Illimité",
        0,
    )


def test_auto_reference_le_lot_en_cours_compte(root: Path) -> None:
    """Critère 9 : la valeur doit exister dans ce même référentiel, celles du lot comprises."""
    values = [{"code": "DSI"}, {"code": "ETUDES", "parent": "DSI"}]
    refuse_new_absent(root, "equipes", EQUIPES, values, [], internal=True)
    with pytest.raises(ReferentielError):
        refuse_new_absent(
            root, "equipes", EQUIPES, [{"code": "ETUDES", "parent": "DSI"}], [], internal=True
        )


def test_referentiel_vise_qui_ne_peut_pas_l_etre_ne_fait_rien_refuser(root: Path) -> None:
    """Un modèle venu de Git qui vise un référentiel absent ou composé est signalé ; la
    saisie des valeurs n'est pas bloquée pour autant (critère 8, « signalé »)."""
    values = [{"code": "C9", "Subscriptions": [{"Plan": "Z"}]}]
    for target in ("fantome", "succursales"):
        model = _clients({"type": "string", "x-referentiel": target})
        refuse_new_absent(root, "clients", model, values, [], internal=True)


# --- Écran (API) ----------------------------------------------------------------------------


def _files() -> dict[str, str | None]:
    return {
        "referentiels/prestations/modele.schema.yaml": json.dumps(PRESTATIONS),
        "referentiels/prestations/valeurs.json": json.dumps(PRESTATIONS_VALUES),
        "referentiels/clients/modele.schema.yaml": json.dumps(CLIENTS),
        "referentiels/clients/valeurs.json": json.dumps(CLIENTS_VALUES),
        "referentiels/anciens/modele.schema.yaml": json.dumps(ANCIENS),
        "referentiels/anciens/valeurs.json": json.dumps(
            [{"code": "A1", "Subscriptions": [{"Plan": "Club"}]}]
        ),
        "referentiels/succursales/modele.schema.yaml": json.dumps(SUCCURSALES),
        "referentiels/succursales/valeurs.json": json.dumps(
            [{"pays": "FR", "succursale": "LILLE"}]
        ),
        # Venu de Git : vise un référentiel absent (critère 8, « signalé »).
        "referentiels/orphelin/modele.schema.yaml": json.dumps(
            _clients({"type": "string", "x-referentiel": "fantome"})
        ),
    }


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    return api_space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/referentiels{rest}"


async def test_poser_la_contrainte_a_la_place_de_l_enum(space: ApiSpace) -> None:
    """Critères 1 et 6 : l'enum retirée, la contrainte posée ; les deux à la fois refusés."""
    both = _clients({"type": "string", "enum": ["Base"], "x-referentiel": "prestations"})
    refused = await space.client.put(_url(space, "/anciens/modele"), json={"model": both})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error_args"]["problems"] == [
        {"path": f"Subscriptions[]{S}Plan", "code": "constraint_with_enum", "detail": "prestations"}
    ]
    saved = await space.client.put(_url(space, "/anciens/modele"), json={"model": CLIENTS})
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(_url(space, "/anciens"))).json()
    items = detail["model"]["properties"]["Subscriptions"]["items"]
    assert items["properties"]["Plan"] == {"type": "string", "x-referentiel": "prestations"}
    assert detail["constraint_problems"] == []


async def test_referentiel_vise_absent_ou_compose_refuse_a_l_enregistrement(
    space: ApiSpace,
) -> None:
    """Critères 7 et 8 : refusés, à l'aperçu comme à l'enregistrement."""
    cases = (
        ("fantome", "constraint_target_unknown"),
        ("succursales", "constraint_target_composite"),
    )
    for target, code in cases:
        model = _clients({"type": "string", "x-referentiel": target})
        refused = await space.client.put(_url(space, "/anciens/modele"), json={"model": model})
        assert refused.status_code == 400, refused.text
        assert [p["code"] for p in refused.json()["error_args"]["problems"]] == [code]
        preview = await space.client.post(
            _url(space, "/anciens/modele/apercu"), json={"model": model}
        )
        assert [p["code"] for p in preview.json()["model_problems"]] == [code]


async def test_modele_venu_de_git_qui_vise_un_absent_est_signale(space: ApiSpace) -> None:
    """Critère 8 : à la lecture d'un fichier venu de Git, signalé (pas de refus de lecture)."""
    answer = await space.client.get(_url(space, "/orphelin"))
    assert answer.status_code == 200, answer.text
    assert answer.json()["constraint_problems"] == [
        {
            "path": f"Subscriptions[]{S}Plan",
            "code": "constraint_target_unknown",
            "detail": "fantome",
        }
    ]


async def test_liste_de_choix_avec_le_label_la_cle_enregistree(space: ApiSpace) -> None:
    """Critère 2 : les choix montrent Illimité, Essai, Standard, Premium ; choisir
    « Illimité » enregistre `Base`."""
    loaded = (await space.client.get(_url(space, "/clients/valeurs"))).json()
    offered = loaded["choices"]["prestations"]
    assert (offered["title"], offered["labelled"], offered["error"]) == ("Prestations", True, None)
    assert [(i["key"], i["label"]) for i in offered["items"]] == [
        ("Base", "Illimité"),
        ("Club", "Essai"),
        ("Mini", "Standard"),
        ("Premium", "Premium"),
    ]
    values = [*CLIENTS_VALUES, {"code": "C03", "Subscriptions": [{"Numero": "N", "Plan": "Base"}]}]
    saved = await space.client.put(_url(space, "/clients/valeurs"), json={"values": values})
    assert saved.status_code == 200, saved.text
    [c03] = [v for v in saved.json()["values"] if v["code"] == "C03"]
    assert c03["Subscriptions"] == [{"Numero": "N", "Plan": "Base"}]
    plain = await space.client.get(_url(space, "/prestations/valeurs"))
    assert "choices" not in plain.json()  # sans champ contraint, rien de plus


async def test_valeur_absente_nouvelle_refusee_nomme_prestations(space: ApiSpace) -> None:
    """Critère 3 : refusé, le problème désigne le champ et nomme Prestations."""
    values = [*CLIENTS_VALUES, {"code": "C03", "Subscriptions": [{"Numero": "Z", "Plan": "Flex"}]}]
    refused = await space.client.put(_url(space, "/clients/valeurs"), json={"values": values})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "values_invalid"
    assert refused.json()["error_args"]["problems"] == [
        {
            "path": f"C03{S}Subscriptions[0]{S}Plan",
            "code": "value_referentiel_unknown",
            "detail": "Prestations : Flex",
            "index": 2,
            "field": f"Subscriptions[0]{S}Plan",
        }
    ]
    checked = await space.client.post(
        _url(space, "/clients/valeurs/verification"), json={"values": values}
    )
    body = checked.json()
    assert body["ok"] is False
    assert [p["code"] for p in body["problems"]] == ["value_referentiel_unknown"]


async def test_valeur_deja_la_signalee_sans_bloquer(space: ApiSpace) -> None:
    """Critère 5 : enregistrer une autre modification de C01 passe ; `Flex` est signalé."""
    renamed = [{**CLIENTS_VALUES[0], "nom": "Alpha bis"}, CLIENTS_VALUES[1]]
    checked = await space.client.post(
        _url(space, "/clients/valeurs/verification"), json={"values": renamed}
    )
    body = checked.json()
    assert (body["ok"], body["problems"]) == (True, [])
    assert body["warnings"] == [
        {
            "path": f"C01{S}Subscriptions[1]{S}Plan",
            "code": "value_referentiel_absent",
            "detail": "Prestations : Flex",
            "index": 0,
            "field": f"Subscriptions[1]{S}Plan",
        }
    ]
    saved = await space.client.put(_url(space, "/clients/valeurs"), json={"values": renamed})
    assert saved.status_code == 200, saved.text


# --- Import ---------------------------------------------------------------------------------

TEMPLATE = '{"code": $.code, "Subscriptions": [{"Numero": $.numero, "Plan": $.plan}]}'
CSV = b"code;numero;plan\nC05;R5;Flex\nC06;R6;Premium\n"


def _imports(space: ApiSpace, rest: str = "") -> str:
    return _url(space, f"/clients/imports{rest}")


async def test_import_tague_la_ligne_la_personne_decide(space: ApiSpace) -> None:
    """Critère 4 : la ligne C05 (`Flex`) est taguée, pas refusée ; gardée, elle est écrite
    puis signalée. Même étiquette que la cartographie."""
    created = await space.client.post(
        _imports(space), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        _imports(space, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    await space.client.put(_imports(space, "/fichier/template"), json={"template": TEMPLATE})
    upload = {"file": ("f.csv", CSV, "text/csv")}
    first = await space.client.post(_imports(space, "/fichier/import"), files=upload)
    assert first.status_code == 409, first.text
    report = first.json()["error_args"]["report"]
    assert report["tagged"] == 1
    [line] = report["tagged_lines"]
    assert (line["key"], line["kind"]) == ("C05", "new")
    assert line["tags"] == [
        {
            "code": "property_referentiel_unknown",
            "property": f"Subscriptions[0]{S}Plan",
            "properties": [f"Subscriptions[0]{S}Plan"],
            "referentiel": "prestations",
            "title": "Prestations",
            "value": "Flex",
        }
    ]
    done = await space.client.post(
        _imports(space, "/fichier/import"), data={"reviewed": "true"}, files=upload
    )
    assert done.status_code == 200, done.text
    values = (await space.client.get(_url(space, "/clients/valeurs"))).json()["values"]
    assert {v["code"] for v in values} == {"C01", "C02", "C05", "C06"}
    checked = await space.client.post(
        _url(space, "/clients/valeurs/verification"), json={"values": values}
    )
    assert {w["path"] for w in checked.json()["warnings"]} == {
        f"C01{S}Subscriptions[1]{S}Plan",
        f"C05{S}Subscriptions[0]{S}Plan",
    }


# --- Agent (MCP) ----------------------------------------------------------------------------

AGENT = "constraint-agent"


@pytest.fixture
async def agent(app: FastAPI, space: ApiSpace) -> ApiSpace:
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('cst', $1, true) "
            "RETURNING id",
            ["write_documents"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="cst", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return space


async def _agent(app: FastAPI, space: ApiSpace, documents: list[Any]) -> tuple[bool, Any]:
    args = {"space": space.space_id, "message": "contrainte", "documents": documents}
    result = await call_tool(app, AGENT, "write_documents", args)
    body = result.structured_content if not result.is_error else json.loads(result.content[0].text)
    return result.is_error, body


def _value(key: str, content: dict[str, Any], name: str = "clients") -> dict[str, Any]:
    return {
        "document_type": "referentiel_valeur",
        "identity": {"referentiel": name, "key": key},
        "content": content,
    }


async def test_agent_valeur_absente_refusee_message_nomme_prestations(
    app: FastAPI, agent: ApiSpace
) -> None:
    """Critère 3, côté agent : refus localisé sur le champ, message qui nomme Prestations."""
    content = {"code": "C07", "Subscriptions": [{"Numero": "Q", "Plan": "Flex"}]}
    error, body = await _agent(app, agent, [_value("C07", content)])
    assert error, body
    [problem] = body["errors"]
    assert problem["path"] == "$.documents[0].content.Subscriptions[0].Plan"
    assert (problem["code"], problem["problem"]) == ("values_invalid", "value_referentiel_unknown")
    assert "Prestations" in problem["message"] and "Flex" in problem["message"]
    content["Subscriptions"][0]["Plan"] = "Premium"
    error, body = await _agent(app, agent, [_value("C07", content)])
    assert not error, body


async def test_agent_modele_qui_vise_un_absent_refuse(app: FastAPI, agent: ApiSpace) -> None:
    """Critère 8, côté agent : le chemin désigne le mot-clé du champ, le message le nom visé."""
    document = {
        "document_type": "referentiel_modele",
        "identity": {"referentiel": "nouveaux"},
        "content": _clients({"type": "string", "x-referentiel": "fantome"}),
    }
    error, body = await _agent(app, agent, [document])
    assert error, body
    [problem] = body["errors"]
    assert problem["path"] == (
        "$.documents[0].content.properties.Subscriptions.items.properties.Plan.x-referentiel"
    )
    assert (problem["code"], problem["problem"]) == ("model_invalid", "constraint_target_unknown")
    assert "fantome" in problem["message"]


async def test_agent_auto_reference_dans_un_meme_lot(app: FastAPI, agent: ApiSpace) -> None:
    """Critère 9, côté agent : le parent écrit d'abord dans le lot sert à l'enfant."""
    documents = [
        {
            "document_type": "referentiel_modele",
            "identity": {"referentiel": "equipes"},
            "content": EQUIPES,
        },
        _value("DSI", {"code": "DSI"}, "equipes"),
        _value("ETUDES", {"code": "ETUDES", "parent": "DSI"}, "equipes"),
    ]
    error, body = await _agent(app, agent, documents)
    assert not error, body
    orphan = [_value("RH", {"code": "RH", "parent": "DIRECTION"}, "equipes")]
    error, body = await _agent(app, agent, orphan)
    assert error and body["errors"][0]["problem"] == "value_referentiel_unknown", body
