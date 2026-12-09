"""L'affichage personnalisé d'une propriété, par valeur (epic « Property grid - Badges
colorés par valeur », à partir du ticket 1341837e ; reprise du ticket 65cacaec).

Gael (01/12/2026) : « Ce n'est pas juste la carto, c'est toute l'application », et
étendre la personnalisation existante (icône et couleur par valeur) plutôt que créer un
second mécanisme. Le réglage vit dans le fichier d'extension du schéma
(`schema_extend`), clé `proprietes.<propriété>.affichage` :

    affichage:
      rendu: badge              # icone_texte (défaut) | badge | icone_badge
      valeurs:                  # une règle par valeur
        obsolete: {icone: alerte, couleur: "#c62828"}
        actif: {couleur: "#2e7d32"}           # icône facultative en badge
        "true": {libelle: Exposé, couleur: "#2e7d32"}
        "false": {masquer: true}              # booléen : ne rien afficher
      mode: bits                # entier en masque de bits (au lieu de `valeurs`)
      bits:
        - {bit: 0, libelle: Lecture, couleur: "#1565c0"}

Une propriété peut en avoir un si ses valeurs sont connues : une énumération (`enum`,
ou `items.enum` d'une liste), un booléen, un entier en masque de bits, ou (types de la
cartographie) une propriété liée à un référentiel à clé simple. Les mêmes règles valent
pour tous les schémas ; un refus est nommé, avec ses paramètres, avant toute écriture.
Comme pour les contrôles (`property_controls`), seul ce que l'enregistrement introduit
ou casse est vérifié, et un changement du schéma fait suivre le réglage : une valeur
retirée de l'énumération perd sa règle, une propriété qui ne peut plus en avoir le perd.

Les types de la cartographie ont une section `affichage` plus ancienne (ticket
65cacaec : propriété → valeur → {icone, couleur}) ; elle reste lue (`with_legacy`) et
une propriété y est reprise sans perte dès que ses réglages sont enregistrés.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from ossie_studio.errors import ApiError

DISPLAY_KEY = "affichage"
RENDERINGS = ("icone_texte", "badge", "icone_badge")
DEFAULT_RENDERING = RENDERINGS[0]
BITS_MODE = "bits"
MAX_BIT = 31
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
BOOLEAN_VALUES = ("true", "false")

Icons = Mapping[str, Mapping[str, str]]


def _schema(properties: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    schema = properties.get(name)
    return schema if isinstance(schema, Mapping) else {}


def allowed_values(schema: Mapping[str, Any]) -> list[str] | None:
    """Les valeurs qu'un affichage par valeur peut régler (forme texte) ; None : la
    propriété n'a pas de valeurs connues par son schéma."""
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return [_text(v) for v in enum]
    items = schema.get("items")
    if schema.get("type") == "array" and isinstance(items, Mapping):
        inner = items.get("enum")
        if isinstance(inner, list) and inner:
            return [_text(v) for v in inner]
    if schema.get("type") == "boolean":
        return list(BOOLEAN_VALUES)
    return None


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def supports_display(schema: Mapping[str, Any], linked: bool, mode: Any = None) -> bool:
    """La propriété peut-elle avoir un affichage par valeur (dans ce mode) ?"""
    if mode == BITS_MODE:
        return schema.get("type") == "integer"
    return linked or allowed_values(schema) is not None


def _check_rule(name: str, value: str, rule: Any, rendering: str, icons: Icons | None) -> None:
    if not isinstance(rule, Mapping):
        raise ApiError("property_display_invalid", property=name)
    if not value:
        raise ApiError("property_display_value", property=name, value=value)
    label = rule.get("libelle")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise ApiError("property_display_label", property=name, value=value)
    hidden = rule.get("masquer", False)
    if not isinstance(hidden, bool):
        raise ApiError("property_display_invalid", property=name)
    if hidden:
        return
    color = rule.get("couleur")
    # `fullmatch` (ticket 3535728a) : `$` laissait passer un saut de ligne final.
    if not isinstance(color, str) or not COLOR.fullmatch(color):
        raise ApiError("property_display_color", property=name, value=value, color=str(color))
    icon = rule.get("icone")
    if icon is None and rendering == "icone_texte":
        # Sans icône, le rendu « icône + texte » n'affiche rien de plus que la valeur.
        raise ApiError("property_display_icon", property=name, value=value, icon="")
    if icon is not None and (not isinstance(icon, str) or icons is None or icon not in icons):
        raise ApiError("property_display_icon", property=name, value=value, icon=str(icon))


def _check_bits(name: str, bits: Any, rendering: str, icons: Icons | None) -> None:
    if not isinstance(bits, list):
        raise ApiError("property_display_invalid", property=name)
    seen: set[int] = set()
    for entry in bits:
        if not isinstance(entry, Mapping):
            raise ApiError("property_display_invalid", property=name)
        bit = entry.get("bit")
        if not isinstance(bit, int) or isinstance(bit, bool) or not 0 <= bit <= MAX_BIT:
            raise ApiError("property_display_bit", property=name, bit=str(bit), max=MAX_BIT)
        if bit in seen:
            raise ApiError("property_display_bit_duplicate", property=name, bit=bit)
        seen.add(bit)
        label = entry.get("libelle")
        if not isinstance(label, str) or not label.strip():
            raise ApiError("property_display_label", property=name, value=str(bit))
        rule = {k: v for k, v in entry.items() if k != "bit"}
        _check_rule(name, str(bit), rule, rendering, icons)


