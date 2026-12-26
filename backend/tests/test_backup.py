"""Sauvegarde de l'instance (epic 83f763af, ticket 4bd30611).

Exemples inventés : une librairie en ligne (espace « Librairie », source « catalogue »)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.backup.archive import (
    BACKUP_LOCK_KEY,
    KEY_CHECK_LABEL,
    MANIFEST,
    SIGNATURE_LABEL,
    Backup,
    key_check,
    manifest_signature,
    signature_matches,
    signed_manifest,
)
from ossie_studio.backup.gate import git_gate
from ossie_studio.backup.tables import (
    STRUCTURE_ONLY,
    broken_exclusions,
    db_foreign_keys,
    db_list_tables,
)
from ossie_studio.config import Settings
from ossie_studio.spaces.gitcli import run_git
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    TEST_MASTER_KEY,
    TEST_SESSION_SECRET,
    bootstrap_admin,
    create_plain_user,
    login,
)
from tests.space_connection_helpers import insert_space

BACKUP = "/api/admin/backup"


# --- Préparation -----------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Librairie",
        "GIT_AUTHOR_EMAIL": "librairie@example.com",
        "GIT_COMMITTER_NAME": "Librairie",
        "GIT_COMMITTER_EMAIL": "librairie@example.com",
    }
    out = subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _commit(repo: Path, name: str, text: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"ajout {name}")
    return _git(repo, "rev-parse", "HEAD")


async def _space(conn: asyncpg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted) "
        "VALUES ('forge-librairie', 'Forge', 'github', '\\x00')"
    )
    connection = await conn.fetchval(
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
        "VALUES ('Forge', 'forge', 'github', 'https://forge.example.com', 'forge-librairie', "
        "'librairie', 'valid') RETURNING id"
    )
    space = await insert_space(
        conn,
        name="Librairie",
        like=connection,
        repo_url="https://forge.example.com/acme/librairie",
    )
    branch = await conn.fetchval(
        "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
        "VALUES ($1, 'Principale', 'main', 'base', 'main') RETURNING id",
        space,
    )
    return space, branch


def _repo(work: Path, space: uuid.UUID) -> Path:
    repo = work / str(space) / "main"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    return repo


async def _admin(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)


class Archive:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        self.manifest: dict[str, Any] = json.loads(self.zip.read(MANIFEST))

    def table(self, name: str) -> dict[str, Any]:
        return next(t for t in self.manifest["tables"] if t["name"] == name)

    def rows(self, name: str) -> str:
        return self.zip.read(f"base/{name}.copy").decode("utf-8")

    def tar(self, volume: str) -> tarfile.TarFile:
        return tarfile.open(fileobj=io.BytesIO(self.zip.read(f"volumes/{volume}.tar")))


async def _collect(backup: Backup) -> Archive:
    data = b"".join([chunk async for chunk in backup.stream()])
    return Archive(data)


# --- Tables à structure seule ----------------------------------------------------------


async def test_une_table_videe_n_est_referencee_que_par_des_tables_videes(app: FastAPI) -> None:
    """Piège 2, sur le schéma réel : une migration future qui ferait référencer une table
    vidée par une table gardée casserait la restauration ; ce test la signale."""
    async with app.state.pool.acquire() as conn:
        assert broken_exclusions(await db_foreign_keys(conn)) == []
        names = {t.name for t in await db_list_tables(conn)}
    # Une table renommée ou supprimée doit sortir de la liste, pas y rester pour rien.
    assert set(STRUCTURE_ONLY) <= names
    # La règle elle-même : une table gardée qui référence une table vidée est signalée.
    assert broken_exclusions([("drafts", "doc_index_view")]) == [("drafts", "doc_index_view")]
    assert broken_exclusions([("doc_index_file", "doc_index_view")]) == []


# --- Archive complète ------------------------------------------------------------------


async def test_archive_complete_contenu_manifeste_et_audit(
    app: FastAPI, client: AsyncClient, settings: Settings
) -> None:
    """Critères 1, 2 et 5 ; piège 3 sur le serveur PostgreSQL 16 du banc ; pièges 7, 9, 17."""
    await _admin(client)
    work = settings.work_volume_path
    async with app.state.pool.acquire() as conn:
        space, branch = await _space(conn)
        admin_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", ADMIN_EMAIL)
        # Un brouillon non publié.
        draft = await conn.fetchval(
            "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
            "VALUES ($1, $2, $3, 'c0ffee') RETURNING id",
            admin_id,
            space,
            branch,
        )
        await conn.execute(
            "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
            "VALUES ($1, 'livres/roman.yaml', NULL, $2)",
            draft,
            b"titre: Le roman de la librairie\n",
        )
        # Le compteur d'identifiants tiré à 42.
        await conn.execute(
            "INSERT INTO key_counters (space_id, name, value) VALUES ($1, 'livre', 42)", space
        )
        # Deux collectes : la seconde a modifié un objet, la version d'avant est gardée.
        await conn.execute(
            "INSERT INTO raw_collections (space_id, source_slug, source_head, modified) "
            "VALUES ($1, 'catalogue', 'tete-2', 1)",
            space,
        )
        await conn.execute(
            "INSERT INTO raw_objects (space_id, source_slug, path, content, checksum, state, "
            "previous_content, previous_checksum) VALUES ($1, 'catalogue', 'schemas/livre.json', "
            "'collecte-deux', 'c2', 'modified', 'collecte-une', 'c1')",
            space,
        )
        # Un index dérivé, qui ne doit pas partir.
        await conn.execute(
            "INSERT INTO doc_index_content (space_id, path, blob, indexer_version) "
            "VALUES ($1, 'livres/roman.yaml', 'blob-index-derive', 1)",
            space,
        )
        await conn.execute(
            "INSERT INTO signup_settings (id, public_url) "
            "VALUES (1, 'https://librairie.example.com') "
            "ON CONFLICT (id) DO UPDATE SET public_url = excluded.public_url"
        )
    # Le volume de travail : un dépôt avec un crochet exécutable et un lien, une vue de
    # brouillon (worktree), un verrou laissé par git.
    repo = _repo(work, space)
    commit = _commit(repo, "catalogue.yaml", "livres: []\n")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o755)
    (repo / "lien-catalogue").symlink_to("catalogue.yaml")
    (repo / ".git" / "index.lock").write_text("")
    view = work / str(space) / ".main.views" / str(admin_id)
    _git(repo, "worktree", "add", "-q", "--detach", str(view), "HEAD")
    # Un cliché exposé (volume par défaut : `.cliches` du volume de travail).
    snapshot_id = str(uuid.uuid4())
    snapshots = work / ".cliches"
    (snapshots / "index").mkdir(parents=True)
    (snapshots / "index" / f"{snapshot_id}.json").write_text('{"id": "cliche"}')
    (snapshots / f"{snapshot_id}.png").write_bytes(b"\x89PNG-cliche")
    (snapshots / "tmp").mkdir()
    (snapshots / "tmp" / "en-cours.png").write_bytes(b"partiel")

    response = await client.post(BACKUP)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="ossie-sauvegarde-')
    assert response.headers["x-accel-buffering"] == "no"
    archive = Archive(response.content)

    # Critère 5 : le zip s'ouvre et se vérifie ; le manifeste est la dernière entrée.
    assert archive.zip.testzip() is None
    names = archive.zip.namelist()
    assert names[-1] == MANIFEST
    path = settings.sources_volume_path.parent / "archive.zip"
    path.write_bytes(response.content)
    if shutil.which("unzip"):
        await asyncio.to_thread(subprocess.run, ["unzip", "-tq", str(path)], check=True)

    manifest = archive.manifest
    # Piège 3 : lue par COPY sur le serveur 16 du banc, sans client PostgreSQL.
    assert manifest["database"]["server_version_num"] >= 160000
    assert manifest["database"]["schema_version"] > 0
    assert manifest["database"]["encoding"] == "UTF8"

    # Critère 1 : comptes, compteur, brouillon, données brutes et collectes.
    assert ADMIN_EMAIL in archive.rows("users")
    assert "\tlivre\t42\t" in archive.rows("key_counters")
    assert "livres/roman.yaml" in archive.rows("draft_objects")
    raw = archive.rows("raw_objects")
    assert "collecte-deux" in raw and "collecte-une" in raw
    assert "tete-2" in archive.rows("raw_collections")
    assert archive.table("key_counters")["rows"] == 1
    assert "schema_migrations" in {t["name"] for t in manifest["tables"]}
    # … et la structure SANS contenu des index et journaux.
    for name in STRUCTURE_ONLY:
        table = archive.table(name)
        assert table["mode"] == "structure" and table["rows"] == 0 and table["columns"]
        assert f"base/{name}.copy" not in names
    assert set(manifest["structure_only"]) == set(STRUCTURE_ONLY)

    # Piège 4 : la valeur courante des séquences.
    sequences = {s["name"]: s for s in manifest["sequences"]}
    assert sequences["audit_log_id_seq"]["last_value"] >= 1

    # Empreintes de chaque partie (piège 10).
    for table in manifest["tables"]:
        if table["mode"] == "full":
            data = archive.zip.read(table["entry"])
            assert hashlib.sha256(data).hexdigest() == table["sha256"]
            assert len(data) == table["bytes"]
    for volume in manifest["volumes"]:
        data = archive.zip.read(volume["entry"])
        assert hashlib.sha256(data).hexdigest() == volume["sha256"]

    # Le volume de travail, en tar : droits et liens gardés (piège 7), ni verrou (piège 6),
    # ni vue de brouillon, ni clichés (leur propre partie).
    work_tar = archive.tar("work")
    members = {m.name: m for m in work_tar.getmembers()}
    prefix = f"{space}/main"
    assert f"{prefix}/.git/HEAD" in members
    assert members[f"{prefix}/.git/hooks/pre-commit"].mode & stat.S_IXUSR
    link = members[f"{prefix}/lien-catalogue"]
    assert link.issym() and link.linkname == "catalogue.yaml"
    assert not any(n.endswith(".lock") for n in members)
    assert not any(".views/" in n for n in members)
    assert not any(n.startswith(".cliches") for n in members)
    work_volume = next(v for v in manifest["volumes"] if v["name"] == "work")
    assert work_volume["skipped_locks"] == 1
    assert {"path": f"{prefix}/catalogue.yaml", "size": 11} in work_volume["files"]
    # Le dépôt copié est utilisable : son commit se relit.
    extracted = settings.sources_volume_path.parent / "extrait"
    work_tar.extractall(extracted, filter="tar")
    assert _git(extracted / prefix, "rev-parse", "HEAD") == commit

    # Le cliché : l'index avant l'image, sans les écritures en cours.
    snapshot_names = [m.name for m in archive.tar("snapshots").getmembers()]
    assert snapshot_names.index(f"index/{snapshot_id}.json") < snapshot_names.index(
        f"{snapshot_id}.png"
    )
    assert not any(n.startswith("tmp") for n in snapshot_names)

    # Piège 9 : l'empreinte de la clé maîtresse, un HMAC, jamais la clé.
    assert manifest["key_check"]["value"] == key_check(bytes.fromhex(TEST_MASTER_KEY))
    assert manifest["key_check"]["label"] == KEY_CHECK_LABEL.decode()
    # Ticket bc33ae6b : le manifeste entier est signé avec la clé maîtresse.
    assert manifest["signature"] == {
        "algorithm": "HMAC-SHA256",
        "label": SIGNATURE_LABEL.decode(),
        "value": manifest_signature(manifest, bytes.fromhex(TEST_MASTER_KEY)),
    }
    assert signature_matches(manifest, bytes.fromhex(TEST_MASTER_KEY))
    # Piège 17 : l'adresse publique est signalée.
    assert manifest["to_review_after_restore"]["public_url"] == "https://librairie.example.com"

    # Critère 2 : aucun secret de la configuration dans le contenu décompressé.
    unpacked = b"".join(archive.zip.read(n) for n in names)
    for tar_name in ("work", "snapshots"):
        tar = archive.tar(tar_name)
        for member in tar.getmembers():
            handle = tar.extractfile(member)
            if handle is not None:
                unpacked += handle.read()
    for secret in (TEST_MASTER_KEY, TEST_SESSION_SECRET, settings.database_url):
        assert secret.encode() not in unpacked
    # Le mot de passe de la base du banc est un mot courant, présent dans des textes de
    # l'application : cherché seul seulement quand il a la forme d'un vrai mot de passe.
    password = urlsplit(settings.database_url).password or ""
    if len(password) >= 16:
        assert password.encode() not in unpacked
    assert bytes.fromhex(TEST_MASTER_KEY) not in unpacked
    assert b"blob-index-derive" not in unpacked

    # Critère 4 : une ligne au journal d'audit, avec la taille, écrite à la fin.
    row = None
    for _ in range(50):
        async with app.state.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT actor_id, action, object_id, detail FROM audit_log "
                "WHERE object_type = 'backup'"
            )
        if row is not None:
            break
        await asyncio.sleep(0.1)
    assert row is not None
    assert row["actor_id"] == admin_id and row["action"] == "created"
    assert row["object_id"] in disposition
    assert row["detail"] == {"size_bytes": len(response.content), "complete": True}


# --- Droits ----------------------------------------------------------------------------


async def test_sans_la_capacite_403_avec_elle_le_telechargement(
    app: FastAPI, client: AsyncClient
) -> None:
    """Critère 4."""
    assert (await client.post(BACKUP)).status_code == 401
    await bootstrap_admin(client)
    await create_plain_user(app, "vendeur@example.com", "motdepasse-solide")
    await login(client, "vendeur@example.com", "motdepasse-solide")
    assert (await client.post(BACKUP)).status_code == 403
    assert (await client.get(f"{BACKUP}/status")).status_code == 403
    # Un profil qui la reçoit explicitement, sans être administrateur.
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('Sauvegardes', $1) RETURNING id",
            ["backup:admin"],
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'vendeur@example.com'", profile
        )
    assert (await client.get(f"{BACKUP}/status")).json() == {"running": False}
    response = await client.post(BACKUP)
    assert response.status_code == 200
    assert Archive(response.content).manifest["format"] == "ossie-sauvegarde"


# --- Deux sauvegardes en même temps ----------------------------------------------------


async def test_une_seconde_sauvegarde_est_refusee_tant_que_la_premiere_tourne(
    app: FastAPI, client: AsyncClient, settings: Settings
) -> None:
    """Pièges 13 et 14 : le verrou est un verrou consultatif PostgreSQL, vu de toute
    connexion — donc de tout processus du backend."""
    await _admin(client)
    other = await asyncpg.connect(settings.asyncpg_dsn())
    try:
        assert await other.fetchval("SELECT pg_try_advisory_lock($1)", BACKUP_LOCK_KEY)
        assert (await client.get(f"{BACKUP}/status")).json() == {"running": True}
        refused = await client.post(BACKUP)
        assert refused.status_code == 409
        assert refused.json()["error"] == "backup_in_progress"
    finally:
        await other.close()
    assert (await client.get(f"{BACKUP}/status")).json() == {"running": False}

    # Deux sauvegardes lancées ensemble : la seconde est refusée, la première va au bout.
    first = await Backup.begin(settings)
    try:
        assert (await client.post(BACKUP)).status_code == 409
    finally:
        archive = await _collect(first)
    assert archive.manifest["format"] == "ossie-sauvegarde"
    assert (await client.get(f"{BACKUP}/status")).json() == {"running": False}


# --- Cohérence entre la base et les volumes --------------------------------------------


async def test_la_base_est_lue_avant_les_volumes(app: FastAPI, settings: Settings) -> None:
    """Piège 5 : tout commit que la base sauvegardée cite est dans le dépôt sauvegardé.
    Ce qui change après l'instantané (commit, ligne) est absent de la base archivée ;
    le dépôt, copié ensuite, peut être en avance, jamais en retard."""
    work = settings.work_volume_path
    async with app.state.pool.acquire() as conn:
        space, branch = await _space(conn)
        user = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('libraire@example.com', 'user') RETURNING id"
        )
    repo = _repo(work, space)
    first = _commit(repo, "catalogue.yaml", "livres: []\n")
    async with app.state.pool.acquire() as conn:
        draft = await conn.fetchval(
            "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
            "VALUES ($1, $2, $3, $4) RETURNING id",
            user,
            space,
            branch,
            first,
        )
    later: dict[str, str] = {}

    async def after_snapshot() -> None:
        # Pendant la sauvegarde, après l'instantané : un commit par git, et la base le cite.
        (repo / "catalogue.yaml").write_text("livres: [roman]\n")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(repo)}
        await run_git(["commit", "-q", "-am", "roman"], repo, env)
        later["sha"] = _git(repo, "rev-parse", "HEAD")
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "UPDATE drafts SET base_commit = $1 WHERE id = $2", later["sha"], draft
            )
            await conn.execute(
                "INSERT INTO users (email, role) VALUES ('tardif@example.com', 'user')"
            )

    backup = await Backup.begin(settings, after_snapshot=after_snapshot)
    archive = await _collect(backup)
    drafts = archive.rows("drafts")
    assert first in drafts and later["sha"] not in drafts
    assert "tardif@example.com" not in archive.rows("users")
    extracted = settings.sources_volume_path.parent / "extrait"
    archive.tar("work").extractall(extracted, filter="tar")
    copy = extracted / str(space) / "main"
    # Le commit cité par la base archivée est là, et celui d'après aussi.
    _git(copy, "cat-file", "-e", f"{first}^{{commit}}")
    _git(copy, "cat-file", "-e", f"{later['sha']}^{{commit}}")


# --- Git suspendu pendant la copie -----------------------------------------------------


async def test_git_suspendu_pendant_la_copie_d_un_espace(app: FastAPI, settings: Settings) -> None:
    """Piège 6 : la copie d'un espace attend la fin de la commande git qui y tourne, et une
    commande demandée pendant la copie attend la fin de la copie."""
    work = settings.work_volume_path
    async with app.state.pool.acquire() as conn:
        space, _branch = await _space(conn)
    repo = _repo(work, space)
    _commit(repo, "catalogue.yaml", "livres: []\n")
    gate = git_gate()

    # Une commande git en cours sur l'espace (commit, fetch du surveillant…).
    running = asyncio.Event()
    release = asyncio.Event()

    async def git_in_progress() -> None:
        async with gate.command(repo):
            running.set()
            await release.wait()

    holder = asyncio.create_task(git_in_progress())
    await running.wait()
    backup = await Backup.begin(settings)
    reading = asyncio.create_task(_collect(backup))
    await asyncio.sleep(0.5)
    # La base est partie, la copie de l'espace attend.
    assert not reading.done()
    # Une commande demandée maintenant attend aussi : l'espace est suspendu.
    late = asyncio.create_task(run_git(["status", "--short"], repo, {"PATH": os.environ["PATH"]}))
    await asyncio.sleep(0.2)
    assert not late.done()
    release.set()
    await holder
    archive = await reading
    assert f"{space}/main/.git/HEAD" in archive.tar("work").getnames()
    code, _out, _err = await asyncio.wait_for(late, 10)
    assert code == 0


async def test_une_commande_git_qui_ne_finit_pas_fait_echouer_la_sauvegarde(
    app: FastAPI, settings: Settings
) -> None:
    """Piège 6, suite : la sauvegarde n'attend pas sans fin ; elle échoue (connexion coupée,
    archive sans manifeste) et rend verrou et pause de git."""
    work = settings.work_volume_path
    async with app.state.pool.acquire() as conn:
        space, _branch = await _space(conn)
    repo = _repo(work, space)
    gate = git_gate()
    release = asyncio.Event()
    running = asyncio.Event()

    async def stuck() -> None:
        async with gate.command(repo):
            running.set()
            await release.wait()

    holder = asyncio.create_task(stuck())
    await running.wait()
    finished: list[Any] = []

    async def on_finished(result: Any) -> None:
        finished.append(result)

    backup = await Backup.begin(settings, git_wait_seconds=0.3, on_finished=on_finished)
    with pytest.raises(RuntimeError, match="backup_failed"):
        await _collect(backup)
    release.set()
    await holder
    await backup.finished()
    assert finished and finished[0].complete is False
    # Verrou rendu : une nouvelle sauvegarde passe.
    again = await Backup.begin(settings)
    assert (await _collect(again)).manifest["format"] == "ossie-sauvegarde"


async def test_la_barriere_ne_retient_que_les_dossiers_sauvegardes(tmp_path: Path) -> None:
    """La descente du code des sources (hors archive) continue pendant la copie ; le
    `git clone` lancé depuis la racine du volume de travail, lui, attend."""
    gate = git_gate()
    work, sources = tmp_path / "work", tmp_path / "sources"
    space = work / "espace"
    for folder in (space, sources):
        folder.mkdir(parents=True)
    async with gate.paused([space], 1.0):
        async with asyncio.timeout(1):
            async with gate.command(sources):
                pass
        clone = asyncio.create_task(_enter(gate, work))
        await asyncio.sleep(0.1)
        assert not clone.done()
    await asyncio.wait_for(clone, 1)


async def _enter(gate: Any, cwd: Path) -> None:
    async with gate.command(cwd):
        pass


async def test_un_client_qui_ne_lit_plus_arrete_la_sauvegarde(
    app: FastAPI, settings: Settings
) -> None:
    """Piège 12 : rien n'est mis de côté pour un client absent ; au bout du délai, la
    sauvegarde s'arrête et rend le verrou."""
    # Plus que la file n'en tient (8 morceaux de 1 Mo), et incompressible.
    (settings.work_volume_path / "gros-fichier.bin").write_bytes(os.urandom(12 * 1024 * 1024))
    backup = await Backup.begin(settings, stall_seconds=0.3)
    # Personne ne lit : la file se remplit, puis la production abandonne.
    result = await asyncio.wait_for(backup.finished(), 30)
    assert result.complete is False
    again = await Backup.begin(settings)
    assert (await _collect(again)).manifest["format"] == "ossie-sauvegarde"


