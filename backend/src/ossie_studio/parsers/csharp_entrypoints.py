"""Points d'entrée C# : lecture des littéraux et calcul des routes (epic
« Cartographie applicative dans raw », ticket f1cc03c4).

Fonctions pures, sans arbre syntaxique : le parseur `csharp` leur passe les
textes lus (arguments d'attributs, littéraux de `MapGet`…). Une route qu'on ne
sait pas calculer (constante, chaîne interpolée, concaténation) vaut **None** :
le point d'entrée est gardé, sa route est marquée inconnue.

Epic « Contrat OpenAPI reconstruit depuis le code », ticket a3be8bb0 : provenance
des paramètres (règles d'inférence d'ASP.NET Core), codes HTTP des réponses
(`StatusCodes.Status404NotFound`, `HttpStatusCode.NotFound`), et **constantes**
`const string` (rôles, politiques, Areas écrits `Roles.Admin`), évaluées sans jamais
exécuter le code : littéraux, `nameof`, concaténations et chaînes interpolées dont
chaque morceau se lit.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from ossie_studio import linear_re

# Attributs de contrôleur ASP.NET → verbe HTTP.
HTTP_ATTRIBUTES = {
    "HttpGet": "GET",
    "HttpPost": "POST",
    "HttpPut": "PUT",
    "HttpPatch": "PATCH",
    "HttpDelete": "DELETE",
    "HttpHead": "HEAD",
    "HttpOptions": "OPTIONS",
}
# Minimal API → verbe HTTP.
MAP_METHODS = {
    "MapGet": "GET",
    "MapPost": "POST",
    "MapPut": "PUT",
    "MapPatch": "PATCH",
    "MapDelete": "DELETE",
}
CONTROLLER_BASES = frozenset({"ControllerBase", "Controller"})
TASK_BASES = frozenset({"BackgroundService", "IHostedService"})

# Marqueur « route lue mais impossible à calculer » (≠ « pas de route »).
UNKNOWN = "\x00?"

_REGULAR = re.compile(r'^"((?:[^"\\]|\\.)*)"$', re.DOTALL)
_VERBATIM = re.compile(r'^@"((?:[^"]|"")*)"$', re.DOTALL)
_TOKEN = re.compile(r"\[(controller|action|area)\]", re.IGNORECASE)


def literal(text: str) -> str | None:
    """La valeur d'un littéral chaîne C# simple (`"…"` ou `@"…"`), sinon None
    (chaîne interpolée, constante, concaténation…)."""
    text = text.strip()
    match = _REGULAR.match(text)
    if match:
        return re.sub(r"\\(.)", r"\1", match.group(1))
    match = _VERBATIM.match(text)
    if match:
        return match.group(1).replace('""', '"')
    return None


def normalize(route: str) -> str:
    """`/` en tête, pas de `/` doublé ni final (sauf la racine)."""
    route = "/" + route.strip().lstrip("~").strip("/")
    route = re.sub(r"/{2,}", "/", route)
    return route if route == "/" else route.rstrip("/")


def controller_route(
    class_template: str | None,
    method_template: str | None,
    *,
    controller: str,
    action: str,
    area: str | None = None,
) -> str | None:
    """Route d'une action de contrôleur : `[Route]` de la classe + gabarit de la
    méthode (un gabarit qui commence par `/` ou `~/` remplace celui de la
    classe) ; `[controller]`, `[action]` et `[area]` remplacés (en minuscules). None si
    la route est inconnue ou absente (routage conventionnel, non lu), ou si elle
    contient `[area]` sans Area connue."""
    if UNKNOWN in (class_template, method_template):
        return None
    if method_template is not None and method_template.startswith(("/", "~/")):
        parts = [method_template]
    else:
        parts = [p for p in (class_template, method_template) if p is not None]
    if not parts:
        return None
    joined = "/".join(p.strip("/") for p in parts if p.strip("/"))
    values = {"controller": controller.removesuffix("Controller").lower(), "action": action.lower()}
    if area is not None:
        values["area"] = area.lower()
    if any(m.group(1).lower() not in values for m in _TOKEN.finditer(joined)):
        return None
    return normalize(_TOKEN.sub(lambda m: values[m.group(1).lower()], joined))


def join_routes(prefix: str | None, route: str | None) -> str | None:
    """Préfixe de `MapGroup` + route de `MapGet`… ; None si l'un est inconnu."""
    if prefix is None or route is None:
        return None
    return normalize(f"{prefix.strip('/')}/{route.strip('/')}")


