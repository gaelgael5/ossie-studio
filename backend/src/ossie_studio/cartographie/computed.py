"""Champs calculés d'un type de cartographie (ticket 3846b80d, epic 692d651c).

Gael (30/11) : « je veux poser des règles qui vont calculer des valeurs … on ajoute
un flag champ calculé. quand il est coché j'ai un champ (on reprend l'éditeur jslt)
… un flag pour préciser si c'est recalculé à chaque enregistrement ou une seule
fois ». Décisions du même jour : l'entrée du template est **l'objet et ses voisins** ;
les propriétés de base sont admises, **clé comprise**.

Section `calculs` du fichier d'extension du type (le travail humain vit hors des
documents standards) :

    calculs:
      libelle:
        template: '$.nom + " (" + $.cle + ")"'
        mode: chaque_enregistrement      # ou une_fois

Le calcul se fait à toute écriture d'un objet (écran, agent, import) :

- « chaque_enregistrement » : la valeur calculée remplace celle envoyée ;
- « une_fois » : calculée à la création seulement, modifiable ensuite comme une autre.

Tous les champs d'un objet sont évalués sur la **même entrée** (l'objet tel qu'envoyé) :
l'un ne voit pas le résultat d'un autre, l'ordre ne compte pas. Un résultat `null`
retire la propriété ; une erreur d'évaluation refuse l'écriture en nommant la
propriété (jamais de valeur par défaut). Une clé recalculée qui diffère sur un objet
existant est refusée : une clé ne se renomme pas (relations et contraintes la citent).
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import CartoObject, split_ref
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    Template,
    TemplateSyntaxError,
    UnknownFunctionError,
    UnsupportedConstructError,
    compile_template,
    evaluate,
)

if TYPE_CHECKING:
    from ossie_studio.cartographie.space import Cartographie

COMPUTED_KEY = "calculs"
EACH_SAVE = "chaque_enregistrement"
ONCE = "une_fois"
MODES = (EACH_SAVE, ONCE)
# Les propriétés de base d'un objet, hors `proprietes` (clé comprise, décision du 30/11).
KEY, NAME, DOCUMENTATION = "cle", "nom", "documentation"
BASE_FIELDS = (KEY, NAME, DOCUMENTATION)
# Même borne que les imports : un template ne fait jamais tourner le serveur sans fin.
BUDGET = 100_000


@dataclass(frozen=True, order=True)
class Computed:
    """La valeur de `property` est calculée par `template` (JSLT), selon `mode`."""

    property: str
    template: str
    mode: str = EACH_SAVE

    def payload(self) -> dict[str, str]:
        return {"property": self.property, "template": self.template, "mode": self.mode}


def parse_computed(data: Mapping[str, Any]) -> list[Computed]:
    """La section `calculs` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(COMPUTED_KEY) or {}
    if not isinstance(raw, dict):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{COMPUTED_KEY} : dictionnaire attendu"
        )
    out: list[Computed] = []
    for prop, spec in raw.items():
        template = spec.get("template") if isinstance(spec, dict) else None
        mode = spec.get("mode", EACH_SAVE) if isinstance(spec, dict) else None
        if (
            not isinstance(prop, str)
            or not isinstance(template, str)
            or mode not in MODES
            or set(spec) - {"template", "mode"}
        ):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{COMPUTED_KEY} : {prop} illisible"
            )
        out.append(Computed(prop, template, mode))
    return sorted(out)


def computed_section(computed: Iterable[Computed]) -> dict[str, Any] | None:
    """La section à écrire (None : retirée), propriétés dans l'ordre alphabétique."""
    return {c.property: {"template": c.template, "mode": c.mode} for c in sorted(computed)} or None


def renamed_computed(computed: list[Computed], renames: Mapping[str, str]) -> list[Computed]:
    """Après le renommage de propriétés du type : le calcul suit la propriété."""
    if not renames:
        return computed
    return sorted(replace(c, property=renames.get(c.property, c.property)) for c in computed)


def template_problem(source: str) -> str | None:
    """Le motif d'un template refusé (syntaxe, fonction hors catalogue), None s'il
    se compile."""
    try:
        compile_template(source)
    except TemplateSyntaxError as exc:
        where = f"ligne {exc.line}, colonne {exc.column} : " if exc.line else ""
        return f"{where}{exc.message}"
    except UnknownFunctionError as exc:
        names = sorted({v.detail or v.construct for v in exc.violations})
        return ", ".join(names) + " : fonction inconnue"
    except UnsupportedConstructError as exc:
        return exc.message
    return None


