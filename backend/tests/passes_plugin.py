"""Plugin pytest des deux passes (ticket 1d21cf28) : voir docs/tests-serveur.md.

Première passe : chaque test reçoit une copie de la base modèle migrée une fois
(``tests/databases.py``). Un test qui échoue n'est pas compté comme échec : il est
**mis de côté** (lettre ``R``), et la passe continue.

Deuxième passe, à la fin, dans le même lancement : les tests mis de côté sont rejoués
un par un, chacun avec une base toute neuve construite comme avant (base vide, puis
migrations jouées par l'application au démarrage). Le résultat final donne trois
listes : réussis à la première passe, réussis seulement à la deuxième (nommés un par
un, jamais silencieux : sinon les tests instables deviennent invisibles), échoués aux
deux. Seuls ces derniers font échouer le lancement ; l'erreur affichée est celle de la
deuxième passe, celle de la première est dans le fichier de résultat.

Le tout vit dans pytest lui-même, et non dans un script qui lancerait pytest deux fois :
``pytest``, un bloc, un fichier ou un seul test font ainsi les deux passes avec la même
commande (critères 6 et 10). Option ``--base-neuve`` : l'ancien comportement (base neuve
pour chaque test, une seule passe), pour chercher la cause d'un test rattrapé.

Pour le passage en parallèle (ticket 131ead21) : la mise de côté se fait dans le
rapport de chaque test, donc aussi dans un lanceur ; la deuxième passe et le résultat
seront à faire une fois, côté chef d'orchestre, à partir des rapports « mis de côté ».
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

import pytest

SET_ASIDE = "mis de côté"
FRESH_MARKER = "base_vierge"
RESULT_FILE = ".resultat-tests.txt"


@dataclass
class _Passes:
    fresh_everywhere: bool
    second_pass: bool = False
    # nodeid -> erreur complète de la première passe (phase, texte)
    first_errors: dict[str, str] = field(default_factory=dict)
    first_crash: dict[str, str] = field(default_factory=dict)
    first_passed: list[str] = field(default_factory=list)
    second_failed: set[str] = field(default_factory=set)
    second_seen: set[str] = field(default_factory=set)
    template: str | None = None
    template_built_seconds: float | None = None
    working: Any = None  # tests.databases.WorkingDatabase (pas d'import : plugin sans base)


_STATE = pytest.StashKey[_Passes]()


def state(config: pytest.Config) -> _Passes:
    return config.stash[_STATE]


def wants_fresh_database(request: pytest.FixtureRequest) -> bool:
    """Ce test doit-il avoir une base neuve (vide, migrée par l'application) ?

    Oui avec ``--base-neuve``, à la deuxième passe, et pour les tests marqués
    ``base_vierge`` (ceux qui jouent eux-mêmes des migrations sur une base vide).
    """
    passes = state(request.config)
    return (
        passes.fresh_everywhere
        or passes.second_pass
        or request.node.get_closest_marker(FRESH_MARKER) is not None
    )


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--base-neuve",
        action="store_true",
        default=False,
        help="base vide et migrations jouées pour CHAQUE test, une seule passe "
        "(ancien comportement, plus lent) : pour chercher la cause d'un test rattrapé "
        "à la deuxième passe",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.stash[_STATE] = _Passes(fresh_everywhere=bool(config.getoption("--base-neuve")))
    config.addinivalue_line(
        "markers",
        f"{FRESH_MARKER}: le test a besoin d'une base vide, non migrée (il joue lui-même "
        "des migrations) ; il en reçoit une neuve aux deux passes",
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    passes = state(item.config)
    if passes.fresh_everywhere or passes.second_pass:
        return report
    if report.failed:
        # Ni succès ni échec pour pytest : le test est rejoué à la deuxième passe. Une
        # erreur à la préparation, au test ou au nettoyage compte pareil.
        passes.first_errors.setdefault(item.nodeid, f"--- {report.when} ---\n{report.longreprtext}")
        crash = getattr(report.longrepr, "reprcrash", None)
        passes.first_crash.setdefault(
            item.nodeid, getattr(crash, "message", "") or report.longreprtext[-200:]
        )
        report.outcome = "rerun"  # type: ignore[assignment]
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(
    report: pytest.TestReport, config: pytest.Config
) -> tuple[str, str, tuple[str, dict[str, bool]]] | None:
    if report.outcome == "rerun":
        return SET_ASIDE, "R", ("MIS DE CÔTÉ", {"yellow": True})
    return None


@pytest.hookimpl(wrapper=True)
def pytest_runtestloop(session: pytest.Session) -> Generator[None, object, object]:
    result = yield
    passes = state(session.config)
    aside = [item for item in session.items if item.nodeid in passes.first_errors]
    if not aside or session.shouldfail or session.shouldstop:
        return result
    passes.second_pass = True
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_sep(
            "=",
            f"Deuxième passe : {len(aside)} test(s) mis de côté, rejoués chacun "
            "avec une base neuve",
        )
    for i, item in enumerate(aside):
        nextitem = aside[i + 1] if i + 1 < len(aside) else None
        item.ihook.pytest_runtest_protocol(item=item, nextitem=nextitem)
        if session.shouldfail or session.shouldstop:
            break
    return result


def _record(config: pytest.Config, report: pytest.TestReport) -> None:
    passes = state(config)
    if passes.second_pass:
        passes.second_seen.add(report.nodeid)
        if report.failed:
            passes.second_failed.add(report.nodeid)
    elif report.when == "call" and report.passed and report.nodeid not in passes.first_errors:
        passes.first_passed.append(report.nodeid)


class _Recorder:
    """Garde la trace des rapports (le hook de rapport n'a pas accès à la config)."""

    def __init__(self, config: pytest.Config) -> None:
        self.config = config

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        _record(self.config, report)


@pytest.hookimpl(trylast=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    session.config.pluginmanager.register(_Recorder(session.config), "ossie-passes-recorder")


def _first_passed(passes: _Passes) -> list[str]:
    # Un test réussi puis tombé à son nettoyage est mis de côté : pas dans cette liste.
    return [n for n in passes.first_passed if n not in passes.first_errors]


def _lists(passes: _Passes) -> tuple[list[str], list[str], list[str]]:
    seen, failed = passes.second_seen, passes.second_failed
    rescued = [n for n in passes.first_errors if n in seen and n not in failed]
    failed_twice = [n for n in passes.first_errors if n in passes.second_failed]
    never_rerun = [n for n in passes.first_errors if n not in passes.second_seen]
    return rescued, failed_twice, never_rerun


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    passes = state(session.config)
    _, _, never_rerun = _lists(passes)
    # Garde-fou : un test mis de côté et jamais rejoué (lancement arrêté avant la
    # deuxième passe) ne doit pas laisser croire à un succès.
    if never_rerun and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    _write_result(session.config, passes)


def _write_result(config: pytest.Config, passes: _Passes) -> None:
    if passes.fresh_everywhere or not (passes.first_passed or passes.first_errors):
        return
    rescued, failed_twice, never_rerun = _lists(passes)
    lines = ["# Résultat des deux passes (docs/tests-serveur.md)", ""]
    first_passed = _first_passed(passes)
    lines.append(f"## Réussis à la première passe ({len(first_passed)})")
    lines += first_passed
    lines += ["", f"## Réussis seulement à la deuxième passe ({len(rescued)})"]
    lines += rescued
    lines += ["", f"## Échoués aux deux passes ({len(failed_twice)})"]
    lines += failed_twice
    if never_rerun:
        lines += ["", f"## Mis de côté mais pas rejoués : lancement arrêté ({len(never_rerun)})"]
        lines += never_rerun
    if not passes.first_errors:
        lines += ["", "Deuxième passe non lancée : aucun test n'a échoué à la première passe."]
    if passes.working is not None and passes.working.rebuilt_after:
        lines += ["", "## Base de travail recopiée du modèle après ces tests"]
        lines += passes.working.rebuilt_after
    if passes.first_errors:
        lines += ["", "## Erreurs de la première passe"]
        for nodeid, text in passes.first_errors.items():
            lines += ["", f"### {nodeid}", text]
    path = config.rootpath / RESULT_FILE
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    passes = state(config)
    tr = terminalreporter
    if passes.fresh_everywhere:
        tr.write_sep("-", "--base-neuve : base neuve pour chaque test, une seule passe")
        return
    if not (passes.first_passed or passes.first_errors):
        return
    rescued, failed_twice, never_rerun = _lists(passes)
    tr.write_sep("=", "Deux passes : résultat")
    if passes.template is not None:
        built = (
            f"construite en {passes.template_built_seconds:.1f} s"
            if passes.template_built_seconds is not None
            else "reprise d'un lancement précédent"
        )
        tr.write_line(f"Base modèle {passes.template} : {built}")
    if passes.working is not None:
        tr.write_line(
            f"Base de travail : vidée {passes.working.resets} fois, recopiée du modèle "
            f"{passes.working.rebuilt} fois (schéma modifié par un test, ou vidage impossible)"
        )
        for holder in passes.working.rebuilt_after:
            tr.write_line(f"  recopiée après {holder}")
    tr.write_line(f"Réussis à la première passe : {len(_first_passed(passes))}")
    if not passes.first_errors:
        tr.write_line("Deuxième passe non lancée : aucun test n'a échoué à la première passe.")
    if rescued:
        tr.write_sep("-", f"Réussis seulement à la deuxième passe ({len(rescued)})", yellow=True)
        for nodeid in rescued:
            tr.write_line(f"{nodeid}  (1re passe : {passes.first_crash.get(nodeid, '')})")
    if failed_twice:
        tr.write_sep("-", f"Échoués aux deux passes ({len(failed_twice)})", red=True)
        for nodeid in failed_twice:
            tr.write_line(nodeid)
    if never_rerun:
        tr.write_sep(
            "-", f"Mis de côté mais pas rejoués : lancement arrêté ({len(never_rerun)})", red=True
        )
        for nodeid in never_rerun:
            tr.write_line(nodeid)
    tr.write_line(
        f"Listes complètes et erreurs de la première passe : {config.rootpath / RESULT_FILE}"
    )
