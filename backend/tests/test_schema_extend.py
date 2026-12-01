"""Fichier d'extension générique `<schéma>.extend.yaml` pour tout schéma de l'application
(ticket docflow 675c2a5a, epic « Property grid - Socle ») : types de la cartographie
(fichier existant, inchangé) et modèles des référentiels (nouveau)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.categories import Category, TypeCategories
from ossie_studio.cartographie.model import CartoType
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import (
    model_path,
    model_settings_after,
    read_model_settings,
    values_path,
    write_model_settings,
)
from ossie_studio.referentiels.values import dump_values
from ossie_studio.schema_extend import (
    ExtendUnreadable,
    extend_path_of,
    followed,
    property_renames,
    property_settings,
    read_extend,
    schema_path,
    with_key,
    write_sections,
)
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

ICONS: dict[str, Any] = {
    "title": "Icônes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "svg": {"type": "string"}},
}
ICON_VALUES = [{"code": "app", "svg": "M4 4h16v16H4z"}]
ICONS_EXTEND = "referentiels/icones/modele.extend.yaml"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _icons(root: Path) -> Path:
    return _write(
        root,
        {
            model_path("icones"): dump_model(ICONS),
            values_path("icones"): dump_values(ICONS, ICON_VALUES),
        },
    )


def _save_settings(
    root: Path,
    before: dict[str, Any],
    after: dict[str, Any],
    sent: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Ce que fait l'enregistrement du modèle pour ses réglages (route `save_model`)."""
    write_model_settings(root, "icones", model_settings_after(root, "icones", before, after, sent))


# --- Le service commun --------------------------------------------------------------------


def test_chemin_a_cote_du_schema() -> None:
    assert schema_path("carto_type", "application") == "cartographie/types/application.schema.yaml"
    assert extend_path_of(schema_path("carto_type", "application")) == (
        "cartographie/types/application.extend.yaml"
    )
    assert extend_path_of(schema_path("referentiel", "icones")) == ICONS_EXTEND
    with pytest.raises(ValueError):
        extend_path_of("referentiels/icones/valeurs.json")


def test_absent_vide_cree_a_la_premiere_ecriture_puis_retire(tmp_path: Path) -> None:
    """Fichier absent : lu comme vide ; créé au premier réglage ; disparaît sans
    section."""
    schema = schema_path("referentiel", "icones")
    assert read_extend(tmp_path, schema) == {}
    write_sections(tmp_path, schema, {"proprietes": {"svg": {"controle": "icone"}}})
    assert (tmp_path / ICONS_EXTEND).read_text(encoding="utf-8") == (
        "proprietes:\n  svg:\n    controle: icone\n"
    )
    write_sections(tmp_path, schema, {"proprietes": None})
    assert not (tmp_path / ICONS_EXTEND).exists()
    _write(tmp_path, {ICONS_EXTEND: "- pas un dictionnaire\n"})
    with pytest.raises(ExtendUnreadable):
        read_extend(tmp_path, schema)
    with pytest.raises(ExtendUnreadable):
        property_settings({"proprietes": {"svg": "icone"}})


def test_renommage_retrait_et_cles_inconnues() -> None:
    """Les réglages suivent un renommage, disparaissent au retrait ; écrire une clé
    garde les autres (critère 4)."""
    settings = {"svg": {"controle": "icone", "futur": {"x": 1}}, "code": {"aide": "Clé"}}
    assert followed(settings, {"svg": "trace"}, ["trace"]) == {
        "trace": {"controle": "icone", "futur": {"x": 1}}
    }
    merged = with_key(settings, "categorie", {"code": "identite"})
    assert merged == {
        "code": {"aide": "Clé", "categorie": "identite"},
        "svg": {"controle": "icone", "futur": {"x": 1}},
    }
    assert with_key({"code": {"categorie": "x"}}, "categorie", {}) == {}
    before = {"code": {"type": "string"}, "svg": {"type": "string"}}
    assert property_renames(before, {"code": {"type": "string"}, "trace": {"type": "string"}}) == {
        "svg": "trace"
    }
    assert property_renames(before, {"code": {"type": "string"}, "trace": {"type": "number"}}) == {}


# --- Modèle d'un référentiel ---------------------------------------------------------------


def test_referentiel_reglage_cree_le_fichier_sans_toucher_au_schema(tmp_path: Path) -> None:
    """Critère 1 : un réglage sur `svg` crée `modele.extend.yaml`, le schéma ne change
    pas ; un réglage d'une propriété absente du modèle est ignoré."""
    root = _icons(tmp_path)
    before = (root / model_path("icones")).read_bytes()
    assert read_model_settings(root, "icones") == {}
    _save_settings(root, ICONS, ICONS, {"svg": {"controle": "icone"}, "absente": {"aide": "x"}})
    assert (root / model_path("icones")).read_bytes() == before
    assert read_model_settings(root, "icones") == {"svg": {"controle": "icone"}}
    assert (root / ICONS_EXTEND).is_file()


