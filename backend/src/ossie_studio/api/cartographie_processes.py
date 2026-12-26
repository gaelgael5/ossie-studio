"""Processus BPMN de la cartographie : liste en vignettes, créer, importer un fichier
BPMN, rattacher à un processus métier, supprimer (epic « Cartographie — processus
BPMN », ticket 7e061c3e) ; ouvrir dans l'éditeur urban-bpmn — boîte à outils, pose
d'un objet, objets rattachables — et enregistrer (ticket 48335b93).

Un processus = un fichier BPMN gardé tel quel (voir `cartographie.process`), écrit dans
le brouillon de la personne, sur toute branche. Les dates viennent de l'historique Git
de la branche ; un processus du seul brouillon n'en a pas encore.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import WorkdirDep
from ossie_studio.api.cartographie import api_error, cartographie_target, draft_states
from ossie_studio.api.cartographie_domains import create_in_domain, placing_domain
from ossie_studio.api.cartographie_objects import carto_history, dates_payload
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.list_index import ListIndex
from ossie_studio.authz.diagram_types import BPMN
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE, diagram_kind
from ossie_studio.cartographie.domains import unplace, with_domains
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.model import CARTO_DIR, split_ref
from ossie_studio.cartographie.process import (
    PROCESSES_DIR,
    Process,
    ProcessRead,
    Reference,
    check_bpmn_schema,
    delete_process,
    list_processes,
    new_process_xml,
    parse_process,
    preview,
    process_path,
    read_process,
    referenced_objects,
    renamed_process,
    resolve_reference,
    save_process,
    stored_description,
    stored_tags,
    with_description,
    with_detail,
    with_process_name,
)
from ossie_studio.cartographie.process_tools import (
    attach_choices,
    attach_types,
    process_drop,
    process_toolbox,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.read_guard import each_readable
from ossie_studio.slugs import slugify
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import PROCESS as PROCESS_REF

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/processus")

_PROCESSES_INDEX: ListIndex[list[dict[str, Any]]] = ListIndex()
# Un fichier BPMN d'atelier pèse quelques dizaines de Ko ; au-delà, c'est une erreur.
MAX_IMPORT_BYTES = 5_000_000


class ProcessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = ""
    name: str = ""
    detail_of: str | None = None  # clé du processus métier détaillé (facultatif)
    domain: str | None = None  # le domaine où le ranger, dans la même écriture (facultatif)


class ImportBody(ProcessBody):
    content: str = ""  # le fichier BPMN, tel quel


class CheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = ""
    filename: str = ""


class AttachBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detail_of: str | None = None


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""


class SaveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = ""  # le XML BPMN rendu par le composant
    # La description saisie sur la page (ticket 000d3a27) ; absente : celle du fichier est
    # gardée, comme les tags (bug C9). Le XML de l'éditeur, chargé une fois, porte la
    # description lue à l'ouverture : il ne fait pas foi pour elle.
    description: str | None = None


def _end(space: Cartographie, reference: Reference | None) -> dict[str, Any] | None:
    """Le processus métier détaillé : sa clé, son identifiant `type/CLÉ` (pour le
    lien vers sa fiche), son nom."""
    if reference is None:
        return None
    found = space.find(resolve_reference(space, reference))
    return {
        "key": reference.key,
        "ref": found[1].ref if found else reference.designation,
        "name": found[1].name if found else None,
        "exists": found is not None,
    }


def _pools(process: Process, space: Cartographie) -> list[str]:
    """Les noms des participants (piscines) : celui de l'objet pour un participant
    rattaché, sinon celui du fichier."""
    by_element = {r.element: r for r in process.references}
    names = []
    for shape in process.shapes:
        if shape.kind != "participant":
            continue
        ref = by_element.get(shape.element)
        found = space.find(resolve_reference(space, ref)) if ref else None
        names.append(found[1].name if found else shape.name)
    return [n for n in names if n]


def _summary(read: ProcessRead, space: Cartographie) -> dict[str, Any]:
    """Ce que montre la vignette d'un processus (sans dates ni état du brouillon)."""
    process = read.process
    base: dict[str, Any] = {
        "key": read.key,
        "path": read.path,
        "errors": len(read.problems),
    }
    if process is None:
        return {
            **base,
            "name": read.key,
            "readable": False,
            "detail_of": None,
            "participants": 0,
            "lanes": 0,
            "attached": 0,
            "pools": [],
            "preview": {"boxes": [], "links": []},
        }
    return {
        **base,
        "name": process.name or read.key,
        "readable": True,
        "detail_of": _end(space, process.detail_reference),
        "participants": process.participants,
        "lanes": process.lanes,
        "attached": len(process.attached()),
        "pools": _pools(process, space),
        "preview": preview(process, space),
    }


