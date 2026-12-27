"""La clé calculée d'un objet est connue avant tout contrôle et tout plan (cause commune
n° 5, ticket b9423b1a) : l'import avec « supprimer les absents » (C2, 0e1fcdd7) et la
création par lot (C3, fb257cb3) travaillent sur la clé définitive, comme la création d'un
seul objet. Le dessin d'une relation (D10) : `test_cartographie_model_computed_keys`.

Jeu de test : une librairie en ligne ; le type `application` calcule sa clé
`"APP-" + $.nom` une seule fois, à la création."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ossie_studio.cartographie.computed import ONCE, Computed
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.model import CartoObject, CartoType, object_path
from ossie_studio.cartographie.space import (
    read_cartographie,
    save_object,
    save_objects,
    settle_objects,
)
from ossie_studio.imports.declaration import ALL, KEEP
from ossie_studio.imports.engine import (
    Example,
    Record,
    deletion_plan,
    imported_items,
    report,
    transform,
)
from tests.carto_helpers import create_type

IDENTITY = "$"  # le template rend la ligne telle quelle
KEY_RULE = Computed("cle", '"APP-" + $.nom', ONCE)
CATALOGUE = object_path("application", "APP-CATALOGUE")
CAISSE = object_path("application", "APP-CAISSE")


@pytest.fixture
def space(tmp_path: Path) -> Path:
    create_type(
        tmp_path,
        CartoType("application", "Application", "ApplicationComponent", trigram="APP"),
        computed=[KEY_RULE],
    )
    create_type(tmp_path, CartoType("processus", "Processus", "BusinessProcess", trigram="PRC"))
    return tmp_path


def _lines(*names: str) -> list[dict[str, Any]]:
    return [
        {"cle": f"L{i + 1}", "type": "application", "nom": name} for i, name in enumerate(names)
    ]


def _import(root: Path, lines: list[Any], strategy: str = ALL) -> dict[str, Any]:
    """Ce que fait la route d'import (`import_routes`) : le template (ici l'identité)
    appliqué au fichier, le plan de suppression, l'écriture ; rend le compte rendu."""
    target = target_of(read_cartographie(root), "application", root)
    current = list(target.current())
    example = Example([Record(line, f"ligne {i + 1}") for i, line in enumerate(lines)])
    done = transform(target, IDENTITY, example)
    assert done.writable, done.errors
    plan = deletion_plan(target, current, done, strategy)
    summary = report(target, current, done, plan)
    items = imported_items(target, current, done, plan)
    assert items is not None
    target.write(root, items)
    return summary


def _trial(root: Path, lines: list[Any], strategy: str = ALL) -> dict[str, Any]:
    """L'essai : les mêmes nombres que l'import, rien n'est écrit."""
    target = target_of(read_cartographie(root), "application", root)
    current = list(target.current())
    example = Example([Record(line, f"ligne {i + 1}") for i, line in enumerate(lines)])
    done = transform(target, IDENTITY, example)
    plan = deletion_plan(target, current, done, strategy) if done.writable else None
    return report(target, current, done, plan)


def _counts(summary: dict[str, Any]) -> tuple[int, int, int, int]:
    return summary["new"], summary["modified"], summary["unchanged"], summary["deleted"]


def _keys(root: Path, type_slug: str = "application") -> list[str]:
    return sorted(o.key for _p, o in read_cartographie(root).objects_of(type_slug))


# --- Le point commun -----------------------------------------------------------------


def test_le_point_commun_rend_la_cle_definitive(space: Path) -> None:
    save_object(space, CartoObject("X", "application", "CATALOGUE"), create=True)
    current = read_cartographie(space)
    created, found, forced = settle_objects(
        current,
        [
            (CartoObject("L1", "application", "CAISSE"), None),
            (CartoObject("L2", "application", "CATALOGUE"), None),
            (CartoObject("Y", "application", "CATALOGUE"), True),
        ],
    )
    # Clé libre : une création, sous la clé calculée.
    assert (created.obj.key, created.create, created.problems) == ("APP-CAISSE", True, [])
    # Clé calculée déjà prise, création non dite (import) : c'est l'objet existant.
    assert (found.obj.key, found.create, found.problems) == ("APP-CATALOGUE", False, [])
    # Création dite (fiche, lot) : la clé calculée est rendue, au contrôle de la refuser.
    assert (forced.obj.key, forced.create) == ("APP-CATALOGUE", True)


# --- C2 : réimporter le même fichier ne change rien -----------------------------------


