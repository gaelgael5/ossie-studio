"""Décisions DMN de la cartographie : liste en vignettes, créer, importer un fichier DMN,
rattacher à l'objet détaillé, supprimer (ticket c5a78542, epic « Cartographie —
décisions DMN »), sur le modèle de l'onglet Processus (Gael, 30/11 : « ok ») ; ouvrir dans
l'éditeur urban-dmn — contenu avec les noms à jour, boîte à outils — et enregistrer
(ticket 370d1409).

Une décision = un fichier DMN gardé tel quel (voir `cartographie.decision`), écrit dans
le brouillon de la personne, sur toute branche. Les dates viennent de l'historique Git
de la branche ; une décision du seul brouillon n'en a pas encore.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import WorkdirDep
from ossie_studio.api.cartographie import api_error, cartographie_target, draft_states
from ossie_studio.api.cartographie_domains import create_in_domain, placing_domain
from ossie_studio.api.cartographie_objects import carto_history, dates_payload
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.list_index import ListIndex
from ossie_studio.authz.diagram_types import DMN
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE, diagram_kind
from ossie_studio.cartographie.decision import (
    DECISIONS_DIR,
    DecisionRead,
    Reference,
    decision_path,
    delete_decision,
    list_decisions,
    new_decision_xml,
    parse_decision,
    preview,
    read_decision,
    referenced_objects,
    renamed_decision,
    resolve_reference,
    save_decision,
    stored_tags,
    with_decision_name,
    with_description,
    with_detail,
)
from ossie_studio.cartographie.decision_tools import (
    decision_attach_choices,
    decision_attach_types,
    decision_toolbox,
    dmn_type_styles,
)
from ossie_studio.cartographie.domains import unplace, with_domains
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.model import CARTO_DIR, split_ref
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.read_guard import each_readable
from ossie_studio.slugs import slugify
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import DECISION as DECISION_REF

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/decisions")

_DECISIONS_INDEX: ListIndex[list[dict[str, Any]]] = ListIndex()
# Un fichier DMN d'atelier pèse quelques dizaines de Ko ; au-delà, c'est une erreur.
MAX_IMPORT_BYTES = 5_000_000


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = ""
    name: str = ""
    detail_of: str | None = None  # l'objet détaillé, `type/CLÉ` ou clé (facultatif)
    domain: str | None = None  # le domaine où le ranger, dans la même écriture (facultatif)


class ImportBody(DecisionBody):
    content: str = ""  # le fichier DMN, tel quel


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
    content: str = ""  # le XML DMN rendu par le composant
    # La description saisie sur la page (ticket 000d3a27) ; absente : le XML rendu par
    # le composant fait foi (il garde l'élément standard qui la porte).
    description: str | None = None


def _end(space: Cartographie, reference: Reference | None) -> dict[str, Any] | None:
    """L'objet détaillé : sa clé, son identifiant `type/CLÉ` (lien vers sa fiche), son
    nom."""
    if reference is None:
        return None
    found = space.find(resolve_reference(space, reference))
    return {
        "key": reference.key,
        "ref": found[1].ref if found else reference.designation,
        "name": found[1].name if found else None,
        "exists": found is not None,
    }


_EMPTY_COUNTS = {"decisions": 0, "inputs": 0, "sources": 0, "knowledge_models": 0, "tables": 0}


def _summary(read: DecisionRead, space: Cartographie) -> dict[str, Any]:
    """Ce que montre la vignette d'une décision (sans dates ni état du brouillon)."""
    decision = read.decision
    base: dict[str, Any] = {"key": read.key, "path": read.path, "errors": len(read.problems)}
    if decision is None:
        return {
            **base,
            "name": read.key,
            "readable": False,
            "version": None,
            "detail_of": None,
            **_EMPTY_COUNTS,
            "unattached_inputs": 0,
            "preview": {"boxes": [], "links": []},
        }
    return {
        **base,
        "name": decision.name or read.key,
        "readable": True,
        "version": decision.version,
        "detail_of": _end(space, decision.detail_reference),
        **decision.counts,
        "unattached_inputs": decision.unattached_inputs,
        "preview": preview(decision, space),
    }


