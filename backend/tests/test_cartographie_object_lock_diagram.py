"""Verrou de fiche et diagrammes (ticket fb3e6ee5). Gael, 06/12/2026 : le verrou ne fige
pas l'objet dans un diagramme (« le diagram ne permet que de le pointer ») ; la création
d'une relation qui le touche y est refusée, et la fenêtre « Relier » le sait. Le modifier
depuis l'inspecteur du diagramme est refusé aussi (bug 8e3d90ce)."""

from __future__ import annotations

from typing import Any

from tests.space_fixture import ApiSpace, forge_edit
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


# --- Objet modifié dans l'inspecteur du diagramme (bug 8e3d90ce) ---------------------------

GRAPHIQUE = "cartographie/modeles/boutique-applicatif.graphique.yaml"


async def _lock(target: ApiSpace, ref: str, locked: bool) -> None:
    answer = await target.client.put(
        f"{target.base}/cartographie/objets/{ref}/verrou", json={"locked": locked}
    )
    assert answer.status_code == 200, answer.text


async def _name(target: ApiSpace, ref: str) -> str:
    detail = await target.client.get(f"{target.base}/cartographie/objets/{ref}")
    assert detail.status_code == 200, detail.text
    name: str = detail.json()["name"]
    return name


def _refused_by_lock(answer: Any, ref: str) -> None:
    assert (answer.status_code, answer.json()["error"]) == (403, "carto_model_object_refused")
    args = answer.json()["error_args"]
    assert (args["key"], args["reason"]) == (ref, "object_locked")


async def test_objet_verrouille_modifie_dans_l_inspecteur_refuse_rien_n_est_ecrit(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critères 1 et 2 : l'objet verrouillé sur sa fiche, cité dans `objets`, fait refuser
    tout l'enregistrement (ni l'objet, ni le graphique déplacé) ; le même enregistrement
    sans `objets` passe ; verrou levé, la modification passe."""
    await _lock(space, "document-metier/OBJ-COMMANDE", True)
    before = await _draft_paths(space)
    modele, graphique = await _saved_form(space)
    graphique["vues"]["VUE-COOPERATION"]["noeuds"]["N1"]["x"] = 80
    change = {"ref": "document-metier/OBJ-COMMANDE", "name": "Renommée par l'inspecteur"}
    body = {"modele": modele, "graphique": graphique, "objets": [change]}
    refused = await space.client.put(_url(space, "/boutique-applicatif"), json=body)
    _refused_by_lock(refused, "document-metier/OBJ-COMMANDE")
    assert await _name(space, "document-metier/OBJ-COMMANDE") == "Commande"
    assert await _draft_paths(space) == before  # le graphique n'est pas écrit non plus
    moved = await space.client.put(
        _url(space, "/boutique-applicatif"), json={"modele": modele, "graphique": graphique}
    )
    assert moved.status_code == 200, moved.text
    assert GRAPHIQUE in await _draft_paths(space)
    await _lock(space, "document-metier/OBJ-COMMANDE", False)
    accepted = await space.client.put(_url(space, "/boutique-applicatif"), json=body)
    assert accepted.status_code == 200, accepted.text
    assert await _name(space, "document-metier/OBJ-COMMANDE") == "Renommée par l'inspecteur"


async def test_relation_d_un_objet_verrouille_modifiee_dans_l_inspecteur_refusee(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 1 : une relation dont une extrémité est verrouillée l'est aussi."""
    await _lock(space, "document-metier/OBJ-COMMANDE", True)
    modele, graphique = await _saved_form(space)
    change = {"ref": "acces/REL-ECRIT-COMMANDE", "name": "Lit", "properties": {"acces": "Read"}}
    refused = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "objets": [change]},
    )
    _refused_by_lock(refused, "acces/REL-ECRIT-COMMANDE")
    assert await _name(space, "acces/REL-ECRIT-COMMANDE") == "Écrit la commande"
    # L'autre extrémité, elle, n'est pas verrouillée : sa modification passe.
    free = {"ref": "application/APP-BOUTIQUE", "name": "Boutique"}
    accepted = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "objets": [free]},
    )
    assert accepted.status_code == 200, accepted.text


async def test_objet_importe_verrouille_par_son_type_modifie_dans_l_inspecteur_refuse(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 1 : le verrou du type sur ses objets importés vaut aussi dans le modèle."""
    forge_edit(
        space,
        {
            "cartographie/types/application.extend.yaml": "verrous:\n  objets_importes: true\n",
            "cartographie/imports/application/fichier.provenance.yaml": (
                "created:\n- APP-BOUTIQUE\n"
            ),
        },
    )
    modele, graphique = await _saved_form(space)
    change = {"ref": "application/APP-BOUTIQUE", "name": "Renommée"}
    refused = await space.client.put(
        _url(space, "/boutique-applicatif"),
        json={"modele": modele, "graphique": graphique, "objets": [change]},
    )
    _refused_by_lock(refused, "application/APP-BOUTIQUE")
    assert await _name(space, "application/APP-BOUTIQUE") == "Boutique en ligne"
    assert await _draft_paths(space) == set()
