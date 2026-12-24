"""Les branches de publication abandonnées sur la forge, dans les réglages de l'espace
(ticket 66f3d824), et leur suppression avec le jeton de l'administrateur (ticket
05058285) : les trois cas (publication réglée, auteur parti avec une PR ouverte,
branche inconnue d'Ossie), la branche d'une publication en attente jamais listée, la
forge en erreur et le droit `spaces:admin`.

La forge est simulée par une stratégie de test (branches et PR choisies par le test) ;
les publications sont écrites en base."""

from __future__ import annotations

import json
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
from tests.fake_forge import GOOD_TOKEN
from tests.space_fixture import ApiSpace, make_api_space, set_credential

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
        # Ce que la suppression a fait sur la forge, et avec quel jeton.
        self.closed: list[str] = []
        self.deleted: list[str] = []
        self.tokens: set[str] = set()
        self.merged: set[str] = set()
        self.delete_error: ForgeError | None = None

    def repo_name(self, base_url: str, repo_url: str) -> str:
        return self._real.repo_name(base_url, repo_url)

    async def list_branch_tips(self, *_args: Any) -> list[BranchTip]:
        if self.error is not None:
            raise self.error
        return self.tips

    async def list_pull_requests(
        self, _client: Any, _url: str, token: str, _repo: str, *, target: str
    ) -> list[PullRequest]:
        self.targets.append(target)
        self.tokens.add(token)
        return [p for p in self.prs if p.target == target and p.source not in self.closed]

    async def get_pull_request(
        self, _client: Any, _url: str, token: str, _repo: str, pr_id: str
    ) -> PullRequest:
        self.tokens.add(token)
        pr = _pr("ossie/x", "x")
        return PullRequest(
            **{**pr.__dict__, "id": pr_id, "state": "merged" if pr_id in self.merged else "open"}
        )

    async def close_pull_request(
        self,
        _client: Any,
        _url: str,
        token: str,
        _repo: str,
        pr_id: str,
        comment: str | None = None,
    ) -> PullRequest:
        self.tokens.add(token)
        pr = next(p for p in self.prs if p.id == pr_id)
        assert comment
        self.closed.append(pr.source)
        return pr

    async def delete_branch(
        self, _client: Any, _url: str, token: str, _repo: str, branch: str
    ) -> None:
        self.tokens.add(token)
        if self.delete_error is not None:
            raise self.delete_error
        if branch in self.deleted:
            raise ForgeError("forge_branch_not_found")
        self.deleted.append(branch)


def _pr(source: str, author: str, *, from_fork: bool = False, pr_id: str = "7") -> PullRequest:
    return PullRequest(
        id=pr_id,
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
            "target_ref, outcome, status, pr_url, created_at, pr_id) "
            "VALUES ($1, $2, $3, $4, 'work/principale', 'pr', $5, $6, "
            "coalesce($7, now()), $8)",
            uuid.UUID(space.space_id),
            uuid.UUID(space.branch_id),
            user_id,
            branch,
            status,
            extra.get("pr_url"),
            extra.get("created_at"),
            extra.get("pr_id"),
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


# --- Supprimer une branche abandonnée (ticket 05058285) -----------------------------------

BRANCH = "ossie/denis-3/work/principale"


async def _delete(space: ApiSpace, branch: str = BRANCH) -> httpx.Response:
    return await space.client.post(
        f"/api/spaces/{space.space_id}/abandoned-branches/delete", json={"branch": branch}
    )


async def _audit(app: FastAPI) -> list[dict[str, Any]]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT object_label, detail FROM audit_log WHERE object_type = 'space_branch' "
            "ORDER BY id"
        )
    return [
        {
            "label": r["object_label"],
            **(r["detail"] if isinstance(r["detail"], dict) else json.loads(r["detail"])),
        }
        for r in rows
    ]


