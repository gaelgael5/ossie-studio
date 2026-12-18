"""Comparer les méthodes de plusieurs contrats avant de les associer (ticket docflow
e4e7018f, epic 041b09e0 « Associer des contrats : le même contrat vu sous plusieurs vues,
réuni en un seul »).

Gael (17-18/12/2026) : la fenêtre doit « aider l'utilisateur à ne pas se tromper » ; « il
faut identifier si mes objets sont presque pareil ou vraiment differents et voir les
versions. tu compares seulement les versions les plus hautes de chaque contrat. » La
version comparée est la dernière du manifeste, celle que la vignette affiche
(`latest_version`).

**Les états d'une méthode** (d'un autre contrat, face à la référence) :

- `same` (pareil) : mêmes paramètres, mêmes champs, mêmes types, mêmes obligations,
  mêmes codes de réponse, mêmes descriptions ;
- `close` (presque pareil) : les écarts sont seulement des champs ou paramètres
  **facultatifs** en plus ou en moins, un code de réponse **en plus**, une précision de
  type (`format` : `int32` / `int64`, `date` / `date-time`) ou des descriptions ;
- `different` (différent) : un champ commun change de type ou d'obligation, un champ
  **obligatoire** manque ou apparaît, un code de réponse (ou une faute WSDL) **manque** ;
- `missing` (manquant) : la méthode n'existe pas dans ce contrat.

Les exemples ne sont pas lus : ils ne changent rien à ce que le contrat accepte.

**La ressemblance** d'un contrat à la référence : la moyenne des poids (`WEIGHTS`) des
méthodes de la référence, les méthodes que lui seul a comptant pour 0 ; sous
`SIMILARITY_THRESHOLD`, l'écran prévient que les contrats ne semblent pas être le même.
Une méthode « différente » pèse encore un peu : son nom au moins est le même.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ossie_studio.contrats.compare_read import FieldSpec, MethodSpec, Section

SAME = "same"
CLOSE = "close"
DIFFERENT = "different"
MISSING = "missing"

# Poids de chaque état dans la ressemblance (une méthode en plus compte 0).
WEIGHTS = {SAME: 1.0, CLOSE: 0.75, DIFFERENT: 0.25, MISSING: 0.0}
# Sous ce taux, « ces contrats ne semblent pas être le même » (ticket : ~30 %).
SIMILARITY_THRESHOLD = 0.3

# Les états d'un champ, dans le détail d'une méthode.
FIELD_SAME = "same"
FIELD_TYPE = "type"  # type différent
FIELD_REQUIRED = "required"  # obligation différente
FIELD_MISSING = "missing"  # dans la référence seulement
FIELD_EXTRA = "extra"  # dans l'autre contrat seulement
FIELD_MINOR = "minor"  # précision de type ou description différente

# Les raisons d'un écart, ce que l'écran dit sous l'état. Celles de `_DIFFERENT_REASONS`
# rendent la méthode « différente », les autres « presque pareille ».
_DIFFERENT_REASONS = frozenset(
    {"type_changed", "required_changed", "required_missing", "required_added", "outcome_missing"}
)


@dataclass(frozen=True)
class FieldDiff:
    key: str
    state: str
    reference: FieldSpec | None
    other: FieldSpec | None


@dataclass(frozen=True)
class MethodDiff:
    state: str
    reasons: tuple[str, ...] = ()


def _field_state(ref: FieldSpec | None, other: FieldSpec | None) -> str:
    if other is None:
        return FIELD_MISSING
    if ref is None:
        return FIELD_EXTRA
    if ref.type != other.type:
        return FIELD_TYPE
    if ref.required != other.required:
        return FIELD_REQUIRED
    if ref.format != other.format or ref.description != other.description:
        return FIELD_MINOR
    return FIELD_SAME


def compare_fields(ref: Section | None, other: Section | None) -> list[FieldDiff]:
    """Les champs de deux parties appariés par leur clé : ceux de la référence dans leur
    ordre, puis ceux que seul l'autre côté a."""
    mine = {f.key: f for f in ref.fields} if ref else {}
    theirs = {f.key: f for f in other.fields} if other else {}
    keys = [*mine, *(k for k in theirs if k not in mine)]
    return [
        FieldDiff(k, _field_state(mine.get(k), theirs.get(k)), mine.get(k), theirs.get(k))
        for k in keys
    ]


