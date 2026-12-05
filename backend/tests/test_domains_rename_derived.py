"""Renommer un dataset dérivé d'un asset dans un domaine, en gardant ses liens (ticket
docflow a35376b9) : seul le nom change, les liens du domaine suivent par le mécanisme
du dataset manuel, les définitions et les objets de cartographie contraints au domaine
suivent aussi, et le suivi de l'asset retrouve le dataset sous son nouveau nom."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI

from ossie_studio.domains.citations import follow_dataset_rename
from ossie_studio.domains.derive import dataset_from_asset
from ossie_studio.domains.documents import (
    AssetRef,
    Domain,
    DomainError,
    Metric,
    Reference,
    Relationship,
    read_domain,
    write_domain,
)
from ossie_studio.domains.follow import follow_source
from ossie_studio.domains.manual import DatasetInput, save_manual_dataset
from ossie_studio.sources.asset_files import load_asset, write_asset
from tests.space_fixture import ApiSpace, admin_workdir
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401


def _order() -> dict[str, Any]:
    return {
        "$id": "order.schema.yaml",
        "title": "Order",
        "type": "object",
        "x-kind": "table",
        "x-primary-key": ["id"],
        "properties": {
            "id": {"type": "integer"},
            "client": {"type": "integer"},
            "montant": {"type": "integer"},
        },
    }


def _client() -> dict[str, Any]:
    return {
        "$id": "client.schema.yaml",
        "title": "Client",
        "type": "object",
        "x-kind": "table",
        "properties": {"id": {"type": "integer"}, "nom": {"type": "string"}},
    }


def _domain() -> Domain:
    order = dataset_from_asset(("app", "order.schema.yaml"), _order(), "Order")
    client = dataset_from_asset(("app", "client.schema.yaml"), _client(), "Client")
    return Domain(
        name="ventes",
        datasets=[order, client],
        relationships=[Relationship("Order_client", "Order", "Client", ["client"], ["id"])],
        references=[Reference("Client_order", "Client", "id", "Order", "field", "n:1")],
        metrics=[Metric("ca", "SUM(montant)", ["Order"])],
    )


def _rename(domain: Domain, current: str, name: str) -> Any:
    return save_manual_dataset(domain, DatasetInput(name), current, structure=False)


# --- Règles (fonctions pures) ---------------------------------------------------


def test_renommer_un_derive_fait_suivre_les_liens_seul_le_nom_change() -> None:
    domain = _domain()
    before = domain.dataset("Order")
    assert before is not None
    ds, impacts = _rename(domain, "Order", " Commande ")
    assert {(i.kind, i.name, i.effect) for i in impacts} == {
        ("relationship", "Order_client", "follows"),
        ("reference", "Client_order", "follows"),
        ("metric", "ca", "follows"),
    }
    assert ds.name == "Commande"
    # L'asset, son lien, la source Ossie et les champs ne bougent pas.
    assert (ds.derived, ds.asset, ds.source) == (
        True,
        AssetRef("app", "order.schema.yaml"),
        "order",
    )
    assert [f.name for f in ds.fields] == [f.name for f in before.fields]
    assert domain.relationships[0].from_dataset == "Commande"
    assert domain.references[0].to_dataset == "Commande"
    assert domain.metrics[0].datasets == ["Commande"]
    assert [d.name for d in domain.datasets] == ["Commande", "Client"]


@pytest.mark.parametrize(
    ("name", "code"),
    [("", "dataset_name_invalid"), ("  ", "dataset_name_invalid"),
     ("a/b", "dataset_name_invalid"), ("Client", "dataset_name_taken")],
)  # fmt: skip
def test_nom_refuse_rien_ne_change(name: str, code: str) -> None:
    domain = _domain()
    with pytest.raises(DomainError) as exc:
        _rename(domain, "Order", name)
    assert exc.value.code == code
    assert domain == _domain()


def test_meme_nom_ne_fait_rien() -> None:
    domain = _domain()
    ds, impacts = _rename(domain, "Order", "Order")
    assert (ds.name, impacts) == ("Order", [])
    assert domain == _domain()


def test_une_structure_envoyee_pour_un_derive_reste_refusee() -> None:
    domain = _domain()
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput("Commande", consultable=False), "Order")
    assert exc.value.code == "dataset_derived_readonly"


def test_le_suivi_de_l_asset_garde_le_nouveau_nom(tmp_path: Path) -> None:
    assets = tmp_path / "sources" / "app" / "assets"
    assets.mkdir(parents=True)
    write_asset(assets / "order.schema.yaml", _order())
    write_asset(assets / "client.schema.yaml", _client())
    domain = _domain()
    _rename(domain, "Order", "Commande")
    write_domain(tmp_path, domain)

    order = load_asset(assets / "order.schema.yaml")
    order["properties"]["montant"]["type"] = "string"
    write_asset(assets / "order.schema.yaml", order)
    followed = follow_source(tmp_path, "app")
    assert [(c.dataset, c.kind, c.name) for c in followed.changes] == [
        ("Commande", "datatype", "montant")
    ]
    after = read_domain(tmp_path, "ventes")
    assert after is not None
    assert [d.name for d in after.datasets] == ["Commande", "Client"]
    commande = after.dataset("Commande")
    assert commande is not None and commande.fields[2].datatype == "String"


# --- Hors du domaine : définitions et cartographie (critère 7) ------------------


def _write(root: Path, rel: str, data: Any) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _citing_space(root: Path) -> None:
    _write(
        root,
        "definitions/commande.yaml",
        {
            "cle": "commande",
            "terme": "Commande",
            "definition": "Une commande.",
            "datasets": [
                {"domaine": "ventes", "dataset": "Order"},
                {"domaine": "achats", "dataset": "Order"},
            ],
            "x-inconnu": "gardé",
        },
    )
    _write(root, "definitions/autre.yaml", {"cle": "autre", "terme": "A", "definition": "a"})
    _write(root, "cartographie/types/flux.schema.yaml", {"title": "Flux", "properties": {}})
    _write(
        root,
        "cartographie/types/flux.extend.yaml",
        {"contraintes": {"donnee": {"domaine": "ventes"}, "autre": {"domaine": "achats"}}},
    )
    _write(
        root,
        "cartographie/objets/flux/flx-1.yaml",
        {"cle": "FLX-1", "type": "flux", "nom": "Flux 1",
         "proprietes": {"donnee": "Order", "autre": "Order"}},
    )  # fmt: skip
    _write(
        root,
        "cartographie/objets/flux/flx-2.yaml",
        {"cle": "FLX-2", "type": "flux", "nom": "Flux 2", "proprietes": {"donnee": "Client"}},
    )


def _snapshot(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*.yaml"))
    }


def test_definitions_et_objets_contraints_suivent(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    before = _snapshot(tmp_path)
    listed = follow_dataset_rename(tmp_path, "ventes", "Order", "Commande", write=False)
    expected = {("definition", "commande", "follows"), ("carto_object", "flux/FLX-1", "follows")}
    assert {(i.kind, i.name, i.effect) for i in listed} == expected
    assert _snapshot(tmp_path) == before  # confirmation : rien d'écrit

    done = follow_dataset_rename(tmp_path, "ventes", "Order", "Commande", write=True)
    assert {(i.kind, i.name, i.effect) for i in done} == expected
    definition = yaml.safe_load((tmp_path / "definitions/commande.yaml").read_text())
    # Seule l'entrée du domaine renommé suit ; le reste du fichier est gardé.
    assert definition["datasets"] == [
        {"domaine": "ventes", "dataset": "Commande"},
        {"domaine": "achats", "dataset": "Order"},
    ]
    assert definition["x-inconnu"] == "gardé"
    flx1 = yaml.safe_load((tmp_path / "cartographie/objets/flux/flx-1.yaml").read_text())
    assert flx1["proprietes"] == {"donnee": "Commande", "autre": "Order"}
    after = _snapshot(tmp_path)
    untouched = ("definitions/autre.yaml", "cartographie/objets/flux/flx-2.yaml")
    assert all(after[p] == before[p] for p in untouched)


def test_sans_citation_rien(tmp_path: Path) -> None:
    assert follow_dataset_rename(tmp_path, "ventes", "Order", "Commande", write=True) == []
    _citing_space(tmp_path)
    assert follow_dataset_rename(tmp_path, "ventes", "Order", "Order", write=True) == []


# --- API ------------------------------------------------------------------------


async def _read(app: FastAPI, sp: ApiSpace, rel: str) -> str | None:  # noqa: F811
    workdir = await admin_workdir(app, sp)

    def read(root: Path) -> str | None:
        target = root / rel
        return target.read_text(encoding="utf-8") if target.is_file() else None

    result: str | None = await workdir.read_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, read
    )
    return result


async def _commit(app: FastAPI, sp: ApiSpace, fn: Any) -> None:  # noqa: F811
    workdir = await admin_workdir(app, sp)
    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, "a", "a", "test", fn
    )


async def _revision(sp: ApiSpace) -> Any:  # noqa: F811
    return (await sp.client.get(f"{sp.base}/draft")).json()["revision"]


async def test_api_renommer_un_derive_confirme_puis_suivi(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": ASSET}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200
    manual = {"name": "Suivi", "consultable": False, "fields": [{"name": "statut"}]}
    assert (await sp.client.post(f"{api}/ventes/datasets", json=manual)).status_code == 201

    def cite(root: Path) -> None:
        domain = read_domain(root, "ventes")
        assert domain is not None
        domain.references.append(Reference("Suivi_statut", "Suivi", "statut", "Order", "field"))
        write_domain(root, domain)
        _write(
            root,
            "definitions/commande.yaml",
            {"cle": "commande", "terme": "Commande", "definition": "Une commande.",
             "datasets": [{"domaine": "ventes", "dataset": "Order"}]},
        )  # fmt: skip

    await _commit(app, sp, cite)
    url = f"{api}/ventes/datasets/Order"

    # Même nom : rien, et aucun commit.
    revision = await _revision(sp)
    same = await sp.client.put(url, json={"name": "Order"})
    assert same.status_code == 200, same.text
    assert await _revision(sp) == revision

    # Nom pris ou invalide : refusé, rien d'écrit.
    taken = await sp.client.put(url, json={"name": "Suivi"})
    assert (taken.status_code, taken.json()["error"]) == (409, "dataset_name_taken")
    bad = await sp.client.put(url, json={"name": " "})
    assert (bad.status_code, bad.json()["error"]) == (400, "dataset_name_invalid")
    assert await _revision(sp) == revision

    # Des liens touchés : 409 qui les liste (domaine et glossaire), rien d'écrit.
    asked = await sp.client.put(url, json={"name": "Commande"})
    assert asked.status_code == 409, asked.text
    assert asked.json()["error"] == "dataset_change_impacts"
    assert asked.json()["error_args"]["impacts"] == [
        {"kind": "reference", "name": "Suivi_statut", "effect": "follows"},
        {"kind": "definition", "name": "commande", "effect": "follows"},
    ]
    assert await _revision(sp) == revision

    done = await sp.client.put(url, json={"name": "Commande", "confirm": True})
    assert done.status_code == 200, done.text
    assert done.json()["dataset"]["name"] == "Commande"
    detail = (await sp.client.get(f"{api}/ventes")).json()
    commande = next(d for d in detail["datasets"] if d["derived"])
    assert (commande["name"], commande["asset"]) == (
        "Commande",
        {"source": "app", "path": ASSET},
    )
    assert detail["references"][0]["to_dataset"] == "Commande"
    assert {"source": "app", "path": ASSET, "dataset": "Commande"} in detail["assets"]
    definition = yaml.safe_load(await _read(app, sp, "definitions/commande.yaml") or "")
    assert definition["datasets"] == [{"domaine": "ventes", "dataset": "Commande"}]
    # Le diagramme montre le nouveau nom, avec le même lien.
    diagram = (await sp.client.get(f"{api}/ventes/diagram")).json()
    assert "Commande" in {e["dataset"] for e in diagram["entities"]}
    assert "Order" not in {e["dataset"] for e in diagram["entities"]}

    # Ajouter de nouveau l'asset : reconnu sous son nouveau nom, pas recréé.
    again = await sp.client.post(f"{api}/ventes/preview", json=body)
    assert again.status_code == 200, again.text
    assert (again.json()["already"], again.json()["added"]) == (["Commande"], [])

    # Rafraîchir l'asset dans la Curation : le suivi touche « Commande ».
    retain = f"{sp.base}/sources/app/curation/retain"
    r = await sp.client.post(retain, json={"path": ASSET, "fields": ["statut", "pays", "canal"]})
    assert r.status_code == 200, r.text
    assert [(c["dataset"], c["name"]) for c in r.json()["domain_changes"]] == [
        ("Commande", "montant")
    ]
    names = [d["name"] for d in (await sp.client.get(f"{api}/ventes")).json()["datasets"]]
    assert sorted(names) == ["Commande", "Suivi"]
