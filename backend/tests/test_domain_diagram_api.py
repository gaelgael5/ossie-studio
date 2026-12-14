"""Diagramme entité-relation d'un domaine, servi par l'API (tickets docflow ca36a0b8 et
5d908702, epic dfd37035) : le texte et l'annexe « par référence » sont générés depuis le
domaine tel que l'API l'écrit ; le contenu de chaque entité vient du JSON Schema de son
dataset (`/diagram/schema`), que le délégué `schemaResolver` du composant demande ; et
`revision` dit quand ce que le diagramme montre a changé. Mêmes droits que la lecture du
domaine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_documentation_copies import _as
from tests.test_domain_diagram import GOLDEN


def _dataset(
    name: str, fields: list[tuple[str, str]], primary_key: list[str], consultable: bool = True
) -> dict[str, Any]:
    return {
        "name": name,
        "consultable": consultable,
        "source": f"ventes.public.{name.lower()}" if consultable else "",
        "fields": [{"name": n, "expression": n, "datatype": t} for n, t in fields],
        "primary_key": primary_key,
    }


COMMANDE = _dataset("Commande", [("id", "Integer"), ("client", "String")], ["id"])


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    """Le domaine `catalogue` du fichier d'or : trois datasets, deux relationships."""
    space = await make_api_space(client, app, tmp_path)
    api = f"{space.base}/domains"
    assert (await space.client.post(api, json={"name": "catalogue"})).status_code == 201
    for body in (
        _dataset(
            "Article",
            [
                ("id", "Integer"),
                ("commande_id", "Integer"),
                ("pays", "String"),
                ("canal", "String"),
            ],
            ["id"],
        ),
        COMMANDE,
        _dataset(
            "Prix",
            [("pays", "String"), ("canal", "String"), ("montant", "Decimal")],
            ["pays", "canal"],
        ),
    ):
        created = await space.client.post(f"{api}/catalogue/datasets", json=body)
        assert created.status_code == 201, created.text
    for name, target, from_columns, to_columns in (
        ("article_commande", "Commande", ["commande_id"], ["id"]),
        ("article_prix", "Prix", ["pays", "canal"], ["pays", "canal"]),
    ):
        linked = await space.client.post(
            f"{api}/catalogue/relationships",
            json={
                "name": name,
                "from_dataset": "Article",
                "to_dataset": target,
                "from_columns": from_columns,
                "to_columns": to_columns,
            },
        )
        assert linked.status_code == 201, linked.text
    return space


def _api(sp: ApiSpace, rest: str = "") -> str:
    return f"{sp.base}/domains/catalogue{rest}"