def _field_reasons(diff: FieldDiff) -> set[str]:
    if diff.state == FIELD_TYPE:
        return {"type_changed"}
    if diff.state == FIELD_REQUIRED:
        return {"required_changed"}
    if diff.state == FIELD_MINOR:
        ref, other = diff.reference, diff.other
        assert ref is not None and other is not None
        return {"format_changed"} if ref.format != other.format else {"description_changed"}
    if diff.state == FIELD_MISSING:
        assert diff.reference is not None
        return {"required_missing" if diff.reference.required else "optional_missing"}
    if diff.state == FIELD_EXTRA:
        assert diff.other is not None
        return {"required_added" if diff.other.required else "optional_added"}
    return set()


def _sections(method: MethodSpec) -> dict[str, Section]:
    return {s.key: s for s in method.sections}


def compare_method(ref: MethodSpec, other: MethodSpec | None) -> MethodDiff:
    if other is None:
        return MethodDiff(MISSING)
    reasons: set[str] = set()
    mine, theirs = _sections(ref), _sections(other)
    for key in [*mine, *(k for k in theirs if k not in mine)]:
        a, b = mine.get(key), theirs.get(key)
        # Une issue (code de réponse, faute) d'un seul côté : l'écart est l'issue, pas
        # chacun de ses champs.
        if a is not None and a.outcome and b is None:
            reasons.add("outcome_missing")
            continue
        if b is not None and b.outcome and a is None:
            reasons.add("outcome_added")
            continue
        for diff in compare_fields(a, b):
            reasons |= _field_reasons(diff)
    if ref.description != other.description:
        reasons.add("description_changed")
    if not reasons:
        return MethodDiff(SAME)
    state = DIFFERENT if reasons & _DIFFERENT_REASONS else CLOSE
    return MethodDiff(state, tuple(sorted(reasons)))


@dataclass(frozen=True)
class Column:
    """La comparaison d'un contrat à la référence : l'état de chaque méthode de la
    référence, les méthodes que lui seul a, et la ressemblance (0 à 1)."""

    cells: dict[str, MethodDiff]
    extras: tuple[str, ...]
    similarity: float


def compare_contracts(ref: dict[str, MethodSpec], other: dict[str, MethodSpec]) -> Column:
    cells = {key: compare_method(method, other.get(key)) for key, method in ref.items()}
    extras = tuple(k for k in other if k not in ref)
    total = len(ref) + len(extras)
    score = sum(WEIGHTS[d.state] for d in cells.values())
    # Deux contrats sans aucune méthode : rien ne les distingue.
    similarity = score / total if total else 1.0
    return Column(cells, extras, similarity)


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _field_payload(f: FieldSpec | None) -> dict[str, Any] | None:
    if f is None:
        return None
    return {
        "label": f.label,
        "type": f.type,
        "format": f.format,
        "required": f.required,
        "description": f.description,
    }


def method_detail(
    reference: MethodSpec | None, others: dict[str, MethodSpec | None]
) -> dict[str, Any]:
    """Le détail d'une méthode, côte à côte : pour chaque partie (de la référence, puis
    celles des autres seulement), chaque champ de la référence et des autres contrats, avec
    son état face à la référence. `others` : contrat → sa méthode (None : il ne l'a pas)."""
    mine = _sections(reference) if reference else {}
    theirs = {k: _sections(m) if m else {} for k, m in others.items()}
    keys = list(mine)
    for sections in theirs.values():
        keys += [k for k in sections if k not in keys]
    out: list[dict[str, Any]] = []
    for key in keys:
        own = mine.get(key)
        sample = own or next(s[key] for s in theirs.values() if key in s)
        diffs = {k: compare_fields(own, s.get(key)) for k, s in theirs.items()}
        field_keys = [f.key for f in own.fields] if own else []
        for found in diffs.values():
            field_keys += [d.key for d in found if d.key not in field_keys]
        rows = []
        for field_key in field_keys:
            ref_field = next((f for f in own.fields if f.key == field_key), None) if own else None
            cells: dict[str, Any] = {}
            for contract, found in diffs.items():
                diff = next((d for d in found if d.key == field_key), None)
                cells[contract] = {
                    "state": diff.state if diff else None,
                    "field": _field_payload(diff.other if diff else None),
                }
            rows.append({"key": field_key, "reference": _field_payload(ref_field), "others": cells})
        out.append(
            {
                "key": key,
                "kind": sample.kind,
                "name": sample.name,
                "outcome": sample.outcome,
                "present": {
                    "reference": own is not None,
                    **{k: key in s for k, s in theirs.items()},
                },
                "truncated": any(
                    s.truncated for s in [own, *(t.get(key) for t in theirs.values())] if s
                ),
                "fields": rows,
            }
        )
    return {
        "description": {
            "reference": reference.description if reference else "",
            **{k: m.description if m else "" for k, m in others.items()},
        },
        "sections": out,
    }


