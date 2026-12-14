"""Contrat HTTP des points d'entrée Spring, Java et Kotlin (ticket 72995883) :
fonctions pures qui remplissent le format commun des points d'entrée
(« Conventions des schémas générés », docflow ossie-studio, Documentation, « Point
d'entrée HTTP ») depuis les
annotations lues par le parseur `kotlin-java`, sans compiler ni exécuter le code.

- **provenance** : `@PathVariable` → chemin, `@RequestParam` → requête,
  `@RequestBody` → corps, `@RequestHeader` → en-tête, `@CookieValue` → cookie,
  `@RequestPart` et `MultipartFile` → formulaire, avec leur `name` / `value`. Sans
  annotation : type simple (ou énumération de la source) → requête, facultatif (règle
  de Spring). `HttpServletRequest`, `Principal`, `Authentication`,
  `@AuthenticationPrincipal`, `Model`, `BindingResult`… → `in: none`. `Pageable` →
  requête : son schéma (objet `page`, `size`, `sort`, donné par le parseur) se lit,
  selon OpenAPI (`style: form`, `explode: true` par défaut en requête), comme les trois
  paramètres `page`, `size`, `sort`. Un autre objet complexe sans annotation reste
  **sans provenance** : Spring le lit champ par champ, ce n'est pas un corps ;
- **obligatoire** : par défaut avec une annotation ; facultatif avec
  `required = false`, `defaultValue`, `Optional<T>`, un type Kotlin nullable ou une
  valeur par défaut Kotlin ;
- **réponses** : `@ResponseStatus` (méthode, sinon classe), `@ApiResponse` /
  `@ApiResponses` de springdoc ; `produces` / `consumes` du mapping (celui de la
  méthode l'emporte sur celui de la classe) ;
- **autorisation** : `@PreAuthorize` (expression découpée sans exécuter de SpEL),
  `@Secured`, `@RolesAllowed`, `@PermitAll`, `@DenyAll`. Par famille (`@PreAuthorize`,
  `@Secured`, JSR-250), l'annotation de la méthode l'emporte sur celle de la classe ;
  les familles présentes s'ajoutent. Rôles sans le préfixe `ROLE_` ; une autorité est
  gardée telle quelle. Une expression non lue garde son texte (`unresolved`), sans rôle
  déduit ;
- **tag** : `@Tag(name = …)` de la classe, sinon le nom de la classe.

Une constante `static final` (Java) ou `const val` (Kotlin) de la source se lit par la
table des constantes ; introuvable, le texte écrit est gardé.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

from ossie_studio.parsers.jvm_entrypoints import Annotation
from ossie_studio.parsers.source_constants import NO_CONSTANTS, Constants

BINDINGS = {
    "PathVariable": "path",
    "RequestParam": "query",
    "RequestBody": "body",
    "RequestHeader": "header",
    "CookieValue": "cookie",
    "RequestPart": "form",
}
# Annotations qui font d'un paramètre autre chose qu'une valeur de la requête.
NOT_HTTP_ANNOTATIONS = frozenset(
    {"AuthenticationPrincipal", "CurrentSecurityContext", "RequestAttribute", "SessionAttribute"}
)
# Types que Spring fournit lui-même : jamais des paramètres HTTP.
NOT_HTTP_TYPES = frozenset(
    {
        "HttpServletRequest",
        "HttpServletResponse",
        "ServletRequest",
        "ServletResponse",
        "HttpSession",
        "Principal",
        "Authentication",
        "Model",
        "ModelMap",
        "BindingResult",
        "Errors",
        "Locale",
        "TimeZone",
        "ZoneId",
        "WebRequest",
        "NativeWebRequest",
        "ServerWebExchange",
        "ServerHttpRequest",
        "ServerHttpResponse",
        "UriComponentsBuilder",
        "RedirectAttributes",
        "SessionStatus",
        "Continuation",
    }
)
UPLOADS = frozenset({"MultipartFile", "Part", "FilePart"})
# Pagination de Spring Data : lue dans la requête (`page`, `size`, `sort`).
PAGING = frozenset({"Pageable"})
# Types simples (règle de Spring : `BeanUtils.isSimpleProperty`).
SIMPLE = frozenset(
    {
        "String",
        "CharSequence",
        "char",
        "Character",
        "Char",
        "int",
        "Integer",
        "Int",
        "short",
        "Short",
        "byte",
        "Byte",
        "long",
        "Long",
        "float",
        "Float",
        "double",
        "Double",
        "boolean",
        "Boolean",
        "BigDecimal",
        "BigInteger",
        "Number",
        "UUID",
        "URI",
        "URL",
        "Date",
        "LocalDate",
        "LocalDateTime",
        "LocalTime",
        "Instant",
        "OffsetDateTime",
        "ZonedDateTime",
        "Duration",
    }
)
# `MediaType.X_VALUE` et `MediaType.X` → type de contenu.
MEDIA_TYPES = {
    "ALL": "*/*",
    "APPLICATION_JSON": "application/json",
    "APPLICATION_JSON_UTF8": "application/json;charset=UTF-8",
    "APPLICATION_XML": "application/xml",
    "APPLICATION_PDF": "application/pdf",
    "APPLICATION_OCTET_STREAM": "application/octet-stream",
    "APPLICATION_FORM_URLENCODED": "application/x-www-form-urlencoded",
    "APPLICATION_NDJSON": "application/x-ndjson",
    "APPLICATION_PROBLEM_JSON": "application/problem+json",
    "APPLICATION_CBOR": "application/cbor",
    "MULTIPART_FORM_DATA": "multipart/form-data",
    "TEXT_PLAIN": "text/plain",
    "TEXT_HTML": "text/html",
    "TEXT_XML": "text/xml",
    "TEXT_EVENT_STREAM": "text/event-stream",
    "TEXT_MARKDOWN": "text/markdown",
    "IMAGE_PNG": "image/png",
    "IMAGE_JPEG": "image/jpeg",
    "IMAGE_GIF": "image/gif",
}
_MAPPINGS = frozenset(
    {"RequestMapping", "GetMapping", "PostMapping", "PutMapping", "PatchMapping", "DeleteMapping"}
)
_STRING = re.compile(r'^"((?:[^"\\]|\\.)*)"$')
_MAX_CLAUSES = 32
_ROLE_PREFIX = "ROLE_"


# --- Valeurs d'annotation ---------------------------------------------------------------------


def _split(text: str, separator: str) -> list[str]:
    """Découpe au premier niveau (hors guillemets, parenthèses, crochets, accolades)."""
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == "\\":
                i += 1
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0 and text.startswith(separator, i):
            parts.append(text[start:i])
            start = i + len(separator)
            i = start
            continue
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _unwrap(text: str) -> str | None:
    """Le contenu d'un tableau écrit `{…}`, `[…]` ou `arrayOf(…)` ; None sinon."""
    text = text.strip()
    for opening, closing in (("{", "}"), ("[", "]"), ("arrayOf(", ")"), ("listOf(", ")")):
        if text.startswith(opening) and text.endswith(closing):
            return text[len(opening) : len(text) - len(closing)]
    return None


