"""Primitives MCP communes d'écriture : `write_documents` et `patch_document` (epic
« Primitives MCP — écriture commune par type de document », ticket 10cc4ed6).

Une seule façon d'écrire dans un espace, quel que soit le domaine (Gael : « n'explosons
pas la liste des API ») : chaque document porte son **type de document** et son **identité** ; le
registre (`document_types.py`) en déduit l'emplacement — l'agent n'a pas son mot à dire — et
désigne le validateur, c'est-à-dire **le service de l'écran**. Évolution des deux
primitives de la cartographie du ticket d4723be3, généralisées à tous les types de document.

- `write_documents` : une liste de documents, appliquée **en tout ou rien**, en un seul
  enregistrement dans le brouillon de la personne (jamais publié). Document absent →
  création (sans version) ; présent → remplacement complet (version obligatoire) ;
  `delete: true` → suppression (version obligatoire). L'ordre est libre : une relation
  peut viser un objet créé plus loin dans la liste, une suppression accompagner celle
  des relations qui utilisent l'objet (les refusés sont rejoués tant qu'un passage en
  fait aboutir un). Un document identique à l'existant ne change rien (rejeu).
- `patch_document` : des opérations `set` / `add` / `remove` sur un document, par
  JSONPath (YAML/JSON) ou XPath (BPMN), selon la syntaxe que déclare son type de document ; le
  document modifié est revalidé en entier par le service.

Règles communes : réservées à un agent connecté pour une personne (`person_only`),
dans son brouillon, `branch` absent ou `draft`. Chaque document exige la capacité de
son type de document (celle de l'écran), sur l'espace visé. **Aucune règle de domaine n'est
écrite ici** : tout passe par les validateurs du registre. Au moindre refus, rien
n'est écrit et toutes les erreurs sont rendues (`write_refused`), chacune avec son
JSONPath dans la requête et, pour une erreur de forme, `aide`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.app_settings.service import document_max_bytes
from ossie_studio.authz.catalog import SPACE_SCOPED
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE, KindRights
from ossie_studio.cartographie.key_counters import loop_counters
from ossie_studio.cartographie.key_generation import generation_scope
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.owner import owner_reads_scope
from ossie_studio.doc_index.queue import WRITE_BATCH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.mcp_surface import internal_referentiels as internal
from ossie_studio.mcp_surface.branch import BranchArgs, BranchView, open_branch
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError, agent_name
from ossie_studio.mcp_surface.doc_paths import (
    MAX_PATH_LENGTH,
    Operation,
    PathError,
    apply_json,
    apply_xml,
)
from ossie_studio.mcp_surface.document_type_base import DocumentError, Location
from ossie_studio.mcp_surface.document_type_stores import read_only
from ossie_studio.mcp_surface.document_types import DocumentType, get_document_type
from ossie_studio.mcp_surface.write_errors import (
    DOMAIN_ERRORS,
    Refusal,
    Refused,
    aide_standard,
    jsonpath,
    translate,
)
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

MAX_DOCUMENTS = 500
MAX_OPERATIONS = 200

# --- Arguments --------------------------------------------------------------------------


class DocumentArg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_type: str = Field(
        description="Document type of the document (list_document_types), e.g. 'carto_objet'."
    )
    identity: dict[str, Any] = Field(
        description=(
            "Identity fields the document type requires, e.g. {type: 'application', key: "
            "'APP-CAISSE'} "
            "for carto_objet. The system computes the document's location from them."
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
    version: str | None = Field(
        default=None,
        description=(
            "Version of the existing document (read_document): required to replace or "
            "delete it, absent to create it."
        ),
    )
    content: Any = Field(
        default=None,
        description=(
            "The whole document as it is stored: an object (YAML/JSON) or, for a BPMN "
            "process, the XML text. Its format: describe_standard."
        ),
    )
    delete: bool = Field(default=False, description="True to delete the document (destructive).")


class WriteDocumentsArgs(BranchArgs):
    message: str = Field(
        min_length=1, max_length=200, description="What this change is, for the draft history."
    )
    documents: list[DocumentArg] = Field(
        min_length=1,
        max_length=MAX_DOCUMENTS,
        description="Documents to create, replace or delete, applied all together or not at all.",
    )


class OperationArg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["set", "add", "remove"] = Field(
        description=(
            "set: replace an existing node; add: add an absent member, insert in an array, add "
            "an XML child element or absent attribute; remove: remove an existing node."
        )
    )
    path: str = Field(
        max_length=MAX_PATH_LENGTH,
        description=(
            "JSONPath (RFC 9535 singular query, e.g. '$.proprietes.volume_jour') or, for a "
            "BPMN process, XPath (e.g. \"//bpmn:task[@id='Task_1']/@name\"). Exactly one node."
        ),
    )
    value: Any = Field(
        default=None,
        description=(
            "New value. For XPath: an XML fragment for an element; for an attribute or a text, "
            "a string (a number is written as is; a missing value, a boolean, a list or an "
            "object is refused, and so is a character XML does not allow, such as a control "
            "character: write_xpath_value_invalid). Not needed for remove. A comment or a "
            "processing instruction can only be removed."
        ),
    )


class PatchDocumentArgs(BranchArgs):
    document_type: str = Field(description="Document type of the document (list_document_types).")
    identity: dict[str, Any] = Field(description="Identity fields the document type requires.")
    path: str | None = Field(default=None, description="Never needed (see write_documents).")
    version: str = Field(description="Version of the document, from read_document.")
    operations: list[OperationArg] = Field(min_length=1, max_length=MAX_OPERATIONS)
    message: str | None = Field(
        default=None, max_length=200, description="What this change is, for the draft history."
    )


# --- Droits -----------------------------------------------------------------------------


async def _kind_rights(ctx: PrimitiveContext, space_id: Any) -> KindRights:
    """Les droits par genre de la personne sur l'espace visé (ticket e33f145d)."""
    if ctx.user is None:  # `_open` refusera : aucune écriture sans personne
        return KindRights()
    return await load_kind_rights(ctx.conn, ctx.user, space_id)


