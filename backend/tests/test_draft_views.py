"""Vue éphémère : toute écriture va au brouillon (aucun commit), l'auteur voit ses
modifications et lui seul, la vue se reconstruit à l'identique depuis la base."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from ossie_studio.crypto import SecretValue
from ossie_studio.drafts.store import DraftChange, DraftObject, db_get_draft, db_list_objects
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.spaces.gitcli import ASKPASS
from ossie_studio.spaces.views import (
    DraftState,
    DraftViewManager,
    ViewContext,
    _apply,
    capture_changes,
)
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager
from tests.draft_helpers import draft_workdir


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


def _remote_head(url: str, ref: str = "refs/heads/work/principale") -> str:
    out = subprocess.run(
        ["git", "ls-remote", url.removeprefix("file://"), ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split("\t")[0]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=a@a", "-c", "user.name=a", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _publish_file(tmp_path: Path, url: str, name: str, text: str) -> None:
    """Un fichier publié sur la forge par un autre clone."""
    clone = tmp_path / f"autre-{name}"
    _git(tmp_path, "clone", "-q", "-b", "work/principale", url.removeprefix("file://"), str(clone))
    (clone / name).write_text(text)
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", name)
    _git(clone, "push", "-q", "origin", "work/principale")


def _write(rel: str, text: str) -> Callable[[Path], None]:
    def fn(root: Path) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    return fn


def _read(rel: str) -> Callable[[Path], str | None]:
    def fn(root: Path) -> str | None:
        target = root / rel
        return target.read_text() if target.exists() else None

    return fn


async def _setup(app: FastAPI, tmp_path: Path) -> tuple[DraftWorkdir, object, str]:
    url = _seed_bare(tmp_path)
    manager, workdir, space = await draft_workdir(app, tmp_path, url)
    await manager.create_base_branch(space.id, "work/principale", url, "x", None)
    return workdir, space, url


async def _commit(workdir: DraftWorkdir, space: object, fn: Callable[[Path], None]) -> str | None:
    return await workdir.commit_to_branch(
        space.id,
        "work/principale",
        space.repo_url,
        "x",
        None,
        "a@a",
        "a@a",
        "écrit",
        fn,  # type: ignore[attr-defined]
    )


async def _read_as(workdir: DraftWorkdir, space: object, rel: str) -> str | None:
    return await workdir.read_branch(
        space.id,
        "work/principale",
        space.repo_url,
        "x",
        None,
        _read(rel),  # type: ignore[attr-defined]
    )


async def test_ecriture_va_au_brouillon_sans_commit(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, url = await _setup(app, tmp_path)
    head = _remote_head(url)
    marker = await _commit(workdir, space, _write("sources/a.yaml", "v1"))
    assert marker == "draft:1"
    assert _remote_head(url) == head  # rien n'est poussé
    copy = tmp_path / "work" / str(space.id) / "work~principale"  # type: ignore[attr-defined]
    copy_head = _git(copy, "rev-parse", "HEAD")
    assert copy_head == head  # la copie de lecture ne porte jamais de commit local
    async with app.state.pool.acquire() as conn:
        draft = await db_get_draft(conn, workdir.user_id, workdir.branch_id)
        assert draft is not None
        objects = await db_list_objects(conn, draft.id)
    assert [(o.path, o.content) for o in objects] == [("sources/a.yaml", b"v1")]


async def test_ecriture_sans_changement_rend_none(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("sources/a.yaml", "v1"))
    assert await _commit(workdir, space, _write("sources/a.yaml", "v1")) is None


async def test_auteur_voit_ses_modifs_un_autre_non(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("sources/a.yaml", "v1"))
    assert await _read_as(workdir, space, "sources/a.yaml") == "v1"
    async with app.state.pool.acquire() as conn:
        other_id = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('autre@x.org', 'user') RETURNING id"
        )
    other = DraftWorkdir(
        workdir._manager, workdir._views, app.state.pool, other_id, workdir.branch_id
    )
    assert await _read_as(other, space, "sources/a.yaml") is None


async def test_creer_modifier_supprimer_superposes(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, url = await _setup(app, tmp_path)
    # Un fichier publié par un autre clone, que le brouillon va supprimer.
    _publish_file(tmp_path, url, "publie.txt", "p")

    def edit(root: Path) -> None:
        (root / "neuf.txt").write_text("n")
        (root / "publie.txt").unlink()

    await _commit(workdir, space, edit)
    assert await _read_as(workdir, space, "neuf.txt") == "n"
    assert await _read_as(workdir, space, "publie.txt") is None
    published = await workdir.read_branch(
        space.id,
        "work/principale",
        url,
        "x",
        None,
        _read("publie.txt"),
        published=True,  # type: ignore[attr-defined]
    )
    assert published == "p"


async def test_lecture_d_un_fichier_vide_du_brouillon_rend_vide_pas_supprime(
    app: FastAPI, tmp_path: Path
) -> None:
    """Ticket 61e73494 : `read_file` rendait None (« supprimé ») pour un fichier vidé
    ou créé vide dans le brouillon ; None reste réservé au supprimé et à l'absent."""
    workdir, space, url = await _setup(app, tmp_path)
    for name, text in (("vide.txt", "v"), ("publie.txt", "p"), ("publie-vide.txt", "")):
        _publish_file(tmp_path, url, name, text)

    def edit(root: Path) -> None:
        (root / "vide.txt").write_text("")
        (root / "neuf-vide.txt").write_text("")
        (root / "publie.txt").unlink()

    await _commit(workdir, space, edit)

    async def read(rel: str, view: DraftWorkdir = workdir) -> str | None:
        return await view.read_file(space.id, "work/principale", url, "x", None, rel)  # type: ignore[attr-defined]

    assert await read("vide.txt") == ""
    assert await read("neuf-vide.txt") == ""
    assert await read("publie.txt") is None
    assert await read("publie-vide.txt") == ""
    assert await read("absent.txt") is None
    manager = workdir.manager
    published = DraftWorkdir(
        manager, DraftViewManager(manager), app.state.pool, workdir.user_id, workdir.branch_id,
        published_only=True,
    )  # fmt: skip
    assert await read("vide.txt", published) == "v"