def test_l_empreinte_de_la_cle_est_un_hmac() -> None:
    """Piège 9 : ni la clé, ni un morceau, ni son hachage direct."""
    key = bytes.fromhex(TEST_MASTER_KEY)
    value = key_check(key)
    assert TEST_MASTER_KEY not in value and key.hex()[:16] not in value
    assert value != hashlib.sha256(key).hexdigest()
    assert value != key_check(bytes.fromhex("bb" * 32))


# --- Signature du manifeste (ticket bc33ae6b) --------------------------------------------


def _manifest() -> dict[str, Any]:
    """Un manifeste de la forme de ceux qu'écrit la sauvegarde, en plus court."""
    return {
        "format": "ossie-sauvegarde",
        "format_version": 1,
        "created_at": "2026-12-16T10:00:00+00:00",
        "database": {"schema_version": 12, "encoding": "UTF8", "copy_format": "text"},
        "tables": [
            {
                "name": "users",
                "mode": "full",
                "columns": [{"name": "id", "type": "uuid"}, {"name": "email", "type": "text"}],
                "rows": 2,
                "entry": "base/users.copy",
                "bytes": 120,
                "sha256": "a" * 64,
            },
            {"name": "sessions", "mode": "structure", "columns": [{"name": "id"}], "rows": 0},
        ],
        "structure_only": {"sessions": "se refait à la connexion"},
        "sequences": [{"name": "audit_log_id_seq", "last_value": 7, "is_called": True}],
        "volumes": [
            {
                "name": "work",
                "entry": "volumes/work.tar",
                "bytes": 10240,
                "sha256": "b" * 64,
                "file_count": 1,
                "files": [{"path": "librairie/été/roman.yaml", "size": 11}],
                "skipped_locks": 0,
            },
        ],
        "key_check": {"algorithm": "HMAC-SHA256", "label": "…", "value": "c" * 64},
        "to_review_after_restore": {"public_url": "https://librairie.example.com"},
    }


