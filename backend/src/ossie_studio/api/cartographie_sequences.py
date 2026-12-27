"""Diagrammes de séquence de la cartographie : liste, créer, importer un fichier Mermaid,
rattacher à l'objet détaillé, supprimer, lire le contenu pour l'éditeur et enregistrer
(feature 63b54833, epic « Cartographie — diagrammes de séquence »), sur le modèle des
décisions DMN (`cartographie_decisions.py`).

Une séquence = un fichier Mermaid gardé tel quel et son annexe (voir
`cartographie.sequence`), écrits dans le brouillon de la personne, sur toute branche. Les
dates viennent de l'historique Git de la branche ; une séquence du seul brouillon n'en a
pas encore. Le PlantUML est converti en Mermaid dans le navigateur (`fromPlantUml` du
composant `urban-sequence`) avant la vérification et l'import.

Import depuis raw (ticket 4ddec033) : l'écran choisit un diagramme de séquence collecté
(`/raw-explorer/diagrams`, `/raw-explorer/{source}/diagram`) et l'importe comme un
fichier ; l'import en fait une **copie** (rien ne suit le diagramme de raw) et note son
origine (source, chemin de la copie) dans l'annexe, sous `origine`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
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
from ossie_studio.authz.diagram_types import SEQUENCE
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE, diagram_kind
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.domains import unplace, with_domains
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.model import CARTO_DIR
from ossie_studio.cartographie.sequence import (
    DESCRIPTION_KEY,
    DETAIL_KEY,
    FLOW,
    NAME_KEY,
    ORIGIN_KEY,
    SEQUENCES_DIR,
    TAGS_KEY,
    Sequence,
    SequenceRead,
    annex_path,
    delete_sequence,
    diagram_references,
    item_references,
    list_sequences,
    new_annex,
    new_sequence_mermaid,
    read_annex,
    read_model,
    read_sequence,
    referenced_objects,
    save_sequence,
    sequence_of,
    sequence_path,
    with_description,
    with_detail,
    with_name,
    with_references,
)
from ossie_studio.cartographie.sequence_icons import (
    gap_payload,
    participant_icons,
    read_icon_catalog,
    read_space_gap,
    resolve_gap,
    type_icon,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.read_guard import each_readable
from ossie_studio.slugs import slugify
from ossie_studio.sources.diagrams import diagram_file
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import SEQUENCE as SEQUENCE_REF

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/sequences")

_SEQUENCES_INDEX: ListIndex[list[dict[str, Any]]] = ListIndex()
# Un diagramme de séquence d'atelier pèse quelques Ko ; au-delà, c'est une erreur.
MAX_IMPORT_BYTES = 5_000_000


class SequenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = ""
    name: str = ""
    detail_of: str | None = None  # l'objet détaillé, `type/CLÉ` ou clé (facultatif)
    domain: str | None = None  # le domaine où la ranger, dans la même écriture (facultatif)


class OriginBody(BaseModel):
    """D'où vient une séquence importée depuis raw : la source et le chemin de la copie
    sous `raw/diagrams/` (ticket 4ddec033)."""

    model_config = ConfigDict(extra="forbid")
    source: str
    path: str


class ImportBody(SequenceBody):
    content: str = ""  # le fichier Mermaid, tel quel
    origin: OriginBody | None = None  # import depuis raw


class CheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = ""
    filename: str = ""
    name: str = ""  # le nom proposé (titre d'un diagramme de raw) ; sinon celui du fichier


class AttachBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detail_of: str | None = None


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""


class SaveBody(BaseModel):
    """Ce que rend l'éditeur (`getSource()` du composant) : le Mermaid et l'annexe."""

    model_config = ConfigDict(extra="forbid")
    mermaid: str = ""
    extend: dict[str, Any] | None = None
    # La description saisie sur la page (ticket 000d3a27) ; absente : celle du fichier
    # reste, comme le nom.
    description: str | None = None


def _end(space: Cartographie, designation: str | None) -> dict[str, Any] | None:
    """L'objet détaillé : sa clé, son identifiant `type/CLÉ` (lien vers sa fiche), son
    nom, et s'il existe."""
    if designation is None:
        return None
    found = space.find(designation)
    return {
        "key": found[1].key if found else designation.rsplit("/", 1)[-1],
        "ref": found[1].ref if found else designation,
        "name": found[1].name if found else None,
        "exists": found is not None,
    }


@dataclass(frozen=True)
class Rendering:
    """Ce qu'Ossie donne au composant pour dessiner une séquence comme l'éditeur (epic
    35d47731) : le catalogue d'icônes résolu de l'espace (`icons`) et l'écart réglé pour
    l'espace (`participantGap`, la séquence pouvant avoir le sien). Lu une fois par lecture,
    pour toutes les séquences qu'elle sert."""

    icons: dict[str, str]
    space_gap: int | None


