"""Associer des contrats, étape 2 de la fenêtre « Associer… » (ticket docflow 551113b9, epic
041b09e0) : le plan (ce que l'association ferait), l'association elle-même et la différence
entre deux contenus qu'elle remplacerait. La règle vit dans `contrats/associate.py`, qui
tient aussi l'inventaire de tout ce qui désigne un contrat par sa clé.

Droit : `contrats:write` pour les trois routes (Gael, 18/12/2026 : il suffit, annexes des
flux comprises) ; le plan n'est montré qu'à qui peut associer."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import ContratsWrite
from ossie_studio.api.contrats import _error, _raw, _raw_bytes, _read, _require, _target
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.contrats.associate import (
    KIND_DOCUMENT,
    KIND_SCHEMA,
    KIND_VERSION,
    Plan,
    associate,
    plan_association,
)
from ossie_studio.contrats.compare_read import COMPARABLE_FORMATS, read_methods
from ossie_studio.contrats.domains import domain_label
from ossie_studio.contrats.duplicates import Candidate, content_digest, find_duplicates
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    contract_path,
    document_content_path,
    json_text_as_yaml,
    load_contracts,
    read_content,
    version_content_path,
    version_label,
)
from ossie_studio.contrats.public_links import db_active_link_keys
from ossie_studio.contrats.raw import RawContracts, db_with_contents, split_raw_path
from ossie_studio.contrats.views import read_views
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.sources.contract_catalog import db_contract_catalog
from ossie_studio.sources.contract_naming import propose
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix=contrats_router.prefix)


class ViewChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract: str
    # La référence de la version dans le contrat absorbé (`v1`, `v1@vue`).
    version: str
    # La vue sous laquelle le gardé la range ; vide : aucune.
    view: str = ""


class AssociateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kept: str
    keys: list[str] = Field(max_length=50)
    views: list[ViewChoice] = Field(default_factory=list, max_length=2000)
    # « J'ai vu que N fichiers différents seront remplacés » : sans elle, un remplacement
    # refuse l'association (`contract_associate_unconfirmed`).
    confirmed: bool = False

    def view_map(self) -> dict[tuple[str, str], str]:
        return {(v.contract, v.version): v.view.strip() for v in self.views}


def _head(root: Path, contract: Contract) -> dict[str, Any]:
    return {
        "key": contract.key,
        "name": contract.name,
        "domain_label": domain_label(root, contract.domain),
        "owner": contract.owner or None,
        "tags": list(contract.tags),
    }


def plan_payload(root: Path, plan: Plan) -> dict[str, Any]:
    """Le plan tel que l'étape 2 le montre (sans ce qui se lit en base : liens publics et
    règles de nommage, ajoutés par la route)."""
    owners = {c.owner for c in [plan.kept, *plan.absorbed] if c.owner}
    return {
        "kept": _head(root, plan.kept),
        "absorbed": [_head(root, c) for c in plan.absorbed],
        "format": plan.kept.format,
        # Les vues du format, que la personne choisit pour chaque version reprise.
        "views": [v.payload() for v in read_views(root) if v.format == plan.kept.format],
        "steps": [s.payload() for s in plan.steps],
        "replaced": plan.replaced,
        "objects": [o.payload() for o in plan.objects],
        # Les clés que le gardé déclarera remplacer (chaîne comprise).
        "replaces": list(plan.replaces),
        "tags": list(plan.tags),
        # Gael (18/12) : le propriétaire du gardé reste ; des propriétaires différents
        # s'affichent sans bloquer.
        "owners_differ": len(owners) > 1,
    }


async def _naming_warnings(
    conn: ConnDep, target: CartographieTarget, absorbed: set[str], exposed: set[tuple[str, str]]
) -> list[dict[str, str]]:
    """Les contrats collectés dont la règle de nommage de la source calcule encore la clé
    d'un absorbé : les exposer créerait de nouveau ce contrat (Gael, 18/12). Ceux déjà
    exposés dans les contrats associés sont reconnus par leur chemin, pas par la clé."""
    wanted = {k.upper() for k in absorbed}
    items = await db_contract_catalog(
        conn, target.workdir, target.space, target.branch_ref, target.username, target.token
    )
    out: list[dict[str, str]] = []
    for item in items:
        if item.naming_rule is None or (item.source, item.exposure_path) in exposed:
            continue
        proposal = propose(item.naming_rule, item.naming_input())
        if proposal.by_rule and proposal.key.upper() in wanted:
            out.append(
                {
                    "source": item.source,
                    "source_label": item.source_label,
                    "path": item.exposure_path,
                    "key": proposal.key,
                }
            )
    return out


@router.post("/associer/plan")
async def association_plan(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: AssociateBody,
) -> dict[str, object]:
    """Ce que l'association ferait, sans rien écrire : versions, documents et schémas repris
    (ajoutés, identiques, remplacés), objets repointés, liens publics qui serviront le
    gardé, contrats supprimés."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    raw = _raw(target)

    def read(root: Path) -> tuple[dict[str, Any], set[str], set[tuple[str, str]]]:
        plan = plan_association(root, raw, body.kept, body.keys, body.view_map())
        exposed = {
            (v.source, v.path)
            for c in [plan.kept, *plan.absorbed]
            for v in c.versions
            if not v.deposited and not v.written
        }
        return plan_payload(root, plan), {c.key for c in plan.absorbed}, exposed

    try:
        payload, absorbed, exposed = await target.read(read, offload=True)
        naming = await _naming_warnings(conn, target, absorbed, exposed)
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        **payload,
        # Liens publics des absorbés : rangés en base, ils serviront le gardé une fois
        # l'association publiée (`format.replacing_contract`).
        "public_links": await db_active_link_keys(conn, space_id, sorted(absorbed)),
        "naming": naming,
    }


