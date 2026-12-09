"""Chronométrage des lectures du raw en base (ticket 558ea09f) : depuis la bascule raw
(ticket 1e5b3664), le raw des sources se lit en base ; ces lectures sont dans l'étape
`raw_db` d'un événement `read_timing`, dans la lecture qui les englobe (Explorateur,
documents raw MCP) ou à elles seules. Sans cela, la comparaison avant / après la bascule
ferait disparaître le temps du raw au lieu de le montrer en base."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio import read_timing
from ossie_studio.read_timing import measured_read, raw_db_read, step
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_mcp_reads import AGENT, _ids, _ok, space  # noqa: F401
from tests.test_raw_explorer import _git_files
from tests.test_read_timing import Recorder


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    found = Recorder()
    monkeypatch.setattr(read_timing, "log", found)
    read_timing._label.set(None)
    return found


# --- La mécanique ------------------------------------------------------------------------


@raw_db_read
async def _lire_raw(delay: float) -> str:
    await asyncio.sleep(delay)
    return "contenu"


@raw_db_read
async def _lire_raw_compose() -> str:
    """Une lecture du raw en base qui en appelle une autre (comme `db_raw_index`)."""
    await asyncio.sleep(0.02)
    return await _lire_raw(0.02)


async def test_une_lecture_raw_seule_est_une_lecture_mesuree(recorder: Recorder) -> None:
    assert await _lire_raw(0.01) == "contenu"
    [event] = recorder.events
    assert event["read_function"] == "_lire_raw" and event["outcome"] == "ok"
    assert event["raw_db_ms"] >= 10


async def test_une_lecture_raw_rejoint_la_lecture_englobante(recorder: Recorder) -> None:
    async with measured_read("explorer_index", space_id="s"):
        with step("index_compare"):
            await asyncio.sleep(0.01)
        await _lire_raw(0.01)
        await _lire_raw(0.01)
    [event] = recorder.events
    assert event["read_function"] == "explorer_index"
    assert event["index_compare_ms"] >= 10 and event["raw_db_ms"] >= 20


async def test_une_etape_imbriquee_dans_elle_meme_comptee_une_fois(recorder: Recorder) -> None:
    await _lire_raw_compose()
    [event] = recorder.events
    # Comptée deux fois, l'étape dépasserait la durée totale (40 + 20 ms pour 40 ms).
    assert 40 <= event["raw_db_ms"] <= event["total_ms"]


async def test_une_lecture_raw_en_echec_emet_son_issue(recorder: Recorder) -> None:
    @raw_db_read
    async def _en_panne() -> None:
        raise LookupError

    with pytest.raises(LookupError):
        await _en_panne()
    [event] = recorder.events
    assert event["outcome"] == "LookupError" and "raw_db_ms" in event


# --- Par l'API et le MCP -------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    clear_caches()
    return await make_api_space(client, app, tmp_path)


def _of(recorder: Recorder, label_part: str) -> list[dict[str, Any]]:
    return [e for e in recorder.events if label_part in e["read_label"]]


async def test_liste_de_l_explorateur_un_evenement_avec_l_index_et_le_raw(
    sp: ApiSpace, app: FastAPI, recorder: Recorder
) -> None:
    """Critère 2 : la liste de l'Explorateur lit la vue, l'index et le raw en base dans
    un seul événement."""
    await forge_collect(app, sp, _git_files())
    recorder.events.clear()
    response = await sp.client.get(f"{sp.base}/raw-explorer")
    assert response.status_code == 200, response.text
    events = _of(recorder, "/raw-explorer")
    assert [e["read_function"] for e in events] == ["explorer_index"]
    [event] = events
    assert {"raw_db_ms", "index_compare_ms"} <= set(event)


async def test_apercu_d_un_objet_raw_mesure_en_base(
    sp: ApiSpace, app: FastAPI, recorder: Recorder
) -> None:
    """Critère 1 : l'aperçu d'un objet raw (lu en base, plus dans Git) émet un
    `read_timing` avec l'étape `raw_db` ; avant ce ticket, il n'en émettait aucun."""
    await forge_collect(app, sp, _git_files())
    base = f"{sp.base}/raw-explorer/app"
    assert (await sp.client.get(f"{base}/tree")).status_code == 200
    recorder.events.clear()
    response = await sp.client.get(f"{base}/object", params={"file": "order.schema.yaml"})
    assert response.status_code == 200, response.text
    events = _of(recorder, "/raw-explorer/{slug}/object")
    assert {e["read_function"] for e in events} >= {"explorer_index", "raw_text"}
    raw_text = next(e for e in events if e["read_function"] == "raw_text")
    assert raw_text["raw_db_ms"] >= 0 and raw_text["outcome"] == "ok"
    assert all("raw_db_ms" in e for e in events if e["read_function"].startswith("raw_"))


async def test_read_document_mcp_d_un_objet_raw(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
    recorder: Recorder,
) -> None:
    """Critère 3 : `read_document` MCP sur un objet raw : un événement étiqueté de la
    primitive, avec l'étape `raw_db`."""
    identity = {"source": "ventes", "name": "customer.schema.yaml"}
    args = _ids(space, document_type="schema_raw", identity=identity)
    recorder.events.clear()
    await _ok(app, AGENT, "read_document", args)
    events = _of(recorder, "mcp:read_document")
    assert all(e["read_label"] == "mcp:read_document" for e in events)
    # L'objet en base : un seul événement. Un schéma raw se lit pour toute source collectée
    # dans l'espace (ticket 490a4b3c) : la vue (manifeste de la source) n'est plus lue.
    [read] = [e for e in events if e["read_function"] == "raw_object"]
    assert "raw_db_ms" in read
