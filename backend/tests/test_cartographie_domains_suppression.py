"""Supprimer un élément le retire de son domaine (bug docflow a6cbd7bb, epic f2143af8).

Avant, la suppression d'un modèle, d'une séquence, d'un processus ou d'une décision laissait
son membre dans le fichier du domaine, signalé ensuite comme « introuvable » sur tous les
onglets.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.domains import create_domain, place, read_domains, unplace
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import (
    CartoModelStore,
    DecisionStore,
    ProcessStore,
    SequenceStore,
)
from ossie_studio.themes.format import Reference
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_domains import (
    DMN,
    ELEMENTS,
    MODEL,
    PRC,
    SEQ,
    VENTES,
    _create,
    _domains_of_lists,
    _draft,
    _place,
    _url,
)

DELETE_ROUTES = {
    "carto_modele": "/cartographie/modeles/vue-client",
    "sequence": "/cartographie/sequences/SEQ-COMMANDE",
    "processus": "/cartographie/processus/PRC-PRISE-COMMANDE",
    "decision": "/cartographie/decisions/DMN-REMISE",
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.mark.parametrize("kind", list(DELETE_ROUTES))
async def test_supprimer_un_element_le_retire_de_son_domaine(space: ApiSpace, kind: str) -> None:
    """Critère 2 : l'élément et son membre partent dans la même écriture du brouillon ; les
    trois autres membres restent."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space, "ventes", "Ventes")).status_code == 201
    for element in (MODEL, SEQ, PRC, DMN):
        assert (await _place(space, element, "ventes")).status_code == 200
    deleted = await space.client.delete(f"{space.base}{DELETE_ROUTES[kind]}")
    assert deleted.status_code == 200, deleted.text
    listed = (await space.client.get(_url(space))).json()
    assert listed["problems"] == []
    [ventes] = listed["domains"]
    assert ventes["counts"][kind] == 0
    assert sum(ventes["counts"].values()) == 3


async def test_supprimer_refuse_ne_touche_pas_au_domaine(space: ApiSpace) -> None:
    """Piège 4 : la suppression d'un élément introuvable échoue (404) et le domaine, qui le
    cite, reste tel quel : même écriture, donc rien n'est écrit."""
    forge_edit(
        space,
        {
            **ELEMENTS,
            VENTES: "libelle: Ventes\nmembres:\n- type: sequence\n  id: SEQ-DISPARUE\n"
            "- type: sequence\n  id: SEQ-COMMANDE\n",
        },
    )
    refused = await space.client.delete(f"{space.base}/cartographie/sequences/SEQ-DISPARUE")
    assert refused.status_code == 404, refused.text
    assert await _draft(space) == {}
    listed = (await space.client.get(_url(space))).json()
    assert listed["domains"][0]["counts"]["sequence"] == 2


async def test_supprimer_avec_un_fichier_de_domaine_illisible(space: ApiSpace) -> None:
    """Piège 5 : un fichier de domaine écrit à la main et illisible n'empêche pas la
    suppression ; il n'est pas réécrit (déjà signalé comme problème). Le domaine lisible qui
    rangeait l'élément est mis à jour."""
    forge_edit(
        space,
        {
            **ELEMENTS,
            VENTES: "libelle: Ventes\nmembres:\n- type: sequence\n  id: SEQ-COMMANDE\n",
            "cartographie/domaines/casse.yaml": "libelle: [non ferme\n",
        },
    )
    deleted = await space.client.delete(f"{space.base}/cartographie/sequences/SEQ-COMMANDE")
    assert deleted.status_code == 200, deleted.text
    state = await _draft(space)
    assert state[VENTES] == "modified"
    assert "cartographie/domaines/casse.yaml" not in state
    listed = (await space.client.get(_url(space))).json()
    assert [p["code"] for p in listed["problems"]] == ["carto_domain_unreadable"]
    assert listed["domains"][0]["counts"]["sequence"] == 0


