"""Préparer la publication d'un brouillon : fusion avec le publié, impacts,
journal de validation.

Service commun à l'écran (routes `api/drafts.py`), à la publication
(`api/publish.py`) et à l'agent (primitives MCP, `mcp_surface/preparation.py`) :
une seule règle métier. Les refus sont ceux de l'écran (`ApiError`, code
nommé et statut).

Fusion : pour chaque objet du brouillon dont la version publiée a bougé, fusion
à trois versions (base, publiée, la sienne). Ce qui se fusionne seul (`auto`,
`text`) est fusionné d'office ; le reste attend une décision de la personne
(choix par propriété, ou sort d'un objet supprimé d'un côté). Une fusion
s'écrit sous le verrou du brouillon.

Décisions (impact vérifié) : elles valent tant que les objets concernés ne changent
plus et partent dans le message du commit ; `via` nomme l'agent qui les a prises
pour la personne (None : la personne elle-même). Un avertissement de validation ne
s'accepte plus (ticket d7139b17) : il informe, une erreur bloque.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import asyncpg
import yaml

from ossie_studio.api.branches import space_credentials
from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.passes import Validation, ValidationBusy, ValidationFailed
from ossie_studio.doc_index.state import ValidationState, view_state
from ossie_studio.doc_index.store import ViewKey, db_view_problems
from ossie_studio.drafts.impacts import Impact, compute_impacts, fingerprint
from ossie_studio.drafts.merge import (
    CONFLICT_MARKER,
    MISSING,
    Conflict,
    ObjectMerge,
    PointerNotFoundError,
    is_structured,
    merge_object,
    parse,
    serialize,
    set_pointer,
)
from ossie_studio.drafts.store import (
    Draft,
    DraftObject,
    db_decisions,
    db_get_draft,
    db_list_object_states,
    db_list_objects,
    db_rebase_object,
    db_set_decision,
)
from ossie_studio.drafts.validation import Finding, LoggedFinding
from ossie_studio.drafts.workdir import DraftWorkdir, ObjectVersions
from ossie_studio.errors import ApiError
from ossie_studio.roundtrip import equal_values
from ossie_studio.sources.draft_changes import is_collected_raw
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

# Fusions qui se font seules ; toute autre sorte attend une décision.
AUTO_KINDS = ("auto", "text")
DELETION_KINDS = ("deleted_upstream", "deleted_in_draft")


def changed_upstream(obj: DraftObject, current: str | None) -> bool:
    """La version publiée de l'objet a-t-elle bougé depuis le début du
    brouillon ? Comparaison **objet par objet** (empreinte de base contre blob
    actuel du même chemin), jamais la tête de branche."""
    return obj.base_blob != current


async def branch_slug(conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    return branch.git_ref


# --- Fusion ---------------------------------------------------------------------------


async def merge_context(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[Draft, list[DraftObject], dict[str, ObjectVersions]]:
    """Le brouillon, ses objets, et pour chacun ses trois versions."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        raise ApiError("draft_object_not_found", status_code=404)
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    objects = await db_list_objects(conn, draft.id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        versions = await workdir.object_versions(
            space_id, branch.git_ref, space.repo_url, username, token, objects
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return draft, objects, versions


def find_object(objects: list[DraftObject], path: str) -> DraftObject:
    for obj in objects:
        if obj.path == path:
            return obj
    raise ApiError("draft_object_not_found", status_code=404, path=path)


def _json(value: Any) -> Any:
    return None if value is MISSING else value


def conflicts_payload(merged: ObjectMerge) -> list[dict[str, Any]]:
    return [
        {
            "pointer": c.pointer,
            "base": _json(c.base),
            "theirs": _json(c.theirs),
            "mine": _json(c.mine),
        }
        for c in merged.conflicts
    ]


def merge_detail(obj: DraftObject, v: ObjectVersions) -> dict[str, Any]:
    """Les trois versions d'un objet du brouillon et la fusion proposée. Sans
    changement côté publié : lecture seule (correspondance des modifications)."""
    upstream = changed_upstream(obj, v.current_blob)
    collected = is_collected_raw(obj.path)
    mine = obj.content
    merged = merge_object(obj.path, v.base, v.theirs, mine) if upstream else None
    shown = merged or merge_object(obj.path, v.base, v.base, mine)
    proposed: Any = None
    if merged is not None and merged.result is not None:
        proposed = parse(obj.path, merged.result) if merged.structured else merged.result.decode()
    return {
        "path": obj.path,
        "state": obj.state,
        "changed_upstream": upstream,
        "readonly": not upstream or collected,
        # Objet raw : lecture seule même en conflit (ticket 173c6ed6).
        "collected": collected,
        "kind": merged.kind if merged else "none",
        "structured": shown.structured,
        "base": _json(shown.base),
        "theirs": _json(merged.theirs if merged else shown.base),
        "mine": _json(shown.mine),
        "theirs_absent": v.theirs is None,
        "mine_absent": mine is None,
        "proposed": _json(proposed),
        "conflicts": conflicts_payload(merged) if merged else [],
        # Fenêtre graphique (feature fcf32f4a) : les fichiers entiers, et au milieu
        # la fusion proposée, chaque conflit marqué.
        "marker": CONFLICT_MARKER,
        "auto": len(merged.auto) if merged else 0,
        "texts": {
            "base": _text(v.base),
            "theirs": _text(v.theirs if upstream else v.base),
            "mine": _text(mine),
            "proposed": proposed_text(obj.path, merged) if merged else None,
        },
    }


def _text(data: bytes | None) -> str | None:
    return data.decode("utf-8", errors="replace") if data is not None else None


def proposed_text(path: str, merged: ObjectMerge) -> str | None:
    """Le texte du milieu de la fenêtre : la fusion proposée, écrite sur le
    brouillon, chaque conflit remplacé par la marque `CONFLICT_MARKER` — jamais un
    choix fait à la place de l'utilisateur. Repli texte : les marques de
    `git merge-file`."""
    if merged.kind == "text_conflict":
        return _text(merged.marked)
    if merged.kind in DELETION_KINDS or merged.result is None:
        return _text(merged.result)
    if not (merged.structured and merged.conflicts):
        return _text(merged.result)
    document = parse(path, merged.result)
    for conflict in merged.conflicts:
        document = set_pointer(
            document, conflict.pointer, CONFLICT_MARKER, merged.identities, named=False
        )
    return serialize(path, document, like=merged.result).decode("utf-8")


def unresolved_text(text: str) -> bool:
    """Un conflit reste-t-il dans un texte validé depuis la fenêtre ?"""
    if CONFLICT_MARKER in text or CONFLICT_MARKER.encode("unicode_escape").decode() in text:
        return True
    return any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in text.splitlines())


@dataclass(frozen=True)
class PendingMerge:
    """Un objet changé côté publié : sa fusion, et si elle attend une décision."""

    obj: DraftObject
    merged: ObjectMerge

    @property
    def needs_decision(self) -> bool:
        return self.merged.kind not in AUTO_KINDS


def pending_merges(
    objects: list[DraftObject], versions: Mapping[str, ObjectVersions]
) -> list[PendingMerge]:
    """Les objets du brouillon dont la version publiée a bougé, avec leur fusion."""
    pending: list[PendingMerge] = []
    for obj in objects:
        v = versions[obj.path]
        if changed_upstream(obj, v.current_blob):
            pending.append(PendingMerge(obj, merge_object(obj.path, v.base, v.theirs, obj.content)))
    return pending


def _choice(choice: Any, conflict: Conflict) -> Any:
    if choice == "theirs":
        return conflict.theirs
    if choice == "mine":
        return conflict.mine
    if isinstance(choice, dict) and "value" in choice:
        return choice["value"]
    # Ticket 2366382d : jamais de valeur par défaut — `None` s'écrivait `null` dans le
    # travail de la personne et le conflit passait pour réglé. `{"value": null}` reste
    # le seul moyen de demander `null`.
    raise ApiError("merge_choice_invalid", status_code=400, pointer=conflict.pointer)


def resolved_content(
    path: str,
    merged: ObjectMerge,
    resolutions: Mapping[str, Any],
    delete: bool | None,
    theirs: bytes | None,
    content: str | None = None,
) -> bytes | None:
    """Contenu final de l'objet après les choix (None = supprimé). Lève
    merge_unresolved si un conflit reste sans choix. `content` : le texte du
    milieu de la fenêtre graphique (feature fcf32f4a), enregistré tel quel."""
    if content is not None and merged.kind not in DELETION_KINDS:
        if unresolved_text(content):
            raise ApiError("merge_unresolved", status_code=400, pointers=[""])
        _refuse_unreadable(path, content)
        # Tel quel : l'utilisateur a vu et validé ce texte ; le réécrire changerait
        # ce qu'il a validé.
        return content.encode("utf-8")
    if merged.kind in DELETION_KINDS:
        if delete is None:
            raise ApiError("merge_unresolved", status_code=400, pointers=[""])
        if delete:
            return None
        return merged.result if merged.kind == "deleted_upstream" else theirs
    if merged.kind in ("text", "text_conflict"):
        choice = resolutions.get("")
        if choice == "theirs":
            return theirs
        if choice == "mine":
            mine = merged.mine if isinstance(merged.mine, str) else None
            if merged.kind == "text_conflict" or mine is None:
                return merged.result
            return mine.encode()
        if isinstance(choice, dict) and isinstance(choice.get("value"), str):
            text = str(choice["value"])
            _refuse_unreadable(path, text)
            return text.encode("utf-8")
        if merged.kind == "text":
            return merged.result  # fusion automatique gardée telle quelle
        raise ApiError("merge_unresolved", status_code=400, pointers=[""])
    if merged.kind in ("conflict", "auto") and merged.structured:
        missing = [c.pointer for c in merged.conflicts if c.pointer not in resolutions]
        if missing:
            raise ApiError("merge_unresolved", status_code=400, pointers=missing)
        if not resolutions:
            return merged.result
        document = parse(path, merged.result)
        conflicts = {c.pointer: c for c in merged.conflicts}
        # Fenêtre en trois colonnes (feature d727680a) : une flèche ou une retouche
        # peut porter sur n'importe quel bloc, pas seulement un conflit — reprendre
        # un bloc fusionné automatiquement, retirer un bloc ajouté d'un seul côté
        # (`{"remove": true}`). Le calcul de la fusion, lui, ne change pas.
        for pointer, choice in sorted(resolutions.items()):
            if isinstance(choice, dict) and choice.get("remove") is True:
                value: Any = MISSING
            elif pointer in conflicts:
                value = _choice(choice, conflicts[pointer])
            elif isinstance(choice, dict) and "value" in choice:
                value = choice["value"]
            else:
                raise ApiError("merge_choice_invalid", status_code=400, pointer=pointer)
            try:
                document = set_pointer(document, pointer, value, merged.identities)
            except PointerNotFoundError:
                # Ticket e0552995 : un pointeur qui ne désigne aucun élément est un
                # choix que le serveur ne sait pas appliquer, pas un ajout silencieux.
                raise ApiError("merge_choice_invalid", status_code=400, pointer=pointer) from None
        # Les choix s'écrivent sur le résultat proposé (lui-même écrit sur le
        # brouillon) : seules les lignes tranchées changent (14bb8eb8).
        return serialize(path, document, like=merged.result)
    return merged.result


def _refuse_unreadable(path: str, text: str) -> None:
    """Un résultat retouché à la main doit rester lisible (feature edaddc6d) :
    jamais de YAML ou de JSON cassé dans le brouillon."""
    if not is_structured(path):
        return
    try:
        parse(path, text.encode("utf-8"))
    except (ValueError, yaml.YAMLError) as exc:
        raise ApiError("merge_value_invalid", status_code=400, path=path) from exc


def _decision_pointers(merged: ObjectMerge) -> set[str]:
    """Les pointeurs sur lesquels une décision est attendue (« "" » = l'objet entier)."""
    if merged.kind == "conflict":
        return {c.pointer for c in merged.conflicts}
    if merged.kind == "text_conflict":
        return {""}
    return set()


def _same(path: str, content: bytes | None, theirs: bytes | None) -> bool:
    """Même contenu que le publié ? Par valeur pour un objet structuré (la mise
    en forme peut différer), octet par octet sinon."""
    if content is None or theirs is None:
        return content is theirs
    if content == theirs:
        return True
    if not is_structured(path):
        return False
    try:
        # Même égalité que la fusion (ticket 9790826a) : `true` contre `1` n'est pas le
        # publié, l'objet reste au brouillon.
        return equal_values(parse(path, content), parse(path, theirs))
    except (ValueError, yaml.YAMLError):
        return False


async def rebase(
    conn: asyncpg.Connection,
    draft: Draft,
    path: str,
    current_blob: str | None,
    theirs: bytes | None,
    content: bytes | None,
) -> None:
    """La version réconciliée remplace celle du brouillon ; sa base devient la
    version publiée actuelle. Résultat identique au publié : l'objet sort du
    brouillon."""
    if _same(path, content, theirs):
        await db_rebase_object(conn, draft.id, path, None, None)
    else:
        await db_rebase_object(conn, draft.id, path, current_blob, content)


async def resolve_merge(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
    resolutions: Mapping[str, Any],
    delete: bool | None,
    *,
    strict: bool = False,
    content: str | None = None,
) -> tuple[Draft, ObjectMerge]:
    """Enregistre la version réconciliée d'un objet, sous le verrou du
    brouillon : une écriture concurrente ne peut pas écraser la fusion.

    Mode strict (agent) : l'objet doit avoir changé côté publié
    (`merge_not_needed`) et chaque choix doit porter sur un conflit
    (`merge_pointer_not_found`)."""
    async with workdir.draft_lock(space_id, await branch_slug(conn, space_id, branch_id)):
        draft, objects, versions = await merge_context(conn, crypto, workdir, space_id, branch_id)
        obj = find_object(objects, path)
        v = versions[path]
        if strict and not changed_upstream(obj, v.current_blob):
            raise ApiError("merge_not_needed", status_code=409, path=path)
        if is_collected_raw(path):
            # La fenêtre est en lecture seule ; le serveur ne s'y fie pas.
            raise ApiError("merge_collected_readonly", status_code=409, path=path)
        merged = merge_object(path, v.base, v.theirs, obj.content)
        if strict:
            unknown = sorted(set(resolutions) - _decision_pointers(merged))
            if unknown:
                raise ApiError("merge_pointer_not_found", status_code=400, pointers=unknown)
        result = resolved_content(path, merged, resolutions, delete, v.theirs, content)
        await rebase(conn, draft, path, v.current_blob, v.theirs, result)
    return draft, merged


async def auto_merge(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, list[str]]:
    """Fusionne d'office tout objet changé côté publié sans conflit ; rend les
    chemins fusionnés et ceux qui demandent une décision. À appeler sous le
    verrou du brouillon (`auto_merge_locked` le prend)."""
    draft, objects, versions = await merge_context(conn, crypto, workdir, space_id, branch_id)
    merged_paths: list[str] = []
    conflicts: list[str] = []
    for pending in pending_merges(objects, versions):
        path = pending.obj.path
        if pending.needs_decision:
            conflicts.append(path)
            continue
        v = versions[path]
        await rebase(conn, draft, path, v.current_blob, v.theirs, pending.merged.result)
        merged_paths.append(path)
    return {"merged": merged_paths, "conflicts": conflicts}


async def auto_merge_locked(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, list[str]]:
    async with workdir.draft_lock(space_id, await branch_slug(conn, space_id, branch_id)):
        return await auto_merge(conn, crypto, workdir, space_id, branch_id)


# --- Impacts ----------------------------------------------------------------------------


async def draft_impacts(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[Draft | None, list[DraftObject], list[Impact]]:
    """Impacts du brouillon de la personne (vide sans brouillon). La publication
    refuse tant qu'un impact n'est pas traité."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        return None, [], []
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    objects = await db_list_objects(conn, draft.id)
    verified = await db_decisions(conn, draft.id, "impact_verified")
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        impacts = await workdir.read_branch(
            space_id,
            branch.git_ref,
            space.repo_url,
            username,
            token,
            lambda view: compute_impacts(view, objects, verified),
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return draft, objects, impacts


async def verify_impact(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
    *,
    via: str | None = None,
) -> None:
    """« Vérifié, rien à corriger » : la décision vaut tant que les objets lus ne
    changent plus ; elle partira dans le message du commit."""
    draft, objects, impacts = await draft_impacts(conn, crypto, workdir, space_id, branch_id)
    impact = next((i for i in impacts if i.path == path), None)
    if draft is None or impact is None:
        raise ApiError("impact_not_found", status_code=404, path=path)
    await db_set_decision(
        conn, draft.id, "impact_verified", path, fingerprint(impact.reads, objects), via=via
    )


# --- Journal de validation ----------------------------------------------------------------


async def ensure_validated(validation: Validation, key: ViewKey, conn: asyncpg.Connection) -> None:
    """Une passe à jour sur la vue `key` ; ses refus deviennent des refus nommés.
    `conn` : la connexion de la requête, qui porte l'attente et la passe. Exigée
    (ticket ef5af30c) : sans elle, chaque requête qui attend prenait d'autres
    connexions au pool, et le pool s'épuisait sous charge."""
    try:
        await validation.ensure(key, conn=conn)
    except ValidationBusy as exc:
        raise ApiError("validation_busy", status_code=503, position=exc.position) from None
    except ValidationFailed:
        raise ApiError("validation_failed", status_code=502) from None


async def draft_state(
    conn: asyncpg.Connection, user_id: uuid.UUID, space_id: uuid.UUID, branch_id: uuid.UUID
) -> ValidationState:
    """L'état de validation de la vue de la personne, sans attendre de passe (page de
    publication, conditions de publication, agent : ticket 48618517)."""
    draft = await db_get_draft(conn, user_id, branch_id)
    objects: dict[str, str] = {}
    if draft is not None and draft.space_id == space_id:
        # Les états seuls : le contenu des fichiers du brouillon ne sert pas ici.
        objects = dict(await db_list_object_states(conn, draft.id))
    return await view_state(conn, ViewKey(space_id, branch_id, user_id), objects)


async def draft_validation(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    validation: Validation,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[Draft | None, list[LoggedFinding]]:
    """Journal de la branche vue par la personne (branche publiée + son brouillon ; sans
    brouillon, la branche publiée). Il se lit dans l'index des documents, après une
    passe à jour sur sa vue (ticket d7139b17) : chaque problème au niveau que lui donne
    le type de son document. Règle d'or : toute erreur de la vue bloque, qu'elle soit
    dans le brouillon ou non."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    key = ViewKey(space_id, branch_id, workdir.user_id)
    await ensure_validated(validation, key, conn)
    entries = [
        LoggedFinding(
            Finding(
                "error" if found.get("level") == "error" else "warning",
                path,
                str(found.get("rule") or ""),
                str(found.get("code") or ""),
                {str(k): str(v) for k, v in dict(found.get("args") or {}).items()},  # type: ignore[call-overload]
            ),
            found.get("document_type"),  # type: ignore[arg-type]
            found.get("identity"),  # type: ignore[arg-type]
        )
        for path, found in await db_view_problems(conn, key)
    ]
    entries.sort(key=lambda e: (not e.blocking, e.finding.path, e.finding.rule))
    return draft, entries
