"""Export d'un diagramme de séquence (epic fcb186f5, ticket d4cf683f) : Mermaid et
PlantUML par le serveur, SVG par l'écran (composant `urban-sequence`). Lecture seule,
`cartographie:read` : l'export n'écrit rien ; l'écran le télécharge ou le copie. Même forme
de réponse que l'export d'un modèle (`cartographie_model_export`), pour la même fenêtre."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.export_plantuml import PLANTUML_VERSIONS
from ossie_studio.cartographie.export_sequence import (
    GENRE_SEQUENCE,
    GENRE_SEQUENCE_DIAGRAM,
    SEQUENCE_MERMAID_VERSIONS,
    SequenceExport,
    sequence_to_mermaid,
    sequence_to_plantuml,
)
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.cartographie.sequence import annex_path, parse_annex, sequence_path
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/sequences")


def _mermaid(mermaid: str, _name: str, version: str) -> SequenceExport:
    return sequence_to_mermaid(mermaid, version)


FORMATS: dict[str, dict[str, Any]] = {
    "mermaid": {
        "genres": [GENRE_SEQUENCE_DIAGRAM],
        "versions": list(SEQUENCE_MERMAID_VERSIONS),
        "ext": "mmd",
        "build": _mermaid,
    },
    "plantuml": {
        "genres": [GENRE_SEQUENCE],
        "versions": list(PLANTUML_VERSIONS),
        "ext": "puml",
        "build": sequence_to_plantuml,
    },
}
# Le dessin du composant, que seul l'écran sait produire (`exportSvg` d'urban-sequence) :
# annoncé pour la fenêtre, jamais servi par `/export`.
CLIENT_FORMATS: dict[str, dict[str, Any]] = {
    "svg": {"genres": ["drawing"], "versions": ["1.1"], "client": True},
}


def _export(root: Path, key: str, fmt: str, version: str) -> dict[str, Any]:
    # La clé vient de l'URL : validée avant d'en faire un chemin.
    if not is_valid_key(key) or not (root / sequence_path(key)).is_file():
        raise CartographieError("sequence_not_found", status=404, key=key)
    mermaid = (root / sequence_path(key)).read_text(encoding="utf-8", errors="replace")
    annex_file = root / annex_path(key)
    # L'annexe ne sert qu'au titre (PlantUML) : illisible, l'export se fait sans titre
    # plutôt que d'être refusé — elle n'est pas exportée.
    try:
        annex = parse_annex(annex_file.read_text(encoding="utf-8")) if annex_file.is_file() else {}
    except (CartographieError, UnicodeDecodeError):
        annex = {}
    name = str(annex.get("nom") or "")
    build: Callable[[str, str, str], SequenceExport] = FORMATS[fmt]["build"]
    result = build(mermaid, name, version)
    return {
        "text": result.text,
        "filename": f"{key.lower()}.{FORMATS[fmt]['ext']}",
        # Mêmes compteurs que pour un modèle : la fenêtre dit « n élément(s), m relation(s) ».
        "nodes": result.participants,
        "connections": result.messages,
        "skipped": result.skipped,
    }


@router.get("/export/formats")
async def sequence_export_formats(_user: CartographieRead) -> dict[str, Any]:
    """Les formats d'export proposés pour une séquence, avec leurs genres et versions."""
    return {
        "formats": {
            **{k: {"genres": v["genres"], "versions": v["versions"]} for k, v in FORMATS.items()},
            **CLIENT_FORMATS,
        }
    }


@router.get("/{key}/export")
async def export_sequence(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    format: str = "mermaid",
    genre: str = "",
    version: str = "",
) -> dict[str, Any]:
    """Le texte de la séquence dans le format, le genre et la version demandés, avec ce qui
    a été rendu au plus proche ou laissé de côté."""
    offer = FORMATS.get(format)
    if offer is None:
        raise ApiError("export_format_unknown", status_code=422, detail=format)
    if genre and genre not in offer["genres"]:
        raise ApiError("export_genre_unknown", status_code=422, detail=genre)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(
            lambda root: _export(root, key, format, version or offer["versions"][0])
        )
    except ExportError as exc:
        raise ApiError(exc.code, status_code=422, detail=exc.detail) from None
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