async def test_supprime_la_branche_et_ferme_sa_pr_avec_le_jeton_de_l_administrateur(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_credential(app, space)
    forge = _Forge(
        [], [_pr(BRANCH, "denis-forge"), _pr("ossie/autre/work/principale", "x", pr_id="8")]
    )
    _install(monkeypatch, forge)
    response = await _delete(space)
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True
    assert forge.closed == [BRANCH]  # la PR de cette branche seulement
    assert forge.deleted == [BRANCH]
    # Le jeton personnel de l'administrateur, jamais celui de l'espace.
    assert forge.tokens == {GOOD_TOKEN}
    [entry] = await _audit(app)
    assert entry["branch"] == BRANCH
    assert entry["closed_pull_requests"] == [f"https://github.example.org/pr/{BRANCH}"]
    assert GOOD_TOKEN not in str(entry)


async def test_branche_sans_pr_et_rejeu_sans_effet(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_credential(app, space)
    forge = _Forge([], [])
    _install(monkeypatch, forge)
    first = await _delete(space)
    assert (first.status_code, first.json()["deleted"]) == (200, True)
    # Supprimée entre-temps : l'action se termine sans erreur.
    again = await _delete(space)
    assert (again.status_code, again.json()["deleted"]) == (200, False)
    assert forge.closed == []


async def test_sans_jeton_personnel_rien_n_est_fait(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _Forge([], [_pr(BRANCH, "x")])
    _install(monkeypatch, forge)
    response = await _delete(space)
    assert response.status_code == 409
    assert response.json()["error"] == "abandoned_branch_credential_missing"
    assert (forge.closed, forge.deleted, forge.tokens) == ([], [], set())


async def test_refus_de_la_forge_affiche_sans_autre_jeton(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_credential(app, space)
    forge = _Forge([], [])
    forge.delete_error = ForgeError("forge_permission_denied", "branche protégée")
    _install(monkeypatch, forge)
    response = await _delete(space)
    assert response.status_code == 403
    assert response.json()["error"] == "forge_permission_denied"
    assert forge.tokens == {GOOD_TOKEN}
    assert await _audit(app) == []


async def test_branche_d_une_publication_en_attente_refusee(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_credential(app, space)
    chloe = await _person(app, "chloe@example.org")
    await _publication(app, space, chloe, BRANCH, "pending")
    forge = _Forge([], [])
    _install(monkeypatch, forge)
    response = await _delete(space)
    assert response.status_code == 409
    assert response.json()["error"] == "abandoned_branch_pending"
    assert forge.deleted == []


async def test_auteur_desactive_publication_fusionnee_entre_temps(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_credential(app, space)
    bruno = await _person(app, "bruno@example.org", disabled=True)
    await _publication(app, space, bruno, BRANCH, "pending", pr_id="9")
    forge = _Forge([], [])
    forge.merged = {"9"}
    _install(monkeypatch, forge)
    response = await _delete(space)
    assert response.status_code == 409
    assert response.json()["error"] == "abandoned_branch_merged"
    assert forge.deleted == []
    # Encore ouverte : l'auteur désactivé n'empêche pas la suppression.
    forge.merged = set()
    assert (await _delete(space)).status_code == 200
    assert forge.deleted == [BRANCH]
    # La publication est réglée sur-le-champ : elle ne bloque plus la file.
    async with app.state.pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM publications WHERE personal_branch = $1", BRANCH
        )
    assert status == "closed"


@pytest.mark.parametrize("branch", ["main", "feature/x", "ossie/../main"])
async def test_branche_hors_de_ossie_refusee(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch, branch: str
) -> None:
    await set_credential(app, space)
    forge = _Forge([], [])
    _install(monkeypatch, forge)
    response = await _delete(space, branch)
    assert response.status_code == 409
    assert response.json()["error"] == "abandoned_branch_not_ossie"
    assert forge.tokens == set()


async def test_suppression_reservee_a_l_administrateur(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _Forge([], [])
    _install(monkeypatch, forge)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('Lecteur2', $1) RETURNING id",
            ["spaces:read"],
        )
    await create_plain_user(app, "lecteur2@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'lecteur2@example.org'", profile
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur2@example.org", PASSWORD)
        response = await other.post(
            f"/api/spaces/{space.space_id}/abandoned-branches/delete", json={"branch": BRANCH}
        )
    assert response.status_code == 403
    assert forge.deleted == []