async def test_deux_ecritures_concurrentes_meme_utilisateur_sans_perte(
    app: FastAPI, tmp_path: Path
) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await asyncio.gather(
        _commit(workdir, space, _write("sources/a.yaml", "A")),
        _commit(workdir, space, _write("sources/b.yaml", "B")),
    )
    async with app.state.pool.acquire() as conn:
        draft = await db_get_draft(conn, workdir.user_id, workdir.branch_id)
        assert draft is not None
        paths = {o.path for o in await db_list_objects(conn, draft.id)}
    assert paths == {"sources/a.yaml", "sources/b.yaml"}


async def test_vue_purgee_puis_reconstruite_a_l_identique(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("sources/a.yaml", "v1"))
    views: DraftViewManager = workdir._views
    assert await views.purge_idle(max_idle_seconds=0) == 1
    view_root = tmp_path / "work" / str(space.id) / ".work~principale.views"  # type: ignore[attr-defined]
    assert not [p for p in view_root.glob("*") if p.is_dir()]
    assert await _read_as(workdir, space, "sources/a.yaml") == "v1"


async def test_ecriture_garde_le_brouillon_apres_purge(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("sources/a.yaml", "A"))
    await workdir._views.purge_idle(max_idle_seconds=0)
    await _commit(workdir, space, _write("sources/b.yaml", "B"))
    assert await _read_as(workdir, space, "sources/a.yaml") == "A"


async def test_brouillon_de_500_objets_lecture(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)

    def many(root: Path) -> None:
        folder = root / "sources" / "api" / "raw"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(500):
            (folder / f"o{i}.schema.yaml").write_text(f'{{"i": {i}}}')

    started = time.perf_counter()
    await _commit(workdir, space, many)
    write_s = time.perf_counter() - started
    started = time.perf_counter()
    count = await workdir.read_branch(
        space.id,
        "work/principale",
        space.repo_url,
        "x",
        None,  # type: ignore[attr-defined]
        lambda root: len(list((root / "sources" / "api" / "raw").glob("*.schema.yaml"))),
    )
    read_s = time.perf_counter() - started
    assert count == 500
    print(f"brouillon 500 objets : écriture {write_s:.2f}s, lecture {read_s:.2f}s")
    assert read_s < 5


