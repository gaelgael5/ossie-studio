"""Les domaines de la cartographie (enabler docflow c3d55735, epic f2143af8) : ranger les
modèles, séquences, processus BPMN et décisions DMN par domaine.

Format et règles dans `cartographie.domains` (jamais refaits ici) : un fichier par domaine
sous `cartographie/domaines/`, une liste propre à la cartographie, un seul domaine par
élément (décisions de Gael du 13/12/2026). Les écritures vont dans le brouillon de la
personne, comme le reste de la cartographie.

Droits : lire avec `cartographie:read` ; créer, renommer, supprimer un domaine avec
`cartographie:write`. Ranger un élément demande en plus le droit de modifier son genre de
diagramme (`diagram_kind`) : ranger change ce que l'on voit de l'élément, comme
« Ajouter dans un thème » le fait pour un thème.

Le segment `-` ne peut pas être le slug d'un domaine (minuscules, chiffres, tirets entre
deux) : `/-/rattachement` ne se confond avec aucune route `/{slug}`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.diagram_types import ARCHIMATE, BPMN, DMN
from ossie_studio.authz.diagram_types import SEQUENCE as SEQUENCE_DIAGRAM
from ossie_studio.authz.kind_rights import UPDATE, diagram_kind
from ossie_studio.cartographie.domains import (
    DESCRIPTION_MAX_LENGTH,
    MEMBER_TYPES,
    Domain,
    DomainError,
    create_domain,
    create_placed,
    delete_domain,
    domain_path,
    place,
    read_domains,
    update_domain,
)
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import CARTO_MODEL, DECISION, PROCESS, SEQUENCE, Reference

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/domaines")

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {"carto_domain_not_found": 404, "carto_domain_slug_taken": 409}

# Le genre de diagramme (droits par genre) de chaque type qui se range.
_DIAGRAM_OF = {CARTO_MODEL: ARCHIMATE, SEQUENCE: SEQUENCE_DIAGRAM, PROCESS: BPMN, DECISION: DMN}


class CreateDomainBody(BaseModel):
    """Un domaine à créer : son slug (proposé par l'écran depuis le libellé), son libellé
    et sa description."""

    model_config = ConfigDict(extra="forbid")
    slug: str
    label: str
    description: str = Field(default="", max_length=DESCRIPTION_MAX_LENGTH)


class UpdateDomainBody(BaseModel):
    """Le libellé, la description, ou les deux (absent : inchangé). Le slug ne change pas."""

    model_config = ConfigDict(extra="forbid")
    label: str | None = None
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)


class PlaceBody(BaseModel):
    """Ranger un élément (`type`, `id` : sa référence) dans un domaine, ou nulle part."""

    model_config = ConfigDict(extra="forbid")
    type: str
    id: str
    domain: str | None = None


def _error(exc: DomainError) -> ApiError:
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **exc.args_dict)


# --- Créer un élément directement dans un domaine --------------------------------------------
# Les routes qui créent un modèle, une séquence, un processus ou une décision acceptent le
# domaine où le ranger : création et rangement font une seule écriture (Gael, 19/12/2026),
# au lieu de deux appels dont le second pouvait échouer et laisser l'élément sans domaine.


async def placing_domain(
    conn: ConnDep, user: User, space_id: uuid.UUID, kind: str, domain: str | None
) -> str | None:
    """Le domaine où ranger l'élément créé (`None` : aucun), après les contrôles de la route
    de rangement : `cartographie:write` et le droit de modifier ce genre de diagramme
    (403 sinon)."""
    slug = (domain or "").strip()
    if not slug:
        return None
    if "cartographie:write" not in await load_capabilities(conn, user, space_id):
        raise ApiError("forbidden", status_code=403)
    await require_kind(conn, user, space_id, diagram_kind(_DIAGRAM_OF[kind]), UPDATE)
    return slug


def create_in_domain(
    root: Path, kind: str, ident: str, slug: str | None, create: Callable[[], object]
) -> None:
    """`create`, puis le rangement dans `slug`, dans l'écriture en cours ; un domaine
    inconnu est refusé (404) avant que rien ne soit écrit."""
    try:
        create_placed(root, Reference(kind, ident), slug, create)
    except DomainError as exc:
        raise _error(exc) from None


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="domaines")


async def _read[T](target: CartographieTarget, fn: Callable[[Path], T]) -> T:
    try:
        return await target.read(fn)
    except DomainError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write[T](
    target: CartographieTarget, intent: str, fn: Callable[[Path], T]
) -> tuple[T, str | None]:
    try:
        return await target.write(intent, fn)
    except DomainError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


def _summary(domain: Domain) -> dict[str, Any]:
    """Un domaine : de quoi le reconnaître, et combien d'éléments il range par genre."""
    return {
        "slug": domain.slug,
        "label": domain.label,
        "description": domain.description,
        "path": domain_path(domain.slug),
        "counts": {kind: domain.count(kind) for kind in MEMBER_TYPES},
    }


def list_payload(root: Path) -> dict[str, Any]:
    found = read_domains(root)
    return {
        "domains": [_summary(d) for d in found.domains],
        "problems": [p.payload() for p in found.problems],
    }


@router.get("")
async def list_domains_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les domaines de la cartographie, triés par libellé, avec le nombre d'éléments rangés
    par genre ; et les problèmes vus à la lecture (fichier illisible, membre introuvable,
    élément rangé deux fois). Un espace sans `cartographie/domaines/` rend une liste vide."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _read(target, list_payload)


@router.post("", status_code=201)
async def create_domain_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateDomainBody,
) -> dict[str, object]:
    """Crée un domaine vide dans le brouillon. Refusé : slug invalide ou déjà pris (jamais
    suffixé), libellé vide ou trop long."""
    slug = body.slug.strip()
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, Any]:
        return _summary(create_domain(root, slug, body.label, body.description))

    created, revision = await _write(target, f"crée le domaine {slug}", write)
    return {**created, "revision": revision}


@router.put("/{slug}")
async def update_domain_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: UpdateDomainBody,
) -> dict[str, object]:
    """Change le libellé, la description, ou les deux ; le slug et les éléments restent."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, Any]:
        return _summary(update_domain(root, slug, label=body.label, description=body.description))

    updated, revision = await _write(target, f"modifie le domaine {slug}", write)
    return {**updated, "revision": revision}


@router.delete("/{slug}", status_code=204)
async def delete_domain_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    """Supprime le domaine : ses éléments redeviennent « sans domaine », aucun n'est touché."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    await _write(target, f"supprime le domaine {slug}", lambda root: delete_domain(root, slug))


@router.put("/-/rattachement")
async def place_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: PlaceBody,
) -> dict[str, object]:
    """Range l'élément dans `domain` et le retire des autres domaines, en une écriture ;
    `domain` nul le sort de tout domaine. Rend la liste des domaines relue et la révision
    du brouillon. Refusé : un genre qui ne se range pas, un élément introuvable, un domaine
    inconnu, ou sans le droit de modifier ce genre de diagramme (403)."""
    reference = Reference(body.type.strip(), body.id.strip())
    diagram = _DIAGRAM_OF.get(reference.type)
    if diagram is None:
        raise ApiError(
            "carto_domain_member_invalid", status_code=422, type=reference.type, id=reference.id
        )
    await require_kind(conn, user, space_id, diagram_kind(diagram), UPDATE)
    domain = body.domain.strip() if body.domain else None
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, Any]:
        place(root, reference, domain)
        return list_payload(root)

    payload, revision = await _write(
        target, f"range {reference.key} dans {domain or 'aucun domaine'}", write
    )
    return {**payload, "revision": revision}
