"""Écran « Référentiels » : modéliser un référentiel (epic « Référentiels »,
ticket « Page Référentiels et onglet Modèle »).

Lectures : la vue de la personne (publié + son brouillon) ; écritures : son
brouillon, par la brique « Format d'un référentiel » (`referentiels/`), jamais
autrement, y compris sur la branche racine (bug e7deb2b9). `readonly` reste
dans les réponses pour l'écran ; il est toujours faux aujourd'hui.

Enregistrer un modèle retire des valeurs les propriétés retirées du modèle ;
les valeurs obtenues doivent être valides pour le nouveau modèle (clé unique
comprise), sinon refus avec les problèmes. L'aperçu le dit avant d'enregistrer.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import WorkdirDep, space_credentials
from ossie_studio.api.common import ReferentielsRead, ReferentielsWrite, require_capability
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.list_index import ListIndex
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.imports.errors import ImportsError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.property_conditions import conditions_of, conditions_payloads
from ossie_studio.property_display import needs_icons, used_icons
from ossie_studio.referentiels import published
from ossie_studio.referentiels.constraint_publication import referentiels_targeting
from ossie_studio.referentiels.constraints import (
    TargetIndex,
    absent_problems,
    check_targets,
    choices,
    model_problems,
    refuse_new_absent,
    targets_of,
    validate_model_targets,
)
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import dump_model, model_internal
from ossie_studio.referentiels.model_change import ModelPreview, adapt_values, preview
from ossie_studio.referentiels.repo import (
    REFERENTIELS_DIR,
    Referentiel,
    delete_referentiel,
    follow_import_renames,
    is_internal,
    model_path,
    model_settings_after,
    read_icons,
    read_model_settings,
    read_referentiel,
    referentiel_dir,
    require_referentiel,
    write_model_settings,
    write_referentiel,
)
from ossie_studio.referentiels.service import ReferentielTarget
from ossie_studio.referentiels.values import check_values, sorted_values
from ossie_studio.slugs import is_valid_slug
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/referentiels")

HISTORY_LIMIT = 50

# Refus de lecture d'un référentiel illisible : un seul code pour l'écran.
_UNREADABLE = {"model_unreadable", "values_unreadable", "import_unreadable", "extend_unreadable"}


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""


class ModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: dict[str, Any]
    # Réglages d'affichage par propriété (fichier d'extension du modèle, ticket
    # 675c2a5a) ; absents : ceux du fichier suivent les renommages du modèle.
    proprietes: dict[str, dict[str, Any]] | None = None


class ValuesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: list[Any]


def api_error(exc: ImportsError) -> ApiError:
    code = "referentiel_unreadable" if exc.code in _UNREADABLE else exc.code
    extra: dict[str, object] = dict(exc.detail)
    if exc.problems:
        extra["problems"] = [p.payload() for p in exc.problems]
    return ApiError(code, status_code=exc.status if code == exc.code else 409, **extra)


async def referentiel_target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> ReferentielTarget:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    return ReferentielTarget(workdir, space, branch.git_ref, username, token, user.email)


def _touched(paths: list[str]) -> set[str]:
    """Les référentiels dont un fichier est dans la liste de chemins."""
    prefix = f"{REFERENTIELS_DIR}/"
    return {p.split("/")[1] for p in paths if p.startswith(prefix) and p.count("/") >= 2}


async def _unpublished(conn: ConnDep, workdir: DraftWorkdir, branch_id: uuid.UUID) -> set[str]:
    """Les référentiels que le brouillon de la personne touche. Sur les seuls
    chemins : charger les contenus coûtait des secondes sur un brouillon de
    plusieurs milliers d'objets (ticket 0373780f)."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return set()
    return _touched([path for path, _state in await db_list_object_states(conn, draft.id)])


# Index de la liste (ticket 0373780f, Gael : « le chargement de la liste des
# référentiels est assez long ; indexe-la ») : voir `api/list_index.py`.
_LIST_INDEX: ListIndex[list[dict[str, Any]]] = ListIndex()


