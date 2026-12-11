from __future__ import annotations

import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.api import branches as branches_api
from ossie_studio.drafts.workdir import DraftWorkdir
from tests.conftest import bootstrap_admin, create_plain_user, login, wire_fake_idp
from tests.fake_forge import GOOD_TOKEN, fake_github_app


def _seed_bare(tmp_path: Path) -> str:
    bare = tmp_path / "repo.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    work = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for args in (
        ["-c", "user.email=a@a", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "i"],
        ["remote", "add", "origin", str(bare)],
        ["push", "-q", "origin", "main"],
    ):
        subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True)
    return f"file://{bare}"


def _ref_sha(url: str, ref: str) -> str | None:
    out = subprocess.run(
        ["git", "ls-remote", url.removeprefix("file://"), ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split("\t")[0] if out.strip() else None


@pytest.fixture
async def space(client: AsyncClient, app: FastAPI, tmp_path: Path) -> tuple[AsyncClient, str, str]:
    wire_fake_idp(app, fake_github_app())
    await bootstrap_admin(client)
    await client.post(
        "/api/secrets",
        json={"slug": "gh", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    await client.post(
        "/api/connections",
        json={
            "label": "GitHub",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "gh",
        },
    )
    connection_id = (await client.get("/api/connections")).json()["connections"][0]["id"]
    url = _seed_bare(tmp_path / "git")
    async with app.state.pool.acquire() as conn:
        space_id = await conn.fetchval(
            "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, $3, 'valid') RETURNING id",
            "modele",
            uuid.UUID(connection_id),
            url,
        )
    return client, str(space_id), url


async def test_creer_base_cree_la_branche(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, url = space
    response = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["git_ref"] == "work/principale"
    assert _ref_sha(url, "refs/heads/work/principale") is not None


async def test_creer_base_ne_touche_pas_la_racine(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, url = space
    before = _ref_sha(url, "refs/heads/main")
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    assert _ref_sha(url, "refs/heads/main") == before


async def test_rejeu_base_signale_sans_doublon(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    again = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    assert again.status_code == 201
    assert again.json()["already_exists"] is True


async def test_creer_fille_depuis_la_base(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, url = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    response = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/feature-a"}
    )
    assert response.status_code == 201
    assert response.json()["git_ref"] == "work/feature-a"
    assert _ref_sha(url, "refs/heads/work/feature-a") is not None


async def test_fille_sans_base_refuse(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    response = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/feature-a"}
    )
    assert response.status_code == 409
    assert response.json()["error"] == "space_base_required"


async def test_fille_rejeu_puis_branche_deja_sur_la_forge(
    space: tuple[AsyncClient, str, str],
) -> None:
    client, space_id, url = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    child = {"new_ref": "work/feature-a"}
    await client.post(f"/api/spaces/{space_id}/branches/child", json=child)
    again = await client.post(f"/api/spaces/{space_id}/branches/child", json=child)
    assert again.json()["already_exists"] is True
    # Une branche présente sur la forge mais pas déclarée : refus, rien d'écrasé.
    _forge_branch(url, "work/autre", "main")
    taken = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/autre"}
    )
    assert taken.status_code == 409
    assert taken.json()["error"] == "branch_exists"
    bad = await client.post(f"/api/spaces/{space_id}/branches/child", json={"new_ref": "a b"})
    assert "branch_name_invalid" in bad.json()["error_args"]["fields"]


async def test_libelle_non_sluggable_refuse(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    response = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "pas bon"}
    )
    assert response.status_code == 400
    assert "branch_name_invalid" in response.json()["error_args"]["fields"]


async def test_branche_regardee_retenue(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    put = await client.put(f"/api/spaces/{space_id}/branches/viewed", json={"branch_id": branch_id})
    assert put.status_code == 200
    listing = (await client.get(f"/api/spaces/{space_id}/branches")).json()
    assert listing["viewed_branch_id"] == branch_id


async def test_espace_inexistant_404(space: tuple[AsyncClient, str, str]) -> None:
    client, _space_id, _ = space
    response = await client.post(
        f"/api/spaces/{uuid.uuid4()}/branches/base", json={"new_ref": "work/x"}
    )
    assert response.status_code == 404
    assert response.json()["error"] == "space_not_found"


def _forge_branch(url: str, name: str, start: str) -> None:
    """Crée une branche directement sur la forge (dépôt nu)."""
    bare = url.removeprefix("file://")
    subprocess.run(["git", "--git-dir", bare, "branch", name, start], check=True)


def _push_commit(url: str, ref: str, text: str, tmp: Path) -> None:
    """Un commit poussé sur la forge par un autre clone (la tête avance)."""
    clone = tmp / f"clone-{uuid.uuid4().hex[:6]}"
    run = lambda *a: subprocess.run(  # noqa: E731
        ["git", "-c", "user.email=a@a", "-c", "user.name=a", *a],
        check=True,
        capture_output=True,
        cwd=clone if clone.exists() else tmp,
    )
    run("clone", "-q", "-b", ref, url.removeprefix("file://"), str(clone))
    (clone / "sources").mkdir(exist_ok=True)
    (clone / "sources" / "data.txt").write_text(text)
    run("add", "-A")
    run("commit", "-q", "-m", "change")
    run("push", "-q", "origin", ref)


async def test_enregistrer_et_lister_une_version(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, url = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    created = await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "Première"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["number"] == 1
    assert created.json()["already_exists"] is False
    assert _ref_sha(url, "refs/tags/version/1") is not None

    listing = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/versions")
    assert listing.status_code == 200
    versions = listing.json()["versions"]
    assert len(versions) == 1
    assert versions[0]["number"] == 1
    assert versions[0]["label"] == "Première"


async def test_version_libelle_invalide(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    vide = await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "  "}
    )
    assert vide.status_code == 400
    assert "label_required" in vide.json()["error_args"]["fields"]
    multi = await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "a\nb"}
    )
    assert multi.status_code == 400
    assert "label_single_line" in multi.json()["error_args"]["fields"]


async def test_revenir_a_une_version(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path
) -> None:
    client, space_id, url = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "Première"}
    )
    # La tête avance sur la forge, sinon « revenir » serait déjà courant.
    _push_commit(url, "work/principale", "v2", tmp_path)

    restore = await client.post(f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore")
    assert restore.status_code == 200, restore.text
    assert restore.json()["created"] is True
    assert restore.json()["already_current"] is False
    # Aucun fichier créé au brouillon : rien à confirmer (décision de Gael, 35c565de).
    assert restore.json()["created_lost"] == []
    # Le retour va dans le brouillon de la personne (rien n'est poussé).
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == [
        {"path": "sources/data.txt", "state": "deleted", "changed_upstream": False}
    ]


@pytest.mark.parametrize("fresh_view", [False, True])
async def test_revenir_a_une_version_meme_brouillon_quel_que_soit_l_etat_de_la_vue(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path, fresh_view: bool
) -> None:
    """Ticket 35c565de : un fichier créé dans le brouillon, absent de la version, était
    gardé si la vue venait d'être reconstruite (il n'était pas dans son index) et retiré
    sinon. Le brouillon vaut l'arbre de la version dans les deux cas."""
    client, space_id, url = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "Première"}
    )
    _push_commit(url, "work/principale", "v2", tmp_path)
    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        admin_id,
        uuid.UUID(branch_id),
    )

    def write(root: Path) -> None:
        (root / "domaines").mkdir(exist_ok=True)
        (root / "domaines" / "nouveau.yaml").write_text("x: 1\n")
        (root / "sources" / "data.txt").write_text("brouillon")

    await workdir.commit_to_branch(
        uuid.UUID(space_id), "work/principale", url, "x", None, "a", "a", "écrit", write
    )
    if fresh_view:
        # Comme après un redémarrage ou la purge des vues inactives.
        await app.state.draft_views.discard(uuid.UUID(space_id), "work/principale", admin_id)

    route = f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore"
    # Décision de Gael (35c565de) : le fichier créé serait perdu, la route le dit avant.
    refused = await client.post(route)
    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "error": "version_restore_created_lost",
        "error_args": {"created_lost": ["domaines/nouveau.yaml"]},
    }
    restore = await client.post(route, json={"created_lost": ["domaines/nouveau.yaml"]})
    assert restore.status_code == 200, restore.text
    assert restore.json()["created_lost"] == ["domaines/nouveau.yaml"]
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == [
        {"path": "sources/data.txt", "state": "deleted", "changed_upstream": False}
    ]


