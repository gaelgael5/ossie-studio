"""Contrôle des droits par type de la cartographie (ticket e33f145d) : chaque écriture
d'objet contre l'action sur son type, chaque écriture de relation contre l'action sur
son type de relation. La règle elle-même est dans `authz/kind_rights.py` ; ici, on ne fait
que dire si un type est un type de relation, et refuser.

Un type de relation se reconnaît à son type ArchiMate (`x-archimate`, figé à la création
du type) : lire le fichier du type suffit, sans lire toute la cartographie.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from ossie_studio.authz.kind_rights import (
    CARTO_OBJECT,
    CARTO_RELATION,
    CREATE,
    UPDATE,
    KindRights,
    carto_kind,
)
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import parse_type, split_ref, type_path
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.errors import ApiError
from ossie_studio.slugs import is_valid_slug


def is_relation_type(root: Path, type_slug: str) -> bool:
    """Le type est-il un type de relation ? Un type absent ou illisible est lu comme un
    type d'objet : l'écriture qui suit le refusera de toute façon (type inconnu), et le
    contrôle n'a pas à deviner un genre qu'il ne peut pas lire."""
    if not is_valid_slug(type_slug):
        return False
    file = root / type_path(type_slug)
    if not file.is_file():
        return False
    try:
        ctype = parse_type(type_slug, file.read_text(encoding="utf-8"))
    except (CartographieError, UnicodeDecodeError):
        return False
    base = catalog().get(ctype.archimate)
    return base is not None and base.is_relation


def kinds_of(root: Path, type_slugs: Iterable[str]) -> dict[str, str]:
    return {slug: carto_kind(slug, is_relation_type(root, slug)) for slug in set(type_slugs)}


def refusal(rights: KindRights, kind: str, action: str) -> ApiError:
    """Refus nommé quand un profil règle ce type ; sinon le refus d'avant (`forbidden`),
    pour qu'un profil sans réglage par type se comporte exactement comme avant."""
    if rights.names(kind):
        return ApiError("kind_forbidden", status_code=403, kind=kind, action=action)
    return ApiError("forbidden", status_code=403)


async def carto_kinds(
    target: CartographieTarget, rights: KindRights, type_slugs: Iterable[str]
) -> dict[str, str]:
    """Le genre de chaque type. Sans réglage par type sur la cartographie, le genre ne
    change rien à la décision (les deux genres se replient sur `cartographie:write`) :
    on évite alors de lire les types, et l'écriture coûte ce qu'elle coûtait avant."""
    slugs = list(type_slugs)
    if not (rights.restricts(CARTO_OBJECT) or rights.restricts(CARTO_RELATION)):
        return {slug: carto_kind(slug, False) for slug in slugs}
    result: dict[str, str] = await target.read(lambda root: kinds_of(root, slugs))
    return result


async def require_carto_action(
    target: CartographieTarget, rights: KindRights, type_slug: str, action: str
) -> None:
    """Refuse (403) si la personne ne peut pas faire `action` sur ce type. Le serveur fait
    foi : le masquage des boutons à l'écran n'est jamais la protection."""
    kind = (await carto_kinds(target, rights, [type_slug]))[type_slug]
    if not rights.allows(kind, action):
        raise refusal(rights, kind, action)


async def require_drawing_rights(
    target: CartographieTarget,
    rights: KindRights,
    updated_refs: Iterable[str],
    created_types: Iterable[str],
) -> None:
    """L'enregistrement d'un modèle : « modifier » sur le type de chaque objet modifié
    dans l'inspecteur, « créer » sur le type de chaque relation tracée. Tout ou rien,
    comme l'enregistrement lui-même."""
    wanted = [(split_ref(ref)[0] or "", UPDATE) for ref in updated_refs]
    wanted += [(slug, CREATE) for slug in created_types]
    if not wanted:
        return
    kinds = await carto_kinds(target, rights, {slug for slug, _a in wanted if slug})
    for slug, action in wanted:
        # Sans type lisible (clé seule, forme d'avant) : le genre « objet » sans type, qui
        # suit les capacités — jamais un passe-droit.
        kind = kinds.get(slug) or CARTO_OBJECT
        if not rights.allows(kind, action):
            raise refusal(rights, kind, action)
