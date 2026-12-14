"""Diagnostic d'ensemble d'un import de relations (ticket 94ad0499) : clés
produites, clés existantes par type, rapprochements et écart commun."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.import_diagnosis import diagnose_endpoints
from ossie_studio.cartographie.space import read_cartographie

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "flux": ("Flux", "Flow"),
}
OBJECTS = {
    ("application", "APP-RELANCE-PANIER"): "Relance Panier",
    ("application", "APP-MAGASIN"): "Magasin",
    ("application", "APP-LOYALTY"): "Loyalty program",
    ("processus", "FACTURATION"): "Facturation",
    ("processus", "PRC-INVENTAIRE"): "Inventaire",
}


def _root(tmp_path: Path) -> Path:
    for slug, (title, arch) in TYPES.items():
        file = tmp_path / f"cartographie/types/{slug}.schema.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"title: {title}\nx-archimate: {arch}\ntype: object\n", encoding="utf-8")
    for (ctype, key), name in OBJECTS.items():
        file = tmp_path / f"cartographie/objets/{ctype}/{key.lower()}.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"cle: {key}\ntype: {ctype}\nnom: {name}\n", encoding="utf-8")
    return tmp_path


def _group(field: str, lines: int, *values: str) -> dict[str, Any]:
    return {
        "code": "carto_object_invalid",
        "field": field,
        "lines": lines,
        "values": [{"value": v, "count": 1, "where": "ligne 2"} for v in values],
    }


def test_prefixe_commun_et_cles_existantes(tmp_path: Path) -> None:
    space = read_cartographie(_root(tmp_path))
    found = diagnose_endpoints(
        space, [_group("$.cible", 450, "RELANCE-PANIER", "MAGASIN", "INCONNUE")], 600
    )
    assert found is not None
    assert found["field"] == "cible" and found["produced"][:2] == ["RELANCE-PANIER", "MAGASIN"]
    assert found["near"][:2] == [
        {
            "value": "RELANCE-PANIER",
            "match": "application/APP-RELANCE-PANIER",
            "how": "prefix",
            "part": "APP-",
        },
        {"value": "MAGASIN", "match": "application/APP-MAGASIN", "how": "prefix", "part": "APP-"},
    ]
    assert found["common"] == {"how": "prefix", "count": 2, "of": 2, "part": "APP-"}
    # Les types qui portent des clés proches d'abord ; jamais les relations.
    assert found["existing"][0]["type"] == "application"
    assert "flux" not in [e["type"] for e in found["existing"]]


def test_meme_cle_dans_un_autre_type_casse_et_nom(tmp_path: Path) -> None:
    space = read_cartographie(_root(tmp_path))
    found = diagnose_endpoints(
        space,
        [_group("$.source", 10, "application/FACTURATION", "prc-inventaire", "LOYALTY-PROGRAM")],
        12,
    )
    assert found is not None
    hows = {n["value"]: (n["how"], n["match"]) for n in found["near"]}
    assert hows["application/FACTURATION"] == ("other_type", "processus/FACTURATION")
    assert hows["prc-inventaire"] == ("case", "processus/PRC-INVENTAIRE")
    assert hows["LOYALTY-PROGRAM"] == ("name", "application/APP-LOYALTY")
    assert found["common"] is None  # trois écarts différents


def test_sans_rapprochement_ou_minoritaire(tmp_path: Path) -> None:
    space = read_cartographie(_root(tmp_path))
    alone = diagnose_endpoints(space, [_group("$.cible", 50, "XYZ")], 60)
    assert alone is not None and alone["near"] == [] and alone["common"] is None
    assert alone["existing"]  # des clés existantes quand même
    assert diagnose_endpoints(space, [_group("$.cible", 10, "XYZ")], 60) is None  # minoritaire
    assert diagnose_endpoints(space, [_group("$.nom", 60, "XYZ")], 60) is None  # pas une extrémité
