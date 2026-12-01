"""Contrôle « Jauge à traits » d'une propriété (ticket docflow 2cdb871a, epic « Property
grid - Jauge à traits ») : échelle dans le schéma (`minimum` / `maximum`), contrôle et
coloration dans le fichier d'extension (`proprietes.<propriété>.controle`), mêmes règles
pour un type de la cartographie et pour le modèle d'un référentiel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.errors import ApiError
from ossie_studio.property_controls import (
    check_controls,
    check_units,
    with_renamed_templates,
    without_unfit_controls,
    without_unfit_units,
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
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

GAUGE = {"controle": {"type": "jauge", "coloration": "risque"}}

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  criticite:\n    type: integer\n    minimum: 1\n    maximum: 5\n"
    "  code:\n    type: string\n"
)
FILES = {
    type_path("app"): APP,
    "cartographie/objets/app/a1.yaml": (
        "cle: A1\ntype: app\nnom: Boutique\nproprietes:\n  criticite: 4\n"
    ),
}
EXTEND = "cartographie/types/app.extend.yaml"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def _code(schema: dict[str, Any], control: dict[str, Any]) -> str:
    with pytest.raises(ApiError) as exc:
        check_controls({"p": schema}, {"p": {"controle": control}})
    return exc.value.code


def test_regles_de_la_jauge() -> None:
    """Refus nommés : type, échelle absente, ordre, plus de 10 traits, coloration."""
    integer = {"type": "integer", "minimum": 1, "maximum": 5}
    check_controls({"p": integer}, {"p": GAUGE})
    check_controls({"p": integer}, {"p": {"controle": {"type": "jauge"}}})  # défaut : risque
    gauge = GAUGE["controle"]
    assert _code({"type": "string"}, gauge) == "property_gauge_type"
    assert _code({"type": "integer", "minimum": 1}, gauge) == "property_gauge_bounds"
    assert _code({"type": "integer", "minimum": 5, "maximum": 5}, gauge) == "property_gauge_order"
    assert _code({"type": "integer", "minimum": 0, "maximum": 12}, gauge) == "property_gauge_steps"
    check_controls({"p": {"type": "integer", "minimum": 0, "maximum": 9}}, {"p": GAUGE})
    bad = {"type": "jauge", "coloration": "arc-en-ciel"}
    assert _code(integer, bad) == "property_gauge_coloration"
    # Un contrôle inconnu (version à venir) est gardé tel quel, pas refusé.
    check_controls({"p": integer}, {"p": {"controle": {"type": "radar"}}})


def test_lien_url() -> None:
    """Ticket 06e46d8b : lien sur un texte, nouvel onglet (défaut) ou le même."""
    text = {"type": "string"}
    check_controls({"p": text}, {"p": {"controle": {"type": "url"}}})
    check_controls({"p": text}, {"p": {"controle": {"type": "url", "onglet": "meme"}}})
    assert _code({"type": "integer"}, {"type": "url"}) == "property_link_type"
    assert _code(text, {"type": "url", "onglet": "fenetre"}) == "property_link_tab"
    # Un texte devenu entier perd son lien.
    entry = {"p": {"controle": {"type": "url"}}}
    assert without_unfit_controls(entry, {"p": text}, {"p": {"type": "integer"}}) == {}


def test_email() -> None:
    """Ticket 39c5e8f0 : e-mail sur un texte seulement."""
    check_controls({"p": {"type": "string"}}, {"p": {"controle": {"type": "email"}}})
    assert _code({"type": "integer"}, {"type": "email"}) == "property_link_type"


TEMPLATE = "https://outil.exemple/{$.espace}/browse/{$.ticket}"


def test_lien_par_gabarit() -> None:
    """Ticket 04b3b489 : propriété scalaire, gabarit http(s), emplacements connus."""
    props = {
        "ticket": {"type": "string"},
        "espace": {"type": "string"},
        "contact": {"type": "object", "properties": {"equipe": {"type": "string"}}},
    }
    ok = {"type": "url_gabarit", "gabarit": TEMPLATE}
    check_controls(props, {"ticket": {"controle": ok}})
    nested = {"type": "url_gabarit", "gabarit": "https://x/{$.contact.equipe}"}
    check_controls(props, {"ticket": {"controle": nested}})
    key = {"type": "url_gabarit", "gabarit": "https://x/{$.cle}"}
    check_controls(props, {"ticket": {"controle": key}}, roots=("cle",))

    def code(control: dict[str, Any]) -> str:
        with pytest.raises(ApiError) as exc:
            check_controls(props, {"ticket": {"controle": control}})
        return exc.value.code

    assert code({**ok, "gabarit": " "}) == "property_link_template_empty"
    assert code({**ok, "gabarit": "ftp://x/{$.ticket}"}) == "property_link_template_scheme"
    assert code({**ok, "gabarit": "https://x/{$.ticket"}) == "property_link_template_syntax"
    assert code({**ok, "gabarit": "https://x/{$.9a}"}) == "property_link_template_syntax"
    assert code({**ok, "gabarit": "https://x/{$.inconnu}"}) == "property_link_template_path"
    assert code({**ok, "gabarit": "https://x/{$.contact.nom}"}) == "property_link_template_path"
    with pytest.raises(ApiError) as exc:
        check_controls({"p": {"type": "boolean"}}, {"p": {"controle": ok}})
    assert exc.value.code == "property_link_template_type"


def test_gabarit_suit_le_renommage_et_bloque_le_retrait() -> None:
    settings = {"ticket": {"controle": {"type": "url_gabarit", "gabarit": TEMPLATE}}}
    moved = with_renamed_templates(settings, {"espace": "projet"})
    assert moved["ticket"]["controle"]["gabarit"] == (
        "https://outil.exemple/{$.projet}/browse/{$.ticket}"
    )
    before = {"ticket": {"type": "string"}, "espace": {"type": "string"}}
    after = {"ticket": {"type": "string"}}
    with pytest.raises(ApiError) as exc:
        check_controls(after, settings, before, settings)
    assert exc.value.code == "property_link_template_removed"
    assert exc.value.args_dict == {"property": "espace", "template_property": "ticket"}


def test_seul_ce_que_l_enregistrement_change_est_verifie() -> None:
    broken = {"p": {"type": "integer", "minimum": 1}}
    settings = {"p": GAUGE}
    # Déjà là, à l'identique : pas revérifié ; schéma changé : revérifié.
    check_controls(broken, settings, broken, settings)
    with pytest.raises(ApiError):
        check_controls(broken, settings, {"p": {"type": "integer"}}, settings)


def test_changement_de_type_retire_la_jauge() -> None:
    before = {"p": {"type": "integer", "minimum": 1, "maximum": 5}}
    after = {"p": {"type": "string"}}
    entry = {"p": {**GAUGE, "categorie": "risques"}}
    assert without_unfit_controls(entry, before, after) == {"p": {"categorie": "risques"}}
    # Le type n'a pas changé : la jauge reste (et sa vérification la refusera).
    assert without_unfit_controls(entry, after, after) == entry


# --- Type de la cartographie ---------------------------------------------------------------


def test_type_jauge_enregistree_puis_automatique(root: Path) -> None:
    """Critères 1 et 5 : le contrôle va dans le fichier d'extension, l'échelle reste
    dans le schéma ; repasser en automatique retire l'entrée, pas l'échelle."""
    save_type(root, parse_type("app", APP), create=False, settings={"criticite": GAUGE})
    space = read_cartographie(root)
    assert space.settings["app"] == {"criticite": GAUGE}
    assert (root / EXTEND).read_text(encoding="utf-8") == (
        "proprietes:\n  criticite:\n    controle:\n      type: jauge\n      coloration: risque\n"
    )
    save_type(root, parse_type("app", APP), create=False, settings={})
    assert "app" not in read_cartographie(root).settings
    assert not (root / EXTEND).exists()
    assert "maximum: 5" in (root / type_path("app")).read_text(encoding="utf-8")


def test_type_refus_avant_toute_ecriture(root: Path) -> None:
    """Critère 4 : une échelle de 13 traits est refusée, rien n'est écrit."""
    wide = APP.replace("minimum: 1", "minimum: 0").replace("maximum: 5", "maximum: 12")
    with pytest.raises(ApiError) as exc:
        save_type(root, parse_type("app", wide), create=False, settings={"criticite": GAUGE})
    assert exc.value.code == "property_gauge_steps"
    assert (root / type_path("app")).read_text(encoding="utf-8") == APP
    assert not (root / EXTEND).exists()
    with pytest.raises(ApiError) as exc:
        save_type(root, parse_type("app", APP), create=False, settings={"code": GAUGE})
    assert exc.value.code == "property_gauge_type"