def check_one(
    name: str, schema: Mapping[str, Any], linked: bool, display: Any, icons: Icons | None
) -> None:
    """Refuse un affichage mal réglé pour sa propriété."""
    if not isinstance(display, Mapping):
        raise ApiError("property_display_invalid", property=name)
    mode = display.get("mode")
    if mode not in (None, BITS_MODE) or not supports_display(schema, linked, mode):
        raise ApiError("property_display_unsupported", property=name)
    rendering = display.get("rendu", DEFAULT_RENDERING)
    if rendering not in RENDERINGS:
        raise ApiError("property_display_rendering", property=name, rendu=str(rendering))
    if mode == BITS_MODE:
        _check_bits(name, display.get("bits", []), rendering, icons)
        return
    rules = display.get("valeurs", {})
    if not isinstance(rules, Mapping):
        raise ApiError("property_display_invalid", property=name)
    allowed = None if linked else allowed_values(schema)
    for value, rule in rules.items():
        text = _text(value)
        if allowed is not None and text not in allowed:
            raise ApiError("property_display_value", property=name, value=text)
        _check_rule(name, text, rule, rendering, icons)


def check_display(
    properties: Mapping[str, Any],
    settings: Mapping[str, Mapping[str, Any]],
    icons: Icons | None,
    linked: Iterable[str] = (),
    before_properties: Mapping[str, Any] | None = None,
    before_settings: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Refuse un affichage mal réglé. Seul ce que l'enregistrement introduit ou casse
    est vérifié : une propriété dont l'affichage et le schéma sont ceux d'avant (sous
    leur nom d'après) ne l'est pas. `icons` : les icônes du référentiel `icones`
    (None : il manque, toute icône est alors refusée)."""
    links = set(linked)
    for name, entry in settings.items():
        if DISPLAY_KEY not in entry:
            continue
        schema = _schema(properties, name)
        if (
            before_settings is not None
            and before_properties is not None
            and before_settings.get(name, {}).get(DISPLAY_KEY) == entry[DISPLAY_KEY]
            and before_properties.get(name) == properties.get(name)
        ):
            continue
        check_one(name, schema, name in links, entry[DISPLAY_KEY], icons)


def without_stale_display(
    settings: Mapping[str, Mapping[str, Any]],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    linked_before: Iterable[str] = (),
    linked_after: Iterable[str] = (),
) -> dict[str, dict[str, Any]]:
    """Les réglages après un changement du schéma (sous les noms d'après) : une valeur
    retirée de l'énumération perd sa règle ; une propriété qui pouvait avoir un
    affichage et ne le peut plus (énumération retirée, type changé, lien retiré) le
    perd. Ce qui n'était pas permis avant reste, pour que la vérification le refuse."""
    was_linked, is_linked = set(linked_before), set(linked_after)
    out: dict[str, dict[str, Any]] = {}
    for name, entry in settings.items():
        kept = dict(entry)
        display = entry.get(DISPLAY_KEY)
        if isinstance(display, Mapping):
            old, new = _schema(before, name), _schema(after, name)
            mode = display.get("mode")
            could = supports_display(old, name in was_linked, mode)
            if could and not supports_display(new, name in is_linked, mode):
                kept.pop(DISPLAY_KEY)
            elif mode != BITS_MODE and name not in is_linked:
                rules = display.get("valeurs")
                old_values, new_values = allowed_values(old), allowed_values(new)
                if isinstance(rules, Mapping) and old_values is not None and new_values is not None:
                    gone = set(old_values) - set(new_values)
                    if any(_text(v) in gone for v in rules):
                        valeurs = {v: r for v, r in rules.items() if _text(v) not in gone}
                        rest = {k: v for k, v in display.items() if k != "valeurs"}
                        if valeurs:
                            rest["valeurs"] = valeurs
                        # Plus aucune règle ni rendu : l'affichage disparaît.
                        if rest:
                            kept[DISPLAY_KEY] = rest
                        else:
                            kept.pop(DISPLAY_KEY)
        if kept:
            out[name] = kept
    return out


def needs_icons(settings: Mapping[str, Mapping[str, Any]]) -> bool:
    """Un affichage réglé : il faut les icônes pour le vérifier ou le montrer."""
    return any(DISPLAY_KEY in entry for entry in settings.values())


def used_icons(settings: Mapping[str, Mapping[str, Any]], icons: Icons | None) -> dict[str, Any]:
    """Les icônes que les affichages réglés emploient ({code: {label, svg}}) : ce qu'il
    faut à l'écran pour les dessiner, sans tout le référentiel."""
    if not icons:
        return {}
    codes: set[str] = set()
    for entry in settings.values():
        display = entry.get(DISPLAY_KEY)
        if not isinstance(display, Mapping):
            continue
        rules: list[Any] = (
            list((display.get("valeurs") or {}).values())
            if isinstance(display.get("valeurs"), Mapping)
            else []
        )
        if isinstance(display.get("bits"), list):
            rules += display["bits"]
        for rule in rules:
            icon = rule.get("icone") if isinstance(rule, Mapping) else None
            if isinstance(icon, str) and icon in icons:
                codes.add(icon)
    return {code: dict(icons[code]) for code in sorted(codes)}


def with_legacy(
    settings: Mapping[str, Mapping[str, Any]], rules: Iterable[Any]
) -> dict[str, dict[str, Any]]:
    """Les réglages où l'ancienne section `affichage` d'un type de carto (règles
    `DisplayRule` : propriété, valeur, icône, couleur) tient lieu d'affichage aux
    propriétés qui n'en ont pas dans `proprietes`."""
    out = {name: dict(entry) for name, entry in settings.items()}
    legacy: dict[str, dict[str, dict[str, str]]] = {}
    for r in rules:
        legacy.setdefault(r.property, {})[r.value] = {"icone": r.icon, "couleur": r.color}
    for name, valeurs in legacy.items():
        entry = out.setdefault(name, {})
        if DISPLAY_KEY not in entry:
            entry[DISPLAY_KEY] = {"valeurs": valeurs}
    return out
