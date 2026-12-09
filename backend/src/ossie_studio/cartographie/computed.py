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
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ossie_studio import jslt_sandbox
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
# Délai du processus d'évaluation (ticket f285aac7) pour les champs calculés d'un appel,
# plus une part par objet d'un lot : un template ordinaire prend moins d'une milliseconde.
COMPUTED_SECONDS = 3.0
COMPUTED_SECONDS_PER_OBJECT = 0.02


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


def evaluate_rules(rules: list[tuple[str, str]], context: Any) -> list[tuple[str, bool, Any]]:
    """Chaque règle (propriété, template) évaluée sur l'entrée : `(propriété, True, valeur)`
    ou `(propriété, False, motif de l'erreur)`. Évaluation DANS le processus appelant : le
    serveur passe par `apply_computed`, qui l'exécute dans un processus d'évaluation."""
    out: list[tuple[str, bool, Any]] = []
    for prop, source in rules:
        try:
            template: Template = compile_template(source)
            out.append((prop, True, evaluate(template, context, BUDGET)))
        except EvaluationError as exc:
            out.append((prop, False, exc.message or exc.code))
        except (TemplateSyntaxError, UnknownFunctionError, UnsupportedConstructError):
            out.append((prop, False, template_problem(source) or "template"))
    return out


def apply_computed(
    space: Cartographie,
    obj: CartoObject,
    rules: list[Computed],
    *,
    create: bool,
    path: str,
) -> tuple[CartoObject, list[Problem]]:
    """L'objet avec ses valeurs calculées, et les problèmes (`computed_failed` : erreur
    d'évaluation, dépassement du délai ou de la mémoire, ou résultat de base non textuel ;
    `computed_key_changed` : clé recalculée différente sur un objet existant)."""
    [result] = apply_computed_many(space, [(obj, rules, create, path)])
    return result


def apply_computed_many(
    space: Cartographie, items: list[tuple[CartoObject, list[Computed], bool, str]]
) -> list[tuple[CartoObject, list[Problem]]]:
    """`apply_computed` pour chaque (objet, règles, création ?, chemin) d'un lot (un
    import), en UN appel au processus d'évaluation.

    Règle de sécurité (décision de Gael, ticket f285aac7) : un template est écrit par une
    personne ; il s'évalue dans un processus séparé qu'on tue au-delà du délai, jamais
    dans celui du serveur, où un seul appel de fonction (expression régulière à retour
    arrière) le figeait pour tout le monde. Ne pas revenir à `evaluate` ici. Un dépassement
    refuse chaque objet du lot par `computed_failed`, sur chacune de ses propriétés."""
    actives = [[r for r in rules if r.mode == EACH_SAVE or new] for _o, rules, new, _p in items]
    jobs = [
        ([(r.property, r.template) for r in active], context_of(space, obj))
        for (obj, _r, _c, _p), active in zip(items, actives, strict=True)
        if active
    ]
    outcomes: list[list[tuple[str, bool, Any]]] = []
    if jobs:
        seconds = COMPUTED_SECONDS + COMPUTED_SECONDS_PER_OBJECT * len(jobs)
        try:
            outcomes = jslt_sandbox.run("computed", (jobs,), seconds)
        except jslt_sandbox.SandboxError as exc:
            outcomes = [[(prop, False, exc.message) for prop, _s in rules] for rules, _c in jobs]
    found = iter(outcomes)
    return [
        _merged(obj, next(found), create, path) if active else (obj, [])
        for (obj, _r, create, path), active in zip(items, actives, strict=True)
    ]


def _merged(
    obj: CartoObject, outcome: list[tuple[str, bool, Any]], create: bool, path: str
) -> tuple[CartoObject, list[Problem]]:
    problems: list[Problem] = []
    values: dict[str, Any] = {}
    for prop, ok, value in outcome:
        if ok:
            values[prop] = value
        else:
            problems.append(Problem(path, "computed_failed", value, field=prop))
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


