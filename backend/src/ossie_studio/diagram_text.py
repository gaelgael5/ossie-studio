"""Écriture du texte Mermaid que lit le composant `<urban-class>` (epic docflow dfd37035,
« Diagrammes de classes et de datasets »).

Ossie génère deux diagrammes, jamais stockés : l'entité-relation d'un domaine
(`domains/diagram.py`, genre `er`) et le diagramme de classes d'un objet raw et de son
voisinage (`sources/class_diagram.py`, genre `class`). Ce module porte ce qu'ils partagent,
d'après le contrat du composant (workspace docflow `urban-class`, « Contrat du composant ») :

- **identifiant d'une boîte** : « l'identifiant d'une classe ou d'une entité est son nom
  Mermaid ». Un nom de dataset ou un titre d'objet est libre (espaces, accents, mots réservés
  de Mermaid) : `box_ids` en tire un nom Mermaid sûr et unique, le vrai nom restant le
  libellé affiché (`Nom["Libellé"]`) ;
- **identifiant d'une relation** : un commentaire `%% @r-<4 à 8 caractères base36>` sur la
  ligne qui la précède ; `relation_id` le calcule d'après une clé stable de l'hôte ;
- **annexe** (`.extend.yaml` du composant) : `version: 1` et `items.<id>.position: {x, y}`,
  coin haut-gauche en px à 100 %. `layout_extend` et `layout_positions` traduisent entre les
  positions qu'Ossie range par nom et cette annexe.

Le texte produit est du Mermaid pur : les tests le font lire par la bibliothèque `mermaid`
du frontend (`frontend/src/diagramTextMermaid.test.ts`), sur les mêmes fichiers d'or.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

# Assets du composant `<urban-class>` (sous /api : seul préfixe relayé par le nginx du
# front ; jamais par un CDN), comme ceux des autres composants urban-*.
CLASS_EDITOR_PATH = "/api/class"

INDENT = "  "
EXTEND_VERSION = 1
# Identifiant d'une relation ou d'une note (contrat : `<préfixe>-<4 à 8 caractères base36>`).
RELATION_ID = re.compile(r"^r-[0-9a-z]{4,8}$")

_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"
_NOT_ID_CHAR = re.compile(r"[^A-Za-z0-9_]+")
_SAFE_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_PERCENTS = re.compile(r"%{2,}")
_WIDE_PERCENT = chr(0xFF05)


def ascii_word(name: str) -> str:
    """`name` réduit aux lettres sans accent, chiffres et `_` (le reste devient `_`), sans
    `_` en tête ni en fin ; peut être vide."""
    decomposed = unicodedata.normalize("NFKD", name)
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _NOT_ID_CHAR.sub("_", bare).strip("_")


def box_id(name: str, taken: set[str], reserved: frozenset[str], fallback: str) -> str:
    """Un nom Mermaid sûr et libre pour la boîte nommée `name` chez Ossie.

    Un nom déjà sûr (`[A-Za-z_][A-Za-z0-9_]*`, hors mots réservés) est gardé tel quel ;
    sinon il est réduit (`Client web` → `Client_web`), préfixé de `fallback` s'il commence
    par un chiffre ou s'il est vide, et suivi de `_` s'il est un mot réservé de Mermaid
    (comparé sans casse). Un identifiant déjà pris (`taken`, en minuscules) est départagé
    par un rang (`_2`, `_3`…) : le premier venu garde le nom nu. `taken` reçoit le rendu."""
    base = ascii_word(name)
    if not base or base[0].isdigit():
        base = f"{fallback}_{base}".rstrip("_")
    if base.lower() in reserved:
        base = f"{base}_"
    candidate, rank = base, 2
    while candidate.lower() in taken:
        candidate, rank = f"{base}_{rank}", rank + 1
    taken.add(candidate.lower())
    return candidate


def box_ids(names: Iterable[str], reserved: frozenset[str], fallback: str) -> dict[str, str]:
    """Le nom Mermaid (`box_id`) de chaque boîte, par son nom chez Ossie, dans l'ordre
    donné ; un nom répété ne compte qu'une fois."""
    out: dict[str, str] = {}
    taken: set[str] = set()
    for name in names:
        if name not in out:
            out[name] = box_id(name, taken, reserved, fallback)
    return out


