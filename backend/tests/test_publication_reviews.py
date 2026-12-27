"""La file des publications en attente et le traitement de la première (epic
« Publication par branche personnelle et pull requests », ticket 64a91c1c) : file dans
l'ordre d'arrivée, seule la première se traite ; le relecteur la charge dans sa vue
(base + branche), corrige sur la branche, accepte (fusion par la forge) ou refuse ; un
seul relecteur à la fois."""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.drafts import reviews, settle
from ossie_studio.drafts.store import DraftObject
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.workdir import WorkdirError
from tests import fake_forge
from tests.conftest import create_plain_user, db_fetch, login, wire_fake_idp
from tests.space_fixture import (
    ApiSpace,
    draft_write,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)
from tests.test_draft_publish import STUCK_SECONDS, only_free

# Des assets : raw n'est plus dans le brouillon ni dans l'index (ticket 1e5b3664).
OBJ = "sources/s/assets/O.schema.yaml"
OTHER = "sources/s/assets/P.schema.yaml"
BASE = "work/principale"
AUTHOR = "auteur@x.org"
PASSWORD = "motdepasse-solide"


@dataclass
class Person:
    client: AsyncClient
    user_id: uuid.UUID
    email: str


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


async def _profile(app: FastAPI, email: str, *caps: str) -> None:
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"p-{uuid.uuid4().hex[:6]}",
            ["spaces:read", "spaces:publish", *caps],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE email = $2", profile, email)


async def _reviewer_caps(app: FastAPI, *caps: str) -> None:
    """Les droits de l'administrateur des tests, qui relit."""
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"p-{uuid.uuid4().hex[:6]}",
            ["spaces:read", "spaces:publish", *caps],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE is_bootstrap", profile)


async def _person(app: FastAPI, sp: ApiSpace, email: str, *caps: str) -> AsyncIterator[Person]:
    await create_plain_user(app, email, PASSWORD)
    await _profile(app, email, *caps)
    await set_credential(app, sp, email=email)
    user_id = (await db_fetch(app, "SELECT id FROM users WHERE email = $1", email))[0]["id"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        await login(c, email, PASSWORD)
        yield Person(c, user_id, email)


@pytest.fixture
async def author(app: FastAPI, sp: ApiSpace) -> AsyncIterator[Person]:
    async for person in _person(app, sp, AUTHOR):
        yield person


async def _write(app: FastAPI, sp: ApiSpace, user_id: uuid.UUID, rel: str, value: object) -> None:
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        user_id,
        uuid.UUID(sp.branch_id),
    )

    def write(root: Path) -> None:
        target = root / rel
        if value is None:
            target.unlink()
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value))

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), BASE, sp.url, "x", None, "a", "a", "écrit", write
    )


async def _publish(app: FastAPI, sp: ApiSpace, person: Person, comment: str) -> dict[str, Any]:
    await person.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    response = await person.client.post(f"{sp.base}/draft/publish", json={"comment": comment})
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _queue(app: FastAPI, sp: ApiSpace, client: AsyncClient) -> dict[str, Any]:
    await run_passes(app)
    response = await client.get(f"{sp.base}/draft/publications")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _draft(app: FastAPI, user_id: uuid.UUID) -> dict[str, Any]:
    rows = await db_fetch(
        app,
        "SELECT o.path, o.content FROM draft_objects o JOIN drafts d ON d.id = o.draft_id "
        "WHERE d.user_id = $1",
        user_id,
    )
    return {
        r["path"]: load_schema(bytes(r["content"]).decode()) if r["content"] else None for r in rows
    }


async def _admin_id(app: FastAPI) -> uuid.UUID:
    rows = await db_fetch(app, "SELECT id FROM users WHERE is_bootstrap")
    user_id: uuid.UUID = rows[0]["id"]
    return user_id


