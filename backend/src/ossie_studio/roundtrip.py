"""Écriture YAML et JSON en aller-retour (enabler 14bb8eb8).

Le travail d'un espace vit dans Git et se relit par `git diff`. Réécrire un
fichier entier depuis des données Python (PyYAML, `json.dumps`) perd ses
commentaires, change l'ordre des clés, les guillemets, l'indentation : le diff ne
montre plus ce qui a changé sur le fond. Ici, la nouvelle valeur est appliquée
**sur le texte existant** : seules les lignes dont le contenu change bougent.

Règles (plan validé par Gael le 28/11/2026) :
- dictionnaire : valeur modifiée remplacée sur place, clé retirée supprimée ; une
  clé ajoutée va à sa place alphabétique si le dictionnaire existant est trié (les
  fichiers écrits par `dump_schema` le sont), sinon à la fin ;
- liste : les éléments existants gardent leur ordre ; les objets sont rapprochés
  par identifiant (`identity`), les scalaires par valeur, sinon par position ; un
  élément ajouté se place après son prédécesseur dans la nouvelle valeur
  (Gael, `valeurs.json` : « l'ordre existant est gardé, une nouvelle valeur à sa
  place dans l'ordre des clés ») ;
- scalaire inchangé : nœud d'origine gardé (guillemets, style) ; scalaire modifié :
  même style de guillemets ; aucun repli de ligne ;
- aucun changement : le texte d'origine, à l'octet près ;
- indentation, saut de ligne final, CRLF : ceux du fichier.

Repli sur le rendu neuf (`fresh`) quand le texte existant ne se relit pas, compte
plusieurs documents YAML, ou quand le texte écrit, relu par l'application, ne vaut
pas la valeur demandée (ancre, alias, clé de fusion) : jamais d'exception à
l'écriture pour une question de forme.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable, Hashable, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml as yaml_lib
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import ScalarNode
from ruamel.yaml.resolver import VersionedResolver
from ruamel.yaml.scalarstring import (
    DoubleQuotedScalarString,
    FoldedScalarString,
    LiteralScalarString,
    SingleQuotedScalarString,
)
from ruamel.yaml.util import load_yaml_guess_indent

from ossie_studio.tree_guard import check_write_target

# Identité d'un élément de liste : une valeur comparable, ou None (pas d'identité).
Identity = Callable[[Any], Hashable | None]

_ID_KEYS = ("name", "key", "cle", "id", "slug", "path")
_QUOTED = (
    DoubleQuotedScalarString,
    SingleQuotedScalarString,
    LiteralScalarString,
    FoldedScalarString,
)


def plain(value: Any) -> Any:
    """Valeur Python ordinaire (dict, list, scalaires) d'un nœud ruamel."""
    if isinstance(value, dict):
        return {
            str(k) if not isinstance(k, (int, float, bool)) else k: plain(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    return value


def _same(a: Any, b: Any) -> bool:
    """Égalité de contenu : `True` n'est pas `1`, mais `400` et `400.0` sont le même
    nombre (l'application écrit volontairement `40.0` sous la forme `40`)."""
    return equal_values(plain(a), plain(b))


def equal_values(a: Any, b: Any) -> bool:
    """Égalité de contenu de valeurs ordinaires (voir `_same`) ; publique pour la
    fusion à trois des brouillons (ticket 9790826a)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal_values(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal_values(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and a == b


def default_identity(*lists: Sequence[Any]) -> Identity:
    """Identifiant commun aux objets des listes (`name`, `key`, `cle`…), présent
    partout et unique **dans chaque liste** ; sinon la valeur pour des scalaires
    uniques ; sinon rien (rapprochement par position)."""

    def unique(values: list[Any]) -> bool:
        return len(set(map(repr, values))) == len(values)

    items = [i for lst in lists for i in lst]
    if items and all(isinstance(i, dict) for i in items):
        for key in _ID_KEYS:
            if all(isinstance(i.get(key), (str, int)) for i in items) and all(
                unique([i.get(key) for i in lst]) for lst in lists
            ):
                return _by_key(key)
        return lambda _item: None
    if items and all(isinstance(i, (str, int, float, bool)) for i in items):
        if all(unique([plain(i) for i in lst]) for lst in lists):
            return lambda item: repr(plain(item))
    return lambda _item: None


def _by_key(key: str) -> Identity:
    def identity(item: Any) -> Hashable | None:
        value = item.get(key) if isinstance(item, dict) else None
        return value if isinstance(value, (str, int)) else None

    return identity


def _is_sorted(keys: list[Any]) -> bool:
    texts = [str(k) for k in keys]
    return len(texts) >= 2 and texts == sorted(texts)


# --- Fusion d'une nouvelle valeur dans un nœud existant ----------------------------


def _merge_map(
    old: dict[Any, Any],
    new: dict[Any, Any],
    insert: Callable[..., None],
    identity: Identity | None,
    keep_order: bool,
) -> None:
    for key in [k for k in old if k not in new]:
        del old[key]
    sorted_before = _is_sorted(list(old))
    for key, value in new.items():
        if key in old:
            old[key] = merge(old[key], value, identity, keep_order)
            continue
        if sorted_before:
            position = sum(1 for k in old if str(k) < str(key))
            insert(old, position, key, value)
        else:
            old[key] = value


def _insert_ruamel(target: Any, position: int, key: Any, value: Any) -> None:
    target.insert(position, key, value)


def _insert_plain(target: dict[Any, Any], position: int, key: Any, value: Any) -> None:
    items = list(target.items())
    items.insert(position, (key, value))
    target.clear()
    target.update(items)


def _merge_list(
    old: list[Any], new: list[Any], identity: Identity | None, keep_order: bool
) -> list[Any]:
    """Nouvelle liste, éléments rapprochés réutilisés (leur mise en forme reste).
    Ordre : celui de `new` (un réordonnancement voulu est respecté) ; avec
    `keep_order`, celui du fichier, un ajout se plaçant après son prédécesseur
    dans `new` (`valeurs.json`, décision de Gael du 28/11)."""
    ident = identity or default_identity(old, new)
    old_ids = [ident(i) for i in old]
    new_ids = [ident(i) for i in new]
    if any(i is None for i in old_ids + new_ids) or len(set(new_ids)) != len(new_ids):
        # Sans identité : par position.
        out = [merge(o, n, identity, keep_order) for o, n in zip(old, new, strict=False)]
        return out + list(new[len(old) :])
    if not keep_order:
        by_old = dict(zip(old_ids, old, strict=True))
        return [merge(by_old[i], n, identity, keep_order) if i in by_old else n
                for i, n in zip(new_ids, new, strict=True)]  # fmt: skip
    by_id = dict(zip(new_ids, new, strict=True))
    result: list[tuple[Hashable, Any]] = [
        (i, merge(o, by_id[i], identity, keep_order))
        for i, o in zip(old_ids, old, strict=True)
        if i in by_id
    ]
    placed = {i for i, _ in result}
    for index, (i, value) in enumerate(zip(new_ids, new, strict=True)):
        if i in placed:
            continue
        previous = next((p for p in reversed(new_ids[:index]) if p in placed), None)
        at = (
            0
            if previous is None
            else next(k for k, (pid, _) in enumerate(result) if pid == previous) + 1
        )
        result.insert(at, (i, value))
        placed.add(i)
    return [v for _, v in result]


def _restyle(old: Any, new: str) -> Any:
    for style in _QUOTED:
        if isinstance(old, style):
            return style(new)
    return new


def normalize(value: Any) -> Any:
    """Valeur écrivable par ruamel : dictionnaires et listes ordinaires. Les
    documents de l'application portent parfois des n-uplets ou des sous-classes de
    dict, que ruamel refuse (`RepresenterError`)."""
    if isinstance(value, (CommentedMap, CommentedSeq)):
        return value
    if isinstance(value, Mapping):
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize(v) for v in value]
    return value


def merge(old: Any, new: Any, identity: Identity | None = None, keep_order: bool = False) -> Any:
    """`new` appliqué sur `old` en gardant ce qui ne change pas (nœuds, styles)."""
    new = normalize(new)
    if _same(old, new):
        return old
    if isinstance(old, dict) and isinstance(new, dict):
        insert = _insert_ruamel if isinstance(old, CommentedMap) else _insert_plain
        _merge_map(old, new, insert, identity, keep_order)
        return old
    if isinstance(old, list) and isinstance(new, list):
        merged = _merge_list(old, new, identity, keep_order)
        if isinstance(old, CommentedSeq):
            # Remplacement élément par élément : les commentaires rattachés aux
            # positions restent tant que la liste ne se réordonne pas.
            del old[len(merged) :]
            for index, value in enumerate(merged):
                if index < len(old):
                    if old[index] is not value:
                        old[index] = value
                else:
                    old.append(value)
            return old
        return merged
    if isinstance(old, str) and isinstance(new, str):
        return _restyle(old, new)
    return new


# --- YAML ---------------------------------------------------------------------------


def _line_end(text: str) -> str:
    """Fin de ligne du fichier : celle de la majorité de ses lignes (ticket C16). Un
    fichier qui mélange CRLF et LF est réécrit avec la plus fréquente ; à égalité, LF.
    Garder chaque ligne avec la sienne supposerait de suivre les lignes déplacées
    par l'écriture : la majorité garde intactes le plus de lignes possible."""
    crlf = text.count("\r\n")
    return "\r\n" if crlf > text.count("\n") - crlf else "\n"


def _finish(text: str, like: str) -> str:
    """Fin de ligne et saut de ligne final du fichier d'origine."""
    eol = _line_end(like)
    text = text.replace("\r\n", "\n")
    if eol != "\n":
        text = text.replace("\n", eol)
    if not like.endswith(("\n", "\r")):
        text = text.rstrip("\r\n")
    return text


# Élément de liste vide sur sa ligne (`- `, `- - `) : la forme qu'écrit ruamel pour
# `null`. Sa devinette d'indentation lit un caractère après le tiret et lève IndexError
# (ticket ab5e8cf9) ; elle devine donc sur une copie où la valeur est écrite `~` (fin
# de ligne CRLF comprise : `$` ne passe pas devant `\r`). La copie ne sert qu'à
# deviner : le texte relu et réécrit reste celui du fichier, et un fichier déjà écrit
# ainsi redevient modifiable. Écrire `null` à la place aurait
# réécrit toutes les valeurs vides d'un document, même celles que personne n'a touchées.
_EMPTY_ITEM = re.compile(r"^( *-(?: +-)*) *(\r?)$", flags=re.MULTILINE)

# Ce que ruamel lève sur un texte qu'il ne sait pas lire. Pas seulement `YAMLError` :
# son constructeur prend `-_` ou `._` pour un nombre (YAML 1.2) puis échoue à le
# convertir, avec `IndexError` ou `ValueError` (ticket D18, après ab5e8cf9). Le
# fichier est alors rendu à neuf : jamais d'exception à l'écriture pour une question
# de forme.
_RUAMEL_FAILURES = (YAMLError, ValueError, LookupError, TypeError, AttributeError)


def update_yaml(
    old_text: str,
    new: Any,
    fresh: Callable[[Any], str],
    identity: Identity | None = None,
    keep_order: bool = False,
) -> str:
    """Texte YAML de `new`, écrit sur `old_text` (voir l'en-tête du module)."""
    frame = _document_frame(old_text)
    if frame is None:
        return fresh(new)  # plusieurs documents, ou texte illisible : rendu neuf
    head, body, tail = frame
    if head or tail:
        # Les marqueurs `---` et `...` et ce qui les entoure (commentaires d'en-tête)
        # sont gardés tels quels : ruamel ne les réécrit pas (ticket C16).
        text = _update_body(body, new, fresh, identity, keep_order)
        if text is None:
            return fresh(new)
        out = head + text + tail
        return old_text if text == body else out
    text = _update_body(old_text, new, fresh, identity, keep_order)
    return fresh(new) if text is None else text


# Une ligne `---` seule (un commentaire peut la suivre), et ce qui peut la précéder
# sans changer la lecture du document : lignes vides et commentaires.
_START_LINE = re.compile(r"---[ \t]*(#[^\r\n]*)?(\r?\n|$)")
_BLANK_OR_COMMENT = re.compile(r"(?:[ \t]*(?:#[^\r\n]*)?\r?\n)*")


def _document_frame(text: str) -> tuple[str, str, str] | None:
    """`(en-tête, corps, fin)` d'un texte YAML d'un seul document, ou `None` si le
    texte compte plusieurs documents ou ne se lit pas. L'en-tête va jusqu'à la ligne
    `---` comprise quand elle est seule sur sa ligne et précédée seulement de
    commentaires ; la fin part de la ligne `...`. Sinon les deux sont vides et le
    corps est le texte entier. Ticket C16 : le nombre de documents est celui que lit
    l'analyseur, pas celui des `---` du texte (un commentaire avant `---` faisait
    prendre un seul document pour plusieurs)."""
    starts = []
    end = None
    try:
        for event in _yaml().parse(text):
            name = type(event).__name__
            if name == "DocumentStartEvent":
                starts.append(event)
            elif name == "DocumentEndEvent" and getattr(event, "explicit", False):
                end = event
    except YAMLError:
        return None
    if len(starts) > 1:
        return None
    head_end = 0
    if starts and getattr(starts[0], "explicit", False):
        index = starts[0].start_mark.index
        line = _START_LINE.match(text, index)
        prefix = _BLANK_OR_COMMENT.fullmatch(text, 0, index)
        if line is not None and prefix is not None:
            head_end = line.end()
    tail_start = len(text)
    if end is not None and end.start_mark.index >= head_end:
        tail_start = end.start_mark.index
    return text[:head_end], text[head_end:tail_start], text[tail_start:]


def _update_body(
    old_text: str,
    new: Any,
    fresh: Callable[[Any], str],
    identity: Identity | None,
    keep_order: bool,
) -> str | None:
    """`update_yaml` sur un texte d'un seul document sans marqueur ; `None` quand le
    rendu neuf s'impose."""
    yaml = _yaml()
    try:
        # Indentation devinée sur le texte ; la lecture elle-même garde les
        # guillemets (`preserve_quotes`), que `load_yaml_guess_indent` perd.
        _guess, indent, offset = load_yaml_guess_indent(_EMPTY_ITEM.sub(r"\1 ~\2", old_text))
        data = yaml.load(old_text)
    except _RUAMEL_FAILURES:
        return None
    if data is None or not isinstance(data, (CommentedMap, CommentedSeq)):
        return None
    seen = _read_by_application(old_text)
    if _same(data, new) and (seen is _UNREADABLE or equal_values(seen, plain(normalize(new)))):
        return old_text
    if seen is not _UNREADABLE:
        data = _as_application_reads(yaml, data, seen)
    data = merge(data, _styled(yaml, new, fresh), identity, keep_order)
    sequence = indent or 2
    yaml.indent(mapping=_mapping_indent(old_text, sequence), sequence=sequence, offset=offset or 0)
    out = io.StringIO()
    yaml.dump(data, out)
    text = _finish(out.getvalue(), old_text)
    if not _reads_as(text, new, readable_before=seen is not _UNREADABLE, keep_order=keep_order):
        return None
    return text


_FAST_LOADER: Any = getattr(yaml_lib, "CSafeLoader", yaml_lib.SafeLoader)


def _reads_as(text: str, new: Any, readable_before: bool, keep_order: bool) -> bool:
    """Le texte écrit, relu comme le relit l'application (`yaml.safe_load`), vaut-il la
    valeur demandée ? Ticket C5 : ruamel lit une ancre et ses alias (`&b`, `*b`,
    `<<: *b`) comme un seul nœud ; la fusion sur place modifiait alors aussi la valeur
    que personne n'avait touchée, ou perdait la saisie. Plutôt que de suivre chaque
    forme qui partage un nœud, le résultat est vérifié : s'il ne vaut pas la valeur
    demandée, le fichier est rendu à neuf (sa mise en forme se perd, sa valeur est
    juste). Un ancien texte que PyYAML ne lisait déjà pas (balise propre à ruamel) ne
    se vérifie pas : on garde l'écriture en aller-retour, comme avant. Avec
    `keep_order`, l'ordre des listes est voulu celui du fichier : il ne compte pas."""
    try:
        # Analyseur en C quand il est là (comme la validation du brouillon) : mêmes
        # résolveur et constructeur que `yaml.safe_load`, relecture plusieurs fois plus
        # rapide sur un gros fichier.
        read = yaml_lib.load(text, Loader=_FAST_LOADER)  # noqa: S506 — chargeur sûr (Safe)
    except yaml_lib.YAMLError:
        return not readable_before
    wanted = plain(normalize(new))
    if keep_order:
        return _canonical(read) == _canonical(wanted)
    return equal_values(read, wanted)


def _canonical(value: Any) -> str:
    """Forme comparable d'une valeur ordinaire où l'ordre des listes ne compte pas, avec
    l'égalité d'`equal_values` (`True` n'est pas `1`, `40.0` vaut `40`)."""
    if isinstance(value, dict):
        items = sorted(f"{_canonical(k)}:{_canonical(v)}" for k, v in value.items())
        return "{" + ",".join(items) + "}"
    if isinstance(value, list):
        return "[" + ",".join(sorted(_canonical(v) for v in value)) + "]"
    if isinstance(value, bool):
        return f"b{value}"
    if isinstance(value, float) and value.is_integer():
        return f"n{int(value)}"
    if isinstance(value, (int, float)):
        return f"n{value!r}"
    return f"{type(value).__name__}{value!r}"


_UNREADABLE: Any = object()
# Scalaires sur lesquels YAML 1.1 et YAML 1.2 peuvent se contredire ; une date reste
# comparée telle que ruamel la lit (les deux lectures s'accordent sur les dates).
_SCALARS = (str, int, float, bool, type(None))


def _read_by_application(text: str) -> Any:
    """L'ancien texte tel que l'application le relit (`yaml.safe_load`, YAML 1.1), ou
    `_UNREADABLE` si PyYAML ne le lit pas (balise propre à ruamel…)."""
    try:
        return yaml_lib.safe_load(text)
    except yaml_lib.YAMLError:
        return _UNREADABLE


def _as_application_reads(yaml: YAML, node: Any, seen: Any) -> Any:
    """`node`, lu par ruamel (YAML 1.2), où chaque scalaire que l'application lit
    autrement (`08` : 8 pour ruamel, le texte « 08 » pour PyYAML ; `010` : 10 et 8 ;
    `12:30` : un texte et 750) prend la valeur que lit l'application (ticket
    89f17422). Sans cela, un nombre égal pour ruamel (8 qui remplace « 08 ») gardait
    le nœud d'origine, que l'application relisait toujours comme un texte. Le
    scalaire remplacé n'est gardé que si la nouvelle valeur est celle-là, écrit alors
    sous une forme que les deux lectures lisent pareil (le contrat de e7237858).

    Les deux lectures rangent les clés d'un dictionnaire dans l'ordre du texte : elles
    se rapprochent par position, même lues autrement (`08:`), sauf avec une clé de
    fusion `<<` (ruamel la range après les autres). Une structure rangée autrement
    (nombre d'éléments différent, clé de fusion) est laissée telle quelle ; les clés
    elles-mêmes ne sont pas touchées (voir `_restyled`)."""
    if isinstance(node, CommentedMap):
        if not isinstance(seen, dict) or len(seen) != len(node) or getattr(node, "merge", None):
            return node
        pairs = list(zip(list(node.items()), seen.items(), strict=True))
        for (key, value), (_, seen_value) in pairs:
            read = _as_application_reads(yaml, value, seen_value)
            if read is not value:
                node[key] = read
        return node
    if isinstance(node, CommentedSeq):
        if not isinstance(seen, list) or len(seen) != len(node):
            return node
        for index, (value, seen_value) in enumerate(zip(list(node), seen, strict=True)):
            read = _as_application_reads(yaml, value, seen_value)
            if read is not value:
                node[index] = read
        return node
    value = plain(node)
    if not isinstance(value, _SCALARS) or not isinstance(seen, _SCALARS):
        return node
    return node if equal_values(value, seen) else _guarded(yaml, seen)


def _styled(yaml: YAML, new: Any, fresh: Callable[[Any], str]) -> Any:
    """`new` relu depuis son rendu neuf : une partie ajoutée ou modifiée prend le
    style que l'application lui donne d'ordinaire (une liste de points sur une
    ligne dans un graphique…) ; ce qui ne change pas garde celui du fichier."""
    try:
        styled = yaml.load(fresh(new))
    except _RUAMEL_FAILURES:
        return _guarded(yaml, new)
    if _same(styled, new):
        return styled
    # Le rendu neuf est écrit par PyYAML (YAML 1.1) et relu ici par ruamel (YAML 1.2) :
    # un texte comme `08000` ou `1e3` en revient nombre. Rendre alors `new` brut pour
    # tout le document (ce qui se faisait) laissait ruamel écrire `NO` ou `12:30` sans
    # guillemets, que l'application relit en booléen ou en nombre. Valeur par valeur,
    # et quelle que soit la cause de l'écart (ticket e7237858).
    return _restyled(yaml, styled, normalize(new))


_ABSENT = object()


def _restyled(yaml: YAML, styled: Any, new: Any) -> Any:
    """`new`, chaque partie reprise de `styled` là où elle y a la même valeur : un
    document à déclencheur s'écrit comme le même document sans lui."""
    if isinstance(styled, CommentedMap) and isinstance(new, dict):
        wanted = {_typed_key(key): key for key in new}
        for key in list(styled):
            match = wanted.pop(_typed_key(key), _ABSENT)
            if match is _ABSENT:
                del styled[key]
            else:
                styled[key] = _restyled(yaml, styled[key], new[match])
        # Clé relue autrement (`08` devenue 8) : rien ne dit quelle partie de `styled`
        # est la sienne. Elle va à la fin, sans le style du rendu neuf — la valeur
        # juste avant la forme.
        for key in wanted.values():
            styled[_guarded(yaml, key)] = _guarded(yaml, new[key])
        return styled
    if isinstance(styled, CommentedSeq) and isinstance(new, list) and len(styled) == len(new):
        for index, item in enumerate(new):
            styled[index] = _restyled(yaml, styled[index], item)
        return styled
    return styled if _same(styled, new) else _guarded(yaml, new)


def _typed_key(key: Any) -> tuple[type, Any]:
    """`"8"`, `8` et `True` sont trois clés (pour un dictionnaire, `1 == True`)."""
    value = plain(key)
    return type(value), value


# Le résolveur de PyYAML : ce que `yaml.safe_load`, la lecture de l'application, fait
# d'un texte écrit sans guillemets. C'est lui qui dit si une valeur a besoin d'être
# protégée, pas une liste de mots : la liste ne serait jamais complète (e7237858).
_PYYAML = yaml_lib.resolver.Resolver()
_STR_TAG = "tag:yaml.org,2002:str"
_FLOAT_TAG = "tag:yaml.org,2002:float"


def _pyyaml_tag(text: str) -> str:
    tag = _PYYAML.resolve(yaml_lib.ScalarNode, text, (True, False))  # type: ignore[no-untyped-call]
    return str(tag)


# Le résolveur de ruamel (YAML 1.2), l'autre lecteur des fichiers : `-_` y est un
# entier, que PyYAML lit comme un texte (ticket D18).
_RUAMEL = VersionedResolver(version=(1, 2))


def _ruamel_tag(text: str) -> str:
    return str(_RUAMEL.resolve(ScalarNode, text, (True, False)))


# Les sauts de ligne de YAML 1.1 hors `\n` et `\r` (que les deux écrivains savent
# protéger) : NEL, séparateurs de ligne et de paragraphe. Hors guillemets doubles,
# PyYAML relit NEL comme un saut de ligne, qui devient une espace (ticket D18) ; entre
# guillemets doubles, ils sont écrits échappés (`\N`, `\L`, `\P`). C'est la
# définition d'un saut de ligne de la spécification, pas une liste de textes.
_YAML_BREAKS = frozenset("\x85\u2028\u2029")


def _has_yaml_break(text: str) -> bool:
    return not _YAML_BREAKS.isdisjoint(text)


def _needs_quotes(text: str) -> bool:
    """Un texte écrit sans guillemets serait-il relu autrement que comme ce texte par
    l'un des deux lecteurs (PyYAML en YAML 1.1, ruamel en YAML 1.2) ?"""
    return _pyyaml_tag(text) != _STR_TAG or _ruamel_tag(text) != _STR_TAG


def _guarded(yaml: YAML, value: Any) -> Any:
    """`value` donnée telle quelle à ruamel, sous une forme que PyYAML relit avec la
    même valeur et le même type. ruamel écrit pour YAML 1.2 ; il ne protège que ce
    que YAML 1.2 lirait autrement."""
    if isinstance(value, (CommentedMap, CommentedSeq)):
        return value
    if isinstance(value, Mapping):
        return {_guarded(yaml, k): _guarded(yaml, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_guarded(yaml, v) for v in value]
    if isinstance(value, str) and _has_yaml_break(value):
        # Même déjà entre guillemets simples : seuls les doubles l'échappent.
        return DoubleQuotedScalarString(value)
    if isinstance(value, str) and not isinstance(value, _QUOTED):
        # `NO`, `on`, `12:30` : des textes pour ruamel, qui les écrirait nus.
        return value if _pyyaml_tag(value) == _STR_TAG else SingleQuotedScalarString(value)
    if isinstance(value, float) and _pyyaml_tag(repr(value)) != _FLOAT_TAG:
        # `1e+16` : ruamel écrit le `repr`, où YAML 1.1 veut un point — PyYAML le
        # relirait comme un texte. La forme de PyYAML (`1.0e+16`), relue par ruamel,
        # se réécrit telle quelle.
        try:
            reread = yaml.load(dump_yaml(value))
        except _RUAMEL_FAILURES:
            return value
        return reread if _same(reread, value) else value
    return value


def _yaml() -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 1_000_000  # pas de repli des textes longs
    yaml.default_flow_style = False
    yaml.allow_unicode = True
    return yaml


def _mapping_indent(text: str, default: int) -> int:
    """Indentation des dictionnaires imbriqués : la première ligne indentée qui
    suit une clé seule (`clé:`)."""
    lines = text.splitlines()
    for prev, line in pairwise(lines):
        # Clé seule, éventuellement suivie d'une ancre, d'un tag ou d'un commentaire.
        if re.match(r"^\s*[^\s#-][^:]*:\s*([&!]\S+\s*)?(#.*)?$", prev):
            base = len(prev) - len(prev.lstrip())
            current = len(line) - len(line.lstrip())
            if current > base and not line.lstrip().startswith("-"):
                return current - base
    return default


# --- JSON ---------------------------------------------------------------------------


def _json_indent(text: str) -> int | None:
    match = re.search(r"\n( +)\S", text)
    return len(match.group(1)) if match else None


def update_json(
    old_text: str,
    new: Any,
    fresh: Callable[[Any], str],
    identity: Identity | None = None,
    keep_order: bool = False,
) -> str:
    """Texte JSON de `new`, écrit sur `old_text` : ordre des clés et indentation
    d'origine."""
    try:
        data = json.loads(old_text)
    except ValueError:
        return fresh(new)
    if _same(data, new):
        return old_text
    data = merge(data, new, identity, keep_order)
    ascii_only = "\\u" in old_text and not _has_non_ascii(old_text)
    text = json.dumps(data, ensure_ascii=ascii_only, indent=_json_indent(old_text))
    return _finish(text + "\n", old_text)


def _has_non_ascii(text: str) -> bool:
    return any(ord(c) > 127 for c in text)


# --- Point d'écriture unique ----------------------------------------------------------


def render(
    path: str,
    old_text: str | None,
    new: Any,
    fresh: Callable[[Any], str],
    identity: Identity | None = None,
    keep_order: bool = False,
) -> str:
    """Texte à écrire pour `path` : aller-retour sur `old_text` s'il existe, sinon
    rendu neuf (déjà stable et déterministe)."""
    if old_text is None or not old_text.strip():
        return fresh(new)
    if path.endswith(".json"):
        return update_json(old_text, new, fresh, identity, keep_order)
    if path.endswith((".yaml", ".yml")):
        return update_yaml(old_text, new, fresh, identity, keep_order)
    return fresh(new)


def write_document(
    target: Path,
    new: Any,
    fresh: Callable[[Any], str],
    identity: Identity | None = None,
    keep_order: bool = False,
) -> None:
    """Écrit `new` dans `target` sans réécrire ce qui n'a pas changé. Un `target` qui est
    (ou passe par) un lien symbolique lève `LinkedPathError` (une OSError), sans lire
    ni écrire."""
    # Règle de sécurité (tickets 280c9dc9, 15e80eea) : écrivain commun de la
    # gouvernance, de la cartographie, des domaines et des référentiels. Un lien poussé
    # sur la forge ferait lire puis réécrire un fichier du serveur ; refusé avant la
    # lecture. Les dossiers parents le sont aussi pendant une écriture du brouillon
    # (`tree_guard.writing_under`, posé autour de l'écriture dans la vue).
    check_write_target(target)
    try:
        # Lu en octets : les fins de ligne du fichier restent telles quelles (CRLF
        # compris, ticket C16) ; `read_text` les aurait converties en LF.
        old_text: str | None = target.read_bytes().decode("utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        old_text = None
    text = render(target.name, old_text, new, fresh, identity, keep_order)
    if text == old_text:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # newline="" : le texte porte déjà ses fins de ligne (CRLF conservé).
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


class _NoAliasDumper(yaml_lib.SafeDumper):
    """Écrit une valeur partagée (la même liste à deux endroits du document) en entier
    à chaque endroit, sans ancre ni alias (`&id001`, `*id001`) : un fichier où une
    seule des deux copies change ensuite reste modifiable en aller-retour."""

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _represent_str(dumper: yaml_lib.SafeDumper, data: str) -> yaml_lib.ScalarNode:
    """Un texte écrit sous une forme que les deux lecteurs relisent à l'identique
    (ticket D18) : entre guillemets doubles s'il porte un saut de ligne que PyYAML
    perdrait ailleurs, entre guillemets s'il se lirait autrement sans eux (pour
    PyYAML, qui le sait déjà, comme pour ruamel)."""
    style: str | None = None
    if _has_yaml_break(data):
        style = '"'
    elif _needs_quotes(data):
        style = "'"
    return dumper.represent_scalar(_STR_TAG, data, style=style)


_NoAliasDumper.add_representer(str, _represent_str)


def dump_yaml(value: Any) -> str:
    """Rendu neuf habituel de l'application pour un YAML ordinaire : clés dans
    l'ordre du document, blocs, Unicode conservé, sans ancre ni alias."""
    return yaml_lib.dump(
        value,
        Dumper=_NoAliasDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def write_yaml(target: Path, value: Any, identity: Identity | None = None) -> None:
    """`write_document` avec le rendu YAML ordinaire (`dump_yaml`) pour un nouveau
    fichier."""
    write_document(target, value, dump_yaml, identity)
