"""Label d'un référentiel (`x-label`, ticket 16802124, epic 80ce1589).

Gael (11/12/2026) : « à côté de l'information qui identifie la clef dans le
referentiel il en faut une autre pour identifier le Label. » Le label s'affiche
partout dans la cartographie (liste de choix, fiche, vignette, colonnes) ; c'est
toujours la clé qui est enregistrée.

Jeux d'essai discriminants : la propriété `libelle` (que l'indice d'avant prenait
d'office, `_HINT_NAMES`) porte un texte différent du label (`court`), pour qu'un test
qui passerait sans `x-label` échoue."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import SEPARATOR, check_model, model_label
from ossie_studio.referentiels.repo import write_referentiel
from ossie_studio.referentiels.values import label_of, value_labels
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

S = SEPARATOR

PRESTATIONS: dict[str, Any] = {
    "title": "Prestations",
    "type": "object",
    "x-key": ["code"],
    "x-label": "court",
    "required": ["code"],
    "properties": {
        "code": {"type": "string"},
        "libelle": {"type": "string"},
        "court": {"type": "string"},
        "tarif": {"type": "object", "properties": {"montant": {"type": "number"}}},
        "zones": {"type": "array", "items": {"type": "string"}},
    },
}
PRESTATIONS_VALUES = [
    {"code": "Delivery", "libelle": "Livraison à domicile", "court": "Livraison"},
    {"code": "Dropoff", "libelle": "Dépôt en agence", "court": "Dépôt"},
    # Critère 5 : un label vide montre la clé.
    {"code": "Swap", "libelle": "Échange standard", "court": ""},
]
SITES_MODEL: dict[str, Any] = {
    "title": "Sites",
    "type": "object",
    "x-key": ["pays", "site"],
    "x-label": "nom",
    "required": ["pays", "site"],
    "properties": {
        "pays": {"type": "string"},
        "site": {"type": "string"},
        "nom": {"type": "string"},
    },
}
SITES_VALUES = [{"pays": "FR", "site": "LYON", "nom": "Site de Lyon"}]
PAYS_MODEL: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "libelle": {"type": "string"}},
}
PAYS_VALUES = [{"code": "FR", "libelle": "France"}]
APP_TYPE = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  prestation:\n    type: string\n  pays:\n    type: string\n"
    "  site_pays:\n    type: string\n  site:\n    type: string\n"
)
LINKS = (
    "referentiels:\n"
    "- referentiel: pays\n  proprietes:\n    pays: code\n"
    "- referentiel: prestations\n  proprietes:\n    prestation: code\n"
    "- referentiel: sites\n  proprietes:\n    site_pays: pays\n    site: site\n"
)


def _object(key: str, props: str) -> str:
    return f"cle: {key}\ntype: application\nnom: {key}\nproprietes:\n{props}"


def _files() -> dict[str, str | None]:
    return {
        "referentiels/prestations/modele.schema.yaml": json.dumps(PRESTATIONS),
        "referentiels/prestations/valeurs.json": json.dumps(PRESTATIONS_VALUES),
        "referentiels/sites/modele.schema.yaml": json.dumps(SITES_MODEL),
        "referentiels/sites/valeurs.json": json.dumps(SITES_VALUES),
        "referentiels/pays/modele.schema.yaml": json.dumps(PAYS_MODEL),
        "referentiels/pays/valeurs.json": json.dumps(PAYS_VALUES),
        "cartographie/types/application.schema.yaml": APP_TYPE,
        "cartographie/types/application.extend.yaml": LINKS,
        "cartographie/objets/application/app-01.yaml": _object(
            "APP-01",
            "  prestation: Delivery\n  pays: FR\n  site_pays: FR\n  site: LYON\n",
        ),
        "cartographie/objets/application/app-02.yaml": _object("APP-02", "  prestation: Swap\n"),
    }


# --- Modèle ---------------------------------------------------------------------------------


def test_label_facultatif_sur_une_propriete_simple_accepte() -> None:
    assert check_model(PRESTATIONS) == []
    without = {k: v for k, v in PRESTATIONS.items() if k != "x-label"}
    assert check_model(without) == []
    assert (model_label(PRESTATIONS), model_label(without)) == ("court", None)
    # Une propriété facultative peut servir de label (pas d'obligation, critère 5).
    assert "court" not in PRESTATIONS["required"]


@pytest.mark.parametrize(
    ("label", "path", "code"),
    [
        ("fantome", f"x-label{S}fantome", "label_property_unknown"),
        # Une propriété d'un niveau inférieur n'est pas une propriété de premier niveau.
        (f"tarif{S}montant", f"x-label{S}tarif{S}montant", "label_property_unknown"),
        ("tarif", f"x-label{S}tarif", "label_property_not_simple"),
        ("zones", f"x-label{S}zones", "label_property_not_simple"),
        ("", "x-label", "label_invalid"),
        (["court"], "x-label", "label_invalid"),
    ],
)
def test_label_hors_regle_refuse_a_l_enregistrement(
    tmp_path: Path, label: Any, path: str, code: str
) -> None:
    """Critère 7 : refusé à l'enregistrement du modèle, problème localisé sous x-label."""
    model = {**PRESTATIONS, "x-label": label}
    assert [(p.path, p.code) for p in check_model(model)] == [(path, code)]
    with pytest.raises(ReferentielError) as caught:
        write_referentiel(tmp_path, "prestations", model, [], create=True)
    assert caught.value.code == "model_invalid"


