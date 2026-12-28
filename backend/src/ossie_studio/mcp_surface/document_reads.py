"""Primitives MCP communes de lecture : `read_document` (epic « Primitives MCP —
écriture commune par type de document », ticket 69be2ef9) et `list_documents` (ticket 2113e7bc).

Un document se lit comme il s'écrit : par son **type de document** et son **identité** ; le
registre (`document_types.py`) en déduit l'emplacement et désigne le service qui le lit. La
réponse rend le contenu brut (objet pour le YAML/JSON, texte XML pour un processus
BPMN — aucune primitive propre au BPMN), le fichier réel et la **version** à donner
telle quelle à `write_documents` / `patch_document`. Pour une valeur de référentiel,
la seule valeur demandée, jamais tout `valeurs.json`.

- `branch` absent : la branche publiée ; `draft` : avec le brouillon de la personne
  (là où écrivent `write_documents` et `patch_document` — relire en `draft` avant de
  modifier ce qu'on vient d'écrire).
- Les référentiels se lisent sur la branche donnée, comme ils s'écrivent (écran et
  `write_documents`) : la version rendue est celle qu'attend `patch_document`.
- `list_documents` (Gael : « il faut aligner les API de lecture de la même manière »
  que l'écriture) : la liste d'un type de document, par son lister dans le registre
  (`document_type_lists.py`, le service de l'écran). L'identité sert de filtre partiel, la
  recherche texte ignore casse et accents, chaque type de document déclare ses propres filtres
  (un filtre non déclaré est refusé en le nommant) ; paginée. Chaque document porte
  son identité, son nom, son fichier, sa version et sa synthèse. Elle remplace les
  onze lectures par domaine (cartographie, modèles, référentiels, gouvernance).
- **Raw** (epic « Raw hors du dépôt de travail », ticket 69c297b7) : les types de
  document raw se lisent en base, par espace (`raw_documents.py`) — mêmes identités,
  mêmes champs, même chemin ; leur version est l'empreinte de leur contenu ; ni la
  branche ni le brouillon n'y changent rien (jamais `unpublished`), sauf les ancres
  d'une vue de module, travail humain du brouillon.
- **Droits** : les deux primitives supposent `spaces:read` ; pour une connexion OAuth, la
  capacité de lecture du type de document (celle de l'écran) est vérifiée sur l'espace visé.
  Une clé d'API de même, avec les droits actuels de la personne qui l'a émise (ticket M1).
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import Field

from ossie_studio.app_settings.service import document_max_bytes
from ossie_studio.authz.catalog import SPACE_SCOPED
from ossie_studio.doc_index import search
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import internal_referentiels as internal
from ossie_studio.mcp_surface import raw_documents, source_files
from ossie_studio.mcp_surface.branch import BranchArgs, BranchView, open_branch
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListFilter,
    ListQuery,
    Location,
    list_facts,
)
from ossie_studio.mcp_surface.document_types import DocumentType, get_document_type
from ossie_studio.mcp_surface.raw_documents import RawReader
from ossie_studio.mcp_surface.suggest import did_you_mean
from ossie_studio.mcp_surface.write_errors import DOMAIN_ERRORS, DomainError, translate
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.paths import is_valid_source_slug


class ReadDocumentArgs(BranchArgs):
    document_type: str = Field(
        description="Document type of the document (list_document_types), e.g. 'carto_objet'."
    )
    identity: dict[str, Any] = Field(
        description=(
            "Identity fields the document type requires, e.g. {type: 'application', key: "
            "'APP-CAISSE'} "
            "for carto_objet, {referentiel: 'pays', key: 'FR'} for referentiel_valeur. A partial "
            "identity (e.g. {key: 'APP-CAISSE'} without its type) is completed when exactly one "
            "document carries it; several: refusal identity_ambiguous with the candidates."
        )
    )
    path: str | None = Field(
        default=None,
        description=(
            "Never needed: the location is computed from the document type and identity. Refused "
            "for a "
            "document type whose path is fixed (all document types today)."
        ),
    )
    # Plage de lignes (ticket 4a4d7d86) : un fichier du code d'une source se lit par
    # morceaux quand il dépasse la taille d'une réponse. Arguments de read_document plutôt
    # qu'une primitive de plus (Gael : ne pas « exploser la liste des API »).
    line_start: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Only for document_type 'fichier_source': first line to read (from 1, as "
            "x-ossie-source.line). Refused for the other document types."
        ),
    )
    line_end: int | None = Field(
        default=None,
        ge=1,
        description=("Only for document_type 'fichier_source': last line to read (included)."),
    )


def document_error(exc: DomainError, standard: str = "") -> PrimitiveError:
    """Un refus du registre ou d'un service, pour une primitive de lecture : le code,
    le JSONPath de l'argument en cause, le message et ce qui l'accompagne."""
    [refusal, *_] = translate(exc, base="$", content_path="$", content=None, standard=standard)
    detail = {k: v for k, v in refusal.payload().items() if k != "code"}
    return PrimitiveError(refusal.code, **detail)


def _heavy(doc_type: DocumentType) -> bool:
    """Ticket 04b5a07f : un document de l'espace Contrats (contrat de quelques centaines
    de Ko, schéma, document rédigé) se lit dans un fil, comme à l'écran (cec00d29) ; les
    autres types lisent toujours dans la boucle (changement transversal laissé à Gael)."""
    return doc_type.standard == "contrat"


def resolve_document_type(name: str) -> DocumentType:
    try:
        return get_document_type(name)
    except DocumentError as exc:
        raise document_error(exc) from None


async def require_read(
    ctx: PrimitiveContext, space_id: Any, doc_type: DocumentType, primitive: str
) -> None:
    """La personne derrière l'appelant doit pouvoir lire ce type de document à l'écran, sur
    l'espace visé : celle pour qui l'agent agit, ou celle qui a émis la clé d'API (ticket
    M1 : une clé ne lit jamais plus que son émetteur). Sans elle : refusé."""
    capability = doc_type.read_capability
    scope = space_id if capability in SPACE_SCOPED else None
    holder = ctx.rights_user
    if holder is None or capability not in await load_capabilities(ctx.conn, holder, scope):
        raise PrimitiveError(
            "primitive_forbidden",
            primitive=primitive,
            capability=capability,
            document_type=doc_type.name,
        )


async def _carrying(
    ctx: PrimitiveContext, bv: BranchView, doc_type: DocumentType, identity: dict[str, Any]
) -> list[dict[str, Any]]:
    """Les identités des documents du type qui portent l'identité partielle : par
    l'index des documents (ticket 06171fd3) ; pour un document raw, gardé en base et non
    plus dans le dépôt (ticket 69c297b7), par sa liste."""
    if doc_type.raw_reader is None or doc_type.index_lister is None:
        found = await search.find(ctx.conn, await bv.indexed_view(), doc_type.name, identity)
        return [d.identity for d in found]
    source = identity.get("source")
    if source is not None and not (isinstance(source, str) and is_valid_source_slug(source)):
        return []
    snap = await raw_documents.raw_snapshot(
        ctx.conn,
        bv,
        source,
        everything=doc_type.raw_reader in raw_documents.SPACE_WIDE_READERS,
    )
    query = ListQuery({"source": source} if source is not None else {}, {})
    try:
        items = doc_type.index_lister(snap, query)
    except DOMAIN_ERRORS:
        return []  # source inconnue : aucun document ne porte l'identité
    return [i.identity for i in items if all(i.identity.get(k) == v for k, v in identity.items())]


async def _complete_identity(
    ctx: PrimitiveContext, bv: BranchView, doc_type: DocumentType, identity: dict[str, Any]
) -> dict[str, Any]:
    """Une identité partielle (une clé de cartographie sans son type, par exemple)
    complétée : le seul document du type qui la porte ; aucun, introuvable ; plusieurs,
    refus qui les nomme."""
    found = await _carrying(ctx, bv, doc_type, identity)
    candidates = list({json.dumps(d, sort_keys=True): d for d in found}.values())
    if len(candidates) == 1:
        return dict(candidates[0])
    if not candidates:
        raise PrimitiveError(
            "document_not_found",
            document_type=doc_type.name,
            identity=identity,
            message=(
                f"Aucun document « {doc_type.label} » de cette identité dans la vue {bv.view} "
                "(list_documents, ou view='draft' pour un document du brouillon)."
            ),
        )
    raise PrimitiveError(
        "identity_ambiguous",
        document_type=doc_type.name,
        identity=identity,
        candidates=candidates,
        message=(
            f"Plusieurs documents « {doc_type.label} » portent cette identité partielle : "
            "donnez l'identité complète (candidates)."
        ),
    )


def _view_forbidden(
    doc_type: DocumentType, location: Location, kind: str, action: str
) -> PrimitiveError:
    """Le refus de l'écran (`kind_forbidden`, même genre, même action), rendu à l'agent."""
    return PrimitiveError(
        "kind_forbidden",
        document_type=doc_type.name,
        identity=location.identity,
        kind=kind,
        action=action,
        message=(
            f"Le profil de la personne ne permet pas l'action « {action} » sur « {kind} » : "
            f"ce document « {doc_type.label} » ne se lit pas, à l'écran non plus."
        ),
    )


async def read_document(ctx: PrimitiveContext, args: ReadDocumentArgs) -> dict[str, Any]:
    doc_type = resolve_document_type(args.document_type)
    # Référentiel à usage interne : introuvable pour un agent (ticket a1a25b99).
    guard = internal.guarded(doc_type.name) and not internal.agents_may_see_internal(ctx.caller)
    await require_read(ctx, args.space_id, doc_type, "read_document")
    lines = source_files.LineRange(args.line_start, args.line_end)
    if not doc_type.reads_source_code and (lines.start is not None or lines.end is not None):
        raise PrimitiveError(
            "lines_not_supported",
            document_type=doc_type.name,
            message="line_start / line_end ne servent qu'au type de document fichier_source.",
        )
    bv = await open_branch(ctx, args)
    if doc_type.reads_source_code:
        return await source_files.read_source_file(
            ctx, bv, args.identity, lines, await document_max_bytes(ctx.conn, ctx.state.settings)
        )
    identity = dict(args.identity)
    names = [f.name for f in doc_type.identity]
    partial = identity and all(n in names for n in identity) and len(identity) < len(names)
    if partial and args.path is None and all(_given_value(v) for v in identity.values()):
        identity = await _complete_identity(ctx, bv, doc_type, identity)
    # Droit « voir » par type (ticket 18ccd1a9) : la capacité de lecture ne suffit pas, un
    # profil peut fermer la fiche d'un type à l'écran, et l'agent qui agit pour la personne
    # la lisait quand même ici. Relu à chaque appel, comme à l'écran. Une clé d'API est
    # bornée de même par les droits de la personne qui l'a émise (ticket M1).
    view_refusal = doc_type.view_refusal
    rights = (
        await load_kind_rights(ctx.conn, ctx.rights_user, args.space_id)
        if ctx.rights_user is not None and view_refusal is not None
        else None
    )

    def read(root: Path) -> tuple[Location, Document | None]:
        try:
            location = doc_type.locate(root, identity, args.path)
            if guard and internal.hidden(root, doc_type.name, location.identity):
                return location, None
            found = doc_type.store.read(root, location)
        except DOMAIN_ERRORS as exc:
            raise document_error(exc, doc_type.standard) from None
        if found is not None and rights is not None and view_refusal is not None:
            # Contrôlé dans la lecture même du document : sur la vue lue (une relation
            # dépend de ses extrémités dans cette vue), une fois l'identité complétée,
            # et avant que rien du contenu ne sorte. Un document absent garde son
            # « introuvable », comme le 404 de l'écran.
            refused = view_refusal(root, location, rights)
            if refused is not None:
                raise _view_forbidden(doc_type, location, *refused)
        return location, found

    if doc_type.raw_reader is not None:
        location, found = await _read_raw(ctx, bv, doc_type, doc_type.raw_reader, identity, args)
    else:
        location, found = await bv.read(read, offload=_heavy(doc_type))
    if found is None:
        raise PrimitiveError(
            "document_not_found",
            document_type=doc_type.name,
            identity=location.identity,
            message=(
                f"Aucun document « {doc_type.label} » de cette identité dans la vue "
                f"{bv.view} (list_documents, ou view='draft' pour un document du brouillon)."
            ),
            **({"expected_path": location.path} if location.path else {}),
        )
    return {
        "view": bv.view,
        "document_type": doc_type.name,
        "identity": location.identity,
        "path": found.path,
        "version": found.version,
        "unpublished": _unpublished(bv, found.path),
        "content": found.content,
    }


async def _read_raw(
    ctx: PrimitiveContext,
    bv: BranchView,
    doc_type: DocumentType,
    reader: RawReader,
    identity: dict[str, Any],
    args: ReadDocumentArgs,
) -> tuple[Location, Document | None]:
    """Un document raw, lu en base (ticket 69c297b7) : l'emplacement se calcule comme
    pour tout document (l'identité donne le chemin, aucun fichier n'est lu)."""
    try:
        location = doc_type.locate(None, identity, args.path)
        return location, await reader(ctx.conn, bv, location)
    except DOMAIN_ERRORS as exc:
        raise document_error(exc, doc_type.standard) from None


def _unpublished(bv: BranchView, path: str) -> bool:
    """Vrai pour un fichier du brouillon de la personne ; jamais pour un fichier raw
    pris en base (raw est par espace, ticket 69c297b7 : même réponse en `draft` et en
    vue publiée)."""
    return bv.unpublished(path) and not raw_documents.from_database(path)


def _given_value(value: Any) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


# --- list_documents -----------------------------------------------------------------------

MAX_LISTED = 200


class ListDocumentsArgs(BranchArgs):
    document_type: str = Field(
        description="Document type of the documents (list_document_types), e.g. 'carto_objet'."
    )
    identity: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Identity fields of the document type as partial filters (exact value), e.g. "
            "{type: 'application'} for carto_objet, {referentiel: 'pays'} for "
            "referentiel_valeur."
        ),
    )
    search: str | None = Field(
        default=None,
        description=(
            "Part of the name or identity (case and accents ignored); for a reference-list "
            "value, of any of its simple properties."
        ),
    )
    filters: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "The document type's own filters, as list_document_types declares them "
            "('list_filters'), "
            "e.g. {source: 'APP-CAISSE'} or {nature: 'relation'} for carto_objet."
        ),
    )
    limit: int = Field(default=50, ge=1, le=MAX_LISTED, description="Maximum documents returned.")
    offset: int = Field(default=0, ge=0, description="Documents to skip (for the next page).")


def fold(text: str) -> str:
    """Sans casse ni accents : « Écrit » et « ecrit » se rejoignent."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _unknown_filter(where: str, name: str, expected: list[str]) -> PrimitiveError:
    # Le nom exact proposé (08/12/2026) : `target` → `cible`.
    hint, close = did_you_mean(name, expected)
    return PrimitiveError(
        "list_filter_unknown",
        path=where,
        message=(
            f"« {name} » n'est pas un filtre de ce type de document.{hint} Filtres possibles : "
            f"{', '.join(expected) or 'aucun'}."
        ),
        received=name,
        expected=expected,
        **({"suggestions": close} if close else {}),
    )