def _draft_workdir(app: FastAPI, admin_id: uuid.UUID, branch_id: str) -> DraftWorkdir:
    return DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        admin_id,
        uuid.UUID(branch_id),
    )


async def _version_then_created_file(
    client: AsyncClient, app: FastAPI, space_id: str, url: str, tmp_path: Path
) -> tuple[str, DraftWorkdir]:
    """Version 1, la tête avance, puis le brouillon crée `domaines/nouveau.yaml` et
    modifie `sources/data.txt`."""
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "Première"}
    )
    _push_commit(url, "work/principale", "v2", tmp_path)
    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    workdir = _draft_workdir(app, admin_id, branch_id)

    def write(root: Path) -> None:
        (root / "domaines").mkdir(exist_ok=True)
        (root / "domaines" / "nouveau.yaml").write_text("x: 1\n")
        (root / "sources" / "data.txt").write_text("brouillon")

    await workdir.commit_to_branch(
        uuid.UUID(space_id), "work/principale", url, "x", None, "a", "a", "écrit", write
    )
    return branch_id, workdir


_DRAFT_BEFORE = [
    {"path": "domaines/nouveau.yaml", "state": "created", "changed_upstream": False},
    {"path": "sources/data.txt", "state": "modified", "changed_upstream": False},
]


