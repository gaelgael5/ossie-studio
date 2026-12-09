"""Publication du brouillon : un commit, sous l'identité de la personne, avec son
jeton, sous verrou ; refus nommés ; reprise sûre.

Ticket ee6b9813 : le commit va sur la branche personnelle de la personne, puis la PR est
fusionnée par la forge (l'administrateur des tests a le droit de fusion) : le commit
publié est le second parent du commit de fusion de la base."""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import publish as publish_api
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.worktrees import TempWorkspace, TempWorkspaces
from tests.conftest import create_plain_user, db_fetchval
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    draft_write,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)

OBJ = "sources/s/raw/O.schema.yaml"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _readiness(app: FastAPI, sp: ApiSpace) -> list[str]:
    """Comme la page de publication : une passe de validation demandée et faite, puis
    ce qui bloque (ticket 48618517)."""
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    response = await sp.client.get(f"{sp.base}/draft/readiness")
    assert response.status_code == 200, response.text
    reasons: list[str] = response.json()["reasons"]
    return reasons


async def _publish(sp: ApiSpace, comment: str = "Ma modification"):  # type: ignore[no-untyped-def]
    return await sp.client.post(f"{sp.base}/draft/publish", json={"comment": comment})


def _leftovers(app: FastAPI) -> list[Path]:
    worktrees: TempWorkspaces = app.state.worktrees
    return worktrees.open_paths()


