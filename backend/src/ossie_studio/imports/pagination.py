"""Le réglage de pagination d'un import par API (ticket 1d19915c, epic « Imports par API »).

Gael, le 3 décembre 2026 : « gère la pagination dès le début ». Une API qui renvoie ses
résultats par pages est lue page après page ; les éléments de toutes les pages sont mis
bout à bout dans **une seule réponse** : le template JSLT, écrit et essayé sur une page,
marche sans changement sur l'import complet.

**Le chemin des éléments désigne les enregistrements** (décision de Gael, même jour).
Renseigné, l'aperçu (Tester), l'essai et l'import lisent un enregistrement par élément du
tableau qu'il désigne, comme un fichier JSON dont la racine est un tableau : la réponse
qui passe au template est ce tableau, cumulé de page en page (à Tester, celui de la
première page). Cela vaut avec ou sans pagination, pour REST comme pour GraphQL (chemin lu
dans `data`) ; il se règle donc aussi en mode « Aucune » (`{mode: none, items: …}`, seule
clé gardée de ce mode). Vide, ou réglage absent : la réponse telle quelle, comme avant.

Le réglage est écrit dans la déclaration de l'import, à côté de la requête
(`pagination`) ; absent : « Aucune », un appel, une réponse (le comportement d'avant).

```yaml
pagination:
  mode: page          # none | page | offset | cursor | link (API REST) ; none | relay (GraphQL)
  items: data.results # chemin des éléments (les enregistrements) ; vide : la réponse
                      # elle-même (REST paginé : elle doit être le tableau)
  param: page        # paramètre de la page (numéro, décalage ou curseur)
  first: 1            # page : première valeur (0 ou 1)
  size_param: per_page
  size: 50            # page : facultatifs (les deux ou aucun) ; offset : obligatoires
  max_pages: 100      # limite de pages (1 000 au plus) ; l'atteindre est une erreur
```

- **page** : `param`, `first`, et facultativement `size_param` et `size` ;
- **offset** : `param` (le décalage, 0 puis le nombre d'éléments déjà lus), `size_param`
  et `size` (`offset` / `limit`) ;
- **cursor** : `cursor`, le chemin du curseur suivant dans la réponse
  (`meta.next_cursor`), et `param`, le paramètre qui le renvoie ;
- **link** : la page suivante est l'adresse `rel="next"` de l'en-tête `Link` de la réponse
  (RFC 8288, GitHub, GitLab) ;
- **relay** (GraphQL) : `page_info`, le chemin de `pageInfo` (`hasNextPage`, `endCursor`)
  dans `data`, et `variable`, la variable qui reçoit le curseur (`after`).

Chemins JSON : la notation pointée (`meta.next_cursor`), un `$.` en tête toléré (la forme
des chemins de l'aperçu), un nombre désigne un rang dans un tableau (`data.0.items`).

Ce module ne fait aucun appel ; il ne dépend ni de la déclaration ni d'urban-http, pour
que la déclaration puisse le valider sans cycle d'imports (comme `rest_request`). La
boucle est dans `api_pages`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from ossie_studio.imports.rest_request import RestRequestError

NONE = "none"
PAGE = "page"
OFFSET = "offset"
CURSOR = "cursor"
LINK = "link"
RELAY = "relay"
MODES = (NONE, PAGE, OFFSET, CURSOR, LINK, RELAY)
# Les modes de chaque format d'API (« rest », « graphql » de la déclaration).
FORMAT_MODES: dict[str, tuple[str, ...]] = {
    "rest": (NONE, PAGE, OFFSET, CURSOR, LINK),
    "graphql": (NONE, RELAY),
}

DEFAULT_MAX_PAGES = 100
MAX_PAGES = 1000
MAX_SIZE = 10_000
DEFAULT_VARIABLE = "after"

INVALID = "import_api_pagination_invalid"
_KEYS = (
    "mode", "items", "param", "first", "size_param", "size", "cursor", "page_info", "variable",
    "max_pages",
)  # fmt: skip
_MAX_TEXT = 200
# Nom d'une variable GraphQL (spécification GraphQL, « Name »).
_GRAPHQL_NAME = re.compile(r"^[_A-Za-z][_0-9A-Za-z]*$")


@dataclass(frozen=True)
class Pagination:
    mode: str = NONE
    # Chemin des éléments : le tableau dont chaque élément est un enregistrement, cumulé
    # de page en page ; réglable en mode « Aucune ». Vide : la réponse elle-même (une API
    # REST qui rend un tableau, comme GitHub ; sans pagination, la réponse telle quelle).
    items: str = ""
    # Le paramètre de la page : numéro (page), décalage (offset), curseur (cursor).
    param: str = ""
    first: int = 1
    size_param: str = ""
    size: int | None = None
    # Chemin du curseur suivant dans la réponse (cursor).
    cursor: str = ""
    # Chemin de `pageInfo` dans `data`, et variable qui reçoit `endCursor` (relay).
    page_info: str = ""
    variable: str = DEFAULT_VARIABLE
    max_pages: int = DEFAULT_MAX_PAGES

    @property
    def paged(self) -> bool:
        return self.mode != NONE


NO_PAGINATION = Pagination()


def _invalid(field: str) -> RestRequestError:
    return RestRequestError(INVALID, f"pagination.{field}" if field else "pagination")


def _text(data: dict[str, Any], key: str, *, required: bool = False) -> str:
    value = data.get(key)
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > _MAX_TEXT or any(c in value for c in "\r\n\t"):
        raise _invalid(key)
    value = value.strip()
    if required and not value:
        raise _invalid(key)
    return value


def _number(data: dict[str, Any], key: str, low: int, high: int, default: int | None) -> int | None:
    value = data.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(key)
    return value


def path_steps(path: str) -> list[str]:
    """Les étapes d'un chemin JSON pointé (`meta.next_cursor`, `$.items`) ; [] : la racine."""
    text = path.strip()
    if text.startswith("$"):
        text = text[1:].removeprefix(".")
    return text.split(".") if text else []


