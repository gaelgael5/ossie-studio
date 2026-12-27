"""Créer, modifier un profil ou le marquer « par défaut », avec leurs garde-fous.

Cause commune n° 6 (ticket aae92938) : la règle vit dans la fonction qui écrit, pas dans la
route. Décision de Gael du 11/12/2026 (ticket 2ea36fe8) : un non-administrateur n'ajoute à un
profil aucune capacité ni aucun droit par type qu'il n'a pas lui-même ; le profil par défaut
est donné à chaque compte qui arrive, le marquer c'est l'attribuer. Chaque fonction lève
`GrantRefusedError` avant toute écriture.

Les écritures brutes (`db_*` de `profiles/service.py`) ne sont appelées que d'ici, sauf la
suppression d'un profil que plus rien n'utilise : le test
`backend/tests/test_grant_write_paths.py` le vérifie.
"""

from __future__ import annotations

import asyncpg

from ossie_studio.models import Profile, User
from ossie_studio.profiles.service import (
    db_create_profile,
    db_set_default_profile,
    db_update_profile,
)
from ossie_studio.users.grants import (
    PROFILE_EXCEEDS_OWN_RIGHTS,
    GrantRefusedError,
    kind_rights_added_beyond_author,
    missing_for_profile_edit,
    refuse,
    resolve_profile_grant_refusal,
)


async def _refuse_if_exceeds(
    conn: asyncpg.Connection,
    author: User,
    caps: list[str],
    kinds: dict[str, list[str]],
    before: Profile | None,
) -> None:
    """Refuse (`profile_exceeds_own_rights`, avec les capacités et les droits par type en
    trop) ce qu'un non-administrateur ajouterait à un profil sans l'avoir lui-même. Seul
    l'ajout compte : ce que `before` portait déjà n'empêche pas d'enregistrer."""
    missing = await missing_for_profile_edit(conn, author, caps, kinds, before)
    # Ticket B6 : un droit par type que l'auteur n'a pas (sa capacité est restreinte par le
    # profil d'une équipe) ne s'ajoute pas non plus.
    beyond = await kind_rights_added_beyond_author(conn, author, caps, kinds, before)
    if missing or beyond:
        extra: dict[str, object] = {"kind_rights": beyond} if beyond else {}
        raise GrantRefusedError(PROFILE_EXCEEDS_OWN_RIGHTS, capabilities=missing, **extra)


async def new_profile(
    conn: asyncpg.Connection,
    author: User,
    name: str,
    description: str,
    capabilities: list[str],
    slug: str | None = None,
    kind_rights: dict[str, list[str]] | None = None,
) -> Profile:
    """Crée un profil au nom de `author` (création ou copie d'un profil)."""
    await _refuse_if_exceeds(conn, author, capabilities, kind_rights or {}, None)
    return await db_create_profile(conn, name, description, capabilities, slug, kind_rights)


async def edit_profile(
    conn: asyncpg.Connection,
    author: User,
    before: Profile,
    name: str,
    description: str,
    capabilities: list[str],
    kind_rights: dict[str, list[str]],
) -> Profile:
    """Modifie le profil `before` au nom de `author`."""
    await _refuse_if_exceeds(conn, author, capabilities, kind_rights, before)
    return await db_update_profile(conn, before.id, name, description, capabilities, kind_rights)


async def mark_default_profile(conn: asyncpg.Connection, author: User, profile: Profile) -> Profile:
    """Marque `profile` comme profil par défaut : même règle que l'attribuer comme profil
    personnel (ticket 2ea36fe8)."""
    refuse(await resolve_profile_grant_refusal(conn, author, profile))
    return await db_set_default_profile(conn, profile.id)