def test_referentiel_renommage_et_retrait(tmp_path: Path) -> None:
    """Critère 2 : renommer `svg` dans le modèle : le réglage suit ; le retirer : il
    disparaît (et le fichier avec lui)."""
    root = _icons(tmp_path)
    _save_settings(root, ICONS, ICONS, {"svg": {"controle": "icone", "inconnue": 3}})
    renamed = {**ICONS, "properties": {"code": {"type": "string"}, "trace": {"type": "string"}}}
    _save_settings(root, ICONS, renamed)
    assert read_model_settings(root, "icones") == {"trace": {"controle": "icone", "inconnue": 3}}
    removed = {**ICONS, "properties": {"code": {"type": "string"}}}
    _save_settings(root, renamed, removed)
    assert read_model_settings(root, "icones") == {}
    assert not (root / ICONS_EXTEND).exists()


def test_referentiel_fichier_illisible(tmp_path: Path) -> None:
    root = _write(_icons(tmp_path), {ICONS_EXTEND: "proprietes: [svg]\n"})
    with pytest.raises(ReferentielError) as exc:
        read_model_settings(root, "icones")
    assert exc.value.code == "extend_unreadable"


# --- Type de la cartographie : fichier existant inchangé ----------------------------------

APP_TYPE = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  criticite:\n    type: string\n  cout:\n    type: integer\n"
)
APP_EXTEND = (
    "categories:\n"
    "- slug: classification\n"
    "  libelle: Classification\n"
    "proprietes:\n"
    "  criticite:\n"
    "    categorie: classification\n"
    "    controle: jauge  # réglage d'un autre epic\n"
    "  cout:\n"
    "    unite: EUR\n"
    "masquees:\n"
    "- cout\n"
)
TYPE_FILE = "cartographie/types/application.schema.yaml"
EXTEND_FILE = "cartographie/types/application.extend.yaml"


def test_type_relu_et_reecrit_a_l_identique(tmp_path: Path) -> None:
    """Critère 3 : sections actuelles intactes, octets identiques, clés inconnues de
    `proprietes` gardées (critère 4)."""
    root = _write(tmp_path, {TYPE_FILE: APP_TYPE, EXTEND_FILE: APP_EXTEND})
    space = read_cartographie(root)
    assert space.categories["application"].assigned == {"criticite": "classification"}
    assert space.hidden["application"] == ["cout"]
    save_type(root, space.types["application"], create=False)
    assert (root / EXTEND_FILE).read_text(encoding="utf-8") == APP_EXTEND


def test_type_categorie_ecrite_sans_effacer_les_autres_reglages(tmp_path: Path) -> None:
    """Changer les catégories n'écrit que la clé `categorie` ; renommer une propriété
    déplace tous ses réglages ; la retirer les efface."""
    root = _write(tmp_path, {TYPE_FILE: APP_TYPE, EXTEND_FILE: APP_EXTEND})
    ctype = read_cartographie(root).types["application"]
    cats = TypeCategories(
        [Category("classification", "Classification")],
        {"criticite": "classification", "cout": "classification"},
    )
    save_type(root, ctype, create=False, categories=cats)
    settings = property_settings(read_extend(root, schema_path("carto_type", "application")))
    assert settings == {
        "criticite": {"categorie": "classification", "controle": "jauge"},
        "cout": {"unite": "EUR", "categorie": "classification"},
    }
    renamed = CartoType(
        "application",
        ctype.title,
        ctype.archimate,
        {"niveau": ctype.properties["criticite"], "cout": ctype.properties["cout"]},
    )
    save_type(root, renamed, create=False)
    settings = property_settings(read_extend(root, schema_path("carto_type", "application")))
    assert settings["niveau"] == {"categorie": "classification", "controle": "jauge"}
    assert "criticite" not in settings
    alone = CartoType(
        "application", ctype.title, ctype.archimate, {"cout": ctype.properties["cout"]}
    )
    save_type(root, alone, create=False)
    settings = property_settings(read_extend(root, schema_path("carto_type", "application")))
    assert set(settings) == {"cout"}


# --- Par l'API des référentiels ------------------------------------------------------------


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            model_path("icones"): dump_model(ICONS),
            values_path("icones"): dump_values(ICONS, ICON_VALUES),
        },
    )
    return space


async def test_par_l_api_du_referentiel(api_space: ApiSpace) -> None:
    """Les réglages arrivent avec le référentiel, s'enregistrent avec le modèle et
    suivent un renommage quand l'écran ne les envoie pas."""
    base = f"{api_space.base}/referentiels/icones"
    detail = (await api_space.client.get(base)).json()
    assert detail["proprietes"] == {}
    saved = await api_space.client.put(
        f"{base}/modele", json={"model": ICONS, "proprietes": {"svg": {"controle": "icone"}}}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["proprietes"] == {"svg": {"controle": "icone"}}
    assert (await api_space.client.get(base)).json()["proprietes"] == {"svg": {"controle": "icone"}}
    renamed = {**ICONS, "properties": {"code": {"type": "string"}, "trace": {"type": "string"}}}
    moved = await api_space.client.put(f"{base}/modele", json={"model": renamed})
    assert moved.status_code == 200, moved.text
    assert moved.json()["proprietes"] == {"trace": {"controle": "icone"}}