def _log(sp: ApiSpace, fmt: str) -> str:
    return subprocess.run(
        [
            "git",
            "--git-dir",
            sp.url.removeprefix("file://"),
            "log",
            "-1",
            f"--format={fmt}",
            "work/principale^2",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


async def test_publication_un_commit_auteur_utilisateur(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE users SET display_name = 'Gaël Admin' WHERE is_bootstrap")
    assert await _readiness(app, sp) == []
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert _log(sp, "%an|%s") == "Gaël Admin|ossie: Ma modification"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 0
    assert not _leftovers(app)  # aucun worktree de publication résiduel


async def test_sans_nom_l_auteur_est_l_email(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    assert (await _publish(sp)).status_code == 200
    assert "@" in _log(sp, "%an")


async def test_brouillon_vide(app: FastAPI, sp: ApiSpace) -> None:
    assert "empty_draft" in await _readiness(app, sp)


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (None, "credential_missing"),
        ("a_saisir", "credential_missing"),
        ("jamais_teste", "credential_not_valid"),
        ("refuse", "credential_not_valid"),
    ],
)
async def test_identifiant_absent_ou_non_valide(
    app: FastAPI, sp: ApiSpace, status: str | None, reason: str
) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    if status is not None:
        await set_credential(app, sp, status)
    assert reason in await _readiness(app, sp)
    refused = await _publish(sp)
    assert refused.status_code == 409
    assert reason in refused.json()["error_args"]["reasons"]


async def test_conflit_bloque_et_brouillon_intact(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {OBJ: json.dumps({"a": 1})})
    await draft_write(app, sp, OBJ, {"a": 2})
    forge_edit(sp, {OBJ: json.dumps({"a": 3})})
    await set_credential(app, sp)
    assert "conflicts" in await _readiness(app, sp)
    refused = await _publish(sp)
    assert refused.status_code == 409
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 1


async def test_fusion_auto_pendant_la_publication(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {OBJ: json.dumps({"a": 1, "b": 1})})
    await draft_write(app, sp, OBJ, {"a": 1, "b": 2})
    forge_edit(sp, {OBJ: json.dumps({"a": 9, "b": 1})})
    await set_credential(app, sp)
    assert "conflicts" not in await _readiness(app, sp)
    assert (await _publish(sp)).status_code == 200
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 9, "b": 2}


async def test_fusion_auto_qui_vide_le_brouillon_publication_refusee_brouillon_vide(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Ticket a89957b6 : la fusion automatique de la publication donne exactement le
    publié ; rien n'est poussé, la réponse dit « brouillon vide » et le brouillon a
    disparu."""
    asset = "sources/s/assets/O.schema.yaml"
    forge_edit(sp, {asset: json.dumps({"a": 1, "b": 1})})
    await draft_write(app, sp, asset, {"a": 1, "b": 2})
    forge_edit(sp, {asset: json.dumps({"a": 1, "b": 2})})
    await set_credential(app, sp)
    before = _branch_head(sp)
    refused = await _publish(sp)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "publish_not_ready"
    assert "empty_draft" in refused.json()["error_args"]["reasons"]
    assert await db_fetchval(app, "SELECT count(*) FROM drafts") == 0
    assert _branch_head(sp) == before


def _branch_head(sp: ApiSpace) -> str:
    return subprocess.run(
        ["git", "--git-dir", sp.url.removeprefix("file://"), "rev-parse", "work/principale"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _refers_to(name: str) -> str:
    """Un asset qui référence l'asset `name` : modifier ce dernier l'impacte (raw n'en
    crée plus, ticket 1e5b3664)."""
    return json.dumps({"properties": {"r": {"$ref": f"{name}.schema.yaml"}}})


async def test_impact_en_attente_bloque(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(
        sp,
        {"sources/s/assets/U.schema.yaml": _refers_to("A"), "sources/s/assets/A.schema.yaml": "{}"},
    )
    await draft_write(app, sp, "sources/s/assets/A.schema.yaml", {"v": 2})
    await set_credential(app, sp)
    assert "impacts_pending" in await _readiness(app, sp)


async def test_regle_d_or_erreur_preexistante_bloque_raw_jamais(app: FastAPI, sp: ApiSpace) -> None:
    """Ticket d7139b17. Critère 2 : un schéma raw cassé ne bloque jamais (ticket 1e5b3664 :
    un raw resté dans le brouillon ne produit plus aucune entrée). Critère 4 : une
    erreur présente dans la version publiée, dans un fichier que la personne n'a pas
    touché, bloque quand même sa publication."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await draft_write(
        app, sp, "sources/s/raw/R.schema.yaml", {"properties": {"x": {"$ref": "Nope.schema.yaml"}}}
    )
    assert "validation_errors" not in await _readiness(app, sp)
    forge_edit(sp, {"sources/vieux/manifest.yaml": "slug: [cassé"})
    assert "validation_errors" in await _readiness(app, sp)


async def test_publication_en_cours(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    async with app.state.pool.acquire() as holder:
        await holder.fetchval(
            "SELECT pg_advisory_lock(hashtextextended($1, 0))", f"publish:{sp.branch_id}"
        )
        assert "publish_in_progress" in await _readiness(app, sp)
        refused = await _publish(sp)
        assert refused.status_code == 409
        assert refused.json()["error"] == "publish_in_progress"
        await holder.execute(
            "SELECT pg_advisory_unlock(hashtextextended($1, 0))", f"publish:{sp.branch_id}"
        )
    assert (await _publish(sp)).status_code == 200


async def test_commentaire_vide_refuse(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    response = await _publish(sp, "  ")
    assert response.status_code == 400
    assert "comment_required" in response.json()["error_args"]["fields"]


async def test_message_contient_les_decisions(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(
        sp,
        {
            "sources/s/assets/U.schema.yaml": _refers_to("A"),
            "sources/s/assets/A.schema.yaml": "{}",
        },
    )
    await draft_write(app, sp, "sources/s/assets/A.schema.yaml", {"v": 2})
    await draft_write(app, sp, "sources/s/assets/Orphelin.schema.yaml", {"t": 1})
    await set_credential(app, sp)
    await sp.client.post(
        f"{sp.base}/draft/impacts/verify", json={"path": "sources/s/assets/U.schema.yaml"}
    )
    # Un avertissement (asset orphelin) ne bloque pas et ne s'accepte plus (d7139b17).
    gone = await sp.client.post(f"{sp.base}/draft/validation/accept", json={})
    assert gone.status_code in (404, 405)
    assert (await _publish(sp, "Avec décisions")).status_code == 200
    body = _log(sp, "%B")
    assert "Impact vérifié : sources/s/assets/U.schema.yaml" in body
    assert "Avertissement accepté" not in body


async def test_push_exterieur_autre_objet_garde_par_la_fusion(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un autre objet poussé sur la base pendant la publication : la branche personnelle
    est poussée, la forge fusionne, les deux arrivent sur la base."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    original = TempWorkspace.moved

    async def moved_then_race(self: TempWorkspace, objects):  # type: ignore[no-untyped-def]
        result = await original(self, objects)
        forge_edit(sp, {"sources/ailleurs.txt": "course"})  # push concurrent sur la base
        return result

    monkeypatch.setattr(TempWorkspace, "moved", moved_then_race)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged"
    assert forge_read(sp, "sources/ailleurs.txt") == "course"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}


async def test_push_exterieur_meme_objet_fusion_refusee_pr_en_file(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le même objet poussé sur la base pendant la publication : la forge refuse la
    fusion (conflit) ; la PR reste ouverte, en file, et le brouillon est figé."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    original = TempWorkspace.moved

    async def moved_then_race(self: TempWorkspace, objects):  # type: ignore[no-untyped-def]
        result = await original(self, objects)
        forge_edit(sp, {OBJ: json.dumps({"autre": True})})
        return result

    monkeypatch.setattr(TempWorkspace, "moved", moved_then_race)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "pr" and body["merge_refused"]
    assert body["pull_request"]["state"] == "open"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 1
    reasons = await _readiness(app, sp)
    assert "publication_pending" in reasons and "publish_in_progress" not in reasons


async def test_base_deja_changee_renvoi_fusion(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le même objet a déjà changé sur la base avant la publication : la vérification
    le voit dans l'espace de travail, rien n'est poussé."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    original = TempWorkspace.moved

    async def always_moved(self: TempWorkspace, objects):  # type: ignore[no-untyped-def]
        await original(self, objects)
        return True

    monkeypatch.setattr(TempWorkspace, "moved", always_moved)
    response = await _publish(sp)
    monkeypatch.undo()
    assert response.status_code == 409
    assert response.json()["error"] == "branch_changed_conflict"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 1
    assert "publish_in_progress" not in await _readiness(app, sp)
    assert not _leftovers(app)


async def test_processus_interrompu_verrou_relache_brouillon_intact(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)

    async def boom(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("processus interrompu")

    monkeypatch.setattr(TempWorkspace, "push", boom)
    with pytest.raises(RuntimeError):
        await _publish(sp)
    monkeypatch.undo()
    assert "publish_in_progress" not in await _readiness(app, sp)
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 1
    assert forge_read(sp, OBJ) is None  # rien de publié à moitié
    assert not _leftovers(app)  # l'espace de travail est fermé
    assert (await _publish(sp)).status_code == 200


async def test_jeton_revoque_entre_test_et_publication(app: FastAPI, sp: ApiSpace) -> None:
    hook = Path(sp.url.removeprefix("file://")) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'Authentication failed for token' >&2\nexit 1\n")
    hook.chmod(0o755)
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    response = await _publish(sp)
    assert response.status_code == 403
    assert response.json()["error"] == "publish_credential_rejected"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 1
    assert "publish_in_progress" not in await _readiness(app, sp)


async def test_sans_droit_de_publier_refuse(app: FastAPI, sp: ApiSpace) -> None:
    from httpx import ASGITransport

    from tests.conftest import create_plain_user, login

    await create_plain_user(app, "lecteur@x.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('Lect', $1) RETURNING id",
            ["spaces:read"],
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'lecteur@x.org'", profile
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur@x.org", "motdepasse-solide")
        reasons = (await other.get(f"{sp.base}/draft/readiness")).json()["reasons"]
        assert "no_publish_right" in reasons
        refused = await other.post(f"{sp.base}/draft/publish", json={"comment": "x"})
        assert refused.status_code == 409
        assert "no_publish_right" in refused.json()["error_args"]["reasons"]


async def test_ecriture_pendant_le_push_reste_au_brouillon(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    original = TempWorkspace.push

    pending: list[asyncio.Task[None]] = []

    async def push_with_concurrent_write(*args, **kwargs):  # type: ignore[no-untyped-def]
        # Une autre requête écrit pendant le push de la branche personnelle : elle reste
        # au brouillon, seul ce qui a été publié tel quel en sort après la fusion.
        pending.append(
            asyncio.create_task(
                draft_write(app, sp, "sources/s/raw/Pendant.schema.yaml", {"pendant": True})
            )
        )
        await asyncio.sleep(0.2)
        return await original(*args, **kwargs)

    monkeypatch.setattr(TempWorkspace, "push", push_with_concurrent_write)
    assert (await _publish(sp)).status_code == 200
    await asyncio.gather(*pending)
    draft = (await sp.client.get(f"{sp.base}/draft")).json()
    assert [o["path"] for o in draft["objects"]] == ["sources/s/raw/Pendant.schema.yaml"]
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}


async def test_commentaire_trop_long_refuse(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    response = await _publish(sp, "x" * 5001)
    assert response.status_code == 400
    assert "comment_too_long" in response.json()["error_args"]["fields"]


async def test_publication_efface_le_commentaire_du_brouillon(app: FastAPI, sp: ApiSpace) -> None:
    """La publication garde son commentaire ; le brouillon suivant repart à vide."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    written = await sp.client.put(
        f"{sp.base}/draft/commit-message", json={"message": "Titre\n\nDétail"}
    )
    assert written.status_code == 200
    response = await _publish(sp, "Titre\n\nDétail")
    assert response.status_code == 200, response.text
    assert response.json()["publication"]["comment"] == "Titre\n\nDétail"
    assert _log(sp, "%s") == "ossie: Titre"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["commit_message"] == ""
    await draft_write(app, sp, OBJ, {"a": 2})
    assert (await sp.client.get(f"{sp.base}/draft")).json()["commit_message"] == ""


# --- Une seule connexion par requête dans la chaîne de publication (ticket 91befa23) -----


@asynccontextmanager
async def only_free(app: FastAPI, free: int) -> AsyncIterator[None]:
    """Ne laisse que `free` connexions libres dans le pool de l'application : les autres
    sont tenues par le test, comme le feraient d'autres requêtes en cours."""
    pool: asyncpg.Pool = app.state.pool
    held = [await pool.acquire() for _ in range(pool.get_max_size() - free)]
    try:
        yield
    finally:
        for conn in held:
            await pool.release(conn)


# Au-delà, la requête est tenue pour bloquée : elle attendait une connexion sans fin.
STUCK_SECONDS = 30


async def test_readiness_ne_prend_que_la_connexion_de_la_requete(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Critère 1 : « une publication est-elle en cours ? » se lit sur la connexion de la
    requête. Avec une seule connexion libre, la page de publication répond ; avant, elle
    en attendait une seconde sans fin (et dix ouvertures simultanées figeaient tout)."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    async with only_free(app, 1):
        response = await asyncio.wait_for(
            sp.client.get(f"{sp.base}/draft/readiness"), timeout=STUCK_SECONDS
        )
    assert response.status_code == 200, response.text
    assert "publish_in_progress" not in response.json()["reasons"]


async def test_deux_publications_simultanees_avec_un_pool_reduit_aboutissent(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Critère 2 : quatre connexions pour deux publications lancées en même temps sur
    deux branches. Chacune prenait une connexion de plus pour son verrou, puis en
    attendait une troisième que personne ne rendait : elles aboutissent toutes les deux."""
    child = await sp.client.post(
        f"/api/spaces/{sp.space_id}/branches/child", json={"new_ref": "work/seconde"}
    )
    assert child.status_code == 201, child.text
    other = ApiSpace(sp.client, sp.space_id, child.json()["id"], sp.url, sp.tmp, app)
    await draft_write(app, sp, OBJ, {"a": 1})
    workdir = await admin_workdir(app, other)

    def write(root: Path) -> None:
        target = root / OBJ
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"b": 2}))

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), "work/seconde", sp.url, "x", None, "a", "a", "écrit", write
    )
    await set_credential(app, sp)
    async with only_free(app, 4):
        first, second = await asyncio.wait_for(
            asyncio.gather(_publish(sp), _publish(other)), timeout=2 * STUCK_SECONDS
        )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert load_schema(forge_read(sp, OBJ, ref="work/seconde") or "{}") == {"b": 2}
    # Les verrous pris sur les connexions des requêtes sont rendus avec elles.
    locks = await db_fetchval(
        app, "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted"
    )
    assert locks == 0


# --- Attendre une passe de validation sans connexion de plus (ticket ef5af30c) -------------


async def test_journal_de_validation_avec_une_seule_connexion_libre(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Ticket ef5af30c : la passe attendue (demande, file, passe, résumé) se fait sur la
    connexion de la requête. Avec une seule connexion libre, le journal répond ; avant,
    la demande de passe en prenait une seconde et finissait en `database_busy`."""
    await draft_write(app, sp, OBJ, {"a": 1})
    async with only_free(app, 1):
        response = await asyncio.wait_for(
            sp.client.get(f"{sp.base}/draft/validation"), timeout=STUCK_SECONDS
        )
    assert response.status_code == 200, response.text


async def test_publications_simultanees_autant_que_de_connexions_aboutissent(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Ticket ef5af30c, critère 1 : deux publications simultanées pour deux connexions
    libres. Chacune tient la sienne et en demandait d'autres pour attendre sa passe :
    elles aboutissent toutes les deux."""
    child = await sp.client.post(
        f"/api/spaces/{sp.space_id}/branches/child", json={"new_ref": "work/seconde"}
    )
    assert child.status_code == 201, child.text
    other = ApiSpace(sp.client, sp.space_id, child.json()["id"], sp.url, sp.tmp, app)
    await draft_write(app, sp, OBJ, {"a": 1})
    await draft_write(app, other, OBJ, {"b": 2})
    await set_credential(app, sp)
    async with only_free(app, 2):
        first, second = await asyncio.wait_for(
            asyncio.gather(_publish(sp), _publish(other)), timeout=2 * STUCK_SECONDS
        )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert load_schema(forge_read(sp, OBJ, ref="work/seconde") or "{}") == {"b": 2}
    locks = await db_fetchval(
        app, "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted"
    )
    assert locks == 0


# --- Ce qui est publié est ce qui a été vérifié (ticket db72c656) --------------------------

BROKEN = "sources/vieux/manifest.yaml"
LATE = "sources/s/raw/Tardif.schema.yaml"


async def _write_text(app: FastAPI, sp: ApiSpace, user_id: uuid.UUID, rel: str, text: str) -> None:
    """Une écriture dans le brouillon de `user_id`, comme en ferait un agent ou un autre
    onglet : par sa propre connexion, sous le verrou de la vue."""
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        user_id,
        uuid.UUID(sp.branch_id),
    )

    def write(root: Path) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, "a", "a", "écrit", write
    )


def _write_after_readiness(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, sp: ApiSpace, user_id: uuid.UUID
) -> None:
    """Une écriture invalide arrive juste après la vérification des conditions de
    publication, avant la lecture des objets à pousser (une seule fois)."""
    original = publish_api.publish_readiness
    pending = [True]

    async def then_write(*args: Any, **kwargs: Any) -> Any:
        ready = await original(*args, **kwargs)
        if pending:
            pending.clear()
            await _write_text(app, sp, user_id, BROKEN, "slug: [cassé")
        return ready

    monkeypatch.setattr(publish_api, "publish_readiness", then_write)


def _remote_refs(sp: ApiSpace) -> str:
    return subprocess.run(
        ["git", "ls-remote", sp.url.removeprefix("file://")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


async def _user_id(app: FastAPI, email: str | None = None) -> uuid.UUID:
    """L'administrateur des tests, ou la personne de ce courriel."""
    if email is None:
        found = await db_fetchval(app, "SELECT id FROM users WHERE is_bootstrap")
    else:
        found = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", email)
    return uuid.UUID(str(found))


async def test_ecriture_pendant_le_clic_la_publication_s_arrete_rien_n_est_pousse(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : le brouillon change entre la vérification et la lecture des objets
    (agent, autre onglet). La publication s'arrête (`draft_changed`) : le fichier non
    validé n'est ni poussé ni fusionné, et il reste au brouillon. L'essai suivant vérifie
    le nouvel état et dit ce qui bloque."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    _write_after_readiness(monkeypatch, app, sp, await _user_id(app))
    stopped = await _publish(sp)
    assert stopped.status_code == 409, stopped.text
    assert stopped.json()["error"] == "publish_not_ready"
    assert stopped.json()["error_args"]["reasons"] == ["draft_changed"]
    assert forge_read(sp, BROKEN) is None and forge_read(sp, OBJ) is None
    assert "refs/heads/ossie/" not in _remote_refs(sp)
    assert (await sp.client.get(f"{sp.base}/draft")).json()["count"] == 2
    assert not _leftovers(app)
    again = await _publish(sp)
    assert again.status_code == 409
    assert "validation_errors" in again.json()["error_args"]["reasons"]
    assert forge_read(sp, BROKEN) is None


async def test_ecriture_d_une_autre_personne_pendant_le_clic_ne_bloque_pas(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : le brouillon d'une autre personne sur la même branche est distinct ;
    son écriture ne retient pas la publication, et ne part pas avec elle."""
    await create_plain_user(app, "autre@x.org", "motdepasse-solide")
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    _write_after_readiness(monkeypatch, app, sp, await _user_id(app, "autre@x.org"))
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert forge_read(sp, BROKEN) is None


async def test_ecriture_pendant_la_poussee_reste_au_brouillon(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 2 : une écriture arrivée après la lecture des objets, pendant la poussée,
    n'est pas publiée et reste dans le brouillon après la publication."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    admin = await _user_id(app)
    original = TempWorkspace.moved

    async def moved_then_write(self: TempWorkspace, objects):  # type: ignore[no-untyped-def]
        result = await original(self, objects)
        await _write_text(app, sp, admin, LATE, json.dumps({"t": 1}))
        return result

    monkeypatch.setattr(TempWorkspace, "moved", moved_then_write)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged" and response.json()["published"] == 1
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert forge_read(sp, LATE) is None
    draft = (await sp.client.get(f"{sp.base}/draft")).json()
    assert draft["count"] == 1
