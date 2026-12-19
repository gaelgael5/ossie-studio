"""Identifiants générés dans un diagramme (epic d7de066e, ticket 51f4a51c) : une relation
dessinée dans un modèle ArchiMate, d'un type à règle active, reçoit à l'enregistrement la
clé de la règle de son type ; le modèle (liste des relations, connexions de toutes les vues)
suit la clé calculée à la place de la clé provisoire posée par l'écran.

Jeu de test : l'espace de `test_cartographie_models` (boutique en ligne), dont le type de
relation `acces` reçoit une règle `ACC-001`, `ACC-002`…"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.cartographie import key_generation
from ossie_studio.cartographie.key_counters import db_counter_values
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_models import _draft_paths, _saved_form, _url, space  # noqa: F401 (fixture)

EXTEND = "cartographie/types/acces.extend.yaml"
SEQUENCE_RULE = 'upper(slugify(concat(["ACC", "-", padleft(sequence("acc"), 3, "0")])))'
OBJECTS = "cartographie/objets"


def _rule(formula: str, active: bool = True) -> str:
    return f"identifiant:\n  actif: {'true' if active else 'false'}\n  formule: '{formula}'\n"


def _relation(key: str, name: str, target: str = "OBJ-FACTURE") -> dict[str, Any]:
    return {"cle": key, "type": "acces", "nom": name, "source": "APP-BOUTIQUE", "cible": target}


async def _counters(app: FastAPI, target: ApiSpace) -> dict[str, int]:
    async with app.state.pool.acquire() as conn:
        return await db_counter_values(conn, uuid.UUID(target.space_id))


async def _drawn(
    target: ApiSpace, first: str, second: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Le modèle tel que le rendrait le composant après deux tracés : `first` (boutique →
    facture) sur la première vue ET sur la seconde, `second` (boutique → commande) sur la
    seconde seulement. Chaque connexion a sa géométrie, pour vérifier qu'elle reste à sa place."""
    modele, graphique = await _saved_form(target)
    modele["documents"].append(f"{OBJECTS}/document-metier/obj-facture.yaml")
    modele["elements"].append("OBJ-FACTURE")
    modele["relationships"] += [first, second]
    one, two = modele["vues"]
    one["noeuds"].append({"id": "N3", "element": "OBJ-FACTURE"})
    one["connexions"].append({"id": "C2", "relationship": first, "de": "N1", "vers": "N3"})
    two["noeuds"] = [
        {"id": "M1", "element": "APP-BOUTIQUE"},
        {"id": "M2", "element": "OBJ-FACTURE"},
        {"id": "M3", "element": "OBJ-COMMANDE"},
    ]
    two["connexions"] = [
        {"id": "D1", "relationship": first, "de": "M1", "vers": "M2"},
        {"id": "D2", "relationship": second, "de": "M1", "vers": "M3"},
    ]
    views = graphique.setdefault("vues", {})
    views["VUE-COOPERATION"].setdefault("connexions", {})["C2"] = {"points": [{"x": 1, "y": 2}]}
    views["VUE-2"] = {
        "noeuds": {
            "M1": {"x": 0, "y": 0, "l": 120, "h": 60},
            "M2": {"x": 300, "y": 0, "l": 120, "h": 60},
            "M3": {"x": 300, "y": 200, "l": 120, "h": 60},
        },
        "connexions": {"D1": {"points": [{"x": 3, "y": 4}]}, "D2": {"points": [{"x": 5, "y": 6}]}},
    }
    return modele, graphique


async def _save(
    target: ApiSpace,
    modele: dict[str, Any],
    graphique: dict[str, Any],
    relations: list[dict[str, Any]],
    provisional: list[str] | None = None,
) -> Any:
    body: dict[str, Any] = {
        "modele": modele,
        "graphique": graphique,
        "nouvellesRelations": relations,
    }
    if provisional is not None:
        body["cles_provisoires"] = provisional
    return await target.client.put(_url(target, "/boutique-applicatif"), json=body)


