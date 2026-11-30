"""Certifier un asset (ticket docflow bee7bfb1, reste de 7f2cd9ef) : le tag du niveau
est écrit dans `x-tags`, un seul niveau par asset, un niveau restreint demande
« Gouvernance : certifier », une certification assignée ne se supprime pas, et le
tag d'une certification ne se montre pas parmi les tags ordinaires."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.api import curation as curation_api
from tests.space_fixture import ApiSpace, draft_write
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401


async def _certs(sp: ApiSpace) -> dict[str, dict[str, Any]]:  # noqa: F811
    r = await sp.client.post(f"{sp.base}/governance/certifications/presets")
    assert r.status_code in (200, 201), r.text
    listed = (await sp.client.get(f"{sp.base}/governance/certifications")).json()
    return {c["name"]: c for c in listed["certifications"]}


async def _certify(sp: ApiSpace, certification: str) -> Any:  # noqa: F811
    return await sp.client.put(
        f"{sp.base}/sources/app/curation/certification",
        json={"path": ASSET, "certification": certification},
    )


async def _asset(sp: ApiSpace) -> dict[str, Any]:  # noqa: F811
    r = await sp.client.get(
        f"{sp.base}/curation-assets/asset", params={"source": "app", "path": ASSET}
    )
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


async def test_assigner_remplacer_badge_et_tags_ordinaires(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    certs = await _certs(sp)
    assert (await _certify(sp, certs["Argent"]["id"])).status_code == 200
    detail = await _asset(sp)
    assert (detail["certification"]["name"], detail["certification"]["conflict"]) == (
        "Argent",
        False,
    )
    # Le tag de certification n'est pas un tag ordinaire, et l'enrichissement le garde.
    enrich = f"{sp.base}/sources/app/curation"
    r = await sp.client.put(f"{enrich}/enrich", json={"path": ASSET, "obj": {"tags": ["finance"]}})
    assert r.status_code == 200, r.text
    view = (await sp.client.get(f"{enrich}/enrichment", params={"path": ASSET})).json()
    assert view["object"]["tags"] == ["finance"]
    assert (await _asset(sp))["certification"]["name"] == "Argent"

    # Un seul niveau par asset : « Or » remplace « Argent ».
    assert (await _certify(sp, certs["Or"]["id"])).status_code == 200
    assert (await _asset(sp))["certification"]["name"] == "Or"
    listed = (await sp.client.get(f"{sp.base}/governance/certifications")).json()
    counts = {c["name"]: c["assets"] for c in listed["certifications"]}
    assert counts == {"Or": 1, "Argent": 0, "Bronze": 0}

    # Assignée, elle ne se supprime pas ; retirée de l'asset, si.
    r = await sp.client.delete(f"{sp.base}/governance/certifications/{certs['Or']['id']}")
    assert r.status_code == 409 and r.json()["error"] == "certification_in_use"
    assert (await _certify(sp, "")).status_code == 200
    assert (await _asset(sp))["certification"] is None
    assert (await sp.client.get(f"{enrich}/enrichment", params={"path": ASSET})).json()["object"][
        "tags"
    ] == ["finance"]


async def test_niveau_restreint_sans_la_capacite_refuse(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    certs = await _certs(sp)
    r = await sp.client.put(
        f"{sp.base}/governance/certifications/{certs['Or']['id']}",
        json={**{k: certs["Or"][k] for k in ("name", "rank", "tag")}, "restricted": True},
    )
    assert r.status_code == 200, r.text

    async def without_certify(*_args: Any) -> set[str]:
        return {"curation:read", "curation:write"}

    monkeypatch.setattr(curation_api, "load_capabilities", without_certify)
    r = await _certify(sp, certs["Or"]["id"])
    assert r.status_code == 403 and r.json()["error"] == "certification_restricted"
    # Un niveau ouvert reste assignable avec « Curation : modifier ».
    assert (await _certify(sp, certs["Argent"]["id"])).status_code == 200


async def test_deux_tags_de_certification_le_plus_bas_rang_et_l_incoherence(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
) -> None:
    await _certs(sp)
    extend = {"object": {"tags": ["certification/bronze", "certification/argent"]}}
    await draft_write(app, sp, "sources/app/assets/order.extend.yaml", extend)
    found = (await _asset(sp))["certification"]
    assert (found["name"], found["conflict"]) == ("Argent", True)
