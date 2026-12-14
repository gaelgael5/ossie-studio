#!/usr/bin/env python3
"""Synthèse des mesures de lecture `read_timing` d'une machine de test, par étiquette
(ticket 25deec5e, epic « Métriques de lecture » 9ad3c32a).

Pourquoi : chaque lecture de haut niveau du backend émet un événement `read_timing`
(ticket b1063fe5) ; un à un, ils ne disent pas « où part le temps quand on charge un
document ». Ce script les résume sur une période, par écran ou primitive, pour comparer
deux campagnes (avant / après la bascule raw, ticket 1e5b3664) et décider de la suite.

Source : le flux du conteneur backend (`docker logs`, lu par SSH, en lecture seule : rien
n'est modifié ni redémarré sur la machine), ou un fichier de journal déjà recueilli. Une
ligne qui n'est pas un `read_timing` JSON valide est ignorée.

Python 3.11 ou plus, bibliothèque standard seule.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeGuard

FORMAT = "read_timing_report/1"
EVENT = "read_timing"
# Aucune machine par défaut écrite ici : l'alias SSH dépend du poste de chacun. Il vient
# de --host, sinon de cette variable d'environnement.
HOST_ENV = "OSSIE_TIMING_HOST"
# Projet compose fixé par dev-deploy.sh (COMPOSE_PROJECT_NAME=ossie-studio), service backend.
DEFAULT_CONTAINER = "ossie-studio-backend-1"
DEFAULT_SINCE = "1h"
NO_READS = "aucune lecture mesurée sur la période"

# Étapes connues (champ `<étape>_ms`), dans l'ordre d'une lecture ; une étape inconnue
# (ajoutée plus tard au backend) est reprise après elles.
STEPS = (
    "copy_lock_wait",
    "align",
    "view_lock_wait",
    "draft_load",
    "worktree",
    "index_compare",
    "read_fn",
    "draft_db",
    "git_blob",
    "raw_db",
)
STEP_NAMES = {
    "copy_lock_wait": "attente verrou copie",
    "align": "réalignement copie",
    "view_lock_wait": "attente verrou vue",
    "draft_load": "chargement brouillon",
    "worktree": "préparation worktree",
    "index_compare": "comparaison index",
    "read_fn": "lecture disque",
    "draft_db": "brouillon en base",
    "git_blob": "blob git",
    "raw_db": "raw en base",
}
OTHER = "other"  # part de la durée totale hors des étapes mesurées

WORKTREE_REASONS = ("up_to_date", "created", "missing_stamp", "head_moved", "draft_changed")
REASON_NAMES = {
    "up_to_date": "à jour",
    "created": "création",
    "missing_stamp": "témoin absent",
    "head_moved": "tête bougée",
    "draft_changed": "brouillon changé",
}
NO_WORKTREE = "none"  # lecture sans préparation de worktree (lecture publiée)

GROUPS = (("all", "tous"), ("with_draft", "avec brouillon"), ("without_draft", "sans brouillon"))

EXIT_OK = 0
EXIT_READ_FAILED = 1
EXIT_USAGE = 2
EXIT_UNREACHABLE = 3
EXIT_NO_CONTAINER = 4

# Codes de sortie du petit script joué sur la machine (255 est celui d'ssh en échec).
_REMOTE_NO_CONTAINER = 64
_REMOTE_DOCKER_FAILED = 65
_SSH_FAILED = 255

_DURATION = re.compile(r"(?:\d+(?:\.\d+)?[smhd])+")
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([smhd])")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_MENTIONS_EVENT = re.compile(r"\bread_timing\b")

HELP = """\
Résume les événements read_timing du backend d'une machine de test, par étiquette
(gabarit de route HTTP « GET /api/… » ou primitive « mcp:<nom> ») : nombre de lectures,
erreurs, durée totale médiane, 95e centile et maximum, part moyenne de chaque étape dans
la durée totale, répartition des motifs de préparation du worktree ; le tout pour toutes
les lectures, puis séparément avec brouillon et sans brouillon.

