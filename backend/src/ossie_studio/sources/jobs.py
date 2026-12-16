"""Collectes en tâche de fond.

Une collecte peut durer plusieurs minutes (clone, milliers de fichiers) : liée à
la requête HTTP, elle était perdue pour l'écran dès que la page était rechargée
(le proxy enregistrait un 499) alors que le serveur la menait à son terme. Elle
tourne donc dans une tâche indépendante de la requête ; l'écran suit son état.

État en mémoire du processus (un seul worker) : un redémarrage du backend perd
le suivi des collectes en cours — le brouillon, lui, ne garde que ce qui a été
écrit. Les collectes terminées restent consultables une heure.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import structlog

from ossie_studio.errors import ApiError
from ossie_studio.sources.progress import CollectProgress
from ossie_studio.sources.source_error import SourceError

log = structlog.get_logger(__name__)

RUNNING, DONE, FAILED = "running", "done", "failed"
# Arrêtée à la demande de la personne (décision de Gael, ticket 3abe7ca7) : rien d'inscrit.
STOPPED = "stopped"
_KEEP_FINISHED = timedelta(hours=1)

# (espace, branche, utilisateur, source) : chacun collecte dans SON brouillon.
JobKey = tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]


@dataclass
class CollectJob:
    state: str
    started_at: datetime
    finished_at: datetime | None = None
    report: dict[str, object] | None = None
    error: dict[str, object] | None = None
    progress: CollectProgress = field(default_factory=CollectProgress)
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def payload(self) -> dict[str, object]:
        return {
            "state": self.state,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "report": self.report,
            "error": self.error,
            "progress": self.progress.payload(),
        }


class CollectJobs:
    def __init__(self) -> None:
        self._jobs: dict[JobKey, CollectJob] = {}

    def get(self, key: JobKey) -> CollectJob | None:
        return self._jobs.get(key)

    def stop(self, key: JobKey) -> CollectJob | None:
        """Arrête la collecte en cours pour cette clé (décision de Gael, ticket 3abe7ca7) :
        la tâche est annulée, et c'est elle qui passe « arrêtée » en se déroulant, après
        avoir rendu le verrou de la source, la connexion du pool et tué git. Sans collecte
        en cours : rend la dernière tâche telle quelle (ou None), rien n'est fait.

        Refus `collect_stop_too_late` une fois l'inscription commencée : la couper
        laisserait un résultat partiel, ce que la décision exclut."""
        job = self._jobs.get(key)
        if job is None or job.state != RUNNING or job.task is None:
            return job
        if job.progress.committing:
            raise SourceError("collect_stop_too_late", 409)
        # Boucle d'événements unique : entre ce contrôle et l'annulation, la tâche ne peut
        # pas entrer dans l'inscription ; l'annulation la trouve à une attente d'avant.
        job.task.cancel()
        return job

    async def cancel_all(self) -> None:
        """Arrête toutes les collectes et attend leur fin : l'arrêt de l'application avant
        une restauration (ticket 2f779193, piège 6) ne laisse rien écrire dans la base ni
        dans les volumes qu'elle remplace."""
        tasks = [j.task for j in self._jobs.values() if j.task is not None and not j.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=30)

    def start(
        self, key: JobKey, run: Callable[[CollectProgress], Awaitable[dict[str, object]]]
    ) -> CollectJob:
        """Lance la collecte, ou rend celle qui tourne déjà pour cette clé
        (deux clics ne lancent pas deux collectes)."""
        self._forget_old()
        current = self._jobs.get(key)
        if current is not None and current.state == RUNNING:
            return current
        job = CollectJob(state=RUNNING, started_at=datetime.now(UTC))
        self._jobs[key] = job
        job.task = asyncio.create_task(self._run(job, run))
        return job

    async def _run(
        self, job: CollectJob, run: Callable[[CollectProgress], Awaitable[dict[str, object]]]
    ) -> None:
        try:
            job.report = await run(job.progress)
            job.state = DONE
        except ApiError as exc:
            job.error = {"error": exc.code, "error_args": exc.args_dict, "status": exc.status_code}
            job.state = FAILED
        except SourceError as exc:
            job.error = {"error": exc.code, "error_args": exc.args_dict, "status": exc.status}
            job.state = FAILED
        except Exception:
            log.exception("collect_job_crashed")
            job.error = {"error": "collect_failed", "error_args": {}, "status": 502}
            job.state = FAILED
        except asyncio.CancelledError:
            # `CancelledError` n'est pas une `Exception` : sans cette branche, une collecte
            # arrêtée resterait « en cours » pour toujours. L'annulation est relancée.
            log.info("collect_job_stopped")
            job.state = STOPPED
            raise
        finally:
            job.finished_at = datetime.now(UTC)

    def _forget_old(self) -> None:
        limit = datetime.now(UTC) - _KEEP_FINISHED
        for key, job in list(self._jobs.items()):
            if job.state != RUNNING and job.finished_at and job.finished_at < limit:
                del self._jobs[key]