def test_type_renommage_et_changement_de_type(root: Path) -> None:
    save_type(root, parse_type("app", APP), create=False, settings={"criticite": GAUGE})
    renamed = APP.replace("criticite", "niveau")
    save_type(root, parse_type("app", renamed), create=False)
    assert read_cartographie(root).settings["app"] == {"niveau": GAUGE}
    # L'entier devient texte (et l'objet n'a plus la valeur) : la jauge part avec.
    scale = "    type: integer\n    minimum: 1\n    maximum: 5\n"
    text = renamed.replace(scale, "    type: string\n")
    (root / "cartographie/objets/app/a1.yaml").write_text(
        "cle: A1\ntype: app\nnom: Boutique\n", encoding="utf-8"
    )
    save_type(root, parse_type("app", text), create=False)
    assert "app" not in read_cartographie(root).settings


def test_type_resserrer_l_echelle_avec_un_objet_hors_echelle(root: Path) -> None:
    """La règle actuelle d'un changement de schéma qui invalide des objets s'applique."""
    narrow = APP.replace("maximum: 5", "maximum: 3")
    with pytest.raises(CartographieError) as exc:
        save_type(root, parse_type("app", narrow), create=False, settings={"criticite": GAUGE})
    assert exc.value.code == "type_objects_invalid"


