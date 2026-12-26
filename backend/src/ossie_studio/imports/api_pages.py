"""La pagination des imports par API : **une seule boucle** pour « API REST » et
« GraphQL » (ticket 1d19915c, epic « Imports par API »).

La boucle (`_collect`) appelle une page (`rest.fetch_page`, `graphql_api.fetch_page`),
lit le tableau du chemin des éléments, cherche la page suivante, recommence. Les modes
ne diffèrent que par la façon de trouver la page suivante (`_rest_step`, `_relay_step`) ;
le réglage est lu par `pagination`.

- **Le chemin des éléments désigne les enregistrements** (décision de Gael, 3 décembre
  2026) : renseigné, avec ou sans pagination, la réponse rendue est le tableau qu'il
  désigne (GraphQL : lu dans `data`, à la place de `graphql_api.content_of`). Elle passe
  au template comme un fichier JSON dont la racine est un tableau : un enregistrement par
  élément (`engine.read_example`, sans autre chemin de lecture). Vide, ou sans pagination
  ni chemin : la réponse telle quelle, comme avant ;
- **Cumul** : les éléments de toutes les pages sont mis bout à bout dans ce tableau (le
  template écrit sur une page marche sur l'import complet) ;
- **Arrêt** : plus de page suivante (pas de curseur, pas de `rel="next"`, `hasNextPage`
  faux), une page vide, une page plus courte que la taille demandée (numéro de page et
  décalage) ;
- **Erreurs, rien n'est importé** : la limite de pages atteinte avec une page suivante
  encore annoncée (`import_api_too_many_pages`, nombre de pages lues) ; une page en erreur
  après la première (`import_api_page_failed` : son numéro, et le code de l'erreur de
  l'appel dans `page_error`, ses paramètres à côté) ; un curseur qui revient à la même
  valeur (`import_api_pagination_loop`) ; un chemin des éléments absent ou qui ne
  désigne pas un tableau ; la réponse cumulée trop lourde (`import_api_total_too_large`) ;
- **Sécurité** (règles du format REST) : la requête part à l'adresse de base de la
  connexion d'API suivie de son chemin (`bind`, ticket 06e4a2f2) ; le secret part à
  chaque page, et seulement sous cette adresse de base (même schéma, hôte, port, et
  chemin sous celui de la base, `api_target.inside`) : une adresse `rel="next"` qui en
  sort est refusée **avant** tout appel (`import_api_next_foreign`). Les
  limites de taille et de délai valent par page (`rest`) ; une limite de taille totale
  s'ajoute (`MAX_TOTAL_BYTES`). Un curseur ou une adresse suivante qui contiendrait le
  jeton n'est montré que masqué (`***`) ; il repart tel quel vers le même hôte ;
- **Tester** (`only_first`) n'appelle que la première page : ses éléments (la réponse
  telle quelle sans chemin), et la page suivante trouvée (numéro, décalage, curseur ou
  adresse), ou aucune.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from urban_http import AuthSpec, ExecuteResult, HttpRequestModel

from ossie_studio.imports import graphql_api, rest
from ossie_studio.imports.api_send import execute
from ossie_studio.imports.api_target import inside, join
from ossie_studio.imports.errors import RestRequestError
from ossie_studio.imports.graphql_request import GraphQLRequest, operation_of, parse_document
from ossie_studio.imports.pagination import (
    CURSOR,
    LINK,
    OFFSET,
    PAGE,
    Pagination,
    found,
    lookup,
    next_link,
)
from ossie_studio.imports.rest import Page, RestError, RestResponse, full_url, scrub_text
from ossie_studio.imports.rest_request import RestRequest
from ossie_studio.secretstore.destinations import effective_port

# La réponse cumulée : cinq fois ce qu'une page peut peser (`rest.MAX_RESPONSE_BYTES`).
MAX_TOTAL_BYTES = 5 * rest.MAX_RESPONSE_BYTES

Run = Callable[[HttpRequestModel], ExecuteResult]


@dataclass(frozen=True)
class Collected:
    """Ce que rendent Tester, l'essai et l'import : la réponse (cumulée ; à Tester, la
    première page ; avec un chemin des éléments, le tableau des enregistrements), le nombre
    de pages lues et, à Tester, la page suivante trouvée (secret masqué ; None : une seule
    page)."""

    response: RestResponse
    pages: int
    next: str | None = None


@dataclass(frozen=True)
class _Next[R: (RestRequest, GraphQLRequest)]:
    """La page suivante : sa requête, et ce que l'écran en montre (secret masqué)."""

    request: R
    shown: str


