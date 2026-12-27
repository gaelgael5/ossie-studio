"""Mettre de côté et rappeler ses modifications (epic « Publication par branche
personnelle et pull requests », ticket e1825225) : la mise de côté prend ce qui diffère
de « base + publication en attente » ; le rappel la recompare à la base du moment ;
une publication fusionnée, refusée ou retirée est réglée côté brouillon."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.drafts import settle
from ossie_studio.drafts.publications import MERGED
from ossie_studio.drafts.shelf import (
    ShelfObject,
    blob_of,
    plan_merged,
    plan_recall,
    plan_returned,
    plan_shelve,
)
from ossie_studio.drafts.store import DraftObject
from ossie_studio.forges.base import repo_path
from ossie_studio.forges.registry import get_strategy
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.workdir import WorkdirError
from tests import fake_forge
from tests.conftest import create_plain_user, db_fetch, wire_fake_idp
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
THIRD = "sources/s/raw/Q.schema.yaml"
BASE = "work/principale"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Le faux GitHub de l'espace ; l'état des PR y est relu à chaque affichage."""
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


async def _caps(app: FastAPI, *extra: str) -> None:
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


async def _publish(sp: ApiSpace, comment: str = "Ma publication") -> dict[str, Any]:
    response = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": comment})
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _value(content: Any) -> Any:
    return load_schema(bytes(content).decode()) if content is not None else None


async def _draft(app: FastAPI) -> dict[str, tuple[str | None, Any]]:
    """Le brouillon de l'administrateur : chemin → (empreinte de base, valeur)."""
    rows = await db_fetch(
        app,
        "SELECT o.path, o.base_blob, o.content FROM draft_objects o "
        "JOIN drafts d ON d.id = o.draft_id JOIN users u ON u.id = d.user_id "
        "WHERE u.is_bootstrap",
    )
    return {r["path"]: (r["base_blob"], _value(r["content"])) for r in rows}


async def _shelf(app: FastAPI) -> dict[str, Any]:
    rows = await db_fetch(
        app,
        "SELECT o.path, o.content FROM shelf_objects o JOIN shelves s ON s.id = o.shelf_id "
        "JOIN users u ON u.id = s.user_id WHERE u.is_bootstrap",
    )
    return {r["path"]: _value(r["content"]) for r in rows}