# --- Contrat OpenAPI reconstruit (ticket a3be8bb0) ---------------------------------------

AUTHORIZE = "Authorize"
ALLOW_ANONYMOUS = "AllowAnonymous"
AREA = "Area"
# Attributs de provenance d'un paramètre → provenance du format commun (`none` : pas
# un paramètre HTTP, service injecté).
BINDING_ATTRIBUTES = {
    "FromRoute": "path",
    "FromQuery": "query",
    "FromHeader": "header",
    "FromBody": "body",
    "FromForm": "form",
    "FromServices": "none",
    "FromKeyedServices": "none",
}
# Types liés par ASP.NET lui-même, jamais lus dans la requête.
CONTEXT_TYPES = frozenset(
    {
        "CancellationToken",
        "HttpContext",
        "HttpRequest",
        "HttpResponse",
        "ClaimsPrincipal",
        "Stream",
        "PipeReader",
    }
)
# Fichiers envoyés : un formulaire (inférence `[FromForm]`), bien que ce soient des
# interfaces.
FORM_TYPES = frozenset({"IFormFile", "IFormFileCollection", "IFormCollection"})
# Types « simples » d'ASP.NET : lus dans la route ou la requête, jamais dans le corps.
SIMPLE_TYPES = frozenset(
    {
        "string",
        "char",
        "bool",
        "byte",
        "sbyte",
        "short",
        "ushort",
        "int",
        "uint",
        "long",
        "ulong",
        "float",
        "double",
        "decimal",
        "Guid",
        "DateTime",
        "DateTimeOffset",
        "DateOnly",
        "TimeOnly",
        "TimeSpan",
        "Uri",
        "Version",
    }
)
_INTERFACE = re.compile(r"^I[A-Z]")

# `HttpStatusCode.<Nom>` → code (énumération System.Net.HttpStatusCode, noms usuels).
HTTP_STATUS_NAMES = {
    "Continue": 100,
    "SwitchingProtocols": 101,
    "OK": 200,
    "Created": 201,
    "Accepted": 202,
    "NonAuthoritativeInformation": 203,
    "NoContent": 204,
    "ResetContent": 205,
    "PartialContent": 206,
    "MultiStatus": 207,
    "MultipleChoices": 300,
    "Ambiguous": 300,
    "MovedPermanently": 301,
    "Moved": 301,
    "Found": 302,
    "Redirect": 302,
    "SeeOther": 303,
    "RedirectMethod": 303,
    "NotModified": 304,
    "TemporaryRedirect": 307,
    "RedirectKeepVerb": 307,
    "PermanentRedirect": 308,
    "BadRequest": 400,
    "Unauthorized": 401,
    "PaymentRequired": 402,
    "Forbidden": 403,
    "NotFound": 404,
    "MethodNotAllowed": 405,
    "NotAcceptable": 406,
    "ProxyAuthenticationRequired": 407,
    "RequestTimeout": 408,
    "Conflict": 409,
    "Gone": 410,
    "LengthRequired": 411,
    "PreconditionFailed": 412,
    "RequestEntityTooLarge": 413,
    "RequestUriTooLong": 414,
    "UnsupportedMediaType": 415,
    "RequestedRangeNotSatisfiable": 416,
    "ExpectationFailed": 417,
    "MisdirectedRequest": 421,
    "UnprocessableEntity": 422,
    "UnprocessableContent": 422,
    "Locked": 423,
    "FailedDependency": 424,
    "UpgradeRequired": 426,
    "PreconditionRequired": 428,
    "TooManyRequests": 429,
    "RequestHeaderFieldsTooLarge": 431,
    "UnavailableForLegalReasons": 451,
    "InternalServerError": 500,
    "NotImplemented": 501,
    "BadGateway": 502,
    "ServiceUnavailable": 503,
    "GatewayTimeout": 504,
    "HttpVersionNotSupported": 505,
    "InsufficientStorage": 507,
    "NetworkAuthenticationRequired": 511,
}
_STATUS_CONSTANT = re.compile(r"^(?:[\w.]*\.)?Status(\d{3})\w*$")
_CAST = re.compile(r"^\(\s*int\s*\)\s*")
# RE2, en temps linéaire : ces motifs reviennent en arrière sur un gabarit de route piégé
# (ticket 4c75c5fa, voir `linear_re`).
_ROUTE_PARAM = linear_re.compile(r"\{\*{0,2}([A-Za-z_]\w*)[^}]*\}", text_classes=True)