Lecture seule : sur la machine, seuls « docker inspect » et « docker logs » sont lancés.
"""

EPILOG = f"""\
période (--since, --until) :
  durée relative (1h, 30m, 90s, 2d, 1h30m) ou date ISO (2026-12-04, 2026-12-04T09:30,
  2026-12-04T09:30:00Z) ; une date sans fuseau est l'heure locale du poste. Par SSH,
  défaut --since {DEFAULT_SINCE} (la fenêtre est appliquée par docker logs). Avec --file,
  pas de filtre par défaut ; sinon filtre sur l'horodatage de chaque événement.

définitions :
  médiane, p95, max : sur total_ms, lectures en erreur comprises (p95 au rang le plus
    proche : une durée réellement observée).
  part des étapes : moyenne, sur les lectures, de <étape>_ms / total_ms (une étape non
    franchie compte 0) ; « hors étapes » (other) est le reste de la durée totale.
  raw_db : lecture du raw des sources en base, depuis la bascule raw (ticket 1e5b3664) ;
    une campagne d'avant la bascule n'a pas cette étape (le raw s'y lisait dans Git :
    worktree, read_fn, git_blob). Lectures du raw en base hors d'une lecture englobante :
    leur propre ligne de fonction (raw_text, db_raw_contracts…), même étiquette.
  avec brouillon : has_draft vrai ; sans brouillon : has_draft faux ou absent (lecture
    publiée seule).
  motif du worktree : worktree_reason ; « none » = lecture sans worktree.

