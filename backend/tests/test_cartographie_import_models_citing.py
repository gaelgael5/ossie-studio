"""Ticket c2639308 : l'aperçu d'un import annonce les modèles qui citent un objet que
l'import va supprimer. Un avertissement : l'objet est supprimé quand même (décision du
ticket 6d36073b), et aucun modèle n'est réécrit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.imports.declaration import ALL, KEEP
from ossie_studio.imports.engine import Example, Record, deletion_plan, report, transform

TEMPLATE = '{"cle": $.cle, "nom": $.nom}'


def _model(slug: str, name: str, keys: list[str]) -> str:
    documents = "".join(f"- cartographie/objets/application/{k.lower()}.yaml\n" for k in keys)
    return (
        f"id: MOD-{slug.upper()}\nnom: {name}\nregles: cartographie/regles/standard.rules.yaml\n"
        f"graphique: cartographie/modeles/{slug}.graphique.yaml\n"
        f"documents:\n{documents}elements: [{', '.join(keys)}]\n"
    )


def _root(tmp_path: Path) -> Path:
    files = {
        "cartographie/types/application.schema.yaml": (
            "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        ),
        "cartographie/modeles/flux.modele.yaml": _model("flux", "Flux", ["APP-A", "APP-B"]),
        "cartographie/modeles/vue-a.modele.yaml": _model("vue-a", "Vue A", ["APP-A"]),
        "cartographie/modeles/casse.modele.yaml": "pas: [un modèle",
    }
    for key in ("APP-A", "APP-B", "APP-C", "APP-D"):
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {key}\n"
        )
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def _trial(root: Path, kept_rows: list[str], deletion: str) -> dict[str, Any]:
    target = target_of(read_cartographie(root), "application", root)
    rows = [Record({"cle": k, "nom": k}, f"ligne {i + 2}") for i, k in enumerate(kept_rows)]
    done = transform(target, TEMPLATE, Example(rows))
    current = list(target.current())
    plan = deletion_plan(target, current, done, deletion)
    return report(target, current, done, plan)


def test_chaque_modele_nomme_une_fois_avec_ses_objets(tmp_path: Path) -> None:
    root = _root(tmp_path)
    trial = _trial(root, ["APP-C"], ALL)
    assert trial["deleted"] == 3
    assert trial["models_citing"] == [
        {"slug": "flux", "name": "Flux", "objects": ["application/APP-A", "application/APP-B"]},
        {"slug": "vue-a", "name": "Vue A", "objects": ["application/APP-A"]},
    ]
    # Rien n'est écrit, et les modèles ne sont pas touchés.
    assert (root / "cartographie/objets/application/app-a.yaml").is_file()
    assert "APP-A" in (root / "cartographie/modeles/vue-a.modele.yaml").read_text()


def test_objets_supprimes_cites_par_aucun_modele(tmp_path: Path) -> None:
    trial = _trial(_root(tmp_path), ["APP-A", "APP-B", "APP-C"], ALL)
    assert trial["deleted"] == 1 and trial["models_citing"] == []


def test_objets_gardes_par_la_strategie(tmp_path: Path) -> None:
    trial = _trial(_root(tmp_path), ["APP-C"], KEEP)
    assert trial["deleted"] == 0 and trial["models_citing"] == []