@pytest.mark.parametrize(
    "accepted",
    [None, [], ["autre.yaml"]],
    ids=["sans_corps", "liste_vide", "liste_perimee"],
)
async def test_revenir_a_une_version_perte_non_confirmee_refus_brouillon_intact(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path, accepted: list[str] | None
) -> None:
    """Décision de Gael (35c565de) : sans la confirmation de chaque fichier créé perdu, le
    retour est refusé avec la liste, et le brouillon n'est pas touché (contenu compris)."""
    client, space_id, url = space
    branch_id, workdir = await _version_then_created_file(client, app, space_id, url, tmp_path)
    route = f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore"
    refused = await (
        client.post(route)
        if accepted is None
        else client.post(route, json={"created_lost": accepted})
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "version_restore_created_lost"
    assert refused.json()["error_args"]["created_lost"] == ["domaines/nouveau.yaml"]
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == _DRAFT_BEFORE
    read = await workdir.read_file(
        uuid.UUID(space_id), "work/principale", url, "x", None, "domaines/nouveau.yaml"
    )
    assert read == "x: 1\n"


async def test_revenir_a_une_version_confirmation_plus_large_acceptee(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path
) -> None:
    """Un fichier confirmé qui n'est plus au brouillon ne bloque pas : seule compte la
    perte réelle, entièrement confirmée."""
    client, space_id, url = space
    branch_id, _ = await _version_then_created_file(client, app, space_id, url, tmp_path)
    restore = await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore",
        json={"created_lost": ["domaines/nouveau.yaml", "domaines/parti.yaml"]},
    )
    assert restore.status_code == 200, restore.text
    assert restore.json()["created_lost"] == ["domaines/nouveau.yaml"]


async def test_revenir_a_une_version_inconnue_refus_avant_la_confirmation(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path
) -> None:
    """Version inconnue : `version_not_found`, pas une demande de confirmation."""
    client, space_id, url = space
    branch_id, _ = await _version_then_created_file(client, app, space_id, url, tmp_path)
    refused = await client.post(f"/api/spaces/{space_id}/branches/{branch_id}/versions/9/restore")
    assert refused.status_code == 404, refused.text
    assert refused.json()["error"] == "version_not_found"
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == _DRAFT_BEFORE