def test_propriete_du_label_supprimee_refusee_comme_pour_la_cle() -> None:
    """Critère 8 : comme la clé, une propriété retirée (ou renommée) sans que `x-label`
    suive est refusée ; l'écran fait suivre le renommage, l'agent réécrit `x-label`."""
    props = {k: v for k, v in PRESTATIONS["properties"].items() if k != "court"}
    removed = {**PRESTATIONS, "properties": props}
    assert [p.code for p in check_model(removed)] == ["label_property_unknown"]
    renamed = {**PRESTATIONS, "properties": {**props, "abrege": {"type": "string"}}}
    assert [p.code for p in check_model(renamed)] == ["label_property_unknown"]
    assert check_model({**renamed, "x-label": "abrege"}) == []
    key_removed = {**PRESTATIONS, "properties": {**props, "court": {"type": "string"}}}
    key_removed["properties"].pop("code")
    assert "key_property_unknown" in {p.code for p in check_model(key_removed)}


def test_labels_des_valeurs_vide_ou_absent_montre_la_cle() -> None:
    assert value_labels(PRESTATIONS, PRESTATIONS_VALUES) == {
        ("Delivery",): "Livraison",
        ("Dropoff",): "Dépôt",
    }
    assert value_labels(PAYS_MODEL, PAYS_VALUES) == {}
    assert value_labels(SITES_MODEL, SITES_VALUES) == {("FR", "LYON"): "Site de Lyon"}
    assert label_of({"court": "  "}, "court") is None
    assert label_of({"court": 3}, "court") == "3"
    assert label_of({"court": "Livraison"}, None) is None


# --- Écran du référentiel (API) -------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    return api_space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}{rest}"


async def test_choisir_le_label_puis_enregistrer(space: ApiSpace) -> None:
    """Critère 1 : Prestations, Label = `label`, enregistrer : le modèle porte
    `x-label: label`."""
    model = {k: v for k, v in PRESTATIONS.items() if k != "x-label"}
    model = {**model, "properties": {**model["properties"], "label": {"type": "string"}}}
    saved = await space.client.put(
        _url(space, "/referentiels/prestations/modele"),
        json={"model": {**model, "x-label": "label"}},
    )
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(_url(space, "/referentiels/prestations"))).json()
    assert detail["model"]["x-label"] == "label"
    assert "\nx-label: label\n" in detail["model_yaml"]