def test_reimporter_le_meme_fichier_ne_change_rien(space: Path) -> None:
    first = _import(space, _lines("CATALOGUE", "CAISSE"))
    assert _counts(first) == (2, 0, 0, 0)
    assert _keys(space) == ["APP-CAISSE", "APP-CATALOGUE"]
    before = {p: (space / p).read_bytes() for p in (CATALOGUE, CAISSE)}
    assert _counts(_trial(space, _lines("CATALOGUE", "CAISSE"))) == (0, 0, 2, 0)
    second = _import(space, _lines("CATALOGUE", "CAISSE"))
    assert _counts(second) == (0, 0, 2, 0)
    assert {p: (space / p).read_bytes() for p in (CATALOGUE, CAISSE)} == before
    # Un troisième import : toujours inchangé.
    assert _counts(_import(space, _lines("CATALOGUE", "CAISSE"))) == (0, 0, 2, 0)
    assert _keys(space) == ["APP-CAISSE", "APP-CATALOGUE"]


def test_une_ligne_en_plus_une_ligne_en_moins(space: Path) -> None:
    _import(space, _lines("CATALOGUE", "CAISSE"))
    assert _counts(_import(space, _lines("CATALOGUE", "CAISSE", "STOCK"))) == (1, 0, 2, 0)
    assert _keys(space) == ["APP-CAISSE", "APP-CATALOGUE", "APP-STOCK"]
    less = _import(space, _lines("CATALOGUE", "STOCK"))
    assert _counts(less) == (0, 0, 2, 1)
    assert _keys(space) == ["APP-CATALOGUE", "APP-STOCK"]


def _run(root: Path, type_slug: str, lines: list[Any], strategy: str = ALL) -> Any:
    """Un import de `lines` vers `type_slug` ; rend le résultat de la transformation."""
    target = target_of(read_cartographie(root), type_slug, root)
    current = list(target.current())
    example = Example([Record(v, f"ligne {i + 1}") for i, v in enumerate(lines)])
    done = transform(target, IDENTITY, example)
    plan = deletion_plan(target, current, done, strategy)
    items = imported_items(target, current, done, plan)
    assert items is not None
    target.write(root, items)
    return done, plan


def test_formule_de_cle_en_echec_ne_supprime_rien(space: Path) -> None:
    """La formule de la clé échoue sur une ligne (une liste là où un texte est attendu) :
    la ligne est en erreur, nommée, et aucun objet existant n'est supprimé à cause d'elle."""
    create_type(
        space,
        CartoType(
            "logiciel",
            "Logiciel",
            "SystemSoftware",
            {"code": {"type": "string"}},
            trigram="LOG",
        ),
        computed=[Computed("cle", "$.proprietes.code", ONCE)],
    )

    def line(key: str, code: Any) -> dict[str, Any]:
        return {"cle": key, "type": "logiciel", "nom": key, "proprietes": {"code": code}}

    _run(space, "logiciel", [line("L1", "SGBD"), line("L2", "CACHE")])
    assert _keys(space, "logiciel") == ["CACHE", "SGBD"]
    done, plan = _run(space, "logiciel", [line("L1", "SGBD"), line("L2", ["CACHE"])])
    assert {(e["where"], e["code"]) for e in done.errors} == {("ligne 2", "carto_object_invalid")}
    assert done.unkeyed and plan.deleted == []
    assert _keys(space, "logiciel") == ["CACHE", "SGBD"]


def test_ligne_d_une_autre_forme_ne_supprime_rien(space: Path) -> None:
    """Une ligne qui ne se lit pas comme un objet (nom non textuel) n'a pas de clé
    définitive : elle est refusée, et aucun absent n'est supprimé à cause d'elle."""
    _import(space, _lines("CATALOGUE", "CAISSE"))
    lines = [*_lines("CATALOGUE"), {"cle": "L2", "type": "application", "nom": 42}]
    done, plan = _run(space, "application", lines)
    assert {e["where"] for e in done.errors} == {"ligne 2"}
    assert done.unkeyed and plan.deleted == []
    assert _keys(space) == ["APP-CAISSE", "APP-CATALOGUE"]


def test_deux_lignes_de_meme_cle_calculee(space: Path) -> None:
    """Deux lignes donnent la même clé calculée : la seconde est refusée et nommée,
    comme deux lignes de même clé saisie (import partiel, ticket e55c6b19)."""
    target = target_of(read_cartographie(space), "application", space)
    lines = _lines("CATALOGUE", "CATALOGUE")
    done = transform(
        target, IDENTITY, Example([Record(v, f"ligne {i + 1}") for i, v in enumerate(lines)])
    )
    assert [(e["where"], e["code"]) for e in done.errors] == [("ligne 2", "carto_object_invalid")]