@pytest.mark.parametrize(
    "body", [{"created_lost": "domaines/nouveau.yaml"}, {"created_lost": [], "force": True}]
)
async def test_revenir_a_une_version_corps_mal_forme_refus(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path, body: dict[str, object]
) -> None:
    client, space_id, url = space
    branch_id, _ = await _version_then_created_file(client, app, space_id, url, tmp_path)
    refused = await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore", json=body
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"] == "invalid_request"
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == _DRAFT_BEFORE


def _push_files(url: str, ref: str, files: dict[str, str | None], tmp: Path) -> None:
    """Un commit poussé par un autre clone : chaque fichier écrit, ou supprimé (None)."""
    clone = tmp / f"clone-{uuid.uuid4().hex[:6]}"
    git = ("git", "-c", "user.email=a@a", "-c", "user.name=a")
    subprocess.run(
        [*git, "clone", "-q", "-b", ref, url.removeprefix("file://"), str(clone)],
        check=True,
        capture_output=True,
    )
    for rel, text in files.items():
        if text is None:
            (clone / rel).unlink()
            continue
        (clone / rel).parent.mkdir(parents=True, exist_ok=True)
        (clone / rel).write_text(text)
    for args in (["add", "-A"], ["commit", "-q", "-m", "change"], ["push", "-q", "origin", ref]):
        subprocess.run([*git, *args], cwd=clone, check=True, capture_output=True)


@pytest.mark.parametrize("fresh_view", [False, True])
async def test_revenir_a_une_version_fichiers_modifie_supprime_et_recree(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path, fresh_view: bool
) -> None:
    """Critères 2 et 3 de 35c565de : un fichier supprimé et un fichier recréé (absent de
    la tête, présent dans la version) prennent le contenu de la version, que la vue soit
    fraîche ou non."""
    client, space_id, url = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    _push_files(url, "work/principale", {"a.yaml": "a: 1\n", "b.yaml": "b: 1\n"}, tmp_path)
    await client.post(
        f"/api/spaces/{space_id}/branches/{branch_id}/versions", json={"label": "Première"}
    )
    _push_files(url, "work/principale", {"a.yaml": "a: 2\n", "b.yaml": None}, tmp_path)
    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        admin_id,
        uuid.UUID(branch_id),
    )

    def write(root: Path) -> None:
        (root / "a.yaml").unlink()
        (root / "b.yaml").write_text("b: brouillon\n")

    await workdir.commit_to_branch(
        uuid.UUID(space_id), "work/principale", url, "x", None, "a", "a", "écrit", write
    )
    if fresh_view:
        await app.state.draft_views.discard(uuid.UUID(space_id), "work/principale", admin_id)

    route = f"/api/spaces/{space_id}/branches/{branch_id}/versions/1/restore"
    # Lecture prudente de la décision (35c565de) : un fichier créé dont le chemin existe
    # dans la version perd aussi son contenu de brouillon ; il est listé.
    refused = await client.post(route)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error_args"]["created_lost"] == ["b.yaml"]
    restore = await client.post(route, json={"created_lost": ["b.yaml"]})
    assert restore.status_code == 200, restore.text
    draft = await client.get(f"/api/spaces/{space_id}/branches/{branch_id}/draft")
    assert draft.json()["objects"] == [
        {"path": "a.yaml", "state": "modified", "changed_upstream": False},
        {"path": "b.yaml", "state": "created", "changed_upstream": False},
    ]
    read = await workdir.read_file(uuid.UUID(space_id), "work/principale", url, "x", None, "b.yaml")
    assert read == "b: 1\n"


