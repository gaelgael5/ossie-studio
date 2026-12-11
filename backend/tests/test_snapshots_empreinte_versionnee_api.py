"""Les clichés pris avant le ticket 88dbc03a gardent leur empreinte, par l'API : pas de faux
« à resynchroniser » (décision de Gael du 11 décembre 2026).

Un cliché pris avant 88dbc03a a une entrée d'index sans version, et une empreinte faite avec
l'ancien calcul. Il est comparé avec ce calcul jusqu'à ce que son image soit recalculée et
promue à la fusion : son entrée prend alors l'empreinte et la version du calcul courant.
Espace, objets et documents abstraits et inventés."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.snapshots.genres import FINGERPRINT_VERSION, GENRES, fingerprint
from tests.space_fixture import ApiSpace
from tests.test_cartographie_models import space  # noqa: F401 (fixture)
from tests.test_snapshots_affichage_api import ACCESS, ACCESS_TEXT, _resync_all
from tests.test_snapshots_api import SLUG, _list, anonymous  # noqa: F401 (fixture)
from tests.test_snapshots_names_api import _states
from tests.test_snapshots_sync_api import (
    IMAGE,
    _draft_text,
    _exposed,
    _reasons,
    _sync,
)
from tests.test_snapshots_units import png

BASE = "work/principale"


def _published(space: ApiSpace, into: Path) -> Path:
    """La version publiée du dépôt de l'espace, extraite dans `into`."""
    into.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "--git-dir", space.url.removeprefix("file://"), "archive", BASE],
        capture_output=True,
        check=True,
    )
    subprocess.run(["tar", "-x", "-C", str(into)], input=archive.stdout, check=True)
    return into


def _entry(app: FastAPI, snapshot_id: str) -> Path:
    root: Path = app.state.snapshots.root
    return root / "index" / f"{snapshot_id}.json"


def _index(app: FastAPI, snapshot_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_entry(app, snapshot_id).read_text(encoding="utf-8"))
    return data


def _has_pending(app: FastAPI, snapshot_id: str) -> bool:
    root: Path = app.state.snapshots.root
    return (root / "pending" / snapshot_id).exists()


def _make_legacy(app: FastAPI, taken: list[dict[str, Any]], fp: str) -> None:
    """Réécrit l'entrée d'index de ces clichés comme l'écrivait le code d'avant 88dbc03a :
    empreinte de l'ancien calcul, pas de version."""
    for item in taken:
        entry = _entry(app, item["id"])
        data = json.loads(entry.read_text(encoding="utf-8"))
        data["fingerprint"] = fp
        data.pop("fingerprint_version", None)
        entry.write_text(json.dumps(data), encoding="utf-8")


async def test_ancien_cliche_inchange_puis_change_puis_recalcule(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient, tmp_path: Path
) -> None:
    """Le modèle exposé dessine un accès (son sens compte pour le nouveau calcul, pas pour
    l'ancien). Ses deux clichés sont ramenés à l'état d'avant 88dbc03a.

    1. Image inchangée selon l'ancien calcul (documentation de l'accès) : rien n'est « à
       resynchroniser », la publication n'est pas bloquée, et l'écran qui redépose une
       image apprend qu'il n'y a rien à recalculer.
    2. Image vraiment changée selon l'ancien calcul (l'accès est renommé) : les deux
       clichés sont « à resynchroniser » ; recalculés et publiés, ils servent la nouvelle
       image et leur entrée prend le calcul courant.
    3. Désormais, le sens de l'accès, que seul le nouveau calcul voit, les rend « à
       resynchroniser »."""
    taken = await _exposed(app, space)
    published = _published(space, tmp_path / "publie")
    legacy = fingerprint(published, GENRES["modeles"], SLUG, version=1)
    current = (await _list(space.client, space, SLUG))["fingerprint"]
    assert legacy is not None and legacy != current
    _make_legacy(app, taken, legacy)

    # 1. Rien n'a changé selon l'ancien calcul.
    await _draft_text(
        app, space, ACCESS, ACCESS_TEXT.format(sens="Write") + "documentation: Une note.\n"
    )
    assert (await _sync(space.client, space))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    answer = await space.client.post(
        f"{space.base}/draft/cliches/{taken[0]['id']}/resync",
        data={"empreinte": current},
        files={"image": ("cliche.png", png(*IMAGE, fill=3), "image/png")},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == "ok"
    assert not _has_pending(app, taken[0]["id"])

    # 2. L'accès est renommé : l'image change selon l'ancien calcul aussi.
    renamed = ACCESS_TEXT.format(sens="Write").replace("Écrit la commande", "Range la commande")
    await _draft_text(app, space, ACCESS, renamed)
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    await _resync_all(app, space, anonymous, taken)
    for item in taken:
        data = _index(app, item["id"])
        assert data["fingerprint_version"] == FINGERPRINT_VERSION
        assert data["fingerprint"] != legacy

    # 3. Le sens de l'accès compte désormais.
    await _draft_text(app, space, ACCESS, renamed.replace("acces: Write", "acces: Read"))
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)
