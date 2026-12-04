"""Ticket c152f66b, par l'API : un modèle qui cite des objets supprimés depuis (par un
import, sur la forge) s'ouvre, nomme les disparus, et s'enregistre une fois qu'ils
sont retirés par le geste de la personne."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from jsonschema import Draft202012Validator

from ossie_studio.cartographie.diagram import contract_schema
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_models import _saved_form, _url, space  # noqa: F401 (fixture)

MODEL_PATH = "/boutique-applicatif"


def _delete_commande(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "cartographie/objets/document-metier/obj-commande.yaml": None,
            "cartographie/objets/acces/rel-ecrit-commande.yaml": None,
        },
    )


async def test_modele_qui_cite_un_objet_supprime_s_ouvre(space: ApiSpace) -> None:
    _delete_commande(space)
    answer = await space.client.get(_url(space, f"{MODEL_PATH}/hydrate"))
    assert answer.status_code == 200, answer.text
    hydrated = answer.json()
    assert [(d["cle"], d["relation"], d["dessine"]) for d in hydrated.pop("disparus")] == [
        ("OBJ-COMMANDE", False, True),
        ("REL-ECRIT-COMMANDE", True, True),
    ]
    assert [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)] == []


async def test_enregistrer_sans_retirer_nomme_les_disparus(space: ApiSpace) -> None:
    _delete_commande(space)
    modele, graphique = await _saved_form(space)
    modele.pop("disparus")  # propre à l'écran : le composant ne le rend pas
    body = {"modele": modele, "graphique": graphique, "nouvellesRelations": []}
    refused = await space.client.put(_url(space, MODEL_PATH), json=body)
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_model_invalid")
    assert [d["cle"] for d in refused.json()["error_args"]["disparus"]] == [
        "OBJ-COMMANDE",
        "REL-ECRIT-COMMANDE",
    ]
    # « Retirer les éléments disparus » : le modèle enregistré ne cite plus rien d'absent.
    saved = await space.client.put(_url(space, MODEL_PATH), json={**body, "retirer_disparus": True})
    assert saved.status_code == 200, saved.text
    again = (await space.client.get(_url(space, f"{MODEL_PATH}/hydrate"))).json()
    assert "disparus" not in again
    assert again["elements"] == ["APP-BOUTIQUE"]
    assert "relationships" not in again
    view = again["vues"][0]
    assert [n["element"] for n in view["noeuds"] if "element" in n] == ["APP-BOUTIQUE"]
    assert "connexions" not in view
    assert list(again["graphique"]["data"]["vues"]["VUE-COOPERATION"]["noeuds"]) == ["N1"]
