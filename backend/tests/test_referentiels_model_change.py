"""Effet d'un nouveau modèle sur les valeurs d'un référentiel
(`referentiels/model_change.py`) : une propriété renommée garde ses valeurs sous son
nouveau nom (ticket a5d937cd), une propriété retirée les perd, et l'aperçu dit l'un
et l'autre avant d'enregistrer."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from ossie_studio.referentiels.model_change import adapt_values, preview

STRING = {"type": "string"}


def _model(properties: dict[str, Any], *, key: str = "code", required: list[str] | None = None):  # type: ignore[no-untyped-def]
    return {
        "title": "Pays",
        "type": "object",
        "x-key": [key],
        "required": required or [key],
        "properties": properties,
    }


BEFORE = _model({"code": STRING, "libelle": STRING})
RENAMED = _model({"code": STRING, "nom": STRING})
VALUES: list[Any] = [{"code": "FR", "libelle": "France"}, {"code": "DE", "libelle": "Allemagne"}]


def test_adapt_values_propriete_renommee_garde_sa_valeur_sous_le_nouveau_nom() -> None:
    given = copy.deepcopy(VALUES)
    values, removed = adapt_values(RENAMED, given, BEFORE)
    assert values == [{"code": "FR", "nom": "France"}, {"code": "DE", "nom": "Allemagne"}]
    # La donnée garde sa place dans la valeur, et rien n'est compté comme retiré.
    assert [list(v) for v in values] == [["code", "nom"], ["code", "nom"]]
    assert removed == {}
    assert given == VALUES  # les valeurs lues ne sont pas modifiées en place


def test_adapt_values_sans_modele_precedent_retire_la_propriete_absente() -> None:
    """Sans le modèle d'avant, rien ne dit qu'il s'agit d'un renommage : la propriété
    que le modèle ne déclare plus est retirée, comme avant le ticket."""
    values, removed = adapt_values(RENAMED, VALUES)
    assert values == [{"code": "FR"}, {"code": "DE"}]
    assert removed == {"libelle": 2}


def test_preview_propriete_obligatoire_renommee_valeurs_valides_et_renommage_annonce() -> None:
    before = _model({"code": STRING, "libelle": STRING}, required=["code", "libelle"])
    after = _model({"code": STRING, "nom": STRING}, required=["code", "nom"])
    # Sans le modèle d'avant : chaque valeur manque de la propriété obligatoire.
    assert [p.code for p in preview(after, VALUES).problems] == ["value_required"] * 2
    seen = preview(after, VALUES, before)
    assert seen.ok and seen.problems == []
    assert (seen.values, seen.valid, seen.removed) == (2, 2, {})
    payload = seen.payload()
    assert payload["ok"] is True and payload["removed"] == [] and payload["problem_count"] == 0
    assert payload["renamed"] == [{"from": "libelle", "to": "nom", "values": 2}]


def test_propriete_de_la_cle_renommee_les_valeurs_gardent_leur_cle_et_leur_unicite() -> None:
    after = _model({"iso": STRING, "libelle": STRING}, key="iso")
    values, removed = adapt_values(after, VALUES, BEFORE)
    assert values == [{"iso": "FR", "libelle": "France"}, {"iso": "DE", "libelle": "Allemagne"}]
    assert removed == {}
    assert preview(after, VALUES, BEFORE).ok
    # L'unicité se vérifie toujours, sous le nouveau nom de la clé.
    twice = [*VALUES, {"code": "FR", "libelle": "Doublon"}]
    seen = preview(after, twice, BEFORE)
    assert not seen.ok and seen.duplicates == ["FR"]


@pytest.mark.parametrize(
    ("after", "expected", "removed"),
    [
        pytest.param(
            _model({"code": STRING}),
            [{"code": "FR"}, {"code": "DE"}],
            {"libelle": 2},
            id="propriete_retiree",
        ),
        pytest.param(
            _model({"code": STRING, "nom": {"type": "integer"}}),
            [{"code": "FR"}, {"code": "DE"}],
            {"libelle": 2},
            id="renommee_et_definition_changee",
        ),
        pytest.param(
            _model({"nom": STRING, "code": STRING}),
            [{"code": "FR"}, {"code": "DE"}],
            {"libelle": 2},
            id="retiree_puis_ajoutee_a_une_autre_position",
        ),
        pytest.param(
            _model({"code": STRING, "nom": STRING, "zone": STRING}),
            [{"code": "FR"}, {"code": "DE"}],
            {"libelle": 2},
            id="renommee_avec_une_propriete_ajoutee",
        ),
    ],
)
def test_ce_qui_n_est_pas_un_renommage_retire_les_valeurs_comme_avant(
    after: dict[str, Any], expected: list[Any], removed: dict[str, int]
) -> None:
    """Seule la règle de `property_renames` (même position, même définition) fait foi :
    on ne devine pas un renommage, une suppression voulue ne garde pas de données."""
    assert adapt_values(after, VALUES, BEFORE) == (expected, removed)
    seen = preview(after, VALUES, BEFORE)
    assert seen.removed == removed and seen.payload()["renamed"] == []


def test_deux_renommages_dans_le_meme_enregistrement_sans_perte() -> None:
    before = _model({"code": STRING, "libelle": STRING, "zone": STRING})
    after = _model({"code": STRING, "nom": STRING, "region": STRING})
    given = [{"code": "FR", "libelle": "France", "zone": "UE"}, {"code": "CH", "libelle": "Suisse"}]
    values, removed = adapt_values(after, given, before)
    assert values == [
        {"code": "FR", "nom": "France", "region": "UE"},
        {"code": "CH", "nom": "Suisse"},
    ]
    assert removed == {}
    assert preview(after, given, before).payload()["renamed"] == [
        {"from": "libelle", "to": "nom", "values": 2},
        {"from": "zone", "to": "region", "values": 1},
    ]


def test_echange_de_noms_entre_deux_proprietes_les_valeurs_ne_bougent_pas() -> None:
    """Deux propriétés de même définition qui échangent leurs noms : pour la règle,
    elles ont changé de place, pas de nom. Chaque valeur garde sa donnée sous son nom."""
    before = _model({"code": STRING, "libelle": STRING, "zone": STRING})
    after = _model({"code": STRING, "zone": STRING, "libelle": STRING})
    given = [{"code": "FR", "libelle": "France", "zone": "UE"}]
    assert adapt_values(after, given, before) == (given, {})
    seen = preview(after, given, before)
    assert seen.ok and seen.valid == 1 and seen.payload()["renamed"] == []


def test_referentiel_sans_valeur_le_renommage_est_annonce_sans_valeur_concernee() -> None:
    assert adapt_values(RENAMED, [], BEFORE) == ([], {})
    seen = preview(RENAMED, [], BEFORE)
    assert seen.ok and (seen.values, seen.valid) == (0, 0)
    assert seen.payload()["renamed"] == [{"from": "libelle", "to": "nom", "values": 0}]


def test_valeur_qui_ne_porte_pas_la_propriete_renommee_reste_telle_quelle() -> None:
    given = [{"code": "FR", "libelle": "France"}, {"code": "ES"}]
    values, removed = adapt_values(RENAMED, given, BEFORE)
    assert values == [{"code": "FR", "nom": "France"}, {"code": "ES"}]
    assert removed == {}
    assert preview(RENAMED, given, BEFORE).payload()["renamed"] == [
        {"from": "libelle", "to": "nom", "values": 1}
    ]


def test_valeur_qui_n_est_pas_un_objet_reste_refusee() -> None:
    """Une valeur illisible n'est ni renommée ni réparée : le refus d'avant reste."""
    given = [{"code": "FR", "libelle": "France"}, "pas un objet"]
    values, _removed = adapt_values(RENAMED, given, BEFORE)
    assert values == [{"code": "FR", "nom": "France"}, "pas un objet"]
    seen = preview(RENAMED, given, BEFORE)
    assert not seen.ok and seen.valid == 1


def test_donnee_hors_modele_deja_sous_le_nouveau_nom_cede_a_la_propriete_renommee() -> None:
    """Le nouveau nom n'était pas une propriété du modèle d'avant : ce qu'une valeur
    portait sous ce nom n'était pas une donnée du référentiel."""
    given = [{"code": "FR", "nom": "hors modèle", "libelle": "France"}]
    values, removed = adapt_values(RENAMED, given, BEFORE)
    assert values == [{"code": "FR", "nom": "France"}]
    assert removed == {}