# --- La fenêtre de comparaison ---------------------------------------------------------------

# Contrats comparés d'un coup : une colonne chacun, l'écran n'en montre pas plus.
MAX_COMPARED = 10

# L'état d'une colonne : sa version la plus haute lue (`ok`), aucune version, contenu
# introuvable (copie raw disparue, fichier absent) ou illisible (`error` dit pourquoi).
STATUS_OK = "ok"
STATUS_NO_VERSION = "no_version"
STATUS_UNAVAILABLE = "unavailable"
STATUS_UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Compared:
    """Un contrat coché, avec sa version la plus haute et ce qui s'en lit."""

    key: str
    name: str
    domain_label: str
    version: str = ""
    view: str = ""
    view_label: str = ""
    status: str = STATUS_OK
    error: str = ""
    methods: dict[str, MethodSpec] | None = None
    # Ce qui vaut pour tout le contrat (`Reading.traits`, la technologie d'un contrat de
    # messages) : un écart à la référence est signalé en tête de la fenêtre.
    traits: dict[str, str] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "domain_label": self.domain_label,
            "version": self.version,
            "view": self.view,
            "view_label": self.view_label,
            "status": self.status,
            "error": self.error,
        }


def comparison_payload(
    fmt: str, compared: list[Compared], reference: str, method: str, *, supported: bool
) -> dict[str, Any]:
    """Ce que la fenêtre affiche. `supported` faux (un format que `read_methods` ne lit
    pas) : les contrats seulement, sans tableau. `trait_gaps` : chaque trait d'un autre
    contrat qui diffère de celui de la référence (ticket bfbd89dd : « une technologie
    différente entre deux contrats est signalée en tête »)."""
    ref = next((c for c in compared if c.key == reference), compared[0])
    others = [c for c in compared if c.key != ref.key]
    base: dict[str, Any] = {
        "format": fmt,
        "supported": supported,
        "reference": ref.key,
        "threshold": SIMILARITY_THRESHOLD,
        "contracts": [c.payload() for c in compared],
        "rows": [],
        "extras": {},
        "similarity": {},
        "detail": None,
        "trait_gaps": [],
    }
    if not supported or ref.methods is None:
        return base
    base["trait_gaps"] = [
        {"key": c.key, "trait": trait, "reference": ref.traits.get(trait, ""), "value": value}
        for c in others
        if c.methods is not None
        for trait, value in c.traits.items()
        if ref.traits.get(trait, "") != value
    ]
    readable = {c.key: c.methods for c in others if c.methods is not None}
    columns = {k: compare_contracts(ref.methods, m) for k, m in readable.items()}
    base["rows"] = [
        {
            "key": key,
            "label": spec.label,
            "cells": {
                k: {"state": col.cells[key].state, "reasons": list(col.cells[key].reasons)}
                for k, col in columns.items()
            },
        }
        for key, spec in ref.methods.items()
    ]
    base["extras"] = {
        k: [{"key": e, "label": readable[k][e].label} for e in col.extras]
        for k, col in columns.items()
    }
    base["similarity"] = {k: round(col.similarity, 4) for k, col in columns.items()}
    if method:
        mine = ref.methods.get(method)
        theirs = {k: m.get(method) for k, m in readable.items()}
        if mine is not None or any(theirs.values()):
            base["detail"] = {"method": method, **method_detail(mine, theirs)}
    return base
