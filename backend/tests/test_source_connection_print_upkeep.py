"""L'entretien des empreintes de connexion quand la version publiée d'une branche bouge
(`sources/print_upkeep.py`, epic deaa6d1c).

- Une empreinte qu'aucun manifeste en usage ne couvre plus est retirée : un manifeste remis
  hors d'Ossie à un état ancien ne repasse plus sans contrôle.
- Une empreinte reste tant qu'un brouillon, la version publiée ou une branche de travail
  (pour la base) l'utilise, et pendant un délai de grâce après son enregistrement.
- Une branche de travail fusionnée dans la base y apporte l'empreinte du manifeste fusionné ;
  le même manifeste poussé sur la base sans fusion reste refusé.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.sources import connection_use
from ossie_studio.sources.connection_prints import access_digest, db_record_print
from ossie_studio.sources.manifest import parse_manifest
from ossie_studio.sources.source_error import SourceError
from tests.conftest import db_fetchval
from tests.space_fixture import ApiSpace, forge_edit, git
from tests.test_secret_owner import join  # noqa: F401 — fixture partagée
from tests.test_source_connection_use import (  # noqa: F401 — fixture partagée
    ALICE,
    Stage,
    _body,
    _git,
    stage,
)

BASE = "work/principale"
CHILD = "work/travail"
PRINT = "source_connection_print_mismatch"
NARROW: dict[str, Any] = {"exclusions": ["vendor"]}
NARROWER: dict[str, Any] = {"exclusions": ["vendor", "docs"]}


async def _declare(scene: Stage, **params: object) -> None:
    declared = await scene.alice.post(
        scene.sources, json={"slug": "depot", "type": "git", **_body("alice-gh", **params)}
    )
    assert declared.status_code == 201, declared.text
    scene.publish("depot", _git("depot", "alice-gh", **params))


async def _save(scene: Stage, **params: object) -> None:
    saved = await scene.alice.put(f"{scene.sources}/depot", json=_body("alice-gh", **params))
    assert saved.status_code == 200, saved.text


async def _workdir(app: FastAPI, branch_id: uuid.UUID) -> DraftWorkdir:
    admin_id = await db_fetchval(app, "SELECT id FROM users WHERE is_bootstrap")
    assert isinstance(admin_id, uuid.UUID)
    return DraftWorkdir(
        app.state.workdir_manager, app.state.draft_views, app.state.pool, admin_id, branch_id
    )


async def _refresh(scene: Stage, branch_id: uuid.UUID | None = None, ref: str = BASE) -> None:
    """La version publiée de la branche est comparée à Git (l'entretien suit)."""
    branch = branch_id or uuid.UUID(scene.space.branch_id)
    workdir = await _workdir(scene.app, branch)
    await workdir.compare_index(uuid.UUID(scene.space.space_id), ref, scene.space.url, "x", None)


async def _age_prints(scene: Stage) -> None:
    """Les empreintes passent le délai de grâce."""
    async with scene.app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE source_connection_prints SET recorded_at = now() - interval '1 hour'"
        )


async def _clear_drafts(scene: Stage) -> None:
    """Les brouillons sont partis (publiés, ou abandonnés)."""
    async with scene.app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM drafts")


async def _digest(scene: Stage, **params: object) -> str:
    manifest = parse_manifest(_git("depot", "alice-gh", **params))
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.db_cited_connection(
            conn, uuid.UUID(scene.space.space_id), "git", "alice-gh"
        )
    assert found is not None
    return access_digest("git", "alice-gh", manifest.parameters, found)


async def _prints(scene: Stage, branch_id: uuid.UUID | None = None) -> set[str]:
    branch = branch_id or uuid.UUID(scene.space.branch_id)
    async with scene.app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT digest FROM source_connection_prints WHERE branch_id = $1", branch
        )
    return {str(r["digest"]) for r in rows}


async def _collect_status(scene: Stage) -> tuple[int, str | None]:
    answer = await scene.bob.post(f"{scene.sources}/depot/collect", params={"force": True})
    body = answer.json()
    return answer.status_code, body.get("error") if isinstance(body, dict) else None