def rendering(root: Path) -> Rendering:
    space_gap, _problems = read_space_gap(root)  # signalés par la validation, pas ici
    return Rendering(read_icon_catalog(root).svgs(), space_gap)


def _preview(sequence: Sequence, drawn: Rendering) -> dict[str, Any]:
    """L'aperçu de la vignette (features 23c300db et 150a1bcb) : celui du modèle, plus
    l'icône de chaque participant qui en porte une au catalogue, le SVG de ces seules icônes
    et l'écart effectif de la séquence, pour que la vignette dessine comme l'éditeur."""
    preview = sequence.preview()
    cited = participant_icons(sequence.annex)
    icons: dict[str, str] = {}
    for participant in preview["participants"]:
        name = cited.get(str(participant["id"]))
        if name is not None and name in drawn.icons:
            participant["icon"] = name
            icons[name] = drawn.icons[name]
    preview["icons"] = icons
    preview["participant_gap"] = resolve_gap(sequence.annex, drawn.space_gap).value
    return preview


def _summary(read: SequenceRead, space: Cartographie, drawn: Rendering) -> dict[str, Any]:
    """Ce que montre la liste pour une séquence (sans dates ni état du brouillon)."""
    sequence = read.sequence
    base: dict[str, Any] = {
        "key": read.key,
        "path": read.path,
        "annex_path": annex_path(read.key),
        "errors": len(read.problems),
    }
    if sequence is None:
        return {
            **base,
            "name": read.key,
            "readable": False,
            "detail_of": None,
            "origin": None,
            "participants_linked": 0,
            "messages_linked": 0,
            "references_count": 0,
            "participants_count": 0,
            "messages_count": 0,
            "preview": None,
        }
    return {
        **base,
        "name": sequence.name or read.key,
        "readable": True,
        "detail_of": _end(space, sequence.detail_of),
        "origin": sequence.origin,
        "participants_linked": sequence.participants_linked,
        "messages_linked": sequence.messages_linked,
        # Les objets liés au diagramme entier (`diagram.references`, ticket d5c307a2).
        "references_count": sequence.references_count,
        "participants_count": sequence.participants_count,
        "messages_count": sequence.messages_count,
        "preview": _preview(sequence, drawn),
    }


def _read_all(root: Path) -> list[dict[str, Any]]:
    space = read_cartographie(root)
    drawn = rendering(root)
    # Un fichier qui fait lever sa lecture est écarté et journalisé (enabler 95c13cb5) ;
    # la validation le nomme.
    return each_readable(
        list_sequences(root),
        lambda key: _summary(read_sequence(root, key, space), space, drawn),
        event="carto_list_item_failed",
        kind="sequence",
    )


def _decorate(
    item: dict[str, Any], dates: dict[str, Any], states: dict[str, str]
) -> dict[str, Any]:
    """Dates de publication du diagramme ; état dans le brouillon du diagramme ou, à
    défaut, de son annexe (un rattachement ne touche que l'annexe)."""
    state = states.get(str(item["path"]))
    if state not in ("created", "modified"):
        state = "modified" if states.get(str(item["annex_path"])) else None
    return {**item, "dates": dates_payload(dates.get(str(item["path"]))), "state": state}


async def _history(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[dict[str, Any], dict[str, str]]:
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, SEQUENCES_DIR)
    return dates, await draft_states(conn, workdir, branch_id)


@router.get("")
async def list_sequences_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les séquences de l'espace (vue de la personne), avec l'objet qu'elles détaillent,
    ce qui est relié à la cartographie, leurs dates et leur état dans le brouillon."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        key = (space_id, branch_id, workdir.user_id, workdir.published_only)
        items = _SEQUENCES_INDEX.get(key, signature)
        if items is None:
            # Le domaine de chaque séquence (enabler c3d55735) : la signature couvre
            # `cartographie/domaines/`, un rangement renouvelle donc la liste.
            items = await target.read(
                lambda root: with_domains(root, _read_all(root), SEQUENCE_REF, "key")
            )
            _SEQUENCES_INDEX.put(key, signature, items)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates, states = await _history(conn, crypto, workdir, manager, space_id, branch_id)
    return {"sequences": [_decorate(i, dates, states) for i in items]}


