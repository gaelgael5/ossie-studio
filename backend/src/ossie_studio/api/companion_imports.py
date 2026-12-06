"""Import des rôles et skills du compagnon depuis des dépôts, section du back-office des
compagnons (`/api/admin/companion-import`, voir `companions/imports.py`).

- `/sources` : les TOC à lire (URL et langue). Lecture : `companions:read` ; ajout et
  retrait : `companions:write`. Chaque changement est une ligne du journal d'audit.
- `/roles`, `/skills` : lit toutes les sources et rend leurs entrées, prêtes à créer,
  chacune avec ce qui l'empêcherait d'être importée. `companions:write` : c'est le
  premier pas d'un import, et le serveur y appelle des adresses extérieures.

Rien n'est écrit au catalogue ici : l'écran crée les entrées choisies par les routes des
rôles et des skills, qui gardent leurs contrôles et leur journal.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CompanionsRead, CompanionsWrite
from ossie_studio.audit.service import CREATED, DELETED, audited
from ossie_studio.companions.imports import (
    LANGUAGES,
    SOURCE_NOT_FOUND,
    SOURCE_TAKEN,
    URL_MAX,
    Candidate,
    ImportSource,
    Kind,
    Problem,
    SourceReading,
    SourceTakenError,
    clean_source,
    db_add_source,
    db_delete_source,
    db_list_sources,
    invalid_source_fields,
    name_key,
    read_candidates,
    source_label,
)
from ossie_studio.companions.roles import db_list_roles
from ossie_studio.companions.skills import db_list_public
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companion-import", tags=["companions"])

AUDIT_TYPE = "companion_import_source"


class SourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Les bornes sont vérifiées par `invalid_source_fields`, pour un refus nommé et traduit.
    url: str = ""
    language: str = ""


def _source(source: ImportSource) -> dict[str, Any]:
    return {
        "id": str(source.id),
        "url": source.url,
        "language": source.language,
        "created_at": source.created_at.isoformat(),
    }


def _problem(problem: Problem | None) -> dict[str, str] | None:
    return None if problem is None else {"code": problem.code, "detail": problem.detail}


def _candidate(candidate: Candidate) -> dict[str, Any]:
    return {
        "source_id": str(candidate.source_id),
        "entry": candidate.entry,
        "file_url": candidate.file_url,
        "name": candidate.name,
        "description": candidate.description,
        "instructions": candidate.instructions,
        "exists": candidate.exists,
        "fields": list(candidate.fields),
        "problem": _problem(candidate.problem),
        "importable": candidate.importable,
    }


def _readings(readings: list[SourceReading]) -> dict[str, Any]:
    return {
        "sources": [
            {**_source(reading.source), "problem": _problem(reading.problem)}
            for reading in readings
        ],
        "candidates": [_candidate(c) for reading in readings for c in reading.candidates],
    }


@router.get("/sources")
async def list_sources(conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    return {
        "sources": [_source(source) for source in await db_list_sources(conn)],
        "languages": list(LANGUAGES),
        "limits": {"url": URL_MAX},
    }


@router.post("/sources", status_code=201)
async def add_source(body: SourceBody, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    wanted = clean_source(body.url, body.language)
    fields = invalid_source_fields(wanted)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            source = await db_add_source(conn, wanted)
            entry.target(source.id, source_label(source))
    except SourceTakenError:
        raise ApiError(SOURCE_TAKEN, status_code=409, language=wanted.language) from None
    log.info("companion_import_source_added", source_id=str(source.id), author=user.email)
    return _source(source)


@router.delete("/sources/{source_id}")
async def delete_source(
    source_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    async with audited(conn, user, DELETED, AUDIT_TYPE, source_id) as entry:
        removed = await db_delete_source(conn, source_id)
        if removed is None:
            raise ApiError(SOURCE_NOT_FOUND, status_code=404)
        entry.target(removed.id, source_label(removed))
    log.info("companion_import_source_deleted", source_id=str(source_id), author=user.email)
    return {"ok": True}


async def _read(
    conn: asyncpg.Connection, user: User, kind: Kind, taken: set[str]
) -> dict[str, Any]:
    sources = await db_list_sources(conn)
    readings = await read_candidates(sources, kind, taken)
    candidates = [c for reading in readings for c in reading.candidates]
    log.info(
        "companion_import_read",
        kind=kind,
        sources=len(sources),
        unreadable=sum(1 for reading in readings if reading.problem is not None),
        candidates=len(candidates),
        importable=sum(1 for c in candidates if c.importable),
        author=user.email,
    )
    return _readings(readings)


@router.get("/roles")
async def role_candidates(conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Les rôles des TOC ; grisé à l'écran (`exists`) : un rôle porte déjà ce libellé."""
    taken = {name_key("roles", role.label) for role in await db_list_roles(conn)}
    return await _read(conn, user, "roles", taken)


@router.get("/skills")
async def skill_candidates(conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Les skills des TOC ; grisée à l'écran (`exists`) : une skill publique porte déjà
    ce nom."""
    taken = {name_key("skills", skill.name) for skill in await db_list_public(conn)}
    return await _read(conn, user, "skills", taken)
