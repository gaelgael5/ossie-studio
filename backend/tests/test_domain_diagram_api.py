"""Diagramme entité-relation d'un domaine, servi par l'API (ticket docflow ca36a0b8, epic
dfd37035) : le texte est généré depuis le domaine tel que l'API l'écrit, avec les droits de
lecture du domaine. Le composant `<urban-class>` n'est pas encore publié : rien ne l'appelle
encore à l'écran.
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
        "source": f"logistique.public.{name.lower()}" if consultable else "",
        "fields": [{"name": n, "expression": n, "datatype": t} for n, t in fields],
        "primary_key": primary_key,
    }


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    """Le domaine `expedition` du fichier d'or : trois datasets, deux relationships."""
    space = await make_api_space(client, app, tmp_path)
    api = f"{space.base}/domains"
    assert (await space.client.post(api, json={"name": "expedition"})).status_code == 201
    for body in (
        _dataset(
            "Colis",
            [("id", "Integer"), ("commande_id", "Integer"), ("pays", "String"), ("mode", "String")],
            ["id"],
        ),
        _dataset("Commande", [("id", "Integer"), ("client", "String")], ["id"]),
        _dataset(
            "Tarif", [("pays", "String"), ("mode", "String"), ("prix", "Decimal")], ["pays", "mode"]
        ),
    ):
        created = await space.client.post(f"{api}/expedition/datasets", json=body)
        assert created.status_code == 201, created.text
    for name, target, from_columns, to_columns in (
        ("colis_commande", "Commande", ["commande_id"], ["id"]),
        ("colis_tarif", "Tarif", ["pays", "mode"], ["pays", "mode"]),
    ):
        linked = await space.client.post(
            f"{api}/expedition/relationships",
            json={
                "name": name,
                "from_dataset": "Colis",
                "to_dataset": target,
                "from_columns": from_columns,
                "to_columns": to_columns,
            },
        )
        assert linked.status_code == 201, linked.text
    return space


def _api(sp: ApiSpace, rest: str = "") -> str:
    return f"{sp.base}/domains/expedition{rest}"


async def test_trois_entites_deux_relations(sp: ApiSpace) -> None:
    """Critère 1 : le texte servi est celui du fichier d'or, que Mermaid relit."""
    r = await sp.client.get(_api(sp, "/diagram"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mermaid"] == (GOLDEN / "expedition.mmd").read_text("utf-8")
    assert body["entities"] == [
        {"id": "Colis", "dataset": "Colis", "consultable": True},
        {"id": "Commande", "dataset": "Commande", "consultable": True},
        {"id": "Tarif", "dataset": "Tarif", "consultable": True},
    ]
    assert [rel["relationship"] for rel in body["relations"]] == ["colis_commande", "colis_tarif"]
    assert body["skipped"] == []
    # Chaque relation servie est écrite dans le texte sous son identifiant.
    for rel in body["relations"]:
        assert f"  %% @{rel['id']}\n" in body["mermaid"]
    # Deux lectures de suite : mêmes identifiants (la sélection survit au rechargement).
    again = (await sp.client.get(_api(sp, "/diagram"))).json()
    assert again == body


async def test_dataset_virtuel_ajoute_puis_dataset_retire(sp: ApiSpace) -> None:
    """Critères 3 et 4, côté texte : un dataset ajouté apparaît sans changer les
    identifiants des autres ; un dataset retiré emporte son entité et ses relations."""
    before = (await sp.client.get(_api(sp, "/diagram"))).json()
    virtual = _dataset("Brouillon de tarif", [("id", "Integer")], ["id"], consultable=False)
    created = await sp.client.post(_api(sp, "/datasets"), json=virtual)
    assert created.status_code == 201, created.text
    body = (await sp.client.get(_api(sp, "/diagram"))).json()
    assert body["entities"] == [
        *before["entities"],
        {"id": "Brouillon_de_tarif", "dataset": "Brouillon de tarif", "consultable": False},
    ]
    assert (
        '  Brouillon_de_tarif["Brouillon de tarif"] {\n    Integer id PK\n  }\n' in body["mermaid"]
    )
    assert body["relations"] == before["relations"]

    removed = await sp.client.delete(_api(sp, "/datasets/Commande"))
    assert removed.status_code == 204, removed.text
    body = (await sp.client.get(_api(sp, "/diagram"))).json()
    assert [e["dataset"] for e in body["entities"]] == ["Colis", "Tarif", "Brouillon de tarif"]
    assert [rel["relationship"] for rel in body["relations"]] == ["colis_tarif"]
    assert "Commande" not in body["mermaid"] and "colis_commande" not in body["mermaid"]
    # L'identifiant de la relation restante n'a pas changé.
    assert body["relations"] == [before["relations"][1]]
    # La colonne de la relationship retirée n'est plus une clé étrangère.
    assert "    Integer commande_id\n" in body["mermaid"]


async def test_domaine_vide_et_domaine_inconnu(sp: ApiSpace) -> None:
    """Critère 5 : aucun dataset → l'en-tête seul, sans erreur."""
    assert (await sp.client.post(f"{sp.base}/domains", json={"name": "vide"})).status_code == 201
    r = await sp.client.get(f"{sp.base}/domains/vide/diagram")
    assert r.status_code == 200, r.text
    assert r.json() == {"mermaid": "erDiagram\n", "entities": [], "relations": [], "skipped": []}
    r = await sp.client.get(f"{sp.base}/domains/absent/diagram")
    assert (r.status_code, r.json()["error"]) == (404, "domain_not_found")


async def test_memes_droits_que_la_lecture_du_domaine(sp: ApiSpace, app: FastAPI) -> None:
    """Sans `curation:read` : refus, comme pour le domaine. Avec : la lecture passe le
    contrôle des droits — le domaine de ce test vit dans le brouillon de l'administrateur,
    une autre personne ne l'y voit donc pas (404, et non 403), sur les deux routes."""
    for email, capabilities, expected in (
        ("sans@example.org", ["spaces:read", "sources:read"], 403),
        ("lecture@example.org", ["spaces:read", "curation:read"], 404),
    ):
        person = await _as(app, email, capabilities)
        try:
            for rest in ("", "/diagram"):
                r = await person.get(_api(sp, rest))
                assert r.status_code == expected, (email, rest, r.text)
            if expected == 404:
                assert r.json()["error"] == "domain_not_found"
        finally:
            await person.aclose()
