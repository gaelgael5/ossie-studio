"""Un champ de référentiel contraint par un autre référentiel (ticket f3363062).

Gael : « je voudrais que coté referentiel on puisse avoir une contrainte vers un autre
referentiel. j'enlèverais l'enum et dans la liste de choix j'aurai le label du
referentiel. » Le mot-clé `x-referentiel` et ses règles de forme sont dans `model.py` ;
ici, ce qui dépend du contenu de l'espace :

- le référentiel visé doit exister et avoir une clé **simple** (décision validée par
  Gael), de même type que le champ ; sinon le modèle est refusé à l'enregistrement, et
  signalé à la lecture d'un fichier venu de Git (`check_targets`) ;
- une valeur absente des clés du référentiel visé est **refusée si elle est nouvelle**
  (écran et agent), **taguée** à l'import (la personne décide), **signalée** si elle
  était déjà là — la règle des liens de la cartographie (`cartographie/referentiel_links.py`).
  Bloquer la publication est le ticket 6ee89aff ;
- un référentiel peut se viser lui-même (hiérarchie, « parent ») : ses clés sont alors
  celles de la liste écrite (« le lot en cours compte »).

À la publication (ticket 6ee89aff), toute valeur absente bloque, nouvelle ou non, et un
modèle qui vise un référentiel absent ou à clé composée aussi ; supprimer un référentiel
visé par un autre est refusé (`constraint_publication.py`).

Un référentiel à usage interne (`x-interne`, ticket 46a4c5cb) visé par une contrainte se
voit, pour une personne sans `referentiels:internal_read`, comme un référentiel inconnu
(ticket dc5df68a) : ni son titre, ni ses clés, ni ses libellés ne lui sont rendus, et elle ne
peut pas le viser par une contrainte nouvelle. Le même code que pour un référentiel absent :
un code à part révélerait son existence, que la garde des routes cache par un 404. Les
lectures de l'application elle-même (publication, imports) le voient toujours.

Seuls les référentiels visés sont lus, chacun une fois par écriture (`TargetIndex`) :
condition d'arrêt du ticket, jamais tous les référentiels à chaque écriture.

« Déjà là » se juge par la clé de la valeur et le chemin du champ **sans les rangs**
(« Subscriptions[] > Plan ») : retirer un contrat de la liste décale les rangs des suivants,
qui ne deviennent pas « nouveaux » pour autant.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.referentiels.errors import Problem, ReferentielError
from ossie_studio.referentiels.model import (
    SEPARATOR,
    check_model_to_write,
    constrained_fields,
    model_internal,
    model_key,
    model_label,
    shown_path,
)
from ossie_studio.referentiels.repo import (
    Referentiel,
    read_referentiel,
)
from ossie_studio.referentiels.values import field_path, key_label, key_of, label_of
from ossie_studio.schema_guard import ITEMS

ABSENT_NEW = "value_referentiel_unknown"
ABSENT_KEPT = "value_referentiel_absent"
TARGET_UNKNOWN = "constraint_target_unknown"
TARGET_COMPOSITE = "constraint_target_composite"


@dataclass(frozen=True)
class Target:
    """Un référentiel visé, tel que la contrainte le voit. `error` : il ne peut pas être
    visé (absent, illisible, clé composée) ; rien n'est alors vérifié contre lui."""

    name: str
    title: str = ""
    kind: str | None = None  # type de la propriété de la clé
    keys: list[Any] = field(default_factory=list)  # clés, dans l'ordre du fichier
    labels: dict[Any, str] = field(default_factory=dict)
    labelled: bool = False
    error: str | None = None
    known: frozenset[Any] = frozenset()

    def admits(self, value: Any) -> bool:
        return _hashable(value) in self.known


def _hashable(value: Any) -> Any:
    # `True == 1` en Python : une clé booléenne et un entier se confondraient dans un
    # ensemble ; le genre entre dans la comparaison (2 et 2.0 restent un même nombre).
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, int | float):
        return ("number", value)
    return (type(value).__name__, value)


