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

from ossie_studio.api import publish as publish_api
from ossie_studio.drafts import settle
from ossie_studio.forges.base import PR_MERGED, PR_OPEN, ForgeError, PullRequest
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.spaces.workdir import WorkdirError
from tests import fake_forge
from tests.conftest import create_plain_user, db_fetchrow, wire_fake_idp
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


# --- Publication interrompue entre l'ouverture de la PR et son enregistrement (c0e5d9c0) ---


async def _publication_row(app: FastAPI) -> Any:
    return await db_fetchrow(app, "SELECT status, outcome, pr_id FROM publications")


def _forge_pulls(forge: Any) -> list[dict[str, Any]]:
    [pulls] = forge.state.pulls.values()
    return pulls  # type: ignore[no-any-return]


async def _publish_interrupted_before_record(sp: ApiSpace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Une publication dont la PR s'ouvre, puis dont l'enregistrement en base échoue."""

    async def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("base injoignable")

    with monkeypatch.context() as patch:
        patch.setattr(publish_api, "db_create_publication", boom)
        with pytest.raises(RuntimeError):
            await _publish(sp)


@pytest.mark.parametrize(
    ("forge_status", "status", "code"),
    [(503, 502, "connection_url_unreachable"), (403, 403, "forge_permission_denied")],
)
async def test_fusion_en_echec_passager_la_publication_est_enregistree_en_attente(
    app: FastAPI,
    sp: ApiSpace,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
    forge_status: int,
    status: int,
    code: str,
) -> None:
    """Critère 1 : PR ouverte, puis la fusion échoue autrement que par un refus (5xx,
    403). La réponse reste l'erreur de la forge, mais la publication est enregistrée en
    attente avec sa PR : un nouvel essai ne bute plus sur « la forge refuse l'opération »,
    et « Fusionner maintenant » la règle."""
    monkeypatch.setattr(fake_forge, "MERGE_FAILURES", [forge_status])
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    failed = await _publish(sp)
    assert (failed.status_code, failed.json()["error"]) == (status, code)
    [pr] = _forge_pulls(forge)
    ready = await _readiness(app, sp)
    assert "publication_pending" in ready["reasons"]
    pending = ready["pending_publication"]
    assert (pending["outcome"], pending["status"]) == ("pr", "pending")
    assert pending["pr_id"] == str(pr["number"])
    assert forge_read(sp, OBJ) is None and await _draft_count(sp) == 1
    again = await _publish(sp)
    assert again.status_code == 409 and again.json()["error"] == "publish_not_ready"
    assert "publication_pending" in again.json()["error_args"]["reasons"]
    merged = await sp.client.post(f"{sp.base}/draft/publication/merge")
    assert merged.status_code == 200, merged.text
    assert merged.json()["result"] == "merged"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    assert await _draft_count(sp) == 0


async def test_fusion_en_echec_passager_la_publication_se_retire(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : « Retirer ma publication » connaît la PR restée ouverte, la ferme, et
    la personne republie."""
    monkeypatch.setattr(fake_forge, "MERGE_FAILURES", [503])
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    assert (await _publish(sp)).status_code == 502
    withdrawn = await sp.client.post(f"{sp.base}/draft/publication/withdraw")
    assert withdrawn.status_code == 200, withdrawn.text
    [pr] = _forge_pulls(forge)
    assert (pr["state"], pr["merged"]) == ("closed", False)
    assert await _draft_count(sp) == 1
    again = await _publish(sp)
    assert again.status_code == 200, again.text
    assert again.json()["outcome"] == "merged"


@pytest.mark.parametrize(
    ("right", "outcome"), [("spaces:pr_open", "pr"), ("spaces:pr_merge", "merged")]
)
async def test_pr_ouverte_puis_echec_de_l_enregistrement_la_pr_est_reprise(
    app: FastAPI,
    sp: ApiSpace,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
    right: str,
    outcome: str,
) -> None:
    """Critère 2 : la PR ouverte par l'essai interrompu est retrouvée et reprise ; aucune
    seconde PR, aucun `forge_refused`."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, right)
    await _publish_interrupted_before_record(sp, monkeypatch)
    pulls = _forge_pulls(forge)
    assert [p["state"] for p in pulls] == ["open"]
    assert await _publication_row(app) is None
    again = await _publish(sp, "Second essai")
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["outcome"] == outcome
    assert body["pull_request"]["id"] == "1" and body["publication"]["pr_id"] == "1"
    assert body["publication"]["outcome"] == outcome
    assert len(pulls) == 1
    assert pulls[0]["merged"] is (outcome == "merged")


async def test_pr_de_la_branche_personnelle_vers_une_autre_cible_n_est_pas_reprise(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : la même branche personnelle a une PR ouverte vers une AUTRE cible ;
    elle n'est pas prise pour la PR de cette publication."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_open")
    await _publish_interrupted_before_record(sp, monkeypatch)
    pulls = _forge_pulls(forge)
    pulls[0]["base"] = "main"
    refused = await _publish(sp)
    assert refused.status_code == 409 and refused.json()["error"] == "forge_refused"
    assert len(pulls) == 1 and await _publication_row(app) is None


async def test_pr_d_un_fork_de_meme_nom_de_branche_n_est_pas_reprise(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sécurité : une PR venue d'un fork porte le nom de la branche personnelle et vise
    la même cible, et elle est plus ancienne que la nôtre. Avec le droit de fusion, la
    reprendre la ferait fusionner sans règle d'or : c'est la nôtre qui est reprise."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    await _publish_interrupted_before_record(sp, monkeypatch)
    pulls = _forge_pulls(forge)
    [ours] = pulls
    intruder = {**ours, "number": 7, "title": "intrus", "fork": True}
    pulls.insert(0, intruder)
    again = await _publish(sp)
    assert again.status_code == 200, again.text
    assert again.json()["pull_request"]["id"] == str(ours["number"])
    assert (ours["merged"], intruder["merged"], intruder["state"]) == (True, False, "open")


async def test_fusion_faite_mais_relecture_en_echec_la_publication_est_reglee_ensuite(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : la forge a fusionné, mais la relecture de la PR échoue. La publication
    est enregistrée en attente avec sa PR ; la relecture suivante de l'état de la forge
    la règle, et le brouillon se vide comme pour une fusion immédiate."""
    monkeypatch.setattr(fake_forge, "READ_FAILURES", [503])
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    failed = await _publish(sp)
    assert failed.status_code == 502
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}  # fusionnée sur la forge
    row = await _publication_row(app)
    assert row is not None
    assert (row["status"], row["outcome"], row["pr_id"]) == ("pending", "pr", "1")
    ready = await _readiness(app, sp)
    assert "publication_pending" not in ready["reasons"] and ready["queue"] == 0
    assert (await _publication_row(app))["status"] == "merged"
    assert await _draft_count(sp) == 0


