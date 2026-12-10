from __future__ import annotations

from dataclasses import asdict, dataclass

import asyncpg
import structlog
from starlette.requests import Request

from ossie_studio.config import Settings
from ossie_studio.db import PoolBusyError
from ossie_studio.db.migrate import db_current_version, latest_version
from ossie_studio.deps import get_current_user
from ossie_studio.profiles.service import is_admin
from ossie_studio.volumes import VolumeStatus, check_volume_writable

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class DbStatus:
    reachable: bool
    schema_version: int | None
    expected_version: int
    up_to_date: bool
    detail: str | None = None


@dataclass(frozen=True)
class HealthReport:
    ok: bool
    database: DbStatus
    volumes: list[VolumeStatus]

    def to_dict(self) -> dict[str, object]:
        """Le détail complet (chemins des volumes, textes d'erreur, versions de schéma) :
        réservé à un administrateur connecté (décision de Gael, ticket 412b059a)."""
        return {
            "ok": self.ok,
            "database": asdict(self.database),
            "volumes": [asdict(v) for v in self.volumes],
        }

    def public_dict(self) -> dict[str, object]:
        """La réponse sans connexion (sonde Docker, `dev-deploy.sh`, page `/status` d'avant
        connexion) : l'état seulement. Décision de Gael, ticket 412b059a : ni chemin de
        volume, ni texte d'erreur, ni version de schéma — la route est publique et ne doit
        pas ouvrir sur l'infrastructure ; la cause complète est au journal du serveur."""
        return {
            "ok": self.ok,
            "database": {
                "reachable": self.database.reachable,
                "up_to_date": self.database.up_to_date,
            },
            "volumes": [{"name": v.name, "writable": v.writable} for v in self.volumes],
        }


# La sonde Docker abandonne `/api/health` après 4 s (`deploy/compose.yaml`) : avec le délai
# général du pool, plus long, elle ne recevrait jamais le 503 d'un pool épuisé — seulement
# son propre dépassement (ticket 924b77ee).
PROBE_ACQUIRE_SECONDS = 2.0


async def _db_check(pool: asyncpg.Pool) -> DbStatus:
    expected = latest_version()
    try:
        async with pool.acquire(timeout=PROBE_ACQUIRE_SECONDS) as conn:
            await conn.execute("SELECT 1")
            current = await db_current_version(conn)
    # Ticket 412b059a : `InterfaceError` (« pool is closing » pendant l'arrêt) n'est ni une
    # `PostgresError` ni une `OSError` ; non rattrapée, la sonde recevait un 500.
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, PoolBusyError) as exc:
        # La route est publique (sonde, page d'état avant connexion) : le texte de
        # l'exception (adresse et port internes, compte PostgreSQL) va au journal du
        # serveur, que `dev-deploy.sh` affiche déjà ; la réponse ne garde qu'un texte fixe.
        log.warning("health_database_unreachable", error_type=type(exc).__name__, error=str(exc))
        busy = isinstance(exc, PoolBusyError)
        detail = "base saturée : aucune connexion libre" if busy else "base injoignable"
        return DbStatus(False, None, expected, up_to_date=False, detail=detail)
    up_to_date = current == expected
    detail = None if up_to_date else f"schéma en version {current}, attendu {expected}"
    if not up_to_date:
        # Ticket 412b059a : la réponse publique ne dit plus les versions ; le journal, si.
        log.warning("health_schema_outdated", schema_version=current, expected_version=expected)
    return DbStatus(True, current, expected, up_to_date, detail)


async def resolve_health(pool: asyncpg.Pool, settings: Settings) -> HealthReport:
    """Interroge réellement la base et les deux volumes. Jamais de 200 de
    complaisance : si quelque chose manque, le rapport le dit et n'est pas ok."""
    database = await _db_check(pool)
    volumes = [
        check_volume_writable("work", settings.work_volume_path),
        check_volume_writable("sources", settings.sources_volume_path),
    ]
    # Le volume des clichés (ticket 713ea657), quand il est monté à part : un volume en
    # lecture seule casserait la création des clichés sans rien dire.
    if settings.snapshots_volume_path is not None:
        volumes.append(check_volume_writable("snapshots", settings.snapshots_volume_path))
    for volume in volumes:
        if not volume.writable:
            # Ticket 412b059a : chemin et cause hors de la réponse publique, mais au journal
            # que `dev-deploy.sh` affiche quand la santé n'est pas verte.
            log.warning(
                "health_volume_unwritable",
                volume=volume.name,
                path=volume.path,
                detail=volume.detail,
            )
    ok = database.reachable and database.up_to_date and all(v.writable for v in volumes)
    return HealthReport(ok=ok, database=database, volumes=volumes)


async def resolve_viewer_is_admin(pool: asyncpg.Pool, request: Request) -> bool:
    """La personne qui appelle la route de santé est-elle un administrateur connecté ? Elle
    reçoit alors le détail complet (décision de Gael, ticket 412b059a). Sans session, rien
    n'est demandé à la base : la sonde anonyme ne prend aucune connexion de plus. Base
    saturée ou injoignable : la réponse sobre, jamais une attente ni une erreur — la santé
    doit répondre précisément quand la base ne le peut pas."""
    if request.session.get("user_id") is None:
        return False
    try:
        async with pool.acquire(timeout=PROBE_ACQUIRE_SECONDS) as conn:
            user = await get_current_user(request, conn)
            return user is not None and await is_admin(conn, user)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, PoolBusyError) as exc:
        log.warning("health_viewer_unknown", error_type=type(exc).__name__)
        return False
