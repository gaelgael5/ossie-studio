"""Ticket 7cbf87be : colonnes et filtres avancés de la vue Objets — l'union des
propriétés des types (une entrée par nom) et les valeurs de chaque objet."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.model import CartoObject, CartoType
from ossie_studio.cartographie.object_columns import object_columns, property_kind
from ossie_studio.cartographie.space import read_cartographie, save_object
from tests.carto_helpers import create_type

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
        create_type(tmp_path, CartoType(slug, title, archimate, properties))
    for key, slug, value in (
        ("APP-A", "application", "Alice LEBLANC"),
        ("APP-B", "application", "Alice Leblanc"),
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
    assert values["application/APP-A"] == {"referent": "Alice LEBLANC"}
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


def _statut(tmp_path: Path, schemas: dict[str, dict[str, Any]]) -> dict[str, Any]:
    archimate = {"application": "ApplicationComponent", "serveur": "Node", "zone": "Location"}
    for slug, schema in schemas.items():
        create_type(tmp_path, CartoType(slug, slug, archimate[slug], {"statut": schema}))
    columns = object_columns(tmp_path, read_cartographie(tmp_path))["properties"]
    return next(p for p in columns if p["name"] == "statut")


def test_enum_partage_par_deux_types_union_des_valeurs(tmp_path: Path) -> None:
    """Ticket ed94d38e : le filtre « est parmi » ne proposait que les valeurs du premier
    type (par slug) ; l'union, dans l'ordre des types puis de chaque énumération."""
    column = _statut(
        tmp_path,
        {
            "serveur": {"type": "string", "enum": ["allume", "eteint", "actif"]},
            "application": {"type": "string", "enum": ["actif", "inactif"]},
        },
    )
    assert column["types"] == ["application", "serveur"]
    assert (column["kind"], column["enum"]) == ("list", ["actif", "inactif", "allume", "eteint"])
    # Le schéma affiché reste celui du premier type (voulu : affichage des grilles).
    assert column["schema"]["enum"] == ["actif", "inactif"]


def test_enum_identique_non_double(tmp_path: Path) -> None:
    same = {"type": "string", "enum": ["actif", "inactif"]}
    column = _statut(tmp_path, {"application": same, "serveur": dict(same)})
    assert column["enum"] == ["actif", "inactif"]


def test_enum_et_texte_libre_restent_du_texte(tmp_path: Path) -> None:
    column = _statut(
        tmp_path,
        {
            "application": {"type": "string", "enum": ["actif", "inactif"]},
            "serveur": {"type": "string"},
            "zone": {"type": "string", "enum": ["ouverte"]},
        },
    )
    assert (column["kind"], column["enum"]) == ("text", None)


def test_tableaux_a_liste_fermee_union_des_valeurs(tmp_path: Path) -> None:
    column = _statut(
        tmp_path,
        {
            "application": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}},
            "serveur": {"type": "array", "items": {"type": "string", "enum": ["b", "c"]}},
        },
    )
    assert (column["kind"], column["array"], column["enum"]) == ("list", True, ["a", "b", "c"])


# --- Défaut D17 (campagne du 24/12/2026) : nom de propriété qui n'est pas un texte -----


def _typed(root: Path, slug: str, properties: str) -> None:
    folder = root / "cartographie/types"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.schema.yaml").write_text(
        f"title: {slug.capitalize()}\nx-archimate: ApplicationComponent\n"
        f"x-trigram: {slug[:3].upper()}\ntype: object\nproperties:\n{properties}"
    )


def test_nom_numerique_ecarte_les_autres_colonnes_rendues(tmp_path: Path) -> None:
    _typed(tmp_path, "application", "  2026: {type: number}\n  budget: {type: number}\n")
    space = read_cartographie(tmp_path)
    names = [p["name"] for p in object_columns(tmp_path, space)["properties"]]
    assert "budget" in names
    assert all(isinstance(n, str) for n in names)
    assert 2026 not in names
    # Le problème reste signalé pour ce type.
    assert any(p.code == "property_name_invalid" for p in space.problems)


def test_noms_qui_ne_sont_pas_des_textes_sans_exception_ordre_stable(tmp_path: Path) -> None:
    weird = "  true: {type: string}\n  null: {type: string}\n  1.5: {type: string}\n"
    _typed(tmp_path, "application", weird + "  2026: {type: number}\n  budget: {type: number}\n")
    _typed(tmp_path, "serveur", "  2026: {type: number}\n  '2026': {type: string}\n")
    space = read_cartographie(tmp_path)
    first = [p["name"] for p in object_columns(tmp_path, space)["properties"]]
    again = [p["name"] for p in object_columns(tmp_path, read_cartographie(tmp_path))["properties"]]
    assert first == again
    assert all(isinstance(n, str) for n in first)
    assert {"budget", "2026"} <= set(first)