async def test_label_refuse_a_l_ecran_avec_le_probleme(space: ApiSpace) -> None:
    refused = await space.client.put(
        _url(space, "/referentiels/prestations/modele"),
        json={"model": {**PRESTATIONS, "x-label": "tarif"}},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "model_invalid"
    assert refused.json()["error_args"]["problems"] == [
        {"path": f"x-label{S}tarif", "code": "label_property_not_simple", "detail": ""}
    ]
    preview = await space.client.post(
        _url(space, "/referentiels/prestations/modele/apercu"),
        json={"model": {**PRESTATIONS, "x-label": "fantome"}},
    )
    assert [p["code"] for p in preview.json()["model_problems"]] == ["label_property_unknown"]


# --- Cartographie ---------------------------------------------------------------------------


def _carto(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def test_liste_de_choix_montre_le_label_la_cle_en_indice(space: ApiSpace) -> None:
    """Critères 2, 4, 5, 6 : label puis clé en indice ; label vide → clé ; sans label,
    comme avant (clé, puis la première propriété parlante)."""
    answer = await space.client.get(_carto(space, "/types/application/referentiels/valeurs"))
    assert answer.status_code == 200, answer.text
    by_name = {link["referentiel"]: link for link in answer.json()["links"]}
    prestations = by_name["prestations"]
    assert prestations["labelled"] is True
    assert prestations["choices"] == [
        {"value": {"prestation": "Delivery"}, "label": "Livraison", "hint": "Delivery"},
        {"value": {"prestation": "Dropoff"}, "label": "Dépôt", "hint": "Dropoff"},
        {"value": {"prestation": "Swap"}, "label": "Swap", "hint": ""},
    ]
    assert by_name["pays"]["labelled"] is False
    assert by_name["pays"]["choices"] == [
        {"value": {"pays": "FR"}, "label": "FR", "hint": "France"}
    ]
    assert by_name["sites"]["choices"] == [
        {
            "value": {"site_pays": "FR", "site": "LYON"},
            "label": "Site de Lyon",
            "hint": "FR+LYON",
        }
    ]


async def test_choisir_livraison_enregistre_la_cle(space: ApiSpace) -> None:
    """Critère 2 et interdit du ticket : c'est la clé qui est enregistrée ; le label
    n'est pas une valeur permise."""
    created = await space.client.post(
        _carto(space, "/objets"),
        json={
            "type": "application",
            "key": "APP-09",
            "name": "N",
            "properties": {"prestation": "Delivery"},
        },
    )
    assert created.status_code in (200, 201), created.text
    fiche = (await space.client.get(_carto(space, "/objets/application/APP-09"))).json()
    assert fiche["properties"]["prestation"] == "Delivery"
    by_label = await space.client.post(
        _carto(space, "/objets"),
        json={
            "type": "application",
            "key": "APP-10",
            "name": "N",
            "properties": {"prestation": "Livraison"},
        },
    )
    assert by_label.status_code == 400, by_label.text
    problems = by_label.json()["error_args"]["problems"]
    assert problems[0]["code"] == "property_referentiel_unknown"


async def test_colonnes_et_vignettes_recoivent_le_label(space: ApiSpace) -> None:
    """Critères 3 à 6 : par objet, le label des propriétés liées ; la valeur reste la
    clé (filtre et tri) ; sans label (pays) ou label vide (Swap), rien : la clé."""
    answer = await space.client.get(_carto(space, "/objets-colonnes"))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["values"]["application/APP-01"]["prestation"] == "Delivery"
    assert body["labels"] == {
        "application/APP-01": {
            "prestation": "Livraison",
            "site_pays": "Site de Lyon",
            "site": "Site de Lyon",
        }
    }


# --- Agent (MCP) ----------------------------------------------------------------------------

AGENT = "label-agent"


async def test_agent_label_refuse_message_clair(app: FastAPI, space: ApiSpace) -> None:
    """Critère 7, côté agent : le chemin désigne `x-label`, le message dit quoi corriger."""
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('lbl', $1, true) "
            "RETURNING id",
            ["write_documents"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="lbl", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    document = {
        "document_type": "referentiel_modele",
        "identity": {"referentiel": "prestations-bis"},
        "content": {**PRESTATIONS, "x-label": "fantome"},
    }
    result = await call_tool(
        app,
        AGENT,
        "write_documents",
        {"space": space.space_id, "message": "label", "documents": [document]},
    )
    assert result.is_error
    [error] = json.loads(result.content[0].text)["errors"]
    assert error["path"] == "$.documents[0].content.x-label"
    assert (error["code"], error["problem"]) == ("model_invalid", "label_property_unknown")
    assert "fantome" in error["message"] and "x-label" in error["message"]
    assert not error["message"].startswith("Valeur")