def _read_all(root: Path) -> list[dict[str, Any]]:
    space = read_cartographie(root)
    # Un fichier qui fait lever sa lecture est écarté et journalisé (enabler 95c13cb5) ;
    # la validation le nomme.
    return each_readable(
        list_processes(root),
        lambda key: _summary(read_process(root, key, space), space),
        event="carto_list_item_failed",
        kind="process",
    )


def _decorate(
    item: dict[str, Any], dates: dict[str, Any], states: dict[str, str]
) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {
        **item,
        "dates": dates_payload(dates.get(str(item["path"]))),
        "state": state if state in ("created", "modified") else None,
    }


@router.get("")
async def list_processes_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les processus de l'espace (vue de la personne), avec leur aperçu, leurs dates
    de publication et leur état dans le brouillon."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        key = (space_id, branch_id, workdir.user_id, workdir.published_only)
        items = _PROCESSES_INDEX.get(key, signature)
        if items is None:
            # Le domaine de chaque processus (enabler c3d55735) : la signature couvre
            # `cartographie/domaines/`, un rangement renouvelle donc la liste.
            items = await target.read(
                lambda root: with_domains(root, _read_all(root), PROCESS_REF, "key")
            )
            _PROCESSES_INDEX.put(key, signature, items)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, PROCESSES_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {"readonly": False, "processes": [_decorate(i, dates, states) for i in items]}


