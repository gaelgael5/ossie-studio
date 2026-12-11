"""Les producteurs de contenu d'un type de la cartographie (epic bc81f597) : les gabarits du
type, l'arbre de ce qu'un gabarit peut contenir, l'aperçu de la fiche d'un objet (ticket
5e7cb508) et l'enregistrement des gabarits depuis l'onglet du type (ticket 28c8d16b).

Comme les autres écrans de la cartographie, ces routes voient la vue de la personne
(publié + son brouillon). Le calcul est celui de `cartographie.fiches`, le format celui de
`cartographie.gabarits`, jamais refaits ici. L'aperçu n'écrit rien : il rend la fiche que
la publication produira pour cet objet, avec le gabarit enregistré ou celui en cours de
saisie.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.fiches import (
    Linker,
    fiche_preview,
    save_gabarit_settings,
    type_tree,
)
from ossie_studio.cartographie.gabarits import (
    DEFAULT_CAP,
    MAX_TITLE,
    Case,
    Gabarit,
    check,
    normalized,
)
from ossie_studio.cartographie.model import CartoObject, object_ref
from ossie_studio.cartographie.visibility import CartoVisibility, space_lookup
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.page_links import carto_object_path
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


# Bornes de sécurité de la requête ; les refus métier ont leurs codes nommés.
_MAX_ENTRIES = 2000
_MAX_TEXT = 200
_MAX_CAP = 1_000_000


class CaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relation: str = Field(max_length=_MAX_TEXT)
    sens: str = Field(max_length=_MAX_TEXT)


class RelationPropertiesBody(CaseBody):
    """Les propriétés de la relation décochées pour une case (ticket 6991e1d8)."""

    proprietes: list[str] = Field(default_factory=list, max_length=_MAX_ENTRIES)


class TitleBody(CaseBody):
    # Le plafond métier (`MAX_TITLE`) est refusé avec un code nommé par `check`.
    titre: str = Field(max_length=MAX_TITLE * 10)


class SettingBody(BaseModel):
    """Le réglage d'un gabarit : ce qui y est décoché et retitré, et son plafond de lignes
    par section (un plafond sous 1 est refusé avec un code nommé par `check`)."""

    model_config = ConfigDict(extra="forbid")
    proprietes_decochees: list[str] = Field(default_factory=list, max_length=_MAX_ENTRIES)
    relations_decochees: list[CaseBody] = Field(default_factory=list, max_length=_MAX_ENTRIES)
    titres: list[TitleBody] = Field(default_factory=list, max_length=_MAX_ENTRIES)
    plafond_par_section: int = Field(default=DEFAULT_CAP, le=_MAX_CAP)
    proprietes_relation_decochees: list[RelationPropertiesBody] = Field(
        default_factory=list, max_length=_MAX_ENTRIES
    )


class GabaritBody(SettingBody):
    """Un gabarit reçu de l'onglet : son nom et son réglage. `vus` n'est jamais reçu : le
    serveur le range (`fiches.save_gabarit_settings`)."""

    nom: str = Field(max_length=_MAX_TEXT)


class GabaritsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gabarits: list[GabaritBody] = Field(default_factory=list, max_length=_MAX_ENTRIES)


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objet: str = Field(max_length=_MAX_TEXT)  # la clé de l'objet
    nom: str = Field(max_length=_MAX_TEXT)  # le nom du gabarit
    # Absent : le gabarit enregistré `nom` ; présent : le gabarit en cours de saisie.
    reglage: SettingBody | None = None


def gabarit_of(name: str, setting: SettingBody) -> Gabarit:
    """Le gabarit que décrit un réglage reçu, tel quel (normalisé et vérifié ensuite)."""
    return Gabarit(
        name,
        tuple(setting.proprietes_decochees),
        tuple(Case(c.relation, c.sens) for c in setting.relations_decochees),
        tuple((Case(t.relation, t.sens), t.titre) for t in setting.titres),
        cap=setting.plafond_par_section,
        unchecked_relation_properties=tuple(
            (Case(r.relation, r.sens), tuple(r.proprietes))
            for r in setting.proprietes_relation_decochees
        ),
    )


def object_linker() -> Linker:
    """Le lien vers la page d'un objet : son chemin seul (`carto_object_path`)."""

    def link(obj: CartoObject) -> str:
        return carto_object_path(obj.type, obj.key)

    return link


@router.get("/types/{slug}/gabarits")
async def get_gabarits(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, Any]:
    """Les gabarits du type, tels qu'enregistrés, et l'arbre de ce qu'un gabarit peut
    contenir (propriétés, cases de relation et leurs titres calculés)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await target.cartographie()
        tree = type_tree(space, slug)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        "gabarits": [g.payload() for g in space.gabarits.get(slug, [])],
        "arbre": tree.payload(),
    }


@router.put("/types/{slug}/gabarits")
async def save_gabarits_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: GabaritsBody,
) -> dict[str, Any]:
    """Remplace les gabarits du type, dans le brouillon (liste vide : section retirée).
    Rend les gabarits relus, l'arbre du type et la révision du brouillon."""
    items = [gabarit_of(b.nom, b) for b in body.gabarits]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"gabarits des producteurs de contenu du type {slug}",
            lambda root: save_gabarit_settings(root, slug, items),
        )
        space = await target.cartographie()
        tree = type_tree(space, slug)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        "gabarits": [g.payload() for g in space.gabarits.get(slug, [])],
        "arbre": tree.payload(),
        "revision": revision,
    }


@router.post("/types/{slug}/gabarits/apercu")
async def preview_fiche(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: PreviewBody,
) -> dict[str, Any]:
    """L'aperçu de la fiche d'un objet du type : son chemin, son texte et sa taille estimée
    en tokens. Rien n'est écrit. La fiche rend le contenu de l'objet : elle est refusée
    comme la page de l'objet à qui ne peut pas la consulter."""
    draft = None
    if body.reglage is not None:
        draft = normalized(gabarit_of(body.nom, body.reglage))
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await load_kind_rights(conn, user, space_id)
    try:
        if draft is not None:
            check([draft])
        space = await target.cartographie()
        ref = object_ref(slug, body.objet)
        if ref in space.objects:
            CartoVisibility(rights, space_lookup(space)).require(ref)
        link = object_linker()
        return fiche_preview(space, slug, body.objet, body.nom, draft, link)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
