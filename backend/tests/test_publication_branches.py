"""Publier sur sa branche personnelle (epic « Publication par branche personnelle et pull
requests », ticket ee6b9813) : branche `ossie/<identifiant>/<branche>` recréée depuis la
base, poussée, puis selon les droits fusion immédiate par la forge, PR ouverte, ou
« prête pour la fusion » ; une publication en attente fige le brouillon et désactive
« Publier » ; avec le droit de fusion, une file non vide aussi."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import load_schema
from tests import fake_forge
from tests.conftest import create_plain_user, wire_fake_idp
from tests.space_fixture import (
    ApiSpace,
    draft_write,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)

OBJ = "sources/s/raw/O.schema.yaml"
OTHER = "sources/s/raw/P.schema.yaml"
BASE = "work/principale"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace) -> Any:
    """Le faux GitHub de l'espace, gardé pour lire ses PR."""
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


async def _caps(app: FastAPI, *extra: str) -> None:
    """Les droits de la personne (l'administrateur des tests perd son profil d'admin)."""
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"p-{uuid.uuid4().hex[:6]}",
            ["spaces:read", "spaces:publish", *extra],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE is_bootstrap", profile)


async def _readiness(app: FastAPI, sp: ApiSpace) -> dict[str, Any]:
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    response = await sp.client.get(f"{sp.base}/draft/readiness")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _publish(sp: ApiSpace, comment: str = "Ma publication") -> Any:
    return await sp.client.post(f"{sp.base}/draft/publish", json={"comment": comment})


def _refs(sp: ApiSpace) -> list[str]:
    out = subprocess.run(
        ["git", "ls-remote", sp.url.removeprefix("file://")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(line.split("\t")[1] for line in out.splitlines() if "\t" in line)


def _git(sp: ApiSpace, *args: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", sp.url.removeprefix("file://"), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _personal(refs: list[str]) -> list[str]:
    return [r.removeprefix("refs/heads/") for r in refs if r.startswith("refs/heads/ossie/")]


async def _draft_count(sp: ApiSpace) -> int:
    count: int = (await sp.client.get(f"{sp.base}/draft")).json()["count"]
    return count


async def test_sans_droit_particulier_branche_prete_pour_la_fusion(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Critère 1 : la branche est recréée depuis la base, le brouillon y est poussé, la
    branche est « prête pour la fusion ». Critère 8 : la base est la branche de l'espace
    (work/principale), pas main. Critère 5 : « Publier » se désactive, avec la raison."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app)
    base_head = _git(sp, "rev-parse", BASE)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "ready" and body["pull_request"] is None
    [branch] = _personal(_refs(sp))
    assert branch == body["branch"] and branch.startswith("ossie/") and branch.endswith(f"/{BASE}")
    assert _git(sp, "rev-parse", f"{branch}^") == base_head
    assert load_schema(forge_read(sp, OBJ, ref=branch) or "{}") == {"a": 1}
    assert forge_read(sp, OBJ) is None  # la base n'a pas bougé
    assert body["publication"]["status"] == "pending"
    # Le brouillon est figé tel quel.
    assert await _draft_count(sp) == 1
    ready = await _readiness(app, sp)
    assert "publication_pending" in ready["reasons"]
    assert ready["pending_publication"]["outcome"] == "ready" and ready["queue"] == 1
    refused = await _publish(sp)
    assert refused.status_code == 409
    assert "publication_pending" in refused.json()["error_args"]["reasons"]


async def test_ouvrir_une_pr_vers_la_base(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    """Critère 2 : une PR vers la base, visible sur la forge, avec le commentaire."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_open")
    response = await _publish(sp, "Ajoute l'objet O")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "pr" and body["pull_request"]["state"] == "open"
    [pulls] = forge.state.pulls.values()
    [pr] = pulls
    assert (pr["head"], pr["base"], pr["title"]) == (body["branch"], BASE, "Ajoute l'objet O")
    assert "ossie: Ajoute l'objet O" in pr["body"]
    assert body["publication"]["pr_url"] == body["pull_request"]["url"]
    assert forge_read(sp, OBJ) is None and await _draft_count(sp) == 1
    assert "publication_pending" in (await _readiness(app, sp))["reasons"]


async def test_relire_et_fusionner_fusion_immediate(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    """Critère 3 : avec « relire et fusionner », la forge fusionne tout de suite ; le
    brouillon se vide ; la branche personnelle est supprimée."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "merged" and body["publication"]["status"] == "merged"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert _personal(_refs(sp)) == []
    assert await _draft_count(sp) == 0
    ready = await _readiness(app, sp)
    assert "publication_pending" not in ready["reasons"] and ready["queue"] == 0


async def test_fusion_refusee_par_la_forge_la_pr_reste_en_file(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une protection de branche sur la forge : la PR reste ouverte, avec la raison."""
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", {BASE})
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "pr"
    assert "approving review is required" in body["merge_refused"]
    assert forge_read(sp, OBJ) is None and await _draft_count(sp) == 1


async def test_une_seconde_publication_repart_de_la_base(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 4 : la branche personnelle ne garde rien de la publication précédente."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app)
    first = (await _publish(sp)).json()
    # La publication précédente est retirée (ticket « Mettre de côté et rappeler »), la
    # base a avancé entre-temps.
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE publications SET status = 'withdrawn'")
    forge_edit(sp, {"sources/ailleurs.txt": "nouvelle base"})
    await draft_write(app, sp, OTHER, {"b": 2})
    second = await _publish(sp, "Seconde")
    assert second.status_code == 200, second.text
    branch = second.json()["branch"]
    assert branch == first["branch"]
    # Un seul commit au-dessus de la base du moment : la précédente a été remplacée.
    assert _git(sp, "rev-parse", f"{branch}^") == _git(sp, "rev-parse", BASE)
    assert _git(sp, "rev-list", "--count", f"{BASE}..{branch}") == "1"
    assert forge_read(sp, "sources/ailleurs.txt", ref=branch) == "nouvelle base"
    assert load_schema(forge_read(sp, OTHER, ref=branch) or "{}") == {"b": 2}


async def test_droit_de_fusion_et_file_non_vide(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 6 : avec le droit de fusion, « Publier » attend que la file soit traitée."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await create_plain_user(app, "autre@x.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        other = await conn.fetchval("SELECT id FROM users WHERE email = 'autre@x.org'")
        await conn.execute(
            "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
            "target_ref, outcome, status) VALUES ($1, $2, $3, 'ossie/autre/x', $4, 'ready', "
            "'pending')",
            uuid.UUID(sp.space_id),
            uuid.UUID(sp.branch_id),
            other,
            BASE,
        )
    ready = await _readiness(app, sp)
    assert "publication_queue" in ready["reasons"] and ready["queue"] == 1
    refused = await _publish(sp)
    assert refused.status_code == 409
    assert "publication_queue" in refused.json()["error_args"]["reasons"]
    # Sans le droit de fusion, la file des autres ne bloque pas.
    await _caps(app, "spaces:pr_open")
    assert "publication_queue" not in (await _readiness(app, sp))["reasons"]


async def test_regle_d_or_rien_n_arrive_sur_la_forge(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 7 : une erreur bloquante empêche de pousser ; rien n'arrive sur la forge."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    forge_edit(sp, {"sources/vieux/manifest.yaml": "slug: [cassé"})
    assert "validation_errors" in (await _readiness(app, sp))["reasons"]
    refused = await _publish(sp)
    assert refused.status_code == 409
    assert _personal(_refs(sp)) == []
    assert await _draft_count(sp) == 1