def status_code(text: str) -> int | None:
    """Le code HTTP d'un argument : `201`, `StatusCodes.Status201Created`,
    `HttpStatusCode.Created`, `(int)HttpStatusCode.Created` ; None sinon."""
    text = _CAST.sub("", text.strip())
    if text.isdigit():
        code = int(text)
        return code if 100 <= code <= 599 else None
    match = _STATUS_CONSTANT.match(text)
    if match:
        return int(match.group(1))
    name = text.rsplit(".", 1)[-1]
    if text.startswith(("HttpStatusCode.", "System.Net.HttpStatusCode.")):
        return HTTP_STATUS_NAMES.get(name)
    return None


def route_parameters(route: str | None) -> set[str]:
    """Les noms des paramètres d'un gabarit de route (`{id:guid}`, `{id?}`,
    `{*chemin}` → `id`, `chemin`)."""
    return set(_ROUTE_PARAM.findall(route or ""))


def split_names(value: str) -> list[str]:
    """`"Admin, Manager"` → `["Admin", "Manager"]` (une liste de rôles ou de schémas
    d'authentification s'écrit séparée par des virgules) ; doublons et vides retirés."""
    out: list[str] = []
    for part in value.split(","):
        name = part.strip()
        if name and name not in out:
            out.append(name)
    return out


def binding_of(
    *,
    explicit: str | None,
    name: str,
    type_name: str,
    kind: str,
    inner_name: str,
    route: str | None,
) -> str:
    """Provenance d'un paramètre : l'attribut `[From…]` s'il y en a un, sinon les
    règles d'inférence d'ASP.NET Core (`[ApiController]`, minimal API) : nom présent
    dans la route → chemin ; type de contexte (`CancellationToken`…) → aucune ;
    fichier → formulaire ; interface → service injecté ; type simple, ou liste de
    types simples → requête ; autre type → corps. `kind` / `inner_name` : la forme du
    type (`named`, `array`…) et, pour une liste, le nom de ses éléments."""
    if explicit is not None:
        return explicit
    if name in route_parameters(route):
        return "path"
    if type_name in CONTEXT_TYPES:
        return "none"
    if type_name in FORM_TYPES or inner_name in FORM_TYPES:
        return "form"
    if kind == "named" and _INTERFACE.match(type_name):
        return "none"
    if kind == "named" and type_name in SIMPLE_TYPES:
        return "query"
    if kind == "array" and inner_name in SIMPLE_TYPES:
        return "query"
    return "body"


# --- Constantes `const string` --------------------------------------------------------------

# Une expression de chaîne lue sans l'exécuter : une suite de morceaux, chacun un texte
# (`{"lit": "admin"}`) ou une référence à une constante (`{"ref": "Roles.Admin"}`).
Parts = list[dict[str, str]]
# Niveaux de constantes qu'une valeur peut traverser (`A` cite `B`, qui cite `C`…).
_MAX_DEPTH = 16
# Longueur maximale d'une valeur lue, en caractères : bien au-delà d'une route, d'une liste
# de rôles ou d'un nom de politique. Sans plafond, la longueur d'une valeur faite d'autres
# constantes n'a pas de borne, ni la mémoire qu'elle occupe (ticket 4c75c5fa).
MAX_VALUE_LENGTH = 4096