def test_type_sans_cle_calculee_inchange(space: Path) -> None:
    """Un type dont un champ calculé n'est pas la clé : l'import compare par la clé saisie,
    comme avant."""
    create_type(
        space,
        CartoType("service", "Service", "ApplicationService", trigram="SRV"),
        computed=[Computed("documentation", '"Service " + $.nom', ONCE)],
    )

    def run(*names: str) -> dict[str, Any]:
        target = target_of(read_cartographie(space), "service", space)
        current = list(target.current())
        lines = [{"cle": f"SRV-{i + 1}", "type": "service", "nom": n} for i, n in enumerate(names)]
        done = transform(
            target, IDENTITY, Example([Record(v, f"l{i}") for i, v in enumerate(lines)])
        )
        plan = deletion_plan(target, current, done, KEEP)
        items = imported_items(target, current, done, plan)
        assert items is not None
        target.write(space, items)
        return report(target, current, done, plan)

    assert run("Paiement", "Livraison")["new"] == 2
    assert _keys(space, "service") == ["SRV-1", "SRV-2"]
    assert read_cartographie(space).objects["service/SRV-1"][1].documentation == "Service Paiement"


# --- C3 : la création par lot refuse une clé calculée déjà prise ----------------------


def test_creation_par_lot_refuse_une_cle_calculee_prise(space: Path) -> None:
    save_object(
        space,
        CartoObject("X", "application", "CATALOGUE", documentation="ORIGINAL"),
        create=True,
    )
    before = (space / CATALOGUE).read_bytes()
    intrus = CartoObject("Y", "application", "CATALOGUE", documentation="INTRUS")
    with pytest.raises(CartographieError) as single:
        save_object(space, intrus, create=True)
    assert single.value.code == "object_key_taken"
    with pytest.raises(CartographieError) as batch:
        save_objects(space, [(intrus, True)])
    assert (batch.value.code, batch.value.status) == ("object_key_taken", 409)
    assert batch.value.detail["key"] == "APP-CATALOGUE"
    assert (space / CATALOGUE).read_bytes() == before


def test_creation_par_lot_fichier_deja_present(space: Path) -> None:
    """Un fichier au chemin de la clé calculée, absent de la cartographie lue (illisible) :
    refusé aussi, comme par `save_object`."""
    (space / CATALOGUE).parent.mkdir(parents=True, exist_ok=True)
    (space / CATALOGUE).write_text("::: illisible\n", encoding="utf-8")
    with pytest.raises(CartographieError) as batch:
        save_objects(space, [(CartoObject("Y", "application", "CATALOGUE"), True)])
    assert batch.value.code == "object_key_taken"
    assert (space / CATALOGUE).read_text(encoding="utf-8") == "::: illisible\n"


def test_creation_par_lot_doublon_de_cle_calculee(space: Path) -> None:
    with pytest.raises(CartographieError) as batch:
        save_objects(
            space,
            [
                (CartoObject("A", "application", "CATALOGUE"), True),
                (CartoObject("B", "application", "CATALOGUE"), True),
            ],
        )
    assert batch.value.code == "object_invalid"
    assert [p.code for p in batch.value.problems] == ["object_key_duplicate"]
    assert _keys(space) == []


def test_modification_par_lot_et_type_sans_calcul(space: Path) -> None:
    save_object(space, CartoObject("X", "application", "CATALOGUE"), create=True)
    save_objects(
        space,
        [
            (CartoObject("APP-CATALOGUE", "application", "CATALOGUE", documentation="v2"), False),
            (CartoObject("PRC-1", "processus", "Vente"), True),
        ],
    )
    objects = read_cartographie(space).objects
    assert objects["application/APP-CATALOGUE"][1].documentation == "v2"
    assert "processus/PRC-1" in objects


def test_import_d_une_ligne_qui_prendrait_la_cle_d_un_objet_existant(space: Path) -> None:
    """C3 par l'import : la ligne `Y` nommée CATALOGUE désigne l'objet existant
    `APP-CATALOGUE` (même clé définitive) ; elle le met à jour, sans création fantôme ni
    suppression."""
    save_object(
        space,
        CartoObject("X", "application", "CATALOGUE", documentation="ORIGINAL"),
        create=True,
    )
    line = {"cle": "Y", "type": "application", "nom": "CATALOGUE", "documentation": "INTRUS"}
    summary = _import(space, [line], KEEP)
    assert _counts(summary) == (0, 1, 0, 0)
    assert _keys(space) == ["APP-CATALOGUE"]