def _with(name: str, nested: dict[str, Any]) -> dict[str, Any]:
    return _model({"code": STRING, name: nested})


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties}


def _objects(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": _object(properties)}


def test_propriete_imbriquee_renommee_garde_sa_valeur_et_l_apercu_l_annonce() -> None:
    """Ticket fdc18553 (Gael, 11/12/2026, point 2) : une propriété renommée dans un objet
    imbriqué suit, par la même règle qu'au premier niveau (même position, même
    définition), au lieu d'être retirée des valeurs."""
    before = _with("adresse", _object({"ville": STRING, "cp": STRING}))
    after = _with("adresse", _object({"commune": STRING, "cp": STRING}))
    given = [
        {"code": "FR", "adresse": {"ville": "Paris", "cp": "75001"}},
        {"code": "DE", "adresse": {"cp": "10115"}},
    ]
    values, removed = adapt_values(after, copy.deepcopy(given), before)
    assert values == [
        {"code": "FR", "adresse": {"commune": "Paris", "cp": "75001"}},
        {"code": "DE", "adresse": {"cp": "10115"}},
    ]
    assert removed == {}
    seen = preview(after, given, before)
    assert seen.ok and seen.payload()["removed"] == []
    assert seen.payload()["renamed"] == [
        {"from": "adresse \u203a ville", "to": "adresse \u203a commune", "values": 1}
    ]


def test_propriete_renommee_dans_les_objets_d_un_tableau_suit_pour_chaque_element() -> None:
    before = _with("contacts", _objects({"tel": STRING}))
    after = _with("contacts", _objects({"telephone": STRING}))
    given = [{"code": "FR", "contacts": [{"tel": "01"}, {"tel": "02"}]}, {"code": "DE"}]
    values, removed = adapt_values(after, copy.deepcopy(given), before)
    assert values == [
        {"code": "FR", "contacts": [{"telephone": "01"}, {"telephone": "02"}]},
        {"code": "DE"},
    ]
    assert removed == {}
    renamed = preview(after, given, before).payload()["renamed"]
    assert renamed == [
        {"from": "contacts[] \u203a tel", "to": "contacts[] \u203a telephone", "values": 1}
    ]


def test_renommages_a_plusieurs_niveaux_dans_le_meme_enregistrement() -> None:
    """Le parent renommé (sa définition est identique) et, sous un autre parent gardé, un
    objet dans un objet : chaque niveau suit, les chemins de l'aperçu partent de la
    racine, ancien chemin d'un côté, nouveau de l'autre."""
    inner = _object({"rue": STRING})
    before = _model(
        {"code": STRING, "siege": _object({"lieu": inner}), "contact": _object({"mel": STRING})}
    )
    after = _model(
        {
            "code": STRING,
            "siege": _object({"lieu": _object({"voie": STRING})}),
            "joindre": _object({"mel": STRING}),
        }
    )
    given = [{"code": "FR", "siege": {"lieu": {"rue": "Haute"}}, "contact": {"mel": "a@b"}}]
    values, removed = adapt_values(after, copy.deepcopy(given), before)
    assert values == [
        {"code": "FR", "siege": {"lieu": {"voie": "Haute"}}, "joindre": {"mel": "a@b"}}
    ]
    assert removed == {}
    renamed = preview(after, given, before).payload()["renamed"]
    assert {(r["from"], r["to"], r["values"]) for r in renamed} == {
        ("contact", "joindre", 1),
        ("siege \u203a lieu \u203a rue", "siege \u203a lieu \u203a voie", 1),
    }


def test_propriete_imbriquee_qui_n_est_pas_un_renommage_reste_retiree() -> None:
    """La règle est la même à chaque niveau : une définition changée (ou un nombre de
    propriétés différent) n'est pas un renommage, la donnée est retirée et annoncée."""
    before = _with("adresse", _object({"ville": STRING}))
    after = _with("adresse", _object({"commune": {"type": "integer"}}))
    given = [{"code": "FR", "adresse": {"ville": "Paris"}}]
    values, removed = adapt_values(after, given, before)
    assert values == [{"code": "FR", "adresse": {}}]
    assert removed == {"adresse \u203a ville": 1}
    assert preview(after, given, before).payload()["renamed"] == []


def test_modele_invalide_l_apercu_ne_dit_que_les_problemes_du_modele() -> None:
    seen = preview({"type": "object"}, VALUES, BEFORE)
    assert seen.model_problems and not seen.ok
    assert seen.payload()["renamed"] == [] and seen.payload()["removed"] == []