async def _reads_cartographie(ctx: PrimitiveContext, space_id: Any) -> bool:
    """La personne lit la cartographie de l'espace visé : sinon le propriétaire d'un contrat
    ne peut être que gardé ou retiré, comme à l'écran (ticket 518727da)."""
    assert ctx.user is not None  # après `_capability_refusals`, qui l'exige aussi
    return "cartographie:read" in await load_capabilities(ctx.conn, ctx.user, space_id)


# Ce que fait une étape de `write_documents`, en action des droits par genre.
_STEP_ACTIONS = {"created": CREATE, "replaced": UPDATE, "deleted": DELETE}


def _kind_refusal(where: str, doc_type: DocumentType, kind: str, action: str) -> Refusal:
    return Refusal(
        where,
        "kind_forbidden",
        f"Le profil de la personne ne permet pas l'action « {action} » sur « {kind} » "
        f"(document « {doc_type.label} ») : tout le lot est refusé.",
        extra={"kind": kind, "action": action},
    )


def _kind_check(
    root: Path, doc_type: DocumentType, identity: dict[str, Any], action: str, rights: KindRights
) -> tuple[str, str] | None:
    """(clé, action) refusée par les droits par genre, ou None. Mêmes contrôles que l'API
    (« Le MCP applique les mêmes contrôles que l'API », ticket e33f145d)."""
    if doc_type.kind_of is None:
        return None
    kind = doc_type.kind_of(root, identity)
    action = doc_type.kind_action(action)
    return None if rights.allows(kind, action) else (kind, action)


