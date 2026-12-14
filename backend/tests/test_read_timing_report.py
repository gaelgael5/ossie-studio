"""Synthèse des mesures de lecture (ticket 25deec5e) : le script `scripts/read_timing_report.py`,
chargé par son chemin. Le calcul (lecture des lignes, agrégats, JSON, tableau) est testé sur
des lignes de journal d'exemple ; la lecture par SSH, avec un faux `ssh` et un faux `docker`
placés en tête du PATH (machine injoignable, conteneur absent, journal lu)."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "read_timing_report.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("read_timing_report", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # les dataclasses retrouvent leur module
    spec.loader.exec_module(module)
    return module


rtr = _load()

FICHE = "GET /api/spaces/{space_id}/cartographie/objets/{type}/{key}"
MCP = "mcp:read_document"


def _event(label: str = FICHE, **fields: Any) -> str:
    """Une ligne telle que l'écrit structlog (JSONRenderer) dans le conteneur."""
    data: dict[str, Any] = {
        "read_label": label,
        "read_function": "read_branch",
        "outcome": "ok",
        "total_ms": 100.0,
        "space_id": "3f0c",
        "branch": "main",
    }
    data.update(fields)
    data.update(event="read_timing", level="info")
    data.setdefault("timestamp", "2026-12-04T09:00:00.000000Z")
    return json.dumps(data)


# Une campagne d'exemple : fiche avec brouillon (création puis à jour), fiche sans
# brouillon (lecture publiée, sans étape de worktree), primitive MCP en erreur, et des
# lignes à ignorer.
CAMPAGNE = [
    "INFO:     Started server process [1]",
    _event(
        total_ms=200.0,
        copy_lock_wait_ms=10.0,
        align_ms=40.0,
        view_lock_wait_ms=0.0,
        draft_load_ms=10.0,
        worktree_ms=100.0,
        index_compare_ms=20.0,
        has_draft=True,
        worktree_reason="created",
        timestamp="2026-12-04T09:00:01.000000Z",
    ),
    _event(
        total_ms=50.0,
        copy_lock_wait_ms=0.0,
        view_lock_wait_ms=5.0,
        draft_load_ms=5.0,
        worktree_ms=5.0,
        read_fn_ms=25.0,
        has_draft=True,
        worktree_reason="up_to_date",
        timestamp="2026-12-04T09:00:02.000000Z",
    ),
    _event(
        total_ms=20.0,
        copy_lock_wait_ms=2.0,
        read_fn_ms=16.0,
        has_draft=False,
        timestamp="2026-12-04T09:05:00.000000Z",
    ),
    _event(
        MCP,
        read_function="indexed_view",
        outcome="branch_not_found",
        total_ms=40.0,
        copy_lock_wait_ms=1.0,
        align_ms=38.0,
        published_only=True,
        timestamp="2026-12-04T09:10:00.000000Z",
    ),
    "pas du JSON du tout",
    '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": "lent"}',
    '{"event": "read_timing_failed", "read_function": "read_branch"}',
    'INFO:     172.18.0.4:0 - "GET /api/health HTTP/1.1" 200 OK',
]


def _report(lines: list[str]) -> dict[str, Any]:
    reads, _ = rtr.collect(lines, rtr.Window())
    result: dict[str, Any] = rtr.build_report(reads, {"file": "campagne.log"})
    return result


# --- Lecture des lignes --------------------------------------------------------------


def test_une_ligne_qui_n_est_pas_un_read_timing_valide_est_ignoree() -> None:
    for line in [
        "",
        "pas du JSON",
        "{ tronqué",
        "[1, 2]",
        '{"event": "http_request", "read_label": "x", "outcome": "ok", "total_ms": 1}',
        '{"event": "read_timing_failed", "read_function": "read_branch"}',
        '{"event": "read_timing", "outcome": "ok", "total_ms": 1}',  # sans étiquette
        '{"event": "read_timing", "read_label": "x", "total_ms": 1}',  # sans issue
        '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": "lent"}',
        '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": true}',
        '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": -1}',
        '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": 1e999}',
        '{"event": "read_timing", "read_label": "x", "outcome": "ok", "total_ms": 1'
        + "0" * 400
        + "}",
        "[" * 100_000,
    ]:
        assert rtr.parse_line(line) is None, line
    reads, rejected = rtr.collect(CAMPAGNE, rtr.Window())
    assert len(reads) == 4
    # Le total_ms illisible est signalé ; read_timing_failed n'est pas un read_timing.
    assert rejected == 1