# --- Par couple type source → type cible (ticket 692dcd89) ---------------------------
#
# Gael (30/11) : « la règle … puisse être différente par type d'objet source et cible »,
# « dans la page des Relations pouvoir sélectionner une relation d'une source à une cible
# et ajouter un champ calculé ». Décision du même jour : la valeur calculée est une
# propriété du **type de relation**. La règle vit dans le fichier d'extension du type
# **source**, puisque c'est sa page Relations qui la règle et son Enregistrer qui l'écrit :
#
#     calculs_relations:
#       communique:            # type de relation
#         application:         # type cible
#           libelle:           # propriété du type de relation (de base comprise)
#             template: '$.source.nom + " → " + $.cible.nom'
#             mode: chaque_enregistrement
#
# Priorité à l'écriture d'une relation : règle du couple, sinon règle de la propriété
# posée sur le type de relation (ticket 3846b80d).

RELATION_COMPUTED_KEY = "calculs_relations"


@dataclass(frozen=True, order=True)
class RelationComputed:
    """Pour les relations de type `relation` d'un objet de ce type vers un objet de type
    `target` : la propriété `property` de la relation est calculée par `template`."""

    relation: str
    target: str
    property: str
    template: str
    mode: str = EACH_SAVE

    def payload(self) -> dict[str, str]:
        return {
            "relation": self.relation,
            "target": self.target,
            "property": self.property,
            "template": self.template,
            "mode": self.mode,
        }

    def rule(self) -> Computed:
        return Computed(self.property, self.template, self.mode)


def parse_relation_computed(data: Mapping[str, Any]) -> list[RelationComputed]:
    """La section `calculs_relations` du fichier d'extension. Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(RELATION_COMPUTED_KEY) or {}

    def unreadable(where: str) -> CartographieError:
        return CartographieError(
            "type_extend_unreadable", detail=f"{RELATION_COMPUTED_KEY} : {where} illisible"
        )

    if not isinstance(raw, dict):
        raise unreadable(RELATION_COMPUTED_KEY)
    out: list[RelationComputed] = []
    for relation, targets in raw.items():
        if not isinstance(relation, str) or not isinstance(targets, dict):
            raise unreadable(str(relation))
        for target, props in targets.items():
            if not isinstance(target, str) or not isinstance(props, dict):
                raise unreadable(f"{relation}/{target}")
            for c in parse_computed({COMPUTED_KEY: props}):
                out.append(RelationComputed(relation, target, c.property, c.template, c.mode))
    return sorted(out)


def relation_computed_section(rules: Iterable[RelationComputed]) -> dict[str, Any] | None:
    """La section à écrire (None : retirée), triée."""
    out: dict[str, Any] = {}
    for r in sorted(rules):
        out.setdefault(r.relation, {}).setdefault(r.target, {})[r.property] = {
            "template": r.template,
            "mode": r.mode,
        }
    return out or None


def check_relation_computed(
    where: str,
    rules: list[RelationComputed],
    relation_properties: Mapping[str, Container[str]],
    types: Container[str],
) -> list[Problem]:
    """Les problèmes des règles par couple : type de relation ou type cible inconnu,
    propriété absente du type de relation, template illisible. `relation_properties` :
    les propriétés calculables de chaque type de relation de l'espace (base comprise)."""
    problems: list[Problem] = []
    for r in rules:
        field = f"{r.relation}/{r.target}/{r.property}"
        props = relation_properties.get(r.relation)
        if props is None:
            problems.append(Problem(where, "computed_relation_unknown", r.relation, field=field))
        elif r.property not in props and r.property not in BASE_FIELDS:
            problems.append(Problem(where, "computed_field", r.property, field=field))
        if r.target not in types:
            problems.append(Problem(where, "computed_target_unknown", r.target, field=field))
        reason = template_problem(r.template)
        if reason is not None:
            problems.append(Problem(where, "computed_template", reason, field=field))
    return sorted(set(problems))