sortie JSON (--json), format « {FORMAT} » :
  {{
    "format": "{FORMAT}",
    "source": {{"host", "container", "file", "since", "until"}},
    "first_event", "last_event": horodatages du premier et du dernier événement retenus,
    "reads": nombre total de lectures,
    "labels": {{
      "<étiquette>": {{             (étiquettes par ordre alphabétique)
        "all" | "with_draft" | "without_draft": {{
          "reads": n,
          "outcomes": {{"ok": n, "<code d'erreur>": n}},
          "total_ms": {{"median", "p95", "max"}}   (null sans lecture),
          "step_share_pct": {{"<étape>": %, …, "other": %}}  (toutes les étapes connues),
          "step_reads": {{"<étape>": lectures où l'étape a été franchie}},
          "worktree_reason": {{"<motif>": n, "none": n}}
        }}
      }}
    }}
  }}
  Clés dans un ordre fixe, une valeur par ligne, ms et % arrondis au dixième : deux
  campagnes se comparent par « diff -u avant.json apres.json ». Pour un diff où chaque
  ligne dit son chemin (étiquette / groupe / mesure) :
    jq -r 'paths(scalars) as $p | "\\($p | map(tostring) | join(" / ")) = \\(getpath($p))"'
  Période vide : labels vide, et sur la sortie d'erreur le message
  « {NO_READS} ».

lancer une campagne de mesure :
  1. Déployer sur la machine la version à mesurer (./dev-deploy.sh), noter l'heure.
  2. Faire les chargements à mesurer : fiches d'objets de cartographie (avec et sans
     brouillon, rechargement immédiat…), appel MCP read_document…
  3. Depuis le poste de développement :
       python3 scripts/read_timing_report.py --host <alias> --since 30m
       python3 scripts/read_timing_report.py --host <alias> --since 30m --json > avant.json
     (ou {HOST_ENV}=<alias> une fois pour toutes, sans --host)
     Garder aussi le journal brut pour rejouer la campagne plus tard :
       ssh <alias> docker logs --since 30m {DEFAULT_CONTAINER} > avant.log 2>&1
       python3 scripts/read_timing_report.py --file avant.log
     À faire AVANT le déploiement suivant : dev-deploy.sh recrée le conteneur, et son
     journal part avec lui.
  4. Après la nouvelle version, même parcours, puis : diff -u avant.json apres.json

codes de sortie :
  0 synthèse affichée, y compris « {NO_READS} »
  1 lecture impossible (docker en échec sur la machine, fichier illisible)
  2 arguments invalides
  3 machine injoignable par SSH
  4 conteneur absent

L'alias SSH doit permettre une connexion sans mot de passe (BatchMode), sous un compte
qui a le droit de lancer docker.
"""


class FetchError(Exception):
    """Le journal n'a pas pu être lu : message pour la personne, code de sortie."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class Read:
    """Une lecture mesurée, réduite à ce que la synthèse utilise."""

    label: str
    outcome: str
    total_ms: float
    steps: dict[str, float]
    has_draft: bool
    worktree_reason: str | None
    timestamp: datetime | None
    stamp: str | None  # horodatage tel qu'écrit dans le journal


@dataclass(frozen=True)
class Window:
    """Bornes de la période, en instants absolus (UTC), et leur forme pour docker logs."""

    since: datetime | None = None
    until: datetime | None = None
    docker_since: str | None = None
    docker_until: str | None = None

    def contains(self, moment: datetime | None) -> bool:
        if self.since is None and self.until is None:
            return True
        if moment is None:  # horodatage absent ou illisible : hors de toute période
            return False
        if self.since is not None and moment < self.since:
            return False
        return not (self.until is not None and moment > self.until)


# --- Période -------------------------------------------------------------------------


def parse_when(value: str, now: datetime) -> tuple[datetime, str]:
    """Un instant (UTC) et sa forme pour `docker logs` : une durée relative reste
    relative (docker la compte sur l'horloge de la machine), une date devient RFC 3339."""
    text = value.strip()
    unreadable = ValueError(
        f"période illisible : {value!r} (ex. 1h, 30m, 2d, 2026-12-04T09:30, 2026-12-04T09:30:00Z)"
    )
    if _DURATION.fullmatch(text):
        seconds = sum(float(n) * _UNIT_SECONDS[u] for n, u in _DURATION_PART.findall(text))
        try:
            return now - timedelta(seconds=seconds), f"{math.ceil(seconds)}s"
        except OverflowError:  # durée démesurée
            raise unreadable from None
    moment = _parse_iso(text)
    if moment is None:
        raise unreadable
    return moment, moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()  # heure locale du poste
    return moment.astimezone(UTC)


# --- Lecture des lignes --------------------------------------------------------------


def parse_line(line: str) -> Read | None:
    """La lecture mesurée d'une ligne de journal, ou None si ce n'est pas un `read_timing`
    JSON valide. Tolère un préfixe avant l'objet (`docker logs --timestamps`,
    `docker compose logs`)."""
    start = line.find("{")
    if start < 0:
        return None
    try:
        obj = json.loads(line[start:])
    except (ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("event") != EVENT:
        return None
    label, outcome, total = obj.get("read_label"), obj.get("outcome"), obj.get("total_ms")
    if not isinstance(label, str) or not label or not isinstance(outcome, str) or not outcome:
        return None
    if not _is_duration(total):
        return None
    steps = {
        key[: -len("_ms")]: float(value)
        for key, value in obj.items()
        if key.endswith("_ms") and key != "total_ms" and _is_duration(value)
    }
    reason = obj.get("worktree_reason")
    stamp = obj.get("timestamp")
    return Read(
        label=label,
        outcome=outcome,
        total_ms=float(total),
        steps=steps,
        has_draft=obj.get("has_draft") is True,
        worktree_reason=reason if isinstance(reason, str) and reason else None,
        timestamp=_parse_iso(stamp) if isinstance(stamp, str) else None,
        stamp=stamp if isinstance(stamp, str) else None,
    )


def _is_duration(value: object) -> TypeGuard[int | float]:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:  # entier démesuré : ligne invalide, pas d'échec du script
        return False


def collect(lines: Iterable[str], window: Window) -> tuple[list[Read], int]:
    """Les lectures de la période, et le nombre de lignes qui parlent de `read_timing`
    sans en être un valide (un journal rendu pour un terminal, par exemple : la personne
    doit le savoir plutôt que de croire à une période vide)."""
    reads: list[Read] = []
    rejected = 0
    for line in lines:
        read = parse_line(line)
        if read is None:
            if _MENTIONS_EVENT.search(line):
                rejected += 1
        elif window.contains(read.timestamp):
            reads.append(read)
    return reads, rejected


# --- Agrégats ------------------------------------------------------------------------


def _p95(values: list[float]) -> float:
    """95e centile au rang le plus proche : une valeur réellement observée."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _step_order(reads: Iterable[Read]) -> list[str]:
    extra = sorted({name for read in reads for name in read.steps} - set(STEPS))
    return [*STEPS, *extra]


def group_stats(reads: list[Read], steps: list[str]) -> dict[str, Any]:
    """Les agrégats d'un groupe de lectures ; mêmes clés même sans lecture (diff stable)."""
    totals = [read.total_ms for read in reads]
    outcomes = Counter(read.outcome for read in reads)
    shares: dict[str, list[float]] = {name: [] for name in [*steps, OTHER]}
    for read in reads:
        if read.total_ms <= 0:  # durée nulle : aucune part à calculer
            continue
        covered = 0.0
        for name in steps:
            part = 100 * read.steps.get(name, 0.0) / read.total_ms
            shares[name].append(part)
            covered += part
        shares[OTHER].append(max(0.0, 100 - covered))
    reasons = Counter(read.worktree_reason or NO_WORKTREE for read in reads)
    reason_order = [
        *WORKTREE_REASONS,
        *sorted(set(reasons) - {*WORKTREE_REASONS, NO_WORKTREE}),
        NO_WORKTREE,
    ]
    return {
        "reads": len(reads),
        "outcomes": {
            name: outcomes[name] for name in sorted(outcomes, key=lambda name: (name != "ok", name))
        },
        "total_ms": {
            "median": round(statistics.median(totals), 1) if totals else None,
            "p95": round(_p95(totals), 1) if totals else None,
            "max": round(max(totals), 1) if totals else None,
        },
        "step_share_pct": {
            name: round(statistics.fmean(values), 1) if values else None
            for name, values in shares.items()
        },
        "step_reads": {name: sum(1 for read in reads if name in read.steps) for name in steps},
        "worktree_reason": {name: reasons[name] for name in reason_order if reasons[name]},
    }


def build_report(reads: list[Read], source: dict[str, str | None]) -> dict[str, Any]:
    """La synthèse complète, dans la forme de la sortie JSON (décrite dans `--help`)."""
    steps = _step_order(reads)
    by_label: dict[str, list[Read]] = {}
    for read in reads:
        by_label.setdefault(read.label, []).append(read)
    labels = {
        label: {
            "all": group_stats(group, steps),
            "with_draft": group_stats([r for r in group if r.has_draft], steps),
            "without_draft": group_stats([r for r in group if not r.has_draft], steps),
        }
        for label, group in sorted(by_label.items())
    }
    stamped = sorted(
        ((r.timestamp, r.stamp) for r in reads if r.timestamp is not None), key=lambda p: p[0]
    )
    return {
        "format": FORMAT,
        "source": source,
        "first_event": stamped[0][1] if stamped else None,
        "last_event": stamped[-1][1] if stamped else None,
        "reads": len(reads),
        "labels": labels,
    }


# --- Rendu en terminal ---------------------------------------------------------------


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}"


def _table(rows: list[tuple[str, ...]], header: tuple[str, ...]) -> list[str]:
    """Colonnes alignées : la première à gauche, les autres à droite. Une ligne d'une
    seule cellule est un intertitre, écrit tel quel."""
    full = [header, *(row for row in rows if len(row) == len(header))]
    widths = [max(len(row[i]) for row in full) for i in range(len(header))]
    out = []
    for row in [header, *rows]:
        if len(row) != len(header):
            out.append(row[0])
            continue
        cells = [row[0].ljust(widths[0])]
        cells += [cell.rjust(width) for cell, width in zip(row[1:], widths[1:], strict=True)]
        out.append("  ".join(cells).rstrip())
    return out


def render_table(report: dict[str, Any]) -> str:
    """La synthèse lisible : une ligne par étiquette, puis le détail de chacune."""
    source = report["source"]
    if source.get("file"):
        origin = "entrée standard" if source["file"] == "-" else f"fichier {source['file']}"
    else:
        origin = f"{source['host']}, conteneur {source['container']}"
    period = []
    if source.get("since"):
        period.append(f"depuis {source['since']}")
    if source.get("until"):
        period.append(f"jusqu'à {source['until']}")
    lines = [
        f"Lectures mesurées : {report['reads']} ({origin}"
        + (f", {' '.join(period)}" if period else "")
        + ")",
        f"Premier événement : {report['first_event'] or '-'} ; "
        f"dernier : {report['last_event'] or '-'}",
        "",
    ]
    summary: list[tuple[str, ...]] = []
    for label, groups in report["labels"].items():
        stats = groups["all"]
        errors = stats["reads"] - stats["outcomes"].get("ok", 0)
        summary.append(
            (
                label,
                str(stats["reads"]),
                str(groups["with_draft"]["reads"]),
                str(errors),
                _num(stats["total_ms"]["median"]),
                _num(stats["total_ms"]["p95"]),
                _num(stats["total_ms"]["max"]),
            )
        )
    lines += _table(
        summary,
        ("Étiquette", "Lectures", "Avec brouillon", "Erreurs", "Médiane ms", "p95 ms", "Max ms"),
    )
    for label, groups in report["labels"].items():
        lines += ["", label, *_detail(groups)]
    return "\n".join(lines)


def _detail(groups: dict[str, dict[str, Any]]) -> list[str]:
    """Le détail d'une étiquette : une colonne par groupe (tous, avec, sans brouillon)."""
    present = [groups[name] if groups[name]["reads"] else None for name, _ in GROUPS]

    def row(title: str, fmt: Callable[[Any], str], *path: str) -> tuple[str, ...]:
        """Une ligne : la valeur au bout de `path` dans chaque groupe (0 si la clé
        manque, « - » pour un groupe sans lecture)."""
        cells = []
        for stats in present:
            if stats is None:
                cells.append("-")
                continue
            value: Any = stats
            for key in path:
                value = value.get(key, 0)
            cells.append(fmt(value))
        return (f"  {title}", *cells)

    everything = groups["all"]
    rows: list[tuple[str, ...]] = [row("lectures", str, "reads")]
    for key, title in (("median", "médiane ms"), ("p95", "p95 ms"), ("max", "max ms")):
        rows.append(row(title, _num, "total_ms", key))
    for outcome in everything["outcomes"]:
        if outcome != "ok":
            rows.append(row(f"erreur {outcome}", str, "outcomes", outcome))
    rows.append(("  part moyenne de la durée totale (%) :",))
    for name, count in everything["step_reads"].items():
        if count:
            rows.append(row(f"{STEP_NAMES.get(name, name)} ({name})", _num, "step_share_pct", name))
    rows.append(row("hors étapes mesurées", _num, "step_share_pct", OTHER))
    rows.append(("  motif du worktree (lectures) :",))
    for reason in everything["worktree_reason"]:
        title = "sans worktree" if reason == NO_WORKTREE else REASON_NAMES.get(reason, reason)
        rows.append(row(f"{title} ({reason})", str, "worktree_reason", reason))
    return _table(rows, ("", *(title for _, title in GROUPS)))


# --- Sources du journal --------------------------------------------------------------


def remote_command(container: str, window: Window) -> str:
    """Le script joué sur la machine, sous `sh` quel que soit le shell de connexion :
    le conteneur doit exister (code distinct sinon), puis son journal, sorties standard
    et d'erreur réunies (structlog écrit sur l'une, uvicorn sur l'autre)."""
    logs = ["docker", "logs", "--since", window.docker_since or DEFAULT_SINCE]
    if window.docker_until:
        logs += ["--until", window.docker_until]
    logs.append(container)
    script = (
        f"out=$(docker inspect --type container --format x {shlex.quote(container)} 2>&1)"
        f' || {{ case "$out" in *"No such"*) exit {_REMOTE_NO_CONTAINER};; esac;'
        f' printf "%s\\n" "$out" >&2; exit {_REMOTE_DOCKER_FAILED}; }};'
        f" exec {shlex.join(logs)} 2>&1"
    )
    return f"sh -c {shlex.quote(script)}"


def ssh_lines(host: str, container: str, window: Window) -> Iterator[str]:
    """Les lignes du journal du conteneur, lues par SSH au fil de l'eau ; FetchError
    explicite si la machine ne répond pas, si le conteneur n'existe pas ou si docker
    échoue."""
    command = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        host,
        remote_command(container, window),
    ]
    last = ""
    with tempfile.TemporaryFile() as errors:
        try:
            proc = subprocess.Popen(  # noqa: S603 — commande fixe, arguments cités
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise FetchError(f"ssh introuvable sur ce poste ({exc})", EXIT_UNREACHABLE) from exc
        with proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                if line.strip():
                    last = line.strip()
                yield line
            code = proc.wait()
        errors.seek(0)
        detail = errors.read().decode("utf-8", "replace").strip()
    if code == 0:
        return
    if code == _SSH_FAILED:
        raise FetchError(
            f"machine injoignable par SSH : {host}" + (f" — {detail}" if detail else ""),
            EXIT_UNREACHABLE,
        )
    if code == _REMOTE_NO_CONTAINER:
        raise FetchError(
            f"conteneur absent sur {host} : {container} (voir « docker ps -a » sur la machine,"
            " ou --container)",
            EXIT_NO_CONTAINER,
        )
    if code == _REMOTE_DOCKER_FAILED:
        raise FetchError(
            f"docker inaccessible sur {host}" + (f" : {detail}" if detail else ""),
            EXIT_READ_FAILED,
        )
    raise FetchError(
        f"docker logs a échoué sur {host} (code {code})"
        + (f" : {detail or last}" if detail or last else ""),
        EXIT_READ_FAILED,
    )


def file_lines(path: str) -> Iterator[str]:
    """Les lignes d'un journal recueilli (`-` : l'entrée standard), pour rejouer une
    campagne ou tester sans machine."""
    if path == "-":
        yield from sys.stdin
        return
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            yield from handle
    except OSError as exc:
        raise FetchError(f"journal illisible : {path} ({exc.strerror})", EXIT_READ_FAILED) from exc


# --- Point d'entrée ------------------------------------------------------------------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="read_timing_report.py",
        description=HELP,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--host",
        default=os.environ.get(HOST_ENV) or None,
        help=f"alias SSH de la machine (défaut : la variable {HOST_ENV})",
    )
    parser.add_argument(
        "--container",
        default=DEFAULT_CONTAINER,
        help=f"conteneur backend (défaut : {DEFAULT_CONTAINER})",
    )
    parser.add_argument(
        "--since",
        help=f"début de la période (défaut par SSH : {DEFAULT_SINCE} ; avec --file : aucun)",
    )
    parser.add_argument("--until", help="fin de la période (défaut : maintenant)")
    parser.add_argument(
        "--file",
        metavar="JOURNAL",
        help="lire ce journal (« - » : l'entrée standard) au lieu de la machine",
    )
    parser.add_argument(
        "--json", action="store_true", help="sortie JSON (format décrit ci-dessous)"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.file and not args.host:
        print(f"erreur : machine non précisée (--host <alias SSH> ou {HOST_ENV})", file=sys.stderr)
        return EXIT_USAGE
    since = args.since if args.since or args.file else DEFAULT_SINCE
    now = datetime.now(UTC)
    try:
        start = parse_when(since, now) if since else None
        end = parse_when(args.until, now) if args.until else None
    except ValueError as exc:
        print(f"erreur : {exc}", file=sys.stderr)
        return EXIT_USAGE
    window = Window(
        since=start[0] if start else None,
        until=end[0] if end else None,
        docker_since=start[1] if start else None,
        docker_until=end[1] if end else None,
    )
    source: dict[str, str | None] = {
        "host": None if args.file else args.host,
        "container": None if args.file else args.container,
        "file": args.file,
        "since": since,
        "until": args.until,
    }
    try:
        if args.file:
            reads, rejected = collect(file_lines(args.file), window)
        else:
            # La fenêtre est appliquée par docker logs ; pas de second filtre ici.
            reads, rejected = collect(ssh_lines(args.host, args.container, window), Window())
    except FetchError as exc:
        print(f"erreur : {exc.message}", file=sys.stderr)
        return exc.code
    if rejected:
        print(
            f"attention : {rejected} ligne(s) mentionnent read_timing sans être un "
            "événement JSON valide (ignorées)",
            file=sys.stderr,
        )
    report = build_report(reads, source)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if not reads:
            print(NO_READS, file=sys.stderr)
    else:
        print(render_table(report) if reads else NO_READS)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
