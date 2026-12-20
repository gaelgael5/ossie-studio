from __future__ import annotations

import uuid

import asyncpg
import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ProfilesRead, ProfilesWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.authz.catalog import (
    ALL_CAPABILITIES,
    catalog_payload,
    is_known_capability,
    space_write_capabilities,
)
from ossie_studio.authz.kind_rights import (
    GENRES,
    KindRightsInvalidError,
    audit_lines,
    carto_kind,
    clean_kind_rights,
    genre_of,
    genres_payload,
)
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import Profile, User
from ossie_studio.oidc.mapping import db_count_mappings_for_profile
from ossie_studio.profiles.kind_rights import db_known_carto_types, fixed_kind_rows
from ossie_studio.profiles.service import (
    ProfileNameTakenError,
    ProfileNotFoundError,
    ProfileSlugTakenError,
    db_count_users_with_profile,
    db_create_profile,
    db_delete_profile,
    db_free_profile_slug,
    db_get_profile,
    db_list_profiles,
    db_set_default_profile,
    db_update_profile,
)
from ossie_studio.signup.configs import db_count_configs_for_profile
from ossie_studio.slugs import free_slug, is_valid_slug, slugify
from ossie_studio.users.grants import (
    PROFILE_EXCEEDS_OWN_RIGHTS,
    kind_rights_added_beyond_author,
    missing_for_profile_edit,
    resolve_profile_grant_refusal,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/profiles")


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    # À la création seulement (déduit du nom par l'écran, modifiable) ; ignoré à
    # la modification : un slug est figé.
    slug: str = ""
    description: str = ""
    capabilities: list[str] = []
    # Droits par genre (ticket e33f145d) : `{clé: [actions]}`. Absent (None) à la
    # modification : le réglage en place est gardé — un écran d'avant ne l'efface pas.
    kind_rights: dict[str, list[str]] | None = None


def _clean_kind_rights(raw: dict[str, list[str]] | None) -> dict[str, list[str]] | None:
    if raw is None:
        return None
    try:
        return clean_kind_rights(raw)
    except KindRightsInvalidError as exc:
        raise ApiError(
            "invalid_request", status_code=400, fields=["kind_rights_invalid"], kind=exc.kind
        ) from None


def _clean_capabilities(capabilities: list[str]) -> list[str]:
    unknown = [c for c in capabilities if not is_known_capability(c)]
    if unknown:
        raise ApiError("invalid_request", status_code=400, fields=["capability_unknown"])
    # Dédoublonne en gardant l'ordre du catalogue n'est pas requis ; on garde un
    # ensemble stable.
    return sorted(set(capabilities))


def _audit_detail(caps: list[str], kinds: dict[str, list[str]]) -> dict[str, object]:
    # Sans réglage par type, la ligne d'audit reste celle d'avant le ticket e33f145d.
    detail: dict[str, object] = {"capabilities": sorted(caps)}
    if kinds:
        detail["kind_rights"] = audit_lines(kinds)
    return detail


async def _refuse_if_exceeds(
    conn: asyncpg.Connection,
    author: User,
    caps: list[str],
    kinds: dict[str, list[str]],
    before: Profile | None = None,
) -> None:
    """Décision de Gael du 11/12/2026, ticket 2ea36fe8 : un non-administrateur n'ajoute à
    un profil aucune capacité qu'il n'a pas lui-même (403 nommé, rien n'est écrit). La
    tentative est journalisée : rien d'autre n'en garde trace."""
    missing = await missing_for_profile_edit(conn, author, caps, kinds, before)
    # Ticket B6 : un droit par type que l'auteur n'a pas (sa capacité est restreinte par le
    # profil d'une équipe) ne s'ajoute pas non plus.
    beyond = await kind_rights_added_beyond_author(conn, author, caps, kinds, before)
    if missing or beyond:
        log.warning(
            "profile_grant_refused",
            reason=PROFILE_EXCEEDS_OWN_RIGHTS,
            profile=str(before.id) if before else None,
            missing=missing,
            kind_rights=beyond,
            author=author.email,
        )
        extra: dict[str, object] = {"kind_rights": beyond} if beyond else {}
        raise ApiError(PROFILE_EXCEEDS_OWN_RIGHTS, status_code=403, capabilities=missing, **extra)


def _payload(profile: Profile, user_count: int) -> dict[str, object]:
    # Le profil administrateur a toutes les capacités (calculées), cases cochées
    # et verrouillées côté écran.
    caps = sorted(ALL_CAPABILITIES) if profile.is_admin else sorted(profile.capabilities)
    return {
        "id": str(profile.id),
        "name": profile.name,
        "slug": profile.slug,
        "description": profile.description,
        "capabilities": caps,
        # Ce que le profil écrit dans les espaces, pour annoncer à l'écran qu'un profil
        # global vaut sur tous (aucune règle de droits n'en dépend).
        "space_writes": space_write_capabilities(caps),
        # Le profil administrateur permet tout : pas de réglage à montrer.
        "kind_rights": {} if profile.is_admin else profile.kind_rights,
        "is_admin": profile.is_admin,
        "is_default": profile.is_default,
        "user_count": user_count,
    }


@router.get("")
async def list_profiles(conn: ConnDep, _: ProfilesRead) -> dict[str, object]:
    profiles = await db_list_profiles(conn)
    out = []
    for profile in profiles:
        count = await db_count_users_with_profile(conn, profile.id)
        out.append(_payload(profile, count))
    return {"profiles": out, "catalog": catalog_payload(), "genres": genres_payload()}


@router.get("/kinds")
async def list_profile_kinds(conn: ConnDep, _: ProfilesRead) -> dict[str, object]:
    """Les lignes de la grille des droits par genre (ticket e33f145d), par genre : chaque
    clé réglable, son libellé et les espaces où elle existe. Pour la cartographie, les
    types des branches publiées de tous les espaces, lus dans l'index ; un réglage dont le
    type n'y est plus est signalé orphelin par l'écran, jamais refusé ni effacé. Domaine,
    dataset, asset et types de diagramme (ticket 6aee9bd6) : `fixed_kind_rows`."""
    rows: dict[str, list[dict[str, object]]] = {g: [] for g in GENRES}
    rows.update(fixed_kind_rows())
    for item in await db_known_carto_types(conn):
        base = catalog().get(str(item["archimate"]))
        kind = carto_kind(str(item["slug"]), base is not None and base.is_relation)
        rows[genre_of(kind)].append(
            {"kind": kind, "label": item["title"], "spaces": item["spaces"]}
        )
    return {"genres": [{**g, "kinds": rows[str(g["genre"])]} for g in genres_payload()]}


@router.post("", status_code=201)
async def create_profile(
    conn: ConnDep, user: ProfilesWrite, body: ProfileBody
) -> dict[str, object]:
    name = body.name.strip()
    if not name:
        raise ApiError("invalid_request", status_code=400, fields=["profile_name_required"])
    caps = _clean_capabilities(body.capabilities)
    kinds = _clean_kind_rights(body.kind_rights) or {}
    slug = body.slug.strip()
    if slug and not is_valid_slug(slug):
        raise ApiError("invalid_request", status_code=400, fields=["profile_slug_invalid"])
    await _refuse_if_exceeds(conn, user, caps, kinds)
    if not slug:
        slug = await free_slug(conn, "profiles", slugify(name, fallback="profil"))
    try:
        async with audited(
            conn,
            user,
            CREATED,
            "profile",
            detail=_audit_detail(caps, kinds),
        ) as entry:
            profile = await db_create_profile(
                conn, name, body.description.strip(), caps, slug, kinds
            )
            entry.target(profile.id, profile.name)
    except ProfileSlugTakenError:
        raise ApiError("profile_slug_taken", status_code=409, slug=slug) from None
    except ProfileNameTakenError:
        raise ApiError("profile_name_taken", status_code=409, name=name) from None
    log.info("profile_created", profile_id=str(profile.id), author=user.email)
    return _payload(profile, 0)


@router.post("/{profile_id}/duplicate", status_code=201)
async def duplicate_profile(
    conn: ConnDep, user: ProfilesWrite, profile_id: uuid.UUID
) -> dict[str, object]:
    source = await db_get_profile(conn, profile_id)
    if source is None:
        raise ApiError("profile_not_found", status_code=404)
    caps = sorted(ALL_CAPABILITIES) if source.is_admin else source.capabilities
    # La copie de l'Administrateur porte toutes les capacités : elle aussi passe la règle.
    await _refuse_if_exceeds(conn, user, caps, {} if source.is_admin else source.kind_rights)
    base = f"{source.name} (copie)"
    name, suffix = base, 2
    while True:
        try:
            async with audited(
                conn, user, CREATED, "profile", detail={"duplicated_from": source.name}
            ) as entry:
                copy = await db_create_profile(
                    conn,
                    name,
                    source.description,
                    caps,
                    await db_free_profile_slug(conn, f"{source.slug or 'profil'}-copie"),
                    {} if source.is_admin else source.kind_rights,
                )
                entry.target(copy.id, copy.name)
            break
        except ProfileNameTakenError:
            name = f"{base} {suffix}"
            suffix += 1
    log.info(
        "profile_duplicated", profile_id=str(copy.id), source=str(profile_id), author=user.email
    )
    return _payload(copy, 0)


@router.put("/{profile_id}")
async def update_profile(
    conn: ConnDep, user: ProfilesWrite, profile_id: uuid.UUID, body: ProfileBody
) -> dict[str, object]:
    source = await db_get_profile(conn, profile_id)
    if source is None:
        raise ApiError("profile_not_found", status_code=404)
    if source.is_admin:
        # Le profil administrateur ne se modifie pas.
        raise ApiError("profile_admin_protected", status_code=409)
    name = body.name.strip()
    if not name:
        raise ApiError("invalid_request", status_code=400, fields=["profile_name_required"])
    caps = _clean_capabilities(body.capabilities)
    cleaned = _clean_kind_rights(body.kind_rights)
    kinds = source.kind_rights if cleaned is None else cleaned
    await _refuse_if_exceeds(conn, user, caps, kinds, source)
    detail = _audit_detail(caps, kinds)
    try:
        async with audited(conn, user, UPDATED, "profile", profile_id, name, detail):
            profile = await db_update_profile(
                conn, profile_id, name, body.description.strip(), caps, kinds
            )
    except ProfileNameTakenError:
        raise ApiError("profile_name_taken", status_code=409, name=name) from None
    except ProfileNotFoundError:
        raise ApiError("profile_not_found", status_code=404) from None
    count = await db_count_users_with_profile(conn, profile_id)
    log.info("profile_updated", profile_id=str(profile_id), author=user.email)
    return _payload(profile, count)


@router.delete("/{profile_id}", status_code=204)
async def delete_profile(conn: ConnDep, user: ProfilesWrite, profile_id: uuid.UUID) -> None:
    source = await db_get_profile(conn, profile_id)
    if source is None:
        raise ApiError("profile_not_found", status_code=404)
    if source.is_admin:
        raise ApiError("profile_admin_protected", status_code=409)
    if source.is_default:
        # Le profil par défaut ne se supprime pas tant qu'il porte la marque.
        raise ApiError("profile_default_protected", status_code=409)
    count = await db_count_users_with_profile(conn, profile_id)
    if count > 0:
        raise ApiError("profile_in_use", status_code=409, count=count)
    mappings = await db_count_mappings_for_profile(conn, profile_id)
    if mappings > 0:
        # Un profil visé par une correspondance OIDC n'est pas supprimable.
        raise ApiError("profile_in_mapping", status_code=409, count=mappings)
    configs = await db_count_configs_for_profile(conn, profile_id)
    if configs > 0:
        # Un profil appliqué par une configuration d'inscription (ticket 572f1c2e) non
        # plus : sa suppression ferait échouer la contrainte de la table.
        raise ApiError("profile_in_signup_config", status_code=409, count=configs)
    async with audited(conn, user, DELETED, "profile", profile_id, source.name):
        await db_delete_profile(conn, profile_id)
    log.info("profile_deleted", profile_id=str(profile_id), author=user.email)


@router.post("/{profile_id}/default")
async def set_default(
    conn: ConnDep, user: ProfilesWrite, profile_id: uuid.UUID
) -> dict[str, object]:
    source = await db_get_profile(conn, profile_id)
    if source is None:
        raise ApiError("profile_not_found", status_code=404)
    if source.is_admin:
        # L'Administrateur ne peut pas être le profil par défaut (il ouvrirait
        # tous les droits à quiconque se connecte).
        raise ApiError("profile_admin_default", status_code=409)
    # Le profil par défaut est donné à chaque compte qui arrive : le marquer, c'est
    # l'attribuer (ticket 2ea36fe8), avec la même règle qu'un profil personnel.
    refusal = await resolve_profile_grant_refusal(conn, user, source)
    if refusal is not None:
        log.warning(
            "profile_grant_refused", reason=refusal, profile=str(profile_id), author=user.email
        )
        raise ApiError(refusal, status_code=403)
    async with audited(
        conn, user, UPDATED, "profile", profile_id, source.name, {"change": "default"}
    ):
        profile = await db_set_default_profile(conn, profile_id)
    count = await db_count_users_with_profile(conn, profile_id)
    log.info("profile_default_set", profile_id=str(profile_id), author=user.email)
    return _payload(profile, count)