def test_journal_rendu_pour_un_terminal_signale_plutot_que_periode_vide() -> None:
    console = "2026-12-04T09:00:00Z [info     ] read_timing    read_label=x total_ms=3.0"
    reads, rejected = rtr.collect([console], rtr.Window())
    assert reads == [] and rejected == 1


def test_prefixes_de_docker_toleres() -> None:
    line = _event(has_draft=True)
    for prefixed in (
        f"2026-12-04T09:00:00.123456789Z {line}",  # docker logs --timestamps
        f"backend-1  | {line}",  # docker compose logs
    ):
        read = rtr.parse_line(prefixed)
        assert read is not None and read.label == FICHE and read.has_draft


def test_lecture_sans_certaines_etapes() -> None:
    read = rtr.parse_line(_event(total_ms=20.0, copy_lock_wait_ms=2.0, read_fn_ms=16.0))
    assert read is not None
    assert read.steps == {"copy_lock_wait": 2.0, "read_fn": 16.0}
    assert read.worktree_reason is None and read.has_draft is False
    stats = _report(CAMPAGNE)["labels"][FICHE]["without_draft"]
    # Étape non franchie : part nulle, et le reste de la durée hors étapes.
    assert stats["step_share_pct"]["worktree"] == 0.0
    assert stats["step_share_pct"]["copy_lock_wait"] == 10.0
    assert stats["step_share_pct"]["read_fn"] == 80.0
    assert stats["step_share_pct"]["other"] == 10.0
    assert stats["step_reads"]["worktree"] == 0
    assert stats["worktree_reason"] == {"none": 1}


def test_etape_inconnue_reprise_apres_les_etapes_connues() -> None:
    report = _report([_event(total_ms=10.0, nouvelle_ms=5.0)])
    shares = report["labels"][FICHE]["all"]["step_share_pct"]
    assert list(shares)[-2:] == ["nouvelle", "other"]
    assert shares["nouvelle"] == 50.0


# --- Agrégats ------------------------------------------------------------------------


def test_mediane_p95_max() -> None:
    lines = [_event(total_ms=float(ms)) for ms in range(1, 21)]
    stats = _report(lines)["labels"][FICHE]["all"]
    assert stats["reads"] == 20
    # p95 au rang le plus proche : la 19e des 20 valeurs triées.
    assert stats["total_ms"] == {"median": 10.5, "p95": 19.0, "max": 20.0}
    single = _report([_event(total_ms=7.5)])["labels"][FICHE]["all"]
    assert single["total_ms"] == {"median": 7.5, "p95": 7.5, "max": 7.5}


def test_part_moyenne_des_etapes() -> None:
    lines = [
        _event(total_ms=100.0, read_fn_ms=50.0),
        _event(total_ms=10.0, read_fn_ms=10.0),
        _event(total_ms=0.0),  # durée nulle : aucune part
    ]
    stats = _report(lines)["labels"][FICHE]["all"]
    assert stats["step_share_pct"]["read_fn"] == 75.0
    assert stats["step_share_pct"]["other"] == 25.0
    assert stats["reads"] == 3


def test_lecture_en_erreur_comptee_avec_son_issue() -> None:
    stats = _report(CAMPAGNE)["labels"][MCP]["all"]
    assert stats["reads"] == 1
    assert stats["outcomes"] == {"branch_not_found": 1}
    assert stats["total_ms"]["max"] == 40.0  # sa durée compte
    assert stats["step_share_pct"]["align"] == 95.0


def test_avec_et_sans_brouillon_separes() -> None:
    fiche = _report(CAMPAGNE)["labels"][FICHE]
    assert fiche["all"]["reads"] == 3
    assert fiche["with_draft"]["reads"] == 2
    assert fiche["without_draft"]["reads"] == 1
    assert fiche["with_draft"]["worktree_reason"] == {"up_to_date": 1, "created": 1}
    assert fiche["all"]["worktree_reason"] == {"up_to_date": 1, "created": 1, "none": 1}
    assert fiche["with_draft"]["total_ms"]["max"] == 200.0
    # has_draft absent (lecture publiée seule) : sans brouillon.
    mcp = _report(CAMPAGNE)["labels"][MCP]
    assert mcp["with_draft"]["reads"] == 0 and mcp["without_draft"]["reads"] == 1
    # Groupe vide : mêmes clés, valeurs nulles (diff stable).
    assert mcp["with_draft"]["total_ms"] == {"median": None, "p95": None, "max": None}
    assert mcp["with_draft"]["step_share_pct"]["read_fn"] is None


