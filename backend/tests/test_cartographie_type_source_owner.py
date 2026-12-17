"""Type « associable aux sources », `x-source-owner` (ticket de0043eb, epic 672f74a7).

Gael, 17/12/2026 : « c est dans la fiche du type que l'on coche que ce type peut être dans la
liste des types associables aux sources. par contre c est forcement un objet de la catégorie
composant ou service applicatif ». Booléen du schéma du type, absent quand il n'est pas coché ;
posé ailleurs ou mal formé, il est signalé et ignoré, sans bloquer la lecture de l'espace.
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
    is_source_owner,
    parse_type,
    type_path,
)
from ossie_studio.cartographie.space import read_cartographie, save_type
from tests.space_fixture import ApiSpace, make_api_space

APP = CartoType("application", "Application", "ApplicationComponent", trigram="APP")
SERVICE = CartoType("service", "Service", "ApplicationService", trigram="SRV")
DATA = CartoType("donnee", "Donnée", "DataObject", trigram="DON")


def _codes(problems: list[Any]) -> list[tuple[str, str, str]]:
    return [(p.code, p.field, p.detail) for p in problems]


def test_ecrit_quand_coche_et_absent_sinon() -> None:
    """Critère 1 : coché, la clé est écrite et relue ; décoché, pas de clé (jamais `false`)."""
    assert "x-source-owner" not in dump_type(APP)
    assert "x-source-owner" not in dump_type(replace(APP, source_owner=False))
    text = dump_type(replace(APP, source_owner=True))
    assert text == (
        "title: Application\nx-archimate: ApplicationComponent\nx-trigram: APP\n"
        "x-source-owner: true\ntype: object\n"
    )
    assert parse_type("application", text).source_owner is True
    assert parse_type("application", dump_type(APP)).source_owner is None


def test_associable_seulement_composant_ou_service_coche() -> None:
    assert is_source_owner(replace(APP, source_owner=True))
    assert is_source_owner(replace(SERVICE, source_owner=True))
    assert not is_source_owner(APP)
    assert not is_source_owner(replace(APP, source_owner="oui"))
    assert not is_source_owner(replace(DATA, source_owner=True))
    assert not is_source_owner(None)
    assert check_type(replace(APP, source_owner=True), catalog()) == []
    assert check_type(replace(SERVICE, source_owner=True), catalog()) == []


def test_autre_element_ou_valeur_non_booleenne_signale() -> None:
    """Critère 2 : la clé sur un autre élément ArchiMate, ou une valeur qui n'est pas un booléen,
    est un problème du type."""
    assert _codes(check_type(replace(DATA, source_owner=True), catalog())) == [
        ("type_source_owner_not_allowed", "x-source-owner", "DataObject")
    ]
    for value in ("oui", 1):
        assert _codes(check_type(replace(APP, source_owner=value), catalog())) == [
            ("type_source_owner_invalid", "x-source-owner", str(value))
        ]


def test_ecrit_a_la_main_ne_bloque_pas_la_lecture(tmp_path: Path) -> None:
    written = (("donnee", "DataObject", "true"), ("application", "ApplicationComponent", "oui"))
    for slug, base, value in written:
        file = tmp_path / type_path(slug)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(
            f"title: T\nx-archimate: {base}\nx-source-owner: {value}\ntype: object\n",
            encoding="utf-8",
        )
    space = read_cartographie(tmp_path)
    assert set(space.types) == {"donnee", "application"}
    found = [(p.path, p.code) for p in space.problems if p.code.startswith("type_source_owner")]
    assert sorted(found) == [
        (type_path("application"), "type_source_owner_invalid"),
        (type_path("donnee"), "type_source_owner_not_allowed"),
    ]
    # Rien n'est effacé : le fichier garde la valeur écrite.
    assert "x-source-owner: true" in (tmp_path / type_path("donnee")).read_text(encoding="utf-8")


def test_garde_par_les_autres_ecritures(tmp_path: Path) -> None:
    save_type(tmp_path, replace(APP, source_owner=True), create=True)
    saved = read_cartographie(tmp_path).types["application"]
    save_type(tmp_path, replace(saved, properties={"version": {"type": "string"}}), create=False)
    assert read_cartographie(tmp_path).types["application"].source_owner is True
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, replace(saved, source_owner="oui"), create=False)
    assert _codes(refused.value.problems) == [
        ("type_source_owner_invalid", "x-source-owner", "oui")
    ]


# --- Par l'API de la fiche du type --------------------------------------------------------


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
    assert created.json()["type"]["source_owner"] is False


async def test_api_cocher_relire_lister_et_decocher(space: ApiSpace) -> None:
    await _create(space, "Application", "application", "ApplicationComponent", "APP")
    await _create(space, "Donnée", "donnee", "DataObject", "DON")
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    assert (detail["source_owner"], detail["source_owner_allowed"]) == (False, True)
    other = (await space.client.get(_url(space, "/types/donnee"))).json()
    assert (other["source_owner"], other["source_owner_allowed"]) == (False, False)

    checked = {**detail["document"], "x-source-owner": True}
    saved = await space.client.put(_url(space, "/types/application"), json={"schema": checked})
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_owner"] is True
    assert "x-source-owner: true\n" in saved.json()["yaml"]
    listing = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert {t["slug"]: t["source_owner"] for t in listing} == {"application": True, "donnee": False}

    cleared = {k: v for k, v in checked.items() if k != "x-source-owner"}
    removed = await space.client.put(_url(space, "/types/application"), json={"schema": cleared})
    assert removed.status_code == 200, removed.text
    assert removed.json()["source_owner"] is False
    assert removed.json()["yaml"] == detail["yaml"]

    # Sur un autre élément ArchiMate : refusé par la fiche, le problème nommé.
    bad = {**other["document"], "x-source-owner": True}
    refused = await space.client.put(_url(space, "/types/donnee"), json={"schema": bad})
    assert refused.status_code == 400, refused.text
    [problem] = refused.json()["error_args"]["problems"]
    assert (problem["code"], problem["field"]) == (
        "type_source_owner_not_allowed",
        "x-source-owner",
    )
