"""Création bloquée d'un type, pour une relation tracée dans un modèle (ticket F4, 84012b2c).

Le verrou « création bloquée » d'un type (ticket 77515264) refuse la création depuis la
fiche. Tracer la relation dans un modèle ArchiMate, puis enregistrer, est une création
aussi : même refus, rien n'est écrit. Poser, déplacer ou retirer un nœud, ou modifier une
relation existante du type, restent libres.

Jeu de test : l'espace de `test_cartographie_models` (boutique en ligne), dont le type de
relation `acces` reçoit le verrou."""

from __future__ import annotations

from typing import Any

from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_model_generated_keys import _drawn, _relation, _save
from tests.test_cartographie_models import _draft_paths, _saved_form, _url, space  # noqa: F401

BLOCKED = {"cartographie/types/acces.extend.yaml": "verrous:\n  creation_bloquee: true\n"}
# Un second type de relation, sans verrou : une association relie tout.
ASSOCIATION = {
    "cartographie/types/association.schema.yaml": (
        "title: Association\nx-archimate: Association\ntype: object\n"
    )
}


def _refused(answer: Any, key: str) -> None:
    assert answer.status_code == 403, answer.text
    assert answer.json()["error"] == "carto_model_relation_refused"
    assert answer.json()["error_args"]["reason"] == "type_creation_blocked"
    assert answer.json()["error_args"]["key"] == key


async def test_relation_tracee_d_un_type_a_creation_bloquee_refusee(space: ApiSpace) -> None:  # noqa: F811
    """Critère 1 : refusée comme sur la fiche ; ni la relation, ni le modèle, ni son
    graphique ne sont écrits."""
    forge_edit(space, BLOCKED)
    card = await space.client.post(
        f"{space.base}/cartographie/objets",
        json={
            "key": "REL-0",
            "type": "acces",
            "name": "Écrit",
            "source": "application/APP-BOUTIQUE",
            "target": "document-metier/OBJ-COMMANDE",
        },
    )
    assert (card.status_code, card.json()["error"]) == (403, "carto_type_creation_blocked")
    modele, graphique = await _drawn(space, "REL-1", "REL-2")
    relations = [_relation("REL-1", "Lit la facture"), _relation("REL-2", "Lit", "OBJ-COMMANDE")]
    _refused(await _save(space, modele, graphique, relations), "REL-1")
    assert await _draft_paths(space) == set()


async def test_une_seule_relation_bloquee_parmi_plusieurs_refuse_tout(space: ApiSpace) -> None:  # noqa: F811
    """Critère 3 : la relation permise, tracée avant, n'est pas écrite non plus."""
    forge_edit(space, {**BLOCKED, **ASSOCIATION})
    modele, graphique = await _drawn(space, "ASS-1", "REL-2")
    relations = [
        {**_relation("ASS-1", "Associée"), "type": "association"},
        _relation("REL-2", "Lit", "OBJ-COMMANDE"),
    ]
    _refused(await _save(space, modele, graphique, relations), "REL-2")
    assert await _draft_paths(space) == set()


async def test_modele_sans_nouvelle_relation_bloquee_enregistre(space: ApiSpace) -> None:  # noqa: F811
    """Critère 2 : déplacer un nœud et modifier la relation existante du type passent."""
    forge_edit(space, BLOCKED)
    modele, graphique = await _saved_form(space)
    graphique["vues"]["VUE-COOPERATION"]["noeuds"]["N1"]["x"] = 80
    change = {"ref": "acces/REL-ECRIT-COMMANDE", "name": "Écrit la commande"}
    answer = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "objets": [change]},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == []
    # Sans le verrou, la même relation tracée se crée.
    forge_edit(space, {"cartographie/types/acces.extend.yaml": "verrous: {}\n"})
    modele, graphique = await _drawn(space, "REL-1", "REL-2")
    relations = [_relation("REL-1", "Lit la facture"), _relation("REL-2", "Lit", "OBJ-COMMANDE")]
    created = await _save(space, modele, graphique, relations)
    assert created.status_code == 200, created.text
    assert created.json()["created_relations"] == ["REL-1", "REL-2"]