def _target_of(name: str, model: dict[str, Any], values: list[Any]) -> Target:
    title = str(model.get("title") or name)
    key = model_key(model)
    if len(key) != 1:
        return Target(name, title, error=TARGET_COMPOSITE)
    props = model.get("properties")
    schema = props.get(key[0]) if isinstance(props, dict) else None
    kind = schema.get("type") if isinstance(schema, dict) else None
    label = model_label(model)
    keys, labels = [], {}
    for value in values:
        parts = key_of(value, key)
        if parts is None:
            continue
        keys.append(parts[0])
        text = label_of(value, label)
        if text is not None:
            labels[parts[0]] = text
    known = frozenset(_hashable(k) for k in keys)
    shown_kind = str(kind) if kind else None
    return Target(name, title, shown_kind, keys, labels, label is not None, None, known)


class TargetIndex:
    """Les référentiels visés, chacun lu une fois (à la demande). `own` : le référentiel
    écrit (nom, modèle, valeurs en cours d'écriture) ; une contrainte vers lui-même lit
    ces valeurs-là, pas le fichier. Sans `root`, seuls les référentiels préchargés
    (`preload`) sont connus : l'essai d'un import tourne hors de la vue.

    `internal` : celui pour qui l'index est lu peut voir les référentiels à usage interne.
    Faux, un référentiel interne visé est `constraint_target_unknown` (ticket dc5df68a). Vrai
    par défaut : l'application elle-même (publication, imports) les lit toujours ; une
    lecture pour une personne le donne d'après son droit."""

    def __init__(
        self,
        root: Path | None,
        own: tuple[str, dict[str, Any], list[Any]] | None = None,
        *,
        internal: bool = True,
    ) -> None:
        self.root = root
        self.own = own
        self.internal = internal
        self._targets: dict[str, Target] = {}

    @classmethod
    def of_read(cls, read: Mapping[str, Referentiel | None]) -> TargetIndex:
        """L'index des référentiels déjà lus (`None` : illisible), sans racine : rien
        d'autre n'est lu. Pour la règle de publication (ticket 6ee89aff), qui lit déjà
        chaque référentiel de la vue une fois : les relire pour chaque contrainte, c'est
        ce que la condition d'arrêt du ticket interdit. Un référentiel absent de `read`
        ou illisible se voit comme `constraint_target_unknown`, comme par `_read`."""
        index = cls(None)
        for name, ref in read.items():
            if ref is not None:
                index._targets[name] = _target_of(name, ref.model, ref.values)
        return index

    def preload(self, names: list[str]) -> TargetIndex:
        for name in names:
            self.get(name)
        return self

    def with_own(self, own: tuple[str, dict[str, Any], list[Any]]) -> TargetIndex:
        """Le même index (référentiels déjà lus), pour d'autres valeurs écrites."""
        other = TargetIndex(self.root, own, internal=self.internal)
        other._targets = {n: t for n, t in self._targets.items() if n != own[0]}
        return other

    def get(self, name: str) -> Target:
        if self.own is not None and name == self.own[0]:
            # Gardé une fois construit : `split_absent` le demande pour chaque occurrence, la
            # vérification de l'écran tourne à chaque saisie (sinon coût quadratique).
            if name not in self._targets:
                self._targets[name] = _target_of(name, self.own[1], self.own[2])
            return self._targets[name]
        if name not in self._targets:
            self._targets[name] = self._read(name)
        return self._targets[name]

    def _read(self, name: str) -> Target:
        if self.root is None:
            return Target(name, error=TARGET_UNKNOWN)
        try:
            ref = read_referentiel(self.root, name)
        except ReferentielError:
            return Target(name, error=TARGET_UNKNOWN)
        if not self.internal and model_internal(ref.model):
            return Target(name, error=TARGET_UNKNOWN)
        return _target_of(name, ref.model, ref.values)