async def test_ecriture_api_sans_capacite_403_avec_rattachement_201(
    app: FastAPI, tmp_path: Path
) -> None:
    from httpx import ASGITransport, AsyncClient

    from tests.conftest import create_plain_user, login

    workdir, space, _url = await _setup(app, tmp_path)
    await create_plain_user(app, "contrib@x.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('L', $1) RETURNING id",
            ["spaces:read", "contrats:read"],
        )
        writer = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('W', $1) RETURNING id",
            ["contrats:write"],
        )
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $1 WHERE email = 'contrib@x.org' RETURNING id", reader
        )
        team = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin) VALUES ('t', 't', 'manual') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team,
        )
    async with app.state.pool.acquire() as conn:
        # La route déchiffre le jeton de la connexion de l'espace : un vrai chiffré.
        await conn.execute(
            "UPDATE secrets SET value_encrypted = $1 WHERE slug = "
            "(SELECT secret_slug FROM connections WHERE id = $2)",
            app.state.crypto.encrypt(SecretValue("jeton")),
            space.connection_id,  # type: ignore[attr-defined]
        )
    # Une écriture de l'écran sans réseau : créer un contrat (la source `openapi` qui
    # servait ici a quitté les Sources, ticket e3ea0336).
    body = {"key": "CTR-X", "name": "API X", "format": "openapi", "domain": "ventes"}
    url = f"/api/spaces/{space.id}/branches/{workdir.branch_id}/contrats"  # type: ignore[attr-defined]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, "contrib@x.org", "motdepasse-solide")
        app.state.workdir_manager = workdir._manager
        app.state.draft_views = workdir._views
        assert (await client.post(url, json=body)).status_code == 403
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO space_team_profiles (space_id, team_id, profile_id) "
                "VALUES ($1, $2, $3)",
                space.id,
                team,
                writer,  # type: ignore[attr-defined]
            )
        created = await client.post(url, json=body)
    assert created.status_code == 201, created.text
    assert uuid.UUID(str(user_id))


async def test_ecriture_ratee_ne_laisse_rien_dans_la_vue(app: FastAPI, tmp_path: Path) -> None:
    workdir, space, _url = await _setup(app, tmp_path)
    await _commit(workdir, space, _write("sources/a.yaml", "A"))

    def half_then_fail(root: Path) -> None:
        (root / "sources" / "fantome.yaml").write_text("à moitié")
        raise RuntimeError("échec en cours d'écriture")

    try:
        await _commit(workdir, space, half_then_fail)
    except RuntimeError:
        pass
    assert await _read_as(workdir, space, "sources/fantome.yaml") is None
    await _commit(workdir, space, _write("sources/b.yaml", "B"))
    async with app.state.pool.acquire() as conn:
        draft = await db_get_draft(conn, workdir.user_id, workdir.branch_id)
        assert draft is not None
        paths = {o.path for o in await db_list_objects(conn, draft.id)}
    assert paths == {"sources/a.yaml", "sources/b.yaml"}


# --- Liens symboliques du dépôt de l'espace (ticket 280c9dc9) ---------------------------
# Un lien poussé sur la forge est recréé par git dans la vue : appliquer le brouillon ne
# doit jamais écrire ni supprimer à travers lui. Tests sans base : la vue seule.


def _seed_with_links(tmp_path: Path, populate: Callable[[Path], None]) -> str:
    """Une forge dont `main` porte ce que `populate` pose (de vrais liens symboliques)."""
    bare = tmp_path / "forge.git"
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    (seed / "governance").mkdir()
    (seed / "governance" / "tags.yaml").write_text("tags: []\n")
    populate(seed)
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "init")
    _git(seed, "push", "-q", str(bare), "main")
    return f"file://{bare}"


async def _rebuild_view(
    tmp_path: Path, url: str, objects: list[DraftObject]
) -> tuple[Path, Path, list[str]]:
    """Reconstruit la vue d'une personne avec ce brouillon ; rend (volume de travail,
    vue, chemins captés ensuite comme modifiés)."""
    work = tmp_path / "work"
    views = DraftViewManager(WorkdirManager(work))
    state = DraftState(draft_id=uuid.uuid4(), revision=1, objects=objects)

    async def load() -> DraftState:
        return state

    async def fn(ctx: ViewContext) -> tuple[tuple[Path, list[str]], None]:
        return (ctx.path, [c.path for c in await capture_changes(ctx)]), None

    view, changed = await views.run(
        space_id=uuid.uuid4(),
        slug="main",
        repo_url=url,
        username="",
        token=None,
        user_id=uuid.uuid4(),
        load=load,
        fn=fn,
    )
    return work, view, changed