def test_report_json_stable_et_ordonne() -> None:
    report = _report(CAMPAGNE)
    assert report["format"] == "read_timing_report/1"
    assert report["reads"] == 4
    assert list(report["labels"]) == [FICHE, MCP]
    assert report["first_event"] == "2026-12-04T09:00:01.000000Z"
    assert report["last_event"] == "2026-12-04T09:10:00.000000Z"
    # L'ordre des lignes ne change rien au rendu : deux campagnes se comparent par diff.
    shuffled = _report(list(reversed(CAMPAGNE)))
    assert json.dumps(report, indent=2) == json.dumps(shuffled, indent=2)


# --- Période -------------------------------------------------------------------------


def test_periode_relative_ou_absolue() -> None:
    now = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    assert rtr.parse_when("1h", now) == (datetime(2026, 12, 4, 9, 0, tzinfo=UTC), "3600s")
    assert rtr.parse_when("1h30m", now)[1] == "5400s"
    assert rtr.parse_when("2d", now)[1] == "172800s"
    moment, docker = rtr.parse_when("2026-12-04T08:15:00Z", now)
    assert moment == datetime(2026, 12, 4, 8, 15, tzinfo=UTC)
    assert docker == "2026-12-04T08:15:00Z"
    with pytest.raises(ValueError, match="période illisible"):
        rtr.parse_when("hier", now)


