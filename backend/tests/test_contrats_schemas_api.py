"""Schémas complémentaires sur la fiche du contrat (ticket docflow 91d29a37) et relation
Flux → schéma complémentaire (ticket 3d6e0c06)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.space import read_cartographie
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as
from tests.test_contrats_flows import _FILES

_SCHEMA = {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}
_TEXT = json.dumps(_SCHEMA, indent=2) + "\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, _FILES)
    return sp


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/CTR-COMMANDES{rest}"


async def _add(space: ApiSpace, key: str = "commande-creee", op: str = "POST /commandes") -> Any:
    return await space.client.post(
        _url(space, "/schemas"),
        json={"key": key, "name": "Commande créée", "operation": op, "format": "json-schema"},
    )


async def _deposit(space: ApiSpace, version: str = "1.0", text: str = _TEXT) -> Any:
    return await space.client.put(
        _url(space, f"/schemas/commande-creee/versions/{version}"),
        json={"filename": "commande.json", "content": text},
    )


async def test_ajouter_un_schema_et_une_version_visible_relue_a_l_identique(
    space: ApiSpace,
) -> None:
    """Ticket 91d29a37, critère 1."""
    added = await _add(space)
    assert added.status_code == 201, added.text
    deposited = await _deposit(space)
    assert deposited.status_code == 200, deposited.text
    [schema] = deposited.json()["schemas"]
    assert (schema["key"], schema["operation"], schema["format"]) == (
        "commande-creee", "POST /commandes", "json-schema",
    )  # fmt: skip
    assert [(v["name"], v["available"]) for v in schema["versions"]] == [("1.0", True)]
    assert schema["next_version"] == "1.1" and schema["problems"] == []
    assert "json-schema" in deposited.json()["schema_formats"]
    shown = (await space.client.get(_url(space, "/schemas/commande-creee/versions/1.0"))).json()
    assert (shown["text"], shown["document"]) == (_TEXT, _SCHEMA)
    download = await space.client.get(
        _url(space, "/schemas/commande-creee/versions/1.0/telecharger")
    )
    assert download.content == _TEXT.encode()
    again = await _deposit(space)
    assert (again.status_code, again.json()["error"]) == (409, "contract_schema_version_taken")


async def test_seules_les_operations_du_contrat_sont_acceptees(space: ApiSpace) -> None:
    """Ticket 91d29a37, critère 2 (côté serveur)."""
    refused = await _add(space, op="POST /ailleurs")
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_schema_operation_unknown",
    )


async def test_json_schema_invalide_refuse_avec_le_message(space: ApiSpace) -> None:
    """Ticket 91d29a37, critère 3."""
    await _add(space)
    refused = await _deposit(space, text='{"type": 12}')
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_schema_content_invalid",
    )
    assert "commande-creee · 1.0" in refused.json()["error_args"]["detail"]


async def test_schema_dont_dollar_schema_n_est_pas_un_texte_refuse(space: ApiSpace) -> None:
    """Ticket 90979ac6 : la bibliothèque levait (500) sur un `$schema` non textuel."""
    await _add(space)
    for value in ("5", "true", '["x"]', '{"a": 1}'):
        refused = await _deposit(space, text=f'{{"$schema": {value}, "type": "object"}}')
        assert (refused.status_code, refused.json()["error"]) == (
            422,
            "contract_schema_content_invalid",
        )
        assert "$schema" in refused.json()["error_args"]["detail"]


async def test_lecture_seule_sans_contrats_write(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 91d29a37, critère 4 (côté serveur)."""
    await _add(space)
    await _deposit(space)
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    try:
        assert (
            # Le brouillon de l'administrateur ne se voit pas : la fiche publiée se lit.
            await reader.get(_url(space))
        ).status_code == 200
        assert (await reader.post(_url(space, "/schemas"), json={"key": "x", "name": "X",
                "operation": "POST /commandes"})).status_code == 403  # fmt: skip
        deleted = await reader.delete(_url(space, "/schemas/commande-creee"))
        assert deleted.status_code == 403
    finally:
        await reader.aclose()


async def test_retirer_le_schema(space: ApiSpace) -> None:
    await _add(space)
    await _deposit(space)
    removed = await space.client.delete(_url(space, "/schemas/commande-creee"))
    assert removed.json()["schemas"] == []


