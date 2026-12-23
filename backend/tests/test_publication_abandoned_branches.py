"""Les branches de publication abandonnées sur la forge, dans les réglages de l'espace
(ticket 66f3d824) : les trois cas (publication réglée, auteur parti avec une PR ouverte,
branche inconnue d'Ossie), la branche d'une publication en attente jamais listée, la
forge en erreur et le droit `spaces:admin`.

La forge est simulée par une stratégie de test (branches et PR choisies par le test) ;
les publications sont écrites en base."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.forges.base import BranchTip, ForgeError, PullRequest
from ossie_studio.forges.registry import get_strategy
from ossie_studio.spaces import abandoned_branches
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, make_api_space

PASSWORD = "motdepasse-solide"
DATE = "2026-12-20T10:15:00Z"
OLDER = datetime(2026, 1, 1, tzinfo=UTC)


class _Forge:
    """Une forge GitHub dont les branches `ossie/…` et les PR ouvertes sont celles du test."""

    def __init__(self, tips: list[BranchTip], prs: list[PullRequest]) -> None:
        self.tips = tips
        self.prs = prs
        self.error: ForgeError | None = None
        self.targets: list[str] = []
        self._real = get_strategy("github")

    def repo_name(self, base_url: str, repo_url: str) -> str:
        return self._real.repo_name(base_url, repo_url)

    async def list_branch_tips(self, *_args: Any) -> list[BranchTip]:
        if self.error is not None:
            raise self.error
        return self.tips

    async def list_pull_requests(self, *_args: Any, target: str) -> list[PullRequest]:
        self.targets.append(target)
        return [p for p in self.prs if p.target == target]


def _pr(source: str, author: str, *, from_fork: bool = False) -> PullRequest:
    return PullRequest(
        id="7",
        number=7,
        url=f"https://github.example.org/pr/{source}",
        state="open",
        source=source,
        target="work/principale",
        author=author,
        title="Publication",
        from_fork=from_fork,
    )


async def _person(app: FastAPI, email: str, *, disabled: bool = False) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "UPDATE users SET display_name = $2, disabled_at = CASE WHEN $3 THEN now() END "
            "WHERE email = $1 RETURNING id",
            email,
            email.split("@")[0].capitalize(),
            disabled,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _publication(
    app: FastAPI, space: ApiSpace, user_id: uuid.UUID, branch: str, status: str, **extra: Any
) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
            "target_ref, outcome, status, pr_url, created_at) "
            "VALUES ($1, $2, $3, $4, 'work/principale', 'pr', $5, $6, "
            "coalesce($7, now()))",
            uuid.UUID(space.space_id),
            uuid.UUID(space.branch_id),
            user_id,
            branch,
            status,
            extra.get("pr_url"),
            extra.get("created_at"),
        )


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Any) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _install(monkeypatch: pytest.MonkeyPatch, forge: _Forge) -> None:
    monkeypatch.setattr(abandoned_branches, "get_strategy", lambda _forge: forge)


async def _list(space: ApiSpace) -> httpx.Response:
    return await space.client.get(f"/api/spaces/{space.space_id}/abandoned-branches")


async def test_les_trois_cas_et_la_publication_en_attente_exclue(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await _person(app, "alice@example.org")
    bruno = await _person(app, "bruno@example.org", disabled=True)
    chloe = await _person(app, "chloe@example.org")
    settled, gone, deleted, unknown, pending = (
        "ossie/alice-1/work/principale",
        "ossie/bruno-2/work/principale",
        "ossie/denis-3/work/principale",
        "ossie/inconnu-4/work/principale",
        "ossie/chloe-5/work/principale",
    )
    # (a) : la dernière publication est retirée (une plus ancienne était fusionnée).
    await _publication(app, space, alice, settled, "merged", created_at=OLDER)
    await _publication(app, space, alice, settled, "withdrawn", pr_url="https://pr/a")
    # (b) : auteur désactivé avec sa publication en attente.
    await _publication(app, space, bruno, gone, "pending", pr_url="https://pr/b")
    # Publication en attente d'un compte actif : jamais listée.
    await _publication(app, space, chloe, pending, "pending")
    tips = [
        BranchTip(name, "f" * 40, DATE, "Auteur du commit")
        for name in (settled, gone, deleted, unknown, pending)
    ]
    # (b) : compte supprimé (aucune publication), sa PR est encore ouverte. Une PR venue
    # d'un fork, même nom de branche, ne compte pas.
    forge = _Forge(tips, [_pr(deleted, "denis-forge"), _pr(unknown, "intrus", from_fork=True)])
    _install(monkeypatch, forge)

    response = await _list(space)
    assert response.status_code == 200, response.text
    data = response.json()
    rows = {r["branch"]: r for r in data["branches"]}
    assert set(rows) == {settled, gone, deleted, unknown}
    assert data["truncated"] is False

    assert rows[settled]["case"] == "settled"
    assert rows[settled]["publication_status"] == "withdrawn"
    assert (rows[settled]["creator"], rows[settled]["creator_source"]) == ("Alice", "ossie")
    assert rows[settled]["pr_url"] == "https://pr/a"

    assert rows[gone]["case"] == "author_gone"
    assert (rows[gone]["creator"], rows[gone]["creator_source"]) == ("Bruno", "ossie")

    assert rows[deleted]["case"] == "author_gone"
    assert (rows[deleted]["creator"], rows[deleted]["creator_source"]) == ("denis-forge", "forge")
    assert rows[deleted]["pr_url"].endswith(deleted)

    assert rows[unknown]["case"] == "unknown"
    assert (rows[unknown]["creator"], rows[unknown]["pr_url"]) == ("Auteur du commit", None)

    for row in data["branches"]:
        assert row["committed_at"] == DATE
        assert row["branch"] in row["branch_url"]
    # Les PR ouvertes ne sont lues que pour les branches qu'Ossie ne connaît pas.
    assert forge.targets == ["work/principale"]


async def test_aucune_branche_abandonnee_liste_vide(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _Forge([], []))
    response = await _list(space)
    assert response.status_code == 200
    assert response.json() == {"branches": [], "truncated": False}


async def test_date_ou_auteur_absents_rendus_inconnus(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _Forge([BranchTip("ossie/x-1/work/principale", "a" * 40)], []))
    [row] = (await _list(space)).json()["branches"]
    assert (row["committed_at"], row["creator"]) == (None, None)


@pytest.mark.parametrize(
    ("code", "status"),
    [("connection_url_unreachable", 502), ("connection_token_invalid", 403)],
)
async def test_forge_en_erreur_n_est_pas_une_liste_vide(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch, code: str, status: int
) -> None:
    forge = _Forge([], [])
    forge.error = ForgeError(code)
    _install(monkeypatch, forge)
    response = await _list(space)
    assert response.status_code == status
    assert response.json()["error"] == code


async def test_reserve_a_l_administrateur_de_l_espace(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _Forge([], []))
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('Lecteur', $1) RETURNING id",
            ["spaces:read"],
        )
    await create_plain_user(app, "lecteur@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'lecteur@example.org'", profile
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur@example.org", PASSWORD)
        response = await other.get(f"/api/spaces/{space.space_id}/abandoned-branches")
    assert response.status_code == 403