# --- Modèle d'un référentiel ---------------------------------------------------------------

NOTES: dict[str, Any] = {
    "title": "Notes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {
        "code": {"type": "string"},
        "note": {"type": "integer", "minimum": 1, "maximum": 5},
    },
}
NOTE_VALUES = [{"code": "a", "note": 4}]
REF_FILES = {
    model_path("notes"): dump_model(NOTES),
    values_path("notes"): dump_values(NOTES, NOTE_VALUES),
}


def test_referentiel_meme_regle(tmp_path: Path) -> None:
    """Critère 2 : même réglage sur une propriété entière d'un modèle de référentiel."""
    for path, text in REF_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    settings = model_settings_after(tmp_path, "notes", NOTES, NOTES, {"note": GAUGE})
    write_model_settings(tmp_path, "notes", settings)
    assert read_model_settings(tmp_path, "notes") == {"note": GAUGE}
    with pytest.raises(ApiError) as exc:
        model_settings_after(tmp_path, "notes", NOTES, NOTES, {"code": GAUGE})
    assert exc.value.code == "property_gauge_type"


# --- Par l'API ----------------------------------------------------------------------------


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {**FILES, **REF_FILES})
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    base = f"{api_space.base}/cartographie"
    detail = (await api_space.client.get(f"{base}/types/app")).json()
    assert detail["proprietes"] == {}
    saved = await api_space.client.put(
        f"{base}/types/app",
        json={"schema": detail["document"], "proprietes": {"criticite": GAUGE}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["proprietes"] == {"criticite": GAUGE}
    assert (await api_space.client.get(f"{base}/types/app")).json()["proprietes"] == {
        "criticite": GAUGE
    }
    # La fiche d'un objet rend les réglages de son type (ticket 3d47f578).
    obj = (await api_space.client.get(f"{base}/objets/app/A1")).json()
    assert obj["proprietes"] == {"criticite": GAUGE}
    refused = await api_space.client.put(
        f"{base}/types/app", json={"schema": detail["document"], "proprietes": {"code": GAUGE}}
    )
    assert refused.status_code == 400
    assert refused.json() == {
        "error": "property_gauge_type",
        "error_args": {"property": "code", "type": "string"},
    }

    refs = f"{api_space.base}/referentiels"
    model = await api_space.client.put(
        f"{refs}/notes/modele", json={"model": NOTES, "proprietes": {"note": GAUGE}}
    )
    assert model.status_code == 200, model.text
    assert model.json()["proprietes"] == {"note": GAUGE}
    wide = {**NOTES, "properties": {**NOTES["properties"], "note": {"type": "integer"}}}
    refused = await api_space.client.put(f"{refs}/notes/modele", json={"model": wide})
    assert refused.status_code == 400
    assert refused.json()["error"] == "property_gauge_bounds"


TICKETS = (
    "title: Ticket\nx-archimate: WorkPackage\ntype: object\n"
    "properties:\n  ticket:\n    type: string\n  espace:\n    type: string\n"
)


def test_gabarit_dans_un_type_de_carto(tmp_path: Path) -> None:
    """Critères 4 et 5 (ticket 04b3b489) : un gabarit `ftp://` est refusé ; renommer
    `espace` en `projet` réécrit le gabarit ; retirer une propriété employée est refusé."""
    (tmp_path / type_path("tickets")).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / type_path("tickets")).write_text(TICKETS, encoding="utf-8")
    link = {"ticket": {"controle": {"type": "url_gabarit", "gabarit": TEMPLATE}}}
    with pytest.raises(ApiError) as exc:
        bad = {"ticket": {"controle": {"type": "url_gabarit", "gabarit": "ftp://x/{$.ticket}"}}}
        save_type(tmp_path, parse_type("tickets", TICKETS), create=False, settings=bad)
    assert exc.value.code == "property_link_template_scheme"
    save_type(tmp_path, parse_type("tickets", TICKETS), create=False, settings=link)
    renamed = TICKETS.replace("espace", "projet")
    save_type(tmp_path, parse_type("tickets", renamed), create=False)
    gabarit = read_cartographie(tmp_path).settings["tickets"]["ticket"]["controle"]["gabarit"]
    assert gabarit == "https://outil.exemple/{$.projet}/browse/{$.ticket}"
    without = renamed.replace("  projet:\n    type: string\n", "")
    with pytest.raises(ApiError) as exc:
        save_type(tmp_path, parse_type("tickets", without), create=False)
    assert exc.value.code == "property_link_template_removed"


def test_unite() -> None:
    """Ticket 8c442f92 : unité d'une propriété numérique, 12 caractères au plus."""
    integer = {"p": {"type": "integer"}}
    check_units(integer, {"p": {"unite": {"texte": "j"}}})
    check_units({"p": {"type": "number"}}, {"p": {"unite": {"texte": "$", "position": "avant"}}})

    def code(props: dict[str, Any], unit: dict[str, Any]) -> str:
        with pytest.raises(ApiError) as exc:
            check_units(props, {"p": {"unite": unit}})
        return exc.value.code

    assert code(integer, {"texte": "x" * 13}) == "property_unit_text"
    assert code(integer, {"texte": " "}) == "property_unit_text"
    assert code(integer, {"texte": "j", "position": "dessous"}) == "property_unit_position"
    assert code({"p": {"type": "string"}}, {"texte": "j"}) == "property_unit_type"
    entry = {"p": {"unite": {"texte": "j"}, "categorie": "c"}}
    after = without_unfit_units(entry, integer, {"p": {"type": "string"}})
    assert after == {"p": {"categorie": "c"}}


def test_date_relative() -> None:
    """Ticket e16e6698 : date relative sur un texte au format date ou date-time."""
    relative = {"controle": {"type": "date_relative"}}
    check_controls({"p": {"type": "string", "format": "date"}}, {"p": relative})
    check_controls({"p": {"type": "string", "format": "date-time"}}, {"p": relative})
    with pytest.raises(ApiError) as exc:
        check_controls({"p": {"type": "string"}}, {"p": relative})
    assert exc.value.code == "property_relative_date_format"