def targets_of(model: Any) -> list[str]:
    """Les référentiels que visent les champs du modèle, sans doublon."""
    return sorted({target for _parts, target, _schema in constrained_fields(model)})


# --- Le modèle --------------------------------------------------------------------------


def _fits(field_kind: Any, key_kind: str | None) -> bool:
    """Un champ nombre admet une clé entière (même règle que le réglage « Contrainte » de
    la cartographie, `ConstraintField.tsx`) ; sinon le même type, faute de quoi aucune
    valeur ne pourrait jamais correspondre (« 3 » n'est pas 3)."""
    return field_kind == key_kind or (field_kind == "number" and key_kind == "integer")


def check_targets(root: Path, name: str, model: Any, *, internal: bool) -> list[Problem]:
    """Les problèmes des référentiels visés par le modèle de `name` (liste vide : tous
    visables). Le modèle lui-même sert pour une contrainte vers `name`. `internal` : voir
    `TargetIndex`."""
    if not isinstance(model, dict):
        return []
    index = TargetIndex(root, own=(name, model, []), internal=internal)
    return [p for p, _target in target_problems(index, model)]


def target_problems(index: TargetIndex, model: dict[str, Any]) -> list[tuple[Problem, Target]]:
    """Chaque champ contraint dont le référentiel visé ne peut pas l'être, avec ce
    référentiel (la publication nomme ses morceaux à part)."""
    out = []
    for parts, target_name, schema in constrained_fields(model):
        target = index.get(target_name)
        where = shown_path(parts)
        if target.error is not None:
            out.append((Problem(where, target.error, target_name), target))
        elif not _fits(schema.get("type"), target.kind):
            detail = f"{target_name} : {target.kind}"
            out.append((Problem(where, "constraint_type_mismatch", detail), target))
    return out


def model_problems(root: Path, name: str, model: Any, *, internal: bool) -> list[Problem]:
    """Les problèmes de forme du modèle, puis — s'il n'en a pas — ceux des référentiels
    qu'il vise. Pour l'aperçu et l'enregistrement d'un modèle seulement : une valeur se
    vérifie contre un modèle déjà enregistré, et un modèle venu de Git qui vise un
    référentiel absent est signalé, sans bloquer la saisie des valeurs (critère 8). De même
    pour les mots-clés refusés depuis la faille H5 (`check_model_to_write`)."""
    return check_model_to_write(model) or check_targets(root, name, model, internal=internal)


def validate_model_targets(root: Path, name: str, model: Any, *, internal: bool) -> None:
    """Refus « model_invalid » avec les problèmes, avant toute écriture du modèle."""
    problems = model_problems(root, name, model, internal=internal)
    if problems:
        raise ReferentielError("model_invalid", problems=problems)


# --- Les valeurs ------------------------------------------------------------------------


@dataclass(frozen=True)
class Occurrence:
    """Une valeur d'un champ contraint dans une valeur du référentiel."""

    index: int  # rang de la valeur dans la liste
    key: tuple[Any, ...] | None
    label: str  # clé lisible de la valeur (« C01 »)
    field: str  # chemin dans la valeur (« Subscriptions[2] > Plan »)
    schema_path: str  # même chemin sans les rangs (« Subscriptions[] > Plan »)
    target: str
    value: Any

    def problem(self, code: str, title: str) -> Problem:
        where = f"{self.label}{SEPARATOR}{self.field}"
        return Problem(where, code, f"{title} : {self.value}", self.index, self.field)