@pytest.fixture
async def scene(stage: Stage) -> Stage:  # noqa: F811
    """L'espace, sa base et la connexion personnelle « alice-gh » d'Alice."""
    return stage


# --- Empreintes périmées ---------------------------------------------------------------------


async def test_un_etat_ancien_remis_hors_d_ossie_est_refuse(scene: Stage) -> None:
    """Alice restreint la source (une exclusion de plus), c'est publié. Remettre l'ancien
    manifeste hors d'Ossie ne retrouve plus l'ancienne empreinte."""
    await _declare(scene, **NARROW)
    await _save(scene, **NARROWER)
    scene.publish("depot", _git("depot", "alice-gh", **NARROWER))
    await _clear_drafts(scene)
    await _age_prints(scene)
    await _refresh(scene)
    assert await _prints(scene) == {await _digest(scene, **NARROWER)}
    scene.publish("depot", _git("depot", "alice-gh", **NARROW))
    assert await _collect_status(scene) == (409, PRINT)


async def test_l_empreinte_d_un_brouillon_reste(scene: Stage) -> None:
    """Le brouillon d'Alice garde l'état restreint, pas encore publié : son empreinte reste,
    comme celle de la version publiée."""
    await _declare(scene, **NARROW)
    await _save(scene, **NARROWER)
    await _age_prints(scene)
    await _refresh(scene)
    assert await _prints(scene) == {
        await _digest(scene, **NARROW),
        await _digest(scene, **NARROWER),
    }


async def test_une_empreinte_recente_reste(scene: Stage) -> None:
    await _declare(scene, **NARROW)
    await _save(scene, **NARROWER)
    scene.publish("depot", _git("depot", "alice-gh", **NARROWER))
    await _clear_drafts(scene)
    await _refresh(scene)
    assert len(await _prints(scene)) == 2


async def test_une_source_supprimee_perd_son_empreinte(scene: Stage) -> None:
    await _declare(scene, **NARROW)
    forge_edit(scene.space, {"sources/depot/manifest.yaml": None})
    await _clear_drafts(scene)
    await _age_prints(scene)
    await _refresh(scene)
    assert await _prints(scene) == set()


# --- Fusion d'une branche de travail ---------------------------------------------------------


def _forge_branch(space: ApiSpace, ref: str) -> None:
    """Crée la branche `ref` sur la forge, depuis la base."""
    clone = space.tmp / f"forge-{uuid.uuid4().hex[:6]}"
    git(space.tmp, "clone", "-q", "-b", BASE, space.url.removeprefix("file://"), str(clone))
    git(clone, "push", "-q", "origin", f"HEAD:refs/heads/{ref}")


def _forge_merge(space: ApiSpace, ref: str) -> None:
    """Fusionne la branche `ref` dans la base, sur la forge."""
    clone = space.tmp / f"forge-{uuid.uuid4().hex[:6]}"
    git(space.tmp, "clone", "-q", "-b", BASE, space.url.removeprefix("file://"), str(clone))
    git(clone, "merge", "-q", "--no-edit", f"origin/{ref}")
    git(clone, "push", "-q", "origin", f"HEAD:refs/heads/{BASE}")


async def _child(scene: Stage) -> uuid.UUID:
    """Une branche de travail sur la forge et dans l'espace, où le manifeste restreint est
    publié avec son empreinte, posée par Alice sur cette branche seulement."""
    _forge_branch(scene.space, CHILD)
    space_id = uuid.UUID(scene.space.space_id)
    alice = await db_fetchval(scene.app, "SELECT id FROM users WHERE email = $1", ALICE)
    assert isinstance(alice, uuid.UUID)
    async with scene.app.state.pool.acquire() as conn:
        child: uuid.UUID = await conn.fetchval(
            "INSERT INTO space_branches (space_id, git_ref, slug, kind, label) "
            "VALUES ($1, $2, 'travail', 'work', 'travail') RETURNING id",
            space_id,
            CHILD,
        )
        await db_record_print(
            conn, space_id=space_id, branch_id=child, source_slug="depot",
            digest=await _digest(scene, **NARROWER), recorded_by=alice,
        )  # fmt: skip
    forge_edit(
        scene.space, {"sources/depot/manifest.yaml": _git("depot", "alice-gh", **NARROWER)}, CHILD
    )
    await _refresh(scene, child, CHILD)
    return child