def _paths(value: Any, at: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """Le chemin de chaque valeur simple du manifeste."""
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _paths(v, (*at, k))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _paths(v, (*at, i))]
    return [at]


def _altered(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    return value + 1 if isinstance(value, int) else value + "x"


def test_la_signature_engage_chaque_valeur_du_manifeste() -> None:
    """Tout le manifeste est signé, empreintes des parties comprises : changer une seule
    valeur, où qu'elle soit, change la signature."""
    key = bytes.fromhex(TEST_MASTER_KEY)
    reference = manifest_signature(_manifest(), key)
    paths = _paths(_manifest())
    assert ("tables", 0, "sha256") in paths and ("volumes", 0, "bytes") in paths
    for path in paths:
        changed = _manifest()
        holder: Any = changed
        for step in path[:-1]:
            holder = holder[step]
        holder[path[-1]] = _altered(holder[path[-1]])
        assert manifest_signature(changed, key) != reference, path
    # Une valeur ajoutée ou retirée aussi.
    added = _manifest()
    added["tables"].append({"name": "livres", "mode": "structure", "columns": [], "rows": 0})
    removed = _manifest()
    del removed["sequences"]
    assert len({reference, manifest_signature(added, key), manifest_signature(removed, key)}) == 3


def test_la_signature_ne_depend_que_du_manifeste_et_de_la_cle() -> None:
    key = bytes.fromhex(TEST_MASTER_KEY)
    manifest = _manifest()
    reference = manifest_signature(manifest, key)
    # Même manifeste, autre ordre des clés et autre mise en page du fichier.
    reordered = json.loads(json.dumps(dict(reversed(list(manifest.items()))), indent=4))
    assert manifest_signature(reordered, key) == reference
    # Le champ `signature` n'entre pas dans ce qui est signé.
    manifest["signature"] = {"value": "peu importe"}
    assert manifest_signature(manifest, key) == reference
    # Une autre clé donne une autre signature ; et ce n'est pas l'empreinte de la clé, que
    # chaque manifeste publie.
    assert manifest_signature(manifest, bytes.fromhex("bb" * 32)) != reference
    assert reference != key_check(key)
    assert SIGNATURE_LABEL != KEY_CHECK_LABEL
    assert len(reference) == 64 and int(reference, 16) >= 0


def test_le_manifeste_ecrit_se_verifie_une_fois_relu() -> None:
    """Ce que la sauvegarde écrit est ce que la restauration vérifie : caractères accentués
    compris, et seulement avec la clé qui a signé."""
    key = bytes.fromhex(TEST_MASTER_KEY)
    read = json.loads(signed_manifest(_manifest(), key))
    assert read["volumes"][0]["files"][0]["path"] == "librairie/été/roman.yaml"
    assert signature_matches(read, key)
    assert not signature_matches(read, bytes.fromhex("bb" * 32))
    read["tables"][0]["sha256"] = "d" * 64
    assert not signature_matches(read, key)
    assert not signature_matches(_manifest(), key)  # pas de signature du tout
    # Un manifeste que la relecture changerait (ici, des clés qui ne sont pas du texte) : la
    # sauvegarde échoue, plutôt que d'écrire une archive que la restauration refuserait.
    with pytest.raises(RuntimeError, match="backup_signature_unverifiable"):
        signed_manifest({"compteurs": {10: "romans", 9: "essais"}}, key)
