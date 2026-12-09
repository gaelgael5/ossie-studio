"""Règles de tags d'un espace (governance/tag-rules/ dans son dépôt).

Lecture : la branche vue par la personne ; écriture : son brouillon. Enregistrer
une règle **crée automatiquement** les tags gouvernés qu'elle cite et qui
n'existent pas encore — décision de Gael (cadrage du 22/11/2026) : on les ajoute
sans demander, dans le même commit de brouillon que la règle.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import GovernanceRead, GovernanceWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep, gov_ctx
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.governance.builtin_tag_rules import builtin_rules
from ossie_studio.governance.tag_rules import (
    MATCH_ANY,
    TagRemoval,
    TagRule,
    delete_tag_rule,
    ensure_builtin_tags,
    ensure_tags,
    is_valid_rule_id,
    parse_rule,
    read_builtin_disabled,
    read_tag_removals,
    read_tag_rules,
    rule_document,
    rule_path,
    write_builtin_disabled,
    write_tag_removals,
    write_tag_rule,
)
from ossie_studio.governance.tags import is_valid_tag_id, normalize_tag_id

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/governance/tag-rules")


class TagRuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    description: str = ""
    enabled: bool = True
    files: list[str] = []
    # Types de source visés (39e009e0) ; `files` ou `sources` suffit.
    sources: list[str] = []
    match: str = MATCH_ANY
    when: dict[str, list[str]] = {}
    tags: list[str] = []
    inherit_tags: bool = False


def _payload(
    rel: str, rule: TagRule | None, errors: tuple[str, ...], rule_id: str
) -> dict[str, object]:
    return {
        "id": rule.id if rule else rule_id,
        "path": rel,
        "rule": rule_document(rule) if rule else None,
        "errors": list(errors),
        "builtin": False,
    }


def _builtin_payload(rule: TagRule, disabled: set[str]) -> dict[str, object]:
    """Règle fournie par Ossie : pas de fichier dans le dépôt, seulement son état."""
    return {
        "id": rule.id,
        "path": "",
        "rule": rule_document(replace(rule, enabled=rule.id not in disabled)),
        "errors": [],
        "builtin": True,
    }


@router.get("")
async def list_tag_rules(
    conn: ConnDep,
    crypto: CryptoDep,
    _: GovernanceRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    files, disabled = await ctx.read(
        lambda root: (read_tag_rules(root), read_builtin_disabled(root))
    )
    own = [_payload(f.rel, f.rule, f.errors, f.rel.rsplit("/", 1)[-1][:-5]) for f in files]
    provided = [_builtin_payload(r, disabled) for r in builtin_rules()]
    return {"rules": provided + own}


class BuiltinStateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.put("/{rule_id}/state")
async def set_builtin_rule_state(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
    body: BuiltinStateBody,
) -> dict[str, object]:
    """Active ou désactive une règle fournie par Ossie (seul son état est dans
    le dépôt de l'espace)."""
    rule = next((r for r in builtin_rules() if r.id == rule_id), None)
    if rule is None:
        raise ApiError("tag_rule_not_found", status_code=404, rule_id=rule_id)
    created: list[str] = []

    def write(root: Path) -> None:
        disabled = read_builtin_disabled(root)
        disabled.discard(rule_id) if body.enabled else disabled.add(rule_id)
        write_builtin_disabled(root, disabled)
        created.extend(ensure_builtin_tags(root))

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    verb = "active" if body.enabled else "désactive"
    await ctx.write(user.email, f"{verb} la règle de tags fournie {rule_id}", write)
    log.info("builtin_tag_rule_state", rule_id=rule_id, enabled=body.enabled)
    return {**_builtin_payload(rule, set() if body.enabled else {rule_id}), "created_tags": created}


@router.put("/{rule_id}")
async def save_tag_rule(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
    body: TagRuleBody,
    create: bool = False,
) -> dict[str, object]:
    """Crée ou remplace une règle (l'id est le nom du fichier). `create=true` :
    l'appelant crée, un identifiant déjà pris est refusé (409) au lieu d'être
    remplacé."""
    # Ticket d86cb6ef : l'écran crée et modifie par cette même route, et
    # l'identifiant est déduit du nom ; sans dire « je crée », une nouvelle règle
    # réécrivait en silence celle qui portait déjà l'identifiant. Le drapeau est
    # facultatif : sans lui (crayon, « Activer / Désactiver »), rien ne change.
    taken = ApiError("tag_rule_id_taken", status_code=409, rule_id=rule_id)
    # Avant la validation : l'identifiant d'une règle fournie est pris, ce qui se
    # dit mieux que « préfixe réservé ».
    if create and any(r.id == rule_id for r in builtin_rules()):
        raise taken
    rule, errors = parse_rule(rule_id, {"id": rule_id, **body.model_dump()})
    if rule is None:
        raise ApiError("tag_rule_invalid", status_code=400, fields=errors)
    created: list[str] = []

    def write(root: Path) -> None:
        # Dans l'écriture, donc sous le verrou de la vue (branche + brouillon) : la
        # liste affichée peut être périmée (autre onglet, autre personne), pas ce
        # contrôle. Un fichier illisible occupe l'identifiant lui aussi.
        if create and (root / rule_path(rule_id)).exists():
            raise taken
        write_tag_rule(root, rule)
        created.extend(ensure_tags(root, rule))
        created.extend(t for t in ensure_builtin_tags(root) if t not in created)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"règle de tags {rule_id}", write)
    log.info("tag_rule_saved", rule_id=rule_id, created_tags=created)
    return {
        **_payload(f"governance/tag-rules/{rule_id}.yaml", rule, (), rule_id),
        "created_tags": created,
    }