@router.post("/associer")
async def associate_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: AssociateBody,
) -> dict[str, object]:
    """Associe, en une seule écriture du brouillon (tout ou rien)."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    raw = _raw(target)

    def write(root: Path) -> dict[str, Any]:
        done = associate(root, raw, body.kept, body.keys, body.view_map(), confirmed=body.confirmed)
        return {
            "kept": done.kept.key,
            "deleted": [c.key for c in done.plan.absorbed],
            "links": done.links,
        }

    others = ", ".join(k for k in body.keys if k != body.kept)
    try:
        result, revision = await target.write(
            f"associe {others} au contrat {body.kept}", write, offload=True
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**result, "revision": revision}


@router.get("/associer/difference")
async def association_difference(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    genre: Annotated[str, Query()],
    contrat: Annotated[str, Query()],
    element: Annotated[str, Query()],
    contre: Annotated[str, Query()],
    cible: Annotated[str, Query()],
) -> dict[str, object]:
    """Les deux contenus d'un remplacement (« ⚠ remplace un fichier différent ») : celui en
    place (`contre`, sous `cible`) et celui qui le remplacerait (`contrat`, `element`).
    Lecture seule."""

    def read(root: Path, raw: RawContracts) -> tuple[RawContracts, list[tuple[str, bytes | None]]]:
        return raw, [
            _located(root, raw, _require(root, contre), genre, cible),
            _located(root, raw, _require(root, contrat), genre, element),
        ]

    raw, found = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    texts: list[str | None] = []
    for rel, data in found:
        loaded = await _raw_bytes(conn, space_id, raw, rel, data) if rel else None
        text = loaded.decode("utf-8", errors="replace") if loaded is not None else None
        texts.append(compared_text(rel, text))
    path = found[1][0] or found[0][0]
    if any(rel.lower().endswith(".json") for rel, _ in found):
        path = str(PurePosixPath(path).with_suffix(".yaml"))
    return {"path": path, "current": texts[0], "incoming": texts[1]}


def attachment_summary(file_name: str, data: bytes) -> bytes:
    """Ce que la différence montre d'un fichier joint (Gael, 24/12/2026)."""
    digest = hashlib.sha256(data).hexdigest()
    return (
        f"Fichier joint : {file_name}\nTaille : {len(data)} octets\nEmpreinte SHA-256 : {digest}\n"
    ).encode()


def compared_text(rel: str, text: str | None) -> str | None:
    """Le contenu tel que la différence le montre (Gael, 18/12/2026 : « si les fichiers sont
    en json tu les mets en yaml ») : un fichier JSON en YAML, par la conversion du dépôt
    (`converted_deposit`), pour que les deux côtés se comparent ligne à ligne — un contrat
    déposé en JSON est rangé en YAML, sa copie dans raw est restée en JSON. Un JSON illisible
    reste tel quel : la différence montre alors ce qui est dans le fichier."""
    if text is None or not rel.lower().endswith(".json"):
        return text
    converted = json_text_as_yaml(text)
    return converted if converted is not None else text