async def _base_serves(scene: Stage, **params: object) -> bool:
    space_id = uuid.UUID(scene.space.space_id)
    manifest = parse_manifest(_git("depot", "alice-gh", **params))
    async with scene.app.state.pool.acquire() as conn:
        try:
            await connection_use.forge_for_source(
                conn, space_id, uuid.UUID(scene.space.branch_id), manifest
            )
        except SourceError as exc:
            assert exc.code == PRINT
            return False
    return True


async def test_la_fusion_d_une_branche_de_travail_apporte_son_empreinte(scene: Stage) -> None:
    await _declare(scene, **NARROW)
    await _child(scene)
    assert not await _base_serves(scene, **NARROWER)
    _forge_merge(scene.space, CHILD)
    await _refresh(scene)
    assert await _base_serves(scene, **NARROWER)
    assert await _digest(scene, **NARROWER) in await _prints(scene)


async def test_le_meme_manifeste_pousse_sur_la_base_sans_fusion_reste_refuse(
    scene: Stage,
) -> None:
    await _declare(scene, **NARROW)
    child = await _child(scene)
    # La branche de travail avance encore : sa tête n'est pas dans la base.
    forge_edit(scene.space, {"notes.md": "suite\n"}, CHILD)
    await _refresh(scene, child, CHILD)
    scene.publish("depot", _git("depot", "alice-gh", **NARROWER))
    await _refresh(scene)
    assert not await _base_serves(scene, **NARROWER)


@pytest.mark.parametrize("aged", [False, True])
async def test_la_base_garde_l_empreinte_qu_une_branche_de_travail_utilise(
    scene: Stage, aged: bool
) -> None:
    """La branche de travail publie encore l'ancien manifeste de la base : l'empreinte de
    la base, qui vaut pour elle, reste après le changement de la base."""
    await _declare(scene, **NARROW)
    _forge_branch(scene.space, CHILD)
    space_id = uuid.UUID(scene.space.space_id)
    async with scene.app.state.pool.acquire() as conn:
        child: uuid.UUID = await conn.fetchval(
            "INSERT INTO space_branches (space_id, git_ref, slug, kind, label) "
            "VALUES ($1, $2, 'travail', 'work', 'travail') RETURNING id",
            space_id,
            CHILD,
        )
    await _refresh(scene, child, CHILD)
    await _save(scene, **NARROWER)
    scene.publish("depot", _git("depot", "alice-gh", **NARROWER))
    await _clear_drafts(scene)
    if aged:
        await _age_prints(scene)
    await _refresh(scene)
    assert await _digest(scene, **NARROW) in await _prints(scene)


# --- Ce que couvre l'empreinte ---------------------------------------------------------------


async def test_l_empreinte_salesforce_couvre_la_consommation_du_quota(scene: Stage) -> None:
    """La réserve de quota et la lecture des valeurs par record type règlent combien
    d'appels d'API la collecte consomme sur l'org du propriétaire : les changer hors d'Ossie
    change l'empreinte."""
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.db_cited_connection(
            conn, uuid.UUID(scene.space.space_id), "git", "alice-gh"
        )
    assert found is not None
    usual = {"quota_reserve_percent": 20, "record_type_values": False}
    digest = access_digest("salesforce", "org", usual, found)
    for change in ({"quota_reserve_percent": 0}, {"record_type_values": True}):
        assert access_digest("salesforce", "org", {**usual, **change}, found) != digest


async def test_l_empreinte_ne_depend_pas_du_proprietaire(scene: Stage) -> None:
    """Une connexion reprise par un successeur garde les empreintes de ses sources."""
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.db_cited_connection(
            conn, uuid.UUID(scene.space.space_id), "git", "alice-gh"
        )
    assert found is not None
    params = {"repository": "acme/depot", "branch": "main"}
    taken_over = replace(found, owner_id=uuid.uuid4())
    assert access_digest("git", "alice-gh", params, taken_over) == access_digest(
        "git", "alice-gh", params, found
    )