def _leaves(
    value: Any, parts: tuple[str, ...], at: tuple[str | int, ...] = ()
) -> Iterator[tuple[tuple[str | int, ...], Any]]:
    """Les valeurs au bout du chemin, avec leur chemin réel (rangs compris). Une valeur
    vide n'a rien à vérifier ; une forme fausse (liste au lieu d'objet…) est déjà
    refusée par le schéma (`check_values`)."""
    if not parts:
        if value is not None and value != "" and not isinstance(value, dict | list):
            yield at, value
        return
    head, rest = parts[0], parts[1:]
    if head == ITEMS:
        if isinstance(value, list):
            for i, item in enumerate(value):
                yield from _leaves(item, rest, (*at, i))
    elif isinstance(value, dict) and head in value:
        yield from _leaves(value[head], rest, (*at, head))


def occurrences(model: dict[str, Any], values: list[Any]) -> list[Occurrence]:
    key = model_key(model)
    fields = constrained_fields(model)
    out = []
    for index, value in enumerate(values):
        for parts, target, _schema in fields:
            for at, leaf in _leaves(value, parts):
                out.append(
                    Occurrence(
                        index,
                        key_of(value, key),
                        key_label(value, key, index),
                        field_path(at),
                        shown_path(parts),
                        target,
                        leaf,
                    )
                )
    return out


def split_absent(
    model: dict[str, Any], values: list[Any], before: list[Any], index: TargetIndex
) -> tuple[list[Occurrence], list[Occurrence]]:
    """Les valeurs absentes de leur référentiel visé : (nouvelles, déjà là). Un
    référentiel visé qui ne peut pas l'être ne fait rien refuser (comme un lien cassé de
    la cartographie) : le modèle, lui, est signalé."""
    seen = {(o.key, o.schema_path, _hashable(o.value)) for o in occurrences(model, before)}
    new: list[Occurrence] = []
    kept: list[Occurrence] = []
    for o in occurrences(model, values):
        target = index.get(o.target)
        if target.error is not None or target.admits(o.value):
            continue
        (kept if (o.key, o.schema_path, _hashable(o.value)) in seen else new).append(o)
    return new, kept


def absent_problems(
    model: dict[str, Any], values: list[Any], before: list[Any], index: TargetIndex
) -> tuple[list[Problem], list[Problem]]:
    """(refus, signalements) : les valeurs absentes nouvelles, puis celles déjà là."""
    new, kept = split_absent(model, values, before, index)
    return (
        [o.problem(ABSENT_NEW, index.get(o.target).title) for o in new],
        [o.problem(ABSENT_KEPT, index.get(o.target).title) for o in kept],
    )


def refuse_new_absent(
    root: Path,
    name: str,
    model: dict[str, Any],
    values: list[Any],
    before: list[Any],
    *,
    internal: bool,
) -> None:
    """Refus « values_invalid » si une valeur nouvelle manque à son référentiel visé ; le
    même code que les autres refus de valeurs, que l'écran et l'agent savent déjà rendre.
    Appelé par l'écriture d'une personne (écran) et de l'agent, jamais par l'import ni
    par l'enregistrement d'un modèle : ils n'apportent pas de valeur nouvelle saisie."""
    if not constrained_fields(model):
        return
    index = TargetIndex(root, (name, model, values), internal=internal)
    refused, _kept = absent_problems(model, values, before, index)
    if refused:
        raise ReferentielError("values_invalid", problems=sorted(refused))


def choices(
    root: Path, name: str, model: dict[str, Any], values: list[Any], *, internal: bool
) -> dict[str, Any]:
    """Pour la saisie : chaque référentiel visé, ses clés et leurs labels (ticket 16802124)
    dans l'ordre de son fichier. Le référentiel lui-même se lit dans `values`. Un
    référentiel interne, pour qui ne peut pas le voir : rien que son nom, déjà écrit dans
    le modèle, et l'erreur d'un référentiel inconnu."""
    index = TargetIndex(root, (name, model, values), internal=internal)
    out: dict[str, Any] = {}
    for target_name in targets_of(model):
        target = index.get(target_name)
        out[target_name] = {
            "title": target.title or target_name,
            "labelled": target.labelled,
            "error": target.error,
            "items": [{"key": k, "label": target.labels.get(k)} for k in target.keys],
        }
    return out
