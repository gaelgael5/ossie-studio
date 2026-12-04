"""Ticket 7cbf87be : colonnes et filtres avancés de la vue Objets — l'union des
propriétés des types (une entrée par nom) et les valeurs de chaque objet."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.model import CartoObject, CartoType
from ossie_studio.cartographie.object_columns import object_columns, property_kind
from ossie_studio.cartographie.space import read_cartographie, save_object, save_type

REFERENT = {"type": "string", "title": "Référent architecture"}


def _root(tmp_path: Path) -> Path:
    for slug, title, archimate, properties in (
        ("application", "Application", "ApplicationComponent", {"referent": REFERENT}),
        (
            "service",
            "Service",
            "ApplicationService",
            {"referent": REFERENT, "cout": {"type": "integer"}},
        ),
        ("processus", "Processus", "BusinessProcess", {}),
    ):
        save_type(tmp_path, CartoType(slug, title, archimate, properties), create=True)
    for key, slug, value in (
        ("APP-A", "application", "Imad ELHAMDI"),
        ("APP-B", "application", "Imad Elhamdi"),
        ("APP-C", "application", ""),
        ("PRC-A", "processus", None),
    ):
        props = {"referent": value} if value is not None else {}
        save_object(tmp_path, CartoObject(key, slug, key, properties=props), create=True)
    return tmp_path


def test_une_colonne_par_nom_avec_les_types_qui_la_portent(tmp_path: Path) -> None:
    root = _root(tmp_path)
    result = object_columns(root, read_cartographie(root))
    by_name = {p["name"]: p for p in result["properties"]}
    assert by_name["referent"]["types"] == ["application", "service"]
    assert by_name["referent"]["title"] == "Référent architecture"
    assert (by_name["referent"]["kind"], by_name["cout"]["kind"]) == ("text", "number")
    assert len([p for p in result["properties"] if p["name"] == "referent"]) == 1


def test_valeurs_non_vides_par_objet(tmp_path: Path) -> None:
    root = _root(tmp_path)
    values = object_columns(root, read_cartographie(root))["values"]
    assert values["application/APP-A"] == {"referent": "Imad ELHAMDI"}
    assert "application/APP-C" not in values  # valeur vide : absente
    assert "processus/PRC-A" not in values


def test_genres() -> None:
    assert property_kind({"type": "string", "format": "date"}) == ("date", False, None)
    assert property_kind({"type": "boolean"}) == ("boolean", False, None)
    assert property_kind({"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}) == (
        "list",
        True,
        ["a", "b"],
    )
    assert property_kind({"type": ["number", "null"]}) == ("number", False, None)