@dataclass(frozen=True)
class JvmScope:
    """La table des constantes et la classe lue (une constante de la même classe
    l'emporte)."""

    constants: Constants = NO_CONSTANTS
    owner: str = ""

    def value(self, raw: str | None) -> str | None:
        """La valeur d'un texte d'annotation : chaîne littérale, constante, ou leur
        concaténation par `+` ; None quand elle ne se lit pas (gabarit Kotlin `$x`,
        appel…)."""
        if raw is None:
            return None
        parts = _split(raw.strip(), "+")
        if not parts:
            return None
        out: list[str] = []
        for part in parts:
            match = _STRING.match(part)
            if match:
                text = match.group(1)
                if "$" in text:
                    return None  # gabarit Kotlin : non lu
                out.append(text.encode().decode("unicode_escape") if "\\" in text else text)
                continue
            if not re.fullmatch(r"[A-Za-z_][\w.]*", part):
                return None
            found = self.constants.value(part, self.owner)
            if not isinstance(found, str):
                return None
            out.append(found)
        return "".join(out)

    def values(self, raw: str | None) -> list[tuple[str, str | None]]:
        """Les éléments d'un tableau (ou la valeur seule) : (texte écrit, valeur lue)."""
        if raw is None:
            return []
        inner = _unwrap(raw)
        items = _split(inner, ",") if inner is not None else [raw.strip()]
        return [(item, self.value(item)) for item in items]

    def media_types(self, raw: str | None) -> list[str]:
        out: list[str] = []
        for written, read in self.values(raw):
            name = written.rsplit(".", 1)[-1].removesuffix("_VALUE")
            media = read if read is not None else MEDIA_TYPES.get(name)
            if media and media not in out:
                out.append(media)
        return out