def is_safe_id(text: str) -> bool:
    return _SAFE_ID.match(text) is not None


def quoted(text: str) -> str:
    """`text` entre guillemets doubles, pour un libellé Mermaid : sur une ligne, sans
    guillemet double (→ `'`), sans barre oblique inverse (→ `/`) et sans `%%` (début de
    commentaire Mermaid, → `%`)."""
    flat = _CONTROL.sub(" ", text).replace('"', "'").replace("\\", "/")
    return f'"{_PERCENTS.sub("%", flat).strip()}"'


def box_label(box_id: str, name: str) -> str:
    """La déclaration du nom d'une boîte : son identifiant seul s'il est son nom, sinon
    suivi du libellé (`Client_web["Client web"]`). Mermaid refuse `%` dans le libellé d'une
    entité (constaté sur 11.17.2) : il y devient le signe pour cent pleine chasse (U+FF05),
    qui se lit pareil."""
    return box_id if box_id == name else f"{box_id}[{quoted(name).replace('%', _WIDE_PERCENT)}]"


def relation_id(key: str, taken: set[str]) -> str:
    """Identifiant `r-…` d'une relation, calculé d'après `key` (la clé stable de la
    relation chez l'hôte) : le même texte donne le même identifiant d'un chargement à
    l'autre, la sélection du composant survit donc au rechargement. `taken` reçoit
    l'identifiant rendu ; une collision est levée en rallongeant la clé."""
    salt = 0
    while True:
        seed = key if salt == 0 else f"{key}\x00{salt}"
        number = int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:6], "big")
        digits = ""
        for _ in range(8):
            number, rest = divmod(number, 36)
            digits += _BASE36[rest]
        candidate = f"r-{digits}"
        if candidate not in taken:
            taken.add(candidate)
            return candidate
        salt += 1


# --- Annexe du composant : positions --------------------------------------------------------


def _number(value: Any) -> float | int | None:
    """Une coordonnée : un nombre fini (un booléen n'en est pas un) ; entier s'il l'est."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value):
        return None
    return int(value) if float(value).is_integer() else float(value)


def position_of(value: Any) -> dict[str, float | int] | None:
    """`{x, y}` lu dans une entrée d'annexe ou de mise en page, None si ce n'en est pas un."""
    if not isinstance(value, Mapping):
        return None
    x, y = _number(value.get("x")), _number(value.get("y"))
    return {"x": x, "y": y} if x is not None and y is not None else None


def layout_extend(positions: Mapping[str, Any], ids: Mapping[str, str]) -> dict[str, Any]:
    """L'annexe à donner au composant (`setSource({ mermaid, extend })`) : la position de
    chaque boîte connue (`ids` : nom chez Ossie → identifiant Mermaid). Une position dont la
    boîte n'existe plus n'y est pas : le composant ne signale donc aucun orphelin, et la
    boîte sans position est placée automatiquement (contrat, `annexe.positions`)."""
    items: dict[str, Any] = {}
    for name, box_id in ids.items():
        position = position_of(positions.get(name))
        if position is not None:
            items[box_id] = {"position": position}
    return {"version": EXTEND_VERSION, "items": items}


def layout_positions(extend: Any, ids: Mapping[str, str]) -> dict[str, dict[str, float | int]]:
    """Les positions à ranger chez Ossie, par nom, lues dans l'annexe rendue par le
    composant (`urban-class-change`, `getSource()`). Seules les positions des boîtes connues
    sont gardées : le diagramme ne possède en propre que sa mise en page — tout le reste de
    l'annexe (description, référence, entrée d'une boîte disparue) est ignoré."""
    items = extend.get("items") if isinstance(extend, Mapping) else None
    if not isinstance(items, Mapping):
        return {}
    out: dict[str, dict[str, float | int]] = {}
    for name, box_id in ids.items():
        entry = items.get(box_id)
        position = position_of(entry.get("position")) if isinstance(entry, Mapping) else None
        if position is not None:
            out[name] = position
    return out