def _check_filter(declared: ListFilter, value: Any) -> None:
    where = f"$.filters.{declared.name}"
    if declared.type == "object":
        ok = isinstance(value, dict)
    else:
        ok = isinstance(value, str) and bool(value.strip())
    if ok and declared.choices and value not in declared.choices:
        ok = False
    if not ok:
        expected = list(declared.choices) or declared.type
        raise PrimitiveError(
            "list_filter_invalid",
            path=where,
            message=f"Valeur invalide pour le filtre « {declared.name} ».",
            received=value,
            expected=expected,
        )


def _query(doc_type: DocumentType, args: ListDocumentsArgs) -> ListQuery:
    """Les filtres, contrôlés : champs d'identité du type de document, filtres qu'il déclare."""
    names = [f.name for f in doc_type.identity]
    for name in args.identity:
        if name not in names:
            raise _unknown_filter(f"$.identity.{name}", name, names)
    declared = {f.name: f for f in doc_type.list_filters}
    for name, value in args.filters.items():
        if name not in declared:
            raise _unknown_filter(f"$.filters.{name}", name, list(declared))
        _check_filter(declared[name], value)
    return ListQuery(args.identity, args.filters)


def _matches(item: Item, identity: dict[str, Any], needle: str) -> bool:
    if any(item.identity.get(k) != v for k, v in identity.items()):
        return False
    if not needle:
        return True
    shown = " ".join(str(v) for v in item.identity.values())
    return needle in fold(f"{item.name} {shown} {item.text}")