def status_of(raw: str | None, scope: JvmScope) -> int | None:
    """Le code HTTP d'un argument : `201`, `HttpStatus.CREATED`, `"404"`, une
    constante ; None sinon."""
    if raw is None:
        return None
    text = raw.strip()
    read = scope.value(text)
    if read is not None:
        text = read
    elif re.fullmatch(r"[A-Za-z_][\w.]*", text):
        number = scope.constants.value(text, scope.owner)
        if isinstance(number, int):
            text = str(number)
    if text.isdigit():
        code = int(text)
        return code if 100 <= code <= 599 else None
    owner, _, last = text.rpartition(".")
    if owner.rsplit(".", 1)[-1] in ("HttpStatus", "HttpStatusCode") and last in (
        HTTPStatus.__members__
    ):
        return int(HTTPStatus[last])
    return None


# --- Méthode lue ------------------------------------------------------------------------------


@dataclass(frozen=True)
class JvmParam:
    """Un paramètre tel que lu : `kind` est celui de son type (`named`, `array`, `dict`,
    `empty`), `type_name` son nom (celui de l'élément d'une liste), `optional` vrai pour
    `Optional<T>`, un type Kotlin nullable ou une valeur par défaut Kotlin."""

    name: str
    kind: str = "named"
    type_name: str = ""
    annotations: tuple[Annotation, ...] = ()
    optional: bool = False


@dataclass(frozen=True)
class JvmMethod:
    """Ce qu'une méthode à route donne à son contrat."""

    params: tuple[JvmParam, ...] = ()
    annotations: tuple[Annotation, ...] = ()
    returns_text: str = ""
    returns_schema: dict[str, Any] | None = None


@dataclass
class HttpContract:
    """Les champs d'un point d'entrée HTTP (`entry`) et la provenance de chaque
    paramètre, par nom (`bindings` : `in`, `httpName`, `required`)."""

    entry: dict[str, Any] = field(default_factory=dict)
    bindings: dict[str, dict[str, Any]] = field(default_factory=dict)


def _named(annotations: tuple[Annotation, ...] | list[Annotation], name: str) -> Annotation | None:
    return next((a for a in annotations if a.name == name), None)


# --- Provenance -------------------------------------------------------------------------------


def _flag(annotation: Annotation, key: str) -> bool | None:
    raw = annotation.named.get(key)
    if raw is None:
        return None
    text = raw.strip()
    return True if text == "true" else False if text == "false" else None


def _param_binding(param: JvmParam, scope: JvmScope) -> dict[str, Any]:
    names = {a.name for a in param.annotations}
    if names & NOT_HTTP_ANNOTATIONS or (
        param.kind == "named" and param.type_name in NOT_HTTP_TYPES
    ):
        return {"in": "none"}
    marker = next((a for a in param.annotations if a.name in BINDINGS), None)
    if marker is not None:
        where = BINDINGS[marker.name]
        if where == "query" and param.type_name in UPLOADS:
            where = "form"  # `@RequestParam MultipartFile` : un fichier du formulaire
        binding: dict[str, Any] = {"in": where}
        if marker.positional:
            written: str | None = marker.positional[0]
        else:
            written = marker.named.get("name", marker.named.get("value"))
        http_name = scope.value(written) if written is not None else None
        if http_name and http_name != param.name:
            binding["httpName"] = http_name
        required = _flag(marker, "required")
        if required is None:
            required = "defaultValue" not in marker.named and not param.optional
        if where == "path" or required:
            binding["required"] = True
        return binding
    if param.type_name in UPLOADS:
        return {"in": "form", **({} if param.optional else {"required": True})}
    if "ModelAttribute" in names:
        return {}  # objet lu champ par champ : pas de provenance unique
    if param.kind == "named" and param.type_name in PAGING:
        return {"in": "query"}  # objet éclaté en `page`, `size`, `sort`
    simple = param.kind in ("named", "array") and (
        param.type_name in SIMPLE or scope.constants.is_enum(param.type_name, scope.owner)
    )
    if simple:
        return {"in": "query"}  # Spring : `@RequestParam(required = false)` implicite
    return {}  # objet complexe sans annotation : non placé, signalé


# --- Réponses ---------------------------------------------------------------------------------

_RESPONSE = re.compile(r"\bApiResponse\s*\(")
_CODE = re.compile(r'responseCode\s*=\s*"([^"]*)"|responseCode\s*=\s*([\w.]+)')
_IMPLEMENTATION = re.compile(r"implementation\s*=\s*([\w.]+?)(?:\.class|::class)")


