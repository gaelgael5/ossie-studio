"""Le contrôle d'affichage d'une propriété, réglé dans l'Inspecteur commun (epics
« Property grid - … », à partir de la jauge à traits, ticket 2cdb871a).

Le contrôle vit dans le fichier d'extension du schéma (`schema_extend`), clé
`proprietes.<propriété>.controle` : une table dont `type` nomme le contrôle et dont les
autres clés sont ses réglages. Ce qui est standard reste dans le schéma : l'échelle d'une
jauge est le `minimum` et le `maximum` de la propriété, qui bornent aussi la validation
(une seule source de vérité). « Automatique » (le contrôle déduit du schéma) : pas
d'entrée.

Les mêmes règles valent pour tous les schémas (types de la cartographie, modèles de
référentiels) ; un refus est nommé, avec ses paramètres, et rien n'est écrit. Les
contrôles à venir (badges, liens, unités…) ajoutent leur vérification à `CHECKS`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.errors import ApiError

CONTROL_KEY = "controle"

GAUGE = "jauge"
# Les colorations d'une jauge : « risque » (plus grand = rouge), « amélioration » (plus
# grand = vert). Absente : risque.
COLORATIONS = ("risque", "amelioration")
# Au-delà, les traits deviennent trop fins pour se lire (borne revue si besoin).
GAUGE_MAX_STEPS = 10

URL = "url"
EMAIL = "email"
# Lien construit sur un gabarit d'URL (ticket 04b3b489) : `{$.chemin}` désigne une valeur
# de l'objet, chemins imbriqués possibles.
URL_TEMPLATE = "url_gabarit"
# Date affichée en relatif (« il y a 3 mois », ticket e16e6698).
RELATIVE_DATE = "date_relative"
DATE_FORMATS = frozenset({"date", "date-time"})
# Où s'ouvre un lien : nouvel onglet (défaut) ou le même (ticket 06e46d8b).
TABS = ("nouveau", "meme")

PLACEHOLDER = re.compile(r"\{\$\.([^{}]*)\}")
PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
WEB = re.compile(r"^https?://", re.IGNORECASE)
SCALAR_TYPES = frozenset({"string", "integer", "number"})


@dataclass(frozen=True)
class Context:
    """Ce qu'une vérification voit du schéma : toutes ses propriétés (après
    l'enregistrement), les champs de base de l'objet hors propriétés (une clé, un nom…),
    et les propriétés d'avant, sous leur nom d'après."""

    properties: Mapping[str, Any] = field(default_factory=dict)
    roots: frozenset[str] = frozenset()
    before: Mapping[str, Any] | None = None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_gauge(
    name: str, schema: Mapping[str, Any], control: Mapping[str, Any], _ctx: Context
) -> None:
    kind = schema.get("type")
    if kind != "integer":
        raise ApiError("property_gauge_type", property=name, type=str(kind or ""))
    low, high = schema.get("minimum"), schema.get("maximum")
    if not _is_int(low) or not _is_int(high):
        raise ApiError("property_gauge_bounds", property=name)
    if high <= low:
        raise ApiError("property_gauge_order", property=name, minimum=low, maximum=high)
    steps = high - low + 1
    if steps > GAUGE_MAX_STEPS:
        raise ApiError("property_gauge_steps", property=name, steps=steps, max=GAUGE_MAX_STEPS)
    coloration = control.get("coloration", COLORATIONS[0])
    if coloration not in COLORATIONS:
        raise ApiError("property_gauge_coloration", property=name, coloration=str(coloration))


def _check_tab(name: str, control: Mapping[str, Any]) -> None:
    tab = control.get("onglet", TABS[0])
    if tab not in TABS:
        raise ApiError("property_link_tab", property=name, onglet=str(tab))


def _check_url(
    name: str, schema: Mapping[str, Any], control: Mapping[str, Any], _ctx: Context
) -> None:
    """Lien (URL) : une propriété texte ; ouverture dans un nouvel onglet ou le même."""
    kind = schema.get("type")
    if kind != "string":
        raise ApiError("property_link_type", property=name, type=str(kind or ""))
    _check_tab(name, control)


def _check_email(
    name: str, schema: Mapping[str, Any], _control: Mapping[str, Any], _ctx: Context
) -> None:
    """E-mail en mailto (ticket 39c5e8f0) : une propriété texte."""
    kind = schema.get("type")
    if kind != "string":
        raise ApiError("property_link_type", property=name, type=str(kind or ""))


def template_paths(template: str) -> list[str] | None:
    """Les chemins des emplacements `{$.chemin}` d'un gabarit ; None : syntaxe invalide
    (accolade isolée, chemin mal formé)."""
    paths = PLACEHOLDER.findall(template)
    if any(not PATH.match(p) for p in paths):
        return None
    if "{" in PLACEHOLDER.sub("", template) or "}" in PLACEHOLDER.sub("", template):
        return None
    return paths


def _path_known(path: str, ctx: Context) -> bool:
    """Le chemin désigne-t-il une valeur que le schéma connaît ? Une propriété (ou un
    champ de base), puis, tant que le schéma décrit un objet, ses sous-propriétés."""
    root, *rest = path.split(".")
    if root in ctx.roots:
        return not rest
    schema = ctx.properties.get(root)
    for part in rest:
        props = schema.get("properties") if isinstance(schema, Mapping) else None
        if not isinstance(props, Mapping):
            return True  # objet sans sous-propriétés décrites : rien à vérifier plus loin
        schema = props.get(part)
        if schema is None:
            return False
    return root in ctx.properties


def _check_template(
    name: str, schema: Mapping[str, Any], control: Mapping[str, Any], ctx: Context
) -> None:
    """Lien par gabarit (ticket 04b3b489) : une propriété scalaire ; un gabarit http(s)
    dont chaque emplacement désigne une valeur connue de l'objet."""
    kind = schema.get("type")
    if kind not in SCALAR_TYPES:
        raise ApiError("property_link_template_type", property=name, type=str(kind or ""))
    _check_tab(name, control)
    template = control.get("gabarit")
    if not isinstance(template, str) or not template.strip():
        raise ApiError("property_link_template_empty", property=name)
    if not WEB.match(template.strip()):
        raise ApiError("property_link_template_scheme", property=name, template=template)
    paths = template_paths(template)
    if paths is None:
        raise ApiError("property_link_template_syntax", property=name, template=template)
    for path in paths:
        if _path_known(path, ctx):
            continue
        root = path.split(".")[0]
        if ctx.before is not None and root in ctx.before and root not in ctx.properties:
            # Une propriété retirée qu'un gabarit emploie : le message nomme les deux.
            raise ApiError("property_link_template_removed", property=root, template_property=name)
        raise ApiError("property_link_template_path", property=name, path=f"$.{path}")