def _seed(root: Path) -> None:
    for path, text in ELEMENTS.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text or "", encoding="utf-8")
    create_domain(root, "ventes", "Ventes")
    for element in (DMN, PRC, SEQ, MODEL):
        place(root, Reference(element["type"], element["id"]), "ventes")


def test_retrait_compare_comme_reference_exists(tmp_path: Path) -> None:
    """Piège 2 : la clé d'une séquence est en majuscules et son fichier en minuscules ;
    `reference_exists` les confond, le retrait aussi. Un membre ne reste pas parce que
    l'appelant a écrit la clé dans l'autre casse ; le fichier garde l'ordre normal."""
    _seed(tmp_path)
    unplace(tmp_path, "sequence", "seq-commande")
    assert (tmp_path / VENTES).read_text(encoding="utf-8") == (
        "libelle: Ventes\nmembres:\n"
        "- type: carto_modele\n  id: vue-client\n"
        "- type: processus\n  id: PRC-PRISE-COMMANDE\n"
        "- type: decision\n  id: DMN-REMISE\n"
    )
    # Un élément qui n'est dans aucun domaine : aucun fichier réécrit.
    before = (tmp_path / VENTES).read_bytes()
    unplace(tmp_path, "sequence", "SEQ-AUTRE")
    assert (tmp_path / VENTES).read_bytes() == before


def test_suppression_par_les_outils_mcp_retire_du_domaine(tmp_path: Path) -> None:
    """Critère 2, côté MCP : les quatre `delete` des magasins de documents retirent aussi
    le membre du domaine."""
    _seed(tmp_path)
    cases = (
        (CartoModelStore(), MODEL, {"slug": "vue-client"}),
        (SequenceStore(), SEQ, {"key": "SEQ-COMMANDE"}),
        (ProcessStore(), PRC, {"key": "PRC-PRISE-COMMANDE"}),
        (DecisionStore(), DMN, {"key": "DMN-REMISE"}),
    )
    for store, element, identity in cases:
        store.delete(tmp_path, Location(element["type"], identity, None))
        found = read_domains(tmp_path).domains[0]
        assert Reference(element["type"], element["id"]) not in found.members
    assert read_domains(tmp_path).domains[0].members == ()


_GONE = (
    "libelle: Ventes\nmembres:\n- type: sequence\n  id: SEQ-DISPARUE\n"
    "- type: sequence\n  id: SEQ-COMMANDE\n"
)


async def test_lire_ne_retire_jamais_un_membre_introuvable(space: ApiSpace) -> None:
    """Piège 1 : un membre introuvable peut exister dans une autre branche ou un autre
    brouillon. Lire les domaines et les quatre listes le signale, sans rien écrire."""
    forge_edit(space, {**ELEMENTS, VENTES: _GONE})
    for _ in range(2):
        listed = (await space.client.get(_url(space))).json()
        assert [p["code"] for p in listed["problems"]] == ["carto_domain_member_missing"]
        await _domains_of_lists(space)
    assert await _draft(space) == {}
    assert listed["domains"][0]["counts"]["sequence"] == 2


async def test_retirer_un_membre_introuvable_par_la_route_de_rattachement(
    space: ApiSpace,
) -> None:
    """« Retirer du domaine » : la route de rattachement avec `domain` nul retire le membre
    introuvable, et lui seul ; le problème disparaît."""
    forge_edit(space, {**ELEMENTS, VENTES: _GONE})
    removed = await _place(space, {"type": "sequence", "id": "SEQ-DISPARUE"}, None)
    assert removed.status_code == 200, removed.text
    assert await _draft(space) == {VENTES: "modified"}
    listed = (await space.client.get(_url(space))).json()
    assert listed["problems"] == []
    assert listed["domains"][0]["counts"]["sequence"] == 1
    assert (await _domains_of_lists(space))["sequence:SEQ-COMMANDE"] == "ventes"
