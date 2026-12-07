"""Publication du brouillon : un commit, sous l'identité de la personne, avec son
jeton, sous verrou ; refus nommés ; reprise sûre.

Ticket ee6b9813 : le commit va sur la branche personnelle de la personne, puis la PR est
fusionnée par la forge (l'administrateur des tests a le droit de fusion) : le commit
publié est le second parent du commit de fusion de la base."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.worktrees import TempWorkspace, TempWorkspaces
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