def _path(data: dict[str, Any], key: str, *, required: bool = False) -> str:
    """Un chemin pointé sans étape vide ; `required` : autre chose que la racine."""
    value = _text(data, key)
    steps = path_steps(value)
    if "" in steps or (required and not steps):
        raise _invalid(key)
    return value


def parse_pagination(data: Any, fmt: str) -> Pagination:
    """Lit et vérifie le réglage pour un format d'API (`rest`, `graphql`). None :
    « Aucune ». RestRequestError « import_api_pagination_invalid » avec le champ en
    cause (`pagination.param`…) sinon : un mode d'un autre format, un champ manquant ou
    hors bornes."""
    if data is None:
        return NO_PAGINATION
    if not isinstance(data, dict):
        raise _invalid("")
    unknown = sorted(str(k) for k in data if k not in _KEYS)
    if unknown:
        raise _invalid(unknown[0])
    mode = data.get("mode", NONE)
    if mode not in FORMAT_MODES.get(fmt, (NONE,)):
        raise _invalid("mode")
    if mode == NONE:
        # Sans pagination, seul le chemin des éléments compte (les clés d'un autre mode
        # sont ignorées, comme avant) ; vide : NO_PAGINATION, le comportement d'avant.
        return Pagination(items=_path(data, "items"))
    max_pages = _number(data, "max_pages", 1, MAX_PAGES, DEFAULT_MAX_PAGES)
    assert max_pages is not None
    # GraphQL : `data` est un objet, le tableau est forcément plus bas.
    items = _path(data, "items", required=mode == RELAY)
    common = {"mode": mode, "items": items, "max_pages": max_pages}
    if mode == PAGE:
        first = _number(data, "first", 0, 1, 1)
        size_param = _text(data, "size_param")
        size = _number(data, "size", 1, MAX_SIZE, None)
        if bool(size_param) != (size is not None):
            raise _invalid("size" if size_param else "size_param")
        return Pagination(
            **common,
            param=_text(data, "param", required=True),
            first=first if first is not None else 1,
            size_param=size_param,
            size=size,
        )
    if mode == OFFSET:
        size = _number(data, "size", 1, MAX_SIZE, None)
        if size is None:
            raise _invalid("size")
        return Pagination(
            **common,
            param=_text(data, "param", required=True),
            size_param=_text(data, "size_param", required=True),
            size=size,
        )
    if mode == CURSOR:
        return Pagination(
            **common,
            cursor=_path(data, "cursor", required=True),
            param=_text(data, "param", required=True),
        )
    if mode == RELAY:
        variable = _text(data, "variable") or DEFAULT_VARIABLE
        if not _GRAPHQL_NAME.fullmatch(variable):
            raise _invalid("variable")
        return Pagination(
            **common, page_info=_path(data, "page_info", required=True), variable=variable
        )
    return Pagination(**common)  # LINK


def pagination_document(pagination: Pagination) -> dict[str, Any] | None:
    """Le réglage tel que la déclaration l'écrit : les seules clés du mode, toujours dans
    le même ordre. « Aucune » : le chemin des éléments seul s'il est renseigné, None sinon
    (rien n'est écrit, comme avant)."""
    p = pagination
    if not p.paged:
        return {"mode": NONE, "items": p.items} if p.items else None
    out: dict[str, Any] = {"mode": p.mode, "items": p.items}
    if p.mode == PAGE:
        out.update(param=p.param, first=p.first)
        if p.size_param:
            out.update(size_param=p.size_param, size=p.size)
    elif p.mode == OFFSET:
        out.update(param=p.param, size_param=p.size_param, size=p.size)
    elif p.mode == CURSOR:
        out.update(cursor=p.cursor, param=p.param)
    elif p.mode == RELAY:
        out.update(page_info=p.page_info, variable=p.variable)
    out["max_pages"] = p.max_pages
    return out


# --- Chemins JSON ------------------------------------------------------------------------------

_MISSING = object()


def lookup(value: Any, path: str) -> Any:
    """La valeur au chemin (`_MISSING` si un pas manque) ; un nombre est un rang de tableau."""
    for step in path_steps(path):
        if isinstance(value, dict) and step in value:
            value = value[step]
        elif isinstance(value, list) and step.isdigit() and int(step) < len(value):
            value = value[int(step)]
        else:
            return _MISSING
    return value


def found(value: Any) -> bool:
    return value is not _MISSING


# --- En-tête Link (RFC 8288) -------------------------------------------------------------------

_LINK_VALUE = re.compile(r"<([^>]*)>((?:\s*;\s*[^;,]+(?:=(?:\"[^\"]*\"|[^;,]*))?)*)")
_LINK_PARAM = re.compile(r";\s*([^\s=;,]+)\s*(?:=\s*(\"[^\"]*\"|[^;,]*))?")


def next_link(values: list[str], base: str) -> str | None:
    """L'adresse `rel="next"` des en-têtes `Link` d'une réponse (plusieurs en-têtes, ou
    plusieurs liens séparés par des virgules), rendue absolue par rapport à `base` (une
    référence relative est permise par la RFC 8288) ; None : pas de page suivante."""
    for value in values:
        for match in _LINK_VALUE.finditer(value):
            target, params = match.group(1).strip(), match.group(2)
            for name, raw in _LINK_PARAM.findall(params):
                if name.lower() != "rel":
                    continue
                rels = raw.strip().strip('"').lower().split()
                if "next" in rels:
                    joined: str = urljoin(base, target)
                    return joined
    return None