def _located(
    root: Path, raw: RawContracts, contract: Contract, kind: str, item: str
) -> tuple[str, bytes | None]:
    """Le chemin et le contenu (None : à lire en base, ou manquant) d'un élément."""
    rel: str | None = None
    if kind == KIND_VERSION:
        version = contract.version(item)
        rel = version_content_path(root, raw, contract, version) if version else None
    elif kind == KIND_DOCUMENT:
        document = contract.document(item)
        rel = document_content_path(root, raw, contract, document) if document else None
        if document is not None and document.attached and rel is not None:
            # Un fichier joint ne se compare pas ligne à ligne : son nom, sa taille et son
            # empreinte disent s'il est le même.
            data = read_content(root, raw, rel)
            return rel, attachment_summary(document.file, data) if data is not None else None
    elif kind == KIND_SCHEMA:
        schema = contract.schema(item)
        last = schema.versions[-1] if schema and schema.versions else None
        rel = contract_path(contract, last.file) if last else None
    else:
        raise _error(ContractError("contract_not_found", kind))
    if rel is None:
        return "", None
    return rel, read_content(root, raw, rel)


@router.get("/associer/doublons")
async def find_duplicates_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    domaine: str = "",
) -> dict[str, object]:
    """`domaine` : seulement les lignes de ce domaine (la page d'un domaine, Gael
    19/12/2026) ; vide : tous les domaines, chacun cherché à part. Les contrats des autres
    domaines sont lus quand même : ils disent quelles méthodes sont génériques.

    Les doublons présumés, rangés en lignes d'association (`contrats/duplicates.py`,
    Gael 18/12/2026) : la dernière version de chaque contrat est lue, ses méthodes et son
    empreinte comparées à celles des contrats de même format. Lecture seule ; montrée à qui
    peut associer, comme le plan."""

    def read(root: Path, raw: RawContracts) -> tuple[RawContracts, list[_Read]]:
        out: list[_Read] = []
        for contract in load_contracts(root).values():
            version = contract.versions[-1] if contract.versions else None
            rel = version_content_path(root, raw, contract, version) if version else None
            data = read_content(root, raw, rel) if rel else None
            out.append(
                _Read(
                    contract,
                    domain_label(root, contract.domain),
                    version_label(version) if version else None,
                    rel,
                    data,
                )
            )
        return raw, out

    raw, found = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    wanted = [w for f in found if f.data is None and f.rel for w in [split_raw_path(f.rel)] if w]
    loaded = await db_with_contents(conn, space_id, raw, wanted) if wanted else raw

    def compute() -> dict[str, Any]:
        candidates = [_candidate(f, loaded) for f in found]
        groups = find_duplicates(candidates, domain=domaine or None)
        shown = {f.contract.key: f for f in found}
        return {
            "groups": [
                {
                    "contracts": [_shown_contract(shown[k]) for k in g.keys],
                    # Des propriétaires différents dans une même ligne : permis, mais voyant.
                    "owners_differ": len({shown[k].contract.owner for k in g.keys}) > 1,
                    "pairs": [p.payload() for p in g.pairs],
                }
                for g in groups
            ]
        }

    # Hors de la boucle d'événements : lire les méthodes de tous les contrats prend du temps.
    return await asyncio.to_thread(compute)


@dataclass(frozen=True)
class _Read:
    contract: Contract
    domain_label: str
    latest_version: str | None
    rel: str | None
    data: bytes | None


def _candidate(found: _Read, raw: RawContracts) -> Candidate:
    data = found.data
    if data is None and found.rel:
        where = split_raw_path(found.rel)
        data = raw.content(*where) if where else None
    methods: frozenset[str] | None = None
    if data is not None and found.rel and found.contract.format in COMPARABLE_FORMATS:
        reading = read_methods(found.contract.format, found.rel, data)
        if not reading.error:
            methods = frozenset(reading.methods)
    contract = found.contract
    name = contract.name or contract.key
    return Candidate(
        contract.key,
        name,
        contract.format,
        methods,
        content_digest(data),
        domain=contract.domain,
        owner=contract.owner,
    )


def _shown_contract(found: _Read) -> dict[str, Any]:
    contract = found.contract
    return {
        "key": contract.key,
        "name": contract.name or contract.key,
        "format": contract.format,
        "domain": contract.domain,
        "domain_label": found.domain_label,
        "owner": contract.owner,
        "latest_version": found.latest_version,
    }


__all__ = ["router"]
