"""Fichiers d'un domaine, par l'API, le brouillon et la publication (ticket docflow
8962ed8d). Les règles du rangement lui-même sont dans `tests/test_domain_files.py` ;
ici, ce que la personne voit : la même réponse d'API qu'avant, ses fichiers dans les
changements à publier, la publication, et les refus de lecture."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import (
    ApiSpace,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _dataset(name: str, source: str, *fields: str, consultable: bool = True) -> dict[str, Any]:
    return {
        "name": name,
        "consultable": consultable,
        "source": source if consultable else "",
        "description": f"Le dataset {name}.",
        "fields": [{"name": f, "expression": f, "datatype": "Integer"} for f in fields],
    }


async def _ventes(sp: ApiSpace, name: str = "ventes") -> str:
    """Le domaine du critère 1 (deux datasets consultables et une relation), plus un
    dataset virtuel, une référence et une métrique. Rend l'adresse du domaine."""
    api = f"{sp.base}/domains"
    created = await sp.client.post(
        api, json={"name": name, "label": "Ventes", "description": "Les ventes."}
    )
    assert created.status_code == 201, created.text
    for body in (
        _dataset("Client web", "crm.client", "id"),
        _dataset("Commande", "crm.commande", "id", "client_id"),
        _dataset("Panier", "", "client", consultable=False),
    ):
        r = await sp.client.post(f"{api}/{name}/datasets", json=body)
        assert r.status_code == 201, r.text
    relation = {
        "name": "commande_client",
        "from_dataset": "Commande",
        "to_dataset": "Client web",
        "from_columns": ["client_id"],
        "to_columns": ["id"],
    }
    assert (await sp.client.post(f"{api}/{name}/relationships", json=relation)).status_code == 201
    reference = {
        "name": "panier_client",
        "from_dataset": "Panier",
        "field": "client",
        "to_dataset": "Client web",
    }
    assert (await sp.client.post(f"{api}/{name}/references", json=reference)).status_code == 201
    metric = {"name": "nb", "datasets": ["Commande"], "expression": "COUNT(*)"}
    assert (await sp.client.post(f"{api}/{name}/metrics", json=metric)).status_code == 201
    return f"{api}/{name}"


async def _draft_paths(sp: ApiSpace) -> dict[str, str]:
    draft = (await sp.client.get(f"{sp.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


VENTES_FILES = [
    "domaines/ventes.client-web.dataset.yaml",
    "domaines/ventes.client-web.extend.yaml",
    "domaines/ventes.commande.dataset.yaml",
    "domaines/ventes.commande.extend.yaml",
    "domaines/ventes.domain.yaml",
    "domaines/ventes.panier.extend.yaml",
    "domaines/ventes.panier.vdataset.yaml",
]


async def test_brouillon_validation_et_publication(sp: ApiSpace, app: FastAPI) -> None:
    """Critères 1, 4 et 15 : les fichiers du domaine sont les changements à publier, la
    validation ne bloque pas, la publication les pousse, et l'API rend le même domaine
    avant et après."""
    domain = await _ventes(sp)
    assert await _draft_paths(sp) == dict.fromkeys(VENTES_FILES, "created")
    before = (await sp.client.get(domain)).json()
    assert [d["name"] for d in before["datasets"]] == ["Client web", "Commande", "Panier"]
    assert (before["consultable"], before["virtual"], before["metric_count"]) == (2, 1, 1)
    assert [r["name"] for r in before["relationships"]] == ["commande_client"]
    assert [r["name"] for r in before["references"]] == ["panier_client"]
    assert [(m["name"], m["datasets"]) for m in before["metrics"]] == [("nb", ["Commande"])]
    assert before["warnings"] == []

    await set_credential(app, sp)
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    readiness = await sp.client.get(f"{sp.base}/draft/readiness")
    assert readiness.status_code == 200, readiness.text
    assert readiness.json()["reasons"] == []
    log = (await sp.client.get(f"{sp.base}/draft/validation")).json()
    assert [e for e in log["entries"] if e["blocking"]] == []

    published = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "ventes"})
    assert published.status_code == 200, published.text
    for path in VENTES_FILES:
        assert forge_read(sp, path) is not None, path
    assert forge_read(sp, "domaines/ventes.ossie.yaml") is None
    assert await _draft_paths(sp) == {}
    # Relu depuis la branche publiée : le même domaine.
    assert (await sp.client.get(domain)).json() == before

    # Critère 11 : modifier un seul dataset ne met que ses fichiers dans le brouillon.
    edited = _dataset("Commande", "crm.commande", "id", "client_id")
    edited["fields"] = [
        {"name": "id", "expression": "id", "datatype": "String", "previous": "id"},
        {"name": "client_id", "expression": "client_id", "datatype": "Integer",
         "previous": "client_id"},
    ]  # fmt: skip
    edited["description"] = "Une commande passée par un client."
    r = await sp.client.put(f"{domain}/datasets/Commande", json=edited)
    assert r.status_code == 200, r.text
    assert await _draft_paths(sp) == {
        "domaines/ventes.commande.dataset.yaml": "modified",
        "domaines/ventes.commande.extend.yaml": "modified",
    }

    # Critère 9 : retirer un dataset retire ses fichiers et ses liens.
    assert (await sp.client.delete(f"{domain}/datasets/Client web")).status_code == 204
    paths = await _draft_paths(sp)
    assert paths["domaines/ventes.client-web.dataset.yaml"] == "deleted"
    assert paths["domaines/ventes.client-web.extend.yaml"] == "deleted"
    assert paths["domaines/ventes.domain.yaml"] == "modified"
    detail = (await sp.client.get(domain)).json()
    assert [d["name"] for d in detail["datasets"]] == ["Commande", "Panier"]
    assert detail["relationships"] == [] and detail["references"] == []