async def test_railmap_lignes_gare_et_non_publie(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path
) -> None:
    client, space_id, url = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    base_id = base.json()["id"]
    await client.post(f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/feature-a"})
    # Une version sur la tête publiée de la base, puis la tête avance.
    await client.post(
        f"/api/spaces/{space_id}/branches/{base_id}/versions", json={"label": "Première"}
    )
    await client.put(f"/api/spaces/{space_id}/branches/viewed", json={"branch_id": base_id})
    _push_commit(url, "work/principale", "v1", tmp_path)

    response = await client.get(f"/api/spaces/{space_id}/railmap")
    assert response.status_code == 200, response.text
    body = response.json()
    # Racine + principale + feature-a : trois lignes au moins.
    slugs = {ln["slug"] for ln in body["lines"]}
    assert {"work-principale", "work-feature-a"} <= slugs
    assert any(ln["kind"] == "root" for ln in body["lines"])
    # Une gare (version 1) ; plus jamais d'arrêt « non publié » (pas de commit local).
    assert any(n["kind"] == "version" and n["number"] == 1 for n in body["nodes"])
    assert not any(n["kind"] == "unpublished" for n in body["nodes"])


async def test_railmap_plafond_atteint_has_more_faux(
    space: tuple[AsyncClient, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket df547680 : au plafond, « Charger plus anciens » relisait le même dessin."""
    from ossie_studio.api import spaces as spaces_api

    client, space_id, url = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    for text in ("v1", "v2", "v3"):
        _push_commit(url, "work/principale", text, tmp_path)
    monkeypatch.setattr(spaces_api, "_RAILMAP_MAX", 2)

    under = (await client.get(f"/api/spaces/{space_id}/railmap?limit=1")).json()
    assert len(under["nodes"]) == 1
    assert under["has_more"] is True
    for limit in (2, 3, 10**9):
        body = (await client.get(f"/api/spaces/{space_id}/railmap?limit={limit}")).json()
        assert len(body["nodes"]) == 2, limit
        assert body["total"] > 2
        assert body["has_more"] is False, limit
    # Limite nulle ou négative : fenêtre bornée, pas d'erreur (critère 4).
    for limit in (0, -5):
        response = await client.get(f"/api/spaces/{space_id}/railmap?limit={limit}")
        assert response.status_code == 200, response.text
        assert len(response.json()["nodes"]) == 1


async def test_detail_d_un_commit_du_diagramme(
    space: tuple[AsyncClient, str, str], app: FastAPI, tmp_path: Path
) -> None:
    client, space_id, url = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"})
    _push_commit(url, "work/principale", "v1", tmp_path)
    railmap = (await client.get(f"/api/spaces/{space_id}/railmap")).json()
    head = railmap["nodes"][0]
    response = await client.get(f"/api/spaces/{space_id}/commits/{head['sha']}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sha"] == head["sha"]
    assert body["subject"] == head["subject"]
    assert body["files"] and body["files_total"] == len(body["files"])
    assert {"status", "path", "additions", "deletions"} <= set(body["files"][0])
    assert len(body["parents"]) == 1
    # Un commit inconnu (ou une saisie qui n'en est pas un) : 404.
    unknown = await client.get(f"/api/spaces/{space_id}/commits/{'0' * 40}")
    assert unknown.status_code == 404
    assert unknown.json()["error"] == "commit_not_found"
    assert (await client.get(f"/api/spaces/{space_id}/commits/HEAD")).status_code == 404


async def test_historique_de_la_branche_montree_sans_branche_regardee_enregistree(
    space: tuple[AsyncClient, str, str], app: FastAPI
) -> None:
    """Ticket 37b89b0f : rien d'enregistré, l'écran passe la branche qu'il montre ; ses
    commits non publiés sont dessinés et leur détail se lit. Sans elle, comme avant."""
    client, space_id, _ = space
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    base_id = base.json()["id"]
    shown = {"branch_id": base_id}
    assert (await client.get(f"/api/spaces/{space_id}/railmap", params=shown)).status_code == 200
    # Un commit local, pas encore poussé, dans la copie de la branche.
    copy = app.state.workdir_manager._dir(uuid.UUID(space_id), "work/principale")

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.email=a@a", "-c", "user.name=a", *args],
            check=True,
            capture_output=True,
            text=True,
            cwd=copy,
        )
        return done.stdout.strip()

    git("checkout", "-q", "-B", "work/principale", "origin/work/principale")
    (copy / "local.txt").write_text("local")
    git("add", "-A")
    git("commit", "-q", "-m", "non publié")
    sha = git("rev-parse", "HEAD")

    body = (await client.get(f"/api/spaces/{space_id}/railmap", params=shown)).json()
    assert [n["sha"] for n in body["nodes"] if n["kind"] == "unpublished"] == [sha]
    detail = await client.get(f"/api/spaces/{space_id}/commits/{sha}", params=shown)
    assert detail.status_code == 200, detail.text
    assert detail.json()["subject"] == "non publié"
    # Sans branche passée ni enregistrée : rien de non publié, comme avant.
    plain = (await client.get(f"/api/spaces/{space_id}/railmap")).json()
    assert not any(n["kind"] == "unpublished" for n in plain["nodes"])
    assert (await client.get(f"/api/spaces/{space_id}/commits/{sha}")).status_code == 404
    # Une branche qui n'est pas de l'espace est refusée.
    for route in (f"/api/spaces/{space_id}/railmap", f"/api/spaces/{space_id}/commits/{sha}"):
        refused = await client.get(route, params={"branch_id": str(uuid.uuid4())})
        assert refused.status_code == 404, route
        assert refused.json()["error"] == "branch_not_found"


async def test_railmap_non_admin_refuse(space: tuple[AsyncClient, str, str], app: FastAPI) -> None:
    await create_plain_user(app, "simple2@example.org", "mot-de-passe-simple")
    _, space_id, _ = space
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple2@example.org", "mot-de-passe-simple")
        assert (await second.get(f"/api/spaces/{space_id}/railmap")).status_code == 403


@pytest.fixture
async def user_client(
    space: tuple[AsyncClient, str, str], app: FastAPI
) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield second


async def test_non_admin_refus_403(
    user_client: AsyncClient, space: tuple[AsyncClient, str, str]
) -> None:
    _, space_id, _ = space
    assert (await user_client.get(f"/api/spaces/{space_id}/branches")).status_code == 403
    creation = await user_client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/x"}
    )
    assert creation.status_code == 403
    bid = uuid.uuid4()
    listing = await user_client.get(f"/api/spaces/{space_id}/branches/{bid}/versions")
    assert listing.status_code == 403
    tag = await user_client.post(
        f"/api/spaces/{space_id}/branches/{bid}/versions", json={"label": "X"}
    )
    assert tag.status_code == 403


async def test_base_adopte_une_branche_existante_sans_l_ecrire(
    space: tuple[AsyncClient, str, str], tmp_path: Path
) -> None:
    client, space_id, url = space
    # Une branche « docs » existe déjà sur la forge (tirée de la racine).
    _forge_branch(url, "docs", "main")
    before = _ref_sha(url, "refs/heads/docs")
    remote = (await client.get(f"/api/spaces/{space_id}/branches/remote")).json()
    assert remote["root"] == "main"
    assert {b["name"]: b["is_root"] for b in remote["branches"]} == {"docs": False, "main": True}
    base = await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "docs"})
    assert base.status_code == 201, base.text
    assert (base.json()["git_ref"], base.json()["label"]) == ("docs", "docs")
    # Adopter n'écrit rien sur la forge.
    assert _ref_sha(url, "refs/heads/docs") == before
    remote = (await client.get(f"/api/spaces/{space_id}/branches/remote")).json()
    assert {b["name"]: b["tracked"] for b in remote["branches"]}["docs"] is True
    # La fille se tire bien de la branche adoptée.
    child = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/fille"}
    )
    assert child.status_code == 201, child.text
    assert _ref_sha(url, "refs/heads/work/fille") == before


async def test_base_racine_adoptable(space: tuple[AsyncClient, str, str]) -> None:
    # Dépôt qui n'a que sa racine : elle se choisit comme base, sans écriture.
    client, space_id, url = space
    before = _ref_sha(url, "refs/heads/main")
    response = await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "main"})
    assert response.status_code == 201, response.text
    assert response.json()["git_ref"] == "main"
    assert _ref_sha(url, "refs/heads/main") == before
    recreate = await client.post(f"/api/spaces/{space_id}/branches/child", json={"new_ref": "main"})
    assert recreate.status_code == 409


async def test_base_branche_inconnue_ou_choix_ambigu(space: tuple[AsyncClient, str, str]) -> None:
    client, space_id, _ = space
    unknown = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"git_ref": "nulle-part"}
    )
    assert unknown.status_code == 404
    both = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"git_ref": "a", "new_ref": "b"}
    )
    assert both.status_code == 400
    assert "base_ref_required" in both.json()["error_args"]["fields"]


# --- Deux demandes qui se croisent (ticket 3923f0b7) ---------------------------------------


def _rival_insert_first(
    monkeypatch: pytest.MonkeyPatch, kind: str, git_ref: str, slug: str | None = None
) -> None:
    """Une autre demande enregistre sa branche juste avant la nôtre (entre le choix de
    l'identifiant interne et l'insertion) : la fenêtre de la course, rendue déterministe.
    `slug` : l'identifiant interne de la rivale (par défaut, celui que tire son nom)."""
    real = branches_api.db_create_branch
    done: list[bool] = []

    async def rival_then_real(conn: Any, space_id: uuid.UUID, *args: Any, **kwargs: Any) -> Any:
        if not done:
            done.append(True)
            await conn.execute(
                "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
                "VALUES ($1, $2, $3, $4, $2)",
                space_id,
                git_ref,
                slug or git_ref.replace("/", "-"),
                kind,
            )
        return await real(conn, space_id, *args, **kwargs)

    monkeypatch.setattr(branches_api, "db_create_branch", rival_then_real)


async def _branch_rows(app: FastAPI, space_id: str) -> list[tuple[str, str, str]]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT kind, slug, git_ref FROM space_branches WHERE space_id = $1 ORDER BY slug",
            uuid.UUID(space_id),
        )
    return [(r["kind"], r["slug"], r["git_ref"]) for r in rows]


@pytest.mark.parametrize("rival_ref", ["main", "autre"], ids=["meme-base", "autre-base"])
async def test_adopter_la_base_croisee_rend_la_base_existante(
    space: tuple[AsyncClient, str, str],
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    rival_ref: str,
) -> None:
    """Critères 1 et 2 : une autre demande a enregistré la base (la même ou une autre)
    pendant la nôtre ; une seule base, la réponse est la base existante avec
    `already_exists`, pas une erreur 500."""
    client, space_id, _ = space
    _rival_insert_first(monkeypatch, "base", rival_ref)
    response = await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "main"})
    assert response.status_code == 201, response.text
    assert response.json()["already_exists"] is True
    assert response.json()["git_ref"] == rival_ref
    assert await _branch_rows(app, space_id) == [("base", rival_ref, rival_ref)]


