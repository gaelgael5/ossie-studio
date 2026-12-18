"""Texte intégral des objets de la cartographie (Gael, 18/12/2026) : « les propriétés
descriptions [sont] indexées en fulltext et les propriétés [peuvent] être cochées pour être
indexées ».

La documentation d'un objet est toujours cherchée ; une propriété ajoutée l'est quand son
schéma porte `x-indexed: true`, ou, sans ce mot-clé, quand elle se saisit sur plusieurs lignes
(`x-multiline`). La recherche globale et la liste des objets (route `objets/contenu`) trouvent
un objet par ce texte ; un objet que la personne ne peut pas voir ne l'est jamais par lui.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.summary import (
    TEXT_MAX,
    indexed_properties,
    is_indexed,
    searchable_texts,
)
from ossie_studio.global_search.catalog import forget_catalogs
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import READ, SRV, _profile, _team_member
from tests.test_kind_rights_cartographie import _as as _team_client

# Une boutique en ligne : des produits, décrits, et des serveurs qu'on peut ne pas voir.
FILES: dict[str, str | None] = {
    "cartographie/types/produit.schema.yaml": (
        "title: Produit\ntype: object\nproperties:\n"
        "  notice:\n    type: string\n    x-multiline: true\n"
        "  remarques:\n    type: string\n    x-multiline: true\n    x-indexed: false\n"
        "  marque:\n    type: string\n    x-indexed: true\n"
        "  rayon:\n    type: string\n"
    ),
    "cartographie/types/serveur.schema.yaml": "title: Serveur\nx-archimate: Node\ntype: object\n",
    "cartographie/objets/produit/prd-lampe.yaml": (
        "cle: PRD-LAMPE\ntype: produit\nnom: Lampe de bureau\n"
        "documentation: Ampoule **halogène** fournie.\n"
        "proprietes:\n  notice: Brancher sur une prise murale.\n"
        "  remarques: Fragile au transport.\n  marque: Globex\n  rayon: Luminaires\n"
    ),
    "cartographie/objets/produit/prd-chaise.yaml": (
        "cle: PRD-CHAISE\ntype: produit\nnom: Chaise pliante\n"
    ),
    "cartographie/objets/serveur/srv-1.yaml": (
        "cle: SRV-1\ntype: serveur\nnom: Stock principal\ndocumentation: Salle halogène.\n"
    ),
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    forget_catalogs()
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, FILES)
    return api_space


async def _global(client: AsyncClient, space: ApiSpace, q: str) -> list[str]:
    response = await client.get(f"{space.base}/recherche", params={"q": q})
    assert response.status_code == 200, response.text
    return [r["name"] for s in response.json()["sections"] for r in s["results"]]


async def _content(client: AsyncClient, space: ApiSpace, q: str) -> list[str]:
    response = await client.get(f"{space.base}/cartographie/objets/contenu", params={"q": q})
    assert response.status_code == 200, response.text
    refs: list[str] = response.json()["refs"]
    return refs


def test_la_regle_de_la_case() -> None:
    """Multiligne : cochée d'office ; `x-indexed` l'emporte dans les deux sens."""
    assert is_indexed({"type": "string", "x-multiline": True})
    assert not is_indexed({"type": "string", "x-multiline": True, "x-indexed": False})
    assert is_indexed({"type": "integer", "x-indexed": True})
    assert not is_indexed({"type": "string"})
    assert not is_indexed("pas un schéma")
    props: dict[str, Any] = {"a": {"x-multiline": True}, "b": {}, "c": {"x-indexed": True}}
    assert indexed_properties(props) == ["a", "c"]


def test_le_texte_garde_par_l_index() -> None:
    """La documentation et chaque valeur simple ; ni booléen, ni objet ; borné."""
    values: dict[str, Any] = {"n": 3, "l": ["a", "b", {"x": 1}], "b": True, "o": {"x": 1}}
    texts = searchable_texts("  Une doc  ", {**values, "v": "", "long": "x" * 30_000})
    assert texts == {"documentation": "Une doc", "n": "3", "l": "a b", "long": "x" * TEXT_MAX}


async def test_la_recherche_globale_lit_le_contenu(space: ApiSpace) -> None:
    """Trouvé par sa documentation (sans casse ni accents), par une propriété multiligne ou
    cochée ; pas par une propriété décochée ou non cochée."""
    assert await _global(space.client, space, "halogene") == ["Lampe de bureau", "Stock principal"]
    assert await _global(space.client, space, "prise murale") == ["Lampe de bureau"]
    assert await _global(space.client, space, "globex") == ["Lampe de bureau"]
    assert await _global(space.client, space, "fragile") == []
    assert await _global(space.client, space, "luminaires") == []
    found = await space.client.get(f"{space.base}/recherche", params={"q": "globex"})
    assert found.json()["best"]["match"] == "content"


async def test_la_liste_des_objets_cherche_dans_le_contenu(space: ApiSpace) -> None:
    """La route de la liste rend les références trouvées, opérateurs compris."""
    assert await _content(space.client, space, "halogène") == [
        "produit/PRD-LAMPE",
        "serveur/SRV-1",
    ]
    assert await _content(space.client, space, "halogene & !salle") == ["produit/PRD-LAMPE"]
    assert await _content(space.client, space, "fragile") == []
    assert await _content(space.client, space, "") == []


async def test_cocher_une_case_suffit(space: ApiSpace) -> None:
    """Le réglage vit dans le type : le cocher fait chercher la propriété, sans réécrire
    les objets."""
    forge_edit(
        space,
        {
            "cartographie/types/produit.schema.yaml": (
                "title: Produit\ntype: object\nproperties:\n"
                "  rayon:\n    type: string\n    x-indexed: true\n"
            )
        },
    )
    assert await _content(space.client, space, "luminaires") == ["produit/PRD-LAMPE"]


async def test_un_objet_ferme_n_est_pas_trouve_par_son_contenu(
    app: FastAPI, space: ApiSpace
) -> None:
    """Sans le droit de voir les Serveurs : le serveur reste trouvé par son nom, jamais par
    sa documentation."""
    await _team_member(app, "ana@example.org", await _profile(app, READ, {SRV: []}))
    async with _team_client(app, "ana@example.org") as ana:
        assert await _global(ana, space, "halogene") == ["Lampe de bureau"]
        assert await _global(ana, space, "stock principal") == ["Stock principal"]
        assert await _content(ana, space, "halogene") == ["produit/PRD-LAMPE"]
