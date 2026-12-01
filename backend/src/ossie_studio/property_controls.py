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

from collections.abc import Callable, Mapping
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
# Où s'ouvre un lien : nouvel onglet (défaut) ou le même (ticket 06e46d8b).
TABS = ("nouveau", "meme")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_gauge(name: str, schema: Mapping[str, Any], control: Mapping[str, Any]) -> None:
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


def _check_url(name: str, schema: Mapping[str, Any], control: Mapping[str, Any]) -> None:
    """Lien (URL) : une propriété texte ; ouverture dans un nouvel onglet ou le même."""
    kind = schema.get("type")
    if kind != "string":
        raise ApiError("property_link_type", property=name, type=str(kind or ""))
    tab = control.get("onglet", TABS[0])
    if tab not in TABS:
        raise ApiError("property_link_tab", property=name, onglet=str(tab))


def _check_email(name: str, schema: Mapping[str, Any], _control: Mapping[str, Any]) -> None:
    """E-mail en mailto (ticket 39c5e8f0) : une propriété texte."""
    kind = schema.get("type")
    if kind != "string":
        raise ApiError("property_link_type", property=name, type=str(kind or ""))


# Les contrôles connus et la vérification de chacun (schéma de la propriété, réglage).
CHECKS: dict[str, Callable[[str, Mapping[str, Any], Mapping[str, Any]], None]] = {
    GAUGE: _check_gauge,
    URL: _check_url,
    EMAIL: _check_email,
}
# Le type JSON Schema que chaque contrôle demande : une propriété qui en change perd son
# contrôle (le service du fichier d'extension s'en charge, ticket 2cdb871a).
REQUIRED_TYPE: dict[str, str] = {GAUGE: "integer", URL: "string", EMAIL: "string"}


def control_type(entry: Mapping[str, Any]) -> str | None:
    """Le contrôle réglé dans les réglages d'une propriété (None : automatique)."""
    control = entry.get(CONTROL_KEY)
    if isinstance(control, Mapping):
        kind = control.get("type")
        return kind if isinstance(kind, str) else None
    return None


def check_controls(
    properties: Mapping[str, Any],
    settings: Mapping[str, Mapping[str, Any]],
    before_properties: Mapping[str, Any] | None = None,
    before_settings: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Refuse un contrôle mal réglé pour sa propriété (`properties` : les schémas des
    propriétés après l'enregistrement). Seul ce que l'enregistrement introduit ou casse
    est refusé : une propriété dont le contrôle et le schéma sont ceux d'avant
    (`before_*`, sous leur nom d'après) n'est pas revérifiée, pour qu'un réglage écrit à
    la main ne bloque pas un enregistrement sans rapport. Un contrôle inconnu (écrit par
    une version à venir) est gardé tel quel, comme toute clé inconnue du fichier."""
    for name, entry in settings.items():
        if CONTROL_KEY not in entry:
            continue
        check = CHECKS.get(control_type(entry) or "")
        if check is None:
            continue
        schema = properties.get(name)
        if (
            before_settings is not None
            and before_properties is not None
            and before_settings.get(name, {}).get(CONTROL_KEY) == entry[CONTROL_KEY]
            and before_properties.get(name) == schema
        ):
            continue
        check(name, schema if isinstance(schema, Mapping) else {}, entry[CONTROL_KEY])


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
        if wanted is not None and old_type == wanted and new_type != wanted:
            kept.pop(CONTROL_KEY, None)
        if kept:
            out[name] = kept
    return out