async def read_in[T](target: ReferentielTarget, fn: Any) -> T:
    try:
        result: T = await target.read(fn)
    except ImportsError as exc:  # ReferentielError comprise (module commun d'import)
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


async def write_in[T](target: ReferentielTarget, intent: str, fn: Any) -> tuple[T, str | None]:
    try:
        result: tuple[T, str | None] = await target.write(intent, fn)
    except ImportsError as exc:  # ReferentielError comprise (module commun d'import)
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


# --- Référentiels à usage interne (ticket 46a4c5cb) --------------------------------------
# Gael : « quand le paramètre est à usage interne, les droits pour le voir sont à usage
# restreint et pour le modifier encore plus ». Deux capacités en plus de read/write.
# Sans `internal_read`, le référentiel n'existe pas pour la personne (404 : on ne révèle
# pas son existence) ; sans `internal_write`, il se lit sans se modifier (403). Seules
# les routes de l'écran et l'API publiée sont gardées : l'application elle-même (les
# icônes de la cartographie…) continue de le lire, c'est le sens d'« usage interne ».
INTERNAL_READ = "referentiels:internal_read"
INTERNAL_WRITE = "referentiels:internal_write"


@dataclass(frozen=True)
class InternalRights:
    read: bool
    write: bool


async def internal_rights(conn: ConnDep, user: User, space_id: uuid.UUID) -> InternalRights:
    caps = await load_capabilities(conn, user, space_id)
    return InternalRights(INTERNAL_READ in caps, INTERNAL_WRITE in caps)


def guard_internal(name: str, internal: bool, rights: InternalRights, *, write: bool) -> None:
    if not internal:
        return
    if not rights.read:
        raise ApiError("referentiel_not_found", status_code=404, name=name)
    if write and not rights.write:
        raise ApiError("referentiel_internal_forbidden", status_code=403, name=name)


def referentiel_access(write: bool) -> Callable[..., Awaitable[User]]:
    """Garde des routes d'un référentiel (`{name}` dans le chemin), imports compris :
    la capacité de base, puis celle d'un référentiel interne. Une dépendance plutôt
    qu'un test dans chaque route : les routes communes d'import la reçoivent telle
    quelle (`ImportAdapter`), sans connaître la règle."""
    base = require_capability("referentiels:write" if write else "referentiels:read")

    async def dependency(
        request: Request,
        conn: ConnDep,
        crypto: CryptoDep,
        workdir: DraftWorkdirDep,
        space_id: uuid.UUID,
        branch_id: uuid.UUID,
        name: str,
    ) -> User:
        user = await base(request, conn)
        rights = await internal_rights(conn, user, space_id)
        if rights.read and (rights.write or not write):
            return user  # rien à lire : la personne a tous les droits utiles
        target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
        try:
            internal: bool = await target.read(lambda root: is_internal(root, name))
        except WorkdirError as exc:
            raise ApiError(exc.code, status_code=502) from None
        guard_internal(name, internal, rights, write=write)
        return user

    return dependency


ReferentielRead = Annotated[User, Depends(referentiel_access(write=False))]
ReferentielWrite = Annotated[User, Depends(referentiel_access(write=True))]


def _detail(
    ref: Referentiel,
    unpublished: bool,
    readonly: bool,
    settings: dict[str, dict[str, Any]] | None = None,
    icons: dict[str, Any] | None = None,
    constraint_problems: list[Any] | None = None,
) -> dict[str, object]:
    return {
        "name": ref.name,
        "title": str(ref.model.get("title") or ref.name),
        "model": ref.model,
        "model_yaml": dump_model(ref.model),
        "model_path": model_path(ref.name),
        "count": len(ref.values),
        "internal": model_internal(ref.model),
        "unpublished": unpublished,
        "readonly": readonly,
        # Réglages d'affichage par propriété, toutes clés comprises (ticket 675c2a5a).
        "proprietes": settings or {},
        # Les icônes qu'emploient les affichages par valeur (ticket 1341837e).
        "icones": icons or {},
        # Ticket f3363062, critère 8 : un modèle venu de Git qui vise un référentiel absent
        # (ou à clé composée) est signalé à la lecture ; seul son enregistrement est refusé.
        "constraint_problems": [p.payload() for p in constraint_problems or []],
    }


