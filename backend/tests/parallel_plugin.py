"""Passage en parallèle des tests (ticket 131ead21) : le lien entre pytest-xdist et les
deux passes (``passes_plugin.py``). Voir le runbook « Tests du serveur : quoi lancer, et
quand » (docflow ossie-studio, Documentation).

Avec ``-n N``, pytest-xdist lance N lanceurs (des processus pytest) qui se partagent la
première passe ; le processus de départ devient le chef d'orchestre. Ce qui en découle :

- une base par lanceur : les fixtures de session (``tests/conftest.py``) vivent dans
  chaque lanceur, donc chacun copie le modèle dans sa propre base de travail, nommée
  d'après le numéro de son processus (``tests/databases.py``). Le modèle, lui, est
  partagé en lecture seule (il refuse toute connexion) ;
- la mise de côté se fait dans le rapport de chaque test ; le chef d'orchestre reçoit
  ces rapports, tient les listes, puis rejoue seul, après les lanceurs, les tests mis de
  côté avec une base neuve : la deuxième passe reste celle du ticket 1d21cf28 ;
- ce module ajoute deux choses : un lanceur qui meurt en plein test (le test « fait
  tomber » son processus) voit ce test mis de côté et rejoué à la deuxième passe, comme
  tout autre échec, au lieu d'un échec sans seconde chance ; et chaque lanceur rend en
  partant l'état de sa base de travail, pour le résultat.

Sans ``-n`` (ou ``-n 0``), rien de ce module ne sert : c'est le comportement du ticket
précédent. Le nombre de lanceurs par défaut (le nombre de cœurs) est fixé par
``scripts/tests-serveur.py`` et non ici : un ``pytest tests/test_x.py::test_y`` tout
court ne paie pas le démarrage de plusieurs lanceurs pour un seul test.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.passes_plugin import is_worker, local_db_summary, state

_OUTPUT_KEY = "ossie_db"


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Lanceur : rend l'état de sa base de travail au chef d'orchestre."""
    if is_worker(session.config):
        summary = local_db_summary(state(session.config))
        if summary is not None:
            summary["name"] = f"{summary['name']} ({session.config.workerinput['workerid']})"
        session.config.workeroutput[_OUTPUT_KEY] = summary  # type: ignore[attr-defined]


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object | None) -> None:
    """Chef d'orchestre : garde ce que le lanceur qui s'arrête a rendu."""
    summary = getattr(node, "workeroutput", {}).get(_OUTPUT_KEY)
    if summary is not None:
        state(node.config).workers.append(summary)


@pytest.hookimpl(optionalhook=True)
def pytest_handlecrashitem(crashitem: str, report: pytest.TestReport, sched: Any) -> None:
    """Chef d'orchestre : le test en cours dans un lanceur mort est mis de côté.

    pytest-xdist le compterait comme échoué, sans deuxième passe. Il est ici rejoué par
    le chef d'orchestre avec une base neuve, comme tout test tombé à la première passe ;
    s'il retombe, le lancement échoue. Avec ``--base-neuve`` (une seule passe), il reste
    un échec.
    """
    passes = state(report.node.config)  # type: ignore[attr-defined]
    if not passes.fresh_everywhere:
        report.outcome = "rerun"  # type: ignore[assignment]