async def test_deux_filles_au_meme_identifiant_interne_existent_toutes_deux(
    space: tuple[AsyncClient, str, str], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : `feat-x` est enregistrée pendant la création de `feat/x` (même
    identifiant interne) ; les deux branches existent, sous deux identifiants."""
    client, space_id, _ = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "main"})
    _rival_insert_first(monkeypatch, "child", "feat-x")
    response = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "feat/x"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["git_ref"] == "feat/x" and "already_exists" not in response.json()
    assert await _branch_rows(app, space_id) == [
        ("child", "feat-x", "feat-x"),
        ("child", "feat-x-2", "feat/x"),
        ("base", "main", "main"),
    ]


async def test_meme_fille_croisee_sous_un_autre_identifiant_rend_le_rejeu(
    space: tuple[AsyncClient, str, str], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 90180136 (décision de Gael du 11/12/2026, index unique de la migration 0139) :
    l'autre demande a enregistré la même fille sous un autre identifiant interne (elle l'a
    choisi après une première insertion) ; une seule ligne pour `feat/x`, la réponse est
    le rejeu, jamais une seconde ligne."""
    client, space_id, _ = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "main"})
    _rival_insert_first(monkeypatch, "child", "feat/x", slug="feat-x-2")
    response = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "feat/x"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["already_exists"] is True
    assert response.json()["slug"] == "feat-x-2"
    assert await _branch_rows(app, space_id) == [
        ("child", "feat-x-2", "feat/x"),
        ("base", "main", "main"),
    ]