class _Pending:
    """Marque d'une valeur qui attend encore celle d'une constante citée."""


_PENDING = _Pending()


class ConstantTable:
    """Les constantes `const string` connues (nom qualifié complet → morceaux), et
    leur évaluation. Une référence se cherche d'abord dans les types englobants de
    l'endroit où elle est écrite (`Admin` dans la classe `N.Roles`, `Roles.Admin` dans
    `N`), puis par la fin de son nom qualifié ; plusieurs constantes candidates de
    valeurs différentes : non résolue (on ne devine pas).

    Chaque constante est calculée une seule fois, au premier besoin (ticket 4c75c5fa) :
    le temps de lecture ne dépend pas du nombre de fois où elle est citée. Sont non
    résolues : une valeur de plus de
    `MAX_VALUE_LENGTH` caractères, une constante qui se cite elle-même (directement ou
    par d'autres), une constante à plus de `_MAX_DEPTH` niveaux d'une valeur écrite, et
    celles dont la valeur attend l'une de ces deux dernières."""

    def __init__(self, constants: Mapping[str, Parts]) -> None:
        self._constants = dict(constants)
        self._by_suffix: dict[str, list[str]] = {}
        for qualified in self._constants:
            segments = qualified.split(".")
            for i in range(len(segments) - 1):
                suffix = ".".join(segments[i:])
                self._by_suffix.setdefault(suffix, []).append(qualified)
        self._values: dict[str, str | None] | None = None
        self._by_suffix_values: dict[str, str | None] = {}

    def resolve(self, ref: str, scope: str) -> str | None:
        """La valeur de la constante `ref` vue depuis `scope` (nom qualifié du type où
        elle est écrite), None si elle est introuvable ou ambiguë."""
        value = self._lookup(ref, scope, self._evaluated(), set())
        return None if isinstance(value, _Pending) else value

    def names(self) -> set[str]:
        return set(self._constants)

    def value(self, qualified: str) -> str | None:
        """La valeur d'une constante connue par son nom qualifié complet, None si elle
        est inconnue ou ne se lit pas."""
        return self._evaluated().get(qualified)

    def evaluate(self, parts: Parts | None, scope: str) -> str | None:
        """La valeur d'une expression lue, None si un morceau ne se résout pas ou si elle
        dépasse `MAX_VALUE_LENGTH`."""
        if parts is None:
            return None
        value = self._join(parts, scope, self._evaluated(), set())
        return None if isinstance(value, _Pending) else value

    def _evaluated(self) -> dict[str, str | None]:
        """La valeur de toutes les constantes, calculée une fois. Par passes : chaque passe
        calcule les constantes dont toutes les constantes citées ont leur valeur depuis une
        passe précédente (d'abord celles qui n'en citent aucune). Le résultat ne dépend donc
        pas de l'ordre des constantes. Celles qui restent après `_MAX_DEPTH` niveaux se
        citent en rond ou trop profondément : non résolues."""
        if self._values is not None:
            return self._values
        values: dict[str, str | None] = {}
        pending = dict(self._constants)
        for _ in range(_MAX_DEPTH + 1):
            ready: dict[str, str | None] = {}
            waiting: set[str] = set()
            for qualified, parts in pending.items():
                value = self._join(parts, qualified.rsplit(".", 1)[0], values, waiting)
                if not isinstance(value, _Pending):
                    ready[qualified] = value
            if not ready:
                break
            values.update(ready)
            for qualified in ready:
                del pending[qualified]
        values.update(dict.fromkeys(pending))
        self._values = values
        return values

    def _join(
        self, parts: Parts, scope: str, values: Mapping[str, str | None], waiting: set[str]
    ) -> str | _Pending | None:
        """Les morceaux mis bout à bout. None dès qu'un morceau ne se résout pas ou que la
        longueur dépasse le plafond, même si un autre morceau attend encore : sa valeur n'y
        changerait rien."""
        out: list[str] = []
        length = 0
        pending = False
        for part in parts:
            piece: str | _Pending | None
            if "lit" in part:
                piece = part["lit"]
            else:
                piece = self._lookup(part.get("ref", ""), scope, values, waiting)
            if piece is None:
                return None
            if isinstance(piece, _Pending):
                pending = True
                continue
            length += len(piece)
            if length > MAX_VALUE_LENGTH:
                return None
            out.append(piece)
        return _PENDING if pending else "".join(out)

    def _lookup(
        self, ref: str, scope: str, values: Mapping[str, str | None], waiting: set[str]
    ) -> str | _Pending | None:
        """La valeur de `ref` vue depuis `scope`, parmi les valeurs déjà calculées."""
        segments = scope.split(".") if scope else []
        for i in range(len(segments), 0, -1):
            candidate = ".".join(segments[:i]) + "." + ref
            if candidate in self._constants:
                return values[candidate] if candidate in values else _PENDING
        if "." not in ref:
            return None  # un nom seul ne se cherche que dans ses types englobants
        return self._lookup_by_suffix(ref, values, waiting)

    def _lookup_by_suffix(
        self, ref: str, values: Mapping[str, str | None], waiting: set[str]
    ) -> str | _Pending | None:
        """La valeur des constantes dont le nom qualifié finit par `ref`, si elles n'en
        donnent qu'une. Cherchée une fois par nom : `waiting` retient, le temps d'une
        passe, les noms dont une candidate attend encore sa valeur."""
        if ref in self._by_suffix_values:
            return self._by_suffix_values[ref]
        if ref in waiting:
            return _PENDING
        candidates = list(self._by_suffix.get(ref, []))
        if ref in self._constants:
            candidates.append(ref)
        found: set[str] = set()
        for candidate in candidates:
            if candidate not in values:
                waiting.add(ref)
                return _PENDING
            value = values[candidate]
            if value is not None:
                found.add(value)
        result = found.pop() if len(found) == 1 else None
        self._by_suffix_values[ref] = result
        return result