def _balanced(text: str, start: int) -> str:
    """Le texte entre la parenthèse ouvrante qui précède `start` et sa fermante."""
    depth = 1
    i = start
    quote = ""
    while i < len(text) and depth:
        char = text[i]
        if quote:
            if char == "\\":
                i += 1
            elif char == quote:
                quote = ""
        elif char == '"':
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        i += 1
    return text[start : i - 1]


def _api_responses(annotations: tuple[Annotation, ...]) -> list[str]:
    """Le texte de chaque `@ApiResponse` de springdoc (seul ou dans `@ApiResponses`)."""
    out: list[str] = []
    for annotation in annotations:
        if annotation.name == "ApiResponse":
            out.append(", ".join(f"{k} = {v}" for k, v in annotation.named.items()))
        elif annotation.name == "ApiResponses":
            text = ", ".join([*annotation.positional, *annotation.named.values()])
            out += [_balanced(text, m.end()) for m in _RESPONSE.finditer(text)]
    return out


def _responses(
    method: JvmMethod,
    owner: list[Annotation],
    scope: JvmScope,
    schema_of: Callable[[str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Les réponses déclarées ; rien de déclaré : aucune (le contrat prendra 200 et le
    type de retour, ou rien pour `void` / `Unit`)."""
    status_annotation = _named(method.annotations, "ResponseStatus") or _named(
        owner, "ResponseStatus"
    )
    declared: list[dict[str, Any]] = []
    for text in _api_responses(method.annotations):
        code_match = _CODE.search(text)
        if code_match is None:
            continue
        code = status_of(
            f'"{code_match.group(1)}"' if code_match.group(1) is not None else code_match.group(2),
            scope,
        )
        if code is None or any(r["status"] == code for r in declared):
            continue
        item: dict[str, Any] = {"status": code}
        implementation = _IMPLEMENTATION.search(text)
        if implementation is not None:
            name = implementation.group(1).rsplit(".", 1)[-1]
            schema = schema_of(name)
            if "ArraySchema" in text:
                item.update({"type": f"List<{name}>", "schema": {"type": "array", "items": schema}})
            else:
                item.update({"type": name, "schema": schema})
        elif 200 <= code < 300 and code != 204 and method.returns_schema is not None:
            item.update({"type": method.returns_text, "schema": method.returns_schema})
        declared.append(item)
    if status_annotation is None and not declared:
        return []
    main_code = 200
    if status_annotation is not None:
        found = status_of(status_annotation.argument("code", "value"), scope)
        if found is None:
            return declared  # code illisible : on n'en invente pas
        main_code = found
    elif any(200 <= r["status"] < 300 for r in declared):
        return declared
    if any(r["status"] == main_code for r in declared):
        return declared
    # La réponse principale : `@ResponseStatus`, sinon 200 (springdoc l'ajoute aussi).
    main: dict[str, Any] = {"status": main_code}
    if main_code not in (204, 304) and method.returns_schema is not None:
        main.update({"type": method.returns_text, "schema": method.returns_schema})
    return [main, *declared]


# --- Autorisation -----------------------------------------------------------------------------

ANONYMOUS = "anonymous"
DENY = "deny"
Requirement = list[dict[str, Any]] | str  # exigences, ANONYMOUS ou DENY


def _role(name: str) -> str:
    return name[len(_ROLE_PREFIX) :] if name.startswith(_ROLE_PREFIX) else name


@dataclass(frozen=True)
class _Lit:
    kind: str  # role | auth | permit | deny | raw
    value: str = ""


_TOKEN = re.compile(
    r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|(?P<lp>\()|(?P<rp>\))|(?P<comma>,)
    |(?P<op>&&|\|\||!(?!=)|\band\b|\bor\b|\bnot\b)|(?P<word>[^\s()'",&|!]+|[&|!]))""",
    re.VERBOSE,
)
_FUNCTIONS = {
    "hasRole": "role",
    "hasAnyRole": "role",
    "hasAuthority": "authority",
    "hasAnyAuthority": "authority",
    "isAuthenticated": "auth",
    "isFullyAuthenticated": "auth",
    "isRememberMe": "auth",
    "permitAll": "permit",
    "denyAll": "deny",
}


class _Unreadable(Exception):
    """Une expression que le découpage ne sait pas lire en entier."""


class _Expression:
    """Découpage d'une expression `@PreAuthorize` en « et » de « ou » (forme normale
    conjonctive), sans exécuter de SpEL : une liste de clauses, chacune une liste de
    littéraux dont un seul suffit."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens: list[tuple[str, str, int, int]] = []
        position = 0
        while position < len(text):
            match = _TOKEN.match(text, position)
            if match is None or match.end() == position:
                if text[position:].strip():
                    raise _Unreadable
                break
            kind = match.lastgroup or ""
            self.tokens.append((kind, match.group(kind), match.start(kind), match.end(kind)))
            position = match.end()
        self.index = 0

    def parse(self) -> list[list[_Lit]]:
        clauses = self._or()
        if self.index != len(self.tokens):
            raise _Unreadable
        return clauses

    def _peek(self) -> tuple[str, str, int, int] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def _is_op(self, *names: str) -> bool:
        token = self._peek()
        return token is not None and token[0] == "op" and token[1] in names

    def _or(self) -> list[list[_Lit]]:
        result = self._and()
        while self._is_op("or", "||"):
            self.index += 1
            right = self._and()
            combined = [a + b for a in result for b in right]
            if len(combined) > _MAX_CLAUSES:
                raise _Unreadable
            result = combined
        return result

    def _and(self) -> list[list[_Lit]]:
        result = self._unary()
        while self._is_op("and", "&&"):
            self.index += 1
            result = result + self._unary()
            if len(result) > _MAX_CLAUSES:
                raise _Unreadable
        return result

    def _unary(self) -> list[list[_Lit]]:
        if self._is_op("not", "!"):
            raise _Unreadable  # une négation n'a pas d'équivalent en rôles
        token = self._peek()
        if token is not None and token[0] == "lp":
            self.index += 1
            inner = self._or()
            closing = self._peek()
            if closing is None or closing[0] != "rp":
                raise _Unreadable
            self.index += 1
            return inner
        return [self._atom()]  # `hasAnyRole('A', 'B')` : une clause, l'un ou l'autre

    def _atom(self) -> list[_Lit]:
        """Un appel connu à arguments littéraux, ou le texte brut jusqu'au prochain
        opérateur de premier niveau."""
        start = self.index
        token = self._peek()
        if token is None:
            raise _Unreadable
        following = self.tokens[start + 1] if start + 1 < len(self.tokens) else None
        if token[0] == "word" and token[1] in _FUNCTIONS and following and following[0] == "lp":
            args: list[str] = []
            i = start + 2
            while i < len(self.tokens) and self.tokens[i][0] in ("str", "comma"):
                if self.tokens[i][0] == "str":
                    args.append(self.tokens[i][1][1:-1])
                i += 1
            if i < len(self.tokens) and self.tokens[i][0] == "rp":
                after = self.tokens[i + 1] if i + 1 < len(self.tokens) else None
                if after is None or after[0] in ("op", "rp"):
                    self.index = i + 1
                    return self._literals(token[1], args)
        depth = 0
        i = start
        while i < len(self.tokens):
            kind = self.tokens[i][0]
            if kind == "lp":
                depth += 1
            elif kind == "rp":
                if depth == 0:
                    break
                depth -= 1
            elif kind == "op" and depth == 0:
                break
            i += 1
        if i == start:
            raise _Unreadable
        self.index = i
        raw = self.text[self.tokens[start][2] : self.tokens[i - 1][3]].strip()
        return [_Lit("raw", raw)]

    @staticmethod
    def _literals(function: str, args: list[str]) -> list[_Lit]:
        kind = _FUNCTIONS[function]
        if kind == "role":
            return [_Lit("role", _role(a)) for a in args] or [_Lit("raw", f"{function}()")]
        if kind == "authority":
            return [_Lit("role", a) for a in args] or [_Lit("raw", f"{function}()")]
        return [_Lit(kind)]


def expression_requirement(text: str) -> Requirement:
    """Les exigences d'une expression `@PreAuthorize`. Une partie non lue dans un « et »
    devient une exigence au texte gardé ; dans un « ou », toute l'expression est gardée
    en texte (on ne sait pas ce qu'elle permet d'autre). Aucun rôle n'est déduit d'une
    expression non lue."""
    try:
        clauses = _Expression(text).parse()
    except _Unreadable:
        return [{"unresolved": [text]}]
    items: list[dict[str, Any]] = []
    for clause in clauses:
        kinds = {lit.kind for lit in clause}
        if "permit" in kinds:
            continue  # toujours vraie
        clause = [lit for lit in clause if lit.kind != "deny"]
        if not clause:
            return DENY
        if "raw" in kinds:
            if any(lit.kind != "raw" for lit in clause):
                return [{"unresolved": [text]}]
            items.append({"unresolved": [lit.value for lit in clause]})
        elif "auth" in kinds:
            items.append({})  # un rôle suppose d'être authentifié : « authentifié » suffit
        else:
            roles: list[str] = []
            for lit in clause:
                if lit.value not in roles:
                    roles.append(lit.value)
            items.append({"roles": roles})
    return items or ANONYMOUS


def _names_requirement(annotation: Annotation, scope: JvmScope) -> Requirement:
    """`@Secured({…})` / `@RolesAllowed({…})` : un seul des rôles suffit."""
    roles: list[str] = []
    unresolved: list[str] = []
    for written, read in scope.values(annotation.argument("value")):
        if read is None:
            unresolved.append(written)
        elif read == "IS_AUTHENTICATED_ANONYMOUSLY":
            return ANONYMOUS
        elif read.startswith("IS_AUTHENTICATED_"):
            return [{}]
        elif _role(read) not in roles:
            roles.append(_role(read))
    item: dict[str, Any] = {}
    if roles:
        item["roles"] = roles
    if unresolved:
        item["unresolved"] = unresolved
    return [item]


def _family(annotations: list[Annotation], scope: JvmScope) -> dict[str, Requirement]:
    """Les exigences d'un niveau (classe ou méthode), par famille d'annotations."""
    out: dict[str, Requirement] = {}
    for annotation in annotations:
        if annotation.name == "PreAuthorize":
            raw = annotation.argument("value")
            text = scope.value(raw) if raw is not None else None
            out["pre"] = expression_requirement(text) if text else [{"unresolved": [raw or ""]}]
        elif annotation.name == "Secured":
            out["secured"] = _names_requirement(annotation, scope)
        elif annotation.name == "RolesAllowed":
            out["jsr250"] = _names_requirement(annotation, scope)
        elif annotation.name == "PermitAll":
            out["jsr250"] = ANONYMOUS
        elif annotation.name == "DenyAll":
            out["jsr250"] = DENY
    return out


def authorization(
    method: list[Annotation], owner: list[Annotation], scope: JvmScope
) -> dict[str, Any] | None:
    """L'autorisation du format commun. Par famille, la méthode l'emporte sur la
    classe ; les familles présentes s'ajoutent (« et »). Toutes anonymes →
    `{anonymous: true}` ; aucune → inconnue (None). `@DenyAll` : le format n'a pas de
    champ « refusé à tous » ; l'exigence garde le texte `@DenyAll`."""
    families = {**_family(owner, scope), **_family(method, scope)}
    if not families:
        return None
    items: list[dict[str, Any]] = []
    for requirement in families.values():
        if requirement == DENY:
            items.append({"unresolved": ["@DenyAll"]})
        elif isinstance(requirement, list):
            items += [i for i in requirement if i not in items]
    if not items:
        return {"anonymous": True}
    return {"requires": items}


# --- Assemblage -------------------------------------------------------------------------------


def _tags(owner: list[Annotation], owner_name: str, scope: JvmScope) -> list[str]:
    tag = _named(owner, "Tag")
    if tag is not None:
        name = scope.value(tag.argument("name"))
        if name:
            return [name]
    return [owner_name] if owner_name else []


def _mapping(annotations: list[Annotation] | tuple[Annotation, ...]) -> Annotation | None:
    return next((a for a in annotations if a.name in _MAPPINGS), None)


def http_contract(
    method: JvmMethod,
    owner: list[Annotation],
    *,
    owner_name: str,
    scope: JvmScope,
    schema_of: Callable[[str], dict[str, Any]],
) -> HttpContract:
    """Le contrat d'un point d'entrée HTTP d'une méthode de contrôleur."""
    contract = HttpContract()
    for param in method.params:
        binding = _param_binding(param, scope)
        if binding:
            contract.bindings[param.name] = binding
    entry = contract.entry
    tags = _tags(owner, owner_name, scope)
    if tags:
        entry["tags"] = tags
    responses = _responses(method, owner, scope, schema_of)
    if responses:
        entry["responses"] = responses
    own, base = _mapping(method.annotations), _mapping(owner)
    for key in ("produces", "consumes"):
        for mapping in (own, base):
            if mapping is not None and key in mapping.named:
                media = scope.media_types(mapping.named[key])
                if media:
                    entry[key] = media
                break
    if _named(method.annotations, "Deprecated") is not None:
        entry["deprecated"] = True
    found = authorization(list(method.annotations), owner, scope)
    if found is not None:
        entry["authorization"] = found
    return contract
