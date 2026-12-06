"""Tags posés par règles sur l'objet raw, montrés en lecture sur l'asset (Curation) et
sur son dataset dérivé (domaine), à part des tags de l'asset (ticket c3439b15)."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from ossie_studio.sources.explorer import ExplorerObject, ObjectTag, SourceEntries
from ossie_studio.sources.explorer_tags import raw_rule_tags
from tests.raw_helpers import forge_collect, store_raw
from tests.space_fixture import ApiSpace, draft_write
from tests.test_raw_explorer import _git_files, sp

__all__ = ["sp"]

PATH = "status.schema.yaml"  # x-kind enum dans `_git_files`
RULE = "governance/tag-rules/enums.yaml"


def _rule(enabled: bool = True) -> dict[str, Any]:
    return {
        "name": "Énumérations",
        "files": ["*.cs"],
        "when": {"kind": ["enum"]},
        "tags": ["x"],
        "enabled": enabled,
    }


async def _enrichment(sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.get(f"{sp.base}/sources/app/curation/enrichment", params={"path": PATH})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def _dataset(sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.get(f"{sp.base}/domains/ventes")
    assert r.status_code == 200, r.text
    (ds,) = r.json()["datasets"]
    return ds  # type: ignore[no-any-return]


async def test_tags_du_raw_sur_l_asset_et_le_dataset(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, _git_files())
    await draft_write(app, sp, RULE, _rule())
    curation = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{curation}/retain", json={"path": PATH})
    assert r.status_code == 200, r.text
    r = await sp.client.put(f"{curation}/enrich", json={"path": PATH, "obj": {"tags": ["propre"]}})
    assert r.status_code == 200, r.text

    # Critère 1 : l'asset montre le tag de la règle à part de ses tags propres.
    view = await _enrichment(sp)
    assert view["object"]["tags"] == ["propre"]
    assert view["raw_tags"] == [{"tag": "x", "rule_name": "Énumérations", "via_title": ""}]

    # Critère 2 : le dataset dérivé montre les deux, distingués.
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": PATH}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200
    ds = await _dataset(sp)
    assert ds["asset_tags"] == ["propre"]
    assert [t["tag"] for t in ds["raw_tags"]] == ["x"]

    # Critère 3 : la règle désactivée, le tag disparaît à l'affichage suivant, et
    # rien n'a été recopié dans l'asset.
    await draft_write(app, sp, RULE, _rule(enabled=False))
    view = await _enrichment(sp)
    assert view["raw_tags"] == [] and view["object"]["tags"] == ["propre"]
    ds = await _dataset(sp)
    assert ds["raw_tags"] == [] and ds["asset_tags"] == ["propre"]

    # Critère 4 : l'objet raw disparu, l'asset (orphelin) s'affiche sans tag hérité.
    await draft_write(app, sp, RULE, _rule())
    assert [t["tag"] for t in (await _enrichment(sp))["raw_tags"]] == ["x"]
    await store_raw(app, sp.space_id, {f"sources/app/raw/{PATH}": None})
    assert (await _enrichment(sp))["raw_tags"] == []
    ds = await _dataset(sp)
    assert ds["asset_state"] == "orphan" and ds["raw_tags"] == []


def _obj(file: str, *tags: ObjectTag) -> ExplorerObject:
    return ExplorerObject(
        file=file, title=file, kind="class", fields=0, origin="", parser="",
        badges=(), excluded_by="", tags=tags,
    )  # fmt: skip


def test_raw_rule_tags_tries_avec_provenance() -> None:
    entries = SourceEntries(
        slug="app", label="app", type="", database="", collected=True,
        objects=[
            _obj(
                "a.schema.yaml",
                ObjectTag(tag="z", rule="r", rule_name="R"),
                ObjectTag(tag="b", rule="r", rule_name="R", via="app/m", via_title="Mere"),
            )
        ],
        documents=[],
    )  # fmt: skip
    assert raw_rule_tags([entries], "app", "a.schema.yaml") == [
        {"tag": "b", "rule_name": "R", "via_title": "Mere"},
        {"tag": "z", "rule_name": "R", "via_title": ""},
    ]
    assert raw_rule_tags([entries], "app", "absent.schema.yaml") == []
    assert raw_rule_tags([entries], "autre", "a.schema.yaml") == []
