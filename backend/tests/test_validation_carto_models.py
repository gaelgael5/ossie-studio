"""Contrôles de cohérence de la cartographie dans la publication (ticket docflow
8b97e443) : la règle `carto` relit, avec le même espace, les modèles (fichier, règles,
graphique) et les processus BPMN. Ce que la règle `references` relève déjà n'est pas
répété ; un fichier de règles partagé ne donne qu'une ligne par problème."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.diagram import diagram_path, graphic_path, rules_path
from ossie_studio.cartographie.process import process_path
from ossie_studio.doc_index.rules import CartoRule
from tests.test_cartographie_diagram import GRAPHIC, MODEL, SLUG, root  # noqa: F401
from tests.test_cartographie_process import BPMN_IO

SECOND = "boutique-bis"


def _write(base: Path, rel: str, text: str) -> None:
    (base / rel).parent.mkdir(parents=True, exist_ok=True)
    (base / rel).write_text(text, encoding="utf-8")


def _found(base: Path) -> set[tuple[str, str, str, str]]:
    return {
        (f.path, f.message_code, f.level, f.args.get("detail", "")) for f in CartoRule().check(base)
    }


def test_modele_et_graphique_controles_avertissements_a_part(root: Path) -> None:  # noqa: F811
    assert _found(root) == set()
    model = root / diagram_path(SLUG)
    model.write_text(
        model.read_text(encoding="utf-8").replace(
            "      - { id: N3, element: OBJ-COMMANDE }\n",
            "      - { id: N3, element: OBJ-COMMANDE }\n      - { id: N6, element: OBJ-ABSENT }\n",
        ),
        encoding="utf-8",
    )
    graphic = root / graphic_path(SLUG)
    graphic.write_text(GRAPHIC + "  VUE-ABSENTE: {}\n", encoding="utf-8")
    found = _found(root)
    assert (diagram_path(SLUG), "model_node_not_retained", "error", "N6") in found
    # Une entrée du graphique qui ne correspond à rien : signalée sans bloquer.
    assert (graphic_path(SLUG), "graphic_entry_unknown", "warning", "VUE-ABSENTE") in found


def test_reference_cassee_d_un_modele_laissee_a_la_regle_references(root: Path) -> None:  # noqa: F811
    model = root / diagram_path(SLUG)
    model.write_text(
        model.read_text(encoding="utf-8").replace(
            "  - cartographie/objets/document-metier/obj-commande.yaml\n",
            "  - cartographie/objets/document-metier/obj-commande.yaml\n"
            "  - cartographie/objets/document-metier/obj-absent.yaml\n",
        ),
        encoding="utf-8",
    )
    assert not any(code == "model_document_missing" for _p, code, _l, _d in _found(root))


def test_fichier_de_regles_partage_une_ligne_par_probleme(root: Path) -> None:  # noqa: F811
    _write(
        root,
        diagram_path(SECOND),
        MODEL.replace("MOD-BOUTIQUE-APPLICATIF", "MOD-BOUTIQUE-BIS").replace(
            graphic_path(SLUG), graphic_path(SECOND)
        ),
    )
    _write(root, graphic_path(SECOND), GRAPHIC)
    rules = root / rules_path("standard")
    rules.write_text(
        rules.read_text(encoding="utf-8") + "  - type: inconnu\n    name: $.nom\n",
        encoding="utf-8",
    )
    lines = [f for f in CartoRule().check(root) if f.message_code == "rules_type_unknown"]
    assert [(f.path, f.level, f.args["detail"]) for f in lines] == [
        (rules_path("standard"), "error", "inconnu")
    ]


def test_processus_controle_sans_repeter_les_references(root: Path) -> None:  # noqa: F811
    # Un processus rangé sous une autre clé que son identifiant, et qui cite des objets
    # absents de cet espace.
    _write(root, process_path("PRC-AUTRE"), BPMN_IO)
    found = _found(root)
    assert any(
        (path, code, level) == (process_path("PRC-AUTRE"), "process_id_mismatch", "error")
        for path, code, level, _d in found
    )
    assert not any(code == "process_reference_unknown" for _p, code, _l, _d in found)