# Comment un mode trouve la page suivante : (requête envoyée, page lue, numéro de la page,
# éléments lus jusqu'ici) → la page suivante, ou None.
type Step[R: (RestRequest, GraphQLRequest)] = Callable[[R, Page, int, int], _Next[R] | None]


# --- La boucle, commune aux deux formats ---------------------------------------------------------


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "object"


def _items(data: Any, path: str, number: int) -> list[Any]:
    """Le tableau du chemin des éléments d'une page : ses enregistrements. RestError s'il
    manque ou si ce n'est pas un tableau (le réglage ne correspond pas à la réponse)."""
    value = lookup(data, path)
    shown = path or "$"
    if not found(value):
        raise RestError("import_api_items_missing", 422, path=shown, page=number)
    if not isinstance(value, list):
        raise RestError(
            "import_api_items_not_list", 422, path=shown, page=number, kind=_kind(value)
        )
    return value


def _collect[R: (RestRequest, GraphQLRequest)](
    first: R,
    fetch: Callable[[R], Page],
    step: Step[R],
    p: Pagination,
    *,
    only_first: bool,
) -> tuple[Page, Any, int, int, str | None]:
    """La boucle : la première page, la réponse, le nombre de pages lues, la durée totale,
    la page suivante trouvée (montrée à Tester). La réponse : avec un chemin des éléments,
    ou avec une pagination, le tableau des éléments (cumulé, sauf `only_first`) ; sans
    l'un ni l'autre, la réponse telle quelle (le comportement d'avant)."""
    request, number, total, duration = first, 0, 0, 0
    head: Page | None = None
    items: list[Any] = []
    while True:
        number += 1
        try:
            page = fetch(request)
        except RestError as exc:
            if number == 1:
                raise
            # Le code de l'erreur de la page va dans `page_error`, pas dans `cause` : une
            # erreur d'appel porte déjà son propre `cause` (`import_rest_unreachable`), que
            # le message imbriqué `$t(errors.{{page_error}})` affiche.
            raise RestError(
                "import_api_page_failed",
                exc.status,
                page=number,
                page_error=exc.code,
                **exc.detail,
            ) from None
        total += len(page.sent.response.body)
        duration += page.sent.duration_ms
        if total > MAX_TOTAL_BYTES:
            raise RestError("import_api_total_too_large", 413, limit=MAX_TOTAL_BYTES, pages=number)
        head = head or page
        if not p.paged:
            # Un appel, une réponse ; le chemin des éléments y désigne les enregistrements.
            data = _items(page.data, p.items, number) if p.items else page.data
            return head, data, 1, duration, None
        found_items = _items(page.data, p.items, number)
        items.extend(found_items)
        short = p.mode in (PAGE, OFFSET) and p.size is not None and len(found_items) < p.size
        nxt = step(request, page, number, len(items)) if found_items and not short else None
        if only_first:
            return head, found_items, number, duration, nxt.shown if nxt else None
        if nxt is None:
            return head, items, number, duration, None
        if number >= p.max_pages:
            raise RestError("import_api_too_many_pages", 422, pages=number, limit=p.max_pages)
        request = nxt.request


# --- « API REST » : numéro de page, décalage, curseur, en-tête Link ------------------------------


def _with_param(request: RestRequest, name: str, value: str) -> RestRequest:
    """La requête où le paramètre `name` vaut `value`, dans les paramètres `query` : à sa
    place s'il y est (une seule fois), ajouté à la fin sinon ; retiré de l'adresse s'il y
    était écrit (il partirait deux fois). `frontend/src/imports/apiPagination.ts` fait de
    même pour le curl."""
    url = request.url
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if any(n == name for n, _ in pairs):
        url = urlunsplit(parts._replace(query=urlencode([(n, v) for n, v in pairs if n != name])))
    query: list[tuple[str, str]] = []
    for n, v in request.query:
        if n != name:
            query.append((n, v))
        elif all(q != name for q, _ in query):
            query.append((n, value))
    if all(q != name for q, _ in query):
        query.append((name, value))
    return replace(request, url=url, query=tuple(query))