def _settings_and_icons(root: Path, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Les réglages par propriété du modèle et les icônes qu'ils emploient."""
    settings = read_model_settings(root, name)
    icons = used_icons(settings, read_icons(root)) if needs_icons(settings) else {}
    return settings, icons


def _starter_model(label: str) -> dict[str, Any]:
    """Un nouveau référentiel : une propriété `code`, qui en est la clé (un
    modèle valide demande au moins une propriété et une clé)."""
    return {
        "title": label,
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string", "title": "Code"}},
    }


@router.get("")
async def list_referentiels(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        signature, draft_paths = await target.signature(f"{REFERENTIELS_DIR}/")
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    key = (space_id, branch_id, workdir.user_id, workdir.published_only)
    cached = _LIST_INDEX.get(key, signature)
    if cached is None:
        items: list[dict[str, Any]] = await read_in(target, published.summaries)
        _LIST_INDEX.put(key, signature, items)
    else:
        items = cached
    touched = _touched(draft_paths)
    # Un référentiel interne n'est listé qu'avec `internal_read` (ticket 46a4c5cb).
    rights = await internal_rights(conn, user, space_id)
    return {
        "readonly": False,
        "referentiels": [
            {**item, "unpublished": item["name"] in touched}
            for item in items
            if rights.read or not item.get("internal")
        ],
    }


@router.post("", status_code=201)
async def create_referentiel(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateBody,
) -> dict[str, object]:
    label, slug = body.label.strip(), body.slug.strip()
    fields = [
        f
        for f, bad in (("label_required", not label), ("slug_invalid", not is_valid_slug(slug)))
        if bad
    ]
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    ref: Referentiel
    ref, _rev = await write_in(
        target,
        f"crée {slug}",
        lambda root: write_referentiel(root, slug, _starter_model(label), [], create=True),
    )
    return _detail(ref, True, False)


@router.get("/{name}")
async def get_referentiel(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)

    def read(root: Path) -> tuple[Referentiel, Any, list[Any]]:
        ref = read_referentiel(root, name)
        broken = check_targets(root, name, ref.model, internal=rights.read)
        return ref, _settings_and_icons(root, name), broken

    found: tuple[Referentiel, Any, list[Any]] = await read_in(target, read)
    ref, (settings, icons), broken = found
    touched = await _unpublished(conn, workdir, branch_id)
    return _detail(ref, name in touched, False, settings, icons, broken)


def _icons_payload(root: Path, name: str) -> dict[str, object]:
    require_referentiel(root, name)
    icons = read_icons(root)
    listed = None if icons is None else [{"code": c, **i} for c, i in sorted(icons.items())]
    return {"icons": listed}


@router.get("/{name}/affichage")
async def get_display(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Les icônes du référentiel `icones` (None : il manque), pour la fenêtre
    « Personnaliser l'affichage » de l'onglet Modèle (ticket 1341837e)."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    payload: dict[str, object] = await read_in(target, lambda root: _icons_payload(root, name))
    return payload


@router.post("/{name}/modele/apercu")
async def preview_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ModelBody,
) -> dict[str, object]:
    """Ce que deviendraient les valeurs existantes avec ce modèle (rien n'est écrit)."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)
    ref: Referentiel
    problems: list[Any]
    ref, problems = await read_in(
        target,
        lambda root: (
            read_referentiel(root, name),
            model_problems(root, name, body.model, internal=rights.read),
        ),
    )
    if problems:
        # Ticket f3363062 : un référentiel visé absent ou à clé composée se dit avant
        # d'enregistrer, comme un problème de forme.
        return ModelPreview(problems, len(ref.values), 0, {}).payload()
    # Le modèle actuel : l'aperçu reconnaît une propriété renommée comme le fera
    # l'enregistrement, au lieu d'annoncer la perte de ses valeurs (ticket a5d937cd).
    return preview(body.model, ref.values, ref.model).payload()


@router.put("/{name}/modele")
async def save_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ModelBody,
) -> dict[str, object]:
    """Enregistre le modèle dans le brouillon ; les propriétés renommées le sont
    aussi dans les valeurs, les propriétés retirées en sont retirées, et les valeurs
    doivent rester valides (clé unique comprise)."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)

    def write(root: Path) -> Referentiel:
        current = read_referentiel(root, name)
        # Poser ou retirer « usage interne » demande `internal_write` (ticket 46a4c5cb) :
        # sans cela, on pourrait retirer le référentiel à soi-même ou aux autres.
        flag = body.model.get("x-interne") is True
        if flag != model_internal(current.model) and not rights.write:
            raise ReferentielError("referentiel_internal_forbidden", 403, name=name)
        # Réglages d'affichage (ticket 675c2a5a) : ceux envoyés avec le modèle, sinon
        # ceux du fichier, qui suivent les renommages et retraits de propriétés ; un
        # contrôle mal réglé (ticket 2cdb871a) est refusé avant toute écriture.
        settings = model_settings_after(root, name, current.model, body.model, body.proprietes)
        # Ticket f3363062 : les référentiels visés existent et ont une clé simple. Les
        # valeurs déjà là ne sont pas revérifiées contre eux (elles seront signalées) :
        # poser une contrainte ne fait pas refuser l'enregistrement du modèle.
        # Un référentiel interne ne se vise que par qui peut le voir (ticket dc5df68a).
        validate_model_targets(root, name, body.model, internal=rights.read)
        # Avec le modèle actuel (ticket a5d937cd) : une propriété renommée garde sa
        # donnée sous son nouveau nom, par la même règle que les réglages ci-dessus ;
        # sans lui elle était retirée des valeurs, ou l'enregistrement refusé si elle
        # est obligatoire.
        values, _removed = adapt_values(body.model, current.values, current.model)
        saved = write_referentiel(root, name, body.model, values, create=False)
        write_model_settings(root, name, settings)
        # Les imports déclarés suivent les renommages (Gael, 11/12/2026, ticket fdc18553).
        follow_import_renames(root, name, current.model, body.model)
        return saved, _settings_and_icons(root, name)

    (ref, (settings, icons)), revision = await write_in(target, f"modèle de {name}", write)
    return {**_detail(ref, True, False, settings, icons), "revision": revision}


@router.get("/{name}/valeurs")
async def get_values(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Les valeurs (vue de la personne), triées par clé ; avec des conditions
    d'affichage dans le modèle, `conditions` donne pour chacune les propriétés qu'elles
    cachent (ticket b808461a : une cellule vide dans la liste)."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)
    ref: Referentiel
    settings: dict[str, Any]

    def read(root: Path) -> tuple[Referentiel, dict[str, Any], dict[str, Any] | None]:
        ref = read_referentiel(root, name)
        # La liste de choix d'un champ contraint (ticket f3363062) : les clés et labels de
        # chaque référentiel visé, lus ici une fois, pas à chaque champ ouvert. Ceux d'un
        # référentiel interne, seulement pour qui peut le voir (ticket dc5df68a).
        offered = (
            choices(root, name, ref.model, ref.values, internal=rights.read)
            if targets_of(ref.model)
            else None
        )
        return ref, read_model_settings(root, name), offered

    found: tuple[Referentiel, dict[str, Any], dict[str, Any] | None] = await read_in(target, read)
    ref, settings, offered = found
    values = sorted_values(ref.model, ref.values)
    out: dict[str, object] = {"values": values, "count": len(ref.values)}
    if offered is not None:
        out["choices"] = offered
    if conditions_of(settings):
        # Toute la liste en un appel au processus d'évaluation, attendu dans un fil
        # (ticket f285aac7) : la boucle du serveur continue de servir les autres.
        out["conditions"] = await asyncio.to_thread(conditions_payloads, settings, values)
    return out


@router.post("/{name}/valeurs/verification")
async def verify_values(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ValuesBody,
) -> dict[str, object]:
    """Les problèmes d'une liste de valeurs pour le modèle actuel, sans rien
    écrire : chacun désigne la valeur (`index`) et le champ (`field`). `warnings`, pour un
    modèle à champs contraints (ticket f3363062) : les valeurs absentes de leur référentiel
    visé qui étaient déjà là ; signalées, elles ne bloquent pas l'enregistrement."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)

    def check(root: Path) -> tuple[list[Any], list[Any] | None]:
        ref = read_referentiel(root, name)
        problems = check_values(ref.model, body.values)
        if not targets_of(ref.model):
            return problems, None
        index = TargetIndex(root, (name, ref.model, body.values), internal=rights.read)
        absent, kept = absent_problems(ref.model, body.values, ref.values, index)
        return sorted(problems + absent), kept

    checked: tuple[list[Any], list[Any] | None] = await read_in(target, check)
    problems, warnings = checked
    out: dict[str, object] = {"ok": not problems, "problems": [p.payload() for p in problems]}
    if warnings is not None:
        out["warnings"] = [p.payload() for p in warnings]
    return out


@router.put("/{name}/valeurs")
async def save_values(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ValuesBody,
) -> dict[str, object]:
    """Enregistre la liste complète des valeurs dans le brouillon, triée par clé ;
    refus (« values_invalid ») si elle n'est pas valide pour le modèle."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await internal_rights(conn, user, space_id)

    def write(root: Path) -> Referentiel:
        current = read_referentiel(root, name)
        # Ticket f3363062 : une valeur nouvelle absente de son référentiel visé est
        # refusée ; celle qui était déjà là passe (elle est signalée).
        refuse_new_absent(
            root, name, current.model, body.values, current.values, internal=rights.read
        )
        return write_referentiel(root, name, current.model, body.values, create=False)

    ref: Referentiel
    ref, revision = await write_in(target, f"valeurs de {name}", write)
    return {"values": ref.values, "count": len(ref.values), "revision": revision}


@router.delete("/{name}")
async def delete_referentiel_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Supprime le référentiel dans le brouillon (ticket e2518639). Refus
    « referentiel_in_use » tant qu'un type de la cartographie y lie une propriété :
    le type deviendrait invalide. Refus « referentiel_targeted » tant qu'un autre
    référentiel le vise par une contrainte (ticket 6ee89aff). Les liens d'assets, eux,
    deviennent « cassés » et sont signalés (ticket 8269c642) : ils ne bloquent pas."""
    target = await referentiel_target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> None:
        require_referentiel(root, name)
        space = read_cartographie(root)
        users = sorted(
            {
                str(space.types[slug].title or slug) if slug in space.types else slug
                for slug, links in space.links.items()
                if any(link.referentiel == name for link in links)
            },
            key=str.casefold,
        )
        if users:
            raise ReferentielError("referentiel_in_use", 409, name=name, types=", ".join(users))
        # Décision 3 du ticket 6ee89aff (Gael : « oui sur tes choix ») : refusé tant que la
        # contrainte existe, comme pour la cartographie ci-dessus ; le modèle qui le vise
        # deviendrait invalide, et chacune de ses valeurs bloquerait la publication.
        targeting = referentiels_targeting(root, name)
        if targeting:
            raise ReferentielError(
                "referentiel_targeted", 409, name=name, referentiels=", ".join(targeting)
            )
        delete_referentiel(root, name)

    _none: None
    _none, revision = await write_in(target, f"supprime {name}", write)
    return {"deleted": name, "revision": revision}


@router.get("/{name}/historique")
async def referentiel_history(
    conn: ConnDep,
    crypto: CryptoDep,
    _: ReferentielRead,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Les commits publiés qui ont touché le référentiel (un brouillon n'a pas
    d'histoire)."""
    try:
        rel = referentiel_dir(name)
    except ImportsError as exc:  # ReferentielError comprise (module commun d'import)
        raise api_error(exc) from None
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        commits = await manager.path_log(
            space.id, branch.git_ref, space.repo_url, username, token, rel, HISTORY_LIMIT
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        "commits": [
            {"sha": c.sha, "author": c.author, "date": c.date, "message": c.message}
            for c in commits
        ]
    }