def _personal(sp: ApiSpace) -> list[str]:
    out = subprocess.run(
        ["git", "ls-remote", "--heads", sp.url.removeprefix("file://")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line.split("\trefs/heads/")[1] for line in out.splitlines() if "/ossie/" in line]


def _head_blob(sp: ApiSpace, path: str) -> str | None:
    out = subprocess.run(
        ["git", "--git-dir", sp.url.removeprefix("file://"), "ls-tree", BASE, "--", path],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split()[2] if out.strip() else None


async def _on_forge(forge: Any, sp: ApiSpace, action: str, pr_id: str) -> None:
    """Un relecteur fusionne ou ferme la PR directement sur la forge, hors d'Ossie."""
    strategy = get_strategy("github")
    repo = repo_path("https://github.com", sp.url)
    async with AsyncClient(transport=ASGITransport(app=forge), base_url="http://forge.test") as c:
        if action == "merge":
            await strategy.merge_pull_request(
                c, "https://github.com", fake_forge.GOOD_TOKEN, repo, pr_id, "Fusion"
            )
        else:
            await strategy.close_pull_request(
                c, "https://github.com", fake_forge.GOOD_TOKEN, repo, pr_id
            )


async def _pending_pr(app: FastAPI, sp: ApiSpace) -> dict[str, Any]:
    """OBJ publié en PR, puis modifié, et OTHER ajouté, après la publication."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_open")
    published = await _publish(sp)
    assert published["outcome"] == "pr"
    await draft_write(app, sp, OBJ, {"a": 2})
    await draft_write(app, sp, OTHER, {"b": 1})
    return published


# --- Critères d'acceptation ---------------------------------------------------------------


async def test_mettre_de_cote_avec_sa_publication_en_attente(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Critère 1 : « Mettre de côté » vide dans la mise de côté ce qui a changé depuis la
    publication ; la vue repart de la base + la branche publiée. Critère 6 : deux mises
    de côté de suite ne perdent rien."""
    await _pending_pr(app, sp)
    ready = await _readiness(app, sp)
    assert ready["shelve_allowed"] is True and ready["shelvable"] == 2
    assert ready["shelf"] is None
    assert "publication_pending" in ready["recall_blocked"]
    response = await sp.client.post(f"{sp.base}/draft/shelve")
    assert response.status_code == 200, response.text
    assert response.json()["shelved"] == 2 and response.json()["shelf"]["count"] == 2
    # Le brouillon ne tient plus que le contenu publié : base + branche publiée.
    assert {p: v for p, (_b, v) in (await _draft(app)).items()} == {OBJ: {"a": 1}}
    assert await _shelf(app) == {OBJ: {"a": 2}, OTHER: {"b": 1}}
    view = (await sp.client.get(f"{sp.base}/draft")).json()
    assert [o["path"] for o in view["objects"]] == [OBJ]
    ready = await _readiness(app, sp)
    assert ready["shelf"]["count"] == 2 and ready["shelvable"] == 0
    # Seconde mise de côté : elle ajoute, le plus récent l'emporte.
    await draft_write(app, sp, OBJ, {"a": 3})
    await draft_write(app, sp, THIRD, {"c": 1})
    response = await sp.client.post(f"{sp.base}/draft/shelve")
    assert response.status_code == 200, response.text
    assert await _shelf(app) == {OBJ: {"a": 3}, OTHER: {"b": 1}, THIRD: {"c": 1}}
    nothing = await sp.client.post(f"{sp.base}/draft/shelve")
    assert nothing.status_code == 409 and nothing.json()["error"] == "shelve_nothing"


async def test_rappeler_apres_la_fusion(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    """Critère 2 : après la fusion, « Rappeler » remet en brouillon ce qui diffère de la
    nouvelle base ; un objet identique ne revient pas ; un objet dont la base a changé
    est signalé et se règle par la fenêtre de fusion. Critère 5 : désactivé avant."""
    published = await _pending_pr(app, sp)
    await draft_write(app, sp, THIRD, {"c": 1})
    assert (await sp.client.post(f"{sp.base}/draft/shelve")).status_code == 200
    blocked = await sp.client.post(f"{sp.base}/draft/recall")
    assert blocked.status_code == 409
    assert "publication_pending" in blocked.json()["error_args"]["reasons"]
    # Pendant ce temps, la base reçoit THIRD tel quel et un autre OTHER.
    forge_edit(sp, {THIRD: '{"c": 1}', OTHER: '{"b": 9}'})
    await _on_forge(forge, sp, "merge", published["pull_request"]["id"])
    ready = await _readiness(app, sp)
    assert ready["pending_publication"] is None
    assert "publication_pending" not in ready["reasons"] and ready["recall_blocked"] == []
    # Ce qui avait été publié tel quel est dans la base : il sort du brouillon.
    assert await _draft(app) == {}
    recalled = await sp.client.post(f"{sp.base}/draft/recall")
    assert recalled.status_code == 200, recalled.text
    body = recalled.json()
    assert sorted(body["recalled"]) == [OBJ, OTHER]
    assert body["identical"] == [THIRD] and body["changed_upstream"] == [OTHER]
    draft = await _draft(app)
    assert draft[OBJ] == (_head_blob(sp, OBJ), {"a": 2})  # sur la version fusionnée
    assert draft[OTHER] == (None, {"b": 1}) and THIRD not in draft
    assert await _shelf(app) == {}
    view = {o["path"]: o for o in (await sp.client.get(f"{sp.base}/draft")).json()["objects"]}
    assert view[OTHER]["changed_upstream"] and not view[OBJ]["changed_upstream"]
    assert OTHER in (await _readiness(app, sp))["conflicts"]


async def test_refus_le_contenu_publie_revient_puis_la_mise_de_cote(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Critère 3 : la PR fermée sur la forge, le contenu publié revient au brouillon et
    la branche personnelle est supprimée ; le rappel pose la mise de côté par-dessus."""
    published = await _pending_pr(app, sp)
    assert (await sp.client.post(f"{sp.base}/draft/shelve")).status_code == 200
    draft_write_after = {"x": 1}
    await draft_write(app, sp, THIRD, draft_write_after)  # modifié après la mise de côté
    await _on_forge(forge, sp, "close", published["pull_request"]["id"])
    ready = await _readiness(app, sp)
    assert ready["pending_publication"] is None
    rows = await db_fetch(app, "SELECT status FROM publications")
    assert [r["status"] for r in rows] == ["closed"]
    assert _personal(sp) == []
    assert {p: v for p, (_b, v) in (await _draft(app)).items()} == {
        OBJ: {"a": 1},
        THIRD: {"x": 1},
    }
    recalled = (await sp.client.post(f"{sp.base}/draft/recall")).json()
    assert sorted(recalled["recalled"]) == [OBJ, OTHER] and recalled["changed_upstream"] == []
    draft = await _draft(app)
    assert draft[OBJ] == (None, {"a": 2}) and draft[OTHER] == (None, {"b": 1})
    assert draft[THIRD][1] == {"x": 1}
    assert forge_read(sp, OBJ) is None


async def test_retirer_ma_publication(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    """Critère 4 : « Retirer ma publication » retire le « prête » (ou ferme la PR) et le
    contenu publié revient au brouillon, comme un refus."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app)
    assert (await _publish(sp))["outcome"] == "ready"
    await draft_write(app, sp, OBJ, None)  # retiré du brouillon après la publication
    assert await _draft(app) == {}
    response = await sp.client.post(f"{sp.base}/draft/publication/withdraw")
    assert response.status_code == 200, response.text
    assert response.json()["publication"]["status"] == "withdrawn"
    assert _personal(sp) == []
    assert {p: v for p, (_b, v) in (await _draft(app)).items()} == {OBJ: {"a": 1}}
    ready = await _readiness(app, sp)
    assert ready["pending_publication"] is None and "publication_pending" not in ready["reasons"]
    again = await sp.client.post(f"{sp.base}/draft/publication/withdraw")
    assert again.status_code == 409 and again.json()["error"] == "publication_not_pending"
    # Avec une PR : elle est fermée sur la forge.
    await _caps(app, "spaces:pr_open")
    published = await _publish(sp)
    response = await sp.client.post(f"{sp.base}/draft/publication/withdraw")
    assert response.status_code == 200, response.text
    [pulls] = forge.state.pulls.values()
    assert [p["state"] for p in pulls] == ["closed"]
    assert published["pull_request"]["number"] == pulls[0]["number"]
    assert {p: v for p, (_b, v) in (await _draft(app)).items()} == {OBJ: {"a": 1}}


async def test_rappeler_desactive_tant_que_la_file_n_est_pas_traitee(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Critère 5 : avec le droit de fusion, la file des autres permet de mettre de côté
    tout le brouillon, et empêche de rappeler tant qu'elle n'est pas vide."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    refused = await sp.client.post(f"{sp.base}/draft/shelve")
    assert refused.status_code == 409 and refused.json()["error"] == "shelve_not_allowed"
    await create_plain_user(app, "autre@x.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        other = await conn.fetchval("SELECT id FROM users WHERE email = 'autre@x.org'")
        queued = await conn.fetchval(
            "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
            "target_ref, outcome, status) VALUES ($1, $2, $3, 'ossie/autre/x', $4, 'ready', "
            "'pending') RETURNING id",
            uuid.UUID(sp.space_id),
            uuid.UUID(sp.branch_id),
            other,
            BASE,
        )
    ready = await _readiness(app, sp)
    assert "publication_queue" in ready["reasons"] and ready["shelvable"] == 1
    assert (await sp.client.post(f"{sp.base}/draft/shelve")).status_code == 200
    assert await _draft(app) == {}  # la vue repart de la base
    blocked = await sp.client.post(f"{sp.base}/draft/recall")
    assert blocked.status_code == 409
    assert blocked.json()["error_args"]["reasons"] == ["publication_queue"]
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE publications SET status = 'merged' WHERE id = $1", queued)
    recalled = await sp.client.post(f"{sp.base}/draft/recall")
    assert recalled.status_code == 200, recalled.text
    assert {p: v for p, (_b, v) in (await _draft(app)).items()} == {OBJ: {"a": 1}}
    empty = await sp.client.post(f"{sp.base}/draft/recall")
    assert empty.status_code == 409 and empty.json()["error_args"]["reasons"] == ["shelf_empty"]


# --- Règles de calcul ----------------------------------------------------------------------


def _obj(path: str, base: str | None, content: bytes | None) -> DraftObject:
    return DraftObject(path, base, content)


def test_plan_shelve_garde_le_contenu_publie() -> None:
    pub = uuid.uuid4()
    snapshot = [_obj("a", "b0", b"publie"), _obj("gone", "g0", b"publie-aussi")]
    draft = [_obj("a", "b0", b"modifie"), _obj("n", None, b"neuf")]
    plan = plan_shelve(draft, snapshot, pub)
    # Un objet publié que la personne avait retiré revient : la publication le contient.
    assert plan.draft == snapshot
    assert plan.shelved == [
        ShelfObject("a", "b0", b"modifie", pub, blob_of(b"publie")),
        ShelfObject("n", None, b"neuf"),
    ]
    # Tel que publié, avec une base réalignée par une fusion : il reste tel quel.
    rebased = _obj("a", "b1", b"publie")
    assert plan_shelve([rebased], snapshot[:1], pub).draft == [rebased]


def test_plan_recall_le_plus_recent_l_emporte() -> None:
    pub = uuid.uuid4()
    shelf = [
        ShelfObject("a", "b0", b"mis-de-cote", pub, blob_of(b"publie")),
        ShelfObject("n", None, b"neuf"),
    ]
    # Refusée : le brouillon tient le contenu publié pour « a », modifié après pour « n ».
    draft = [_obj("a", "b0", b"publie"), _obj("n", None, b"plus-recent")]
    plan = plan_recall(shelf, draft, {pub: "closed"}, {"a": "b0"})
    assert plan.recalled == ["a"] and plan.kept_newer == ["n"]
    assert plan.draft == [_obj("a", "b0", b"mis-de-cote"), _obj("n", None, b"plus-recent")]
    # Fusionnée : la base retenue est le blob publié.
    plan = plan_recall(shelf[:1], [], {pub: MERGED}, {"a": blob_of(b"publie") or ""})
    assert plan.draft == [_obj("a", blob_of(b"publie"), b"mis-de-cote")]
    assert plan.changed_upstream == []


def test_plan_merged_et_plan_returned() -> None:
    snapshot = [_obj("a", "b0", b"publie"), _obj("s", "s0", None)]
    draft = [_obj("a", "b0", b"publie"), _obj("s", "s0", b"recree"), _obj("n", None, b"neuf")]
    assert plan_merged(draft, snapshot) == [_obj("s", None, b"recree"), _obj("n", None, b"neuf")]
    assert plan_returned([_obj("n", None, b"neuf")], snapshot) == [
        _obj("a", "b0", b"publie"),
        _obj("n", None, b"neuf"),
        _obj("s", "s0", None),
    ]


async def test_retirer_ma_publication_rend_son_commentaire(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Le commentaire du commit vit avec le brouillon : publié, il part avec la
    publication ; retirée, elle le rend au brouillon s'il est resté vide, sans écraser
    un commentaire écrit entre-temps."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app)
    put = await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": "Titre"})
    assert put.status_code == 200
    assert (await _publish(sp, "Titre\n\nDétail"))["outcome"] == "ready"
    rows = await db_fetch(app, "SELECT commit_message FROM drafts")
    assert [r["commit_message"] for r in rows] == [""]
    response = await sp.client.post(f"{sp.base}/draft/publication/withdraw")
    assert response.status_code == 200, response.text
    draft = (await sp.client.get(f"{sp.base}/draft")).json()
    assert draft["commit_message"] == "Titre\n\nDétail"
    # Republiée, puis un autre commentaire écrit avant le retrait : il est gardé.
    assert (await _publish(sp, "Deuxième essai"))["outcome"] == "ready"
    await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": "Écrit depuis"})
    assert (await sp.client.post(f"{sp.base}/draft/publication/withdraw")).status_code == 200
    assert (await sp.client.get(f"{sp.base}/draft")).json()["commit_message"] == "Écrit depuis"


async def test_fusionner_maintenant_repropose_la_fusion_de_ma_publication(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gael, 07/12/2026 : « fais en sorte que Ossie repropose la publication ». La forge
    refuse d'abord (protection de branche) : la publication reste en attente avec la
    raison ; la protection levée, la fusion reproposée aboutit et se règle."""
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", {BASE})
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    assert (await _publish(sp))["outcome"] == "pr"

    refused = await sp.client.post(f"{sp.base}/draft/publication/merge")
    assert refused.status_code == 200, refused.text
    assert refused.json()["result"] == "refused"
    assert "approving review is required" in refused.json()["reason"]
    assert (await _readiness(app, sp))["pending_publication"] is not None

    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", set())
    merged = await sp.client.post(f"{sp.base}/draft/publication/merge")
    assert merged.status_code == 200, merged.text
    assert merged.json() == {"result": "merged"}
    assert load_schema(forge_read(sp, OBJ) or "") == {"a": 1}
    assert _personal(sp) == []
    ready = await _readiness(app, sp)
    assert ready["pending_publication"] is None
    again = await sp.client.post(f"{sp.base}/draft/publication/merge")
    assert again.status_code == 409 and again.json()["error"] == "publication_not_pending"


@pytest.mark.parametrize("code", ["repo_access_lost", "worktree_busy"])
async def test_fusionner_maintenant_fusion_faite_mais_copie_en_panne_dit_fusionnee(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    """Ticket d0fb2bec (décision de Gael, 27/12/2026 : « dire réussi ») : la forge fusionne,
    puis la copie ne se réaligne pas. La réponse dit la publication fusionnée ; un second
    clic aussi ; la relecture suivante de la forge sort le publié du brouillon."""
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", {BASE})
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    assert (await _publish(sp))["outcome"] == "pr"
    monkeypatch.setattr(fake_forge, "PROTECTED_BASES", set())

    async def unreachable(*_args: object, **_kwargs: object) -> bool:
        raise WorkdirError(code)

    with monkeypatch.context() as patch:
        patch.setattr(settle, "settle_merged", unreachable)
        merged = await sp.client.post(f"{sp.base}/draft/publication/merge")
        assert merged.status_code == 200, merged.text
        assert merged.json() == {"result": "merged"}
        again = await sp.client.post(f"{sp.base}/draft/publication/merge")
        assert again.status_code == 200, again.text
        assert again.json() == {"result": "merged"}
    assert load_schema(forge_read(sp, OBJ) or "") == {"a": 1}
    assert _personal(sp) == []
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    assert (await _readiness(app, sp))["pending_publication"] is None
    assert await _draft(app) == {}


async def test_fusionner_maintenant_demande_le_droit_de_fusion(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    await _pending_pr(app, sp)  # publiée avec « ouvrir une PR » seulement
    response = await sp.client.post(f"{sp.base}/draft/publication/merge")
    assert response.status_code == 403
    assert response.json()["error"] == "review_not_allowed"
