"""Routes d'import communes à toutes les cibles (enabler 4f32c8c6).

Reprises telles quelles de l'onglet « Imports » des référentiels (tickets
cda9c43a et a909dc66) : déclarer un import, déposer un fichier d'exemple, régler
sa lecture, écrire et essayer le template JSLT, puis importer. Ce qui dépend de
la cible passe par un **adaptateur** (`ImportAdapter`) : où vivent ses imports,
ses éléments actuels, sa validation (`ImportTarget`), l'écriture, le type d'objet
de son journal et les droits.

**Fusion seulement** (ticket 6d36073b) : un import corrige et ajoute ; la
suppression des éléments absents du fichier suit la **stratégie de suppression**
enregistrée avec l'import (`PUT …/suppression`). Les éléments gardés car encore
utilisés d'une exécution s'expliquent sur sa page (`GET …/executions/{id}`).

Routes de l'écran, pour une personne connectée (session) : une clé d'API
n'importe rien. Les fichiers sont écrits dans le brouillon de la personne
(jamais dans la version publiée : la publication reste un geste humain).

Ce module n'utilise pas `from __future__ import annotations` : les routes sont
définies dans `import_router`, et FastAPI doit résoudre leurs annotations (les
dépendances de droits de l'adaptateur) au moment de la définition.
"""

import asyncio
import base64
import binascii
import functools
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol

import structlog
from fastapi import APIRouter, Depends, Form, Request, Response, UploadFile
from graphql import GraphQLSchema
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from urban_json import FunctionRegistry

from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE
from ossie_studio.connections.api_connections import (
    db_api_connection_by_slug,
    db_connection_secret,
)
from ossie_studio.connections.api_connections import secret_category as api_secret_category
from ossie_studio.connections.api_connections import settings_of as api_settings_of
from ossie_studio.contrats.format import FORMAT_GRAPHQL, FORMAT_OPENAPI
from ossie_studio.deps import ConnDep
from ossie_studio.doc_index.queue import IMPORT, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.errors import ApiError
from ossie_studio.imports import api_send, files, internal_hosts
from ossie_studio.imports.api_pages import Collected, bind, fetch_pages
from ossie_studio.imports.columns import (
    compare,
    effective_mapping,
    infer_type,
    minimal_mapping,
    property_name,
    resolve_template,
)
from ossie_studio.imports.contracts import read_contract
from ossie_studio.imports.declaration import (
    API_FORMATS,
    CREATED,
    GRAPHQL,
    LEGACY_FORMAT,
    REST,
    TABULAR,
    DedupIdentifier,
    Import,
    ImportDeclaration,
    legacy_keys,
    original_name,
    shown_example_name,
)
from ossie_studio.imports.engine import (
    DELETION_LABELS,
    Absent,
    Example,
    ExampleError,
    Transformed,
    check_template,
    created_after,
    deletion_plan,
    detect_reading,
    imported_items,
    preview,
    read_example,
    report,
    run_template,
    sheet_names,
    transform,
)
from ossie_studio.imports.error_report import errors_csv
from ossie_studio.imports.graphql_api import check_request, contract_schema, request_errors
from ossie_studio.imports.graphql_api import shown_target as graphql_target
from ossie_studio.imports.graphql_request import GraphQLRequest, parse_graphql_request
from ossie_studio.imports.graphql_request import document_of as graphql_document
from ossie_studio.imports.journal import (
    IMPORTED,
    REFUSED,
    UNCHANGED,
    LastImport,
    last_imports,
    read_run,
    record_import,
)
from ossie_studio.imports.pagination import (
    NO_PAGINATION,
    Pagination,
    pagination_document,
    parse_pagination,
)
from ossie_studio.imports.provenance import read_created, write_created
from ossie_studio.imports.rest import RestError, auth_for, shown_target
from ossie_studio.imports.rest_request import (
    RestRequest,
    RestRequestError,
    document_of,
    parse_request,
)
from ossie_studio.imports.target import ImportTarget
from ossie_studio.json_guard import json_refusal, non_finite_problem
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.slugs import is_valid_slug

log = structlog.get_logger(__name__)

MAX_EXAMPLE_BYTES = 5 * 1024 * 1024
MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_TEMPLATE_LENGTH = 256 * 1024
# Relations forcées au plus par essai (ticket 976a3dc3) : « Tout forcer » les
# envoie toutes ; la borne garde la requête raisonnable, pas un plafond métier.
MAX_FORCED = 20_000
STARTER_TEMPLATE = "{\n}\n"


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    # « rest » : le format « API REST » (ticket cca4fc61) ; « graphql » : le format
    # « GraphQL » (ticket 28032759).
    format: Literal["csv", "json", "xlsx", "rest", "graphql"] = "csv"


class RestBody(BaseModel):
    """Un format d'API tel que l'écran le montre : la clé du contrat, l'opération, la
    connexion d'API de l'espace (son slug, ticket 06e4a2f2) et la requête, avec son chemin
    sous l'adresse de base de la connexion. « API REST » (ticket cca4fc61) : l'opération
    `GET /pays`, la requête JSON (forme d'urban-http, `rest_request`). « GraphQL » (ticket
    28032759) : le champ racine de `Query`, la requête (chemin, requête GraphQL,
    variables : `graphql_request`). Ni secret ni adresse : ceux de la connexion."""

    model_config = ConfigDict(extra="forbid")
    contract: str = Field(default="", max_length=200)
    operation: str = Field(default="", max_length=500)
    connection: str = Field(default="", max_length=64)
    request: dict[str, Any] | None = None
    # Le réglage de pagination (ticket 1d19915c, `pagination`) ; absent : « Aucune ».
    pagination: dict[str, Any] | None = None


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""


class ReadingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    separator: str = ","
    encoding: str = "utf-8"
    header: bool = True
    # Feuille d'un classeur xlsx (ticket 6f6066e9).
    sheet: str = ""


class ExampleBody(ReadingBody):
    """Réglages de lecture et, en attente d'enregistrement, un autre fichier d'exemple
    (ticket c7610715) : en base64, l'écran le montre avant « Enregistrer »."""

    example: str | None = Field(default=None, max_length=MAX_EXAMPLE_BYTES * 4 // 3 + 8)


class ColumnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str = Field(min_length=1, max_length=200)


class MappingBody(BaseModel):
    # La propriété voulue pour chaque colonne (ticket 47716786) ; "" : colonne
    # ignorée. Envoyées ensemble, depuis le bouton « Enregistrer les correspondances ».
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, str] = Field(max_length=500)


Deletion = Literal["keep", "created", "all"]


class DedupIdentifierBody(BaseModel):
    """Un identifiant de dédoublonnage tel que l'écran l'envoie (ticket 468a71e0)."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="", max_length=100)
    fields: list[str] = Field(default_factory=list, max_length=50)


class DedupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifiers: list[DedupIdentifierBody] = Field(default_factory=list, max_length=50)


# Les identifiants affichés envoyés dans un formulaire (import, compte rendu en CSV).
_DEDUP_LIST = TypeAdapter(Annotated[list[DedupIdentifierBody], Field(max_length=50)])


class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: str = Field(default="", max_length=MAX_TEMPLATE_LENGTH)


class TrialBody(TemplateBody):
    # La stratégie de suppression à essayer ; absente : celle enregistrée avec l'import.
    deletion: Deletion | None = None
    # Le fichier d'exemple en attente (base64) et ses réglages de lecture (ticket
    # c7610715) ; absents : ceux enregistrés.
    example: str | None = Field(default=None, max_length=MAX_EXAMPLE_BYTES * 4 // 3 + 8)
    reading: ReadingBody | None = None
    # Formats d'API (« API REST », « GraphQL ») : la connexion et la requête affichées (non
    # enregistrées) ; absentes : celles de la déclaration. L'essai refait l'appel, il ne lit
    # pas le fichier d'exemple.
    rest: RestBody | None = None
    # Les identifiants de dédoublonnage affichés, non enregistrés (ticket 468a71e0) ;
    # absents : ceux enregistrés. L'essai suit ce que la page montre, comme la stratégie
    # de suppression (ticket c8cdafe4).
    dedup: list[DedupIdentifierBody] | None = Field(default=None, max_length=50)
    # Les clés des relations que la personne force (ticket 976a3dc3) : cochées dans le
    # résultat de l'essai, elles sont remplacées même encore utilisées.
    force: list[str] | None = Field(default=None, max_length=MAX_FORCED)


class DeletionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deletion: Deletion


Field_ = tuple[str, str | None]
Skeleton = tuple[list[Field_], tuple[str, list[Field_]] | None]


class Handle(Protocol):
    """Une branche ouverte pour une personne : lire, écrire dans son brouillon
    (les refus de la cible y sont déjà traduits en ApiError)."""

    async def read(self, fn: Callable[[Path], Any]) -> Any: ...

    async def write(self, intent: str, fn: Callable[[Path], Any]) -> tuple[Any, str | None]: ...


@dataclass(frozen=True)
class WriteRights:
    """Les droits d'écriture par genre d'une personne sur le propriétaire d'un import
    (ticket 7c2b2a5e : « l'import d'un type de cartographie respecte les droits par
    type »). `allows(action)` : la décision ; `refusal(action)` : le refus de la route
    équivalente de l'écran (même code, `kind_forbidden` ou `forbidden`)."""

    allows: Callable[[str], bool]
    refusal: Callable[[str], ApiError]

    def refused(self, actions: list[str]) -> list[str]:
        return [a for a in actions if not self.allows(a)]

    def require(self, actions: list[str]) -> None:
        """Toutes les actions ou aucune : la première refusée lève, avant toute écriture."""
        for action in self.refused(actions):
            raise self.refusal(action)