async def _capability_refusals(
    ctx: PrimitiveContext,
    space_id: Any,
    entries: list[tuple[str, str]],
    rights: KindRights | None = None,
) -> dict[str, Refusal]:
    """Les entrées (chemin dans la requête, type de document) dont le type est inconnu ou dont la
    personne n'a pas la capacité (celle de l'écran, sur l'espace visé)."""
    assert ctx.user is not None
    scoped = await load_capabilities(ctx.conn, ctx.user, space_id)
    unscoped = await load_capabilities(ctx.conn, ctx.user, None)
    out: dict[str, Refusal] = {}
    for base, name in entries:
        try:
            doc_type = get_document_type(name)
        except DocumentError as exc:
            out[base] = translate(exc, base=base, content_path=base, content=None, standard="")[0]
            continue
        if not doc_type.writable:
            # Type de document en lecture seule (ticket 56f3784a) : le refus nomme l'action qui le
            # produit.
            [refusal] = translate(
                read_only(doc_type.label, doc_type.produced_by, doc_type.read_only_reason),
                base=base,
                content_path=base,
                content=None,
                standard=doc_type.standard,
            )
            refusal.aide = aide_standard(doc_type.standard)
            out[base] = refusal
            continue
        caps = scoped if doc_type.capability in SPACE_SCOPED else unscoped
        if doc_type.kind_of is not None and rights is not None and rights.any_named():
            # Un réglage par genre peut donner l'écriture d'un type sans la capacité
            # (ticket e33f145d) : le contrôle se fait document par document (`_kind_check`),
            # dont le repli est cette même capacité. Sans réglage, le refus d'avant.
            continue
        if doc_type.capability not in caps:
            out[base] = Refusal(
                jsonpath(base, "document_type"),
                "document_type_forbidden",
                f"Écrire un document « {doc_type.label} » demande la capacité "
                f"{doc_type.capability}, "
                "que la personne n'a pas sur cet espace : tout le lot est refusé.",
                extra={"capability": doc_type.capability},
            )
    return out


# --- Commun -----------------------------------------------------------------------------


async def _open(ctx: PrimitiveContext, args: BranchArgs) -> BranchView:
    if ctx.user is None:  # seconde barrière derrière le catalogue
        raise PrimitiveError("draft_requires_person")
    return await open_branch(ctx, args, write=True)


async def _commit(
    ctx: PrimitiveContext, bv: BranchView, message: str, fn: Callable[[Path], Any]
) -> tuple[Any, str | None]:
    assert ctx.user is not None
    results: list[Any] = []
    try:
        revision = await bv.workdir.commit_to_branch(
            bv.space.id,
            bv.branch.git_ref,
            bv.space.repo_url,
            bv.username,
            bv.token,
            ctx.user.email,
            ctx.user.email,
            f"{message} (via l'agent {agent_name(ctx)})",
            lambda root: results.append(fn(root)),
            # Tickets 04b5a07f et ccbb8cdc : un lot de l'agent (contrat de quelques
            # centaines de Ko, objets dont les champs calculés s'évaluent dans le processus
            # isolé) s'écrit dans un fil, sous le verrou de la vue : la boucle du serveur
            # continue de servir les autres requêtes.
            offload=True,
        )
    except Refused as exc:
        raise PrimitiveError(
            "write_refused",
            written=False,
            errors=[r.payload() for r in exc.refusals],
            warnings=exc.warnings,
        ) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return results[-1], revision


def _stale(where: str, given: str | None, current: str) -> Refusal:
    if not given:
        return Refusal(
            where,
            "write_exists",
            "Ce document existe déjà : donner sa version (read_document) pour le remplacer.",
            extra={"current_version": current},
        )
    return Refusal(
        where,
        "write_version_stale",
        f"La version {given} n'est plus celle du document ({current}) : il a changé depuis la "
        "lecture. Le relire avant de l'écrire.",
        expected=current,
        received=given,
        extra={"current_version": current},
    )


def _not_found(where: str, doc_type: DocumentType, location: Location, hint: str = "") -> Refusal:
    return Refusal(
        where,
        "write_not_found",
        f"Aucun document « {doc_type.label} » d'identité "
        f"{json.dumps(location.identity, ensure_ascii=False)}{hint}.",
    )


def _same_content(current: Any, wanted: Any) -> bool:
    return bool(current == wanted)


def _size(root: Path, doc_type: DocumentType, identity: dict[str, Any]) -> int:
    """La taille d'un document tel qu'il est écrit : son fichier, ou pour une valeur de
    référentiel la valeur seule (jamais le fichier des valeurs entier)."""
    location = doc_type.locate(root, identity)
    found = doc_type.store.read(root, location)
    if found is None:
        return 0
    if location.entry is not None:
        text = json.dumps(found.content, ensure_ascii=False, sort_keys=True, indent=2)
        return len(text.encode("utf-8"))
    return len((root / found.path).read_bytes())