async def _diagram(sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.get(_api(sp, "/diagram"))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _schema(sp: ApiSpace, key: str) -> dict[str, Any]:
    r = await sp.client.get(_api(sp, "/diagram/schema"), params={"cle": key})
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_trois_entites_deux_relations(sp: ApiSpace) -> None:
    """Critère 1 du ticket ca36a0b8 : le texte servi est celui du fichier d'or, que le
    parseur du composant et Mermaid relisent ; chaque entité référence son dataset."""
    body = await _diagram(sp)
    assert body["mermaid"] == (GOLDEN / "catalogue.mmd").read_text("utf-8")
    assert body["entities"] == [
        {
            "id": name,
            "domain": "catalogue",
            "dataset": name,
            "consultable": True,
            "key": f"catalogue/{name}",
            "found": True,
            "place": name,
        }
        for name in ("Article", "Commande", "Prix")
    ]
    assert body["extend"] == {
        "version": 1,
        "items": {
            name: {
                "contenu": "reference",
                "reference": {"cle": f"catalogue/{name}", "type": "dataset", "nom": name},
            }
            for name in ("Article", "Commande", "Prix")
        },
    }
    assert [(rel["kind"], rel["name"]) for rel in body["relations"]] == [
        ("relationship", "article_commande"),
        ("relationship", "article_prix"),
    ]
    assert body["skipped"] == []
    # Chaque relation servie est écrite dans le texte sous son identifiant.
    for rel in body["relations"]:
        assert f"  %% @{rel['id']}\n" in body["mermaid"]
    # Deux lectures de suite : mêmes identifiants (la sélection survit au rechargement) et
    # même empreinte.
    assert await _diagram(sp) == body


async def test_le_contenu_d_une_entite_vient_du_schema_de_son_dataset(sp: ApiSpace) -> None:
    """Critère 1 du ticket 5d908702, côté serveur : la clé portée par l'annexe rend le JSON
    Schema du dataset, colonnes à jour."""
    body = await _diagram(sp)
    key = body["extend"]["items"]["Article"]["reference"]["cle"]
    schema = await _schema(sp, key)
    assert schema["title"] == "Article" and schema["type"] == "object"
    assert schema["properties"] == {
        "id": {"type": "integer", "x-ossie-type": "Integer", "x-keys": ["PK"]},
        "commande_id": {"type": "integer", "x-ossie-type": "Integer", "x-keys": ["FK"]},
        "pays": {"type": "string", "x-ossie-type": "String", "x-keys": ["FK"]},
        "canal": {"type": "string", "x-ossie-type": "String", "x-keys": ["FK"]},
    }
    # L'ordre des colonnes est celui du dataset (un objet JSON garde l'ordre d'écriture).
    assert list(schema["properties"]) == ["id", "commande_id", "pays", "canal"]


async def test_une_colonne_ajoutee_change_l_empreinte_et_le_schema(sp: ApiSpace) -> None:
    """Critère 2 du ticket 5d908702, côté serveur : un dataset modifié ailleurs change
    `revision` (l'écran dit « le modèle a changé ») sans changer le texte ; le schéma relu
    porte la nouvelle colonne."""
    before = await _diagram(sp)
    added = {"name": "canal", "expression": "canal", "datatype": "String"}
    changed = {**COMMANDE, "fields": [*COMMANDE["fields"], added]}
    saved = await sp.client.put(_api(sp, "/datasets/Commande"), json=changed)
    assert saved.status_code == 200, saved.text
    after = await _diagram(sp)
    assert after["revision"] != before["revision"]
    assert {k: v for k, v in after.items() if k != "revision"} == {
        k: v for k, v in before.items() if k != "revision"
    }
    schema = await _schema(sp, "catalogue/Commande")
    assert list(schema["properties"]) == ["id", "client", "canal"]
    assert schema["properties"]["canal"] == {"type": "string", "x-ossie-type": "String"}


async def test_reference_cassee(sp: ApiSpace) -> None:
    """Critère 3 du ticket 5d908702, côté serveur : un dataset retiré ne se résout plus
    (le composant affiche alors son avertissement), les autres se résolvent toujours."""
    removed = await sp.client.delete(_api(sp, "/datasets/Commande"))
    assert removed.status_code == 204, removed.text
    for key in (
        "catalogue/Commande",  # retiré du domaine
        "catalogue/Absent",
        "autre/Article",  # la clé d'un autre domaine n'est pas résolue ici
        "Article",  # pas une clé de dataset
        "",
    ):
        r = await sp.client.get(_api(sp, "/diagram/schema"), params={"cle": key})
        assert (r.status_code, r.json()["error"]) == (404, "domain_dataset_not_found"), key
    assert (await _schema(sp, "catalogue/Article"))["title"] == "Article"
    # Sans clé : la requête est refusée, pas une erreur du serveur.
    assert (await sp.client.get(_api(sp, "/diagram/schema"))).status_code == 422


async def test_dataset_virtuel_ajoute_puis_dataset_retire(sp: ApiSpace) -> None:
    """Critères 3 et 4 du ticket ca36a0b8, côté texte : un dataset ajouté apparaît sans
    changer les identifiants des autres ; un dataset retiré emporte son entité et ses
    relations."""
    before = await _diagram(sp)
    virtual = _dataset("Brouillon de prix", [("id", "Integer")], ["id"], consultable=False)
    created = await sp.client.post(_api(sp, "/datasets"), json=virtual)
    assert created.status_code == 201, created.text
    body = await _diagram(sp)
    assert body["entities"] == [
        *before["entities"],
        {
            "id": "Brouillon_de_prix",
            "domain": "catalogue",
            "dataset": "Brouillon de prix",
            "consultable": False,
            "key": "catalogue/Brouillon de prix",
            "found": True,
            "place": "Brouillon de prix",
        },
    ]
    # Un dataset virtuel est marqué dans son libellé, dans le texte comme dans son schéma.
    assert '  Brouillon_de_prix["Brouillon de prix (virtuel)"]\n' in body["mermaid"]
    schema = await _schema(sp, "catalogue/Brouillon de prix")
    assert schema["title"] == "Brouillon de prix (virtuel)"
    assert body["relations"] == before["relations"]
    assert body["revision"] != before["revision"]

    removed = await sp.client.delete(_api(sp, "/datasets/Commande"))
    assert removed.status_code == 204, removed.text
    body = await _diagram(sp)
    assert [e["dataset"] for e in body["entities"]] == ["Article", "Prix", "Brouillon de prix"]
    assert [rel["name"] for rel in body["relations"]] == ["article_prix"]
    assert "Commande" not in body["mermaid"] and "article_commande" not in body["mermaid"]
    assert "Commande" not in body["extend"]["items"]
    # L'identifiant de la relation restante n'a pas changé.
    assert body["relations"] == [before["relations"][1]]
    # La colonne de la relationship retirée n'est plus une clé étrangère.
    article = await _schema(sp, "catalogue/Article")
    assert "x-keys" not in article["properties"]["commande_id"]


async def test_domaine_vide_et_domaine_inconnu(sp: ApiSpace) -> None:
    """Critère 5 du ticket ca36a0b8 : aucun dataset → l'en-tête seul, sans erreur."""
    assert (await sp.client.post(f"{sp.base}/domains", json={"name": "vide"})).status_code == 201
    r = await sp.client.get(f"{sp.base}/domains/vide/diagram")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body.pop("revision")) == 16
    assert body == {
        "mermaid": "erDiagram\n",
        "extend": {"version": 1, "items": {}},
        "entities": [],
        "relations": [],
        "skipped": [],
    }
    for rest in ("/diagram", "/diagram/schema?cle=absent/x"):
        r = await sp.client.get(f"{sp.base}/domains/absent{rest}")
        assert (r.status_code, r.json()["error"]) == (404, "domain_not_found"), rest


async def test_memes_droits_que_la_lecture_du_domaine(sp: ApiSpace, app: FastAPI) -> None:
    """Sans `curation:read` : refus, comme pour le domaine. Avec : la lecture passe le
    contrôle des droits — le domaine de ce test vit dans le brouillon de l'administrateur,
    une autre personne ne l'y voit donc pas (404, et non 403), sur les trois routes."""
    for email, capabilities, expected in (
        ("sans@example.org", ["spaces:read", "sources:read"], 403),
        ("lecture@example.org", ["spaces:read", "curation:read"], 404),
    ):
        person = await _as(app, email, capabilities)
        try:
            for rest in ("", "/diagram", "/diagram/schema?cle=catalogue/Article"):
                r = await person.get(_api(sp, rest))
                assert r.status_code == expected, (email, rest, r.text)
            if expected == 404:
                assert r.json()["error"] == "domain_not_found"
        finally:
            await person.aclose()
