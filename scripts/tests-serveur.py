#!/usr/bin/env python3
"""Lance les tests du serveur par bloc, ou ceux qu'un changement demande.

Règle complète : le runbook « Tests du serveur : quoi lancer, et quand » (docflow
ossie-studio, Documentation). Commandes (depuis n'importe où dans le dépôt) :

    scripts/tests-serveur.py liste                 les blocs et leurs motifs
    scripts/tests-serveur.py bloc NOM [NOM...]     ces blocs seulement (« sans-base » existe)
    scripts/tests-serveur.py changement [--base dev] [--dry-run]
                                                   les blocs touchés depuis `dev`, + sans-base
    scripts/tests-serveur.py tout                  la suite complète (avant une fusion vers main)

Les tests passent en parallèle sur N lanceurs (`--lanceurs N`, avant la commande ;
par défaut le nombre de cœurs de la machine, 1 = un seul processus, sans parallèle).
Les arguments après `--` sont transmis à pytest (ex. `-x`, `--durations=20`). Le
script se lance avec l'interpréteur du venv du serveur (celui qui a pytest) :
`backend/.venv/bin/python scripts/tests-serveur.py ...`, ou `PYTEST_PYTHON=...`.
Le contour des blocs est écrit dans backend/tests/blocks.py, et nulle part ailleurs.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"


def _load_blocks():  # type: ignore[no-untyped-def]
    # Import par chemin : blocks.py n'a aucune dépendance, pas besoin du venv.
    spec = importlib.util.spec_from_file_location("ossie_blocks", BACKEND / "tests" / "blocks.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


blocks = _load_blocks()


# Réglé par `--lanceurs` dans main() ; lu par run_pytest.
WORKERS = 1


def default_workers() -> int:
    """Un lanceur par cœur (ticket 131ead21) : la machine de test en a 4. Les cœurs
    réellement attribués au processus (conteneur, `taskset`) plutôt que ceux de l'hôte."""
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


def run_pytest(names: list[str] | None, extra: list[str]) -> int:
    """names=None : suite complète. Sinon, un `--bloc` par nom."""
    python = os.environ.get("PYTEST_PYTHON", sys.executable)
    cmd = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if WORKERS > 1:
        # worksteal : un lanceur qui a fini sa part reprend des tests à un autre. Les
        # durées des fichiers vont de quelques secondes à plusieurs minutes ; un partage
        # fixé d'avance laisserait des cœurs inoccupés à la fin.
        cmd += ["-n", str(WORKERS), "--dist", "worksteal"]
    for n in names or []:
        cmd += ["--bloc", n]
    cmd += extra
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=BACKEND)  # noqa: S603 - commande construite ici


def changed_files(base: str) -> list[str]:
    """Fichiers modifiés par rapport à `base` : commits, état de travail et fichiers neufs."""

    def git(*args: str) -> str:
        cmd = ["git", *args]
        return subprocess.run(  # noqa: S603
            cmd, cwd=ROOT, check=True, capture_output=True, text=True
        ).stdout

    # merge-base : on compare à l'endroit où la branche a quitté `base`, pas à sa pointe.
    fork = git("merge-base", base, "HEAD").strip()
    names = set(git("diff", "--name-only", fork).split())
    names |= set(git("ls-files", "--others", "--exclude-standard").split())
    return sorted(names)


def cmd_liste(_: argparse.Namespace, __: list[str]) -> int:
    for name, patterns in blocks.BLOCKS.items():
        print(f"{name}\n    fichiers : {', '.join(patterns)}")
        code = [p for p, b in blocks.CODE_BLOCKS.items() if name in b]
        print(f"    code     : {', '.join(code) or '(aucun dossier de code)'}")
    print(f"{blocks.SANS_BASE}\n    les tests qui n'utilisent aucune base, tous fichiers confondus")
    return 0


def cmd_bloc(args: argparse.Namespace, extra: list[str]) -> int:
    known = [*blocks.BLOCKS, blocks.SANS_BASE]
    unknown = [n for n in args.noms if n not in known]
    if unknown:
        print(f"Bloc inconnu : {', '.join(unknown)}. Blocs disponibles :", file=sys.stderr)
        for n in known:
            print(f"  {n}", file=sys.stderr)
        print("Rien n'a été lancé.", file=sys.stderr)
        return 2
    return run_pytest(args.noms, extra)


def cmd_changement(args: argparse.Namespace, extra: list[str]) -> int:
    files = changed_files(args.base)
    if not files:
        print(f"Aucun fichier modifié par rapport à {args.base} : rien à lancer.")
        return 0
    chosen, why = blocks.blocks_for_change(files, ROOT)
    if chosen is None:
        print("Tous les tests, parce que :")
        for line in why:
            print(f"  - {line}")
        if args.dry_run:
            return 0
        return run_pytest(None, extra)
    if not chosen:
        print(
            "Seuls l'écran (frontend/) ou la documentation ont changé : "
            "aucun test du serveur à lancer."
        )
        return 0
    names = [*sorted(chosen), blocks.SANS_BASE]
    print(f"Blocs à lancer : {', '.join(names)}")
    if args.dry_run:
        return 0
    return run_pytest(names, extra)


def main() -> int:
    argv = sys.argv[1:]
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1 :]
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--lanceurs",
        type=int,
        default=default_workers(),
        metavar="N",
        help="nombre de lanceurs en parallèle (défaut : nombre de cœurs ; 1 = sans parallèle)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("liste", help="liste les blocs").set_defaults(fn=cmd_liste)
    p = sub.add_parser("bloc", help="lance des blocs par leur nom")
    p.add_argument("noms", nargs="+")
    p.set_defaults(fn=cmd_bloc)
    p = sub.add_parser("changement", help="lance ce que demande le changement depuis la base")
    p.add_argument("--base", default="dev")
    p.add_argument("--dry-run", action="store_true", help="dit quoi lancer sans lancer")
    p.set_defaults(fn=cmd_changement)
    sub.add_parser("tout", help="suite complète").set_defaults(
        fn=lambda *_: run_pytest(None, extra)
    )
    args = parser.parse_args(argv)
    if args.lanceurs < 1:
        parser.error("--lanceurs : au moins 1")
    global WORKERS
    WORKERS = args.lanceurs
    return int(args.fn(args, extra))


if __name__ == "__main__":
    sys.exit(main())