def rules_for(space: Cartographie, obj: CartoObject) -> list[Computed]:
    """Les règles qui s'appliquent à cet objet : celles de son type et, pour une
    relation, celles du couple (type source, type cible), qui l'emportent par
    propriété, puis celle de la relation précise (ticket 12892431). Une extrémité
    introuvable (pas encore écrite) : pas de règle de couple."""
    return sorted(c for _origin, c in rule_origins(space, obj).values())


# --- Règle propre à une relation précise (ticket 12892431) ---------------------------
#
# Gael (30/11) : « Dans les objets on a les relations qui sont visibles je veux pouvoir
# pour chaque objet cible pouvoir ajouter une règle ». Décision du même jour : la règle
# vaut **pour cette relation seule** et remplace celle du couple de types. Elle vit dans
# le fichier d'extension du **type de la relation** (hors document standard), par clé :
#
#     calculs_par_relation:
#       SRV-1:
#         libelle:
#           template: '"cas particulier"'
#
# Priorité : relation précise, puis couple, puis propriété du type de relation. La
# règle disparaît avec la relation (`forget_object_rules`, appelé à chaque suppression).

OBJECT_COMPUTED_KEY = "calculs_par_relation"
ORIGIN_TYPE, ORIGIN_COUPLE, ORIGIN_RELATION = "type", "couple", "relation"


def parse_object_computed(data: Mapping[str, Any]) -> dict[str, list[Computed]]:
    """La section `calculs_par_relation` : règles par clé de relation."""
    raw = data.get(OBJECT_COMPUTED_KEY) or {}
    if not isinstance(raw, dict):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{OBJECT_COMPUTED_KEY} : dictionnaire attendu"
        )
    out: dict[str, list[Computed]] = {}
    for key, props in raw.items():
        if not isinstance(key, str) or not isinstance(props, dict):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{OBJECT_COMPUTED_KEY} : {key} illisible"
            )
        out[key] = parse_computed({COMPUTED_KEY: props})
    return out


def object_computed_section(rules: Mapping[str, list[Computed]]) -> dict[str, Any] | None:
    """La section à écrire (None : retirée), clés triées, sans entrée vide."""
    return {key: computed_section(found) for key, found in sorted(rules.items()) if found} or None


def rule_origins(space: Cartographie, obj: CartoObject) -> dict[str, tuple[str, Computed]]:
    """Par propriété, la règle qui s'applique et son origine (`type`, `couple`,
    `relation`) : ce que la fiche montre comme « hérité de … »."""
    out: dict[str, tuple[str, Computed]] = {
        c.property: (ORIGIN_TYPE, c) for c in space.computed.get(obj.type, [])
    }
    if obj.is_relation:
        source, target = space.find(obj.source), space.find(obj.target)
        if source is not None and target is not None:
            for r in space.relation_computed.get(source[1].type, []):
                if r.relation == obj.type and r.target == target[1].type:
                    out[r.property] = (ORIGIN_COUPLE, r.rule())
        for c in space.object_computed.get(obj.type, {}).get(obj.key, []):
            out[c.property] = (ORIGIN_RELATION, c)
    return out


def forget_object_rules(root: Path, type_slug: str, key: str) -> None:
    """Retire la règle propre d'un objet supprimé (rien s'il n'en a pas)."""
    # Import tardif : le module des liens dépend des référentiels, inutile au calcul.
    from ossie_studio.cartographie.referentiel_links import (
        read_extend_data,
        write_extend_sections,
    )

    try:
        data = read_extend_data(root, type_slug)
        rules = parse_object_computed(data)
    except CartographieError:
        return  # Fichier illisible : signalé à la lecture, rien à retirer ici.
    if key in rules:
        rules.pop(key)
        section = object_computed_section(rules)
        write_extend_sections(root, type_slug, {OBJECT_COMPUTED_KEY: section})