@router.delete("/{rule_id}", status_code=204)
async def remove_tag_rule(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
) -> None:
    if not is_valid_rule_id(rule_id):
        raise ApiError("tag_rule_not_found", status_code=404, rule_id=rule_id)

    def write(root: Path) -> None:
        if not delete_tag_rule(root, rule_id):
            raise ApiError("tag_rule_not_found", status_code=404, rule_id=rule_id)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"supprime la règle de tags {rule_id}", write)


# --- Retraits ------------------------------------------------------------------------

removals_router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/governance/tag-removals"
)


class TagRemovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object: str  # « source/fichier » de l'objet raw
    tag: str
    title: str = ""


def _removal_key(body: TagRemovalBody) -> tuple[str, str]:
    tag = normalize_tag_id(body.tag)
    slug, _, file = body.object.partition("/")
    if not slug or not file or "/" in file or not is_valid_tag_id(tag):
        raise ApiError("invalid_request", status_code=400, fields=["tag_removal_invalid"])
    return body.object, tag


@removals_router.get("")
async def list_tag_removals(
    conn: ConnDep,
    crypto: CryptoDep,
    _: GovernanceRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    removals = await ctx.read(read_tag_removals)
    return {"removals": [{"object": r.object, "tag": r.tag, "title": r.title} for r in removals]}


@removals_router.post("")
async def remove_tag_from_object(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: TagRemovalBody,
) -> dict[str, object]:
    """Retire un tag posé par règle d'un objet (idempotent : un second retrait ne
    duplique rien)."""
    obj, tag = _removal_key(body)

    def write(root: Path) -> None:
        current = read_tag_removals(root)
        if any(r.object == obj and r.tag == tag for r in current):
            return
        write_tag_removals(root, [*current, TagRemoval(obj, tag, body.title.strip())])

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"retire le tag {tag} de {obj}", write)
    log.info("tag_removed", object=obj, tag=tag)
    return {"object": obj, "tag": tag}


@removals_router.post("/restore")
async def restore_tag_on_object(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: TagRemovalBody,
) -> dict[str, object]:
    """Annule un retrait (idempotent : remettre un tag non retiré ne fait rien)."""
    obj, tag = _removal_key(body)

    def write(root: Path) -> None:
        current = read_tag_removals(root)
        kept = [r for r in current if not (r.object == obj and r.tag == tag)]
        if len(kept) != len(current):
            write_tag_removals(root, kept)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"remet le tag {tag} sur {obj}", write)
    log.info("tag_restored", object=obj, tag=tag)
    return {"object": obj, "tag": tag}