def _listed(
    doc_type: DocumentType, bv: BranchView, root: Path | None, item: Item
) -> dict[str, Any]:
    version = item.version
    if version is None and root is not None:
        file = root / item.path
        version = git_blob_sha(file.read_bytes()) if file.is_file() else None
    out: dict[str, Any] = {
        "document_type": doc_type.name,
        "identity": item.identity,
        "name": item.name,
        "path": item.path,
        "version": version,
    }
    # Même marque qu'à la lecture, pour tout type : un fichier raw est pris en base (types
    # raw, copie d'un contrat ou d'un document marqué depuis raw — ticket fe9b62bd), jamais
    # `unpublished`, même s'il en reste une copie dans le dépôt (d'avant la bascule,
    # ticket 1e5b3664).
    if any(_unpublished(bv, p) for p in (item.path, *item.related)):
        out["unpublished"] = True
    if item.changes_under is not None:
        out["unpublished_changes"] = bv.unpublished_under(item.changes_under)
    return {**out, **item.summary}


async def list_documents(ctx: PrimitiveContext, args: ListDocumentsArgs) -> dict[str, Any]:
    doc_type = resolve_document_type(args.document_type)
    query = _query(doc_type, args)
    await require_read(ctx, args.space_id, doc_type, "list_documents")
    bv = await open_branch(ctx, args)
    needle = fold(args.search.strip()) if args.search else ""
    # Référentiels à usage interne : absents des listes pour un agent (ticket a1a25b99).
    # Lus dans l'index quand la liste en vient, dans les fichiers sinon.
    guard = internal.guarded(doc_type.name) and not internal.agents_may_see_internal(ctx.caller)
    # Droit « voir » par type (décision de Gael du 11/12/2026, ticket 8200bc31) : la liste
    # que l'écran montre à la personne, relue à chaque appel. Une clé d'API : celle que
    # l'écran montre à la personne qui l'a émise (ticket M1).
    list_view = doc_type.list_view
    rights = (
        await load_kind_rights(ctx.conn, ctx.rights_user, args.space_id)
        if ctx.rights_user is not None and list_view is not None
        else None
    )
    # Ce que la liste ajoute depuis la base (ticket 1744d1c0), lu une fois pour tout
    # l'appel, quel que soit le chemin de la liste et le nombre d'éléments.
    complement = doc_type.list_complement
    loaded = (
        await complement.load(ctx.conn, bv.space.id, bv.branch.id)
        if complement is not None
        else None
    )

    def page_of(
        items: list[Item], root: Path | None, hidden: set[str], facts: Mapping[str, Any]
    ) -> dict[str, Any]:
        if complement is not None:
            items = complement.apply(loaded, items)
        matching = [
            i
            for i in items
            if _matches(i, args.identity, needle) and i.identity.get("referentiel") not in hidden
        ]
        page = matching[args.offset : args.offset + args.limit]
        # Décompte du type de document (ticket 59ccd341) : sur tous les éléments retenus.
        tally = doc_type.list_tally(query, matching, facts) if doc_type.list_tally else {}
        return {
            "total": len(matching),
            "has_more": args.offset + len(page) < len(matching),
            "documents": [_listed(doc_type, bv, root, item) for item in page],
            **tally,
        }

    if doc_type.reads_source_code:
        # Les fichiers du clone d'une source (ticket 4a4d7d86) : ni index ni dépôt.
        code_items, code_facts = await source_files.list_source_files(ctx, bv, query)
        matching = [i for i in code_items if _matches(i, args.identity, needle)]
        page = matching[args.offset : args.offset + args.limit]
        return {
            "view": bv.view,
            "document_type": doc_type.name,
            "total": len(matching),
            "has_more": args.offset + len(page) < len(matching),
            "documents": [
                {
                    "document_type": doc_type.name,
                    "identity": i.identity,
                    "name": i.name,
                    "path": i.path,
                    **i.summary,
                }
                for i in page
            ],
            **code_facts,
        }

    if doc_type.index_lister is not None:
        # La recherche passe par l'index (ticket 06171fd3) : sans parcourir le dépôt.
        index_lister = doc_type.index_lister
        key = await bv.indexed_view()
        # Une recherche qui n'en consulte qu'une partie ne lit qu'elle (ticket 35cfae90).
        part = (
            await doc_type.index_snapshot(ctx.conn, key, query)
            if doc_type.index_snapshot is not None
            else None
        )
        snap = (
            part
            if part is not None
            else await search.snapshot(
                ctx.conn, key, doc_type.index_types, facts_prefix=doc_type.index_facts
            )
        )
        if doc_type.index_raw:
            # Raw en base, par espace (ticket 69c297b7) : plus dans le dépôt.
            snap = await raw_documents.with_space_raw(
                ctx.conn,
                bv.space.id,
                snap,
                everything=doc_type.raw_reader in raw_documents.SPACE_WIDE_READERS,
            )
        try:
            items = index_lister(snap, query)
        except DOMAIN_ERRORS as exc:
            raise document_error(exc, doc_type.standard) from None
        facts = list_facts(items)
        if list_view is not None and rights is not None:
            items = list_view(snap, None, items, rights)
        hidden = internal.internal_names_indexed(snap.files) if guard else set()
        listed = page_of(items, None, hidden, facts)
        return {"view": bv.view, "document_type": doc_type.name, **listed}

    # Sans liste par l'index, celle des fichiers : tout type en a l'une ou l'autre (un
    # type qui lit raw n'a que celle de l'index, raw vivant en base).
    lister = doc_type.lister
    assert lister is not None, doc_type.name

    def read(root: Path) -> dict[str, Any]:
        try:
            items = lister(root, query)
        except DOMAIN_ERRORS as exc:
            raise document_error(exc, doc_type.standard) from None
        facts = list_facts(items)
        if list_view is not None and rights is not None:
            items = list_view(None, root, items, rights)
        return page_of(items, root, internal.internal_names(root) if guard else set(), facts)

    found = await bv.read(read, offload=_heavy(doc_type))
    return {"view": bv.view, "document_type": doc_type.name, **found}