def check_computed(
    where: str, type_properties: Container[str], computed: list[Computed]
) -> list[Problem]:
    """Les problèmes des calculs d'un type, rangés sous le fichier d'extension avec la
    propriété en cause : propriété inconnue, template illisible."""
    problems: list[Problem] = []
    for c in computed:
        if c.property not in type_properties and c.property not in BASE_FIELDS:
            problems.append(Problem(where, "computed_field", c.property, field=c.property))
        reason = template_problem(c.template)
        if reason is not None:
            problems.append(Problem(where, "computed_template", reason, field=c.property))
    return sorted(set(problems))


def _summary(obj: CartoObject) -> dict[str, Any]:
    return {
        KEY: obj.key,
        NAME: obj.name,
        DOCUMENTATION: obj.documentation,
        "type": obj.type,
        "proprietes": dict(obj.properties),
    }


def context_of(space: Cartographie, obj: CartoObject) -> dict[str, Any]:
    """L'entrée du template (décision du 30/11 : l'objet et ses voisins) :

    - l'objet (`cle`, `nom`, `documentation`, `type`, `proprietes`) ;
    - `relations` : chaque relation qui le désigne, avec son `sens` (« sortante »
      quand l'objet en est la source, « entrante » sinon), sa clé, son nom, son type,
      ses propriétés, et l'`objet` à l'autre bout ;
    - pour une relation : `source` et `cible`, les objets de ses deux extrémités.

    Les voisins sont lus dans la cartographie déjà écrite : un import qui crée
    l'objet et ses relations dans le même lot ne les voit pas encore."""
    doc = _summary(obj)
    relations: list[dict[str, Any]] = []
    for ref in space.users(obj.ref):
        found = space.objects.get(ref)
        if found is None:
            continue
        rel = found[1]
        source, target = space.ends(rel)
        outgoing = source == obj.ref
        other = space.objects.get((target if outgoing else source) or "")
        relations.append(
            {
                **_summary(rel),
                "sens": "sortante" if outgoing else "entrante",
                "objet": _summary(other[1]) if other is not None else None,
            }
        )
    doc["relations"] = relations
    if obj.is_relation:
        for name, value in (("source", obj.source), ("cible", obj.target)):
            end = space.find(value)
            doc[name] = _summary(end[1]) if end is not None else _bare(value)
    return doc


def _bare(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    type_slug, key = split_ref(value)
    return {KEY: key, "type": type_slug}


def apply_computed(
    space: Cartographie,
    obj: CartoObject,
    rules: list[Computed],
    *,
    create: bool,
    path: str,
) -> tuple[CartoObject, list[Problem]]:
    """L'objet avec ses valeurs calculées, et les problèmes (`computed_failed` : erreur
    d'évaluation ou résultat de base non textuel ; `computed_key_changed` : clé
    recalculée différente sur un objet existant)."""
    active = [r for r in rules if r.mode == EACH_SAVE or create]
    if not active:
        return obj, []
    context = context_of(space, obj)
    problems: list[Problem] = []
    values: dict[str, Any] = {}
    for rule in active:
        try:
            template: Template = compile_template(rule.template)
            values[rule.property] = evaluate(template, context, BUDGET)
        except EvaluationError as exc:
            detail = exc.message or exc.code
            problems.append(Problem(path, "computed_failed", detail, field=rule.property))
        except (TemplateSyntaxError, UnknownFunctionError, UnsupportedConstructError):
            reason = template_problem(rule.template) or "template"
            problems.append(Problem(path, "computed_failed", reason, field=rule.property))
    properties = dict(obj.properties)
    changes: dict[str, Any] = {}
    for prop, value in values.items():
        if prop in BASE_FIELDS:
            if value is not None and not isinstance(value, str | int | float):
                problems.append(Problem(path, "computed_failed", "texte attendu", field=prop))
                continue
            text = "" if value is None else str(value)
            if prop == KEY:
                if not create and text != obj.key:
                    problems.append(
                        Problem(path, "computed_key_changed", f"{obj.key} -> {text}", field=prop)
                    )
                    continue
                changes["key"] = text
            elif prop == NAME:
                changes["name"] = text
            else:
                changes["documentation"] = text
        elif value is None:
            properties.pop(prop, None)
        else:
            properties[prop] = value
    return replace(obj, properties=properties, **changes), problems
