"""Usages des tags gouvernés sur les assets (ticket docflow db130ab5, reste de d79cf62d) :
nombre d'assets par tag, usages d'un tag, tags non gérés à adopter, suppression d'un
tag utilisé refusée. Lus dans la vue de la personne, comme le vocabulaire."""

from __future__ import annotations

from fastapi import FastAPI

from tests.space_fixture import ApiSpace
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401


async def _tag_asset(sp: ApiSpace, *tags: str) -> None:  # noqa: F811
    r = await sp.client.put(
        f"{sp.base}/sources/app/curation/enrich", json={"path": ASSET, "obj": {"tags": list(tags)}}
    )
    assert r.status_code == 200, r.text


async def test_usages_non_geres_et_suppression_refusee(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    tags = f"{sp.base}/governance/tags"
    assert (await sp.client.post(tags, json={"id": "gouvernance/pii"})).status_code == 201
    # Casse ignorée ; « finance » n'est pas défini : tag non géré.
    await _tag_asset(sp, "Gouvernance/PII", "finance")

    listed = (await sp.client.get(tags)).json()
    pii = next(t for t in listed["tags"] if t["id"] == "gouvernance/pii")
    assert pii["assets"] == 1
    assert listed["unmanaged"] == [{"id": "finance", "assets": 1}]

    usages = (await sp.client.get(f"{tags}/usages")).json()["usages"]
    assert usages["gouvernance/pii"] == [
        {"source": "app", "path": ASSET, "title": "Order", "tags": ["gouvernance/pii", "finance"]}
    ]

    # Un tag encore posé ne se supprime pas ; la liste des assets est donnée.
    r = await sp.client.delete(f"{tags}/gouvernance/pii")
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "tag_in_use"
    assert body["error_args"]["assets"] == [f"app/{ASSET}"]

    # Adopter le tag non géré ne touche pas l'asset ; il sort de la liste.
    assert (await sp.client.post(tags, json={"id": "finance"})).status_code == 201
    assert (await sp.client.get(tags)).json()["unmanaged"] == []

    # Retiré de l'asset, le tag se supprime.
    await _tag_asset(sp, "finance")
    assert (await sp.client.delete(f"{tags}/gouvernance/pii")).status_code == 204


async def test_tag_de_certification_n_est_pas_un_tag_non_gere(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    presets = await sp.client.post(f"{sp.base}/governance/certifications/presets")
    assert presets.status_code in (200, 201), presets.text
    await _tag_asset(sp, "certification/or")
    assert (await sp.client.get(f"{sp.base}/governance/tags")).json()["unmanaged"] == []