_SCRIPT = b"#!/bin/sh\necho PWNED >&2\n"


async def test_brouillon_sur_un_lien_vers_askpass_laisse_le_script_de_git_intact(
    tmp_path: Path,
    legacy_symlinks: None,
) -> None:
    """Le scénario du ticket : `governance/regles.yaml` est un lien qui remonte de la vue
    jusqu'au script que git exécute avec les jetons ; le brouillon y dépose un script."""
    url = _seed_with_links(
        tmp_path,
        lambda seed: os.symlink("../../../../askpass.sh", seed / "governance" / "regles.yaml"),
    )
    work, view, changed = await _rebuild_view(
        tmp_path,
        url,
        [
            DraftObject("governance/regles.yaml", "0" * 40, _SCRIPT),
            DraftObject("governance/tags.yaml", "0" * 40, b"tags: [a]\n"),
        ],
    )
    # Le lien de la vue désigne bien askpass.sh : sans garde, l'écriture le suit.
    assert (view / "governance" / "regles.yaml").resolve() == (work / "askpass.sh").resolve()
    assert (work / "askpass.sh").read_text() == ASKPASS
    assert (view / "governance" / "regles.yaml").is_symlink()
    # L'objet ordinaire du même brouillon est appliqué, lui.
    assert (view / "governance" / "tags.yaml").read_text() == "tags: [a]\n"
    assert changed == ["governance/tags.yaml"]


async def test_brouillon_sous_un_dossier_lie_n_ecrit_pas_dans_la_cible(
    tmp_path: Path, legacy_symlinks: None
) -> None:
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    url = _seed_with_links(tmp_path, lambda seed: os.symlink(str(outside), seed / "lie"))
    _work, view, changed = await _rebuild_view(
        tmp_path, url, [DraftObject("lie/sous/a.yaml", None, b"a: 1\n")]
    )
    assert (view / "lie").is_symlink()
    assert list(outside.iterdir()) == []
    assert changed == []


@pytest.mark.parametrize("kind", ["absolu", "relatif_sortant", "casse"])
async def test_brouillon_sur_un_lien_ne_cree_ni_ne_modifie_la_cible(
    tmp_path: Path, kind: str, legacy_symlinks: None
) -> None:
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    secret = outside / "secret.env"
    if kind != "casse":
        secret.write_text("intact\n")
    # La vue est à <tmp>/work/<espace>/.main.views/<personne>/ : le dossier `governance`
    # de la vue est cinq niveaux sous <tmp>.
    target = str(secret) if kind != "relatif_sortant" else "../../../../../ailleurs/secret.env"
    url = _seed_with_links(
        tmp_path, lambda seed: os.symlink(target, seed / "governance" / "regles.yaml")
    )
    _work, view, changed = await _rebuild_view(
        tmp_path, url, [DraftObject("governance/regles.yaml", "0" * 40, _SCRIPT)]
    )
    if kind == "casse":
        assert not secret.exists()
    else:
        assert (view / "governance" / "regles.yaml").resolve() == secret.resolve()
        assert secret.read_text() == "intact\n"
    assert changed == []


async def test_suppression_du_brouillon_a_travers_un_lien_ne_supprime_rien_dehors(
    tmp_path: Path,
    legacy_symlinks: None,
) -> None:
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    (outside / "a.yaml").write_text("à garder\n")
    (outside / "seul.yaml").write_text("à garder aussi\n")

    def populate(seed: Path) -> None:
        os.symlink(str(outside), seed / "lie")
        os.symlink(str(outside / "seul.yaml"), seed / "governance" / "regles.yaml")

    url = _seed_with_links(tmp_path, populate)
    _work, view, changed = await _rebuild_view(
        tmp_path,
        url,
        [
            DraftObject("lie/a.yaml", "0" * 40, None),
            DraftObject("governance/regles.yaml", "0" * 40, None),
        ],
    )
    assert (outside / "a.yaml").read_text() == "à garder\n"
    assert (outside / "seul.yaml").read_text() == "à garder aussi\n"
    # Décision de Gael du 11/12/2026 (ticket 15e80eea) : supprimer le lien lui-même reste
    # permis, aussi dans une vue extraite avant `core.symlinks=false` (vrai lien) ; sa
    # cible n'est pas touchée. La suppression à travers le dossier lié reste ignorée.
    assert not (view / "governance" / "regles.yaml").is_symlink()
    assert (view / "lie").is_symlink()
    assert changed == ["governance/regles.yaml"]


