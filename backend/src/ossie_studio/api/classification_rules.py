"""Règles de classification d'un espace (governance/classification-rules/ dans
son dépôt, ticket docflow cfc33d51). Lecture : la branche vue par la personne ;
écriture : son brouillon. Les champs classés (usage, aperçu) se lisent dans
l'index de l'explorateur raw (`api/raw_explorer.py`)."""

from __future__ import annotations

import uuid
from dataclasses import asdict, replace
from pathlib import Path

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import GovernanceRead, GovernanceWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep, gov_ctx
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.governance.builtin_classification_rules import builtin_classification_rules
from ossie_studio.governance.classification_rules import (
    MATCH_ALL,
    ClassificationRemoval,
    ClassificationRule,
    delete_classification_rule,
    effect_errors,
    is_valid_rule_id,
    parse_rule,
    read_builtin_disabled,
    read_classification_removals,
    read_classification_rules,
    removal_counts,
    rule_document,
    rule_path,
    write_builtin_disabled,
    write_classification_removals,
    write_classification_rule,
)
from ossie_studio.governance.repo import Scheme, read_schemes

log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/governance/classification-rules"
)


class ClassificationRuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    description: str = ""
    enabled: bool = True
    files: list[str] = []
    match: str = MATCH_ALL
    when: dict[str, list[str]] = {}
    scheme: str = ""
    values: list[str] = []


def parse_body(rule_id: str, body: ClassificationRuleBody) -> ClassificationRule:
    rule, errors = parse_rule(rule_id, {"id": rule_id, **body.model_dump()})
    if rule is None:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    return rule


def _payload(
    rel: str,
    rule: ClassificationRule | None,
    errors: list[str],
    rule_id: str,
    builtin: bool = False,
) -> dict[str, object]:
    return {
        "id": rule.id if rule else rule_id,
        "path": rel,
        "rule": rule_document(rule) if rule else None,
        # Erreurs de lecture, ou effet qui ne correspond plus aux schémas : la
        # règle ne classe rien tant qu'elle n'est pas corrigée.
        "errors": errors,
        # Fournie par Ossie (ticket c7ce55aa) : pas de fichier, seulement son état.
        "builtin": builtin,
    }


def _builtin_payload(
    rule: ClassificationRule, disabled: set[str], schemes: list[Scheme]
) -> dict[str, object]:
    current = replace(rule, enabled=rule.id not in disabled)
    return _payload("", current, effect_errors(rule, schemes), rule.id, builtin=True)


@router.get("")
async def list_classification_rules(
    conn: ConnDep,
    crypto: CryptoDep,
    _: GovernanceRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    files, schemes, disabled, removals = await ctx.read(
        lambda root: (
            read_classification_rules(root),
            read_schemes(root),
            read_builtin_disabled(root),
            read_classification_removals(root),
        )
    )
    rows = [_builtin_payload(r, disabled, schemes) for r in builtin_classification_rules()]
    for f in files:
        errors = list(f.errors) or (effect_errors(f.rule, schemes) if f.rule else [])
        rows.append(_payload(f.rel, f.rule, errors, f.rel.rsplit("/", 1)[-1][:-5]))
    # Retraits mémorisés par règle (ticket 77ce0d79) : « la page de la règle
    # indique le nombre de retraits ».
    counts = removal_counts(removals)
    for row in rows:
        row["removals"] = counts.get(str(row["id"]), 0)
    return {"rules": rows}


def _check_effect(rule: ClassificationRule, schemes: list[Scheme]) -> None:
    errors = effect_errors(rule, schemes)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)


class BuiltinStateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.put("/{rule_id}/state")
async def set_builtin_classification_rule_state(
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
    rule = next((r for r in builtin_classification_rules() if r.id == rule_id), None)
    if rule is None:
        raise ApiError("classification_rule_not_found", status_code=404, rule_id=rule_id)
    schemes: list[Scheme] = []

    def write(root: Path) -> None:
        disabled = read_builtin_disabled(root)
        disabled.discard(rule_id) if body.enabled else disabled.add(rule_id)
        write_builtin_disabled(root, disabled)
        schemes.extend(read_schemes(root))

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    verb = "active" if body.enabled else "désactive"
    await ctx.write(user.email, f"{verb} la règle de classification fournie {rule_id}", write)
    log.info("builtin_classification_rule_state", rule_id=rule_id, enabled=body.enabled)
    return _builtin_payload(rule, set() if body.enabled else {rule_id}, schemes)


@router.put("/{rule_id}")
async def save_classification_rule(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
    body: ClassificationRuleBody,
    create: bool = False,
) -> dict[str, object]:
    """Crée ou remplace une règle (l'id est le nom du fichier). Le schéma et la
    valeur doivent exister au moment de l'enregistrement. `create=true` :
    l'appelant crée, un identifiant déjà pris est refusé (409) au lieu d'être
    remplacé."""
    # Ticket d86cb6ef, comme les règles de tags (`api/tag_rules.py`) : l'écran
    # crée et modifie par cette même route ; sans dire « je crée », une nouvelle
    # règle réécrivait en silence celle qui portait déjà l'identifiant. Le
    # drapeau est facultatif : sans lui (crayon, « Activer / Désactiver »), rien
    # ne change.
    taken = ApiError("classification_rule_id_taken", status_code=409, rule_id=rule_id)
    # Avant la validation : l'identifiant d'une règle fournie est pris, ce qui se
    # dit mieux que « préfixe réservé ».
    if create and any(r.id == rule_id for r in builtin_classification_rules()):
        raise taken
    rule = parse_body(rule_id, body)

    def write(root: Path) -> None:
        # Dans l'écriture, donc sous le verrou de la vue (branche + brouillon) : la
        # liste affichée peut être périmée (autre onglet, autre personne), pas ce
        # contrôle. Un fichier illisible occupe l'identifiant lui aussi.
        if create and (root / rule_path(rule_id)).exists():
            raise taken
        _check_effect(rule, read_schemes(root))
        write_classification_rule(root, rule)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"règle de classification {rule_id}", write)
    log.info("classification_rule_saved", rule_id=rule_id, scheme=rule.scheme)
    return _payload(f"governance/classification-rules/{rule_id}.yaml", rule, [], rule_id)


@router.delete("/{rule_id}", status_code=204)
async def remove_classification_rule(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
) -> None:
    if not is_valid_rule_id(rule_id):
        raise ApiError("classification_rule_not_found", status_code=404, rule_id=rule_id)

    def write(root: Path) -> None:
        if not delete_classification_rule(root, rule_id):
            raise ApiError("classification_rule_not_found", status_code=404, rule_id=rule_id)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    await ctx.write(user.email, f"supprime la règle de classification {rule_id}", write)
    log.info("classification_rule_deleted", rule_id=rule_id)


# --- Retraits (ticket 77ce0d79) ------------------------------------------------------

removals_router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/governance/classification-removals"
)


class ClassificationRemovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object: str  # « source/fichier » de l'objet raw (ou de l'asset : même fichier)
    field: str
    scheme: str
    rule: str = ""
    title: str = ""


def _removal(body: ClassificationRemovalBody) -> ClassificationRemoval:
    slug, _, file = body.object.partition("/")
    if not slug or not file or "/" in file or not body.field.strip() or not body.scheme.strip():
        raise ApiError(
            "invalid_request", status_code=400, fields=["classification_removal_invalid"]
        )
    return ClassificationRemoval(
        body.object, body.field.strip(), body.scheme.strip(), body.rule.strip(), body.title.strip()
    )


@removals_router.get("")
async def list_classification_removals(
    conn: ConnDep,
    crypto: CryptoDep,
    _: GovernanceRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    removals: list[ClassificationRemoval] = await ctx.read(read_classification_removals)
    return {"removals": [asdict(r) for r in removals]}


@removals_router.post("")
async def remove_field_classification(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ClassificationRemovalBody,
) -> dict[str, object]:
    """Retire la valeur posée par règle sur un champ ; la règle ne la repose plus
    (idempotent : un second retrait ne duplique rien). Brouillon, publiable."""
    removal = _removal(body)

    def write(root: Path) -> None:
        current = read_classification_removals(root)
        if any(r.key == removal.key for r in current):
            return
        write_classification_removals(root, [*current, removal])

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    where = f"{removal.object}.{removal.field}"
    await ctx.write(user.email, f"retire la classification {removal.scheme} de {where}", write)
    log.info("classification_removed", object=removal.object, field=removal.field,
             scheme=removal.scheme)  # fmt: skip
    return asdict(removal)


@removals_router.post("/restore")
async def restore_field_classification(
    conn: ConnDep,
    crypto: CryptoDep,
    user: GovernanceWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ClassificationRemovalBody,
) -> dict[str, object]:
    """« Rétablir » : annule un retrait (idempotent)."""
    removal = _removal(body)

    def write(root: Path) -> None:
        current = read_classification_removals(root)
        kept = [r for r in current if r.key != removal.key]
        if len(kept) != len(current):
            write_classification_removals(root, kept)

    ctx = await gov_ctx(conn, crypto, workdir, space_id, branch_id)
    where = f"{removal.object}.{removal.field}"
    await ctx.write(user.email, f"rétablit la classification {removal.scheme} de {where}", write)
    log.info("classification_restored", object=removal.object, field=removal.field,
             scheme=removal.scheme)  # fmt: skip
    return asdict(removal)
