"""Chronométrage des lectures sur une vraie vue (ticket b1063fe5) : base, copie de
lecture et worktree réels. Les critères d'acceptation du ticket : étapes et motifs de la
vue, lecture publiée sans worktree, `read_file`, échec nommé, aucun secret."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio import read_timing
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.spaces.workdir import WorkdirError
from tests.draft_helpers import view_dir
from tests.test_draft_views import _commit, _setup, _write
from tests.test_read_timing import Recorder

BRANCH = "work/principale"
TOKEN = "jeton-tres-secret"


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    found = Recorder()
    monkeypatch.setattr(read_timing, "log", found)
    read_timing._label.set(None)
    return found


def _reader(rel: str) -> Callable[[Path], str | None]:
    def fn(root: Path) -> str | None:
        target = root / rel
        return target.read_text() if target.exists() else None

    return fn


async def _read(workdir: DraftWorkdir, space: Any, rel: str = "a.yaml") -> str | None:
    return await workdir.read_branch(space.id, BRANCH, space.repo_url, "x", TOKEN, _reader(rel))


def _last(recorder: Recorder) -> dict[str, Any]:
    events = [e for e in recorder.events if e["event"] == "read_timing"]
    assert events, "aucun read_timing émis"
    return events[-1]


async def test_lecture_avec_brouillon_etapes_et_motifs(
    app: FastAPI, tmp_path: Path, recorder: Recorder
) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("a.yaml", "v1"))  # écriture : rien d'émis
    assert recorder.events == []
    view_dir(tmp_path, space).with_name(view_dir(tmp_path, space).name + ".stamp").unlink(
        missing_ok=True
    )
    assert await _read(workdir, space) == "v1"
    first = _last(recorder)
    assert first["read_function"] == "read_branch"
    assert first["has_draft"] is True and first["published_only"] is False
    assert first["worktree_reason"] == "missing_stamp"
    assert first["draft_objects"] == 1
    for name in ("view_lock_wait", "copy_lock_wait", "draft_load", "worktree", "read_fn"):
        assert f"{name}_ms" in first, name
    # Relue aussitôt : la vue est à jour, la copie n'est pas réalignée.
    await _read(workdir, space)
    again = _last(recorder)
    assert again["worktree_reason"] == "up_to_date"
    assert again["aligned"] is False
    assert len(recorder.events) == 2
    # Après une écriture qui change le brouillon… puis une vue rendue périmée.
    await _commit(workdir, space, _write("a.yaml", "v2"))
    stamp = view_dir(tmp_path, space).with_name(view_dir(tmp_path, space).name + ".stamp")
    stamp.write_text(stamp.read_text().rsplit(" ", 1)[0] + " 0")
    await _read(workdir, space)
    assert _last(recorder)["worktree_reason"] == "draft_changed"


async def test_lecture_sans_brouillon_sans_worktree(
    app: FastAPI, tmp_path: Path, recorder: Recorder
) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    assert await _read(workdir, space) is None
    event = _last(recorder)
    assert event["has_draft"] is False
    assert "worktree_ms" not in event and "worktree_reason" not in event
    assert "copy_lock_wait_ms" in event and "read_fn_ms" in event


async def test_vue_indexee_avec_brouillon(app: FastAPI, tmp_path: Path, recorder: Recorder) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("a.yaml", "v1"))
    await workdir.indexed_view(space.id, BRANCH, space.repo_url, "x", TOKEN)
    [event] = [e for e in recorder.events if e["event"] == "read_timing"]
    assert event["read_function"] == "indexed_view"  # une seule mesure, pas run_in_view
    assert event["has_draft"] is True
    assert "index_compare_ms" in event and "worktree_reason" in event
    assert event["compared"] in {"none", "published", "draft", "published+draft"}


async def test_lecture_d_un_fichier(app: FastAPI, tmp_path: Path, recorder: Recorder) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("a.yaml", "v1"))
    assert await workdir.read_file(space.id, BRANCH, space.repo_url, "x", TOKEN, "a.yaml") == "v1"
    in_draft = _last(recorder)
    assert in_draft["read_function"] == "read_file" and "draft_db_ms" in in_draft
    assert "git_blob_ms" not in in_draft
    await workdir.read_file(space.id, BRANCH, space.repo_url, "x", TOKEN, "absent.yaml")
    published = _last(recorder)
    assert "draft_db_ms" in published and "git_blob_ms" in published


async def test_echec_nomme_avec_les_etapes_franchies(
    app: FastAPI, tmp_path: Path, recorder: Recorder
) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    with pytest.raises(WorkdirError):
        await workdir.read_branch(
            space.id, "work/absente", space.repo_url, "x", TOKEN, _reader("a.yaml")
        )
    event = _last(recorder)
    assert event["outcome"] == "branch_not_found"
    assert "copy_lock_wait_ms" in event and "align_ms" in event


async def test_aucun_secret_ni_contenu_dans_l_evenement(
    app: FastAPI, tmp_path: Path, recorder: Recorder
) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("a.yaml", "contenu-confidentiel"))
    await _read(workdir, space)
    await workdir.read_file(space.id, BRANCH, space.repo_url, "x", TOKEN, "a.yaml")
    dumped = repr(recorder.events)
    assert TOKEN not in dumped
    assert "contenu-confidentiel" not in dumped
    assert "GIT_ASKPASS" not in dumped and "env" not in {k for e in recorder.events for k in e}