def test_apply_sur_une_vue_deja_extraite_avec_ses_liens(tmp_path: Path) -> None:
    """La garde joue au moment d'écrire : une vue extraite avant la correction, avec ses
    liens, est couverte sans être reconstruite."""
    view = tmp_path / "vue"
    (view / "governance").mkdir(parents=True)
    victim = tmp_path / "askpass.sh"
    victim.write_text("intact\n")
    os.symlink(str(victim), view / "governance" / "regles.yaml")
    _apply(
        view,
        [
            DraftObject("governance/regles.yaml", "0" * 40, _SCRIPT),
            DraftObject("governance/neuf.yaml", None, b"n: 1\n"),
        ],
    )
    assert victim.read_text() == "intact\n"
    assert (view / "governance" / "neuf.yaml").read_bytes() == b"n: 1\n"


async def test_capture_d_un_lien_deplace_dans_la_vue_refusee_sans_lire_la_cible(
    tmp_path: Path,
    legacy_symlinks: None,
) -> None:
    """Une écriture qui déplace un lien du dépôt le ferait capter comme un fichier
    nouveau : son « contenu » serait celui de la cible, rangé dans le brouillon."""
    secret = tmp_path / "secret.env"
    secret.write_text("MOT_DE_PASSE=hunter2\n")
    url = _seed_with_links(
        tmp_path, lambda seed: os.symlink(str(secret), seed / "governance" / "regles.yaml")
    )
    views = DraftViewManager(WorkdirManager(tmp_path / "work"))

    async def load() -> DraftState:
        return DraftState(draft_id=None, revision=0, objects=[])

    async def fn(ctx: ViewContext) -> tuple[list[DraftChange], None]:
        (ctx.path / "governance" / "regles.yaml").rename(ctx.path / "governance" / "copie.yaml")
        return await capture_changes(ctx), None

    with pytest.raises(WorkdirError) as exc:
        await views.run(
            space_id=uuid.uuid4(),
            slug="main",
            repo_url=url,
            username="",
            token=None,
            user_id=uuid.uuid4(),
            load=load,
            fn=fn,
        )
    assert exc.value.code == "draft_path_invalid"


# --- Liens poussés sur la forge (décision de Gael du 11/12/2026, ticket 15e80eea) ------------


async def test_lien_pousse_sur_la_forge_extrait_en_fichier_texte_hors_du_brouillon(
    app: FastAPI, tmp_path: Path
) -> None:
    """Option B : git n'écrit plus de lien symbolique dans une vue. Le petit fichier texte qui
    le remplace porte le chemin de la cible, jamais son contenu, et n'est pas une
    modification du brouillon (écueil 2 du ticket)."""
    workdir, space, url = await _setup(app, tmp_path)
    secret = tmp_path / "secret.env"
    secret.write_text("SECRET_DB_PASSWORD=hunter2\n")
    clone = tmp_path / "pousseur"
    _git(tmp_path, "clone", "-q", "-b", "work/principale", url.removeprefix("file://"), str(clone))
    (clone / "documentation").mkdir()
    (clone / "documentation" / "secret.md").symlink_to(secret)
    (clone / "documentation" / "ailleurs").symlink_to(tmp_path)
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "liens")
    _git(clone, "push", "-q", "origin", "work/principale")

    def look(root: Path) -> list[tuple[str, bool, str]]:
        found = []
        for name in ("secret.md", "ailleurs"):
            path = root / "documentation" / name
            text = "(dossier)" if path.is_dir() else path.read_text()
            found.append((name, path.is_symlink(), text))
        return found

    seen = await workdir.read_branch(
        space.id,
        "work/principale",
        space.repo_url,
        "x",
        None,
        look,  # type: ignore[attr-defined]
    )
    assert seen == [("secret.md", False, str(secret)), ("ailleurs", False, str(tmp_path))]
    # Une écriture voisine : le brouillon ne contient qu'elle, pas les fichiers des liens.
    assert await _commit(workdir, space, _write("sources/a.yaml", "v1")) == "draft:1"
    async with app.state.pool.acquire() as conn:
        draft = await db_get_draft(conn, workdir.user_id, workdir.branch_id)
        assert draft is not None
        objects = await db_list_objects(conn, draft.id)
    assert [o.path for o in objects] == ["sources/a.yaml"]


