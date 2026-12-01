"""Contraintes d'une propriété d'un type de cartographie vers un autre type de la
cartographie ou vers un domaine (ticket 1a0b1abb).

Gael (29/11) : « la contrainte se fait avec un autre objet process. demain je veux
aussi la possibilité de faire une contrainte sur un autre type d'objet pas forcément
de la carto ». Décisions du même jour :

- vers un **type de la cartographie** : la valeur est la **clé** d'un objet existant
  de ce type (et non `type/CLÉ` : le type est fixé par la contrainte) ;
- vers un **domaine** : la valeur est le **nom d'un dataset** de ce domaine.

Les contraintes vers un référentiel restent celles de `referentiel_links` (section
`referentiels`, clé composée possible) ; celles-ci vivent dans la section
`contraintes` du même fichier d'extension :

    contraintes:
      process:
        type: processus
      cible:
        domaine: ventes

Mêmes règles que les référentiels : une valeur absente est **signalée** à la lecture,
**refusée** quand elle est nouvelle à l'écriture d'un objet (écran et agent), et
**taguée** à l'import. La comparaison se fait sur la forme texte de la valeur : un
nombre 99 (colonne numérique d'un fichier importé) correspond à la clé « 99 ».
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import CartoObject, is_empty

CONSTRAINTS_KEY = "contraintes"
TYPE = "type"
DOMAIN = "domaine"
KINDS = (TYPE, DOMAIN)
# Une clé ou un nom de dataset se compare en texte : propriétés de type simple seulement.
_SIMPLE = frozenset({"string", "integer", "number"})


@dataclass(frozen=True, order=True)
class Constraint:
    """`property` doit valoir une clé d'objet du type `target` (kind `type`) ou un nom
    de dataset du domaine `target` (kind `domaine`)."""

    property: str
    kind: str
    target: str

    def payload(self) -> dict[str, str]:
        return {"property": self.property, "kind": self.kind, "target": self.target}


def parse_constraints(data: Mapping[str, Any]) -> list[Constraint]:
    """La section `contraintes` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(CONSTRAINTS_KEY) or {}
    if not isinstance(raw, dict):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{CONSTRAINTS_KEY} : dictionnaire attendu"
        )
    out: list[Constraint] = []
    for prop, spec in raw.items():
        found = [(k, v) for k, v in spec.items() if k in KINDS] if isinstance(spec, dict) else []
        if not isinstance(prop, str) or len(found) != 1 or not isinstance(found[0][1], str):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{CONSTRAINTS_KEY} : {prop} illisible"
            )
        out.append(Constraint(prop, found[0][0], found[0][1]))
    return sorted(out)


def constraints_section(constraints: Iterable[Constraint]) -> dict[str, Any] | None:
    """La section à écrire (None : retirée), propriétés dans l'ordre alphabétique."""
    ordered = sorted(constraints)
    return {c.property: {c.kind: c.target} for c in ordered} or None


def renamed_constraints(
    constraints: list[Constraint], renames: Mapping[str, str]
) -> list[Constraint]:
    """Après le renommage de propriétés du type (ticket 859579bb) : la contrainte suit."""
    if not renames:
        return constraints
    return sorted(
        Constraint(renames.get(c.property, c.property), c.kind, c.target) for c in constraints
    )


def _simple_kind(schema: Any) -> str | None:
    if not isinstance(schema, dict):
        return None
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if kind is None and "enum" in schema:
        return "string"
    return str(kind) if kind in _SIMPLE else None


def check_constraints(
    where: str,
    type_properties: Mapping[str, Any],
    constraints: list[Constraint],
    types: Iterable[str],
    domains: Iterable[str] | None,
    linked: Iterable[str] = (),
) -> list[Problem]:
    """Les problèmes des contraintes d'un type, rangés sous le fichier d'extension
    avec la propriété en cause : propriété inconnue ou d'un type non simple, déjà
    liée à un référentiel, type ou domaine inconnu. `domains` None : non vérifiés."""
    problems: list[Problem] = []
    known_types = set(types)
    known_domains = set(domains) if domains is not None else None
    taken = set(linked)
    for c in constraints:
        if c.property not in type_properties:
            problems.append(Problem(where, "constraint_field", c.target, field=c.property))
        elif _simple_kind(type_properties[c.property]) is None:
            problems.append(Problem(where, "constraint_field_kind", c.target, field=c.property))
        if c.property in taken:
            problems.append(Problem(where, "constraint_taken", c.target, field=c.property))
        if c.kind == TYPE and c.target not in known_types:
            problems.append(Problem(where, "constraint_type_unknown", c.target, field=c.property))
        if c.kind == DOMAIN and known_domains is not None and c.target not in known_domains:
            problems.append(Problem(where, "constraint_domain_unknown", c.target, field=c.property))
    return sorted(set(problems))


def text_of(value: Any) -> str | None:
    """La forme texte comparée : 99 et 99.0 donnent « 99 » ; vide : None."""
    if is_empty(value) or isinstance(value, bool | dict | list):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip() or None


class ConstraintIndex:
    """Les valeurs admises par contrainte, lues une fois chacune. `keys_of_type` donne
    les clés des objets d'un type (la cartographie déjà lue) ; les datasets d'un domaine
    sont lus à la demande. None : la cible ne se lit pas (rien n'est refusé contre elle)."""

    def __init__(self, root: Path, keys_of_type: Callable[[str], set[str]]) -> None:
        self.root = root
        self._keys_of_type = keys_of_type
        self._cache: dict[tuple[str, str], set[str] | None] = {}

    def allowed(self, kind: str, target: str) -> set[str] | None:
        if (kind, target) not in self._cache:
            self._cache[(kind, target)] = (
                self._keys_of_type(target) if kind == TYPE else _dataset_names(self.root, target)
            )
        return self._cache[(kind, target)]


def _dataset_names(root: Path, domain: str) -> set[str] | None:
    # Import tardif : le module des domaines dépend de modules qui lisent la cartographie.
    from ossie_studio.domains.documents import DomainError, read_domain

    try:
        found = read_domain(root, domain)
    except DomainError:
        return None
    return {d.name for d in found.datasets} if found is not None else None


def absent_constraint_values(
    properties: Mapping[str, Any], constraints: list[Constraint], index: ConstraintIndex
) -> list[tuple[Constraint, str]]:
    """Les (contrainte, valeur) dont la valeur n'est pas admise par sa cible."""
    out: list[tuple[Constraint, str]] = []
    for c in constraints:
        value = text_of(properties.get(c.property))
        if value is None:
            continue
        allowed = index.allowed(c.kind, c.target)
        if allowed is not None and value not in allowed:
            out.append((c, value))
    return out


def absent_constraint_problems(
    obj: CartoObject,
    path: str,
    constraints: list[Constraint],
    index: ConstraintIndex,
    before: CartoObject | None = None,
) -> list[Problem]:
    """`property_constraint_unknown` (détail « <cible> : <valeur> ») par valeur non
    admise ; une valeur que l'objet avait déjà (`before`) n'est pas comptée — elle est
    signalée à la lecture, pas refusée (même règle que les référentiels)."""
    out: list[Problem] = []
    for c, value in absent_constraint_values(obj.properties, constraints, index):
        if before is not None and text_of(before.properties.get(c.property)) == value:
            continue
        out.append(
            Problem(path, "property_constraint_unknown", f"{c.target} : {value}", field=c.property)
        )
    return out