def _too_large(where: str, doc_type: DocumentType, size: int, limit: int) -> Refusal:
    return Refusal(
        where,
        "write_document_too_large",
        f"Ce document « {doc_type.label} » fait {size} octets une fois écrit ; la limite est de "
        f"{limit} octets par document.",
        aide=aide_standard(doc_type.standard),
        extra={"size": size, "limit": limit},
    )


# --- write_documents --------------------------------------------------------------------


@dataclass
class _Step:
    index: int
    doc_type: DocumentType
    location: Location
    content: Any  # None : suppression
    action: Literal["created", "replaced", "deleted", "unchanged"]
    warnings: list[str]

    @property
    def base(self) -> str:
        return f"$.documents[{self.index}]"


class _StepRefused(Exception):
    def __init__(self, refusals: list[Refusal], *, final: bool = False) -> None:
        super().__init__("refused")
        self.refusals = refusals
        self.final = final  # rien à attendre d'un nouveau passage (document trop grand)


def _identity_key(doc: DocumentArg) -> str:
    return json.dumps(
        [doc.document_type, doc.identity], sort_keys=True, default=str, ensure_ascii=False
    )


def _duplicates(args: WriteDocumentsArgs, skipped: set[int]) -> list[Refusal]:
    seen: dict[str, int] = {}
    out = []
    for i, doc in enumerate(args.documents):
        if i in skipped or _generated(doc):
            continue
        key = _identity_key(doc)
        if key in seen:
            out.append(
                Refusal(
                    f"$.documents[{i}]",
                    "write_document_duplicate",
                    f"Ce document apparaît déjà en $.documents[{seen[key]}] ; un document ne "
                    "figure qu'une fois dans la liste.",
                )
            )
        else:
            seen[key] = i
    return out


def _generated(doc: DocumentArg) -> list[str]:
    """Les champs d'identité que le service calculera (la clé d'un objet d'un type à
    identifiant généré, ticket bf0709ed) : deux créations sans clé ne sont pas en double."""
    try:
        return get_document_type(doc.document_type).missing_generated(doc.identity)
    except DocumentError:
        return []


def _not_generated(base: str, doc_type: DocumentType, names: list[str]) -> Refusal:
    shown = ", ".join(names)
    return Refusal(
        jsonpath(base, "identity"),
        "write_identity_invalid",
        f"Le champ « {shown} » ne s'omet qu'à la création d'un document « {doc_type.label} » "
        "(le service le calcule) : pour remplacer ou supprimer un document, le donner.",
    )


def _play(root: Path, index: int, doc: DocumentArg, limit: int, rights: KindRights) -> _Step:
    """Prépare et joue un document : emplacement, état actuel, version, puis le
    validateur. Lève _StepRefused (refus de forme ou de version) ou un refus de
    service (DOMAIN_ERRORS). Une création peut omettre un champ d'identité que le service
    calcule (ticket bf0709ed) : le validateur l'ajoute à l'identité de l'emplacement."""
    base = f"$.documents[{index}]"
    doc_type = get_document_type(doc.document_type)
    location = doc_type.locate(root, doc.identity, doc.path, creating=True)
    generated = doc_type.missing_generated(doc.identity)
    if generated and (doc.delete or doc.version):
        raise _StepRefused([_not_generated(base, doc_type, generated)], final=True)
    current = doc_type.store.read(root, location)
    refusals: list[Refusal] = []
    step = _decide(doc_type, location, current, doc, base, refusals)
    if step is None:
        raise _StepRefused(refusals)
    step.index = index
    action = _STEP_ACTIONS.get(step.action)
    denied = _kind_check(root, doc_type, location.identity, action, rights) if action else None
    if denied is not None:
        raise _StepRefused([_kind_refusal(base, doc_type, *denied)], final=True)
    if step.action == "deleted":
        doc_type.store.delete(root, location)
    elif step.action != "unchanged":
        step.warnings = doc_type.store.write(
            root, location, step.content, create=step.action == "created"
        )
        size = _size(root, doc_type, location.identity)
        if size > limit:
            raise _StepRefused([_too_large(base, doc_type, size, limit)], final=True)
    return step