def needed_actions(result: dict[str, Any]) -> list[str]:
    """Les actions qu'un compte rendu d'import (`engine.report`) fera sur la cible :
    « créer » pour un élément nouveau, « modifier » pour un élément modifié ou remplacé
    (même clé : c'est l'objet existant qui change), « supprimer » pour un absent que la
    stratégie retire. Tiré du compte rendu, qui sépare déjà création et modification
    avant d'écrire : c'est le même calcul que l'essai montre à la personne."""
    actions: list[str] = []
    if result.get("new"):
        actions.append(CREATE)
    if result.get("modified") or result.get("replaced"):
        actions.append(UPDATE)
    if result.get("deleted"):
        actions.append(DELETE)
    return actions


@dataclass(frozen=True)
class ImportAdapter:
    """Ce qu'une cible apporte aux routes communes. `owner` : ce qui porte les
    imports dans la cible (le nom d'un référentiel, le slug d'un type)."""

    journal_type: str
    read_dependency: Callable[..., Awaitable[Any]]
    write_dependency: Callable[..., Awaitable[Any]]
    open: Callable[..., Awaitable[Handle]]
    folder: Callable[[str], str]
    # Vérifie que le propriétaire existe (refus nommé sinon).
    require: Callable[[Path, str], None]
    # Ce que l'import compare et fusionne : (cible, éléments actuels).
    current: Callable[[Path, str], tuple[ImportTarget, list[Any]]]
    # Écrit les éléments après import (fusion, ou remplacement si permis).
    write_items: Callable[[Path, str, ImportTarget, list[Any], list[Any]], None]
    # Ce que disent les messages du brouillon : « de degressifs », « du type application »…
    of: Callable[[str], str]
    # … et pour un import : « dans degressifs », « dans le type application ».
    into: Callable[[str], str]
    # Les propriétés du modèle auxquelles comparer les colonnes (ticket 221d832b).
    properties: Callable[[Path, str], list[str]]
    # Ajoute une propriété au modèle (nom normalisé, type JSON Schema).
    add_property: Callable[[Path, str, str, str], None]
    # La forme d'un élément pour « Résoudre le template » (ticket 0598c41b) : les
    # champs de premier niveau (nom, type JSON Schema) et un groupe imbriqué éventuel.
    skeleton: Callable[[Path, str], Skeleton]
    # Facultatif (ticket b2dbad17) : les fonctions que le template peut appeler en plus du
    # catalogue des imports (cartographie : `sequence`, `object`, `type`)…
    registry: FunctionRegistry | None = None
    # … et la portée de leur évaluation, posée autour de l'essai et de l'import :
    # (requête, connexion, personne, espace, template, essai). À l'essai (`True`), rien
    # n'est consommé.
    functions: (
        Callable[[Request, Any, Any, uuid.UUID, str, bool], Awaitable[AbstractContextManager[None]]]
        | None
    ) = None
    # Facultatif (ticket 468a71e0) : les champs qu'un identifiant de dédoublonnage peut
    # retenir. Présent, la cible a `with_dedup` et les routes du réglage existent ;
    # absent (référentiels, hors du ticket), rien ne change pour elle.
    dedup_fields: Callable[[Path, str], list[str]] | None = None
    # Facultatif (ticket 7c2b2a5e) : les droits d'écriture par genre sur le propriétaire,
    # (connexion, branche ouverte, personne, espace, propriétaire). Présent, l'import et la
    # suppression des éléments créés exigent l'action de chaque écriture, et l'essai
    # annonce ce qui serait refusé ; absent (référentiels, sans droits par genre), rien ne
    # change pour la cible.
    write_rights: Callable[[Any, Handle, Any, uuid.UUID, str], Awaitable[WriteRights]] | None = None


def checked_dedup(
    fields: list[str], identifiers: list[DedupIdentifierBody]
) -> tuple[DedupIdentifier, ...]:
    """Les identifiants envoyés, contrôlés : un nom, unique (les erreurs de l'import le
    citent), au moins un champ, et des champs que le type connaît. Un champ choisi deux
    fois ne compte qu'une fois."""
    out: list[DedupIdentifier] = []
    seen: set[str] = set()
    for body in identifiers:
        name = body.name.strip()
        if not name:
            raise ApiError("import_dedup_name_required", status_code=422)
        if name in seen:
            raise ApiError("import_dedup_name_duplicate", status_code=422, identifier=name)
        seen.add(name)
        chosen = tuple(dict.fromkeys(body.fields))
        if not chosen:
            raise ApiError("import_dedup_fields_required", status_code=422, identifier=name)
        unknown = [f for f in chosen if f not in fields]
        if unknown:
            raise ApiError(
                "import_dedup_field_unknown", status_code=422, identifier=name, field=unknown[0]
            )
        out.append(DedupIdentifier(name, chosen))
    return tuple(out)


def _dedup_payload(identifiers: tuple[DedupIdentifier, ...]) -> list[dict[str, Any]]:
    return [{"name": i.name, "fields": list(i.fields)} for i in identifiers]


def _kept_payload(absent: Absent) -> dict[str, Any]:
    """Un élément gardé car utilisé, tel que sa page l'explique : sa clé, sa fiche
    (si la cible en a une) et ses utilisations au moment de l'import."""
    return {"key": absent.label, "ref": absent.ref, "usages": list(absent.usages)}


def _summary(imp: Import, last: LastImport | None) -> dict[str, Any]:
    d = imp.declaration
    return {
        "slug": d.slug,
        "label": d.label,
        "format": d.format,
        "separator": d.separator,
        "encoding": d.encoding,
        "header": d.header,
        "sheet": d.sheet,
        # La stratégie de suppression des éléments absents du fichier (ticket 6d36073b).
        "deletion": d.deletion,
        # Le contrat d'import lu (formats d'API, tickets 7b164d3f et cca4fc61).
        "contract": d.contract,
        # Le dernier import abouti, lu dans le journal (None : jamais importé).
        "last_import": last.at if last else None,
        "last_import_by": last.by if last else None,
    }


# --- Formats d'API : « API REST » (ticket cca4fc61) et « GraphQL » (ticket 28032759) ---------
# L'appel part toujours du serveur (Tester, essai, import), sous l'adresse de base de la
# **connexion d'API de l'espace** que cite l'import (epic 20eafba0, ticket 06e4a2f2 ;
# décision de Gael du 17/12/2026) : l'adresse appelée est l'adresse de base suivie du
# chemin de la requête, et le secret est celui de la connexion, déchiffré ici, au moment
# de l'appel, jamais renvoyé.
#
# **Étanchéité** : à chaque appel, la connexion est relue par son slug **dans l'espace de
# l'import** (`api_connections.db_api_connection_by_slug`), avant son secret, quel que
# soit le chemin par lequel la déclaration est arrivée (écran, agent, restauration,
# commit fait hors de l'application). Une connexion d'un autre espace n'y est pas : refus
# nommé (`import_api_connection_not_in_space`), aucun appel.
#
# **Choisir une connexion** pour un import, c'est s'en servir : comme pour les sources,
# il faut `sources:declare` (ou `spaces:admin`) sur l'espace (`_may_choose_connection`).
# La connexion enregistrée se teste et s'exécute avec les droits de l'import.

# Le format de contrat que chaque format d'API lit, et le refus d'un autre.
_CONTRACT_FORMAT: dict[str, tuple[str, str]] = {
    REST: (FORMAT_OPENAPI, "import_rest_contract_not_openapi"),
    GRAPHQL: (FORMAT_GRAPHQL, "import_graphql_contract_not_graphql"),
}
_FORMAT_REQUIRED: dict[str, str] = {
    REST: "import_rest_format_required",
    GRAPHQL: "import_graphql_format_required",
}
_REQUEST_MISSING: dict[str, str] = {
    REST: "import_rest_request_missing",
    GRAPHQL: "import_graphql_request_missing",
}
# Les capacités qui permettent de choisir une connexion de l'espace pour un import : celles
# qui permettent de la voir et de la tester (`api/space_connections.py`).
_CHOOSE_CONNECTION = ("sources:declare", "spaces:admin")

ApiRequest = RestRequest | GraphQLRequest


def _rest_fields(decl: ImportDeclaration) -> dict[str, Any]:
    if decl.format not in API_FORMATS:
        return {}
    return {
        "operation": decl.operation,
        "connection": decl.connection,
        "request": decl.request,
        "pagination": decl.pagination,
        # L'ancien format (secret, réglages d'authentification, adresse complète) : ce
        # qu'il porte encore, pour que l'écran dise de choisir une connexion.
        "legacy": legacy_keys(decl),
    }


async def _rest_state(conn: Any, space_id: uuid.UUID, decl: ImportDeclaration) -> dict[str, Any]:
    """La connexion citée existe-t-elle dans l'espace de l'import ? Son libellé, son
    adresse de base, son mode d'authentification et ses réglages non secrets (nom d'une clé
    d'API, adresse du jeton OAuth2), pour l'écran et son curl ; jamais rien de son
    secret. Rendus aussi à qui ne peut pas lister les connexions de l'espace : ils
    décrivent l'appel qu'il lance."""
    if decl.format not in API_FORMATS:
        return {}
    found = (
        await db_api_connection_by_slug(conn, space_id, decl.connection)
        if decl.connection
        else None
    )
    return {
        "connection_missing": bool(decl.connection) and found is None,
        "connection_label": found.label if found is not None else None,
        "connection_base_url": found.base_url if found is not None else None,
        "connection_auth_mode": found.auth_mode if found is not None else None,
        "connection_auth": found.auth if found is not None else None,
    }


def _legacy_refusal(decl: ImportDeclaration) -> ApiError:
    """L'ancien format est refusé, jamais converti en silence : l'écran dit de choisir une
    connexion d'API de l'espace et d'enregistrer la requête."""
    return ApiError(
        LEGACY_FORMAT, status_code=409, slug=decl.slug, keys=", ".join(legacy_keys(decl))
    )


def _api_request(fmt: str, data: dict[str, Any] | None) -> ApiRequest:
    if data is None:
        raise ApiError(_REQUEST_MISSING.get(fmt, "import_rest_request_missing"), status_code=400)
    try:
        return parse_graphql_request(data) if fmt == GRAPHQL else parse_request(data)
    except RestRequestError as exc:
        raise ApiError(exc.code, status_code=400, field=exc.field, **exc.detail) from None