def _checked(content: str) -> str:
    if len(content.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise CartographieError("process_too_large", limit=MAX_IMPORT_BYTES)
    return content


@router.post("/verifier")
async def check_import(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CheckBody,
) -> dict[str, object]:
    """Les vérifications d'un fichier BPMN avant import (rien n'est écrit) : XML BPMN
    2.0 lisible, dessin présent, nombres, éléments rattachés, aperçu, nom et clé
    proposés."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), CREATE)
    stem = body.filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    try:
        process = parse_process(_checked(body.content))
        check_bpmn_schema(body.content)
    except CartographieError as exc:
        return {"valid": False, "error": {"code": exc.code, **exc.detail}}

    def read(root: Path) -> dict[str, Any]:
        return preview(process, read_cartographie(root))

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        shown = await target.read(read)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    name = process.name or stem
    return {
        "valid": True,
        "error": None,
        "has_diagram": process.has_diagram,
        "participants": process.participants,
        "lanes": process.lanes,
        "elements": process.elements,
        "flows": process.flows,
        "attached": len(process.references),
        "name": name,
        "suggested_key": f"PRC-{slugify(name or 'processus', fallback='processus').upper()}",
        "preview": shown,
    }


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path], object],
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend la vignette relue (dates, état)."""

    def write(root: Path) -> dict[str, Any]:
        fn(root)
        space = read_cartographie(root)
        return {**_summary(read_process(root, key, space), space)}

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item, revision = await target.write(intent, write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, PROCESSES_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {**_decorate(item, dates, states), "revision": revision}


def _detail(root: Path, designation: str | None) -> tuple[str | None, str]:
    """La clé et le slug du type (« processus-metier ») du processus métier détaillé,
    tels que l'extension les garde ; `designation` : `type/CLÉ` ou une clé seule."""
    if designation is None:
        return None, ""
    found = read_cartographie(root).find(designation)
    if found is not None:
        return found[1].key, found[1].type
    type_slug, key = split_ref(designation)
    return key, type_slug or ""


# Gael (13/12/2026) : « le verrouillage de l'objet ne sert qu'à empêcher de modifier
# l'objet, pas à empêcher de le référencer » : rattacher un document de détail à un objet
# verrouillé, ou l'en détacher, est permis (la règle du 06/12, tickets fb3e6ee5 et
# 8e3d90ce, qui le refusait est levée). Le verrou protège le fichier de l'objet.


@router.post("", status_code=201)
async def create_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ProcessBody,
) -> dict[str, object]:
    """Crée un processus : un fichier BPMN avec un événement de début, rattaché (ou
    non) au processus métier dont il est le détail."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), CREATE)
    key, name = body.key.strip(), body.name.strip()
    if not name:
        raise api_error(CartographieError("process_name_missing"))
    detail = (body.detail_of or "").strip() or None
    domain = await placing_domain(conn, user, space_id, PROCESS_REF, body.domain)

    def write(root: Path) -> None:
        text = new_process_xml(key, name, *_detail(root, detail))
        create_in_domain(
            root, PROCESS_REF, key, domain, lambda: save_process(root, key, text, create=True)
        )

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"crée le processus {key}", key, write,
    )  # fmt: skip


@router.post("/importer", status_code=201)
async def import_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ImportBody,
) -> dict[str, object]:
    """Importe un fichier BPMN produit par un autre outil : gardé tel quel (éléments,
    identifiants, dessin), seuls l'`id` du document (la clé), le nom (s'il est changé)
    et le rattachement au processus métier sont retouchés. Un fichier illisible ou sans
    dessin est refusé ; rien n'est écrit."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), CREATE)
    key, name = body.key.strip(), body.name.strip()
    detail = (body.detail_of or "").strip() or None
    domain = await placing_domain(conn, user, space_id, PROCESS_REF, body.domain)

    def write(root: Path) -> None:
        text = _checked(body.content)
        parse_process(text)
        if name:
            text = with_process_name(text, name)
        if detail:
            text = with_detail(text, *_detail(root, detail))
        create_in_domain(
            root, PROCESS_REF, key, domain, lambda: save_process(root, key, text, create=True)
        )

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"importe le processus {key}", key, write,
    )  # fmt: skip


@router.get("/{key}")
async def get_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Un processus : ce que montre sa vignette, et les problèmes trouvés à la lecture."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_process(root, key, space)
        return {
            **_summary(found, space),
            # Ce que montre le champ « Description » de la page (ticket 000d3a27).
            "description": found.process.description if found.process else "",
            "problems": [problem_payload(p) for p in found.problems],
        }

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, PROCESSES_DIR)
    return _decorate(item, dates, await draft_states(conn, workdir, branch_id))


@router.get("/{key}/contenu")
async def process_content(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Le fichier BPMN tel quel, et les objets qu'il référence avec leur nom à jour :
    ce que reçoit le composant à l'ouverture (`references`)."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_process(root, key, space)
        text = (root / found.path).read_text(encoding="utf-8")
        references = referenced_objects(found.process, space) if found.process else []
        return {"key": key, "content": text, "references": references}

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, object] = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


async def _read_space(
    conn: ConnDep,
    crypto: CryptoDep,
    user: User,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fn: Callable[[Path], dict[str, Any]],
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, object] = await target.read(fn)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