def _decide(
    doc_type: DocumentType,
    location: Location,
    current: Any,
    doc: DocumentArg,
    base: str,
    refusals: list[Refusal],
) -> _Step | None:
    if doc.delete:
        if doc.content is not None:
            refusals.append(
                Refusal(
                    jsonpath(base, "content"),
                    "write_content_invalid",
                    "Une suppression ne porte pas de contenu : seulement l'identité et la version.",
                )
            )
        elif current is None:
            refusals.append(_not_found(jsonpath(base, "identity"), doc_type, location))
        elif doc.version != current.version:
            refusals.append(_stale(jsonpath(base, "version"), doc.version, current.version))
        else:
            return _Step(0, doc_type, location, None, "deleted", [])
        return None
    if doc.content is None:
        refusals.append(
            Refusal(
                jsonpath(base, "content"),
                "write_content_invalid",
                "Le contenu du document est obligatoire (ou delete: true pour le supprimer).",
                aide=aide_standard(doc_type.standard),
            )
        )
        return None
    if current is None:
        if doc.version:
            refusals.append(
                _not_found(
                    jsonpath(base, "version"),
                    doc_type,
                    location,
                    " : une version est donnée mais le document n'existe pas (sans version, il est"
                    " créé)",
                )
            )
            return None
        return _Step(0, doc_type, location, doc.content, "created", [])
    if _same_content(current.content, doc.content):
        return _Step(0, doc_type, location, doc.content, "unchanged", [])
    if doc.version != current.version:
        refusals.append(_stale(jsonpath(base, "version"), doc.version, current.version))
        return None
    return _Step(0, doc_type, location, doc.content, "replaced", [])


def _apply(
    root: Path, args: WriteDocumentsArgs, skipped: set[int], limit: int, rights: KindRights
) -> list[_Step]:
    """Joue les documents ; rejoue les refusés tant qu'un passage en fait aboutir un
    (ordre libre dans la liste : une relation avant l'objet qu'elle vise, une valeur
    avant le modèle de son référentiel). Ce qui reste refusé est traduit, et rien
    n'est écrit."""
    pending = [i for i in range(len(args.documents)) if i not in skipped]
    done: dict[int, _Step] = {}
    failures: dict[int, Exception] = {}
    final: list[int] = []
    while pending:
        progressed = False
        still: list[int] = []
        for i in pending:
            try:
                done[i] = _play(root, i, args.documents[i], limit, rights)
            except _StepRefused as exc:
                failures[i] = exc
                if exc.final:
                    final.append(i)
                else:
                    still.append(i)
            except DOMAIN_ERRORS as exc:
                failures[i] = exc
                still.append(i)
            else:
                failures.pop(i, None)
                progressed = True
        pending = still
        if not progressed:
            break
    if pending or final:
        space = read_cartographie(root)
        refusals: list[Refusal] = []
        for i in sorted([*pending, *final]):
            failure = failures[i]
            if isinstance(failure, _StepRefused):
                refusals.extend(failure.refusals)
                continue
            doc = args.documents[i]
            base = f"$.documents[{i}]"
            refusals.extend(
                translate(
                    failure,  # type: ignore[arg-type]
                    base=base,
                    content_path=f"{base}.content",
                    content=doc.content,
                    standard=_standard(doc.document_type),
                    space=space,
                )
            )
        raise Refused(refusals)
    return [done[i] for i in sorted(done)]


def _internal_refusals(root: Path, args: WriteDocumentsArgs, skipped: set[int]) -> list[Refusal]:
    """Les documents qui visent un référentiel à usage interne, ou qui en rendent un interne :
    refusés à un agent, comme tout le lot (ticket a1a25b99)."""
    out: list[Refusal] = []
    for i, doc in enumerate(args.documents):
        if i in skipped or not internal.guarded(doc.document_type):
            continue
        if internal.hidden(root, doc.document_type, doc.identity) or (
            not doc.delete and internal.makes_internal(doc.document_type, doc.content)
        ):
            out.append(internal.refusal(f"$.documents[{i}]", doc.document_type, doc.identity))
    return out


def _standard(type_name: str) -> str:
    try:
        return get_document_type(type_name).standard
    except DocumentError:
        return ""


