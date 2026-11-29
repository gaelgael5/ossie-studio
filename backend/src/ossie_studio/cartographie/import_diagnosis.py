"""Diagnostic d'ensemble d'un import de relations (ticket 94ad0499).

Gael (29/11) : « quand c'est un problème de relation avec un autre référentiel
c'est compliqué de trouver le problème ». Quand la plupart des lignes échouent
parce que leurs extrémités (source ou cible) sont introuvables, la cause est le
plus souvent unique : un préfixe en trop ou en moins, la casse, un mauvais type,
des objets pas encore importés. On met côte à côte :

- quelques clés produites par le template (les plus fréquentes du groupe) ;
- des clés existantes, par type (ceux qui portent des clés proches d'abord) ;
- les rapprochements trouvés pour chaque valeur introuvable ;
- un constat quand le même écart revient (« préfixe APP- en plus »).

Borné : au plus VALUES_MAX valeurs comparées à chaque objet de l'espace, une fois.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Any

from ossie_studio.cartographie.model import split_ref
from ossie_studio.cartographie.space import Cartographie

# Champs d'une relation dont un groupe d'erreurs peut relever.
ENDS = ("$.source", "$.cible")
VALUES_MAX = 20
NEAR_MAX = 10
TYPES_MAX = 4
KEYS_PER_TYPE = 5
PRODUCED_MAX = 8


def _fold(text: str) -> str:
    """Clé comparable : majuscules sans accents, tout le reste en tirets simples."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Z0-9]+", "-", plain.upper()).strip("-")


def _match(
    value: str,
    keys: dict[str, list[str]],
    folded: dict[str, list[str]],
    names: dict[str, list[str]],
) -> dict[str, Any] | None:
    """Le rapprochement le plus parlant pour une valeur introuvable, ou None.
    `keys` : clé → identifiants `type/CLÉ` ; `folded` : clé repliée → identifiants ;
    `names` : nom replié → identifiants."""
    type_slug, key = split_ref(value)
    if type_slug is not None and key in keys:
        return {"value": value, "match": keys[key][0], "how": "other_type"}
    if type_slug is None and key in keys:
        # Une clé seule présente dans plusieurs types : ambiguë, à préfixer.
        return {"value": value, "match": keys[key][0], "how": "ambiguous"}
    norm = _fold(key)
    if norm and norm in folded and norm != key:
        return {"value": value, "match": folded[norm][0], "how": "case"}
    if not norm:
        return None
    for existing, refs in folded.items():
        if existing.endswith(f"-{norm}"):
            return {
                "value": value,
                "match": refs[0],
                "how": "prefix",
                "part": existing[: -len(norm)],
            }
        if existing.startswith(f"{norm}-"):
            return {
                "value": value,
                "match": refs[0],
                "how": "suffix",
                "part": existing[len(norm) :],
            }
        if norm.endswith(f"-{existing}"):
            return {
                "value": value,
                "match": refs[0],
                "how": "extra_prefix",
                "part": norm[: -len(existing)],
            }
    if norm in names:
        return {"value": value, "match": names[norm][0], "how": "name"}
    return None


def _common(near: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Le même écart pour la plupart des rapprochements (au moins deux)."""
    if len(near) < 2:
        return None
    kinds = Counter(
        (
            n["how"],
            n.get("part"),
            n["match"].split("/")[0] if n["how"] in ("other_type", "ambiguous") else None,
        )
        for n in near
    )
    (how, part, type_slug), count = kinds.most_common(1)[0]
    if count * 2 <= len(near) or count < 2:
        return None
    out: dict[str, Any] = {"how": how, "count": count, "of": len(near)}
    if part:
        out["part"] = part
    if type_slug:
        out["type"] = type_slug
    return out


def diagnose_endpoints(
    space: Cartographie, groups: Sequence[dict[str, Any]], lines: int
) -> dict[str, Any] | None:
    """Le diagnostic du plus grand groupe d'extrémités introuvables couvrant au
    moins la moitié des lignes ; None sinon (les groupes suffisent)."""
    group = next(
        (
            g
            for g in groups
            if g.get("field") in ENDS and g.get("values") and g["lines"] * 2 >= max(lines, 1)
        ),
        None,
    )
    if group is None:
        return None
    values = [str(v["value"]) for v in group["values"]][:VALUES_MAX]
    missing = [v for v in values if space.resolve(v) is None]
    if not missing:
        return None
    keys: dict[str, list[str]] = {}
    folded: dict[str, list[str]] = {}
    names: dict[str, list[str]] = {}
    by_type: dict[str, list[str]] = {}
    for ref, (_path, obj) in sorted(space.objects.items()):
        if obj.is_relation:
            continue
        keys.setdefault(obj.key, []).append(ref)
        folded.setdefault(_fold(obj.key), []).append(ref)
        if obj.name:
            names.setdefault(_fold(obj.name), []).append(ref)
        by_type.setdefault(obj.type, []).append(obj.key)
    near = [m for v in missing if (m := _match(v, keys, folded, names)) is not None][:NEAR_MAX]
    hits = Counter(n["match"].split("/")[0] for n in near)
    ordered = sorted(by_type, key=lambda t: (-hits.get(t, 0), -len(by_type[t]), t))[:TYPES_MAX]
    return {
        "field": str(group["field"]).removeprefix("$."),
        "lines": group["lines"],
        "produced": values[:PRODUCED_MAX],
        "existing": [
            {
                "type": slug,
                "title": space.types[slug].title if slug in space.types else slug,
                "count": len(by_type[slug]),
                "keys": by_type[slug][:KEYS_PER_TYPE],
            }
            for slug in ordered
        ],
        "near": near,
        "common": _common(near),
    }