def _checked(content: str) -> str:
    if len(content.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise CartographieError("sequence_too_large", limit=MAX_IMPORT_BYTES)
    return content


def suggested_key(name: str) -> str:
    """La clé proposée pour une séquence : `SEQ-<NOM>`."""
    return f"SEQ-{slugify(name or 'sequence', fallback='sequence').upper()}"


@router.post("/verifier")
async def check_import(
    conn: ConnDep,
    user: CartographieAccess,
    space_id: uuid.UUID,
    body: CheckBody,
) -> dict[str, object]:
    """Les vérifications d'un fichier Mermaid avant import (rien n'est écrit) : un
    `sequenceDiagram`, de taille raisonnable ; nom (celui donné, sinon celui du fichier)
    et clé proposés."""
    # Vérifier prépare une création : même droit que l'import (ticket 6aee9bd6).
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), CREATE)
    stem = body.filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    try:
        read_model(_checked(body.content))
    except CartographieError as exc:
        return {"valid": False, "error": {"code": exc.code, **exc.detail}}
    name = body.name.strip() or stem or "Séquence"
    return {"valid": True, "error": None, "name": name, "suggested_key": suggested_key(name)}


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
    """Écrit dans le brouillon, puis rend la ligne de liste relue (dates, état)."""

    def write(root: Path) -> dict[str, Any]:
        fn(root)
        space = read_cartographie(root)
        return {**_summary(read_sequence(root, key, space), space, rendering(root))}

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item, revision = await target.write(intent, write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates, states = await _history(conn, crypto, workdir, manager, space_id, branch_id)
    return {**_decorate(item, dates, states), "revision": revision}


def _designation(root: Path, given: str | None) -> str | None:
    """L'objet détaillé tel qu'écrit dans l'annexe : `type/CLÉ` s'il est trouvé, sinon
    tel que donné (la lecture le signalera, l'écriture le refusera)."""
    if not given:
        return None
    return read_cartographie(root).resolve(given) or given


# Gael (13/12/2026) : « le verrouillage de l'objet ne sert qu'à empêcher de modifier
# l'objet, pas à empêcher de le référencer » : rattacher un document de détail à un objet
# verrouillé, ou l'en détacher, est permis (la règle du 06/12, tickets fb3e6ee5 et
# 8e3d90ce, qui le refusait est levée). Le verrou protège le fichier de l'objet.


@router.post("", status_code=201)
async def create_sequence(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: SequenceBody,
) -> dict[str, object]:
    """Crée une séquence : un `sequenceDiagram` vide et son annexe (nom, rattachement
    éventuel à l'objet qu'elle détaille)."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), CREATE)
    key, name = body.key.strip(), body.name.strip()
    if not name:
        raise api_error(CartographieError("sequence_name_missing"))
    detail = (body.detail_of or "").strip() or None
    domain = await placing_domain(conn, user, space_id, SEQUENCE_REF, body.domain)

    def write(root: Path) -> None:
        annex = new_annex(name, _designation(root, detail))
        create_in_domain(
            root, SEQUENCE_REF, key, domain,
            lambda: save_sequence(root, key, new_sequence_mermaid(), annex, create=True),
        )  # fmt: skip

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"crée la séquence {key}", key, write,
    )  # fmt: skip


def _origin(given: OriginBody | None) -> tuple[str, str] | None:
    """L'origine d'un import depuis raw, contrôlée : une source valide et le chemin d'une
    copie de diagramme (pas de `..`). Refus nommé « sequence_origin_invalid »."""
    if given is None:
        return None
    source, path = given.source.strip(), given.path.strip()
    try:
        diagram_file(source, path)
    except ValueError:
        raise api_error(CartographieError("sequence_origin_invalid")) from None
    return source, path


@router.post("/importer", status_code=201)
async def import_sequence(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ImportBody,
) -> dict[str, object]:
    """Importe un fichier Mermaid produit par un autre outil : gardé tel quel ; le nom et
    le rattachement vont dans l'annexe, et l'origine d'un diagramme choisi dans raw (une
    copie : la séquence ne suit pas le diagramme). Un fichier qui n'est pas un
    `sequenceDiagram` est refusé ; rien n'est écrit."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), CREATE)
    key, name = body.key.strip(), body.name.strip()
    if not name:
        raise api_error(CartographieError("sequence_name_missing"))
    detail = (body.detail_of or "").strip() or None
    origin = _origin(body.origin)
    domain = await placing_domain(conn, user, space_id, SEQUENCE_REF, body.domain)

    def write(root: Path) -> None:
        annex = new_annex(name, _designation(root, detail), origin)
        content = _checked(body.content)
        create_in_domain(
            root, SEQUENCE_REF, key, domain,
            lambda: save_sequence(root, key, content, annex, create=True),
        )  # fmt: skip

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"importe la séquence {key}", key, write,
    )  # fmt: skip