def _api_pagination(fmt: str, data: dict[str, Any] | None) -> Pagination:
    """Le réglage de pagination (ticket 1d19915c) ; mal formé : refus nommé (400) avec le
    champ en cause, aucun appel ne part."""
    try:
        return parse_pagination(data, fmt)
    except RestRequestError as exc:
        raise ApiError(exc.code, status_code=400, field=exc.field) from None


def _api_document(request: ApiRequest) -> dict[str, Any]:
    """La requête telle que la déclaration l'écrit."""
    if isinstance(request, GraphQLRequest):
        return graphql_document(request)
    return document_of(request)


def _connection_slug(value: str) -> str:
    """Le slug de connexion saisi ; mal formé : refus nommé (400)."""
    slug = value.strip()
    if slug and not is_valid_slug(slug):
        raise ApiError("import_api_connection_invalid", status_code=400, connection=slug)
    return slug


@dataclass(frozen=True)
class _RestCall:
    request: ApiRequest
    # Le slug de la connexion d'API de l'espace, relue à l'appel.
    connection: str
    contract: str = ""
    # L'import, pour le journal d'un refus.
    import_slug: str = ""
    # GraphQL : le schéma du contrat, qui valide la requête avant l'appel (sans contrat :
    # la syntaxe seule, vérifiée à la lecture de la requête).
    schema: GraphQLSchema | None = None
    # La pagination (ticket 1d19915c) ; « Aucune » : un appel, une réponse.
    pagination: Pagination = NO_PAGINATION


def _rest_settings(decl: ImportDeclaration, shown: RestBody | None) -> _RestCall:
    """La requête, la connexion et le contrat à utiliser : ceux affichés, sinon ceux
    enregistrés. Une déclaration de l'ancien format ne s'appelle pas telle quelle (refus
    nommé) ; la requête affichée, au nouveau format, peut être testée avant d'être
    enregistrée."""
    if shown is not None:
        return _RestCall(
            _api_request(decl.format, shown.request),
            _connection_slug(shown.connection),
            shown.contract.strip(),
            pagination=_api_pagination(decl.format, shown.pagination),
            import_slug=decl.slug,
        )
    if legacy_keys(decl):
        raise _legacy_refusal(decl)
    return _RestCall(
        _api_request(decl.format, decl.request),
        decl.connection,
        decl.contract,
        pagination=_api_pagination(decl.format, decl.pagination),
        import_slug=decl.slug,
    )


def _changed_call(decl: ImportDeclaration, settings: _RestCall) -> bool:
    """La requête envoyée diffère-t-elle de la requête enregistrée ? Ce qui part : requête
    (chemin, méthode, en-têtes, corps, variables), connexion et pagination, comparés une
    fois lus (l'écran renvoie toujours la requête affichée : la renvoyer telle quelle n'est
    pas la modifier). Le contrat et l'opération n'en sont pas : ils ne changent rien à ce
    qui part. Sans requête enregistrée lisible (ancien format compris) : différente."""
    try:
        saved = _rest_settings(decl, None)
    except ApiError:
        return True
    sent = (settings.request, settings.connection, settings.pagination)
    return sent != (saved.request, saved.connection, saved.pagination)


async def _require_write_for_changed_call(
    decl: ImportDeclaration, settings: _RestCall | None, write_check: Callable[[], Awaitable[Any]]
) -> None:
    """Décision de Gael (tickets 1491e6ba et 5172f09c, décision B) : « Tester », l'essai et le
    compte rendu d'erreurs exigent le droit d'écriture quand la requête envoyée diffère de
    la requête enregistrée — envoyer une requête de son choix depuis le serveur, c'est
    régler l'import. La requête enregistrée se teste avec le droit de lecture. Vérifié
    avant le secret et avant tout appel ; refus nommé plutôt que le 403 générique, pour
    que l'écran dise quoi faire (enregistrer, ou demander le droit)."""
    if settings is None or not _changed_call(decl, settings):
        return
    try:
        await write_check()
    except ApiError as exc:
        if exc.status_code != 403:
            raise
        raise ApiError("import_api_call_write_required", status_code=403) from None


async def _may_choose_connection(conn: Any, user: Any, space_id: uuid.UUID) -> bool:
    capabilities = await load_capabilities(conn, user, space_id)
    return any(cap in capabilities for cap in _CHOOSE_CONNECTION)


async def _require_connection_choice(
    conn: Any,
    user: Any,
    space_id: uuid.UUID,
    decl: ImportDeclaration,
    settings: _RestCall | None,
) -> None:
    """Une connexion autre que celle enregistrée (ou pour une déclaration de l'ancien
    format) se choisit avec `sources:declare` ou `spaces:admin` sur l'espace : sinon 403
    `import_api_connection_choice_forbidden`, avant tout appel."""
    if settings is None or not settings.connection:
        return
    if settings.connection == decl.connection and not legacy_keys(decl):
        return
    if not await _may_choose_connection(conn, user, space_id):
        raise ApiError("import_api_connection_choice_forbidden", status_code=403)


