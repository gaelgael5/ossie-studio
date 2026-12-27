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

from ossie_studio.api import domains as domains_api
from ossie_studio.authz.kind_rights import KindRights, ProfileGrant
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.domains.citation_rights import CitationRights, RenameRefused, check_citations
from ossie_studio.domains.citations import Citations, file_find_citations, file_write_citations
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
from ossie_studio.domains.manual import DatasetInput, Impact, save_manual_dataset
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
    # Propriétés déclarées : la réécriture passe par `save_object`, qui valide l'objet.
    _write(
        root,
        "cartographie/types/flux.schema.yaml",
        {
            "title": "Flux",
            "properties": {"donnee": {"type": "string"}, "autre": {"type": "string"}},
        },
    )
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


ALL_RIGHTS = CitationRights.of(
    {"definitions:read", "definitions:write", "cartographie:read", "cartographie:write"}
)


def _renamed_domain(root: Path) -> None:
    """Le domaine après renommage : la contrainte de domaine d'un objet cité vérifie,
    à sa réécriture, que le nouveau nom y existe."""
    domain = _domain()
    _rename(domain, "Order", "Commande")
    write_domain(root, domain)


def _triples(impacts: list[Impact]) -> set[tuple[str, str, str]]:
    return {(i.kind, i.name, i.effect) for i in impacts}