async def _read_space(
    conn: ConnDep,
    crypto: CryptoDep,
    user: User,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, Any] = await target.read(fn)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


def _annex_text(root: Path, key: str) -> str | None:
    file = root / annex_path(key)
    return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None


@router.get("/{key}")
async def get_sequence(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Une séquence : sa ligne de liste, les problèmes trouvés à la lecture, et les deux
    fichiers tels qu'ils sont rangés."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_sequence(root, key, space)
        return {
            **_summary(found, space, rendering(root)),
            # Ce que montre le champ « Description » de la page (ticket 000d3a27).
            "description": found.sequence.description if found.sequence else "",
            "problems": [problem_payload(p) for p in found.problems],
            "content": (root / sequence_path(key)).read_text(encoding="utf-8", errors="replace"),
            "annex": _annex_text(root, key),
        }

    item = await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)
    dates, states = await _history(conn, crypto, workdir, manager, space_id, branch_id)
    return _decorate(item, dates, states)


@router.get("/{key}/contenu")
async def sequence_content(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Ce que reçoit l'éditeur à l'ouverture (`setSource({ mermaid, extend })` du
    composant), les objets et relations cités avec leur nom à jour, et les objets liés au
    diagramme entier (`diagram.references`, ticket d5c307a2) et aux items (`reference`,
    ticket 481c0dc1) avec l'objet trouvé et son nom à jour, que l'éditeur applique.
    L'annexe d'une séquence écrite avant le ticket 481c0dc1 arrive avec la référence
    équivalente à la place de `objet` et `flux` (`with_references`) : le composant dessine
    ses marqueurs ; le fichier ne change qu'à l'enregistrement."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_sequence(root, key, space)
        mermaid = (root / found.path).read_text(encoding="utf-8", errors="replace")
        sequence = found.sequence
        drawn = rendering(root)
        annex = sequence.annex if sequence is not None else {}
        # Ce que l'éditeur, la vignette, les exports et les clichés donnent au composant
        # (epic 35d47731) : le catalogue d'icônes résolu de l'espace (propriété `icons`) et
        # l'écart effectif (`participantGap`), avec ce que le champ de l'écart doit montrer.
        drawing = {
            "icons": drawn.icons,
            "participant_gap": gap_payload(
                resolve_gap(annex, drawn.space_gap), drawn.space_gap, annex
            ),
        }
        if sequence is None:
            return {
                "key": key,
                "mermaid": mermaid,
                "extend": None,
                "references": [],
                "diagram_references": [],
                "item_references": [],
                **drawing,
            }
        extend = with_references(sequence.annex, sequence, space)
        opened = sequence if extend is sequence.annex else sequence_of(sequence.mermaid, extend)
        return {
            "key": key,
            "mermaid": mermaid,
            "extend": extend,
            "references": referenced_objects(opened, space),
            "diagram_references": diagram_references(opened, space),
            "item_references": item_references(opened, space),
            **drawing,
        }

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


def toolbox(space: Cartographie, icons: frozenset[str] | set[str] = frozenset()) -> dict[str, Any]:
    """La boîte à outils de l'éditeur : **tous les objets de l'espace** (Gael : « en
    attendant on voit tout dans la boîte à outils » ; types des participants non
    restreints) et toutes les relations Flux, que porte un message. `sequence_icon` : l'icône
    associée au type de l'objet (`x-sequence-icon`), que l'éditeur pose quand on lie un
    participant sans icône à cet objet (feature 23c300db) ; seulement si elle est au catalogue
    (`icons`) : une icône retirée de l'espace n'est pas proposée."""
    cat = catalog()
    objects: list[dict[str, Any]] = []
    flows: list[dict[str, Any]] = []

    def name_of(ref: str | None) -> str | None:
        found = space.find(ref)
        return found[1].name if found else None

    for _path, obj in space.objects.values():
        ctype = space.types.get(obj.type)
        archimate = ctype.archimate if ctype else ""
        if obj.source or obj.target:
            if archimate == FLOW:
                flows.append(
                    {
                        "ref": obj.ref,
                        "key": obj.key,
                        # Le type de la relation : la `reference` d'un message (`cle`, `type`).
                        "type": obj.type,
                        "name": obj.name,
                        "source": obj.source,
                        "target": obj.target,
                        "source_name": name_of(obj.source),
                        "target_name": name_of(obj.target),
                    }
                )
            continue
        info = cat.get(archimate)
        proposed = type_icon(ctype)
        objects.append(
            {
                "ref": obj.ref,
                "key": obj.key,
                "name": obj.name,
                "type": obj.type,
                "type_label": ctype.title if ctype else obj.type,
                "archimate": archimate,
                "icon": info.icon() if info else "",
                "sequence_icon": proposed if proposed in icons else None,
            }
        )
    return {"objets": sorted(objects, key=_by_name), "flux": sorted(flows, key=_by_name)}


def _by_name(item: dict[str, Any]) -> tuple[str, str]:
    return str(item["name"] or item["key"]).casefold(), str(item["ref"])


@router.get("/{key}/outils")
async def sequence_tools(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La boîte à outils de l'éditeur d'une séquence : les objets et les relations Flux
    de l'espace."""

    def read(root: Path) -> dict[str, Any]:
        read_sequence(root, key)  # la séquence doit exister
        return toolbox(read_cartographie(root), set(read_icon_catalog(root).icons))

    return await _read_space(conn, crypto, user, workdir, space_id, branch_id, read)


@router.put("/{key}")
async def save_sequence_route(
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
    """Enregistre ce que rend l'éditeur : le Mermaid tel quel et l'annexe, après le
    contrôle de toute séquence ; refusé sinon, rien n'est écrit. Le nom, le rattachement et
    l'origine (import depuis raw) absents de l'annexe rendue sont repris de l'annexe
    actuelle, la description aussi, sauf si le corps en porte une (vide : retirée ;
    ticket 000d3a27). Les objets liés au diagramme (`diagram.references`) partent avec l'annexe :
    écrits tels quels, retirés quand le composant n'a plus d'entrée `diagram` ; un objet
    lié introuvable n'empêche pas l'écriture (ticket d5c307a2). Les liens des items
    (`reference`) aussi ; une ancienne clé `objet` ou `flux` est convertie, et un lien
    cassé déjà écrit dans le fichier n'empêche pas l'écriture (ticket 481c0dc1)."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), UPDATE)

    def write(root: Path) -> None:
        extend = body.extend
        if extend is not None:
            current = read_annex(root, key) if (root / sequence_path(key)).is_file() else {}
            for kept in (NAME_KEY, DESCRIPTION_KEY, DETAIL_KEY, ORIGIN_KEY):
                if kept not in extend and kept in current:
                    extend = {**extend, kept: current[kept]}
            # Ticket ee5256c9 : les tags ne viennent jamais de l'éditeur. Une annexe ouverte
            # avant un tag posé dans « Propriétés » le retirerait ; sans la clé, `save_sequence`
            # garde ceux du fichier.
            extend = {k: v for k, v in extend.items() if k != TAGS_KEY}
        if body.description is not None:
            extend = with_description(
                extend if extend is not None else read_annex(root, key), body.description
            )
        save_sequence(root, key, _checked(body.mermaid), extend, create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"enregistre la séquence {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/rattacher")
async def attach_sequence(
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
    """Rattache la séquence à l'objet qu'elle détaille (vide : retire le rattachement).
    Seule cette ligne de l'annexe change ; le Mermaid n'est pas touché."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), UPDATE)
    detail = (body.detail_of or "").strip() or None

    def write(root: Path) -> None:
        read_sequence(root, key)  # la séquence doit exister
        mermaid = (root / sequence_path(key)).read_text(encoding="utf-8")
        current = read_annex(root, key)
        annex = with_detail(current, _designation(root, detail))
        save_sequence(root, key, mermaid, annex, create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"rattache la séquence {key}", key, write,
    )  # fmt: skip


@router.post("/{key}/renommer")
async def rename_sequence(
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
    """Renomme la séquence (menu « Renommer… » de la vignette, Gael, 20/12/2026) : seule
    la ligne `nom` de l'annexe change ; le Mermaid n'est pas touché, la clé reste."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), UPDATE)
    name = body.name.strip()
    if not name:
        raise api_error(CartographieError("sequence_name_missing"))

    def write(root: Path) -> None:
        read_sequence(root, key)  # la séquence doit exister
        mermaid = (root / sequence_path(key)).read_text(encoding="utf-8")
        annex = with_name(read_annex(root, key), name)
        save_sequence(root, key, mermaid, annex, create=False)

    return await _write(
        conn, crypto, workdir, manager, space_id, branch_id, user,
        f"renomme la séquence {key}", key, write,
    )  # fmt: skip


@router.delete("/{key}")
async def delete_sequence_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Supprime la séquence (Mermaid et annexe) dans le brouillon ; jamais les objets
    cités."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), DELETE)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def remove(root: Path) -> None:
        delete_sequence(root, key)
        unplace(root, SEQUENCE_REF, key)

    try:
        _none, revision = await target.write(f"supprime la séquence {key}", remove)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": key, "revision": revision}