def _deferred(dependency: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """La garde d'écriture de la cible, à n'évaluer que si l'appel est modifié : FastAPI
    résout ses paramètres (signature suivie par `functools.wraps`), la route décide de
    l'appeler. L'évaluer d'office ferait payer à chaque « Tester » une lecture de droits
    (et, pour un référentiel, du dépôt) dont la requête enregistrée n'a pas besoin."""

    @functools.wraps(dependency)
    async def deferred(*args: Any, **kwargs: Any) -> Callable[[], Awaitable[Any]]:
        async def check() -> Any:
            return await dependency(*args, **kwargs)

        return check

    return deferred


def _api_settings(root: Path, decl: ImportDeclaration, shown: RestBody | None) -> _RestCall:
    """`_rest_settings`, lu dans la copie de travail : pour GraphQL, avec le schéma du
    contrat choisi (dernière version), qui valide la requête avant l'appel."""
    settings = _rest_settings(decl, shown)
    if decl.format != GRAPHQL or not settings.contract:
        return settings
    found = read_contract(root, settings.contract)
    if found is None:
        raise ApiError("import_contract_not_found", status_code=404, detail=settings.contract)
    try:
        return replace(settings, schema=contract_schema(root, found))
    except RestError as exc:
        raise ApiError(exc.code, status_code=exc.status, **exc.detail) from None


def _api_read(
    read_one: Callable[[Path], Import],
    shown: RestBody | None,
    *,
    needed: bool = True,
    fmt: str = "",
) -> Callable[[Path], tuple[Import, _RestCall | None]]:
    """Lit l'import et, pour un format d'API, ce qu'il faut pour l'appeler (`needed` faux :
    un fichier déposé remplace l'appel ; `fmt` : le format qu'exige la route)."""

    def read(root: Path) -> tuple[Import, _RestCall | None]:
        imp = read_one(root)
        if fmt and imp.declaration.format != fmt:
            raise ApiError(_FORMAT_REQUIRED[fmt], status_code=400, slug=imp.slug)
        if not needed or imp.declaration.format not in API_FORMATS:
            return imp, None
        return imp, _api_settings(root, imp.declaration, shown)

    return read


@dataclass(frozen=True)
class _Fetched:
    """Ce qu'un appel a rendu, et l'appel tel que le journal le nomme (méthode et adresse
    appelée, sans paramètres)."""

    collected: Collected
    target: str


async def _rest_fetch(
    conn: Any,
    crypto: Any,
    space_id: uuid.UUID,
    settings: _RestCall,
    *,
    only_first: bool = False,
) -> _Fetched:
    """Fait l'appel (dans un fil, urllib est bloquant) sous l'adresse de base de la
    connexion citée, avec son secret : toutes les pages du réglage de pagination (ticket
    1d19915c), cumulées en une réponse ; la première seulement pour « Tester »
    (`only_first`). Avec un chemin des éléments, la réponse est son tableau : lue comme un
    fichier JSON (`_example_of`), un enregistrement par élément. GraphQL : la requête est
    d'abord vérifiée par rapport au contrat.

    Refus nommés, aucun appel ne part : requête invalide, aucune connexion citée, connexion
    absente de l'espace de l'import (`import_api_connection_not_in_space` : celle d'un
    autre espace compris), secret de la connexion disparu, chemin qui sortirait de
    l'adresse de base. Une page en erreur, la limite de pages atteinte : refus nommé, rien
    n'est rendu (donc rien n'est importé)."""
    try:
        if isinstance(settings.request, GraphQLRequest) and settings.schema is not None:
            # Hors de la boucle (ticket 3fa6c8bf) : la validation d'une requête envoyée par
            # une personne ne gèle jamais le serveur.
            await asyncio.to_thread(
                check_request, settings.schema, settings.request, settings.contract
            )
    except RestError as exc:
        raise ApiError(exc.code, status_code=exc.status, **exc.detail) from None
    if not settings.connection:
        raise ApiError("import_api_connection_required", status_code=409, slug=settings.import_slug)
    # La garde d'étanchéité, à chaque appel et avant le secret.
    found = await db_api_connection_by_slug(conn, space_id, settings.connection)
    if found is None:
        log.warning(
            "import_api_connection_not_in_space",
            connection=settings.connection,
            import_slug=settings.import_slug,
            space_id=str(space_id),
        )
        raise ApiError(
            "import_api_connection_not_in_space",
            status_code=409,
            connection=settings.connection,
        )
    auth = None
    category = api_secret_category(found.auth_mode)
    if category is not None:
        value = await db_connection_secret(conn, crypto, found)
        if value is None:
            raise ApiError(
                "import_api_connection_secret_missing", status_code=409, connection=found.slug
            )
        try:
            auth = auth_for(category, value, api_settings_of(found))
        except RestError as exc:
            raise ApiError(
                exc.code, status_code=exc.status, connection=found.slug, **exc.detail
            ) from None
    # Les adresses internes admises par l'administrateur (ticket 5172f09c) : lues ici, à
    # chaque appel, et posées pour lui seul dans le fil de l'appel.
    admitted = await internal_hosts.db_admitted(conn)
    try:
        request = settings.request
        target = (
            graphql_target(bind(request, found.base_url))
            if isinstance(request, GraphQLRequest)
            else shown_target(bind(request, found.base_url))
        )
        collected = await asyncio.to_thread(
            api_send.admitting,
            admitted,
            fetch_pages,
            settings.request,
            auth,
            settings.pagination,
            base=found.base_url,
            only_first=only_first,
        )
    except RestError as exc:
        raise ApiError(exc.code, status_code=exc.status, **exc.detail) from None
    return _Fetched(collected, target)


def _refuse_non_finite(text: str, field: str) -> None:
    """Un champ de formulaire qui porte du JSON suit la règle du corps des requêtes :
    `NaN` / `Infinity` refusés (décision de Gael, ticket c2fd0ee1). Le garde de
    l'application ne lit que les corps JSON, pas les formulaires, et `model_validate_json`
    accepte ces littéraux. Un JSON trop imbriqué pour être analysé est refusé de même
    (défaut D15)."""
    refused = json_refusal(text)
    if refused is not None:
        problem = non_finite_problem(field, refused)
        raise ApiError("invalid_request", status_code=422, problems=[problem])


def _shown_rest(text: str | None) -> RestBody | None:
    """La connexion et la requête affichées, envoyées en JSON dans un formulaire (import,
    compte rendu des erreurs)."""
    if text is None:
        return None
    _refuse_non_finite(text, "rest")
    try:
        return RestBody.model_validate_json(text)
    except ValidationError:
        raise ApiError("validation_failed", status_code=422, field="rest") from None


def _shown_dedup(text: str | None) -> list[DedupIdentifierBody] | None:
    """Les identifiants de dédoublonnage affichés (ticket 468a71e0), envoyés en JSON dans
    un formulaire (import, compte rendu des erreurs) ; None : ceux enregistrés."""
    if text is None:
        return None
    try:
        return _DEDUP_LIST.validate_json(text)
    except ValidationError:
        raise ApiError("validation_failed", status_code=422, field="dedup") from None


def _dedup_shown_differs(decl: ImportDeclaration, shown: list[DedupIdentifierBody] | None) -> bool:
    """Le journal signale un import fait avec des identifiants non enregistrés (déjà
    contrôlés par `bound` : on compare leur forme rangée)."""
    if shown is None:
        return False
    tidy = [DedupIdentifier(i.name.strip(), tuple(dict.fromkeys(i.fields))) for i in shown]
    return tuple(tidy) != decl.dedup


def _rest_shown_differs(decl: ImportDeclaration, shown: RestBody | None) -> bool:
    """Le journal signale un import fait avec une requête, une connexion ou une pagination
    non enregistrées."""
    if shown is None:
        return False
    request = (
        _api_document(_api_request(decl.format, shown.request))
        if shown.request is not None
        else None
    )
    pagination = pagination_document(_api_pagination(decl.format, shown.pagination))
    return (
        request != decl.request
        or shown.connection.strip() != decl.connection
        or pagination != decl.pagination
        or bool(legacy_keys(decl))
    )


def _detected(decl: ImportDeclaration, raw: bytes) -> ImportDeclaration:
    """Les réglages de lecture devinés sur le fichier déposé (ticket 123631e5) ;
    la personne les corrige ensuite dans « Fichier d'exemple » si besoin. Un
    classeur d'une seule feuille la prend d'office ; sinon la feuille déclarée
    reste si le nouveau fichier l'a, à choisir sinon (ticket 6f6066e9)."""
    if decl.format == "xlsx" and raw:
        try:
            sheets = sheet_names(raw)
        except ExampleError:
            return decl
        if len(sheets) == 1:
            return replace(decl, sheet=sheets[0])
        return decl if decl.sheet in sheets else replace(decl, sheet="")
    if decl.format != "csv" or not raw:
        return decl
    encoding, separator = detect_reading(raw)
    return replace(decl, encoding=encoding, separator=separator or decl.separator)


def _pending(example: str | None) -> bytes | None:
    """Le fichier d'exemple en attente d'enregistrement (base64), ou None."""
    if example is None:
        return None
    try:
        raw = base64.b64decode(example, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError("import_example_invalid", status_code=400) from None
    if len(raw) > MAX_EXAMPLE_BYTES:
        raise ApiError("import_example_too_large", status_code=413, limit=MAX_EXAMPLE_BYTES)
    return raw


def _example_of(imp: Import, reading: ReadingBody | None, raw: bytes | None = None) -> Example:
    """Les lignes du fichier d'exemple (ou de `raw`, un autre fichier déposé),
    lues avec les réglages de l'import, ou ceux donnés."""
    decl = imp.declaration
    if reading is not None and decl.format == "csv":
        decl = replace(
            decl, separator=reading.separator, encoding=reading.encoding, header=reading.header
        )
    elif reading is not None and decl.format == "xlsx":
        # Feuille non donnée : celle de la déclaration (jamais « à choisir » par oubli).
        decl = replace(decl, header=reading.header, sheet=reading.sheet or decl.sheet)
    try:
        return read_example(decl, imp.example if raw is None else raw)
    except ExampleError as exc:
        raise ApiError(exc.code, status_code=400, detail=exc.detail) from None


def import_router(prefix: str, adapter: ImportAdapter) -> APIRouter:
    """Les routes d'import d'une cible, sous `prefix` (qui porte `{owner}` : le
    nom du paramètre de chemin est `name` pour les référentiels, `slug` pour la
    cartographie ; on le lit dans la requête)."""
    router = APIRouter(prefix=prefix)
    Reader = Annotated[Any, Depends(adapter.read_dependency)]
    Writer = Annotated[Any, Depends(adapter.write_dependency)]
    # Droit d'écriture évalué seulement si la requête envoyée est modifiée (décision B).
    WriteCheck = Annotated[
        Callable[[], Awaitable[Any]], Depends(_deferred(adapter.write_dependency))
    ]

    def owner_of(request: Request) -> str:
        params = request.path_params
        return str(params.get("name") or params.get("type_slug") or "")

    def folder(owner: str) -> str:
        return adapter.folder(owner)

    def detail(owner: str, imp: Import, last: LastImport | None = None) -> dict[str, Any]:
        return {
            **_summary(imp, last),
            "template": imp.template,
            "example_name": shown_example_name(imp.declaration),
            "example_size": len(imp.example),
            "paths": files.import_paths(folder(owner), imp.declaration),
            **_rest_fields(imp.declaration),
        }

    def read_one(owner: str, slug: str) -> Callable[[Path], Import]:
        def read(root: Path) -> Import:
            adapter.require(root, owner)
            return files.read_import(root, folder(owner), slug)

        return read

    async def last_of(conn: Any, branch_id: uuid.UUID, owner: str) -> dict[str, LastImport]:
        return await last_imports(conn, adapter.journal_type, branch_id, owner)

    async def functions_scope(
        request: Request, conn: Any, user: Any, space_id: uuid.UUID, template: str, *, trial: bool
    ) -> AbstractContextManager[None]:
        """La portée des fonctions propres à la cible (ticket b2dbad17), à poser autour du
        calcul du template : le fil qui l'évalue en hérite. Sans fonctions : rien."""
        if adapter.functions is None:
            return nullcontext()
        return await adapter.functions(request, conn, user, space_id, template, trial)

    def bound(
        root: Path,
        owner: str,
        target: ImportTarget,
        imp: Import,
        shown: list[DedupIdentifierBody] | None = None,
        force: list[str] | None = None,
    ) -> ImportTarget:
        """La cible avec les identifiants de dédoublonnage de l'import (ticket 468a71e0) :
        ceux affichés (`shown`, contrôlés comme à l'enregistrement), sinon ceux
        enregistrés. La cible se construit par propriétaire (`adapter.current`), alors
        que les identifiants se règlent par import : on les pose ici, après lecture de
        l'import. Sans identifiant, la cible est rendue telle quelle.

        `force` (ticket 976a3dc3) : les relations que la personne force, posées de même
        sur une cible qui sait forcer (`with_forced`, la cartographie) ; ignorées
        ailleurs, rien n'y est jamais refusé pour cette raison."""
        if force:
            with_forced = getattr(target, "with_forced", None)
            if with_forced is not None:
                target = with_forced(force)
        if adapter.dedup_fields is None:
            return target
        identifiers = (
            imp.declaration.dedup
            if shown is None
            else checked_dedup(adapter.dedup_fields(root, owner), shown)
        )
        if not identifiers:
            return target
        configured: ImportTarget = getattr(target, "with_dedup")(identifiers)  # noqa: B009
        return configured

    @router.get("")
    async def list_imports(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
    ) -> dict[str, object]:
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def read(root: Path) -> tuple[list[Import], list[str]]:
            adapter.require(root, owner)
            return files.scan_imports(root, folder(owner))

        # Ticket D20a : une déclaration illisible ne bloque pas la liste ; son slug est
        # rendu à part, pour dire quel fichier réparer.
        found, unreadable = await handle.read(read)
        last = await last_of(conn, branch_id, owner)
        return {
            "imports": [_summary(i, last.get(i.slug)) for i in found],
            "unreadable": unreadable,
        }

    @router.post("", status_code=201)
    async def create_import(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        body: CreateBody,
    ) -> dict[str, object]:
        owner = owner_of(request)
        decl = ImportDeclaration(body.slug.strip(), body.label.strip(), body.format)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def write(root: Path) -> Import:
            adapter.require(root, owner)
            return files.write_import(root, folder(owner), decl, STARTER_TEMPLATE, b"", create=True)

        imp, _rev = await handle.write(f"import {decl.slug} {adapter.of(owner)}", write)
        return detail(owner, imp)

    @router.get("/{slug}")
    async def get_import(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
    ) -> dict[str, object]:
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        imp: Import = await handle.read(read_one(owner, slug))
        last = await last_of(conn, branch_id, owner)
        state = await _rest_state(conn, space_id, imp.declaration)
        return {**detail(owner, imp, last.get(slug)), **state}

    async def update(
        request: Request,
        conn: Any,
        crypto: Any,
        workdir: Any,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        user: Any,
        slug: str,
        intent: str,
        change: Callable[[Import], tuple[ImportDeclaration, str, bytes]],
    ) -> dict[str, object]:
        """Relit l'import dans le brouillon, applique `change` (déclaration,
        template, exemple), et l'écrit."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def write(root: Path) -> Import:
            decl, template, example = change(read_one(owner, slug)(root))
            return files.write_import(root, folder(owner), decl, template, example, create=False)

        imp, _rev = await handle.write(f"{intent} {slug} {adapter.of(owner)}", write)
        return detail(owner, imp)

    @router.patch("/{slug}")
    async def rename_import(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RenameBody,
    ) -> dict[str, object]:
        """Renommer : le libellé seulement, le slug ne change pas."""
        label = body.label.strip()
        return await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "renomme l'import",
            lambda imp: (replace(imp.declaration, label=label), imp.template, imp.example),
        )  # fmt: skip

    @router.delete("/{slug}", status_code=204)
    async def remove_import(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
    ) -> None:
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def write(root: Path) -> None:
            adapter.require(root, owner)
            files.delete_import(root, folder(owner), slug)

        await handle.write(f"supprime l'import {slug} {adapter.of(owner)}", write)

    @router.put("/{slug}/exemple")
    async def upload_example(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        file: UploadFile,
    ) -> dict[str, object]:
        """Déposer ou remplacer le fichier d'exemple (5 Mo au plus)."""
        raw = await file.read(MAX_EXAMPLE_BYTES + 1)
        if len(raw) > MAX_EXAMPLE_BYTES:
            raise ApiError("import_example_too_large", status_code=413, limit=MAX_EXAMPLE_BYTES)
        name = original_name(file.filename)

        def deposit(imp: Import) -> tuple[ImportDeclaration, str, bytes]:
            # Le nom d'origine reste dans la déclaration (bug 41550d7b).
            return replace(_detected(imp.declaration, raw), example_file=name), imp.template, raw

        return await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "exemple de l'import", deposit,
        )  # fmt: skip

    @router.delete("/{slug}/exemple")
    async def clear_example(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
    ) -> dict[str, object]:
        """Retirer le fichier d'exemple (ticket 34fa9248, bouton « Nettoyer » de
        l'aperçu) : il redevient vide, comme à la création de l'import ; la
        déclaration, le template et les correspondances restent."""
        return await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "retire l'exemple de l'import",
            lambda imp: (replace(imp.declaration, example_file=""), imp.template, b""),
        )  # fmt: skip

    @router.put("/{slug}/lecture")
    async def set_reading(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: ReadingBody,
    ) -> dict[str, object]:
        """Réglages de lecture du CSV : séparateur, encodage, ligne d'en-tête."""
        return await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "lecture de l'import",
            lambda imp: (
                replace(imp.declaration, separator=body.separator, encoding=body.encoding,
                        header=body.header, sheet=body.sheet),
                imp.template,
                imp.example,
            ),
        )  # fmt: skip

    @router.put("/{slug}/template")
    async def save_template(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: TemplateBody,
    ) -> dict[str, object]:
        """Enregistrer le template (même en cours d'écriture) ; la réponse dit s'il
        s'analyse."""
        found = await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "template de l'import",
            lambda imp: (imp.declaration, body.template, imp.example),
        )  # fmt: skip
        problems = check_template(body.template, adapter.registry)
        return {**found, "template_problems": [p.payload() for p in problems]}

    @router.post("/{slug}/apercu")
    async def preview_example(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: ExampleBody | None = None,
        q: str = "",
        colonne: str = "",
        lignes: str = "",
    ) -> dict[str, object]:
        """Aperçu des premières lignes et chemins détectés, avec les réglages donnés
        (ceux de l'import s'il n'y en a pas). Filtres (ticket 32e41ab7) en paramètres
        d'adresse, à part des réglages de lecture : texte `q` (toutes colonnes, ou
        `colonne`), numéros `lignes` (`120`, `100-150`, `3, 7, 10-12`)."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def read(root: Path) -> tuple[Import, list[str]]:
            return read_one(owner, slug)(root), adapter.properties(root, owner)

        imp, properties = await handle.read(read)
        pending = _pending(body.example if body is not None else None)
        if pending is not None:
            imp = replace(imp, example=pending)
        decl = imp.declaration
        out: dict[str, object] = {}
        if decl.format == "xlsx" and imp.example:
            # Classeur : ses feuilles, pour choisir (ticket 6f6066e9).
            sheets = sheet_names(imp.example)
            out["sheets"] = sheets
            chosen = (body.sheet if body is not None else "") or decl.sheet
            if chosen not in sheets and len(sheets) != 1:
                return {**out, "sheet_required": True, "columns": [], "rows": [], "count": 0,
                        "paths": [], "comparison": []}  # fmt: skip
        try:
            result = preview(_example_of(imp, body), q, colonne, lignes)
        except ValueError:
            raise ApiError("import_lines_invalid", status_code=400, lines=lignes) from None
        header = body.header if body is not None else decl.header
        # Colonnes face aux propriétés du modèle, si le fichier a un en-tête (221d832b).
        comparison = (
            compare(list(result["columns"]), properties, decl.mapping)
            if header and decl.format in TABULAR
            else []
        )
        return {**result, **out, "comparison": comparison, "properties": properties}

    @router.post("/{slug}/exemple/detection")
    async def detect_example(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        file: UploadFile,
    ) -> dict[str, object]:
        """Les réglages de lecture devinés sur un fichier d'exemple choisi mais pas
        encore enregistré (ticket c7610715) ; rien n'est écrit. Les mêmes que ceux
        que le dépôt (`PUT …/exemple`) enregistrerait."""
        raw = await file.read(MAX_EXAMPLE_BYTES + 1)
        if len(raw) > MAX_EXAMPLE_BYTES:
            raise ApiError("import_example_too_large", status_code=413, limit=MAX_EXAMPLE_BYTES)
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        imp = await handle.read(read_one(owner, slug))
        decl = _detected(imp.declaration, raw)
        return {
            "separator": decl.separator,
            "encoding": decl.encoding,
            "header": decl.header,
            "sheet": decl.sheet,
        }

    @router.post("/{slug}/resoudre")
    async def resolve(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: ExampleBody | None = None,
    ) -> dict[str, object]:
        """« Résoudre le template » (ticket 0598c41b) : un template écrit d'après le
        modèle (toutes ses propriétés) et les colonnes du fichier d'exemple lues avec
        les réglages donnés. Rien n'est écrit : l'écran le met dans l'éditeur."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def read(root: Path) -> tuple[Import, Skeleton]:
            return read_one(owner, slug)(root), adapter.skeleton(root, owner)

        imp, (fields, group) = await handle.read(read)
        pending = _pending(body.example if body is not None else None)
        if pending is not None:
            imp = replace(imp, example=pending)
        try:
            example = _example_of(imp, body)
        except ApiError:
            example = Example([])
        columns: dict[str, list[Any]] = {c: [] for c in example.columns}
        for record in example.records[:200]:
            if isinstance(record.data, dict):
                for key, value in record.data.items():
                    columns.setdefault(str(key), []).append(value)
        chosen = imp.declaration.mapping if imp.declaration.header else {}
        return {"template": resolve_template(fields, group, columns, chosen)}

    @router.post("/{slug}/proprietes")
    async def add_model_property(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: ColumnBody,
    ) -> dict[str, object]:
        """« Ajouter au modèle » (ticket 221d832b) : une propriété au nom normalisé de
        la colonne, typée d'après les valeurs du fichier d'exemple ; dans le brouillon.
        Les règles de la cible s'appliquent (nom réservé, modèle valide)."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        name = property_name(body.column)

        def write(root: Path) -> dict[str, object]:
            imp = read_one(owner, slug)(root)
            try:
                example = read_example(imp.declaration, imp.example)
            except ExampleError:
                example = Example([])
            values = [r.data.get(body.column) for r in example.records if isinstance(r.data, dict)]
            kind = infer_type(values)
            adapter.add_property(root, owner, name, kind)
            if body.column in imp.declaration.mapping:
                # La colonne ajoutée va à sa nouvelle propriété, pas à son ancien choix
                # (« Aucune » ou une autre propriété) : ticket 47716786.
                mapping = {c: p for c, p in imp.declaration.mapping.items() if c != body.column}
                decl = replace(imp.declaration, mapping=mapping)
                files.write_import(
                    root, folder(owner), decl, imp.template, imp.example, create=False
                )
            return {"property": name, "type": kind}

        added, revision = await handle.write(
            f"ajoute la propriété {name} {adapter.of(owner)}", write
        )
        return {**added, "revision": revision}

    @router.put("/{slug}/correspondances")
    async def set_mapping(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: MappingBody,
    ) -> dict[str, object]:
        """Les propriétés des colonnes, choisies à la main (ticket 47716786) ; reprises
        par « Résoudre le template ». Un choix égal à la correspondance par nom n'est
        pas gardé (la déclaration ne porte que les écarts)."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def write(root: Path) -> Import:
            imp = read_one(owner, slug)(root)
            properties = adapter.properties(root, owner)
            wanted = {c: p for c, p in body.mapping.items()}
            unknown = next((p for p in wanted.values() if p and p not in properties), None)
            if unknown is not None:
                raise ApiError("import_mapping_unknown", status_code=400, property=unknown)
            try:
                columns = read_example(imp.declaration, imp.example).columns
            except ExampleError:
                columns = []
            columns = [*columns, *(c for c in wanted if c not in columns)]
            # Les choix gardés sur les autres colonnes, puis ceux envoyés.
            chosen = {c: p for c, p in imp.declaration.mapping.items() if c not in wanted}
            chosen.update(wanted)
            target = effective_mapping(columns, properties, chosen)
            taken = [p for p in target.values() if p]
            duplicate = next((p for p in taken if taken.count(p) > 1), None)
            if duplicate is not None:
                raise ApiError("import_mapping_duplicate", status_code=409, property=duplicate)
            # La déclaration ne garde que les écarts : un choix retiré qui ne change
            # rien au résultat (c'est la correspondance par nom) n'est pas écrit.
            decl = replace(imp.declaration, mapping=minimal_mapping(columns, properties, chosen))
            return files.write_import(
                root, folder(owner), decl, imp.template, imp.example, create=False
            )

        imp, _rev = await handle.write(
            f"correspondances de l'import {slug} {adapter.of(owner)}", write
        )
        return detail(owner, imp)

    @router.put("/{slug}/suppression")
    async def set_deletion(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: DeletionBody,
    ) -> dict[str, object]:
        """La stratégie de suppression de l'import (ticket 6d36073b) : garder les
        éléments absents du fichier, supprimer ceux que cet import a créés, ou les
        supprimer tous. Enregistrée dans la déclaration de l'import."""

        def change(imp: Import) -> tuple[ImportDeclaration, str, bytes]:
            return replace(imp.declaration, deletion=body.deletion), imp.template, imp.example

        return await update(
            request, conn, crypto, workdir, space_id, branch_id, user, slug,
            "stratégie de suppression de l'import", change,
        )  # fmt: skip

    if adapter.dedup_fields is not None:
        dedup_fields = adapter.dedup_fields

        @router.get("/{slug}/dedoublonnage")
        async def get_dedup(
            request: Request,
            conn: ConnDep,
            crypto: CryptoDep,
            user: Reader,
            workdir: DraftWorkdirDep,
            space_id: uuid.UUID,
            branch_id: uuid.UUID,
            slug: str,
        ) -> dict[str, object]:
            """Les identifiants de dédoublonnage de l'import (ticket 468a71e0), et les
            champs qu'un identifiant peut retenir."""
            owner = owner_of(request)
            handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

            def read(root: Path) -> tuple[Import, list[str]]:
                return read_one(owner, slug)(root), dedup_fields(root, owner)

            imp, fields = await handle.read(read)
            return {"identifiers": _dedup_payload(imp.declaration.dedup), "fields": fields}

        @router.put("/{slug}/dedoublonnage")
        async def set_dedup(
            request: Request,
            conn: ConnDep,
            crypto: CryptoDep,
            user: Writer,
            workdir: DraftWorkdirDep,
            space_id: uuid.UUID,
            branch_id: uuid.UUID,
            slug: str,
            body: DedupBody,
        ) -> dict[str, object]:
            """Enregistre les identifiants de dédoublonnage dans la déclaration de
            l'import (ticket 468a71e0, décision de Gael : réglés par import). Une
            liste vide les retire tous."""
            owner = owner_of(request)
            handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

            def write(root: Path) -> tuple[Import, list[str]]:
                imp = read_one(owner, slug)(root)
                fields = dedup_fields(root, owner)
                decl = replace(imp.declaration, dedup=checked_dedup(fields, body.identifiers))
                saved = files.write_import(
                    root, folder(owner), decl, imp.template, imp.example, create=False
                )
                return saved, fields

            (imp, fields), _rev = await handle.write(
                f"dédoublonnage de l'import {slug} {adapter.of(owner)}", write
            )
            return {"identifiers": _dedup_payload(imp.declaration.dedup), "fields": fields}

    async def save_call(
        fmt: str,
        request: Request,
        conn: Any,
        crypto: Any,
        user: Any,
        workdir: Any,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody,
    ) -> dict[str, object]:
        """Enregistre le contrat, l'opération, la connexion d'API de l'espace (son slug,
        ticket 06e4a2f2), la requête (avec son chemin) et le réglage de pagination d'un
        format d'API dans la déclaration. La requête et la pagination sont vérifiées avant
        d'écrire (forme, chemin sous l'adresse de base, et syntaxe pour GraphQL) ; la
        connexion doit être une connexion de l'espace. Une déclaration de l'ancien format
        est ainsi réécrite au nouveau, par ce geste explicite seulement. Choisir une autre
        connexion que celle enregistrée exige `sources:declare` ou `spaces:admin` sur
        l'espace."""
        owner = owner_of(request)
        connection = _connection_slug(body.connection)
        called = _api_request(fmt, body.request) if body.request is not None else None
        shown = _api_document(called) if called is not None else None
        pagination = pagination_document(_api_pagination(fmt, body.pagination))
        if called is not None and not connection:
            raise ApiError("import_api_connection_required", status_code=400, slug=slug)
        if connection and await db_api_connection_by_slug(conn, space_id, connection) is None:
            raise ApiError(
                "import_api_connection_not_in_space", status_code=409, connection=connection
            )
        may_choose = await _may_choose_connection(conn, user, space_id)
        contract = body.contract.strip()
        expected, wrong = _CONTRACT_FORMAT[fmt]
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def write(root: Path) -> Import:
            imp = read_one(owner, slug)(root)
            if imp.declaration.format != fmt:
                raise ApiError(_FORMAT_REQUIRED[fmt], status_code=400, slug=slug)
            chosen = connection != imp.declaration.connection or legacy_keys(imp.declaration)
            if connection and chosen and not may_choose:
                raise ApiError("import_api_connection_choice_forbidden", status_code=403)
            if contract:
                found = read_contract(root, contract)
                if found is None:
                    raise ApiError("import_contract_not_found", status_code=404, detail=contract)
                if found.format != expected:
                    raise ApiError(wrong, status_code=422, key=contract)
            decl = replace(
                imp.declaration,
                contract=contract,
                operation=body.operation.strip(),
                connection=connection,
                request=shown,
                pagination=pagination,
                # L'ancien format (secret, réglages d'authentification) est remplacé.
                legacy={},
            )
            return files.write_import(
                root, folder(owner), decl, imp.template, imp.example, create=False
            )

        what = "appel REST" if fmt == REST else "appel GraphQL"
        imp, _rev = await handle.write(f"{what} de l'import {slug} {adapter.of(owner)}", write)
        return {**detail(owner, imp), **await _rest_state(conn, space_id, imp.declaration)}

    async def test_call(
        fmt: str,
        request: Request,
        conn: Any,
        crypto: Any,
        user: Any,
        workdir: Any,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody | None,
        write_check: Callable[[], Awaitable[Any]],
    ) -> dict[str, object]:
        """« Tester » d'un format d'API : le serveur fait l'appel décrit (la connexion et la
        requête affichées, sinon celles enregistrées) avec urban-http, et rend le statut, la
        durée et la réponse JSON (secret masqué), qui remplit l'aperçu à la place du
        fichier d'exemple. Rien n'est écrit : « Enregistrer » garde la réponse comme
        exemple. Avec une pagination (ticket 1d19915c), la **première page** seulement :
        `next` dit la page suivante trouvée (numéro, décalage, curseur ou adresse, secret
        masqué), None s'il n'y en a pas. Le chemin des éléments, avec ou sans pagination, y
        est vérifié : la réponse est alors son tableau, et `count` ses éléments (un
        enregistrement par élément, comme l'essai et l'import)."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        imp, settings = await handle.read(_api_read(read_one(owner, slug), body, fmt=fmt))
        assert settings is not None  # format d'API vérifié à la lecture
        await _require_write_for_changed_call(imp.declaration, settings, write_check)
        await _require_connection_choice(conn, user, space_id, imp.declaration, settings)
        fetched = await _rest_fetch(conn, crypto, space_id, settings, only_first=True)
        collected = fetched.collected
        answer = collected.response
        records = read_example(imp.declaration, answer.content.encode("utf-8")).records
        return {
            "status": answer.status,
            "reason": answer.reason,
            "duration_ms": answer.duration_ms,
            "content_type": answer.content_type,
            "content": answer.content,
            "count": len(records),
            "target": fetched.target,
            "pagination": settings.pagination.mode,
            "next": collected.next,
        }

    @router.put("/{slug}/rest")
    async def set_rest(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody,
    ) -> dict[str, object]:
        """Format « API REST » (ticket cca4fc61) : enregistre le contrat (clé d'un contrat
        d'import OpenAPI), l'opération, la connexion d'API de l'espace et la requête JSON
        dans la déclaration. La requête est vérifiée avant d'écrire."""
        return await save_call(
            REST, request, conn, crypto, user, workdir, space_id, branch_id, slug, body
        )

    @router.post("/{slug}/rest/tester")
    async def test_rest(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        write_check: WriteCheck,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody | None = None,
    ) -> dict[str, object]:
        """« Tester » (ticket cca4fc61) : voir `test_call`. Statut hors 2xx, réponse non
        JSON, délai dépassé, hôte injoignable : refus nommé (statut ou cause)."""
        return await test_call(
            REST,
            request,
            conn,
            crypto,
            user,
            workdir,
            space_id,
            branch_id,
            slug,
            body,
            write_check,
        )

    @router.put("/{slug}/graphql")
    async def set_graphql(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody,
    ) -> dict[str, object]:
        """Format « GraphQL » (ticket 28032759) : enregistre le contrat (clé d'un contrat
        d'import GraphQL), le champ racine de `Query` choisi, la requête (adresse, requête
        GraphQL lisible d'une seule opération `query`, variables) et la connexion d'API de
        l'espace. La vérification par rapport au contrat se fait avant chaque appel."""
        return await save_call(
            GRAPHQL, request, conn, crypto, user, workdir, space_id, branch_id, slug, body
        )

    @router.post("/{slug}/graphql/tester")
    async def test_graphql(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        write_check: WriteCheck,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody | None = None,
    ) -> dict[str, object]:
        """« Tester » (ticket 28032759) : la requête est vérifiée par rapport au contrat
        (422 `import_graphql_invalid` sinon, aucun appel), puis le serveur fait le `POST`
        `{"query", "variables"}` avec urban-http ; le contenu de `data` remplit l'aperçu.
        Réponse avec `errors` (même avec un `data` partiel) : 502 `import_graphql_errors`
        qui les liste, rien n'est importé."""
        return await test_call(
            GRAPHQL,
            request,
            conn,
            crypto,
            user,
            workdir,
            space_id,
            branch_id,
            slug,
            body,
            write_check,
        )

    @router.post("/{slug}/graphql/verification")
    async def check_graphql(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: RestBody,
    ) -> dict[str, object]:
        """Vérifie la requête GraphQL affichée par rapport au contrat affiché, sans appel
        (ticket 28032759) : l'écran le dit sous la requête et attend avant « Tester ».
        Requête mal formée ou illisible : refus nommé (400) ; erreurs par rapport au
        contrat (champ inconnu, argument manquant, variable du mauvais type) : `errors`,
        chacune avec son message et sa place (ligne, colonne)."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        _imp, settings = await handle.read(_api_read(read_one(owner, slug), body, fmt=GRAPHQL))
        if (
            settings is None
            or settings.schema is None
            or not isinstance(settings.request, GraphQLRequest)
        ):
            return {"checked": False, "errors": []}
        # Hors de la boucle (ticket 3fa6c8bf), comme avant chaque appel.
        errors = await asyncio.to_thread(request_errors, settings.schema, settings.request)
        return {"checked": True, "errors": errors}

    @router.post("/{slug}/essai")
    async def try_template(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        write_check: WriteCheck,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        body: TrialBody,
    ) -> dict[str, object]:
        """Essaie le template (le texte donné, enregistré ou non) sur le fichier
        d'exemple : éléments nouveaux, modifiés, inchangés, en erreur, et — selon la
        stratégie de suppression — supprimés et absents gardés (avec la raison).
        Rien n'est écrit."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def read(
            root: Path,
        ) -> tuple[ImportTarget, list[Any], Import, set[Any], _RestCall | None]:
            target, current = adapter.current(root, owner)
            created = read_created(root, folder(owner), slug)
            imp, settings = _api_read(read_one(owner, slug), body.rest)(root)
            configured = bound(root, owner, target, imp, body.dedup, body.force)
            return configured, current, imp, created, settings

        target, current, imp, created, settings = await handle.read(read)
        deletion = body.deletion or imp.declaration.deletion
        if body.rest is not None:
            await _require_write_for_changed_call(imp.declaration, settings, write_check)
            await _require_connection_choice(conn, user, space_id, imp.declaration, settings)
        if settings is not None:
            # Formats d'API : l'essai refait l'appel décrit (tickets cca4fc61, 28032759),
            # toutes les pages cumulées (ticket 1d19915c).
            answer = (await _rest_fetch(conn, crypto, space_id, settings)).collected.response
            example = _example_of(imp, None, answer.content.encode("utf-8"))
        else:
            example = _example_of(imp, body.reading, _pending(body.example))
        # Dans un fil, comme l'application (plus bas) : le template s'évalue dans un
        # processus d'évaluation que l'essai attend (ticket f285aac7). L'essai ne
        # consomme rien (ticket b2dbad17 : `sequence` ne tire aucun numéro).
        with await functions_scope(request, conn, user, space_id, body.template, trial=True):
            result = await asyncio.to_thread(
                run_template, target, current, body.template, example, deletion, created
            )
        if adapter.write_rights is not None:
            # L'essai n'écrit rien : jamais refusé pour un droit d'écriture (il se lit avec
            # la lecture seule), mais il annonce les actions que l'import refuserait
            # (ticket 7c2b2a5e), pour que la personne le sache avant d'importer.
            rights = await adapter.write_rights(conn, handle, user, space_id, owner)
            result["forbidden_actions"] = rights.refused(needed_actions(result))
        return result

    @router.post("/{slug}/erreurs.csv")
    async def errors_report(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        write_check: WriteCheck,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        template: Annotated[str | None, Form()] = None,
        file: UploadFile | None = None,
        rest: Annotated[str | None, Form()] = None,
        dedup: Annotated[str | None, Form()] = None,
        force: Annotated[list[str] | None, Form()] = None,
    ) -> Response:
        """Le compte rendu des erreurs en CSV (ticket 941de5c4) : une ligne par
        erreur — numéro de la ligne source, message, puis la ligne source complète.
        Le template donné (essai) ou celui enregistré ; le fichier déposé (import
        refusé) ou le fichier d'exemple — pour les formats d'API, la réponse d'un
        nouvel appel (`rest` : la connexion et la requête affichées). Toutes les erreurs ;
        rien n'est écrit. `dedup` : les identifiants de dédoublonnage affichés (JSON,
        ticket 468a71e0). `force` : les relations forcées (ticket 976a3dc3), comme l'essai,
        sinon le CSV les compterait en erreur."""
        owner = owner_of(request)
        shown_rest = _shown_rest(rest)
        shown_dedup = _shown_dedup(dedup)
        raw: bytes | None = None
        if file is not None:
            raw = await file.read(MAX_IMPORT_BYTES + 1)
            if len(raw) > MAX_IMPORT_BYTES:
                raise ApiError("import_file_too_large", status_code=413, limit=MAX_IMPORT_BYTES)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)

        def read(root: Path) -> tuple[ImportTarget, Import, _RestCall | None]:
            target, _current = adapter.current(root, owner)
            api = _api_read(read_one(owner, slug), shown_rest, needed=raw is None)
            imp, settings = api(root)
            return bound(root, owner, target, imp, shown_dedup, force), imp, settings

        target, imp, settings = await handle.read(read)
        if raw is None and shown_rest is not None:
            await _require_write_for_changed_call(imp.declaration, settings, write_check)
            await _require_connection_choice(conn, user, space_id, imp.declaration, settings)
        if raw is None and settings is not None:
            answer = (await _rest_fetch(conn, crypto, space_id, settings)).collected.response
            raw = answer.content.encode("utf-8")
        example = _example_of(imp, None, raw)
        source = imp.template if template is None else template
        with await functions_scope(request, conn, user, space_id, source, trial=True):
            done = await asyncio.to_thread(transform, target, source, example)
        return Response(
            content=errors_csv(done, example).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="erreurs-{slug}.csv"'},
        )

    @router.post("/{slug}/import")
    async def run_import(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        file: UploadFile | None = None,
        reviewed: Annotated[bool, Form()] = False,
        refuse: Annotated[list[str] | None, Form()] = None,
        template: Annotated[str | None, Form(max_length=MAX_TEMPLATE_LENGTH)] = None,
        deletion: Annotated[Deletion | None, Form()] = None,
        reading: Annotated[str | None, Form()] = None,
        rest: Annotated[str | None, Form()] = None,
        dedup: Annotated[str | None, Form()] = None,
        force: Annotated[list[str] | None, Form()] = None,
    ) -> dict[str, object]:
        """Importer : applique l'import (template enregistré, réglages de lecture,
        stratégie de suppression) à un fichier déposé — ou, sans fichier, au fichier
        d'exemple — et écrit les éléments dans le brouillon de la personne.

        - **lignes taguées** (ticket 43478978) : si la cible en tague (valeur absente
          du référentiel lié) et que la personne ne les a pas encore vues
          (`reviewed` faux), rien n'est écrit ni journalisé : 409
          `import_review_required`, compte rendu joint. Elle renvoie ensuite le même
          fichier avec `reviewed` et les lignes qu'elle refuse (`refuse`, « ligne 3 ») :
          elles ne sont pas écrites, et la stratégie de suppression ne les touche pas ;

        - **fusion** : corrige les éléments qui diffèrent, ajoute ceux qui manquent ;
          les absents suivent la stratégie de suppression ; un élément à supprimer
          encore utilisé est gardé, et le reste de l'import s'applique ;
        - **import partiel** (ticket e55c6b19) : les lignes valides sont écrites, celles
          en erreur écartées et listées dans le compte rendu (`errors`) ; un élément
          qu'une ligne en erreur visait n'est pas supprimé. Seuls un template illisible
          ou un fichier sans aucune ligne valide refusent l'import (422
          `import_refused`, compte rendu joint) et rien n'est écrit ;
        - un fichier sans changement n'écrit rien (`revision` nulle) ;
        - chaque import, refusé compris, est journalisé (auteur, fichier, stratégie,
          compte rendu, éléments gardés car utilisés : `run_id`) ;
        - **contenu affiché** (ticket c8cdafe4) : `template`, `deletion` et `reading`
          (JSON des réglages de lecture), en option, remplacent ceux enregistrés pour
          cet import seulement — l'écran importe ce qu'il montre sans enregistrer ;
          rien de la déclaration n'est écrit. Le journal le signale (`unsaved`). De même
          `dedup` (JSON), les identifiants de dédoublonnage affichés (ticket 468a71e0) ;
        - **relations forcées** (ticket 976a3dc3) : `force`, les clés des relations
          encore utilisées que la personne a cochées dans le résultat de l'essai ; elles
          sont remplacées, les modèles qui les dessinent ne sont pas touchés. Sans
          `force`, rien n'est forcé ;
        - **« API REST »** (ticket cca4fc61) : sans fichier, le serveur refait l'appel
          décrit (`rest` : la connexion et la requête affichées, JSON ; sinon celles
          enregistrées) sous l'adresse de base de la connexion d'API de l'espace (ticket
          06e4a2f2) et la réponse passe par le template comme un fichier. Appel en échec
          (statut, délai, hôte injoignable, réponse non JSON), connexion absente de
          l'espace, ancien format : refus nommé, rien n'est importé ;
        - **« GraphQL »** (ticket 28032759) : de même ; la requête est d'abord vérifiée
          par rapport au contrat, et une réponse avec `errors` n'importe rien ;
        - **pagination** (ticket 1d19915c) : toutes les pages sont lues puis cumulées en une
          réponse ; une page en erreur ou la limite de pages atteinte n'importe rien ; le
          journal note le nombre de pages lues (`pages`). Le chemin des éléments, avec ou
          sans pagination, désigne les enregistrements : un par élément de son tableau."""
        owner = owner_of(request)
        shown_reading: ReadingBody | None = None
        if reading is not None:
            _refuse_non_finite(reading, "reading")
            try:
                shown_reading = ReadingBody.model_validate_json(reading)
            except ValidationError:
                raise ApiError("validation_failed", status_code=422, field="reading") from None
        shown_rest = _shown_rest(rest)
        shown_dedup = _shown_dedup(dedup)
        raw: bytes | None = None
        file_name = ""
        if file is not None:
            raw = await file.read(MAX_IMPORT_BYTES + 1)
            if len(raw) > MAX_IMPORT_BYTES:
                raise ApiError("import_file_too_large", status_code=413, limit=MAX_IMPORT_BYTES)
            file_name = file.filename or ""
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        rights = (
            await adapter.write_rights(conn, handle, user, space_id, owner)
            if adapter.write_rights is not None
            else None
        )
        if rights is not None and len(rights.refused([CREATE, UPDATE, DELETE])) == 3:
            # Aucune écriture permise sur le propriétaire : refus tout de suite, sans
            # appeler l'API ni tirer de numéro de `sequence` (ticket 7c2b2a5e). « Créer »
            # est l'action citée : la première qu'un import demande.
            raise rights.refusal(CREATE)

        def read(root: Path) -> tuple[ImportTarget, list[Any], Import, _RestCall | None]:
            target, current = adapter.current(root, owner)
            api = _api_read(read_one(owner, slug), shown_rest, needed=raw is None)
            imp, settings = api(root)
            return bound(root, owner, target, imp, shown_dedup, force), current, imp, settings

        target, current, imp, settings = await handle.read(read)
        unsaved = (
            (template is not None and template != imp.template)
            or (deletion is not None and deletion != imp.declaration.deletion)
            or shown_reading is not None
            or _rest_shown_differs(imp.declaration, shown_rest)
            or _dedup_shown_differs(imp.declaration, shown_dedup)
        )
        applied = template if template is not None else imp.template
        strategy: str = deletion or imp.declaration.deletion
        pages: int | None = None
        if raw is None and settings is not None:
            await _require_connection_choice(conn, user, space_id, imp.declaration, settings)
            fetched = await _rest_fetch(conn, crypto, space_id, settings)
            collected = fetched.collected
            raw, file_name = collected.response.content.encode("utf-8"), fetched.target
            if settings.pagination.paged:
                pages = collected.pages
        elif raw is None:
            raw, file_name = imp.example, shown_example_name(imp.declaration)
        example = _example_of(imp, shown_reading, raw)
        if not example.records:
            raise ApiError("import_file_empty", status_code=400)
        # Le calcul (une évaluation du template par ligne) ne bloque pas le serveur. Un
        # template qui appelle `sequence` tire ici de vrais numéros (ticket b2dbad17) : un
        # import refusé ensuite ne les rend pas (trous admis, décision de Gael).
        with await functions_scope(request, conn, user, space_id, applied, trial=False):
            done = await asyncio.to_thread(transform, target, applied, example)
        journal: dict[str, Any] = {"file": file_name, "deletion": strategy}
        if unsaved:
            journal["unsaved"] = True
        if pages is not None:
            journal["pages"] = pages
        if not done.writable:
            refused = report(target, current, done)
            await record_import(
                conn, adapter.journal_type, user, branch_id, owner, slug,
                outcome=REFUSED, result=refused, **journal,
            )  # fmt: skip
            raise ApiError(
                "import_refused", status_code=422, errors=refused.get("errors", 0), report=refused
            )
        if done.tags and not reviewed:
            raise ApiError(
                "import_review_required",
                status_code=409,
                tagged=len(done.tags),
                report=report(target, current, done),
            )
        rejected = done.refused_indices(set(refuse or []))

        def write(root: Path) -> tuple[dict[str, Any], list[Absent]]:
            # Relu dans l'écriture : la fusion et le plan de suppression se font sur
            # les éléments du moment, et sur ce que l'import a créé jusqu'ici.
            now_target, now = adapter.current(root, owner)
            created = read_created(root, folder(owner), slug)
            plan = deletion_plan(now_target, now, done, strategy, created)
            items = imported_items(now_target, now, done, plan, rejected)
            assert items is not None  # done.writable
            summary = report(now_target, now, done, plan, rejected)
            if rights is not None:
                # Droits par genre (ticket 7c2b2a5e) : toutes les actions de l'import
                # (créer, modifier, supprimer) contrôlées ensemble, sur l'état relu sous le
                # verrou et avant d'écrire quoi que ce soit — un import mixte n'écrit
                # jamais sa part permise puis refuse le reste. Un refus levé ici n'écrit
                # rien dans le brouillon (`CartographieTarget.write`).
                rights.require(needed_actions(summary))
            adapter.write_items(root, owner, now_target, now, items)
            after = created_after(now_target, now, items, created)
            if after != created:
                write_created(root, folder(owner), slug, after)
            return summary, plan.in_use

        result: dict[str, Any]
        kept: list[Absent]
        (result, kept), revision = await handle.write(f"import {slug} {adapter.into(owner)}", write)
        run_id = await record_import(
            conn, adapter.journal_type, user, branch_id, owner, slug,
            outcome=IMPORTED if revision else UNCHANGED, result=result, revision=revision,
            kept_in_use=[_kept_payload(a) for a in kept], **journal,
        )  # fmt: skip
        # Fin d'une modification en masse : une passe de validation est demandée pour le
        # brouillon de la personne (enabler 6b171b74).
        await request_pass(conn, ViewKey(space_id, branch_id, workdir.user_id), IMPORT)
        last = (await last_of(conn, branch_id, owner)).get(slug)
        return {
            **result,
            "deletion": strategy,
            "file": file_name,
            "revision": revision,
            "run_id": run_id,
            "last_import": last.at if last else None,
        }

    @router.delete("/{slug}/elements-crees")
    async def delete_created(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Writer,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
    ) -> dict[str, object]:
        """Supprime les éléments que cet import a créés (ticket e962319e, Gael :
        « supprimer les objets qui ont été importés par le processus »). Même calcul
        qu'un import d'un fichier vide avec la stratégie « On supprime les éléments
        absents que cet import a créés » : rien d'autre n'est touché (un élément créé
        à la main ou par un autre import reste), un élément encore utilisé est gardé
        (`kept_in_use`, page des gardés par `run_id`), la provenance suit. Journalisé
        comme une exécution ; rejouer sans rien à supprimer n'écrit rien."""
        owner = owner_of(request)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        if adapter.write_rights is not None:
            # Le geste ne fait que supprimer (ticket 7c2b2a5e) : « supprimer » exigé avant
            # tout, même s'il n'y a finalement rien à supprimer — la réponse ne dépend pas
            # de l'état du brouillon.
            rights = await adapter.write_rights(conn, handle, user, space_id, owner)
            rights.require([DELETE])
        await handle.read(read_one(owner, slug))  # import inconnu : 404 nommé
        nothing = Transformed(template_problems=[])

        def write(root: Path) -> tuple[dict[str, Any], list[Absent]]:
            now_target, now = adapter.current(root, owner)
            created = read_created(root, folder(owner), slug)
            plan = deletion_plan(now_target, now, nothing, CREATED, created)
            items = imported_items(now_target, now, nothing, plan)
            assert items is not None  # un fichier vide sans erreur reste écrivable
            if plan.deleted_keys:
                adapter.write_items(root, owner, now_target, now, items)
            after = created_after(now_target, now, items, created)
            if after != created:
                write_created(root, folder(owner), slug, after)
            return report(now_target, now, nothing, plan), plan.in_use

        (result, kept), revision = await handle.write(
            f"supprime les éléments créés par l'import {slug} {adapter.into(owner)}", write
        )
        run_id = await record_import(
            conn, adapter.journal_type, user, branch_id, owner, slug,
            outcome=IMPORTED if revision else UNCHANGED, result=result, revision=revision,
            kept_in_use=[_kept_payload(a) for a in kept], file="", deletion=CREATED,
        )  # fmt: skip
        if revision:
            await request_pass(conn, ViewKey(space_id, branch_id, workdir.user_id), IMPORT)
        return {**result, "deletion": CREATED, "file": "", "revision": revision, "run_id": run_id}

    @router.get("/{slug}/executions/{run_id}")
    async def get_run(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        user: Reader,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        slug: str,
        run_id: int,
    ) -> dict[str, object]:
        """Une exécution de l'import (ticket 6d36073b) : quand, par qui, le fichier
        intégré, la stratégie appliquée, et les éléments gardés car encore utilisés,
        chacun avec ses utilisations au moment de l'import."""
        owner = owner_of(request)
        run = await read_run(conn, adapter.journal_type, branch_id, owner, slug, run_id)
        if run is None:
            raise ApiError("import_run_not_found", status_code=404, run=run_id)
        handle = await adapter.open(conn, crypto, workdir, space_id, branch_id, user)
        try:
            imp: Import | None = await handle.read(read_one(owner, slug))
        except ApiError:
            imp = None  # l'import a été supprimé depuis : sa page reste lisible
        deletion = str(run.detail.get("deletion") or "")
        return {
            "id": run.id,
            "owner": owner,
            "slug": slug,
            "label": imp.declaration.label if imp is not None else slug,
            "at": run.at,
            "by": run.by,
            "file": run.detail.get("file", ""),
            # Pages lues d'une API paginée (ticket 1d19915c) ; None : sans pagination.
            "pages": run.detail.get("pages"),
            "deletion": deletion,
            "deletion_label": DELETION_LABELS.get(deletion, deletion),
            "outcome": run.detail.get("outcome", ""),
            "counts": {
                k: run.detail.get(k, 0)
                for k in (
                    "new",
                    "modified",
                    "replaced",
                    "deleted",
                    "kept",
                    "tagged",
                    "refused",
                    "forced",
                )
            },
            "kept_in_use": run.kept,
        }

    return router