def _param(request: RestRequest, name: str) -> str | None:
    """La valeur envoyée du paramètre `name` (dernière occurrence)."""
    pairs = parse_qsl(urlsplit(request.url).query, keep_blank_values=True) + list(request.query)
    return next((v for n, v in reversed(pairs) if n == name), None)


def first_request(request: RestRequest, p: Pagination) -> RestRequest:
    """La requête de la première page : numéro de page (première valeur) ou décalage (0),
    et la taille demandée. Les autres modes envoient la requête telle quelle."""
    if p.mode == PAGE:
        request = _with_param(request, p.param, str(p.first))
    elif p.mode == OFFSET:
        request = _with_param(request, p.param, "0")
    if p.mode in (PAGE, OFFSET) and p.size_param and p.size is not None:
        request = _with_param(request, p.size_param, str(p.size))
    return request


def bind[R: (RestRequest, GraphQLRequest)](request: R, base: str) -> R:
    """La requête prête à partir : son adresse est l'adresse de base de la connexion d'API
    suivie de son chemin (`api_target.join`, ticket 06e4a2f2). Un chemin qui en sortirait :
    RestError `import_api_path_outside` (422), aucun appel ne part."""
    try:
        url = join(base, request.path)
    except RestRequestError as exc:
        raise RestError(exc.code, 422, field=exc.field) from None
    return replace(request, url=url)


def origin_of(url: str) -> tuple[str, str, int | None]:
    """L'origine d'une adresse (schéma, hôte, port), sous une forme comparable : nommée par
    le refus d'une page suivante qui sort de l'adresse de base (`_rest_step`)."""
    parts = urlsplit(url)
    try:
        port = effective_port(parts.scheme, parts.port)
    except ValueError:  # port illisible ou hors bornes : le refus se dit sans port
        port = None
    return parts.scheme, (parts.hostname or "").lower(), port


def _loop(number: int, shown: str) -> RestError:
    return RestError("import_api_pagination_loop", 502, page=number, value=shown)