async def write_documents(ctx: PrimitiveContext, args: WriteDocumentsArgs) -> dict[str, Any]:
    entries = [(f"$.documents[{i}]", d.document_type) for i, d in enumerate(args.documents)]
    rights = await _kind_rights(ctx, args.space_id)
    forbidden = await _capability_refusals(ctx, args.space_id, entries, rights)
    limit = await document_max_bytes(ctx.conn, ctx.state.settings)
    bv = await _open(ctx, args)
    skipped = {i for i, (base, _k) in enumerate(entries) if base in forbidden}

    guard = not internal.agents_may_see_internal(ctx.caller)

    def write(root: Path) -> dict[str, Any]:
        refusals = list(forbidden.values()) + _duplicates(args, skipped)
        if guard:
            refusals += _internal_refusals(root, args, skipped)
        if refusals:
            raise Refused(sorted(refusals, key=lambda r: _order(r.path)))
        steps = _apply(root, args, skipped, limit, rights)
        documents = []
        warnings = []
        for step in steps:
            item: dict[str, Any] = {
                "document_type": step.doc_type.name,
                "identity": step.location.identity,
                "action": step.action,
            }
            if step.action == "deleted":
                item["path"] = step.location.path
            else:
                location = step.doc_type.locate(root, step.location.identity)
                found = step.doc_type.store.read(root, location)
                # Le fichier où le document se trouve après l'écriture (un dataset passé
                # en non consultable change de fichier).
                item["path"] = found.path if found else location.path
                item["version"] = found.version if found else None
            documents.append(item)
            warnings += [{"document": step.base, "message": w} for w in step.warnings]
        return {"documents": documents, "warnings": warnings}

    # Les compteurs de `sequence` et ce que `object()` peut lire, pour une création sans clé
    # d'un objet d'un type à identifiant généré (ticket bf0709ed) ; rien d'autre ne s'en sert.
    reads = await _reads_cartographie(ctx, bv.space.id)
    with (
        generation_scope(loop_counters(ctx.state.pool, bv.space.id), rights),
        owner_reads_scope(reads),
    ):
        result, revision = await _commit(ctx, bv, args.message.strip(), write)
    changed = [d["path"] for d in result["documents"] if d["action"] != "unchanged"]
    if revision and len(args.documents) > 1 and ctx.user is not None:
        # Fin d'une modification en masse (un lot) : une passe de validation est demandée
        # pour le brouillon de la personne (enabler 6b171b74).
        await request_pass(ctx.conn, ViewKey(bv.space.id, bv.branch.id, ctx.user.id), WRITE_BATCH)
    return {
        "written": True,
        "revision": revision,
        "documents": result["documents"],
        "warnings": result["warnings"],
        "changed_paths": sorted({p for p in changed if p}) if revision else [],
    }


def _order(path: str) -> tuple[int, str]:
    """Les erreurs dans l'ordre de la liste."""
    if path.startswith("$.documents["):
        try:
            return int(path[len("$.documents[") : path.index("]")]), path
        except ValueError:
            pass
    return -1, path


# --- patch_document ---------------------------------------------------------------------


def _operation_refusals(doc_type: DocumentType, args: PatchDocumentArgs) -> list[Refusal]:
    """Forme des opérations, avant de les jouer : JSONPath lisible, champ figé."""
    from ossie_studio.mcp_surface.doc_paths import parse_jsonpath

    refusals = []
    for i, op in enumerate(args.operations):
        where = f"$.operations[{i}].path"
        if doc_type.syntax != "jsonpath":
            continue
        try:
            segments = parse_jsonpath(op.path)
        except PathError as exc:
            refusals.append(
                Refusal(
                    where, exc.code, exc.message, received=op.path, aide=aide_standard("jsonpath")
                )
            )
            continue
        top = f"$.{segments[0]}"
        if top in doc_type.identity_paths:
            refusals.append(
                Refusal(
                    where,
                    "write_identity_frozen",
                    f"{segments[0]} porte l'identité d'un document « {doc_type.label} » : une "
                    "identité ne change jamais. Pour en changer, créer le nouveau document et "
                    "supprimer l'ancien dans le même lot (write_documents).",
                    received=op.path,
                )
            )
        elif top in doc_type.frozen:
            refusals.append(
                Refusal(
                    where,
                    "write_field_frozen",
                    f"{segments[0]} est figé pour un document « {doc_type.label} » : "
                    f"{', '.join(doc_type.frozen)} ne changent pas.",
                    received=op.path,
                )
            )
    return refusals