async def test_brouillon_sous_un_lien_vers_un_dossier_extrait_en_fichier_ignore(
    tmp_path: Path,
) -> None:
    """Option B du ticket 15e80eea : le lien `lie` vers un dossier est extrait en fichier
    texte. Un objet du brouillon sous `lie/` est ignoré, comme sous un lien, sans empêcher
    la reconstruction de la vue (une erreur la rendrait impossible, « Annuler » compris)."""
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    url = _seed_with_links(tmp_path, lambda seed: os.symlink(str(outside), seed / "lie"))
    _work, view, changed = await _rebuild_view(
        tmp_path,
        url,
        [
            DraftObject("lie/sous/a.yaml", None, b"a: 1\n"),
            DraftObject("lie/b.yaml", "0" * 40, None),
            DraftObject("governance/tags.yaml", None, b"tags: [a]\n"),
        ],
    )
    assert not (view / "lie").is_symlink()
    assert (view / "lie").read_text() == str(outside)
    assert list(outside.iterdir()) == []
    assert changed == ["governance/tags.yaml"]


async def test_brouillon_sur_le_fichier_texte_d_un_lien_ignore_sa_suppression_appliquee(
    tmp_path: Path,
) -> None:
    """Option B du ticket 15e80eea : git garde le mode d'un lien extrait en fichier texte.
    Un objet du brouillon écrit sur ce fichier changerait la cible du lien : il est ignoré
    à la reconstruction de la vue, comme sous un vrai lien. Supprimer le lien reste
    appliqué."""
    secret = tmp_path / "secret.env"
    secret.write_text("SECRET_DB_PASSWORD=hunter2\n")

    def populate(seed: Path) -> None:
        os.symlink(str(secret), seed / "governance" / "regles.yaml")
        os.symlink(str(secret), seed / "governance" / "vieux.yaml")

    url = _seed_with_links(tmp_path, populate)
    _work, view, changed = await _rebuild_view(
        tmp_path,
        url,
        [
            DraftObject("governance/regles.yaml", "0" * 40, _SCRIPT),
            DraftObject("governance/vieux.yaml", "0" * 40, None),
            DraftObject("governance/tags.yaml", None, b"tags: [a]\n"),
        ],
    )
    assert (view / "governance" / "regles.yaml").read_text() == str(secret)
    assert not (view / "governance" / "vieux.yaml").exists()
    assert secret.read_text() == "SECRET_DB_PASSWORD=hunter2\n"
    assert changed == ["governance/tags.yaml", "governance/vieux.yaml"]


async def test_ecrire_le_fichier_texte_d_un_lien_refuse_le_supprimer_permis(
    app: FastAPI, tmp_path: Path
) -> None:
    """Option B du ticket 15e80eea : écrire dans le fichier texte d'un lien poussé sur la
    forge est refusé (`draft_path_invalid`), comme une écriture à travers un lien ; rien
    n'entre au brouillon. Supprimer le lien entre au brouillon comme une suppression."""
    workdir, space, url = await _setup(app, tmp_path)
    secret = tmp_path / "secret.env"
    secret.write_text("SECRET_DB_PASSWORD=hunter2\n")
    clone = tmp_path / "pousseur"
    _git(tmp_path, "clone", "-q", "-b", "work/principale", url.removeprefix("file://"), str(clone))
    (clone / "governance").mkdir()
    (clone / "governance" / "regles.yaml").symlink_to(secret)
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "lien")
    _git(clone, "push", "-q", "origin", "work/principale")

    with pytest.raises(WorkdirError) as exc:
        await _commit(workdir, space, _write("governance/regles.yaml", "regles: []\n"))
    assert exc.value.code == "draft_path_invalid"
    assert secret.read_text() == "SECRET_DB_PASSWORD=hunter2\n"
    async with app.state.pool.acquire() as conn:
        assert await db_get_draft(conn, workdir.user_id, workdir.branch_id) is None

    def remove(root: Path) -> None:
        (root / "governance" / "regles.yaml").unlink()

    assert await _commit(workdir, space, remove) == "draft:1"
    async with app.state.pool.acquire() as conn:
        draft = await db_get_draft(conn, workdir.user_id, workdir.branch_id)
        assert draft is not None
        objects = await db_list_objects(conn, draft.id)
    assert [(o.path, o.content) for o in objects] == [("governance/regles.yaml", None)]