def _check_relative_date(
    name: str, schema: Mapping[str, Any], _control: Mapping[str, Any], _ctx: Context
) -> None:
    """Date relative : une propriété texte au format `date` ou `date-time`."""
    if schema.get("type") != "string" or schema.get("format") not in DATE_FORMATS:
        raise ApiError("property_relative_date_format", property=name)


Check = Callable[[str, Mapping[str, Any], Mapping[str, Any], Context], None]

# Les contrôles connus et la vérification de chacun (schéma de la propriété, réglage).
CHECKS: dict[str, Check] = {
    GAUGE: _check_gauge,
    URL: _check_url,
    EMAIL: _check_email,
    URL_TEMPLATE: _check_template,
    RELATIVE_DATE: _check_relative_date,
}
# Les types JSON Schema que chaque contrôle accepte : une propriété qui en sort perd son
# contrôle (le service du fichier d'extension s'en charge, ticket 2cdb871a).
REQUIRED_TYPE: dict[str, frozenset[str]] = {
    GAUGE: frozenset({"integer"}),
    URL: frozenset({"string"}),
    EMAIL: frozenset({"string"}),
    URL_TEMPLATE: SCALAR_TYPES,
    RELATIVE_DATE: frozenset({"string"}),
}


def control_type(entry: Mapping[str, Any]) -> str | None:
    """Le contrôle réglé dans les réglages d'une propriété (None : automatique)."""
    control = entry.get(CONTROL_KEY)
    if isinstance(control, Mapping):
        kind = control.get("type")
        return kind if isinstance(kind, str) else None
    return None


def _template_roots(control: Mapping[str, Any]) -> set[str]:
    template = control.get("gabarit")
    paths = template_paths(template) if isinstance(template, str) else None
    return {p.split(".")[0] for p in paths or []}


def check_controls(
    properties: Mapping[str, Any],
    settings: Mapping[str, Mapping[str, Any]],
    before_properties: Mapping[str, Any] | None = None,
    before_settings: Mapping[str, Mapping[str, Any]] | None = None,
    roots: Iterable[str] = (),
) -> None:
    """Refuse un contrôle mal réglé pour sa propriété (`properties` : les schémas des
    propriétés après l'enregistrement ; `roots` : les champs de base de l'objet qu'un
    gabarit peut employer). Seul ce que l'enregistrement introduit ou casse est refusé :
    une propriété dont le contrôle et le schéma sont ceux d'avant (`before_*`, sous leur
    nom d'après) n'est pas revérifiée, sauf si un gabarit perd une valeur qu'il emploie,
    pour qu'un réglage écrit à la main ne bloque pas un enregistrement sans rapport. Un
    contrôle inconnu (écrit par une version à venir) est gardé tel quel, comme toute clé
    inconnue du fichier."""
    ctx = Context(properties, frozenset(roots), before_properties)
    for name, entry in settings.items():
        if CONTROL_KEY not in entry:
            continue
        kind = control_type(entry)
        check = CHECKS.get(kind or "")
        if check is None:
            continue
        control = entry[CONTROL_KEY]
        schema = properties.get(name)
        unchanged = (
            before_settings is not None
            and before_properties is not None
            and before_settings.get(name, {}).get(CONTROL_KEY) == control
            and before_properties.get(name) == schema
        )
        if unchanged and kind == URL_TEMPLATE:
            unchanged = _template_roots(control) <= set(properties) | ctx.roots
        if unchanged:
            continue
        check(name, schema if isinstance(schema, Mapping) else {}, control, ctx)