def test_fenetre_appliquee_a_un_fichier(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = tmp_path / "campagne.log"
    log.write_text("\n".join(CAMPAGNE) + "\n", encoding="utf-8")
    code = rtr.main(
        [
            "--file",
            str(log),
            "--since",
            "2026-12-04T09:01:00Z",
            "--until",
            "2026-12-04T09:06:00Z",
            "--json",
        ]
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reads"] == 1
    assert report["labels"][FICHE]["without_draft"]["reads"] == 1


def test_periode_illisible_code_non_nul(capsys: pytest.CaptureFixture[str]) -> None:
    assert rtr.main(["--file", "-", "--since", "hier"]) == rtr.EXIT_USAGE
    assert "période illisible" in capsys.readouterr().err


# --- Sorties -------------------------------------------------------------------------


def test_periode_vide(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = tmp_path / "vide.log"
    log.write_text("INFO:     Started server process [1]\n", encoding="utf-8")
    assert rtr.main(["--file", str(log)]) == 0
    assert capsys.readouterr().out.strip() == "aucune lecture mesurée sur la période"
    assert rtr.main(["--file", str(log), "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["labels"] == {}
    assert "aucune lecture mesurée sur la période" in captured.err


def test_tableau_une_ligne_par_etiquette(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = tmp_path / "campagne.log"
    log.write_text("\n".join(CAMPAGNE) + "\n", encoding="utf-8")
    assert rtr.main(["--file", str(log)]) == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    fiche = next(line for line in lines if line.startswith(FICHE) and "  " in line)
    mcp = next(line for line in lines if line.startswith(MCP) and "  " in line)
    # Lectures, avec brouillon, erreurs, médiane, p95, max.
    assert fiche.split()[-6:] == ["3", "2", "0", "50.0", "200.0", "200.0"]
    assert mcp.split()[-6:] == ["1", "0", "1", "40.0", "40.0", "40.0"]
    assert "erreur branch_not_found" in captured.out
    assert "création (created)" in captured.out
    assert "1 ligne(s) mentionnent read_timing" in captured.err


def test_entree_standard(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(CAMPAGNE) + "\n"))
    assert rtr.main(["--file", "-", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["reads"] == 4


def test_fichier_illisible(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert rtr.main(["--file", str(tmp_path / "absent.log")]) == rtr.EXIT_READ_FAILED
    assert "journal illisible" in capsys.readouterr().err


def test_aide_decrit_le_format_json_et_la_campagne(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        rtr.main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert "read_timing_report/1" in out
    assert "step_share_pct" in out
    assert "lancer une campagne de mesure" in out


# --- Lecture par SSH (faux ssh, faux docker) -----------------------------------------

FAKE_SSH = """#!/bin/sh
# Faux ssh : machine injoignable sur demande, sinon joue la commande « distante » ici.
printf '%s\\n' "$@" > "$FAKE_SSH_ARGS"
if [ -n "$FAKE_SSH_UNREACHABLE" ]; then
  echo "ssh: connect to host $5 port 22: Connection refused" >&2
  exit 255
fi
for last; do :; done
exec sh -c "$last"
"""

FAKE_DOCKER = """#!/bin/sh
# Faux docker : trace ses appels ; conteneur absent ou démon refusé sur demande.
printf '%s\\n' "$*" >> "$FAKE_DOCKER_CALLS"
case "$1" in
  inspect)
    if [ -n "$FAKE_NO_CONTAINER" ]; then
      echo "Error: No such container: ossie-studio-backend-1" >&2; exit 1
    fi
    if [ -n "$FAKE_DOCKER_DENIED" ]; then
      echo "permission denied while trying to connect to the Docker daemon socket" >&2; exit 1
    fi
    echo x ;;
  logs)
    cat "$FAKE_DOCKER_LOG"
    echo 'INFO:     172.18.0.4:0 - "GET /api/health HTTP/1.1" 200 OK' >&2 ;;
  *) exit 2 ;;
esac
"""


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un faux `ssh` et un faux `docker` en tête du PATH ; rend le dossier de travail."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("ssh", FAKE_SSH), ("docker", FAKE_DOCKER)):
        exe = bin_dir / name
        exe.write_text(body, encoding="utf-8")
        exe.chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("\n".join(CAMPAGNE) + "\n", encoding="utf-8")
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_SSH_ARGS", str(tmp_path / "ssh.args"))
    monkeypatch.setenv("FAKE_DOCKER_CALLS", str(tmp_path / "docker.calls"))
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    monkeypatch.setenv(rtr.HOST_ENV, "banc")
    return tmp_path


def test_ssh_lit_le_journal_du_conteneur(machine: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert rtr.main(["--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reads"] == 4
    assert report["source"]["host"] == "banc"
    assert report["source"]["since"] == "1h"
    ssh_args = (machine / "ssh.args").read_text(encoding="utf-8").splitlines()
    assert "BatchMode=yes" in ssh_args and "banc" in ssh_args
    # Lecture seule : rien d'autre que inspect et logs, sur la dernière heure.
    calls = (machine / "docker.calls").read_text(encoding="utf-8").splitlines()
    assert calls == [
        "inspect --type container --format x ossie-studio-backend-1",
        "logs --since 3600s ossie-studio-backend-1",
    ]


def test_ssh_autre_fenetre_et_autre_conteneur(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = rtr.main(["--host", "banc2", "--container", "autre", "--since", "30m", "--until", "10m"])
    assert code == 0
    assert "banc2" in (machine / "ssh.args").read_text(encoding="utf-8").splitlines()
    assert FICHE in capsys.readouterr().out
    calls = (machine / "docker.calls").read_text(encoding="utf-8").splitlines()
    assert calls[-1] == "logs --since 1800s --until 600s autre"


def test_machine_injoignable(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_SSH_UNREACHABLE", "1")
    assert rtr.main([]) == rtr.EXIT_UNREACHABLE != 0
    captured = capsys.readouterr()
    assert "machine injoignable par SSH : banc" in captured.err
    assert "Connection refused" in captured.err
    assert captured.out == ""


def test_conteneur_absent(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_NO_CONTAINER", "1")
    assert rtr.main([]) == rtr.EXIT_NO_CONTAINER != 0
    captured = capsys.readouterr()
    assert "conteneur absent sur banc : ossie-studio-backend-1" in captured.err
    assert captured.out == ""
    # Le journal n'a pas été demandé.
    calls = (machine / "docker.calls").read_text(encoding="utf-8").splitlines()
    assert [call.split()[0] for call in calls] == ["inspect"]


def test_docker_refuse(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_DOCKER_DENIED", "1")
    assert rtr.main([]) == rtr.EXIT_READ_FAILED
    assert "permission denied" in capsys.readouterr().err


def test_ssh_absent_du_poste(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert rtr.main(["--host", "banc"]) == rtr.EXIT_UNREACHABLE
    assert "ssh introuvable" in capsys.readouterr().err


def test_machine_non_precisee(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Aucune machine par défaut : sans --host ni variable d'environnement, refus d'usage
    avant tout appel SSH."""
    monkeypatch.delenv(rtr.HOST_ENV)
    assert rtr.main([]) == rtr.EXIT_USAGE
    assert "machine non précisée" in capsys.readouterr().err
    assert not (machine / "ssh.args").exists()