async def test_domaine_sans_dataset_liste_et_ouvert(sp: ApiSpace) -> None:
    """Critère 3."""
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "vide"})).status_code == 201
    assert await _draft_paths(sp) == {"domaines/vide.domain.yaml": "created"}
    assert [d["name"] for d in (await sp.client.get(api)).json()["domains"]] == ["vide"]
    detail = await sp.client.get(f"{api}/vide")
    assert detail.status_code == 200, detail.text
    assert detail.json()["datasets"] == [] and detail.json()["warnings"] == []


async def test_supprimer_un_domaine_ne_touche_pas_son_voisin(sp: ApiSpace) -> None:
    """Critère 10 : `ventes` et `ventes-b2b`."""
    await _ventes(sp)
    voisin = await _ventes(sp, "ventes-b2b")
    kept = (await sp.client.get(voisin)).json()
    assert (await sp.client.delete(f"{sp.base}/domains/ventes")).status_code == 204
    paths = await _draft_paths(sp)
    assert sorted(paths) == [p.replace("ventes.", "ventes-b2b.") for p in VENTES_FILES]
    assert (await sp.client.get(voisin)).json() == kept
    assert (await sp.client.get(f"{sp.base}/domains/ventes")).status_code == 404
    listed = (await sp.client.get(f"{sp.base}/domains")).json()["domains"]
    assert [d["name"] for d in listed] == ["ventes-b2b"]


async def test_anciens_fichiers_ignores(sp: ApiSpace) -> None:
    """Critère 14 : aucun domaine listé à partir d'eux, pas d'erreur ; un domaine du
    même nom se crée à côté."""
    forge_edit(
        sp,
        {
            "domaines/ventes.ossie.yaml": "version: '0.1.1'\nsemantic_model: 3\n",
            "domaines/ventes.virtuel.ossie.yaml": "version: '0.1.1'\nsemantic_model: []\n",
            "domaines/ventes.extend.yaml": "version: 1\nname: ventes\ndatasets: {A: {}}\n",
        },
    )
    api = f"{sp.base}/domains"
    listed = await sp.client.get(api)
    assert (listed.status_code, listed.json()) == (200, {"domains": []})
    assert (await sp.client.get(f"{api}/ventes")).status_code == 404
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    detail = (await sp.client.get(f"{api}/ventes")).json()
    assert detail["datasets"] == [] and detail["warnings"] == []
    assert await _draft_paths(sp) == {"domaines/ventes.domain.yaml": "created"}


async def test_fichiers_ecrits_a_la_main_refuses_ou_signales(sp: ApiSpace, app: FastAPI) -> None:
    """Critères 8, 12 et 13 à l'écran et à la publication : le refus nomme la règle et
    les fichiers ; une extension sans dataset avertit sans bloquer."""
    domain = await _ventes(sp)
    await set_credential(app, sp)
    assert (
        await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "ventes"})
    ).status_code == 200
    commande = forge_read(sp, "domaines/ventes.commande.dataset.yaml") or ""

    # Critère 13 : une extension sans fichier de dataset.
    forge_edit(sp, {"domaines/ventes.fantome.extend.yaml": "version: 1\nderived: true\n"})
    detail = await sp.client.get(domain)
    assert detail.status_code == 200, detail.text
    assert detail.json()["warnings"] == ["extend_orphan_dataset:ventes.fantome.extend.yaml"]

    # Critère 8 : les deux natures pour un même nom.
    forge_edit(sp, {"domaines/ventes.commande.vdataset.yaml": commande})
    refused = await sp.client.get(domain)
    assert (refused.status_code, refused.json()["error"]) == (400, "dataset_file_duplicate")
    assert refused.json()["error_args"]["detail"] == (
        "ventes.commande.dataset.yaml, ventes.commande.vdataset.yaml"
    )
    # Le domaine reste listé, avec le motif.
    [listed] = (await sp.client.get(f"{sp.base}/domains")).json()["domains"]
    assert listed["warnings"] == [
        "dataset_file_duplicate:ventes.commande.dataset.yaml, ventes.commande.vdataset.yaml"
    ]

    # Critère 12 : un fichier de dataset qui porte une relation.
    with_relation = commande.replace(
        "  name: ventes\n",
        "  name: ventes\n  relationships:\n  - name: r\n    from: Commande\n    to: Commande\n"
        "    from_columns: [id]\n    to_columns: [id]\n",
    )
    assert with_relation != commande
    forge_edit(
        sp,
        {
            "domaines/ventes.commande.vdataset.yaml": None,
            "domaines/ventes.commande.dataset.yaml": with_relation,
        },
    )
    refused = await sp.client.get(domain)
    assert (refused.status_code, refused.json()["error"]) == (400, "dataset_document_links")
    assert refused.json()["error_args"]["detail"] == "ventes.commande.dataset.yaml : relationships"
