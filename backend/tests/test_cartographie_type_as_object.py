"""Type de relation « vu comme un objet », `x-as-object` (ticket 09a64d56).

Gael, 16/12/2026 : « dans la fenêtre de recherche je voudrais que les flux soient vus comme des
objets ». Le réglage est un booléen du schéma du type ; absent quand il n'est pas coché, pour
qu'un type garde ses octets. Seuls les types de relation en portent un ; une valeur écrite à
la main qui ne va pas est signalée et ignorée, sans bloquer la lecture de l'espace.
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
    seen_as_object,
    type_path,
)
from ossie_studio.cartographie.space import read_cartographie, save_type
from tests.space_fixture import ApiSpace, make_api_space

FLUX = CartoType("flux", "Flux", "Flow", trigram="FLX")
APP = CartoType("application", "Application", "ApplicationComponent", trigram="APP")


def _codes(problems: list[Any]) -> list[tuple[str, str, str]]:
    return [(p.code, p.field, p.detail) for p in problems]


def test_ecrit_quand_coche_et_absent_sinon() -> None:
    """Critère 1 : coché, la clé est écrite et relue ; décoché, pas de clé (le fichier d'un
    type existant reste identique à l'octet près)."""
    assert "x-as-object" not in dump_type(FLUX)
    assert "x-as-object" not in dump_type(replace(FLUX, as_object=False))
    text = dump_type(replace(FLUX, as_object=True))
    assert text == "title: Flux\nx-archimate: Flow\nx-trigram: FLX\nx-as-object: true\ntype: object\n"
    assert parse_type("flux", text).as_object is True
    assert parse_type("flux", dump_type(FLUX)).as_object is None


def test_vu_comme_un_objet_seulement_pour_une_relation_cochee() -> None:
    flow, component = catalog().get("Flow"), catalog().get("ApplicationComponent")
    assert seen_as_object(replace(FLUX, as_object=True), flow)
    assert not seen_as_object(FLUX, flow)
    assert not seen_as_object(replace(FLUX, as_object=False), flow)
    assert not seen_as_object(replace(APP, as_object=True), component)
    assert check_type(replace(FLUX, as_object=True), catalog()) == []


def test_type_d_element_ou_valeur_non_booleenne_signale_et_ignore() -> None:
    """Critère 2 : la clé sur un type d'élément, ou une valeur qui n'est pas un booléen, est un
    problème du type et n'est pas prise en compte."""
    assert _codes(check_type(replace(APP, as_object=True), catalog())) == [
        ("type_as_object_not_relation", "x-as-object", "ApplicationComponent")
    ]
    for value in ("oui", 1):
        ctype = replace(FLUX, as_object=value)
        assert _codes(check_type(ctype, catalog())) == [
            ("type_as_object_invalid", "x-as-object", str(value))
        ]
        assert not seen_as_object(ctype, catalog().get("Flow"))


def test_ecrit_a_la_main_ne_bloque_pas_la_lecture(tmp_path: Path) -> None:
    for slug, base, value in (("flux", "Flow", "oui"), ("application", "ApplicationComponent", "true")):
        file = tmp_path / type_path(slug)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(
            f"title: T\nx-archimate: {base}\nx-as-object: {value}\ntype: object\n", encoding="utf-8"
        )
    space = read_cartographie(tmp_path)
    assert set(space.types) == {"flux", "application"}
    found = [(p.path, p.code) for p in space.problems if p.code.startswith("type_as_object")]
    assert found == [
        (type_path("application"), "type_as_object_not_relation"),
        (type_path("flux"), "type_as_object_invalid"),
    ]


def test_garde_par_les_autres_ecritures_et_refus_d_une_valeur_invalide(tmp_path: Path) -> None:
    save_type(tmp_path, replace(FLUX, as_object=True), create=True)
    saved = read_cartographie(tmp_path).types["flux"]
    save_type(tmp_path, replace(saved, properties={"debit": {"type": "string"}}), create=False)
    assert read_cartographie(tmp_path).types["flux"].as_object is True
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, replace(saved, as_object="oui"), create=False)
    assert _codes(refused.value.problems) == [("type_as_object_invalid", "x-as-object", "oui")]
    assert read_cartographie(tmp_path).types["flux"].as_object is True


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
    assert created.json()["type"]["as_object"] is False


async def test_api_cocher_relire_lister_et_decocher(space: ApiSpace) -> None:
    """Critères 1 et 5 : la fiche et la liste rendent l'option ; décocher retire la clé."""
    await _create(space, "Flux", "flux", "Flow", "FLX")
    await _create(space, "Application", "application", "ApplicationComponent", "APP")
    detail = (await space.client.get(_url(space, "/types/flux"))).json()
    assert detail["as_object"] is False
    checked = {**detail["document"], "x-as-object": True}
    saved = await space.client.put(_url(space, "/types/flux"), json={"schema": checked})
    assert saved.status_code == 200, saved.text
    assert saved.json()["as_object"] is True
    assert "x-as-object: true\n" in saved.json()["yaml"]
    assert (await space.client.get(_url(space, "/types/flux"))).json()["as_object"] is True
    listing = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert {t["slug"]: t["as_object"] for t in listing} == {"application": False, "flux": True}

    bad = {**detail["document"], "x-as-object": "oui"}
    refused = await space.client.put(_url(space, "/types/flux"), json={"schema": bad})
    assert refused.status_code == 400, refused.text
    [problem] = refused.json()["error_args"]["problems"]
    assert (problem["code"], problem["field"]) == ("type_as_object_invalid", "x-as-object")

    cleared = {k: v for k, v in checked.items() if k != "x-as-object"}
    removed = await space.client.put(_url(space, "/types/flux"), json={"schema": cleared})
    assert removed.status_code == 200, removed.text
    assert removed.json()["as_object"] is False
    assert removed.json()["yaml"] == detail["yaml"]
    listing = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert {t["slug"]: t["as_object"] for t in listing} == {"application": False, "flux": False}


async def test_api_type_d_element_refuse(space: ApiSpace) -> None:
    await _create(space, "Application", "application", "ApplicationComponent", "APP")
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    checked = {**detail["document"], "x-as-object": True}
    refused = await space.client.put(_url(space, "/types/application"), json={"schema": checked})
    assert refused.status_code == 400, refused.text
    [problem] = refused.json()["error_args"]["problems"]
    assert problem["code"] == "type_as_object_not_relation"
