"""Historique des valeurs d'un objet de cartographie (epic « Property grid - Historique
des valeurs (Git) », ticket 173425d1).

Gael (01/12/2026) : l'historique de chaque valeur existe déjà dans Git, il s'agit de le
montrer. La source est l'historique du fichier de l'objet sur la branche de l'espace
(renommages suivis : un changement de clé renomme le fichier), comparé version par
version pour savoir quelle propriété a changé. Une modification enregistrée dans le
brouillon et pas encore publiée apparaît en tête, marquée « non commitée ».

Une entrée par commit, du plus récent au plus ancien :

    {commit, date, auteur, message, changements: [{chemin, avant, apres}]}

- `chemin` : la propriété, imbrications comprises (`contact.equipe`) ; le nom et la
  clé, le nom et la documentation de l'objet sous `cle`, `nom` et `documentation`.
  Une liste est une valeur.
- ajout : pas d'`avant` ; retrait : pas d'`apres`. Une valeur vide vaut absente.
- un commit qui ne change aucune valeur (mise en forme du fichier) est omis ;
- une version illisible donne une entrée `illisible: true`, sans changements, et la
  suivante se compare à la dernière version lisible.

Les propriétés renommées dans le type apparaissent sous leur ancien nom pour les
commits anciens (pas de reconstitution des renommages). Une version lue est gardée en
mémoire par (commit, fichier) : un commit ne change jamais.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import is_empty, parse_object
from ossie_studio.spaces.workdir import FileVersion

PAGE_SIZE = 50
_CACHE_SIZE = 20_000


class _Illegible:
    pass


ILLEGIBLE = _Illegible()
Values = dict[str, Any]
Loader = Callable[[list[tuple[str, str]]], Awaitable[Mapping[tuple[str, str], str | None]]]

_cache: OrderedDict[tuple[str, str], Values | _Illegible] = OrderedDict()


def values_of(text: str | None) -> Values | _Illegible:
    """Ce qu'on compare d'une version : la clé, le nom, la documentation, les
    propriétés."""
    if text is None:
        return {}
    try:
        obj = parse_object(text)
    except CartographieError:
        return ILLEGIBLE
    out: Values = {"cle": obj.key, "nom": obj.name, "documentation": obj.documentation}
    out.update(obj.properties)
    return out


def _flat(values: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in values.items():
        path = f"{prefix}{key}"
        if isinstance(value, Mapping) and value:
            out.update(_flat(value, f"{path}."))
        elif not is_empty(value):
            out[path] = value
    return out


def changes_between(before: Values | None, after: Values) -> list[dict[str, Any]]:
    """Les changements de valeur d'une version à la suivante, par chemin."""
    old, new = _flat(before or {}), _flat(after)
    out: list[dict[str, Any]] = []
    for path in sorted(set(old) | set(new)):
        if old.get(path) == new.get(path):
            continue
        change: dict[str, Any] = {"chemin": path}
        if path in old:
            change["avant"] = old[path]
        if path in new:
            change["apres"] = new[path]
        out.append(change)
    return out


def touches(path: str, prop: str) -> bool:
    """Le changement de `path` concerne-t-il la propriété `prop` (elle, ou dedans, ou
    l'objet qui la contient) ?"""
    return path == prop or path.startswith(f"{prop}.") or prop.startswith(f"{path}.")


def _remember(key: tuple[str, str], value: Values | _Illegible) -> None:
    _cache[key] = value
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)


async def _versions_values(versions: list[FileVersion], load: Loader) -> list[Values | _Illegible]:
    """Les valeurs de chaque version, lues en un seul appel pour celles pas encore
    gardées."""
    keys = [(v.sha, v.path) for v in versions]
    missing = [k for v, k in zip(versions, keys, strict=True) if k not in _cache and not v.deleted]
    texts = await load(missing) if missing else {}
    out: list[Values | _Illegible] = []
    for version, key in zip(versions, keys, strict=True):
        if version.deleted:
            out.append({})
            continue
        if key not in _cache:
            _remember(key, values_of(texts.get(key)))
        out.append(_cache[key])
    return out


def _filtered(changes: list[dict[str, Any]], prop: str | None) -> list[dict[str, Any]]:
    return changes if prop is None else [c for c in changes if touches(c["chemin"], prop)]


async def _older_readable(versions: list[FileVersion], start: int, load: Loader) -> Values | None:
    """La première version lisible à partir du rang `start` (vers le passé)."""
    for version in versions[start:]:
        value = (await _versions_values([version], load))[0]
        if not isinstance(value, _Illegible):
            return value
    return None


async def history_page(
    versions: list[FileVersion],
    load: Loader,
    cursor: int = 0,
    prop: str | None = None,
    size: int = PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int | None]:
    """Une page d'entrées (au plus `size`) à partir de la version de rang `cursor`, et
    le curseur de la suite (None : fin). Avec `prop`, seuls les commits qui la touchent,
    et seuls ses changements."""
    entries: list[dict[str, Any]] = []
    index = cursor
    while index < len(versions) and len(entries) < size:
        end = min(len(versions), index + size)
        values = await _versions_values(versions[index:end], load)
        # La dernière version du lot se compare à la première lisible qui le suit.
        tail = await _older_readable(versions, end, load)
        for offset, current in enumerate(values):
            if len(entries) >= size:
                break
            version = versions[index]
            index += 1
            entry: dict[str, Any] = {
                "commit": version.sha,
                "date": version.date,
                "auteur": version.author,
                "message": version.message,
            }
            if isinstance(current, _Illegible):
                if prop is None:
                    entries.append({**entry, "illisible": True, "changements": []})
                continue
            before = next((v for v in values[offset + 1 :] if not isinstance(v, _Illegible)), tail)
            changes = _filtered(changes_between(before, current), prop)
            if changes:
                entries.append({**entry, "changements": changes})
    return entries, (index if index < len(versions) else None)


async def uncommitted_entry(
    current_text: str | None,
    versions: list[FileVersion],
    load: Loader,
    prop: str | None = None,
) -> dict[str, Any] | None:
    """L'entrée « non commitée » : le fichier de l'objet dans la vue de la personne
    (brouillon compris) diffère de sa dernière version publiée ; None sinon."""
    current = values_of(current_text)
    if isinstance(current, _Illegible) or current_text is None:
        return None
    published = await _older_readable(versions, 0, load)
    changes = _filtered(changes_between(published, current), prop)
    return {"non_commitee": True, "changements": changes} if changes else None
