"""Style du trait d'un type de relation, `x-style` (ticket 19e6b7fe, epic « Style des
relations par type »).

Gael, 15/12/2026 : « je voudrais avoir le choix de la mise en forme ». Le réglage est une
clé du schéma du type (motif, couleur, épaisseur, sous la forme du `RelationStyle`
d'urban-archimate) ; absente sans réglage, pour qu'un type garde ses octets. Seuls les
types de relation en portent un ; une valeur écrite à la main qui ne va pas est signalée
et ignorée champ par champ, sans bloquer la lecture de l'espace.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoType,
    check_type,
    dump_type,
    parse_type,
    relation_style,
    type_path,
)
from ossie_studio.cartographie.space import read_cartographie, save_type
from tests.space_fixture import ApiSpace, make_api_space

FLUX = CartoType("flux", "Flux", "Flow", trigram="FLX")
APP = CartoType("application", "Application", "ApplicationComponent", trigram="APP")
STYLE = {"motif": "plein", "couleur": "#c0392b", "epaisseur": 2}


def _write(root: Path, rel: str, text: str) -> None:
    file = root / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def _codes(problems: list[Any]) -> list[tuple[str, str, str]]:
    return [(p.code, p.field, p.detail) for p in problems]


# --- Format du fichier -------------------------------------------------------------------


def test_ecrit_apres_les_autres_cles_x_et_absent_sans_reglage() -> None:
    """Critère 1 : les trois valeurs sont écrites et relues ; sans réglage, pas de clé (le
    fichier d'un type existant reste identique à l'octet près)."""
    assert "x-style" not in dump_type(FLUX)
    assert "x-style" not in dump_type(replace(FLUX, style={}))
    text = dump_type(replace(FLUX, style=STYLE))
    assert text == (
        "title: Flux\nx-archimate: Flow\nx-trigram: FLX\n"
        "x-style:\n  motif: plein\n  couleur: '#c0392b'\n  epaisseur: 2\ntype: object\n"
    )
    assert parse_type("flux", text).style == STYLE
    assert parse_type("flux", dump_type(FLUX)).style is None


def test_style_valide_rendu_tel_quel() -> None:
    base = catalog().get("Flow")
    assert relation_style(replace(FLUX, style=STYLE), base) == STYLE
    assert relation_style(replace(FLUX, style={"motif": "tirets"}), base) == {"motif": "tirets"}
    assert relation_style(FLUX, base) is None
    assert check_type(replace(FLUX, style=STYLE), catalog()) == []


@pytest.mark.parametrize(
    ("style", "problems", "kept"),
    [
        (
            {"motif": "vague", "couleur": "#00ff00"},
            [("type_style_invalid", "x-style/motif", "vague")],
            {"couleur": "#00ff00"},
        ),
        (
            {"motif": "plein", "couleur": "red", "epaisseur": 7},
            [
                ("type_style_invalid", "x-style/couleur", "red"),
                ("type_style_invalid", "x-style/epaisseur", "7"),
            ],
            {"motif": "plein"},
        ),
        (
            {"epaisseur": 0, "couleur": "#12345"},
            [
                ("type_style_invalid", "x-style/epaisseur", "0"),
                ("type_style_invalid", "x-style/couleur", "#12345"),
            ],
            None,
        ),
        ({"epaisseur": True}, [("type_style_invalid", "x-style/epaisseur", "True")], None),
        (
            {"epaisseur": 6, "fleche": "pleine"},
            [("type_style_invalid", "x-style/fleche", "pleine")],
            {"epaisseur": 6},
        ),
        ("plein", [("type_style_invalid", "x-style", "plein")], None),
    ],
)
def test_valeurs_invalides_signalees_et_ignorees_champ_par_champ(
    style: Any, problems: list[tuple[str, str, str]], kept: dict[str, Any] | None
) -> None:
    """Critère 4 : motif inconnu, couleur qui n'est pas `#rrggbb`, épaisseur hors de 1 à 6 ;
    chaque champ invalide est signalé et seul lui est ignoré."""
    ctype = replace(FLUX, style=style)
    assert _codes(check_type(ctype, catalog())) == problems
    assert relation_style(ctype, catalog().get("Flow")) == kept


def test_type_d_element_signale_et_rien_transmis() -> None:
    """Critère 3 : un `x-style` écrit sur un type d'élément est un problème du type, et n'est
    pas transmis."""
    ctype = replace(APP, style=STYLE)
    assert _codes(check_type(ctype, catalog())) == [
        ("type_style_not_relation", "x-style", "ApplicationComponent")
    ]
    assert relation_style(ctype, catalog().get("ApplicationComponent")) is None


def test_ecrit_a_la_main_ne_bloque_pas_la_lecture(tmp_path: Path) -> None:
    """Critères 3 et 4 : l'espace s'ouvre, les problèmes sont listés sur le type."""
    _write(
        tmp_path,
        type_path("flux"),
        "title: Flux\nx-archimate: Flow\nx-style:\n  motif: vague\n  epaisseur: 3\ntype: object\n",
    )
    _write(
        tmp_path,
        type_path("application"),
        "title: Application\nx-archimate: ApplicationComponent\nx-style:\n  motif: plein\n"
        "type: object\n",
    )
    space = read_cartographie(tmp_path)
    assert set(space.types) == {"flux", "application"}
    found = [(p.path, p.code, p.field) for p in space.problems if p.code.startswith("type_style")]
    assert found == [
        (type_path("application"), "type_style_not_relation", "x-style"),
        (type_path("flux"), "type_style_invalid", "x-style/motif"),
    ]
    assert relation_style(space.types["flux"], catalog().get("Flow")) == {"epaisseur": 3}


# --- Écriture (écran, agent, autres écrivains : `save_type`) ----------------------------


def test_garde_par_les_autres_ecritures_et_refus_d_une_valeur_invalide(tmp_path: Path) -> None:
    save_type(tmp_path, replace(FLUX, style=STYLE), create=True)
    saved = read_cartographie(tmp_path).types["flux"]
    # Une autre écriture (propriété ajoutée, import) part du type lu : le style reste.
    save_type(tmp_path, replace(saved, properties={"debit": {"type": "string"}}), create=False)
    assert read_cartographie(tmp_path).types["flux"].style == STYLE
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, replace(saved, style={"epaisseur": 9}), create=False)
    assert _codes(refused.value.problems) == [("type_style_invalid", "x-style/epaisseur", "9")]
    assert read_cartographie(tmp_path).types["flux"].style == STYLE


# --- API ---------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _create(space: ApiSpace, label: str, slug: str, archimate: str, trigram: str) -> None:
    created = await space.client.post(
        _url(space, "/types"),
        json={"label": label, "slug": slug, "archimate": archimate, "trigram": trigram},
    )
    assert created.status_code == 201, created.text
    assert created.json()["type"]["style"] is None


async def test_api_regler_relire_lister_et_retirer(space: ApiSpace) -> None:
    """Critères 1, 2 et 5 : l'écran envoie le document ; la fiche et la liste rendent le
    style ; revenir à la notation retire la clé du fichier."""
    await _create(space, "Flux", "flux", "Flow", "FLX")
    await _create(space, "Application", "application", "ApplicationComponent", "APP")
    detail = (await space.client.get(_url(space, "/types/flux"))).json()
    assert detail["style"] is None
    styled = {**detail["document"], "x-style": STYLE}
    saved = await space.client.put(_url(space, "/types/flux"), json={"schema": styled})
    assert saved.status_code == 200, saved.text
    assert saved.json()["style"] == STYLE
    assert saved.json()["document"]["x-style"] == STYLE
    written = "x-style:\n  motif: plein\n  couleur: '#c0392b'\n  epaisseur: 2\n"
    assert written in saved.json()["yaml"]
    reread = (await space.client.get(_url(space, "/types/flux"))).json()
    assert reread["style"] == STYLE
    listing = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert {t["slug"]: t["style"] for t in listing} == {"application": None, "flux": STYLE}

    # Une valeur invalide envoyée est refusée sur son champ, rien n'est écrit.
    bad = {**detail["document"], "x-style": {"motif": "vague"}}
    refused = await space.client.put(_url(space, "/types/flux"), json={"schema": bad})
    assert refused.status_code == 400, refused.text
    [problem] = refused.json()["error_args"]["problems"]
    assert (problem["code"], problem["field"]) == ("type_style_invalid", "x-style/motif")

    # Retour à la notation : le document n'a plus la clé, le fichier non plus.
    cleared = {k: v for k, v in styled.items() if k != "x-style"}
    removed = await space.client.put(_url(space, "/types/flux"), json={"schema": cleared})
    assert removed.status_code == 200, removed.text
    assert removed.json()["style"] is None
    assert "x-style" not in removed.json()["yaml"]
    assert removed.json()["yaml"] == detail["yaml"]
    listing = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert {t["slug"]: t["style"] for t in listing} == {"application": None, "flux": None}


async def test_api_type_d_element_refuse(space: ApiSpace) -> None:
    """Critère 3, par l'API : un style envoyé sur un type d'élément est refusé."""
    await _create(space, "Application", "application", "ApplicationComponent", "APP")
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    styled = {**detail["document"], "x-style": STYLE}
    refused = await space.client.put(_url(space, "/types/application"), json={"schema": styled})
    assert refused.status_code == 400, refused.text
    [problem] = refused.json()["error_args"]["problems"]
    assert problem["code"] == "type_style_not_relation"