async def test_deux_relations_deux_vues_cles_calculees_sans_inversion(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critères 2 et 3 : deux nouvelles relations du même type, sur deux vues, reçoivent
    deux clés de la règle ; chaque connexion cite la clé de SA relation, à la même place.
    Les clés provisoires sont choisies croisées (la provisoire de la première est la clé
    que reçoit la seconde) : un remplacement clé par clé les inverserait."""
    forge_edit(space, {EXTEND: _rule(SEQUENCE_RULE)})
    modele, graphique = await _drawn(space, "ACC-002", "ACC-001")
    answer = await _save(
        space,
        modele,
        graphique,
        [
            _relation("ACC-002", "Lit la facture"),
            _relation("ACC-001", "Lit la commande", "OBJ-COMMANDE"),
        ],
        ["ACC-002", "ACC-001"],
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == ["ACC-001", "ACC-002"]
    assert await _counters(app, space) == {"acc": 2}
    objects = f"{space.base}/{OBJECTS}"
    facture = (await space.client.get(f"{objects}/acces/ACC-001")).json()
    commande = (await space.client.get(f"{objects}/acces/ACC-002")).json()
    assert (facture["name"], facture["target"]) == ("Lit la facture", "document-metier/OBJ-FACTURE")
    assert (commande["name"], commande["target"]) == (
        "Lit la commande",
        "document-metier/OBJ-COMMANDE",
    )
    # Le diagramme rouvert : chaque connexion cite la clé définitive de sa relation, entre
    # les mêmes nœuds et avec sa géométrie.
    hydrated = (await space.client.get(_url(space, "/boutique-applicatif/hydrate"))).json()
    assert hydrated["relationships"] == ["REL-ECRIT-COMMANDE", "ACC-001", "ACC-002"]
    one, two = hydrated["vues"]
    assert one["connexions"][-1] == {
        "id": "C2",
        "relationship": "ACC-001",
        "de": "N1",
        "vers": "N3",
    }
    assert two["connexions"] == [
        {"id": "D1", "relationship": "ACC-001", "de": "M1", "vers": "M2"},
        {"id": "D2", "relationship": "ACC-002", "de": "M1", "vers": "M3"},
    ]
    drawn = hydrated["graphique"]["data"]["vues"]
    assert drawn["VUE-COOPERATION"]["connexions"]["C2"] == {"points": [{"x": 1, "y": 2}]}
    assert drawn["VUE-2"]["connexions"]["D2"] == {"points": [{"x": 5, "y": 6}]}
    keys = {d["data"]["cle"] for d in hydrated["documents"]}
    assert {"ACC-001", "ACC-002"} <= keys
    assert await _draft_paths(space) == {
        f"{OBJECTS}/acces/acc-001.yaml",
        f"{OBJECTS}/acces/acc-002.yaml",
        "cartographie/modeles/boutique-applicatif.modele.yaml",
        "cartographie/modeles/boutique-applicatif.graphique.yaml",
    }


async def test_cle_choisie_ou_regle_inactive_gardee(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 5 : un appel direct qui envoie une clé choisie (non dite provisoire), pour un
    type à règle active, la garde. Critère 4 : règle inactive, la clé reçue est gardée même
    dite provisoire. Aucun numéro n'est tiré."""
    forge_edit(space, {EXTEND: _rule(SEQUENCE_RULE)})
    modele, graphique = await _drawn(space, "REL-LIT-FACTURE", "REL-LIT-COMMANDE")
    chosen = [
        _relation("REL-LIT-FACTURE", "Lit la facture"),
        _relation("REL-LIT-COMMANDE", "Lit la commande", "OBJ-COMMANDE"),
    ]
    answer = await _save(space, modele, graphique, chosen)
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == ["REL-LIT-FACTURE", "REL-LIT-COMMANDE"]
    assert await _counters(app, space) == {}


async def test_regle_inactive_cle_provisoire_gardee(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    forge_edit(space, {EXTEND: _rule(SEQUENCE_RULE, active=False)})
    modele, graphique = await _drawn(space, "REL-LIT-FACTURE", "REL-LIT-COMMANDE")
    relations = [
        _relation("REL-LIT-FACTURE", "Lit la facture"),
        _relation("REL-LIT-COMMANDE", "Lit la commande", "OBJ-COMMANDE"),
    ]
    answer = await _save(
        space, modele, graphique, relations, ["REL-LIT-FACTURE", "REL-LIT-COMMANDE"]
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == ["REL-LIT-FACTURE", "REL-LIT-COMMANDE"]
    assert await _counters(app, space) == {}


async def test_cle_provisoire_deja_citee_refusee(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Une clé provisoire est remplacée partout où le modèle la cite : celle d'une relation
    existante (citée par le modèle) est refusée, rien n'est écrit, plutôt que de renommer la
    citation de la relation existante."""
    forge_edit(space, {EXTEND: _rule(SEQUENCE_RULE)})
    modele, graphique = await _drawn(space, "REL-ECRIT-COMMANDE", "ACC-001")
    answer = await _save(
        space,
        modele,
        graphique,
        [_relation("REL-ECRIT-COMMANDE", "Doublon"), _relation("ACC-001", "Lit", "OBJ-COMMANDE")],
        ["REL-ECRIT-COMMANDE", "ACC-001"],
    )
    assert (answer.status_code, answer.json()["error"]) == (409, "carto_model_relation_refused")
    assert answer.json()["error_args"]["reason"] == "object_key_taken"
    assert await _draft_paths(space) == set()


async def test_cle_provisoire_portee_par_une_autre_nouvelle_relation_refusee(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Une clé provisoire portée aussi par une autre nouvelle relation du même envoi serait
    renommée chez les deux : refusée, rien n'est écrit, aucun numéro n'est tiré."""
    forge_edit(space, {EXTEND: _rule(SEQUENCE_RULE)})
    modele, graphique = await _drawn(space, "REL-LIT", "REL-LIT")
    answer = await _save(
        space,
        modele,
        graphique,
        [_relation("REL-LIT", "Lit"), _relation("REL-LIT", "Lit aussi", "OBJ-COMMANDE")],
        ["REL-LIT"],
    )
    assert (answer.status_code, answer.json()["error"]) == (409, "carto_model_relation_refused")
    assert answer.json()["error_args"]["reason"] == "object_key_taken"
    assert await _draft_paths(space) == set()


FAILING = {
    # La source n'a pas de propriété `trigram` : la formule ne s'évalue pas.
    "key_rule_failed": (
        'upper(slugify(concat([get(object($.source, null), "trigram"), "-", '
        'padleft(sequence("acc"), 3, "0")])))'
    ),
    # Minuscules : la clé obtenue n'a pas la forme d'une clé d'objet.
    "key_rule_key_invalid": 'slugify(concat(["acc", "-", padleft(sequence("acc"), 3, "0")]))',
    # Sans numéro, tirée du nom : la clé de la relation existante, redonnée à chaque essai.
    "key_rule_key_taken": "upper(slugify($.nom))",
    # La même, avec un seul essai permis (voir le test) : essais épuisés.
    "key_rule_attempts": "upper(slugify($.nom))",
}


@pytest.mark.parametrize("reason", sorted(FAILING))
async def test_echecs_de_la_regle_rien_n_est_ecrit(
    space: ApiSpace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    """Critère 6 : formule en échec, clé invalide, essais épuisés, clé déjà prise. Refus
    `model_relation_refused` avec la raison d'origine et le nom de la relation ; ni la
    relation, ni le modèle, ni le graphique ne sont écrits."""
    if reason == "key_rule_attempts":
        # Un seul essai : la clé prise épuise les essais avant d'être redonnée.
        monkeypatch.setattr(key_generation, "attempts_for", lambda _existing: 1)
    forge_edit(space, {EXTEND: _rule(FAILING[reason])})
    modele, graphique = await _drawn(space, "ACC-PROVISOIRE", "ACC-AUTRE")
    graphique["vues"]["VUE-COOPERATION"]["noeuds"]["N1"]["x"] = 80
    relations = [
        _relation("ACC-PROVISOIRE", "Rel écrit commande"),
        _relation("ACC-AUTRE", "Lit la commande", "OBJ-COMMANDE"),
    ]
    answer = await _save(space, modele, graphique, relations, ["ACC-PROVISOIRE", "ACC-AUTRE"])
    assert answer.status_code in (400, 409), answer.text
    body = answer.json()
    assert body["error"] == "carto_model_relation_refused", body
    args = body["error_args"]
    assert (args["reason"], args["key"], args["name"]) == (
        reason,
        "ACC-PROVISOIRE",
        "Rel écrit commande",
    )
    assert await _draft_paths(space) == set()