@router.get("/{key}/outils")
async def process_tools(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La boîte à outils de l'éditeur : « Liés au processus » (relations ArchiMate du
    processus métier détaillé), puis les autres objets de l'espace du même genre."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_process(root, key, space)
        process = found.process
        detail = process.detail_of if process else None
        tools = process_toolbox(space, process.detail_in(space) if process else None)
        return {"detail_of": detail, "groupes": tools}

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.get("/{key}/pose/{object_key:path}")
async def process_drop_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    object_key: str,
    collaboration: str = Query(default=""),
) -> dict[str, object]:
    """Ce que devient l'objet posé (nom, type, genre BPMN, membres d'une collaboration),
    avec l'avertissement de la relation qui manque. `collaboration` : celle que le
    dessin désigne en ce moment (sinon celle du fichier)."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_process(root, key, space)
        process = found.process
        detail = process.detail_in(space) if process else None
        collabs = (
            [resolve_reference(space, r) or r.key for r in process.collaborations]
            if process
            else []
        )
        current = collaboration.strip() or (collabs[0] if collabs else None)
        return process_drop(space, object_key, detail, current)

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.get("/{key}/rattachables")
async def process_attach_choices(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    element: str = Query(default=""),
) -> dict[str, object]:
    """Les objets qu'un élément du dessin peut désigner (`element` : son type BPMN,
    « bpmn:Lane »…) : participant → acteurs, couloir → rôles, objet de données →
    objets métier, stockage → applications, collaboration, processus métier."""

    def read(root: Path) -> dict[str, Any]:
        read_process(root, key)  # le processus doit exister
        space = read_cartographie(root)
        # Les types admis viennent avec (ticket 3a4044cb) : la fenêtre montre aussi
        # les types sans objet et propose d'en créer un.
        return {
            "element": element,
            "objets": attach_choices(space, element),
            **attach_types(space, element),
        }

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.put("/{key}")
async def save_process_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: SaveBody,
) -> dict[str, object]:
    """Enregistre ce que rend l'éditeur : le XML tel quel, après contrôle (BPMN lisible,
    dessin, références vers des clés existantes et du bon type) ; refusé sinon, rien
    n'est écrit."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), UPDATE)

    def write(root: Path) -> None:
        content = _checked(body.content)
        description = (
            body.description if body.description is not None else stored_description(root, key)
        )
        content = with_description(content, description)
        # Ticket 7658c23f : les tags ne viennent jamais de l'éditeur. Un dessin ouvert avant
        # un tag posé dans « Propriétés » le retirerait (ou remettrait un tag retiré) ; ceux
        # du fichier restent, seule la route des tags les change.
        save_process(root, key, content, create=False, tags=stored_tags(root, key))

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"enregistre le processus {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/rattacher")
async def attach_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: AttachBody,
) -> dict[str, object]:
    """Rattache le processus au processus métier dont il est le détail (vide : retire
    le rattachement). Seule la référence change dans le fichier."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), UPDATE)
    detail = (body.detail_of or "").strip() or None

    def write(root: Path) -> None:
        read_process(root, key)  # le processus doit exister
        text = (root / process_path(key)).read_text(encoding="utf-8")
        text = with_detail(text, *_detail(root, detail))
        save_process(root, key, text, create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"rattache le processus {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/renommer")
async def rename_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: RenameBody,
) -> dict[str, object]:
    """Renomme le processus (menu « Renommer… » de la vignette) : seul son nom change,
    et celui de son unique participant s'il portait le même ; la clé reste."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), UPDATE)
    name = body.name.strip()
    if not name:
        raise api_error(CartographieError("process_name_missing"))

    def write(root: Path) -> None:
        read_process(root, key)  # le processus doit exister
        text = (root / process_path(key)).read_text(encoding="utf-8")
        save_process(root, key, renamed_process(text, name), create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"renomme le processus {key}", key, write,
    )  # fmt: skip


@router.delete("/{key}")
async def delete_process_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Supprime le fichier du processus dans le brouillon ; jamais les objets rattachés."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), DELETE)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def remove(root: Path) -> None:
        delete_process(root, key)
        unplace(root, PROCESS_REF, key)

    try:
        _none, revision = await target.write(f"supprime le processus {key}", remove)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": key, "revision": revision}