def with_renamed_templates(
    settings: Mapping[str, Mapping[str, Any]], renames: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """Les réglages où un gabarit suit le renommage d'une propriété qu'il emploie
    (`{$.espace}` → `{$.projet}`, ticket 04b3b489)."""
    out = {name: dict(entry) for name, entry in settings.items()}
    if not renames:
        return out
    pattern = re.compile(r"\{\$\.([A-Za-z_][A-Za-z0-9_]*)(?=[.}])")
    for entry in out.values():
        control = entry.get(CONTROL_KEY)
        if control_type(entry) != URL_TEMPLATE or not isinstance(control, Mapping):
            continue
        template = control.get("gabarit")
        if isinstance(template, str):
            moved = pattern.sub(lambda m: "{$." + renames.get(m.group(1), m.group(1)), template)
            if moved != template:
                entry[CONTROL_KEY] = {**control, "gabarit": moved}
    return out


def without_unfit_controls(
    settings: Mapping[str, Mapping[str, Any]],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Les réglages où une propriété dont le type vient de changer perd un contrôle qui
    ne convient plus à son nouveau type (une jauge sur un entier devenu texte) ; un
    contrôle posé sur une propriété dont le type n'a pas changé reste, et sa
    vérification le refusera s'il ne convient pas. `before` / `after` : les schémas des
    propriétés avant et après l'enregistrement, sous leur nom d'après."""
    out: dict[str, dict[str, Any]] = {}
    for name, entry in settings.items():
        kept = dict(entry)
        kind = control_type(entry)
        wanted = REQUIRED_TYPE.get(kind or "")
        old, new = before.get(name), after.get(name)
        old_type = old.get("type") if isinstance(old, Mapping) else None
        new_type = new.get("type") if isinstance(new, Mapping) else None
        if wanted is not None and old_type in wanted and new_type not in wanted:
            kept.pop(CONTROL_KEY, None)
        if kept:
            out[name] = kept
    return out


# --- Unité d'une propriété numérique (ticket 8c442f92) -----------------------------------
# `proprietes.<propriété>.unite: {texte, position: apres|avant}` ; texte libre court.

UNIT_KEY = "unite"
UNIT_MAX = 12
UNIT_POSITIONS = ("apres", "avant")
NUMERIC_TYPES = frozenset({"integer", "number"})


def check_units(
    properties: Mapping[str, Any],
    settings: Mapping[str, Mapping[str, Any]],
    before_properties: Mapping[str, Any] | None = None,
    before_settings: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Refuse une unité mal réglée : propriété non numérique, texte vide ou de plus de
    12 caractères, position inconnue. Seul ce que l'enregistrement change est vérifié."""
    for name, entry in settings.items():
        unit = entry.get(UNIT_KEY)
        if unit is None:
            continue
        schema = properties.get(name)
        if (
            before_settings is not None
            and before_properties is not None
            and before_settings.get(name, {}).get(UNIT_KEY) == unit
            and before_properties.get(name) == schema
        ):
            continue
        kind = schema.get("type") if isinstance(schema, Mapping) else None
        if kind not in NUMERIC_TYPES:
            raise ApiError("property_unit_type", property=name, type=str(kind or ""))
        text = unit.get("texte") if isinstance(unit, Mapping) else None
        if not isinstance(text, str) or not text.strip() or len(text) > UNIT_MAX:
            raise ApiError("property_unit_text", property=name, max=UNIT_MAX)
        position = unit.get("position", UNIT_POSITIONS[0])
        if position not in UNIT_POSITIONS:
            raise ApiError("property_unit_position", property=name, position=str(position))


def without_unfit_units(
    settings: Mapping[str, Mapping[str, Any]],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Une propriété numérique devenue texte perd son unité (le service s'en charge)."""
    out: dict[str, dict[str, Any]] = {}
    for name, entry in settings.items():
        kept = dict(entry)
        old, new = before.get(name), after.get(name)
        old_type = old.get("type") if isinstance(old, Mapping) else None
        new_type = new.get("type") if isinstance(new, Mapping) else None
        if UNIT_KEY in kept and old_type in NUMERIC_TYPES and new_type not in NUMERIC_TYPES:
            kept.pop(UNIT_KEY)
        if kept:
            out[name] = kept
    return out