async def test_fusion_faite_mais_reglement_du_brouillon_en_echec_la_publication_est_faite(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket f9816660, critère 4 : la forge a fusionné, puis la copie ne se réaligne pas
    pour sortir le publié du brouillon. La réponse dit la publication faite (elle l'est),
    sans 500 ; la relecture suivante de la forge la règle."""

    async def unreachable(*_args: object, **_kwargs: object) -> bool:
        raise WorkdirError("repo_access_lost")

    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    with monkeypatch.context() as patch:
        patch.setattr(settle, "settle_merged", unreachable)
        done = await _publish(sp)
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "merged"
    assert load_schema(forge_read(sp, OBJ) or "{}") == {"a": 1}
    row = await _publication_row(app)
    assert row is not None and (row["status"], row["pr_id"]) == ("pending", "1")
    await _readiness(app, sp)
    assert (await _publication_row(app))["status"] == "merged"
    assert await _draft_count(sp) == 0


def _stub_pr(number: int, **changes: Any) -> PullRequest:
    values: dict[str, Any] = {
        "id": str(number),
        "number": number,
        "url": f"https://forge/pr/{number}",
        "state": PR_OPEN,
        "source": "ossie/alice/main",
        "target": "main",
        "author": "alice",
        "title": "Publication",
    }
    return PullRequest(**{**values, **changes})


class _StubForge:
    """Une forge qui refuse l'ouverture avec `error` et liste `opened` sans rien filtrer :
    le tri de ce qui se reprend est à la charge de la publication."""

    def __init__(self, error: ForgeError | None, opened: list[PullRequest]) -> None:
        self.error = error
        self.opened = opened
        self.listed = 0

    async def open_pull_request(self, *_args: object, **_kwargs: object) -> PullRequest:
        if self.error is not None:
            raise self.error
        return _stub_pr(1)

    async def list_pull_requests(self, *_args: object, **_kwargs: object) -> list[PullRequest]:
        self.listed += 1
        return self.opened


async def _open_or_adopt(forge: _StubForge) -> PullRequest:
    return await publish_api._open_or_adopt_pr(
        forge,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        "https://forge",
        "jeton",
        "o/r",
        source="ossie/alice/main",
        target="main",
        title="Publication",
        description="ossie: Publication\n",
    )


async def test_ouverture_acceptee_aucune_recherche_de_pr_existante() -> None:
    forge = _StubForge(None, [_stub_pr(9)])
    assert (await _open_or_adopt(forge)).number == 1
    assert forge.listed == 0  # le cas nominal ne paie pas un appel de plus à la forge


async def test_ouverture_refusee_la_pr_de_la_branche_est_reprise() -> None:
    forge = _StubForge(ForgeError("forge_refused", "already exists"), [_stub_pr(4)])
    assert (await _open_or_adopt(forge)).number == 4


@pytest.mark.parametrize(
    "opened",
    [
        [],
        [_stub_pr(4, target="develop")],
        [_stub_pr(4, source="ossie/bob/main")],
        [_stub_pr(4, from_fork=True)],
        [_stub_pr(4, state=PR_MERGED)],
        [_stub_pr(4), _stub_pr(5)],
    ],
    ids=["aucune", "autre-cible", "autre-branche", "fork", "deja-fusionnee", "ambigu"],
)
async def test_ouverture_refusee_sans_pr_sure_le_refus_reste(opened: list[PullRequest]) -> None:
    """Critère 3 et sécurité : dans le doute rien n'est repris ; le refus de la forge est
    rendu tel quel, avec sa raison."""
    forge = _StubForge(ForgeError("forge_refused", "already exists"), opened)
    with pytest.raises(ForgeError) as exc:
        await _open_or_adopt(forge)
    assert (exc.value.code, exc.value.reason) == ("forge_refused", "already exists")


async def test_ouverture_en_echec_autre_qu_un_refus_rien_n_est_cherche() -> None:
    forge = _StubForge(ForgeError("forge_permission_denied"), [_stub_pr(4)])
    with pytest.raises(ForgeError) as exc:
        await _open_or_adopt(forge)
    assert exc.value.code == "forge_permission_denied" and forge.listed == 0