def test_definitions_et_objets_contraints_suivent(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    before = _snapshot(tmp_path)
    citations = file_find_citations(tmp_path, "ventes", "Order", "Commande")
    listed = check_citations(citations, ALL_RIGHTS, [])
    expected = {("definition", "commande", "follows"), ("carto_object", "flux/FLX-1", "follows")}
    assert _triples(listed) == expected
    assert _snapshot(tmp_path) == before  # confirmation : rien d'écrit

    _renamed_domain(tmp_path)
    before = _snapshot(tmp_path)
    # Les objets passent par `save_object`, le chemin de la fiche objet.
    file_write_citations(tmp_path, citations)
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
    assert not file_find_citations(tmp_path, "ventes", "Order", "Commande")
    _citing_space(tmp_path)
    assert not file_find_citations(tmp_path, "ventes", "Order", "Order")


# --- Droits et verrous (corrections de Gael, 05/12/2026) ------------------------


def _rights(*caps: str) -> CitationRights:
    return CitationRights.of(set(caps))


def _refused(tmp_path: Path, rights: CitationRights) -> RenameRefused:
    citations = file_find_citations(tmp_path, "ventes", "Order", "Commande")
    domain_links = [Impact("reference", "Client_order", "follows")]
    with pytest.raises(RenameRefused) as exc:
        check_citations(citations, rights, domain_links)
    # Les liens du domaine restent montrés avec les citations bloquantes.
    assert exc.value.impacts[0] == domain_links[0]
    return exc.value


def test_sans_droit_d_ecrire_le_glossaire_refus(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    refused = _refused(
        tmp_path, _rights("definitions:read", "cartographie:read", "cartographie:write")
    )
    assert refused.code == "dataset_rename_forbidden"
    assert refused.details == {"definitions": 1, "carto_objects": 0}
    assert _triples(refused.impacts[1:]) == {
        ("definition", "commande", "forbidden"),
        ("carto_object", "flux/FLX-1", "follows"),
    }


def test_sans_droit_d_ecrire_la_cartographie_refus(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    refused = _refused(
        tmp_path, _rights("definitions:read", "definitions:write", "cartographie:read")
    )
    assert refused.code == "dataset_rename_forbidden"
    assert refused.details == {"definitions": 0, "carto_objects": 1}
    assert ("carto_object", "flux/FLX-1", "forbidden") in _triples(refused.impacts)


def test_sans_droit_de_lire_un_compte_sans_identifiant(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    refused = _refused(tmp_path, _rights())
    assert refused.details == {"definitions": 1, "carto_objects": 1}
    outside = refused.impacts[1:]
    assert outside == [
        Impact("definition", "", "forbidden", count=1),
        Impact("carto_object", "", "forbidden", count=1),
    ]
    assert not any("commande" in i.name or "FLX" in i.name for i in outside)


def _lock_flx1(root: Path) -> None:
    _write(
        root,
        "cartographie/types/flux.extend.yaml",
        {
            "contraintes": {"donnee": {"domaine": "ventes"}, "autre": {"domaine": "achats"}},
            "verrous": {"objets_importes": True},
        },
    )
    _write(root, "cartographie/imports/flux/imp.provenance.yaml", {"created": ["FLX-1"]})


def test_objet_importe_verrouille_bloquant(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    _lock_flx1(tmp_path)
    refused = _refused(tmp_path, ALL_RIGHTS)
    assert refused.code == "dataset_rename_locked"
    assert refused.details == {"count": 1}
    assert ("carto_object", "flux/FLX-1", "locked") in _triples(refused.impacts)
    # Garde de dernier recours : jamais réécrit, même appelé sans la vérification.
    citations = file_find_citations(tmp_path, "ventes", "Order", "Commande")
    before = _snapshot(tmp_path)
    with pytest.raises(CartographieError) as exc:
        file_write_citations(tmp_path, Citations(definitions=[], objects=citations.objects))
    assert exc.value.code == "object_locked"
    assert _snapshot(tmp_path) == before


def test_verrouille_sans_droit_carto_les_droits_d_abord(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    _lock_flx1(tmp_path)
    refused = _refused(tmp_path, _rights("definitions:read", "definitions:write"))
    assert refused.code == "dataset_rename_forbidden"
    assert Impact("carto_object", "", "forbidden", count=1) in refused.impacts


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
    manual = {"name": "Retour", "consultable": False, "fields": [{"name": "statut"}]}
    assert (await sp.client.post(f"{api}/ventes/datasets", json=manual)).status_code == 201

    def cite(root: Path) -> None:
        domain = read_domain(root, "ventes")
        assert domain is not None
        domain.references.append(Reference("Retour_statut", "Retour", "statut", "Order", "field"))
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
    taken = await sp.client.put(url, json={"name": "Retour"})
    assert (taken.status_code, taken.json()["error"]) == (409, "dataset_name_taken")
    bad = await sp.client.put(url, json={"name": " "})
    assert (bad.status_code, bad.json()["error"]) == (400, "dataset_name_invalid")
    assert await _revision(sp) == revision

    # Des liens touchés : 409 qui les liste (domaine et glossaire), rien d'écrit.
    asked = await sp.client.put(url, json={"name": "Commande"})
    assert asked.status_code == 409, asked.text
    assert asked.json()["error"] == "dataset_change_impacts"
    assert asked.json()["error_args"]["impacts"] == [
        {"kind": "reference", "name": "Retour_statut", "effect": "follows"},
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
    assert sorted(names) == ["Commande", "Retour"]


async def _space_citing_carto(sp: ApiSpace, app: FastAPI) -> str:  # noqa: F811
    """Un domaine `ventes` avec le dataset dérivé `Order`, cité par une définition et
    par l'objet `flux/FLX-1` (propriété contrainte au domaine). Rend l'URL du dataset."""
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": ASSET}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200
    await _commit(app, sp, _citing_space)
    return f"{api}/ventes/datasets/Order"


def _capabilities(
    monkeypatch: pytest.MonkeyPatch, *caps: str, kinds: dict[str, tuple[str, ...]] | None = None
) -> None:
    """Les droits de la personne pour le suivi hors du domaine (capacités, et réglage par
    type de son profil, ticket F3) ; la garde de la route (`curation:write`) n'est pas
    touchée."""
    held_caps = frozenset({"curation:read", "curation:write", *caps})

    async def held(*_args: Any) -> set[str]:
        return set(held_caps)

    async def held_kinds(*_args: Any) -> KindRights:
        return KindRights((ProfileGrant(held_caps, kinds or {}),))

    monkeypatch.setattr(domains_api, "load_capabilities", held)
    monkeypatch.setattr(domains_api, "load_kind_rights", held_kinds)


async def _dataset_names(sp: ApiSpace) -> list[str]:  # noqa: F811
    detail = (await sp.client.get(f"{sp.base}/domains/ventes")).json()
    return [d["name"] for d in detail["datasets"]]


async def test_api_cartographie_suit_par_la_fiche_objet(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    url = await _space_citing_carto(sp, app)
    asked = await sp.client.put(url, json={"name": "Commande"})
    assert asked.status_code == 409, asked.text
    impacts = asked.json()["error_args"]["impacts"]
    assert {(i["kind"], i["name"], i["effect"]) for i in impacts} == {
        ("definition", "commande", "follows"),
        ("carto_object", "flux/FLX-1", "follows"),
    }
    assert all("count" not in i for i in impacts)
    done = await sp.client.put(url, json={"name": "Commande", "confirm": True})
    assert done.status_code == 200, done.text
    flx1 = yaml.safe_load(await _read(app, sp, "cartographie/objets/flux/flx-1.yaml") or "")
    assert flx1["proprietes"]["donnee"] == "Commande"


@pytest.mark.parametrize(
    ("caps", "definitions", "objects"),
    [
        (("definitions:read", "cartographie:read", "cartographie:write"), 1, 0),
        (("definitions:read", "definitions:write", "cartographie:read"), 0, 1),
    ],
)
async def test_api_droits_manquants_refus_rien_d_ecrit(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    caps: tuple[str, ...],
    definitions: int,
    objects: int,
) -> None:
    url = await _space_citing_carto(sp, app)
    _capabilities(monkeypatch, *caps)
    revision = await _revision(sp)
    for confirm in (False, True):
        r = await sp.client.put(url, json={"name": "Commande", "confirm": confirm})
        assert r.status_code == 403, r.text
        assert r.json()["error"] == "dataset_rename_forbidden"
        args = r.json()["error_args"]
        assert (args["definitions"], args["carto_objects"]) == (definitions, objects)
    assert await _revision(sp) == revision
    assert await _dataset_names(sp) == ["Order"]


async def test_api_sans_droit_de_lire_pas_d_identifiant(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = await _space_citing_carto(sp, app)
    _capabilities(monkeypatch)
    r = await sp.client.put(url, json={"name": "Commande", "confirm": True})
    assert (r.status_code, r.json()["error"]) == (403, "dataset_rename_forbidden")
    assert r.json()["error_args"]["impacts"] == [
        {"kind": "definition", "name": "", "effect": "forbidden", "count": 1},
        {"kind": "carto_object", "name": "", "effect": "forbidden", "count": 1},
    ]
    assert "commande" not in r.text and "FLX-1" not in r.text


async def test_api_objet_verrouille_bloquant(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    url = await _space_citing_carto(sp, app)
    await _commit(app, sp, _lock_flx1)
    revision = await _revision(sp)
    locked = {"kind": "carto_object", "name": "flux/FLX-1", "effect": "locked"}
    for confirm in (False, True):
        r = await sp.client.put(url, json={"name": "Commande", "confirm": confirm})
        assert (r.status_code, r.json()["error"]) == (409, "dataset_rename_locked"), r.text
        assert r.json()["error_args"]["count"] == 1
        assert locked in r.json()["error_args"]["impacts"]
    assert await _revision(sp) == revision
    assert await _dataset_names(sp) == ["Order"]


# --- Ticket F3 (45e2bc79) : le droit sur chaque objet cité est celui de son type -------------
# `flux` n'a pas de type ArchiMate : un objet, clé `cartographie-objet:flux`.

_CARTO_ALL = ("definitions:read", "definitions:write", "cartographie:read", "cartographie:write")
_NOTHING_ON_FLUX = {"cartographie-objet:flux": ()}


def _typed(caps: tuple[str, ...], kinds: dict[str, tuple[str, ...]]) -> CitationRights:
    rights = KindRights((ProfileGrant(frozenset(caps), kinds),))
    return CitationRights.of(set(caps), rights)


def test_type_sans_action_refuse_et_compte_sans_nommer(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    refused = _refused(tmp_path, _typed(_CARTO_ALL, _NOTHING_ON_FLUX))
    assert refused.code == "dataset_rename_forbidden"
    assert refused.details == {"definitions": 0, "carto_objects": 1}
    assert Impact("carto_object", "", "forbidden", count=1) in refused.impacts
    assert not any("FLX" in i.name for i in refused.impacts)


def test_un_seul_type_interdit_parmi_deux_refuse_tout(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    _write(tmp_path, "cartographie/types/lot.schema.yaml", {"title": "Lot", "properties": {
        "donnee": {"type": "string"}}})  # fmt: skip
    _write(tmp_path, "cartographie/types/lot.extend.yaml", {"contraintes": {"donnee": {
        "domaine": "ventes"}}})  # fmt: skip
    _write(tmp_path, "cartographie/objets/lot/lot-1.yaml", {"cle": "LOT-1", "type": "lot",
        "nom": "Lot 1", "proprietes": {"donnee": "Order"}})  # fmt: skip
    refused = _refused(tmp_path, _typed(_CARTO_ALL, _NOTHING_ON_FLUX))
    assert refused.details == {"definitions": 0, "carto_objects": 1}
    assert ("carto_object", "lot/LOT-1", "follows") in _triples(refused.impacts)


def test_sans_reglage_par_type_les_capacites_comme_avant(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    citations = file_find_citations(tmp_path, "ventes", "Order", "Commande")
    listed = check_citations(citations, _typed(_CARTO_ALL, {}), [])
    assert ("carto_object", "flux/FLX-1", "follows") in _triples(listed)
    no_write = ("definitions:read", "definitions:write", "cartographie:read")
    refused = _refused(tmp_path, _typed(no_write, {}))
    assert refused.details == {"definitions": 0, "carto_objects": 1}


def test_modifier_sur_le_type_sans_cartographie_write_suit(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    caps = ("definitions:read", "definitions:write", "cartographie:read")
    rights = _typed(caps, {"cartographie-objet:flux": ("view", "update")})
    citations = file_find_citations(tmp_path, "ventes", "Order", "Commande")
    listed = check_citations(citations, rights, [])
    assert ("carto_object", "flux/FLX-1", "follows") in _triples(listed)


def test_type_interdit_et_objet_verrouille_les_droits_d_abord(tmp_path: Path) -> None:
    _citing_space(tmp_path)
    _lock_flx1(tmp_path)
    refused = _refused(tmp_path, _typed(_CARTO_ALL, _NOTHING_ON_FLUX))
    assert refused.code == "dataset_rename_forbidden"
    # Le même verrou, avec le droit de modifier le type : le refus du verrou.
    locked = _refused(tmp_path, _typed(_CARTO_ALL, {}))
    assert locked.code == "dataset_rename_locked"


async def test_api_type_interdit_refus_rien_d_ecrit_objet_compte(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 1 : 403, le fichier de l'objet est inchangé, l'objet compté sans être nommé."""
    url = await _space_citing_carto(sp, app)
    _capabilities(monkeypatch, *_CARTO_ALL, kinds=_NOTHING_ON_FLUX)
    revision = await _revision(sp)
    before = await _read(app, sp, "cartographie/objets/flux/flx-1.yaml")
    for confirm in (False, True):
        r = await sp.client.put(url, json={"name": "Commande", "confirm": confirm})
        assert (r.status_code, r.json()["error"]) == (403, "dataset_rename_forbidden"), r.text
        assert r.json()["error_args"]["carto_objects"] == 1
        assert {"kind": "carto_object", "name": "", "effect": "forbidden", "count": 1} in r.json()[
            "error_args"
        ]["impacts"]
        assert "FLX-1" not in r.text
    assert await _revision(sp) == revision
    assert await _read(app, sp, "cartographie/objets/flux/flx-1.yaml") == before
    assert await _dataset_names(sp) == ["Order"]


async def test_api_modifier_sur_le_type_sans_cartographie_write_renomme(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 4 : le réglage par type donne « modifier » sans `cartographie:write`."""
    url = await _space_citing_carto(sp, app)
    caps = ("definitions:read", "definitions:write", "cartographie:read")
    _capabilities(monkeypatch, *caps, kinds={"cartographie-objet:flux": ("view", "update")})
    done = await sp.client.put(url, json={"name": "Commande", "confirm": True})
    assert done.status_code == 200, done.text
    flx1 = yaml.safe_load(await _read(app, sp, "cartographie/objets/flux/flx-1.yaml") or "")
    assert flx1["proprietes"]["donnee"] == "Commande"
