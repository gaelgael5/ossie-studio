"""Page « Sauvegarde » des Réglages (epic 83f763af, ticket 4bd30611) : télécharger une
archive de l'instance, déclenchée à la main (Gael, 16/12/2026).

Capacité `backup:admin`, donnée au seul profil administrateur (qui les a toutes) : sans
elle, 403. L'archive contient les adresses, les empreintes de mots de passe et les secrets
chiffrés de tous les comptes (piège 16) : chaque téléchargement est inscrit au journal
d'audit (qui, quand, taille), sans rien de son contenu.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ossie_studio.api.common import require_capability
from ossie_studio.audit.service import CREATED, AuditEntry, record
from ossie_studio.backup.archive import BACKUP_LOCK_KEY, Backup, BackupBusyError, BackupResult
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User

router = APIRouter(prefix="/api/admin/backup")

BACKUP_CAPABILITY = "backup:admin"


@router.get("/status")
async def backup_status(request: Request, conn: ConnDep) -> dict[str, bool]:
    """Une sauvegarde tourne-t-elle ? L'écran le demande avant de lancer le
    téléchargement : un refus pendant une navigation s'afficherait en JSON brut."""
    await require_capability(BACKUP_CAPABILITY)(request, conn)
    free = await conn.fetchval("SELECT pg_try_advisory_lock($1)", BACKUP_LOCK_KEY)
    if free:
        await conn.execute("SELECT pg_advisory_unlock($1)", BACKUP_LOCK_KEY)
    return {"running": not free}


@router.post("")
async def download_backup(request: Request) -> StreamingResponse:
    """L'archive, en flux. POST et non GET : le geste écrit au journal d'audit, et un
    formulaire venu d'un autre site n'emporte pas le cookie de session (SameSite=Lax).

    Sans dépendance sur la connexion de la requête (même règle que la sauvegarde d'un
    brouillon, ticket 32193f83) : FastAPI ne la rendrait qu'à la fin du téléchargement."""
    pool = request.app.state.pool
    async with pool.acquire() as conn:
        user = await require_capability(BACKUP_CAPABILITY)(request, conn)

    async def audit(result: BackupResult) -> None:
        await _audit(request, user, result)

    try:
        backup = await Backup.begin(request.app.state.settings, on_finished=audit)
    except BackupBusyError:
        raise ApiError("backup_in_progress", status_code=409) from None
    return StreamingResponse(
        backup.stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{backup.result.filename}"',
            "Cache-Control": "no-store",
            # Piège 11 : nginx ne met pas la réponse en tampon sur son disque.
            "X-Accel-Buffering": "no",
        },
    )


async def _audit(request: Request, user: User, result: BackupResult) -> None:
    # Écrit après la fin : la taille n'est connue qu'alors. Une sauvegarde interrompue
    # est inscrite aussi, marquée incomplète.
    entry = AuditEntry(
        action=CREATED,
        object_type="backup",
        object_id=result.filename,
        object_label=result.filename,
        detail={"size_bytes": result.size, "complete": result.complete},
    )
    async with request.app.state.pool.acquire() as conn:
        await record(conn, user, entry)
