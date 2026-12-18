"""Liens « Ouvrir dans la forge » vers les fichiers d'une source Git.

La connexion d'une source se lit une fois pour tous les fichiers qu'on veut lier : un
contrat reconstruit depuis le code cite des dizaines de fichiers et de lignes (ticket
9ec29768), une requête en base par lien serait du gaspillage.
"""

from __future__ import annotations

from collections.abc import Callable

import asyncpg

from ossie_studio.connections.service import db_get_connection_by_slug
from ossie_studio.forges.links import forge_file_url
from ossie_studio.sources.explorer import GIT_SOURCE_TYPE
from ossie_studio.sources.manifest import ManifestError, parse_manifest

# (chemin dans le dépôt, ligne) → adresse web, ou None quand la forge n'en donne pas.
ForgeLinker = Callable[[str, int | None], str | None]


async def source_forge_linker(
    conn: asyncpg.Connection, manifest_text: str | None
) -> ForgeLinker | None:
    """Le calcul des liens vers la forge des fichiers de la source dont `manifest_text`
    est le manifeste ; None pour une source qui n'est pas Git (base, contrat déposé), un
    manifeste illisible ou une connexion inconnue : pas de lien plutôt qu'un lien faux."""
    if not manifest_text:
        return None
    try:
        manifest = parse_manifest(manifest_text)
    except ManifestError:
        return None
    if manifest.type != GIT_SOURCE_TYPE:
        return None
    connection = await db_get_connection_by_slug(conn, manifest.connection)
    if connection is None:
        return None
    repo = str(manifest.parameters.get("repository") or "")
    branch = str(manifest.parameters.get("branch") or "")

    def link(path: str, line: int | None = None) -> str | None:
        if not path:
            return None
        return forge_file_url(connection.forge, connection.url, repo, branch, path, line)

    return link