def references(parts: Iterable[Parts | None]) -> set[str]:
    """Les références à des constantes d'expressions lues (pour savoir quels fichiers
    relire quand une constante change)."""
    return {p["ref"] for expr in parts if expr for p in expr if "ref" in p}


def authorization_item(
    *,
    policy: tuple[str, str | None] | None = None,
    roles: tuple[str, str | None] | None = None,
    schemes: tuple[str, str | None] | None = None,
) -> dict[str, Any]:
    """Une exigence d'autorisation du format commun, depuis un `[Authorize]` : chaque
    valeur est (texte écrit, valeur lue ou None). Une valeur non lue garde son texte
    dans `unresolved`, les autres restent."""
    item: dict[str, Any] = {}
    unresolved: list[str] = []
    for key, value in (("policy", policy), ("roles", roles), ("schemes", schemes)):
        if value is None:
            continue
        text, read = value
        if read is None:
            unresolved.append(text)
        elif key == "policy":
            if read.strip():
                item["policy"] = read.strip()
        else:
            names = split_names(read)
            if names:
                item[key] = names
    if unresolved:
        item["unresolved"] = unresolved
    return item


# RE2, comme `_ROUTE_PARAM`.
_ROUTE_TOKEN = linear_re.compile(r"\{([^}]*)\}")


def optional_route_parameters(route: str | None) -> set[str]:
    """Les paramètres facultatifs d'un gabarit de route : `{id?}`, `{id=1}`."""
    out: set[str] = set()
    for token in _ROUTE_TOKEN.findall(route or ""):
        match = re.match(r"\*{0,2}([A-Za-z_]\w*)", token)
        if match and (token.endswith("?") or "=" in token):
            out.add(match.group(1))
    return out
