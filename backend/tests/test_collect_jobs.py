"""Collectes en tâche de fond (`sources/jobs.py`) : arrêter une collecte (décision de Gael,
ticket 3abe7ca7). L'arrêt annule la tâche, l'état devient « arrêtée », ce qu'elle tenait
est rendu ; une fois l'inscription commencée, l'arrêt est refusé."""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import pytest

from ossie_studio.sources.jobs import DONE, RUNNING, STOPPED, CollectJobs, JobKey
from ossie_studio.sources.progress import CollectProgress
from ossie_studio.sources.source_error import SourceError


def _key(user: uuid.UUID | None = None) -> JobKey:
    return (uuid.UUID(int=1), uuid.UUID(int=2), user or uuid.UUID(int=3), "api")


async def _finished(jobs: CollectJobs, key: JobKey) -> None:
    job = jobs.get(key)
    assert job is not None and job.task is not None
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(job.task, timeout=5)


async def test_arreter_une_collecte_en_cours_l_etat_devient_arretee_et_le_verrou_est_rendu() -> (
    None
):
    jobs, lock, entered = CollectJobs(), asyncio.Lock(), asyncio.Event()
    written: list[str] = []

    async def run(progress: CollectProgress) -> dict[str, object]:
        async with lock:  # le verrou de la source, comme `SourceCollector`
            progress.enter("download")
            entered.set()
            await asyncio.Event().wait()  # une forge qui ne répond plus
            written.append("raw")
        return {}

    key = _key()
    jobs.start(key, run)
    await asyncio.wait_for(entered.wait(), timeout=5)
    assert lock.locked()
    job = jobs.stop(key)
    assert job is not None
    await _finished(jobs, key)
    assert job.state == STOPPED and job.finished_at is not None
    assert job.payload()["state"] == "stopped" and job.payload()["error"] is None
    assert not lock.locked() and written == []  # rien d'écrit, verrou rendu
    # Une nouvelle collecte peut repartir pour la même clé.
    again = jobs.start(key, run)
    assert again is not job and again.state == RUNNING
    jobs.stop(key)
    await _finished(jobs, key)


async def test_arret_refuse_une_fois_l_inscription_commencee_la_collecte_finit() -> None:
    jobs, release, writing = CollectJobs(), asyncio.Event(), asyncio.Event()

    async def run(progress: CollectProgress) -> dict[str, object]:
        progress.enter("write")
        writing.set()
        await release.wait()
        progress.finish()  # la fin d'étape ne rend pas l'arrêt possible
        await asyncio.sleep(0)
        return {"added": 1}

    key = _key()
    jobs.start(key, run)
    await asyncio.wait_for(writing.wait(), timeout=5)
    with pytest.raises(SourceError) as exc:
        jobs.stop(key)
    assert (exc.value.code, exc.value.status) == ("collect_stop_too_late", 409)
    release.set()
    await _finished(jobs, key)
    job = jobs.get(key)
    assert job is not None and job.state == DONE and job.report == {"added": 1}


async def test_arreter_sans_collecte_en_cours_ne_fait_rien() -> None:
    jobs = CollectJobs()
    assert jobs.stop(_key()) is None  # rien trouvé

    async def run(_progress: CollectProgress) -> dict[str, object]:
        return {"added": 0}

    key = _key()
    jobs.start(key, run)
    await _finished(jobs, key)
    done = jobs.stop(key)
    assert done is not None and done.state == DONE and done.report == {"added": 0}


async def test_arret_d_une_personne_n_arrete_pas_la_collecte_d_une_autre() -> None:
    """La clé d'une tâche porte la personne : chacun n'arrête que la sienne (même droit
    que pour la lancer, ticket 3abe7ca7)."""
    jobs, entered = CollectJobs(), asyncio.Event()

    async def run(_progress: CollectProgress) -> dict[str, object]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    mine, theirs = _key(uuid.UUID(int=10)), _key(uuid.UUID(int=11))
    jobs.start(theirs, run)
    await asyncio.wait_for(entered.wait(), timeout=5)
    assert jobs.stop(mine) is None
    other = jobs.get(theirs)
    assert other is not None and other.state == RUNNING
    jobs.stop(theirs)
    await _finished(jobs, theirs)
