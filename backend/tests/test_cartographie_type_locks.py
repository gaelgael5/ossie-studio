"""Verrous d'un type de la cartographie (epic 34d2d753, ticket 77515264) : objets créés par
un import en lecture seule, création d'objets bloquée ; les imports passent toujours."""

from __future__ import annotations

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.type_locks import TypeLocks, parse_locks
from tests.space_fixture import ApiSpace
from tests.test_cartographie_imports import (  # noqa: F401 — même espace que les imports
    APP_TEMPLATE,
    _apps,
    _declare,
    _import,
    _object,
    space,
)


def _objets(target: ApiSpace, rest: str = "") -> str:
    return f"{target.base}/cartographie/objets{rest}"


async def _locks(target: ApiSpace, imported: bool, creation: bool) -> None:
    answer = await target.client.put(
        f"{target.base}/cartographie/types/application/verrous",
        json={"objets_importes": imported, "creation_bloquee": creation},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["verrous"] == {"objets_importes": imported, "creation_bloquee": creation}


async def test_objets_importes_verrouilles(space: ApiSpace) -> None:  # noqa: F811
    await _declare(space, "application", APP_TEMPLATE)
    assert (await _import(space, "application", _apps(2))).status_code == 200
    await _locks(space, imported=True, creation=False)
    detail = await space.client.get(f"{space.base}/cartographie/types/application")
    assert detail.json()["verrous"] == {"objets_importes": True, "creation_bloquee": False}
    assert (await _object(space, "application/APP-01") or {})["locked"] is True
    assert (await _object(space, "application/APP-OLD") or {})["locked"] is False
    change = {"name": "Renommée", "documentation": "", "properties": {"criticite": "haute"}}
    refused = await space.client.put(_objets(space, "/application/APP-01"), json=change)
    assert (refused.status_code, refused.json()["error"]) == (403, "carto_object_locked")
    ok = await space.client.put(_objets(space, "/application/APP-OLD"), json=change)
    assert ok.status_code == 200, ok.text
    gone = await space.client.delete(_objets(space, "/application/APP-01"))
    assert (gone.status_code, gone.json()["error"]) == (403, "carto_object_locked")
    bulk = await space.client.post(
        _objets(space, "/suppression"), json={"refs": ["application/APP-01", "application/APP-02"]}
    )
    assert bulk.json()["deleted"] == []
    # Ce qui verrouille est dit (Gael, 13/12/2026) : ici le type, qui verrouille ses importés.
    assert {k["reason"] for k in bulk.json()["kept"]} == {"locked_type"}
    # L'import, lui, met toujours à jour un objet verrouillé.
    renamed = await _import(space, "application", _apps(2, rename={1: "Par l'import"}))
    assert renamed.json()["modified"] == 1
    assert (await _object(space, "application/APP-01") or {})["name"] == "Par l'import"
    # Déverrouillé : de nouveau modifiable.
    await _locks(space, imported=False, creation=False)
    again = await space.client.put(_objets(space, "/application/APP-01"), json=change)
    assert again.status_code == 200, again.text


async def test_creation_bloquee(space: ApiSpace) -> None:  # noqa: F811
    await _locks(space, imported=False, creation=True)
    body = {
        "key": "APP-NEW",
        "type": "application",
        "name": "Nouvelle",
        "properties": {"criticite": "haute"},
    }
    refused = await space.client.post(_objets(space), json=body)
    assert (refused.status_code, refused.json()["error"]) == (403, "carto_type_creation_blocked")
    # Les autres types ne sont pas touchés ; l'import crée toujours.
    other = await space.client.post(
        _objets(space), json={"key": "PRC-NEW", "type": "processus", "name": "P"}
    )
    assert other.status_code == 201, other.text
    await _declare(space, "application", APP_TEMPLATE)
    created = await _import(space, "application", _apps(1))
    assert created.json()["new"] == 1


def test_section_verrous() -> None:
    assert parse_locks({}) == TypeLocks()
    assert parse_locks({"verrous": {"objets_importes": True}}) == TypeLocks(imported=True)
    assert TypeLocks().section() is None
    assert TypeLocks(creation=True).section() == {"creation_bloquee": True}
    for bad in (
        {"verrous": "oui"},
        {"verrous": {"inconnu": True}},
        {"verrous": {"creation_bloquee": 1}},
    ):
        try:
            parse_locks(bad)
        except CartographieError as exc:
            assert exc.code == "type_extend_unreadable"
        else:
            raise AssertionError(bad)
