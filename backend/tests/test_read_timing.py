"""Chronométrage des lectures (ticket b1063fe5) : la mécanique seule, sans base ni git —
un événement par lecture de haut niveau, étapes cumulées, motifs du worktree, étiquette,
et une mesure qui n'échoue jamais à la place de la lecture."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from ossie_studio import read_timing
from ossie_studio.read_timing import (
    ReadTimingLabelMiddleware,
    label_as,
    locked,
    measured_read,
    note,
    step,
    worktree_reason,
)


class Recorder:
    """Remplace le journal du module : les tests lisent les événements émis."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.warnings: list[str] = []

    def info(self, event: str, **fields: Any) -> None:
        self.events.append({"event": event, **fields})

    def warning(self, event: str, **_fields: Any) -> None:
        self.warnings.append(event)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    found = Recorder()
    monkeypatch.setattr(read_timing, "log", found)
    # Chaque test part sans étiquette (un test précédent a pu en poser une).
    read_timing._label.set(None)
    return found


def test_motifs_de_preparation_du_worktree() -> None:
    wanted = "abc d1 3"
    assert worktree_reason(True, "", wanted) == "created"
    assert worktree_reason(False, wanted, wanted) == "up_to_date"
    assert worktree_reason(False, "", wanted) == "missing_stamp"
    assert worktree_reason(False, "zzz d1 3", wanted) == "head_moved"
    assert worktree_reason(False, "abc d1 2", wanted) == "draft_changed"
    assert worktree_reason(False, "abc - 0", wanted) == "draft_changed"


async def test_un_seul_evenement_pour_une_lecture_imbriquee(recorder: Recorder) -> None:
    async with measured_read("indexed_view", space_id="s", branch="main"):
        with step("align"):
            await asyncio.sleep(0)
        async with measured_read("run_in_view", space_id="autre"):
            with step("align"):
                pass
            note(worktree_reason="up_to_date", has_draft=True)
        note(has_draft=False)  # déjà noté : la première valeur reste
    [event] = recorder.events
    assert event["event"] == "read_timing"
    assert event["read_function"] == "indexed_view"
    assert event["read_label"] == "sans_etiquette:indexed_view"
    assert event["space_id"] == "s"  # la lecture englobante garde ses attributs
    assert event["has_draft"] is True
    assert event["worktree_reason"] == "up_to_date"
    assert event["outcome"] == "ok"
    assert event["align_ms"] >= 0 and event["total_ms"] >= event["align_ms"]


async def test_deux_lectures_successives_deux_evenements(recorder: Recorder) -> None:
    for _ in range(2):
        async with measured_read("read_branch"):
            pass
    assert len(recorder.events) == 2


async def test_hors_lecture_mesuree_rien_n_est_emis(recorder: Recorder) -> None:
    with step("worktree"):
        note(worktree_reason="created")
    async with locked(asyncio.Lock(), "view_lock_wait"):
        pass
    assert recorder.events == []


async def test_une_lecture_en_echec_emet_son_code_puis_relance(recorder: Recorder) -> None:
    class Refused(Exception):
        code = "branch_not_found"

    with pytest.raises(Refused):
        async with measured_read("read_branch"):
            with step("align"):
                raise Refused
    [event] = recorder.events
    assert event["outcome"] == "branch_not_found"
    assert "align_ms" in event
    with pytest.raises(KeyError):
        async with measured_read("read_file"):
            raise KeyError("x")
    assert recorder.events[-1]["outcome"] == "KeyError"


async def test_l_attente_d_un_verrou_tenu_est_mesuree(recorder: Recorder) -> None:
    lock = asyncio.Lock()
    held = asyncio.Event()

    async def slow_writer() -> None:
        async with lock:
            held.set()
            await asyncio.sleep(0.05)

    writer = asyncio.create_task(slow_writer())
    await held.wait()
    async with measured_read("read_branch"), locked(lock, "view_lock_wait"):
        pass
    await writer
    assert recorder.events[0]["view_lock_wait_ms"] >= 30


async def test_une_mesure_qui_echoue_ne_fait_pas_echouer_la_lecture(
    recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("journal indisponible")

    monkeypatch.setattr(recorder, "info", broken)
    async with measured_read("read_branch"):
        result = 42
    assert result == 42
    assert recorder.warnings == ["read_timing_failed"]


async def test_etiquette_d_une_primitive_mcp(recorder: Recorder) -> None:
    label_as("mcp:read_document")
    async with measured_read("indexed_view"):
        pass
    assert recorder.events[0]["read_label"] == "mcp:read_document"


async def test_etiquette_http_par_le_gabarit_de_la_route(recorder: Recorder) -> None:
    app = FastAPI()
    app.add_middleware(ReadTimingLabelMiddleware)

    @app.get("/api/objets/{type}/{key}")
    async def fiche(type: str, key: str) -> dict[str, str]:
        async with measured_read("read_branch"):
            pass
        return {"ok": key}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        assert (await client.get("/api/objets/application/APP-01")).status_code == 200
    assert recorder.events[0]["read_label"] == "GET /api/objets/{type}/{key}"