def _read_all(root: Path) -> list[dict[str, Any]]:
    space = read_cartographie(root)
    # Un fichier qui fait lever sa lecture est écarté et journalisé (enabler 95c13cb5) ;
    # la validation le nomme.
    return each_readable(
        list_decisions(root),
        lambda key: _summary(read_decision(root, key, space), space),
        event="carto_list_item_failed",
        kind="decision",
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
async def list_decisions_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les décisions de l'espace (vue de la personne), avec leur aperçu, leurs dates de
    publication et leur état dans le brouillon."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        key = (space_id, branch_id, workdir.user_id, workdir.published_only)
        items = _DECISIONS_INDEX.get(key, signature)
        if items is None:
            # Le domaine de chaque décision (enabler c3d55735) : la signature couvre
            # `cartographie/domaines/`, un rangement renouvelle donc la liste.
            items = await target.read(
                lambda root: with_domains(root, _read_all(root), DECISION_REF, "key")
            )
            _DECISIONS_INDEX.put(key, signature, items)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, DECISIONS_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {"decisions": [_decorate(i, dates, states) for i in items]}


def _checked(content: str) -> str:
    if len(content.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise CartographieError("decision_too_large", limit=MAX_IMPORT_BYTES)
    return content


def suggested_key(name: str) -> str:
    """La clé proposée pour une décision : `DMN-<NOM>`."""
    return f"DMN-{slugify(name or 'decision', fallback='decision').upper()}"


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
    """Les vérifications d'un fichier DMN avant import (rien n'est écrit) : XML DMN
    lisible, dessin présent, nombres, aperçu, nom et clé proposés."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), CREATE)
    stem = body.filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    try:
        decision = parse_decision(_checked(body.content))
    except CartographieError as exc:
        return {"valid": False, "error": {"code": exc.code, **exc.detail}}

    def read(root: Path) -> dict[str, Any]:
        return preview(decision, read_cartographie(root))

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        shown = await target.read(read)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    name = decision.name or stem
    return {
        "valid": True,
        "error": None,
        "version": decision.version,
        "has_diagram": decision.has_diagram,
        **decision.counts,
        "unattached_inputs": decision.unattached_inputs,
        "attached": len(decision.references),
        "name": name,
        "suggested_key": suggested_key(name),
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
        return {**_summary(read_decision(root, key, space), space)}

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item, revision = await target.write(intent, write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, DECISIONS_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {**_decorate(item, dates, states), "revision": revision}


def _detail(root: Path, designation: str | None) -> tuple[str | None, str]:
    """La clé et le slug du type de l'objet détaillé, tels que l'extension les garde ;
    `designation` : `type/CLÉ` ou une clé seule."""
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
async def create_decision(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: DecisionBody,
) -> dict[str, object]:
    """Crée une décision : un fichier DMN minimal et dessiné, avec une décision portant
    le nom saisi, rattaché (ou non) à l'objet qu'il détaille."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), CREATE)
    key, name = body.key.strip(), body.name.strip()
    if not name:
        raise api_error(CartographieError("decision_name_missing"))
    detail = (body.detail_of or "").strip() or None
    domain = await placing_domain(conn, user, space_id, DECISION_REF, body.domain)

    def write(root: Path) -> None:
        text = new_decision_xml(key, name, *_detail(root, detail))
        create_in_domain(
            root, DECISION_REF, key, domain, lambda: save_decision(root, key, text, create=True)
        )

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"crée la décision {key}", key, write,
    )  # fmt: skip


@router.post("/importer", status_code=201)
async def import_decision(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ImportBody,
) -> dict[str, object]:
    """Importe un fichier DMN produit par un autre outil : gardé tel quel, seuls l'`id`
    du document (la clé), le nom (s'il est changé) et le rattachement à l'objet détaillé
    sont retouchés. Un fichier illisible ou sans dessin est refusé ; rien n'est écrit."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), CREATE)
    key, name = body.key.strip(), body.name.strip()
    detail = (body.detail_of or "").strip() or None
    domain = await placing_domain(conn, user, space_id, DECISION_REF, body.domain)

    def write(root: Path) -> None:
        text = _checked(body.content)
        current = parse_decision(text)
        if name and name != current.name:
            text = with_decision_name(text, name)
        if detail:
            text = with_detail(text, *_detail(root, detail))
        create_in_domain(
            root, DECISION_REF, key, domain, lambda: save_decision(root, key, text, create=True)
        )

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"importe la décision {key}", key, write,
    )  # fmt: skip


@router.get("/{key}")
async def get_decision(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Une décision : ce que montre sa vignette, les problèmes trouvés à la lecture, et
    le fichier tel qu'il est rangé."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_decision(root, key, space)
        return {
            **_summary(found, space),
            # Ce que montre le champ « Description » de la page (ticket 000d3a27).
            "description": found.decision.description if found.decision else "",
            "problems": [problem_payload(p) for p in found.problems],
            "content": (root / decision_path(key)).read_text(encoding="utf-8", errors="replace"),
        }

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, DECISIONS_DIR)
    return _decorate(item, dates, await draft_states(conn, workdir, branch_id))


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


@router.get("/{key}/contenu")
async def decision_content(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Le fichier DMN tel quel, et les objets qu'il référence avec leur nom à jour : ce
    que reçoit le composant à l'ouverture (`referencedObjects`)."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_decision(root, key, space)
        text = (root / found.path).read_text(encoding="utf-8", errors="replace")
        references = referenced_objects(found.decision, space) if found.decision else []
        # Le style des formes par type (ticket 78636c31), pour la pose et l'ouverture.
        return {
            "key": key,
            "content": text,
            "references": references,
            "styles": dmn_type_styles(space),
        }

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.get("/{key}/outils")
async def decision_tools(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La boîte à outils de l'éditeur : « Liés à la décision » (relations ArchiMate de
    l'objet détaillé), puis les autres objets de l'espace des mêmes types ; chaque outil
    dit l'élément DMN à créer et, s'il n'est pas relié, la relation qui manque."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        decision = read_decision(root, key, space).decision
        detail = decision.detail_in(space) if decision else None
        return {
            "detail_of": decision.detail_of if decision else None,
            "groupes": decision_toolbox(space, detail),
        }

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.get("/{key}/rattachables")
async def decision_attachables(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    element: str = "",
) -> dict[str, object]:
    """Les objets qu'un élément existant du dessin peut désigner (`element` : inputData,
    knowledgeSource, decision ou bkm, comme `AttachContext.kind` d'urban-dmn ; tickets
    1112c0c0 et 99d61588), triés par nom ; chacun dit, s'il n'est pas relié à l'objet
    détaillé, la relation qui manque. Autre élément (service de décision…) : aucun."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        decision = read_decision(root, key, space).decision
        detail = decision.detail_in(space) if decision else None
        # Les types admis viennent avec (ticket 3a4044cb), comme pour un processus.
        return {
            "element": element,
            "objets": decision_attach_choices(space, detail, element),
            **decision_attach_types(space, element),
        }

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.put("/{key}")
async def save_decision_route(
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
    """Enregistre ce que rend l'éditeur : le XML tel quel, après le contrôle de tout
    fichier DMN (lisible, dessin, références vers des clés existantes et du bon type) ;
    refusé sinon, rien n'est écrit."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), UPDATE)

    def write(root: Path) -> None:
        content = _checked(body.content)
        if body.description is not None:
            content = with_description(content, body.description)
        # Ticket 7658c23f : les tags ne viennent jamais de l'éditeur. Un dessin ouvert avant
        # un tag posé dans « Propriétés » le retirerait (ou remettrait un tag retiré) ; ceux
        # du fichier restent, seule la route des tags les change.
        save_decision(root, key, content, create=False, tags=stored_tags(root, key))

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"enregistre la décision {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/rattacher")
async def attach_decision(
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
    """Rattache la décision à l'objet qu'elle détaille (vide : retire le rattachement).
    Seule la référence change dans le fichier."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), UPDATE)
    detail = (body.detail_of or "").strip() or None

    def write(root: Path) -> None:
        read_decision(root, key)  # la décision doit exister
        text = (root / decision_path(key)).read_text(encoding="utf-8")
        text = with_detail(text, *_detail(root, detail))
        save_decision(root, key, text, create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"rattache la décision {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/renommer")
async def rename_decision(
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
    """Renomme la décision (menu « Renommer… » de la vignette, Gael, 20/12/2026) : le nom
    du `dmn:definitions`, que montre la vignette, et celui de la seule décision dessinée
    si elle portait le même (`renamed_decision`) ; la clé reste."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), UPDATE)
    name = body.name.strip()
    if not name:
        raise api_error(CartographieError("decision_name_missing"))

    def write(root: Path) -> None:
        read_decision(root, key)  # la décision doit exister
        text = (root / decision_path(key)).read_text(encoding="utf-8")
        save_decision(root, key, renamed_decision(text, name), create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"renomme la décision {key}", key, write,
    )  # fmt: skip


@router.delete("/{key}")
async def delete_decision_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Supprime le fichier de la décision dans le brouillon ; jamais les objets
    rattachés."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), DELETE)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def remove(root: Path) -> None:
        delete_decision(root, key)
        unplace(root, DECISION_REF, key)

    try:
        _none, revision = await target.write(f"supprime la décision {key}", remove)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": key, "revision": revision}
