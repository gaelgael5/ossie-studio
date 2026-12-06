"""Membres d'une énumération collectés par les parseurs de code (ticket docflow
a972e813) : nom, valeur écrite dans le code, description.

`enum: [...]` reste tel quel dans le schéma (sens JSON Schema, lecteurs existants :
le ticket interdit d'y toucher) ; les membres détaillés vont dans l'extension
`x-enum-members`, une liste ordonnée `{name, value?, description?}`.

Règle commune : la valeur est **celle que le code écrit**, jamais déduite. Une
valeur implicite (C# `A, B`, TypeScript `Red`) n'est pas inventée, même quand le
langage la fixe : le lecteur voit ainsi ce qui est écrit, et une valeur absente
signale qu'elle dépend de l'ordre des membres.
"""

from __future__ import annotations

import re
from typing import Any

ENUM_MEMBERS_KEY = "x-enum-members"

# Entier décimal (séparateurs `_`, suffixes de type `10L`, `5u`). Un hexadécimal
# ou un binaire (`0x10`, `0b100`, fréquents dans une enum `[Flags]`) reste en
# texte : le ticket veut la valeur « telle qu'écrite », et `16` cacherait le bit.
_INT = re.compile(r"[-+]?[0-9][0-9_]*[uUlL]*")
_FLOAT = re.compile(r"[-+]?[0-9][0-9_]*\.[0-9_]+([eE][-+]?[0-9]+)?[fFdDmM]?")
_QUOTES = ('"', "'", "`")


def literal_value(text: str) -> int | float | str:
    """Valeur d'un littéral tel qu'écrit : entier ou décimal en base dix en
    nombre, chaîne sans ses guillemets ; toute autre écriture (`0x10`, `1 << 2`,
    `A | B`, `auto()`) gardée **en texte** — le ticket demande de ne pas
    l'évaluer."""
    raw = text.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in _QUOTES:
        return raw[1:-1]
    digits = raw.rstrip("uUlL").replace("_", "")
    # `010` vaut 8 en Java et 10 en C# : sans le langage, gardé en texte plutôt
    # que de risquer une valeur fausse.
    if _INT.fullmatch(raw) and not re.fullmatch(r"[-+]?0[0-9]+", digits):
        return int(digits)
    if _FLOAT.fullmatch(raw):
        return float(raw.rstrip("fFdDmM").replace("_", ""))
    return raw


def enum_member(name: str, value: Any = None, description: str = "") -> dict[str, Any]:
    """Un membre : clés absentes plutôt que vides, pour que le YAML ne dise que
    ce que le code dit (« pas de valeur » ≠ « valeur vide »)."""
    member: dict[str, Any] = {"name": name}
    if value is not None and value != "":
        member["value"] = value
    if description:
        member["description"] = description
    return member


def enum_members_of(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Les membres lus dans un schéma (raw ou asset), filtrés de ce qui n'a pas la
    forme attendue : un asset édité à la main ne doit pas casser un écran."""
    items = node.get(ENUM_MEMBERS_KEY)
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]:
            out.append(
                enum_member(item["name"], item.get("value"), str(item.get("description") or ""))
            )
    return out