async def patch_document(ctx: PrimitiveContext, args: PatchDocumentArgs) -> dict[str, Any]:
    rights = await _kind_rights(ctx, args.space_id)
    forbidden = await _capability_refusals(ctx, args.space_id, [("$", args.document_type)], rights)
    if forbidden:
        raise PrimitiveError(
            "write_refused",
            written=False,
            errors=[r.payload() for r in forbidden.values()],
            warnings=[],
        )
    doc_type = get_document_type(args.document_type)
    limit = await document_max_bytes(ctx.conn, ctx.state.settings)
    bv = await _open(ctx, args)
    operations = [Operation(o.op, o.path, o.value) for o in args.operations]
    guard = internal.guarded(doc_type.name) and not internal.agents_may_see_internal(ctx.caller)

    def write(root: Path) -> dict[str, Any]:
        if guard and internal.hidden(root, doc_type.name, args.identity):
            raise Refused([internal.refusal("$", doc_type.name, args.identity)])
        try:
            location = doc_type.locate(root, args.identity, args.path)
            current = doc_type.store.read(root, location)
        except DOMAIN_ERRORS as exc:
            raise Refused(
                translate(exc, base="$", content_path="$", content=None, standard=doc_type.standard)
            ) from None
        if current is None:
            raise Refused([_not_found("$.identity", doc_type, location)])
        if args.version != current.version:
            raise Refused([_stale("$.version", args.version, current.version)])
        denied = _kind_check(root, doc_type, location.identity, UPDATE, rights)
        if denied is not None:
            raise Refused([_kind_refusal("$", doc_type, *denied)])
        refusals = _operation_refusals(doc_type, args)
        if refusals:
            raise Refused(refusals)
        try:
            changed = (
                apply_xml(current.content, operations)
                if doc_type.syntax == "xpath"
                else apply_json(current.content, operations)
            )
        except PathError as exc:
            standard = "xpath" if doc_type.syntax == "xpath" else "jsonpath"
            raise Refused(
                [
                    Refusal(
                        f"$.operations[{exc.index}].path" if exc.index >= 0 else "$",
                        exc.code,
                        exc.message,
                        received=args.operations[exc.index].path if exc.index >= 0 else None,
                        aide=aide_standard(standard),
                    )
                ]
            ) from None
        if guard and internal.makes_internal(doc_type.name, changed):
            raise Refused([internal.refusal("$", doc_type.name, args.identity)])
        if _same_content(current.content, changed):
            return {
                "path": location.path,
                "version": current.version,
                "warnings": [],
                "changed": False,
            }
        try:
            warnings = doc_type.store.write(root, location, changed, create=False)
        except DOMAIN_ERRORS as exc:
            space = read_cartographie(root)
            raise Refused(
                translate(
                    exc,
                    base="$",
                    content_path="$",
                    content=changed,
                    standard=doc_type.standard,
                    space=space,
                )
            ) from None
        size = _size(root, doc_type, args.identity)
        if size > limit:
            raise Refused([_too_large("$", doc_type, size, limit)])
        found = doc_type.store.read(root, doc_type.locate(root, args.identity))
        return {
            "path": found.path if found else location.path,
            "version": found.version if found else None,
            "warnings": [{"document": "$", "message": w} for w in warnings],
            "changed": True,
        }

    label = json.dumps(args.identity, ensure_ascii=False)
    message = (args.message or "").strip() or f"modifie {doc_type.label} {label}"
    with owner_reads_scope(await _reads_cartographie(ctx, bv.space.id)):
        result, revision = await _commit(ctx, bv, message, write)
    return {
        "written": True,
        "revision": revision,
        "document": {
            "document_type": doc_type.name,
            "identity": args.identity,
            "path": result["path"],
            "version": result["version"],
        },
        "warnings": result["warnings"],
        "changed_paths": [result["path"]] if revision and result["changed"] else [],
    }