async def test_meme_fille_croisee_rend_le_rejeu(
    space: tuple[AsyncClient, str, str], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : la même fille est enregistrée par une autre demande pendant la nôtre ;
    une seule branche, la réponse est le rejeu."""
    client, space_id, _ = space
    await client.post(f"/api/spaces/{space_id}/branches/base", json={"git_ref": "main"})
    _rival_insert_first(monkeypatch, "child", "feat/x")
    response = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "feat/x"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["already_exists"] is True
    assert await _branch_rows(app, space_id) == [
        ("child", "feat-x", "feat/x"),
        ("base", "main", "main"),
    ]


# --- Une seule ligne par branche git (ticket 90180136, migration 0139) ----------------------

MIGRATION_0139 = (
    Path(__file__).parents[1]
    / "src/ossie_studio/db/migrations/0139_space_branches_unique_git_ref.sql"
).read_text(encoding="utf-8")


async def test_migration_0139_fusionne_les_doublons_sur_la_ligne_la_plus_ancienne(
    space: tuple[AsyncClient, str, str], app: FastAPI
) -> None:
    """Décision de Gael du 11/12/2026 : les doublons déjà en base sont fusionnés sur la
    ligne la plus ancienne. Ce qui pointait vers le doublon (brouillon, branche regardée)
    passe à la ligne gardée ; un brouillon en double emploi part avec le doublon. Une base
    reste la ligne gardée, même plus récente. Puis l'index refuse un nouveau doublon."""
    _client, space_id, _ = space
    sid = uuid.UUID(space_id)
    await create_plain_user(app, "ana@example.org", "motdepasse-solide-1")
    await create_plain_user(app, "bob@example.org", "motdepasse-solide-2")
    insert = (
        "INSERT INTO space_branches (space_id, label, slug, kind, git_ref, created_at) "
        "VALUES ($1, $2, $3, $4, $5, now() + make_interval(secs => $6)) RETURNING id"
    )
    draft = (
        "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
        "VALUES ((SELECT id FROM users WHERE email = $1), $2, $3, $4) RETURNING id"
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute("DROP INDEX uq_branch_space_git_ref")
        older_child_main = await conn.fetchval(insert, sid, "main", "main-1", "child", "main", 0)
        base = await conn.fetchval(insert, sid, "main", "main", "base", "main", 1)
        kept = await conn.fetchval(insert, sid, "feat/x", "feat-x", "child", "feat/x", 2)
        dup = await conn.fetchval(insert, sid, "feat/x", "feat-x-2", "child", "feat/x", 3)
        ana_draft = await conn.fetchval(draft, "ana@example.org", sid, dup, "a")
        bob_kept = await conn.fetchval(draft, "bob@example.org", sid, kept, "b")
        await conn.fetchval(draft, "bob@example.org", sid, dup, "c")
        await conn.execute(
            "INSERT INTO user_viewed_branch (user_id, space_id, branch_id) "
            "VALUES ((SELECT id FROM users WHERE email = 'ana@example.org'), $1, $2)",
            sid,
            older_child_main,
        )
        await conn.execute(MIGRATION_0139)
        branches = await conn.fetch(
            "SELECT id, slug FROM space_branches WHERE space_id = $1 ORDER BY slug", sid
        )
        drafts = await conn.fetch(
            "SELECT d.id, u.email, d.branch_id FROM drafts d JOIN users u ON u.id = d.user_id "
            "ORDER BY u.email"
        )
        viewed = await conn.fetchval("SELECT branch_id FROM user_viewed_branch")
        assert [(b["id"], b["slug"]) for b in branches] == [(kept, "feat-x"), (base, "main")]
        assert [(d["id"], d["email"], d["branch_id"]) for d in drafts] == [
            (ana_draft, "ana@example.org", kept),
            (bob_kept, "bob@example.org", kept),
        ]
        assert viewed == base
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(insert, sid, "feat/x", "feat-x-3", "child", "feat/x", 4)
