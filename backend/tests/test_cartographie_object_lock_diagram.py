"""Verrou de fiche et diagrammes (ticket fb3e6ee5). Gael, 06/12/2026 : le verrou ne fige
pas l'objet dans un diagramme (« le diagram ne permet que de le pointer ») ; seule la
création d'une relation qui le touche y est refusée, et la fenêtre « Relier » le sait."""

from __future__ import annotations

from tests.space_fixture import ApiSpace
from tests.test_cartographie_models import (  # noqa: F401 — même espace que les modèles
    _draft_paths,
    _saved_form,
    _url,
    space,
)

FACTURE = "cartographie/objets/document-metier/obj-facture.yaml"


async def _lock_facture(target: ApiSpace) -> None:
    answer = await target.client.put(
        f"{target.base}/cartographie/objets/document-metier/OBJ-FACTURE/verrou",
        json={"locked": True},
    )
    assert answer.status_code == 200, answer.text


async def test_poser_un_objet_verrouille_reste_libre_relier_est_refuse(space: ApiSpace) -> None:  # noqa: F811
    await _lock_facture(space)
    modele, graphique = await _saved_form(space)
    modele["documents"].append(FACTURE)
    modele["elements"].append("OBJ-FACTURE")
    modele["vues"][0]["noeuds"].append({"id": "N3", "element": "OBJ-FACTURE"})
    placed = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "nouvellesRelations": []},
    )
    assert placed.status_code == 200, placed.text
    modele["relationships"].append("REL-LIT-FACTURE")
    modele["vues"][0]["connexions"].append(
        {"id": "C2", "relationship": "REL-LIT-FACTURE", "de": "N1", "vers": "N3"}
    )
    relation = {
        "cle": "REL-LIT-FACTURE",
        "type": "acces",
        "nom": "Lit la facture",
        "source": "APP-BOUTIQUE",
        "cible": "OBJ-FACTURE",
    }
    refused = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "nouvellesRelations": [relation]},
    )
    assert (refused.status_code, refused.json()["error"]) == (403, "carto_model_relation_refused")
    assert refused.json()["error_args"]["reason"] == "object_locked"
    assert "cartographie/objets/acces/rel-lit-facture.yaml" not in await _draft_paths(space)


async def test_la_fenetre_relier_signale_les_extremites_verrouillees(space: ApiSpace) -> None:  # noqa: F811
    base = _url(space, "/boutique-applicatif/relier")
    free = await space.client.get(base, params={"source": "APP-BOUTIQUE", "cible": "OBJ-FACTURE"})
    assert free.json()["verrouillees"] == []
    await _lock_facture(space)
    locked = await space.client.get(base, params={"source": "APP-BOUTIQUE", "cible": "OBJ-FACTURE"})
    assert locked.status_code == 200, locked.text
    assert locked.json()["verrouillees"] == ["document-metier/OBJ-FACTURE"]