def _scalar_cursor(value: Any, path: str, number: int) -> str | None:
    """Un curseur : un texte ou un nombre ; None ou "" : pas de page suivante."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise RestError("import_api_cursor_invalid", 422, path=path, page=number, kind=_kind(value))
    return str(value)


def _rest_step(p: Pagination, base: str) -> Step[RestRequest]:
    """Comment un mode REST trouve la page suivante. `base` : l'adresse de base de la
    connexion, seule adresse sous laquelle le secret peut partir. Ce qui est montré est
    masqué avec les formes du secret de la page lue (`page.sent.forms`), jeton OAuth2
    obtenu compris (ticket 9f2bbf44)."""

    def step(request: RestRequest, page: Page, number: int, read: int) -> _Next[RestRequest] | None:
        forms = page.sent.forms
        if p.mode == PAGE:
            value = str(p.first + number)
            return _Next(_with_param(request, p.param, value), value)
        if p.mode == OFFSET:
            return _Next(_with_param(request, p.param, str(read)), str(read))
        if p.mode == CURSOR:
            value = lookup(page.raw, p.cursor)
            cursor = _scalar_cursor(value, p.cursor, number) if found(value) else None
            if cursor is None:
                return None
            shown = scrub_text(cursor, forms)
            if cursor == _param(request, p.param):
                raise _loop(number, shown)
            return _Next(_with_param(request, p.param, cursor), shown)
        if p.mode == LINK:
            links = [v for n, v in page.sent.response.headers if n.lower() == "link"]
            target = next_link(links, full_url(request))
            if target is None:
                return None
            shown = scrub_text(target, forms)
            if not inside(target, base):
                # Le secret partirait hors de la connexion : refusé, aucun appel.
                scheme, host, port = origin_of(target)
                raise RestError(
                    "import_api_next_foreign",
                    502,
                    page=number,
                    scheme=scheme,
                    host=scrub_text(host, forms),
                    port=port or "",
                )
            if target == full_url(request):
                raise _loop(number, shown)
            return _Next(replace(request, url=target, query=()), shown)
        return None

    return step


def rest_pages(
    request: RestRequest,
    auth: AuthSpec | None,
    p: Pagination,
    *,
    base: str,
    only_first: bool = False,
    run: Run = execute,
) -> Collected:
    """Les pages d'un import « API REST » (une seule sans pagination), sous l'adresse de
    base `base` de sa connexion."""
    head, data, pages, duration, nxt = _collect(
        first_request(bind(request, base), p),
        lambda req: rest.fetch_page(req, auth, run=run),
        _rest_step(p, base),
        p,
        only_first=only_first,
    )
    return Collected(replace(rest.answer(head.sent, data), duration_ms=duration), pages, nxt)


# --- « GraphQL » : connexion Relay ----------------------------------------------------------------


def _relay_step(p: Pagination) -> Step[GraphQLRequest]:
    """La page suivante d'une connexion Relay : `pageInfo.hasNextPage` vrai, et
    `pageInfo.endCursor` passé dans la variable du réglage. Le curseur montré est masqué
    avec les formes du secret de la page lue (jeton OAuth2 compris)."""

    def step(
        request: GraphQLRequest, page: Page, number: int, _read: int
    ) -> _Next[GraphQLRequest] | None:
        forms = page.sent.forms
        info = lookup(page.raw, p.page_info)
        if not isinstance(info, dict):
            raise RestError("import_api_page_info_missing", 422, path=p.page_info, page=number)
        if info.get("hasNextPage") is not True:
            return None
        where = f"{p.page_info}.endCursor"
        cursor = _scalar_cursor(info.get("endCursor"), where, number)
        if cursor is None:
            raise RestError("import_api_cursor_invalid", 422, path=where, page=number, kind="null")
        shown = scrub_text(cursor, forms)
        if info.get("endCursor") == request.variables.get(p.variable):
            raise _loop(number, shown)
        variables = {**request.variables, p.variable: info.get("endCursor")}
        return _Next(replace(request, variables=variables), shown)

    return step


def _declares(request: GraphQLRequest, variable: str) -> bool:
    operation = operation_of(parse_document(request.query))
    return any(d.variable.name.value == variable for d in operation.variable_definitions or ())


def graphql_pages(
    request: GraphQLRequest,
    auth: AuthSpec | None,
    p: Pagination,
    *,
    base: str,
    only_first: bool = False,
    run: Run = execute,
) -> Collected:
    """Les pages d'un import « GraphQL » (une seule sans pagination). Ce que l'aperçu
    reçoit : avec un chemin des éléments (lu dans `data`, `pays.nodes`), le tableau qu'il
    désigne, qui prend le pas sur la règle « un seul champ racine → sa valeur » ; sans
    chemin, le contenu de `data` selon cette règle (`graphql_api.content_of`), comme avant.
    La variable du curseur doit être déclarée par la requête (`query($after: String)`) :
    sinon l'API lirait sans fin la première page, refus avant tout appel
    (`import_api_relay_variable`)."""
    if p.paged and not _declares(request, p.variable):
        raise RestError("import_api_relay_variable", 422, variable=p.variable)
    head, data, pages, duration, nxt = _collect(
        bind(request, base),
        lambda req: graphql_api.fetch_page(req, auth, run=run),
        _relay_step(p),
        p,
        only_first=only_first,
    )
    content = data if p.items else graphql_api.content_of(data)
    answer = rest.answer(head.sent, content)
    return Collected(replace(answer, duration_ms=duration), pages, nxt)


def fetch_pages(
    request: RestRequest | GraphQLRequest,
    auth: AuthSpec | None,
    p: Pagination,
    *,
    base: str,
    only_first: bool = False,
    run: Run = execute,
) -> Collected:
    """Tester (`only_first`), l'essai et l'import, quel que soit le format : la requête
    part sous l'adresse de base `base` de la connexion d'API citée par l'import."""
    if isinstance(request, GraphQLRequest):
        return graphql_pages(request, auth, p, base=base, only_first=only_first, run=run)
    return rest_pages(request, auth, p, base=base, only_first=only_first, run=run)