# --- Relation Flux → schéma complémentaire (ticket 3d6e0c06) ----------------------------


async def _save_flow(space: ApiSpace, refs: list[dict[str, str]]) -> Any:
    return await space.client.post(
        f"{space.base}/cartographie/objets",
        json={
            "key": "REL-ENVOIE",
            "type": "flux",
            "name": "Envoie la commande",
            "source": "application/APP-BOUTIQUE",
            "target": "application/APP-COMMANDES",
            "properties": {"contrats": refs},
        },
    )


_REF = {"contrat": "CTR-COMMANDES", "operation": "POST /commandes", "schema": "commande-creee"}


async def _flow_detail(space: ApiSpace) -> Any:
    return (await space.client.get(f"{space.base}/cartographie/objets/flux/REL-ENVOIE")).json()


async def test_flux_cite_un_schema_sans_version_relu_a_l_identique(space: ApiSpace) -> None:
    """Critère 1 ; la fiche du contrat liste, pour le schéma, le flux qui le cite."""
    await _add(space)
    await _deposit(space)
    saved = await _save_flow(space, [_REF, {"contrat": "CTR-COMMANDES"}])
    assert saved.status_code == 201, saved.text
    detail = await _flow_detail(space)
    assert detail["properties"]["contrats"] == [_REF, {"contrat": "CTR-COMMANDES"}]
    assert [p["code"] for p in detail["problems"]] == []
    contract = (await space.client.get(_url(space))).json()
    [schema] = contract["schemas"]
    assert [(f["ref"], f["schema"], f["broken"]) for f in schema["flows"]] == [
        ("flux/REL-ENVOIE", "commande-creee", "")
    ]


@pytest.mark.parametrize(
    "ref",
    [
        {"contrat": "CTR-COMMANDES", "schema": "commande-creee"},
        {"contrat": "CTR-COMMANDES", "operation": "POST /commandes", "version": "1.0"},
    ],
)
async def test_schema_sans_operation_ou_version_sans_schema_refuse(
    space: ApiSpace, ref: dict[str, str]
) -> None:
    """Critère 2 : refusé à l'écriture."""
    refused = await _save_flow(space, [ref])
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "carto_object_invalid"


async def test_version_retiree_signale_le_flux(space: ApiSpace) -> None:
    """Critère 3, et les autres signalements (non bloquants)."""
    await _add(space)
    await _deposit(space)
    await _save_flow(space, [{**_REF, "version": "1.0"}])
    await space.client.delete(_url(space, "/schemas/commande-creee/versions/1.0"))
    detail = await _flow_detail(space)
    assert [(p["code"], p["detail"]) for p in detail["problems"]] == [
        ("flow_schema_version_unknown", "CTR-COMMANDES · POST /commandes · commande-creee · 1.0")
    ]


async def test_schema_inconnu_ou_d_une_autre_operation_signale(
    app: FastAPI, space: ApiSpace
) -> None:
    await _add(space)
    await _add(space, key="lecture", op="GET /commandes/{id}")
    saved = await _save_flow(
        space,
        [
            {**_REF, "schema": "inconnu"},
            {**_REF, "schema": "lecture"},
        ],
    )
    assert saved.status_code == 201
    codes = [p["code"] for p in (await _flow_detail(space))["problems"]]
    assert sorted(codes) == ["flow_schema_operation_mismatch", "flow_schema_unknown"]


def test_references_sans_schema_restent_valides(tmp_path: Path) -> None:
    """Critère 4 : une référence d'avant le ticket se relit sans signalement."""
    root = tmp_path / "espace"
    flow = (
        "cle: REL-ENVOIE\ntype: flux\nnom: Envoie\nsource: application/APP-BOUTIQUE\n"
        "cible: application/APP-COMMANDES\nproprietes:\n  contrats:\n"
        "  - contrat: CTR-COMMANDES\n    operation: POST /commandes\n"
    )
    for rel, content in {**_FILES, "cartographie/objets/flux/rel-envoie.yaml": flow}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    assert [p.code for p in read_cartographie(root).problems if p.code.startswith("flow_")] == []
