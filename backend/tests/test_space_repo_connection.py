"""La connexion du dépôt d'un espace est une connexion de cet espace (ticket fd8c350e).

Décisions de Gael (17 et 18/12/2026) : une connexion appartient à l'espace, pas à une
personne ; le départ d'une personne ne coupe pas l'accès de l'espace à son dépôt. À la
création, la personne qui a `spaces:create` choisit une de ses connexions (copiée dans
l'espace, l'originale reste telle quelle) ou saisit un jeton ; elle administre ensuite
l'espace, donc cette connexion. Un jeton ne part qu'à l'hôte de sa connexion (ticket
d1a2c1c4).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.git_probe import ProbeResult
from tests.conftest import db_fetch, db_fetchrow, db_fetchval
from tests.fake_forge import GOOD_TOKEN, READONLY_TOKEN, fake_github_app
from tests.space_fixture import ApiSpace, forge_read, run_passes, seed_bare, set_credential
from tests.test_spaces import (  # noqa: F401 — fixture partagée
    REPO,
    _as,
    _make_connection,
    _ok_probe,
    _own_connection,
    _person,
    admin_client,
)

CREATOR = "createur@example.org"
OBJ = "sources/s/raw/O.schema.yaml"


def _probe_spy(app: FastAPI) -> list[tuple[str, str | None]]:
    """Sonde factice qui retient (adresse du dépôt, jeton) de chaque épreuve."""
    called: list[tuple[str, str | None]] = []

    async def _probe(repo_url: str, *, username: str, token: str | None) -> ProbeResult:
        called.append((repo_url, token))
        return _ok_probe()

    app.state.git_probe = _probe
    return called


def _forge_spy(app: FastAPI) -> list[str]:
    """La fausse forge GitHub, qui retient l'hôte de chaque appel sortant."""
    hosts: list[str] = []
    inner = ASGITransport(app=fake_github_app())

    class _Spy(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            hosts.append(request.url.host)
            return await inner.handle_async_request(request)

    app.state.http_client_factory = lambda: AsyncClient(
        transport=_Spy(), base_url="http://idp.test"
    )
    return hosts


async def _repo_connection(app: FastAPI, space_id: uuid.UUID) -> dict[str, object]:
    """La connexion du dépôt de l'espace, avec son secret et la valeur de celui-ci."""
    row = await db_fetchrow(
        app,
        "SELECT c.*, s.space_id AS secret_space, s.owner_id AS secret_owner, "
        "s.shared AS secret_shared, s.value_encrypted FROM git_spaces g "
        "JOIN connections c ON c.id = g.connection_id "
        "JOIN secrets s ON s.slug = c.secret_slug WHERE g.id = $1",
        space_id,
    )
    assert row is not None
    found = dict(row)
    found["token"] = app.state.crypto.decrypt(bytes(row["value_encrypted"])).reveal()
    return found


async def _access_audit(app: FastAPI) -> object:
    return await db_fetchval(
        app,
        "SELECT detail->>'access' FROM audit_log WHERE object_type = 'space' "
        "AND action = 'created'",
    )


# --- Critère 1 : créer avec une connexion personnelle, ou avec un jeton saisi -------------


async def test_creation_avec_une_connexion_personnelle_la_copie_dans_l_espace(
    admin_client: AsyncClient,  # noqa: F811
    app: FastAPI,
) -> None:
    model = await _make_connection(admin_client)
    creator_id = await _person(app, CREATOR, ["spaces:read", "spaces:create"])
    personal = uuid.UUID(await _own_connection(app, model, creator_id))
    before = await db_fetchrow(app, "SELECT * FROM connections WHERE id = $1", personal)
    vault_query = "SELECT * FROM secrets WHERE space_id IS NULL ORDER BY slug"
    vault_before = [dict(r) for r in await db_fetch(app, vault_query)]
    probes = _probe_spy(app)
    async with _as(app, CREATOR) as creator:
        created = await creator.post(
            "/api/spaces",
            json={"name": "modele", "connection_id": str(personal), "repo_url": REPO},
        )
        assert created.status_code == 201, created.text
        space_id = uuid.UUID(created.json()["id"])
        listed = (await creator.get(f"/api/spaces/{space_id}/connections")).json()

    repo = await _repo_connection(app, space_id)
    assert repo["id"] != personal
    assert (repo["space_id"], repo["owner_id"]) == (space_id, None)
    assert (repo["secret_space"], repo["secret_owner"], repo["secret_shared"]) == (
        space_id,
        None,
        False,
    )
    assert before is not None
    assert (repo["forge"], repo["url"], repo["identity"], repo["token"]) == (
        before["forge"],
        before["url"],
        before["identity"],
        GOOD_TOKEN,
    )
    # La connexion personnelle et le coffre restent tels quels.
    after = await db_fetchrow(app, "SELECT * FROM connections WHERE id = $1", personal)
    assert after is not None and dict(after) == dict(before)
    assert [dict(r) for r in await db_fetch(app, vault_query)] == vault_before
    # Le créateur administre l'espace : il voit la connexion du dépôt et la gère.
    assert listed["can_manage"] is True
    assert [(c["id"], c["is_repo"]) for c in listed["forges"]] == [(str(repo["id"]), True)]
    assert created.json()["connection_label"] == before["label"]
    assert probes == [(REPO, GOOD_TOKEN)]
    assert await _access_audit(app) == "copy"


async def test_creation_avec_un_jeton_saisi(
    admin_client: AsyncClient,  # noqa: F811
    app: FastAPI,
) -> None:
    """Le jeton saisi est vérifié à l'adresse de la connexion seule, puis rangé comme
    secret de l'espace : ni connexion personnelle, ni secret du coffre."""
    await _person(app, CREATOR, ["spaces:read", "spaces:create"])
    hosts = _forge_spy(app)
    probes = _probe_spy(app)
    body = {
        "name": "modele",
        "forge": "github",
        "url": "https://github.com/",
        "token": GOOD_TOKEN,
        "repo_url": REPO,
    }
    async with _as(app, CREATOR) as creator:
        twice = await creator.post("/api/spaces", json={**body, "connection_id": str(uuid.uuid4())})
        assert twice.status_code == 400, twice.text
        assert twice.json()["error_args"]["fields"] == ["space_access_twice"]
        missing = await creator.post("/api/spaces", json={**body, "token": " "})
        assert missing.json()["error_args"]["fields"] == ["token_required"]
        refused = await creator.post("/api/spaces", json={**body, "token": "jeton-refuse"})
        assert refused.status_code == 400, refused.text
        assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0
        assert probes == []  # le jeton refusé par la forge n'est pas éprouvé sur le dépôt
        hosts.clear()
        created = await creator.post("/api/spaces", json=body)
    assert created.status_code == 201, created.text
    assert hosts == ["api.github.com"]
    assert probes == [(REPO, GOOD_TOKEN)]
    space_id = uuid.UUID(created.json()["id"])
    repo = await _repo_connection(app, space_id)
    assert (repo["space_id"], repo["owner_id"], repo["secret_space"]) == (space_id, None, space_id)
    assert (repo["forge"], repo["url"], repo["identity"], repo["label"]) == (
        "github",
        "https://github.com",
        "octocat",
        "modele",
    )
    assert repo["token"] == GOOD_TOKEN
    assert GOOD_TOKEN not in created.text
    assert await db_fetchval(app, "SELECT count(*) FROM connections WHERE space_id IS NULL") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 0
    assert await _access_audit(app) == "token"


# --- Critère 5 : un dépôt sur un autre hôte que la connexion -----------------------------


async def test_jeton_saisi_pour_un_depot_d_un_autre_hote_refuse_sans_appel(
    admin_client: AsyncClient,  # noqa: F811
    app: FastAPI,
) -> None:
    """Ticket d1a2c1c4, sans régression : le refus est nommé et rien ne part, ni la
    vérification du jeton à la forge, ni l'épreuve du dépôt."""
    await _person(app, CREATOR, ["spaces:read", "spaces:create"])
    hosts = _forge_spy(app)
    probes = _probe_spy(app)
    async with _as(app, CREATOR) as creator:
        for repo_url in (
            "https://hote-de-bob.example/x.git",
            "https://github.com.example.net/a/b",
            "https://www.github.com/org/depot",
        ):
            refused = await creator.post(
                "/api/spaces",
                json={"name": "modele", "forge": "github", "url": "https://github.com",
                      "token": GOOD_TOKEN, "repo_url": repo_url},
            )  # fmt: skip
            assert refused.status_code == 400, refused.text
            assert refused.json()["error_args"] == {
                "fields": ["repo_url_outside_connection"],
                "connection_url": "https://github.com",
            }
    assert (hosts, probes) == ([], [])
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 0


# --- Critère 2 : le départ du créateur ne coupe pas l'accès au dépôt ---------------------


async def test_le_depart_du_createur_ne_coupe_pas_le_depot(
    admin_client: AsyncClient,  # noqa: F811
    app: FastAPI,
    tmp_path: Path,
) -> None:
    model = await _make_connection(admin_client)
    creator_id = await _person(app, CREATOR, ["spaces:read", "spaces:create"])
    personal = await _own_connection(app, model, creator_id)
    _probe_spy(app)
    async with _as(app, CREATOR) as creator:
        created = await creator.post(
            "/api/spaces", json={"name": "modele", "connection_id": personal, "repo_url": REPO}
        )
    assert created.status_code == 201, created.text
    space_id = created.json()["id"]
    # Le dépôt simulé : un dépôt nu local, à la place de celui de la forge.
    (tmp_path / "git").mkdir()
    url = seed_bare(tmp_path / "git")
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE git_spaces SET repo_url = $1", url)
        # Le créateur quitte la société : son compte et ses connexions sont supprimés.
        await conn.execute("DELETE FROM connections WHERE owner_id = $1", creator_id)
        await conn.execute("DELETE FROM users WHERE id = $1", creator_id)
    assert await db_fetchval(
        app, "SELECT count(*) FROM connections WHERE space_id = $1", uuid.UUID(space_id)
    )

    member_id = await _person(
        app,
        "membre@example.org",
        ["spaces:read", "spaces:branch", "spaces:publish", "spaces:pr_merge"],
    )
    async with _as(app, "membre@example.org") as member:
        base = await member.post(
            f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
        )
        assert base.status_code == 201, base.text
        space = ApiSpace(member, space_id, base.json()["id"], url, tmp_path, app)
        workdir = DraftWorkdir(
            app.state.workdir_manager,
            app.state.draft_views,
            app.state.pool,
            member_id,
            uuid.UUID(space.branch_id),
        )

        def write(root: Path) -> None:
            (root / OBJ).parent.mkdir(parents=True, exist_ok=True)
            (root / OBJ).write_text(json.dumps({"a": 1}))

        await workdir.commit_to_branch(
            uuid.UUID(space_id), "work/principale", url, "x", None, "a", "a", "écrit", write
        )
        await set_credential(app, space, email="membre@example.org")
        await member.post(f"{space.base}/draft/validation/passes")
        await run_passes(app)
        published = await member.post(
            f"{space.base}/draft/publish", json={"comment": "Après le départ"}
        )
    assert published.status_code == 200, published.text
    assert load_schema(forge_read(space, OBJ) or "{}") == {"a": 1}


# --- Critère 3 : changer le jeton du dépôt, réservé aux administrateurs de l'espace -------


async def test_l_administrateur_de_l_espace_change_le_jeton_du_depot(
    admin_client: AsyncClient,  # noqa: F811
    app: FastAPI,
) -> None:
    model = await _make_connection(admin_client)
    _probe_spy(app)
    created = await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": model, "repo_url": REPO}
    )
    assert created.status_code == 201, created.text
    space_id = uuid.UUID(created.json()["id"])
    repo_id = (await _repo_connection(app, space_id))["id"]
    gil_id = await _person(app, "gil@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "VALUES ($1, $2, 'spaces:admin')",
            space_id,
            gil_id,
        )
    await _person(app, "dan@example.org", ["spaces:read", "sources:read", "sources:declare"])
    url = f"/api/spaces/{space_id}/connections/forges/{repo_id}"
    change = {"label": "GitHub", "url": "https://github.com", "secret": READONLY_TOKEN}

    async with _as(app, "dan@example.org") as dan:
        seen = await dan.get(f"/api/spaces/{space_id}/connections")
        assert seen.status_code == 200, seen.text
        assert seen.json()["can_manage"] is False
        for attempt in (dan.put(url, json=change), dan.delete(url)):
            refused = await attempt
            assert refused.status_code == 403, refused.text
            assert GOOD_TOKEN not in refused.text
        assert GOOD_TOKEN not in seen.text
    assert (await _repo_connection(app, space_id))["token"] == GOOD_TOKEN

    async with _as(app, "gil@example.org") as gil:
        changed = await gil.put(url, json=change)
        assert changed.status_code == 200, changed.text
        assert READONLY_TOKEN not in changed.text
        assert (changed.json()["is_repo"], changed.json()["identity"]) == (True, "lecteur")
        kept = await gil.delete(url)
        assert (kept.status_code, kept.json()["error"]) == (409, "connection_in_use")
    repo = await _repo_connection(app, space_id)
    assert (repo["token"], repo["identity"]) == (READONLY_TOKEN, "lecteur")