def _git(sp: ApiSpace, *args: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", sp.url.removeprefix("file://"), *args],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()


def _personal(sp: ApiSpace) -> list[str]:
    out = _git(sp, "for-each-ref", "--format=%(refname:short)", "refs/heads/ossie/")
    return [line for line in out.splitlines() if line]


async def _pending_rows(app: FastAPI, sp: ApiSpace, *emails: str) -> None:
    """Des publications « prêtes » d'autres personnes, arrivées après."""
    for email in emails:
        await create_plain_user(app, email, PASSWORD)
        async with app.state.pool.acquire() as conn:
            user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
            await conn.execute(
                "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
                "target_ref, outcome, status, comment, created_at) VALUES ($1, $2, $3, $4, $5, "
                "'ready', 'pending', $6, now() + interval '1 minute')",
                uuid.UUID(sp.space_id),
                uuid.UUID(sp.branch_id),
                user_id,
                f"ossie/{email}/x",
                BASE,
                f"Publication de {email}",
            )


# --- Critères d'acceptation ---------------------------------------------------------------


async def test_la_file_dans_l_ordre_seule_la_premiere_se_traite(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 1 : trois publications dans l'ordre d'arrivée, seule la première est
    traitable. Critère 2 : sans le droit de fusion, ou sans avoir mis ses modifications
    de côté, on voit la file sans pouvoir traiter."""
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    await _publish(app, sp, author, "Première")
    await _pending_rows(app, sp, "b@x.org", "c@x.org")
    await _reviewer_caps(app)
    queue = await _queue(app, sp, client)
    assert queue["base"] == BASE
    assert [i["comment"] for i in queue["items"]] == [
        "Première",
        "Publication de b@x.org",
        "Publication de c@x.org",
    ]
    assert [i["position"] for i in queue["items"]] == [1, 2, 3]
    first = queue["items"][0]
    assert first["author"] == AUTHOR and first["files"] == 1 and first["outcome"] == "ready"
    assert not any(i["processable"] for i in queue["items"])
    assert queue["review_blocked"] == ["no_merge_right"]
    refused = await client.post(f"{sp.base}/draft/publications/{first['id']}/review")
    assert refused.status_code == 409
    assert refused.json()["error_args"]["reasons"] == ["no_merge_right"]
    # Avec le droit, mais un brouillon à mettre de côté d'abord.
    await _reviewer_caps(app, "spaces:pr_merge")
    await draft_write(app, sp, OTHER, {"b": 1})
    queue = await _queue(app, sp, client)
    assert queue["review_blocked"] == ["draft_not_empty"]
    assert (await client.post(f"{sp.base}/draft/shelve")).status_code == 200
    queue = await _queue(app, sp, client)
    assert queue["review_blocked"] == []
    assert [i["processable"] for i in queue["items"]] == [True, False, False]
    second = await client.post(f"{sp.base}/draft/publications/{queue['items'][1]['id']}/review")
    assert second.status_code == 409 and second.json()["error"] == "review_not_first"


async def test_brouillon_vide_laisse_en_base_ne_bloque_pas_la_file(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, forge: Any
) -> None:
    """Ticket a89957b6, critère 5 : un brouillon sans objet laissé en base (par une
    fusion d'avant la correction) ne demande pas de « mettre de côté » ce qui n'existe
    pas ; la page de publication le dit vide."""
    await _pending_rows(app, sp, "b@x.org")
    await _reviewer_caps(app, "spaces:pr_merge")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
            "VALUES ($1, $2, $3, 'h')",
            await _admin_id(app),
            uuid.UUID(sp.space_id),
            uuid.UUID(sp.branch_id),
        )
    queue = await _queue(app, sp, client)
    assert queue["review_blocked"] == []
    ready = (await client.get(f"{sp.base}/draft/readiness")).json()
    assert "empty_draft" in ready["reasons"]


async def test_traiter_corriger_puis_accepter(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 3 : traiter charge la branche, montre les fichiers, leurs différences et
    la règle d'or. Critère 4 : une correction est commitée sur la branche sous
    l'identité du relecteur. Critère 5 : accepter fusionne par la forge, la publication
    sort de la file. Critère 9 : aucun espace de travail ne reste ouvert."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    await _write(app, sp, author.user_id, OTHER, {"b": 1})
    published = await _publish(app, sp, author, "Ajoute O et P")
    assert published["outcome"] == "pr"
    await _reviewer_caps(app, "spaces:pr_merge")
    await set_credential(app, sp)
    admin = await _admin_id(app)
    pub_id = published["publication"]["id"]
    started = await client.post(f"{sp.base}/draft/publications/{pub_id}/review")
    assert started.status_code == 200, started.text
    assert app.state.worktrees.open_paths() == []
    # La vue du relecteur est « base + branche ».
    assert await _draft(app, admin) == {OBJ: {"a": 1}, OTHER: {"b": 1}}
    review = (await _queue(app, sp, client))["review"]
    assert review["publication"]["id"] == pub_id
    assert [(f["path"], f["state"]) for f in review["files"]] == [
        (OBJ, "created"),
        (OTHER, "created"),
    ]
    assert review["files"][0]["document_type"] == "schema_asset"
    assert review["corrections"] == 0 and review["golden"]["ok"] is True
    diff = await client.get(f"{sp.base}/draft/publications/review/diff", params={"path": OBJ})
    assert diff.json() == {"path": OBJ, "base": None, "mine": json.dumps({"a": 1})}
    # Le relecteur corrige dans son éditeur (sa vue), puis enregistre sur la branche.
    await draft_write(app, sp, OBJ, {"a": 2})
    review = (await _queue(app, sp, client))["review"]
    assert review["corrections"] == 1
    assert [f["path"] for f in review["files"] if f["corrected"]] == [OBJ]
    committed = await client.post(f"{sp.base}/draft/publications/review/commit")
    assert committed.status_code == 200, committed.text
    assert committed.json() == {"corrected": 1}
    branch = published["branch"]
    assert load_schema(forge_read(sp, OBJ, ref=branch) or "{}") == {"a": 2}
    assert _git(sp, "log", "-1", "--format=%ae", branch) == "gael@example.org"
    assert (await _queue(app, sp, client))["review"]["corrections"] == 0
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["publication"]["status"] == "merged"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 2}
    assert load_schema(forge_read(sp, OTHER) or "{}") == {"b": 1}
    assert _personal(sp) == []
    queue = await _queue(app, sp, client)
    assert queue["items"] == [] and queue["review"] is None
    # Le relecteur retrouve un brouillon vide ; ce que l'auteur avait publié est dans la
    # base (corrigé) et sort de son brouillon.
    assert await _draft(app, admin) == {}
    assert await _draft(app, author.user_id) == {}
    assert app.state.worktrees.open_paths() == []


async def test_refuser_rend_le_contenu_a_l_auteur(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 6 : refuser ferme la PR et rend le contenu au brouillon de l'auteur."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "À refuser")
    await _write(app, sp, author.user_id, OBJ, None)  # retiré de son brouillon depuis
    await _reviewer_caps(app, "spaces:pr_merge")
    await set_credential(app, sp)
    pub_id = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    refused = await client.post(
        f"{sp.base}/draft/publications/review/refuse", json={"comment": "Pas maintenant"}
    )
    assert refused.status_code == 200, refused.text
    assert refused.json()["publication"]["status"] == "closed"
    [pulls] = forge.state.pulls.values()
    assert [p["state"] for p in pulls] == ["closed"]
    assert _personal(sp) == []
    assert await _draft(app, author.user_id) == {OBJ: {"a": 1}}
    assert await _draft(app, await _admin_id(app)) == {}
    assert forge_read(sp, OBJ) is None


async def test_une_branche_prete_s_ouvre_en_pr_puis_se_fusionne(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 7 : une branche « prête pour la fusion » se traite comme une PR : le
    relecteur l'ouvre en PR puis la fusionne. La règle d'or est vérifiée avant."""
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Prête")
    assert published["outcome"] == "ready"
    await _reviewer_caps(app, "spaces:pr_merge")
    await set_credential(app, sp)
    pub_id = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    # Une erreur arrive sur la base : la vue « base + branche » ne passe plus.
    forge_edit(sp, {"sources/vieux/manifest.yaml": "slug: [cassé"})
    await client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    blocked = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert blocked.status_code == 409 and blocked.json()["error"] == "review_not_ready"
    assert "validation_errors" in blocked.json()["error_args"]["reasons"]
    forge_edit(sp, {"sources/vieux/manifest.yaml": None})
    await client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    publication = accepted.json()["publication"]
    assert publication["outcome"] == "pr" and publication["status"] == "merged"
    [pulls] = forge.state.pulls.values()
    assert pulls[0]["merged"] is True and pulls[0]["head"] == published["branch"]
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}


async def test_deux_relecteurs_jamais_en_meme_temps(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 8 : un second relecteur voit « en cours de traitement par … » et ne peut
    pas traiter ; le bail expiré, il reprend, et le brouillon du premier est vidé."""
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Une")
    await _reviewer_caps(app, "spaces:pr_merge")
    pub_id = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    admin = await _admin_id(app)
    async for other in _person(app, sp, "relecteur@x.org", "spaces:pr_merge"):
        queue = await _queue(app, sp, other.client)
        assert queue["items"][0]["reviewer"] == "gael@example.org"
        assert queue["items"][0]["processable"] is False
        assert queue["review_blocked"] == ["review_in_progress"]
        refused = await other.client.post(f"{sp.base}/draft/publications/{pub_id}/review")
        assert refused.status_code == 409 and refused.json()["error"] == "review_in_progress"
        assert refused.json()["error_args"]["reviewer"] == "gael@example.org"
        # Le premier relecteur est parti : son bail expire.
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "UPDATE publication_reviews SET heartbeat_at = now() - interval '1 hour'"
            )
        taken = await other.client.post(f"{sp.base}/draft/publications/{pub_id}/review")
        assert taken.status_code == 200, taken.text
        assert await _draft(app, admin) == {}
        assert await _draft(app, other.user_id) == {OBJ: {"a": 1}}
        lost = await client.post(f"{sp.base}/draft/publications/review/heartbeat")
        assert lost.status_code == 404 and lost.json()["error"] == "review_not_found"
        # « Arrêter le traitement » : le verrou se relâche, le brouillon se vide.
        released = await other.client.post(f"{sp.base}/draft/publications/review/release")
        assert released.status_code == 200
        assert await _draft(app, other.user_id) == {}
        assert (await _queue(app, sp, other.client))["items"][0]["reviewer"] is None


async def _leave_for_the_editor(app: FastAPI) -> None:
    """Le relecteur a quitté la page Publier par « Éditer » : la page ne bat plus, et son
    dernier battement date de plus que le bail."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE publication_reviews SET heartbeat_at = now() - interval '1 hour'"
        )


async def _lease_expired(app: FastAPI) -> bool:
    rows = await db_fetch(
        app, "SELECT heartbeat_at < now() - interval '10 minutes' AS old FROM publication_reviews"
    )
    return all(r["old"] for r in rows) and bool(rows)


async def _start_review(app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person) -> str:
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Une")
    await _reviewer_caps(app, "spaces:pr_merge")
    pub_id: str = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    return pub_id


async def test_corriger_dans_l_editeur_garde_le_traitement(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Ticket 0e6d9c61, critère 1 : le relecteur corrige dans l'éditeur, hors de la page
    Publier, plus longtemps que le bail ; chaque enregistrement dans son brouillon le
    renouvelle. Un second relecteur ne peut pas reprendre, le brouillon est intact."""
    pub_id = await _start_review(app, sp, client, author)
    admin = await _admin_id(app)
    await _leave_for_the_editor(app)
    await _write(app, sp, admin, OBJ, {"a": 2})
    async for other in _person(app, sp, "relecteur@x.org", "spaces:pr_merge"):
        refused = await other.client.post(f"{sp.base}/draft/publications/{pub_id}/review")
        assert refused.status_code == 409 and refused.json()["error"] == "review_in_progress"
        assert refused.json()["error_args"]["reviewer"] == "gael@example.org"
    assert await _draft(app, admin) == {OBJ: {"a": 2}}


async def test_remplacer_les_objets_du_brouillon_garde_le_traitement(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Ticket 0e6d9c61, critère 1 par l'autre chemin d'écriture du brouillon
    (`replace_objects` : restauration d'une archive, par exemple, permise pendant un
    traitement) : le bail est renouvelé de même."""
    pub_id = await _start_review(app, sp, client, author)
    admin = await _admin_id(app)
    await _leave_for_the_editor(app)
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        admin,
        uuid.UUID(sp.branch_id),
    )

    async def plan(_ctx: Any, before: Any, _tx: Any) -> tuple[None, list[DraftObject]]:
        added = DraftObject(OTHER, None, json.dumps({"c": 3}).encode())
        return None, [*before.objects, added]

    await workdir.replace_objects(uuid.UUID(sp.space_id), BASE, sp.url, "x", None, plan)
    assert not await _lease_expired(app)
    async for other in _person(app, sp, "relecteur@x.org", "spaces:pr_merge"):
        refused = await other.client.post(f"{sp.base}/draft/publications/{pub_id}/review")
        assert refused.status_code == 409 and refused.json()["error"] == "review_in_progress"
    assert await _draft(app, admin) == {OBJ: {"a": 1}, OTHER: {"c": 3}}


async def test_ecrire_ailleurs_ne_garde_pas_le_traitement(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Ticket 0e6d9c61, critères 2 et 4 : les écritures du relecteur sur une autre
    branche, et celles d'une autre personne sur la branche du traitement, ne renouvellent
    pas son bail ; sans activité de sa part, un second relecteur reprend."""
    # Créée avant « Traiter » : le profil de relecteur posé ensuite n'en a plus le droit.
    other_branch = await client.post(
        f"/api/spaces/{sp.space_id}/branches/child", json={"new_ref": "work/autre"}
    )
    assert other_branch.status_code == 201, other_branch.text
    assert other_branch.json()["id"] != sp.branch_id
    pub_id = await _start_review(app, sp, client, author)
    admin = await _admin_id(app)
    await _leave_for_the_editor(app)
    elsewhere = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        admin,
        uuid.UUID(other_branch.json()["id"]),
    )

    def write(root: Path) -> None:
        (root / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (root / OTHER).write_text(json.dumps({"b": 1}))

    await elsewhere.commit_to_branch(
        uuid.UUID(sp.space_id), "work/autre", sp.url, "x", None, "a", "a", "écrit", write
    )
    assert await _lease_expired(app)
    await _write(app, sp, author.user_id, OTHER, {"b": 2})
    assert await _lease_expired(app)
    async for other in _person(app, sp, "relecteur@x.org", "spaces:pr_merge"):
        taken = await other.client.post(f"{sp.base}/draft/publications/{pub_id}/review")
        assert taken.status_code == 200, taken.text


async def test_traiter_et_corriger_avec_une_seule_connexion_libre(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Ticket 91befa23 : « Traiter » et « Enregistrer les corrections » ouvrent un espace
    de travail temporaire ; son verrou se prend sur la connexion de la requête, pas sur
    une seconde. Avec une seule connexion libre, les deux aboutissent."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "À traiter")
    await _reviewer_caps(app, "spaces:pr_merge")
    await set_credential(app, sp)
    pub_id = published["publication"]["id"]
    async with only_free(app, 1):
        started = await asyncio.wait_for(
            client.post(f"{sp.base}/draft/publications/{pub_id}/review"), timeout=STUCK_SECONDS
        )
    assert started.status_code == 200, started.text
    assert await _draft(app, await _admin_id(app)) == {OBJ: {"a": 1}}
    await draft_write(app, sp, OBJ, {"a": 2})
    async with only_free(app, 1):
        committed = await asyncio.wait_for(
            client.post(f"{sp.base}/draft/publications/review/commit"), timeout=STUCK_SECONDS
        )
    assert committed.status_code == 200, committed.text
    assert load_schema(forge_read(sp, OBJ, ref=published["branch"]) or "{}") == {"a": 2}
    assert app.state.worktrees.open_paths() == []


# --- Ticket f9816660 : les refus de la copie de travail sous leur code ---------------------


def _refusing(code: str) -> Any:
    """Un `TempWorkspaces.open` qui refuse d'ouvrir avec `code`."""

    @asynccontextmanager
    async def refuse(*_args: object, **_kwargs: object) -> AsyncIterator[None]:
        raise WorkdirError(code)
        yield  # pragma: no cover

    return refuse


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("worktree_quota_open", 503),
        ("worktree_busy", 409),
        ("repo_access_lost", 503),
        ("quota-reel", 503),
    ],
)
async def test_traiter_refus_de_la_copie_code_nomme_et_bail_relache(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
    code: str,
    status: int,
) -> None:
    """Ticket f9816660, critère 1 : « Traiter » refusé par l'espace de travail temporaire
    (quota, base occupée, forge injoignable) rend le code et son statut, pas 500 ; le
    bail n'est pas gardé, la publication reste traitable."""
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Une")
    await _reviewer_caps(app, "spaces:pr_merge")
    if code == "quota-reel":
        monkeypatch.setattr(app.state.worktrees, "_max_open", 0)
        code = "worktree_quota_open"
    else:
        monkeypatch.setattr(app.state.worktrees, "open", _refusing(code))
    pub_id = published["publication"]["id"]
    refused = await client.post(f"{sp.base}/draft/publications/{pub_id}/review")
    assert refused.status_code == status, refused.text
    assert refused.json()["error"] == code
    monkeypatch.undo()
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    queue = await _queue(app, sp, client)
    assert queue["review"] is None
    assert queue["items"][0]["reviewer"] is None and queue["items"][0]["processable"] is True


@pytest.mark.parametrize(
    ("route", "replaced"),
    # « Accepter » : la panne après la fusion n'est plus une erreur (ticket d0fb2bec, test
    # ci-dessous) ; seules les pannes avant toute fusion gardent leur code.
    [("release", "end_review"), ("refuse", "settle_returned")],
)
async def test_traitement_refus_de_la_copie_rend_son_code(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    replaced: str,
) -> None:
    """Ticket f9816660, critère 2 : « Arrêter le traitement », « Refuser » : la copie de la
    branche ne se réaligne pas → le code, jamais 500."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _start_review(app, sp, client, author)
    await set_credential(app, sp)

    async def unreachable(*_args: object, **_kwargs: object) -> bool:
        raise WorkdirError("repo_access_lost")

    await _queue(app, sp, client)  # passes de validation : « Accepter » les exige
    monkeypatch.setattr(reviews, replaced, unreachable)
    body = {"comment": ""} if route == "refuse" else None
    response = await client.post(f"{sp.base}/draft/publications/review/{route}", json=body)
    assert response.status_code == 503, response.text
    assert response.json()["error"] == "repo_access_lost"


@pytest.mark.parametrize("code", ["repo_access_lost", "worktree_busy"])
async def test_accepter_fusion_faite_mais_copie_en_panne_dit_la_fusion_faite(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
    code: str,
) -> None:
    """Ticket d0fb2bec (décision de Gael, 27/12/2026 : « dire réussi ») : la forge a fusionné,
    puis la copie ne se réaligne pas pour sortir le publié du brouillon. La réponse dit la
    fusion faite, comme « Publier » ; un second clic reconnaît la PR fusionnée sans
    erreur ni nouvelle PR ; la relecture suivante de la forge règle la publication."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _start_review(app, sp, client, author)
    await set_credential(app, sp)

    async def unreachable(*_args: object, **_kwargs: object) -> bool:
        raise WorkdirError(code)

    await _queue(app, sp, client)  # passes de validation : « Accepter » les exige
    accept = f"{sp.base}/draft/publications/review/accept"
    with monkeypatch.context() as patch:
        patch.setattr(settle, "settle_merged", unreachable)
        accepted = await client.post(accept)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["publication"]["status"] == "pending"
        assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
        again = await client.post(accept)
        assert again.status_code == 200, again.text
        assert again.json()["publication"]["status"] == "pending"
    assert sum(len(pulls) for pulls in forge.state.pulls.values()) == 1
    assert _personal(sp) == []
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    queue = await _queue(app, sp, client)
    assert queue["items"] == [] and queue["review"] is None
    assert await _draft(app, author.user_id) == {}


async def test_file_et_etat_s_affichent_quand_le_reglement_d_une_pr_echoue(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket f9816660, critère 3 : la PR a été fusionnée sur la forge, mais la copie ne se
    réaligne pas pour régler la publication. La file et l'état de publication
    s'affichent ; la publication reste en attente et sera réglée plus tard."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Fusionnée ailleurs")
    [pulls] = forge.state.pulls.values()
    pulls[0]["state"], pulls[0]["merged"] = "closed", True

    async def unreachable(*_args: object, **_kwargs: object) -> bool:
        raise WorkdirError("repo_access_lost")

    monkeypatch.setattr(settle, "settle_merged", unreachable)
    queue = await _queue(app, sp, client)
    assert [i["id"] for i in queue["items"]] == [published["publication"]["id"]]
    readiness = await client.get(f"{sp.base}/draft/readiness")
    assert readiness.status_code == 200, readiness.text
    monkeypatch.undo()
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    # La copie de nouveau joignable : la relecture suivante règle la publication.
    assert (await _queue(app, sp, client))["items"] == []


# --- Ticket 536f2f3e : « Accepter et fusionner » rejoué ------------------------------------


async def _ready_in_review(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person
) -> dict[str, Any]:
    """Une publication « prête » (l'auteur n'a pas le droit d'ouvrir une PR), prise en
    traitement par le relecteur, qui a le droit de fusion."""
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    published = await _publish(app, sp, author, "Prête")
    assert published["outcome"] == "ready"
    await _reviewer_caps(app, "spaces:pr_merge")
    await set_credential(app, sp)
    pub_id = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    return published


async def _accept_interrupted_before_record(
    client: AsyncClient, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« Accepter » ouvre la PR sur la forge, puis l'enregistrement de son id échoue."""

    async def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("base injoignable")

    with monkeypatch.context() as patch:
        patch.setattr(reviews, "db_set_pull_request", boom)
        with pytest.raises(RuntimeError):
            await client.post(f"{sp.base}/draft/publications/review/accept")


async def test_accepter_rejoue_apres_un_refus_de_fusion_n_ouvre_pas_de_seconde_pr(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 536f2f3e, critère 1 : la forge refuse la fusion au premier essai ; au
    second, la PR enregistrée est reprise, aucune autre n'est ouverte, la publication
    est soldée."""
    published = await _ready_in_review(app, sp, client, author)
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", {BASE})
    refused = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert refused.status_code == 409 and refused.json()["error"] == "forge_merge_refused"
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", set())
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["publication"]["status"] == "merged"
    [pulls] = forge.state.pulls.values()
    assert [(p["head"], p["merged"]) for p in pulls] == [(published["branch"], True)]


async def test_accepter_apres_une_pr_ouverte_non_enregistree_la_reprend(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 536f2f3e : la PR existe sur la forge sans que la publication la connaisse
    (essai interrompu, comme au ticket c0e5d9c0). L'essai suivant la reprend au lieu
    d'échouer sur `forge_refused` à chaque fois."""
    published = await _ready_in_review(app, sp, client, author)
    await _accept_interrupted_before_record(client, sp, monkeypatch)
    [pulls] = forge.state.pulls.values()
    assert [p["state"] for p in pulls] == ["open"]
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    publication = accepted.json()["publication"]
    assert (publication["status"], publication["pr_id"]) == ("merged", "1")
    assert [(p["head"], p["merged"]) for p in pulls] == [(published["branch"], True)]
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}


async def test_accepter_ne_reprend_pas_une_pr_de_fork_de_meme_branche(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 536f2f3e, sécurité : une PR venue d'un fork porte le même nom de branche et
    vise la même base, plus ancienne que la nôtre ; c'est la nôtre qui est fusionnée."""
    await _ready_in_review(app, sp, client, author)
    await _accept_interrupted_before_record(client, sp, monkeypatch)
    [pulls] = forge.state.pulls.values()
    [ours] = pulls
    intruder = {**ours, "number": 7, "title": "intrus", "fork": True}
    pulls.insert(0, intruder)
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["publication"]["pr_id"] == str(ours["number"])
    assert (ours["merged"], intruder["merged"], intruder["state"]) == (True, False, "open")


async def test_accepter_apres_fermeture_de_la_pr_a_la_main_rend_une_erreur_nommee(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 536f2f3e, critère 2 : la PR enregistrée est fermée à la main sur la forge
    entre deux essais ; « Accepter » rend une erreur nommée, pas un 500."""
    await _ready_in_review(app, sp, client, author)
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", {BASE})
    refused = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert refused.status_code == 409
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", set())
    [pulls] = forge.state.pulls.values()
    pulls[0]["state"] = "closed"
    again = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert again.status_code == 409, again.text
    assert again.json()["error"] == "forge_merge_refused"
    assert pulls[0]["merged"] is False and len(pulls) == 1


# --- Ticket 45250f63 : un brouillon de traitement recréé reste celui du traitement --------


async def _refuse(sp: ApiSpace, client: AsyncClient) -> None:
    refused = await client.post(
        f"{sp.base}/draft/publications/review/refuse", json={"comment": "Pas maintenant"}
    )
    assert refused.status_code == 200, refused.text


async def test_brouillon_de_traitement_recree_vide_a_la_fin(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 1 : le brouillon chargé disparaît pendant le traitement (le relecteur ramène
    le fichier au publié), puis une correction le recrée sous un autre identifiant ; à la
    fin du traitement, il est vidé quand même."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await set_credential(app, sp)
    await _start_review(app, sp, client, author)
    admin = await _admin_id(app)
    await _write(app, sp, admin, OBJ, None)  # retour au publié : le brouillon disparaît
    assert await _draft(app, admin) == {}
    await _write(app, sp, admin, OBJ, {"a": 2})  # recréé, autre identifiant
    await _refuse(sp, client)
    assert await _draft(app, admin) == {}
    rows = await db_fetch(app, "SELECT count(*) AS n FROM drafts WHERE user_id = $1", admin)
    assert rows[0]["n"] == 0


async def test_brouillon_de_traitement_disparu_fin_sans_erreur(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 3 : supprimé pendant le traitement et non recréé, la fin du traitement ne
    crée ni ne vide rien, sans erreur."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await set_credential(app, sp)
    await _start_review(app, sp, client, author)
    admin = await _admin_id(app)
    await _write(app, sp, admin, OBJ, None)
    await _refuse(sp, client)
    assert await _draft(app, admin) == {}


async def test_brouillon_d_une_autre_personne_jamais_pris_pour_le_traitement(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Critère 4 (règle du ticket 64a91c1c) : un brouillon qui n'est pas celui du traitement
    (ici celui de l'auteur, recréé pendant le traitement) n'est jamais vidé ni retenu comme
    brouillon de traitement."""
    await _profile(app, AUTHOR, "spaces:pr_open")
    await set_credential(app, sp)
    await _start_review(app, sp, client, author)
    await _write(app, sp, author.user_id, OBJ, None)
    await _write(app, sp, author.user_id, OTHER, {"b": 1})  # brouillon de l'auteur recréé
    rows = await db_fetch(
        app,
        "SELECT r.draft_id = d.id AS taken FROM publication_reviews r, drafts d "
        "WHERE d.user_id = $1",
        author.user_id,
    )
    assert [r["taken"] for r in rows] == [False]
    await _refuse(sp, client)
    assert await _draft(app, author.user_id) == {OBJ: {"a": 1}, OTHER: {"b": 1}}


# --- Ticket 74096333 : « Accepter et fusionner » ne pousse que ce qui a été vérifié --------


async def test_accepter_arrete_si_le_brouillon_change_apres_la_verification(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 1 : une écriture dans le brouillon de traitement juste après la vérification
    de la règle d'or arrête « Accepter et fusionner » (refus nommé `publish_not_ready`,
    raison `draft_changed`) ; rien n'est poussé ni fusionné sur la forge."""
    from ossie_studio.drafts import reviews

    await _profile(app, AUTHOR, "spaces:pr_open")
    await set_credential(app, sp)
    published = await _write_and_publish(app, sp, author)
    await _reviewer_caps(app, "spaces:pr_merge")
    pub_id = published["publication"]["id"]
    assert (await client.post(f"{sp.base}/draft/publications/{pub_id}/review")).status_code == 200
    admin = await _admin_id(app)
    golden = reviews._golden

    async def golden_then_write(*args: Any, **kwargs: Any) -> Any:
        result = await golden(*args, **kwargs)
        await _write(app, sp, admin, OBJ, {"a": 3})  # autre onglet, agent…
        return result

    monkeypatch.setattr(reviews, "_golden", golden_then_write)
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 409, accepted.text
    assert accepted.json()["error"] == "publish_not_ready"
    assert accepted.json()["error_args"]["reasons"] == ["draft_changed"]
    branch = published["branch"]
    assert load_schema(forge_read(sp, OBJ, ref=branch) or "{}") == {"a": 1}
    assert forge_read(sp, OBJ) is None
    assert [p["state"] for pulls in forge.state.pulls.values() for p in pulls] == ["open"]
    assert await _draft(app, admin) == {OBJ: {"a": 3}}


async def _write_and_publish(app: FastAPI, sp: ApiSpace, author: Person) -> dict[str, Any]:
    await _write(app, sp, author.user_id, OBJ, {"a": 1})
    return await _publish(app, sp, author, "Une")
