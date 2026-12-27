"""Restaurer une instance depuis une sauvegarde envoyée (epic 83f763af, ticket 2f779193).

Exemples inventés : une librairie en ligne (espace « Librairie », source « catalogue »).
L'instance A est sauvegardée par le code du ticket 1 ; l'instance B (l'application du test)
reçoit l'archive par l'API, comme depuis l'écran."""

from __future__ import annotations

import asyncio
import contextlib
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
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.app import create_app
from ossie_studio.backup import restore as restore_module
from ossie_studio.backup import restore_job
from ossie_studio.backup.archive import (
    FORMAT,
    FORMAT_VERSION,
    MANIFEST,
    Backup,
    key_check,
    manifest_signature,
)
from ossie_studio.backup.restore import (
    Part,
    RestoreRefused,
    _TarRules,
    check_git_config,
    extract_volume,
    marker_path,
    plan_archive,
    read_manifest,
    scan_volume,
    volumes,
)
from ossie_studio.backup.restore_job import STALE_SECONDS, purge_stale
from ossie_studio.cartographie.key_counters import db_draw
from ossie_studio.config import Settings
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.db import _init_connection, create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, file_load_migrations, run_migrations
from ossie_studio.doc_index.service import blob_reader, compare_view, tree_listing
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.security import hash_password
from ossie_studio.snapshots.store import Snapshot, SnapshotStore
from ossie_studio.sources.explorer_history import collection_changes
from ossie_studio.sources.raw_store import db_get_raw_collection, db_get_raw_object
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    OTHER_MASTER_KEY,
    TEST_MASTER_KEY,
    login,
    make_settings,
)
from tests.databases import create_database, drop_database, dsn_of
from tests.space_connection_helpers import insert_space
from tests.test_snapshots_units import png

RESTORE = "/api/admin/restore"
# Le compte qui restaure, propre à B : il n'existe pas dans l'archive de A.
B_EMAIL = "caisse@example.org"
B_PASSWORD = "mot-de-passe-de-la-caisse"
SECRET = "jeton-de-la-forge-librairie"
PUBLIC_URL = "https://librairie.example.com"
SCHEMA_BEFORE = '{"properties": {"titre": {"type": "string"}}}'
SCHEMA_AFTER = '{"properties": {"titre": {"type": "string"}, "auteur": {"type": "string"}}}'
OBJECT_PATH = "cartographie/objets/application/app-01.yaml"


# --- Instance A ------------------------------------------------------------------------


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


@dataclass
class InstanceA:
    settings: Settings
    space: uuid.UUID
    branch: uuid.UUID
    admin: uuid.UUID
    snapshot: str
    commit: str


async def _connect(settings: Settings) -> asyncpg.Connection:
    conn = await asyncpg.connect(settings.asyncpg_dsn())
    await _init_connection(conn)
    return conn


async def _fill_a(settings: Settings, *, admin: bool = True) -> InstanceA:
    """Comptes et droits par espace, compteur à 42, brouillon non publié, cliché exposé,
    connexion à une forge avec son secret, deux collectes."""
    crypto = CryptoService(settings.master_key_bytes())
    conn = await _connect(settings)
    try:
        profile = await conn.fetchval("SELECT id FROM profiles WHERE is_admin LIMIT 1")
        admin_id = await conn.fetchval(
            "INSERT INTO users (email, password_hash, role, profile_id) "
            "VALUES ($1, $2, 'user', $3) RETURNING id",
            ADMIN_EMAIL,
            hash_password(ADMIN_PASSWORD),
            profile if admin else None,
        )
        seller = await conn.fetchval(
            "INSERT INTO users (email, password_hash, role) "
            "VALUES ('vendeur@example.com', $1, 'user') RETURNING id",
            hash_password("motdepasse-du-vendeur"),
        )
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ('forge-librairie', 'Forge', 'github', $1)",
            crypto.encrypt(SecretValue(SECRET)),
        )
        connection = await conn.fetchval(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
            "last_status) VALUES ('Forge', 'forge', 'github', 'https://forge.example.com', "
            "'forge-librairie', 'librairie', 'valid') RETURNING id"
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
        # Droit tenu par personne sur l'espace.
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "VALUES ($1, $2, 'spaces:admin')",
            space,
            seller,
        )
        await conn.execute(
            "INSERT INTO key_counters (space_id, name, value) VALUES ($1, 'livre', 42)", space
        )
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
        # Deux collectes : la seconde a modifié le schéma, la version d'avant est gardée.
        await conn.execute(
            "INSERT INTO raw_collections (space_id, source_slug, source_head, modified) "
            "VALUES ($1, 'catalogue', 'tete-2', 1)",
            space,
        )
        await conn.execute(
            "INSERT INTO raw_objects (space_id, source_slug, path, content, checksum, state, "
            "previous_content, previous_checksum) VALUES ($1, 'catalogue', "
            "'schemas/livre.json', $2, 'c2', 'modified', $3, 'c1')",
            space,
            SCHEMA_AFTER,
            SCHEMA_BEFORE,
        )
        await conn.execute(
            "INSERT INTO signup_settings (id, public_url) VALUES (1, $1) "
            "ON CONFLICT (id) DO UPDATE SET public_url = excluded.public_url",
            PUBLIC_URL,
        )
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ('annuaire', 'Annuaire', 'oidc', $1)",
            crypto.encrypt(SecretValue("secret-du-client")),
        )
        await conn.execute(
            "INSERT INTO oidc_connectors (label, issuer, client_id, client_secret_slug) "
            "VALUES ('Annuaire', 'https://annuaire.example.com', 'ossie', 'annuaire')"
        )
    finally:
        await conn.close()
    work = settings.work_volume_path
    repo = work / str(space) / "main"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "cartographie" / "objets" / "application").mkdir(parents=True)
    (repo / OBJECT_PATH).write_text("cle: APP-01\ntype: application\nnom: Caisse\n")
    script = repo / "outils" / "publier.sh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "catalogue")
    commit = _git(repo, "rev-parse", "HEAD")
    # Une vue de brouillon (copie liée) : hors archive, sa référence reste dans le dépôt.
    _git(repo, "worktree", "add", "-q", "--detach", str(work / str(space) / "main.views" / "x"))
    snapshot_id = str(uuid.uuid4())
    store = SnapshotStore(work / ".cliches")
    found = Snapshot.from_dict(
        {
            "id": snapshot_id,
            "space_id": str(space),
            "branch_id": str(branch),
            "genre": "modeles",
            "key": "boutique",
            "document": "cartographie/modeles/boutique.yaml",
            "view": None,
            "format": "png",
            "frame": {"cx": 210.0, "cy": 100.0, "zoom": 1.5, "width": 100, "height": 100},
            "fingerprint": "e" * 64,
            "created_at": "2026-12-16T10:00:00+00:00",
        }
    )
    assert found is not None
    store.save(found, png(200, 200))
    return InstanceA(settings, space, branch, admin_id, snapshot_id, commit)


async def _archive(settings: Settings) -> bytes:
    backup = await Backup.begin(settings)
    data = b"".join([chunk async for chunk in backup.stream()])
    assert (await backup.finished()).complete
    return data


@pytest.fixture
async def instance_a(tmp_path: Path, migrated_template: str) -> AsyncIterator[InstanceA]:
    name = await create_database(migrated_template)
    try:
        yield await _fill_a(make_settings(tmp_path / "a", dsn_of(name)))
    finally:
        await drop_database(name)


@pytest.fixture
async def archive_a(instance_a: InstanceA) -> bytes:
    return await _archive(instance_a.settings)


# --- Instance B ------------------------------------------------------------------------


@pytest.fixture
async def admin_b(app: FastAPI, client: AsyncClient, settings: Settings) -> AsyncClient:
    """L'administrateur de B, connecté, et des témoins de l'état de B."""
    answer = await client.post("/api/setup", json={"email": B_EMAIL, "password": B_PASSWORD})
    assert answer.status_code == 200, answer.text
    async with app.state.pool.acquire() as conn:
        await conn.execute("INSERT INTO users (email, role) VALUES ('temoin@example.org', 'user')")
    witness = settings.work_volume_path / str(uuid.uuid4()) / "main"
    witness.mkdir(parents=True)
    (witness / "temoin.txt").write_text("B")
    return client


async def _state_of_b(app: FastAPI, settings: Settings) -> tuple[Any, ...]:
    async with app.state.pool.acquire() as conn:
        users = await conn.fetch("SELECT email FROM users ORDER BY email")
    files = sorted(
        str(p.relative_to(settings.work_volume_path))
        for p in settings.work_volume_path.rglob("*")
        if ".restauration" not in p.parts
    )
    return tuple(r["email"] for r in users), tuple(files)


async def _wait(client: AsyncClient, token: str, states: set[str]) -> dict[str, Any]:
    for _ in range(1200):
        answer = await client.get(f"{RESTORE}/status", headers={"X-Restore-Token": token})
        assert answer.status_code == 200, answer.text
        data: dict[str, Any] = answer.json()
        if data["state"] in states:
            return data
        await asyncio.sleep(0.1)
    raise AssertionError(f"état attendu {states}, dernier : {data}")


async def _upload(client: AsyncClient, data: bytes) -> dict[str, Any]:
    answer = await client.post(
        f"{RESTORE}/upload", content=data, headers={"content-type": "application/zip"}
    )
    assert answer.status_code == 202, answer.text
    return await _wait(client, answer.json()["id"], {"ready", "refused"})


async def _restore(client: AsyncClient, data: bytes) -> dict[str, Any]:
    ready = await _upload(client, data)
    assert ready["state"] == "ready", ready
    answer = await client.post(
        f"{RESTORE}/start", json={"token": ready["id"], "confirmation": "restaurer"}
    )
    assert answer.status_code == 202, answer.text
    return await _wait(client, ready["id"], {"done", "failed"})


def _rewrite(
    data: bytes,
    *,
    manifest: Callable[[dict[str, Any]], None] | None = None,
    replace: dict[str, bytes] | None = None,
    add: dict[str, bytes] | None = None,
    sign: bool = True,
) -> bytes:
    """Une archive retouchée : parties remplacées (manifeste mis d'accord), entrées ajoutées.

    Le manifeste est signé à nouveau avec la clé du banc, pour atteindre les contrôles qui
    suivent celui de la signature. `sign=False` garde la signature telle qu'elle est : ce
    qu'obtient quelqu'un qui retouche l'archive sans tenir la clé de l'instance."""
    source = zipfile.ZipFile(io.BytesIO(data))
    meta = json.loads(source.read(MANIFEST))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            if name == MANIFEST:
                continue
            body = (replace or {}).get(name, source.read(name))
            target.writestr(name, body)
            for part in [*meta["tables"], *meta["volumes"]]:
                if part.get("entry") == name:
                    part["bytes"] = len(body)
                    part["sha256"] = hashlib.sha256(body).hexdigest()
        for name, body in (add or {}).items():
            target.writestr(name, body)
        if manifest is not None:
            manifest(meta)
        if sign:
            meta["signature"]["value"] = manifest_signature(meta, bytes.fromhex(TEST_MASTER_KEY))
        target.writestr(MANIFEST, json.dumps(meta))
    return out.getvalue()


def _tar(members: list[tuple[tarfile.TarInfo, bytes | None]]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for info, body in members:
            tar.addfile(info, io.BytesIO(body) if body is not None else None)
    return out.getvalue()


def _file(name: str, body: bytes = b"x", mode: int = 0o644) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.size = len(body)
    info.mode = mode
    return info, body


def _link(name: str, target: str, kind: bytes = tarfile.SYMTYPE) -> tuple[tarfile.TarInfo, None]:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = target
    return info, None


# --- Critère 1 : aller-retour complet ----------------------------------------------------


async def test_aller_retour_complet(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    instance_a: InstanceA,
    archive_a: bytes,
) -> None:
    """Critère 1, et pièges 12, 13, 14, 15, 16, 17, 18, 20, 22."""
    client = admin_b
    junk = settings.work_volume_path / ".worktrees" / "vieille-copie"
    junk.mkdir(parents=True)
    (settings.sources_volume_path / "catalogue").mkdir(parents=True)
    (settings.sources_volume_path / "catalogue" / "code.py").write_text("print()")
    async with app.state.pool.acquire() as conn:
        b_admin = await conn.fetchval("SELECT id FROM users WHERE email = $1", B_EMAIL)

    ready = await _upload(client, archive_a)
    assert ready["state"] == "ready", ready
    summary = ready["summary"]
    assert summary["users"] == 2 and summary["spaces"] == 1
    assert summary["your_account_present"] is False
    assert summary["public_url"] == PUBLIC_URL
    assert summary["schema_version"] == summary["instance_schema_version"]
    # Sans le mot de confirmation, rien ne part.
    refused = await client.post(
        f"{RESTORE}/start", json={"token": ready["id"], "confirmation": "oui"}
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "restore_confirmation_required"
    answer = await client.post(
        f"{RESTORE}/start", json={"token": ready["id"], "confirmation": "RESTAURER"}
    )
    assert answer.status_code == 202, answer.text
    done = await _wait(client, ready["id"], {"done", "failed"})
    assert done["state"] == "done", done
    assert done["health_ok"] is True
    # Pièges 13 et 14 : ce qu'il faut revoir, montré tel quel.
    assert done["review"]["public_url"] == PUBLIC_URL
    assert done["review"]["oidc_connectors"] == [
        {"label": "Annuaire", "issuer": "https://annuaire.example.com"}
    ]
    assert done["review"]["sources_cleared"] is True

    # Piège 12 : la session de B ne vaut plus (révoquée par la restauration).
    session = (await client.get("/api/session")).json()
    assert session["authenticated"] is False
    # On se reconnecte avec un compte de la sauvegarde.
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert (await client.get("/api/health")).status_code == 200

    space = instance_a.space
    async with app.state.pool.acquire() as conn:
        emails = {r["email"] for r in await conn.fetch("SELECT email FROM users")}
        assert emails == {ADMIN_EMAIL, "vendeur@example.com"}
        assert await conn.fetchval("SELECT count(*) FROM space_user_rights") == 1
        # Le secret se déchiffre.
        blob = await conn.fetchval(
            "SELECT value_encrypted FROM secrets WHERE slug = 'forge-librairie'"
        )
        assert app.state.crypto.decrypt(blob).reveal() == SECRET
        # Le prochain identifiant généré vaut 43.
        assert await db_draw(conn, space, "livre") == 43
        assert await conn.fetchval("SELECT count(*) FROM draft_objects") == 1
        # L'onglet « Changements » : la dernière collecte, comparée à celle d'avant.
        versions = await db_get_raw_object(conn, space, "catalogue", "schemas/livre.json")
        collection = await db_get_raw_collection(conn, space, "catalogue")
        assert versions is not None and collection is not None
        assert versions.current.state == "modified"
        assert collection_changes(versions.previous, versions.current.content)
        # Piège 22 : la ligne d'audit de la restauration, écrite dans la base restaurée.
        audit = await conn.fetchrow(
            "SELECT actor_id, object_id FROM audit_log WHERE object_type = 'restore'"
        )
        assert audit is not None and audit["actor_id"] == b_admin
        assert audit["object_id"] == ready["id"]
        # Piège 20 : la prochaine insertion ne heurte aucune ligne restaurée.
        last = await conn.fetchval("SELECT max(id) FROM audit_log")
        new_id = await conn.fetchval(
            "INSERT INTO audit_log (actor_label, action, object_type, object_id) "
            "VALUES ('test', 'created', 'essai', 'x') RETURNING id"
        )
        assert new_id > last
        # Piège 17 : l'index des documents est vide…
        assert await conn.fetchval("SELECT count(*) FROM doc_index_content") == 0
        # … et une comparaison le remplit en entier.
        repo = settings.work_volume_path / str(space) / "main"
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(repo)}
        listing = await tree_listing(repo, env)
        result = await compare_view(
            conn,
            ViewKey(space, instance_a.branch),
            instance_a.commit,
            listing,
            blob_reader(repo, env),
        )
        assert OBJECT_PATH in result.added
        assert await conn.fetchval("SELECT count(*) FROM doc_index_file") == len(listing)

    # Le lien du cliché répond, sans compte.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        image = await anon.get(f"/public/cliches/{instance_a.snapshot}.png")
    assert image.status_code == 200 and image.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Les volumes sont ceux de A : le dépôt et son commit, plus rien de B.
    work = settings.work_volume_path
    repo = work / str(space) / "main"
    assert _git(repo, "rev-parse", "HEAD") == instance_a.commit
    assert not any(p.name == "temoin.txt" for p in work.rglob("temoin.txt"))
    # Piège 18 : propriétaire du processus, droits gardés.
    script = (repo / "outils" / "publier.sh").stat()
    assert script.st_mode & stat.S_IXUSR and script.st_uid == os.getuid()
    # Piège 15 : copies temporaires vidées, références pendantes oubliées.
    assert not junk.exists()
    assert not (repo / ".git" / "worktrees").exists() or not any(
        (repo / ".git" / "worktrees").iterdir()
    )
    _git(repo, "worktree", "add", "-q", "--detach", str(work / ".worktrees" / "essai"))
    # Piège 16 : le code des sources est à redescendre.
    # (le script d'identification est réécrit par l'application relancée).
    assert {p.name for p in settings.sources_volume_path.iterdir()} <= {"askpass.sh"}
    # Piège 21 : ni archive ni extraction ne restent.
    for volume in volumes(settings):
        assert not volume.staging.exists()
    assert not (work / ".restauration" / "envoi.zip").exists()
    assert not marker_path(settings).exists()


# --- Critère 2 : refus, rien n'a changé ---------------------------------------------------


async def _refused(
    app: FastAPI, client: AsyncClient, settings: Settings, data: bytes, code: str
) -> None:
    before = await _state_of_b(app, settings)
    status = await _upload(client, data)
    assert status["state"] == "refused", status
    assert status["error"]["code"] == code, status
    assert await _state_of_b(app, settings) == before
    assert not (settings.work_volume_path / ".restauration" / "envoi.zip").exists()
    assert not marker_path(settings).exists()


async def test_autre_cle_maitresse_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, tmp_path: Path, migrated_template: str
) -> None:
    name = await create_database(migrated_template)
    try:
        other = make_settings(tmp_path / "autre", dsn_of(name), master_key=OTHER_MASTER_KEY)
        await _fill_a(other)
        data = await _archive(other)
    finally:
        await drop_database(name)
    await _refused(app, admin_b, settings, data, "restore_other_master_key")


async def test_archive_tronquee_ou_qui_n_est_pas_une_sauvegarde(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    await _refused(app, admin_b, settings, archive_a[: len(archive_a) // 2], "restore_not_a_backup")
    await _refused(app, admin_b, settings, b"pas une archive", "restore_not_a_backup")
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as other:
        other.writestr("catalogue.txt", "livres")
    await _refused(app, admin_b, settings, plain.getvalue(), "restore_not_a_backup")
    # Une partie altérée (empreinte du manifeste fausse) : incomplète.
    damaged = _rewrite(archive_a, manifest=lambda m: m["tables"][0].__setitem__("sha256", "0" * 64))
    first = json.loads(zipfile.ZipFile(io.BytesIO(archive_a)).read(MANIFEST))["tables"][0]
    if first["mode"] == "full":
        await _refused(app, admin_b, settings, damaged, "restore_archive_incomplete")


async def test_schema_plus_recent_refuse(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    latest = file_load_migrations()[-1].version

    def newer(meta: dict[str, Any]) -> None:
        meta["database"]["schema_version"] = latest + 1

    await _refused(
        app, admin_b, settings, _rewrite(archive_a, manifest=newer), "restore_schema_newer"
    )


async def test_archive_sans_compte_administrateur_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, tmp_path: Path, migrated_template: str
) -> None:
    name = await create_database(migrated_template)
    try:
        without = make_settings(tmp_path / "sans", dsn_of(name))
        await _fill_a(without, admin=False)
        data = await _archive(without)
    finally:
        await drop_database(name)
    await _refused(app, admin_b, settings, data, "restore_no_admin")


# --- Ticket bc33ae6b : une archive retouchée hors d'Ossie est refusée ----------------------


def _manifest_of(data: bytes) -> dict[str, Any]:
    meta: dict[str, Any] = json.loads(zipfile.ZipFile(io.BytesIO(data)).read(MANIFEST))
    return meta


def _users_with_admin_profile(data: bytes, email: str) -> bytes:
    """Les lignes de `users` de l'archive, où le compte `email` porte le profil du compte
    administrateur."""
    source = zipfile.ZipFile(io.BytesIO(data))
    meta = _manifest_of(data)
    columns = [c["name"] for t in meta["tables"] if t["name"] == "users" for c in t["columns"]]
    at_email, at_profile = columns.index("email"), columns.index("profile_id")
    rows = [line.split("\t") for line in source.read("base/users.copy").decode().splitlines()]
    profile = next(row[at_profile] for row in rows if row[at_email] == ADMIN_EMAIL)
    changed = 0
    for row in rows:
        if row[at_email] == email:
            assert row[at_profile] != profile
            row[at_profile] = profile
            changed += 1
    assert changed == 1
    return "".join("\t".join(row) + "\n" for row in rows).encode()


def _without_signature(meta: dict[str, Any]) -> None:
    del meta["signature"]


def _signed_with_another_key(meta: dict[str, Any]) -> None:
    meta["signature"]["value"] = manifest_signature(meta, bytes.fromhex(OTHER_MASTER_KEY))


def _key_check_as_signature(meta: dict[str, Any]) -> None:
    meta["signature"]["value"] = meta["key_check"]["value"]


def _other_public_url(meta: dict[str, Any]) -> None:
    meta["to_review_after_restore"]["public_url"] = "https://ailleurs.example.com"


async def test_archive_modifiee_hors_d_ossie_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    """Critère 1 du ticket bc33ae6b : un fichier de l'archive changé après la sauvegarde,
    manifeste remis d'accord sans la clé de l'instance. Refus nommé, rien n'a changé
    (`_refused` compare la base et les volumes de B avant et après)."""
    users = {"base/users.copy": _users_with_admin_profile(archive_a, "vendeur@example.com")}
    work = zipfile.ZipFile(io.BytesIO(archive_a)).read("volumes/work.tar")
    volume = {"volumes/work.tar": work.replace(b"nom: Caisse\n", b"nom: Rayons\n")}
    assert volume["volumes/work.tar"] != work
    crafted = [
        # La signature d'origine, sur un manifeste qui n'est plus celui qu'elle signait.
        _rewrite(archive_a, replace=users, sign=False),
        _rewrite(archive_a, replace=volume, sign=False),
        # Le contenu intact, le manifeste seul retouché.
        _rewrite(archive_a, manifest=_other_public_url, sign=False),
        # Plus de signature, ou une signature qui n'est pas celle de la clé de l'instance.
        _rewrite(archive_a, replace=users, manifest=_without_signature, sign=False),
        _rewrite(archive_a, replace=users, manifest=_signed_with_another_key, sign=False),
        _rewrite(archive_a, replace=users, manifest=_key_check_as_signature, sign=False),
    ]
    for data in crafted:
        await _refused(app, admin_b, settings, data, "restore_signature_invalid")


async def test_archive_sans_signature_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    """Décision de Gael du 20/12/2026 : une archive sans signature (telle qu'elles étaient
    faites avant ce contrôle), même intacte, est refusée pour tout le monde. Le compte qui
    l'envoie ici est administrateur."""
    unsigned = _rewrite(archive_a, manifest=_without_signature, sign=False)
    assert "signature" not in _manifest_of(unsigned)
    await _refused(app, admin_b, settings, unsigned, "restore_signature_invalid")


async def test_partie_changee_sous_un_manifeste_signe_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    """Critère 1, l'autre moitié : le manifeste d'origine, signature valable, et une partie
    de même taille dont le contenu a changé. Son empreinte signée ne correspond plus."""
    original = _manifest_of(archive_a)

    def untouched(meta: dict[str, Any]) -> None:
        meta.clear()
        meta.update(original)

    source = zipfile.ZipFile(io.BytesIO(archive_a))
    for entry, old, new in (
        ("base/users.copy", b"vendeur@example.com", b"gerante@example.com"),
        ("volumes/work.tar", b"nom: Caisse\n", b"nom: Rayons\n"),
    ):
        body = source.read(entry)
        changed = body.replace(old, new)
        assert changed != body and len(changed) == len(body)
        data = _rewrite(archive_a, replace={entry: changed}, manifest=untouched, sign=False)
        assert _manifest_of(data) == original
        await _refused(app, admin_b, settings, data, "restore_archive_incomplete")


async def test_archive_remplacee_apres_le_controle_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    """La signature est revue au moment de restaurer : un fichier qui ne serait plus celui
    que le contrôle a vu est refusé avant tout changement."""
    before = await _state_of_b(app, settings)
    ready = await _upload(admin_b, archive_a)
    assert ready["state"] == "ready", ready
    users = {"base/users.copy": _users_with_admin_profile(archive_a, "vendeur@example.com")}
    app.state.restore.upload.write_bytes(_rewrite(archive_a, replace=users, sign=False))
    answer = await admin_b.post(
        f"{RESTORE}/start", json={"token": ready["id"], "confirmation": "RESTAURER"}
    )
    assert answer.status_code == 202, answer.text
    done = await _wait(admin_b, ready["id"], {"done", "failed"})
    assert done["state"] == "failed" and done["changed"] is False, done
    assert done["error"]["code"] == "restore_signature_invalid"
    assert await _state_of_b(app, settings) == before
    assert (await admin_b.get("/api/session")).json()["authenticated"] is True
    for volume in volumes(settings):
        assert not volume.staging.exists()
    assert not app.state.restore.upload.exists()
    assert not marker_path(settings).exists()


@pytest.mark.parametrize(
    "signature",
    [
        None,
        "",
        "0" * 64,
        [],
        {},
        {"value": None},
        {"value": 0},
        {"value": ""},
        {"value": "0" * 64},
        {"value": "é" * 64},
        {"value": ["0" * 64]},
    ],
)
def test_signature_absente_ou_mal_formee_refusee(signature: object) -> None:
    """Le contrôle de la signature vient juste après celui de la clé maîtresse, avant toute
    autre lecture du manifeste : aucune forme inattendue ne passe, ni ne fait une panne."""
    key = bytes.fromhex(TEST_MASTER_KEY)
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "key_check": {"value": key_check(key)},
    }
    if signature is not None:
        manifest["signature"] = signature
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w"):
        pass
    with zipfile.ZipFile(empty) as archive:
        with pytest.raises(RestoreRefused) as caught:
            plan_archive(archive, manifest, key)
        assert caught.value.code == "restore_signature_invalid"
        # Signé avec la clé de l'instance, le même manifeste atteint les contrôles suivants.
        manifest["signature"] = {"value": manifest_signature(manifest, key)}
        with pytest.raises(RestoreRefused) as caught:
            plan_archive(archive, manifest, key)
        assert caught.value.code == "restore_not_a_backup"
        # Avec une autre clé maîtresse, c'est d'abord la clé qui est nommée.
        with pytest.raises(RestoreRefused) as caught:
            plan_archive(archive, manifest, bytes.fromhex(OTHER_MASTER_KEY))
        assert caught.value.code == "restore_other_master_key"


@pytest.mark.parametrize(
    "check",
    [
        None,
        "0" * 64,
        [],
        {},
        {"value": None},
        {"value": 0},
        {"value": ""},
        {"value": ["0" * 64]},
        {"value": "é"},
        {"value": "é" * 64},
        {"value": "é" * 1_000_000},
    ],
)
def test_empreinte_de_cle_absente_ou_mal_formee_refusee_par_son_nom(check: object) -> None:
    """L'empreinte de la clé maîtresse est lue dans un manifeste que rien n'a encore
    vérifié : aucune forme inattendue, texte non ASCII compris, ne fait une panne ; toutes
    reçoivent le refus « autre clé maîtresse »."""
    key = bytes.fromhex(TEST_MASTER_KEY)
    manifest: dict[str, Any] = {"format": FORMAT, "format_version": FORMAT_VERSION}
    if check is not None:
        manifest["key_check"] = check
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w"):
        pass
    with zipfile.ZipFile(empty) as archive:
        with pytest.raises(RestoreRefused) as caught:
            plan_archive(archive, manifest, key)
        assert caught.value.code == "restore_other_master_key"
        # La bonne empreinte passe ce contrôle et atteint le suivant.
        manifest["key_check"] = {"value": key_check(key)}
        with pytest.raises(RestoreRefused) as caught:
            plan_archive(archive, manifest, key)
        assert caught.value.code == "restore_signature_invalid"


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"pas du json",
        b"[" * 100_000 + b"]" * 100_000,
        b'{"a":' * 100_000 + b"1" + b"}" * 100_000,
    ],
    ids=["vide", "pas-du-json", "tableaux-imbriques", "objets-imbriques"],
)
def test_manifeste_illisible_ou_trop_imbrique_refuse_par_son_nom(content: bytes) -> None:
    """Un manifeste trop imbriqué pour être lu n'est pas une sauvegarde : il reçoit le même
    refus qu'un manifeste illisible, sans exception non rattrapée."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(MANIFEST, content)
    buffer.seek(0)
    with zipfile.ZipFile(buffer) as archive, pytest.raises(RestoreRefused) as caught:
        read_manifest(archive)
    assert caught.value.code == "restore_not_a_backup"


def test_manifeste_ordinaire_imbrique_sur_quelques_niveaux_lu() -> None:
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "tables": [{"name": "t", "columns": ["a", "b"], "part": {"size": 1}}],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(MANIFEST, json.dumps(manifest))
    buffer.seek(0)
    with zipfile.ZipFile(buffer) as archive:
        assert read_manifest(archive) == manifest


# --- Critère 3 : archive d'un schéma plus ancien ------------------------------------------


async def test_archive_d_un_schema_plus_ancien(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    migrations = sorted(MIGRATIONS_DIR.glob("*.sql"))
    older = tmp_path / "migrations-anciennes"
    older.mkdir()
    for path in migrations[:-1]:
        shutil.copy(path, older / path.name)
    name = await create_database(None)
    try:
        old_settings = make_settings(tmp_path / "ancienne", dsn_of(name))
        pool = await create_pool(old_settings.asyncpg_dsn())
        try:
            version = await run_migrations(pool, older)
        finally:
            await pool.close()
        await _fill_a(old_settings)
        data = await _archive(old_settings)
    finally:
        await drop_database(name)
    assert version < file_load_migrations()[-1].version
    done = await _restore(admin_b, data)
    assert done["state"] == "done", done
    assert done["health_ok"] is True
    async with app.state.pool.acquire() as conn:
        applied = await conn.fetchval("SELECT max(version) FROM schema_migrations")
    assert applied == file_load_migrations()[-1].version


# --- Piège 1 : rien que des données des tables attendues ----------------------------------


async def test_entree_inattendue_ou_table_inconnue_refusees(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    extra = _rewrite(archive_a, add={"base/commande.sql": b"DROP TABLE users;"})
    await _refused(app, admin_b, settings, extra, "restore_archive_unexpected_entry")

    def odd_name(meta: dict[str, Any]) -> None:
        meta["tables"].append(
            {"name": 'users"; DROP', "mode": "structure", "columns": [{"name": "a"}]}
        )

    await _refused(
        app, admin_b, settings, _rewrite(archive_a, manifest=odd_name), "restore_table_unexpected"
    )

    def unknown(meta: dict[str, Any]) -> None:
        meta["tables"].append(
            {"name": "pg_authid_copie", "mode": "structure", "columns": [{"name": "a"}]}
        )

    # Même version de schéma que l'instance : comparée à ses tables dès le contrôle.
    await _refused(
        app, admin_b, settings, _rewrite(archive_a, manifest=unknown), "restore_table_unexpected"
    )


# --- Piège 2 : extraction hors du volume -------------------------------------------------


@pytest.mark.parametrize(
    "members",
    [
        [_file("../hors-du-volume.txt")],
        [_file("/etc/hors-du-volume.txt")],
        [_link("11111111-2222-4333-8444-555555555555/lien", "../../..")],
        [_link("11111111-2222-4333-8444-555555555555/lien", "/etc")],
        # Écrire à travers un lien qui pointe sur le volume lui-même.
        [
            _link("11111111-2222-4333-8444-555555555555/ici", "."),
            _link("11111111-2222-4333-8444-555555555555/ici/haut", ".."),
        ],
        [
            _link("11111111-2222-4333-8444-555555555555/ici", "."),
            _file("11111111-2222-4333-8444-555555555555/ici/../../x"),
        ],
        [_link("11111111-2222-4333-8444-555555555555/dur", "/etc/passwd", tarfile.LNKTYPE)],
    ],
)
async def test_chemins_hors_du_volume_refuses(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    archive_a: bytes,
    members: list[tuple[tarfile.TarInfo, bytes | None]],
    tmp_path: Path,
) -> None:
    crafted = _rewrite(archive_a, replace={"volumes/work.tar": _tar(members)})
    await _refused(app, admin_b, settings, crafted, "restore_unsafe_path")
    assert not (tmp_path / "hors-du-volume.txt").exists()


def test_peripherique_refuse() -> None:
    rules = _TarRules("work", 10_000)
    device = tarfile.TarInfo("11111111-2222-4333-8444-555555555555/disque")
    device.type = tarfile.BLKTYPE
    with pytest.raises(RestoreRefused) as caught:
        rules.admit(device)
    assert caught.value.code == "restore_unsafe_path"


@pytest.mark.parametrize(
    ("name", "body"),
    [
        (".git/config", b"[core]\n\tfsmonitor = touch /tmp/ossie-pris\n"),
        (".git/config", b"[alias]\n\tst = !touch /tmp/ossie-pris\n"),
        (".git/config", b"[include]\n\tpath = /tmp/ailleurs\n"),
        (".git/config", b'[remote "origin"]\n\tuploadpack = touch /tmp/ossie-pris\n'),
        (".git/hooks/post-checkout", b"#!/bin/sh\ntouch /tmp/ossie-pris\n"),
    ],
)
async def test_depot_git_qui_lancerait_une_commande_refuse(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes, name: str, body: bytes
) -> None:
    """Piège 1, côté volumes : un réglage ou un crochet Git s'exécute dans le conteneur."""
    prefix = "11111111-2222-4333-8444-555555555555/main/"
    crafted = _rewrite(
        archive_a, replace={"volumes/work.tar": _tar([_file(prefix + name, body, 0o755)])}
    )
    await _refused(app, admin_b, settings, crafted, "restore_git_config")


def test_reglages_git_ordinaires_admis() -> None:
    check_git_config(
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
        '[remote "origin"]\n\turl = https://forge.example.com/acme/librairie\n'
        "\tfetch = +refs/heads/*:refs/remotes/origin/*\n"
        '[branch "main"]\n\tremote = origin\n\tmerge = refs/heads/main\n',
        ".git/config",
    )


# --- Ticket A6-bis : l'adresse du dépôt distant d'une copie restaurée -------------------


@pytest.mark.parametrize(
    "remote",
    [
        "\turl = depot\n",
        "\turl = /srv/depot\n",
        "\turl = file:///srv/depot\n",
        "\turl = ../depot\n",
        '\turl = "depot"\n',
        "\turl\n",
        "\turl =\n",
        "\turl = https://forge.example.com/acme/librairie\n\tpushurl = .git/depot\n",
        "\turl = ext::sh -c true\n",
        "\turl = ssh://forge.example.com/acme/librairie\n",
    ],
)
def test_depot_distant_hors_http_refuse(remote: str) -> None:
    """Une copie de travail d'Ossie est toujours clonée depuis une adresse en http(s) :
    toute autre adresse de dépôt distant est refusée au contrôle de l'archive."""
    with pytest.raises(RestoreRefused) as refused:
        check_git_config(f'[remote "origin"]\n{remote}', ".git/config")
    assert refused.value.code == "restore_git_config"


@pytest.mark.parametrize(
    "remote",
    [
        "\turl = http://forge.example.com/acme/librairie\n",
        '\turl = "https://forge.example.com/acme/librairie"\n',
        "\tURL = HTTPS://forge.example.com/acme/librairie ; commentaire\n",
        "\tpushurl = https://forge.example.com/acme/librairie\n",
    ],
)
def test_depot_distant_http_admis(remote: str) -> None:
    check_git_config(f'[remote "origin"]\n{remote}', ".git/config")


# --- Ticket b99d19b7: un dépôt Git que les contrôles n'auraient pas examiné --------------

_SPACE_DIR = "11111111-2222-4333-8444-555555555555"
_COPY_DIR = f"{_SPACE_DIR}/main"
# Témoin inoffensif : lancé, ce script ne ferait que créer un fichier vide.
_SCRIPT = b"#!/bin/sh\n: > temoin\n"
_MONITOR = b'[core]\n\tfsmonitor = ": > temoin; false"\n'
_ELSEWHERE = b"../commun\n"


def _dir(name: str) -> tuple[tarfile.TarInfo, None]:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    return info, None


def _work_members(data: bytes) -> list[tuple[tarfile.TarInfo, bytes | None]]:
    """Les membres du volume de travail d'une archive, pour la retoucher."""
    work = zipfile.ZipFile(io.BytesIO(data)).read("volumes/work.tar")
    with tarfile.open(fileobj=io.BytesIO(work)) as tar:
        return [
            (m, tar.extractfile(m).read() if m.isreg() else None)  # type: ignore[union-attr]
            for m in tar.getmembers()
        ]


def _hooks_through_link(
    members: list[tuple[tarfile.TarInfo, bytes | None]], repo: str
) -> list[tuple[tarfile.TarInfo, bytes | None]]:
    """Le dossier des crochets remplacé par un lien vers un dossier de la copie."""
    hooks = f"{repo}/.git/hooks"
    kept = [(m, b) for m, b in members if m.name != hooks and not m.name.startswith(f"{hooks}/")]
    return [
        *kept,
        _link(hooks, "../outils"),
        _file(f"{repo}/outils/post-checkout", _SCRIPT, 0o755),
    ]


def _git_dir_moved(
    members: list[tuple[tarfile.TarInfo, bytes | None]], repo: str
) -> list[tuple[tarfile.TarInfo, bytes | None]]:
    """Le contenu de `.git` déplacé dans un dossier voisin, que `commondir` désigne."""
    git = f"{repo}/.git/"
    out: list[tuple[tarfile.TarInfo, bytes | None]] = []
    for member, body in members:
        rest = member.name.removeprefix(git)
        if not member.name.startswith(git) or rest in ("HEAD", "index"):
            out.append((member, body))
        elif body is not None:
            extra = _MONITOR if rest == "config" else b""
            out.append(_file(f"{repo}/commun/{rest}", body + extra, member.mode))
        elif member.isdir():
            out.append(_dir(f"{repo}/commun/{rest}"))
    return [
        *out,
        _file(f"{repo}/.git/commondir", _ELSEWHERE),
        _file(f"{repo}/commun/hooks/post-checkout", _SCRIPT, 0o755),
    ]


@pytest.mark.parametrize("tamper", [_hooks_through_link, _git_dir_moved])
async def test_depot_git_detourne_refuse(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    archive_a: bytes,
    instance_a: InstanceA,
    tamper: Callable[..., list[tuple[tarfile.TarInfo, bytes | None]]],
) -> None:
    """Critère 1 : une sauvegarde réelle dont le dépôt ferait lire à git ses crochets ou ses
    réglages ailleurs que dans son dossier `.git` est refusée aux contrôles. Rien n'est
    extrait, l'instance est inchangée."""
    repo = f"{instance_a.space}/main"
    members = tamper(_work_members(archive_a), repo)
    crafted = _rewrite(archive_a, replace={"volumes/work.tar": _tar(members)})
    await _refused(app, admin_b, settings, crafted, "restore_git_config")
    for volume in volumes(settings):
        assert not volume.staging.exists()


def _volume(members: list[tuple[tarfile.TarInfo, bytes | None]]) -> tuple[zipfile.ZipFile, Part]:
    """Un volume de travail fait de ces membres, comme `scan_volume` le reçoit."""
    data = _tar(members)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("volumes/work.tar", data)
    part = Part("volumes/work.tar", len(data), hashlib.sha256(data).hexdigest())
    return zipfile.ZipFile(out), part


def _copy(*extra: tuple[str, bytes | str, int]) -> list[tuple[tarfile.TarInfo, bytes | None]]:
    """Une copie de travail minimale, plus des entrées (chemin sous la copie ; contenu d'un
    fichier, ou cible d'un lien ; droits)."""
    members: list[tuple[tarfile.TarInfo, bytes | None]] = [
        _dir(f"{_COPY_DIR}/.git"),
        _file(f"{_COPY_DIR}/.git/HEAD", b"ref: refs/heads/main\n"),
        _file(f"{_COPY_DIR}/.git/config", b"[core]\n\tbare = false\n"),
    ]
    for name, content, mode in extra:
        path = f"{_COPY_DIR}/{name}"
        members.append(
            _link(path, content) if isinstance(content, str) else _file(path, content, mode)
        )
    return members


@pytest.mark.parametrize(
    "members",
    [
        pytest.param(
            _copy((".git/hooks", "../outils", 0), ("outils/post-checkout", _SCRIPT, 0o755)),
            id="lien-dossier-des-crochets",
        ),
        pytest.param(
            _copy((".git/hooks/post-checkout", "../../outils/crochet", 0)), id="lien-crochet"
        ),
        pytest.param(
            _copy((".git/hooks/pre-commit.sample", "../../outils/crochet", 0)),
            id="lien-exemple-de-crochet",
        ),
        pytest.param(_copy((".git/info", "../outils", 0)), id="lien-info"),
        pytest.param(_copy((".git/refs/heads/main", "../../../outils/tete", 0)), id="lien-profond"),
        pytest.param(_copy((".git/commondir", _ELSEWHERE, 0o644)), id="commondir"),
        pytest.param(
            _copy((".git/worktrees/x/commondir", b"../../../commun\n", 0o644)),
            id="commondir-copie-liee",
        ),
        pytest.param(
            _copy((".git/worktrees/x/commondir", b"/srv/commun\n", 0o644)),
            id="commondir-copie-liee-absolu",
        ),
        pytest.param(
            _copy((".git/worktrees/x/commondir", b"../.." + b"/" * 40, 0o644)),
            id="commondir-copie-liee-trop-long",
        ),
        pytest.param(
            _copy((".git/worktrees/x/commondir", "../../HEAD", 0)), id="commondir-copie-liee-lien"
        ),
        # Même règle de nom que `is_git_dir_name` : ce qu'un système de fichiers qui ignore
        # la casse ou les points finaux lit comme `.git`, et comme ses sous-dossiers.
        pytest.param(_copy(("sous/.GIT/hooks", "../outils", 0)), id="nom-GIT-lien"),
        pytest.param(_copy(("sous/.git./commondir", _ELSEWHERE, 0o644)), id="nom-git-point"),
        pytest.param(_copy(("sous/.Git /info", "../outils", 0)), id="nom-git-espace"),
        pytest.param(_copy(("sous/.GIT/config", _MONITOR, 0o644)), id="nom-GIT-reglage"),
        pytest.param(_copy(("sous/.GIT", b"gitdir: ../ailleurs\n", 0o644)), id="nom-GIT-fichier"),
        pytest.param(_copy((".git/HOOKS/post-checkout", _SCRIPT, 0o755)), id="nom-HOOKS-crochet"),
        pytest.param(_copy((".git/COMMONDIR", _ELSEWHERE, 0o644)), id="nom-COMMONDIR"),
        # Le dossier d'une copie ou d'un espace qui serait lui-même un dépôt.
        pytest.param(
            [
                _dir(f"{_COPY_DIR}/.git"),
                _file(f"{_COPY_DIR}/HEAD", b"ref: refs/heads/main\n"),
                _dir(f"{_COPY_DIR}/objects"),
                _dir(f"{_COPY_DIR}/refs"),
                _file(f"{_COPY_DIR}/config", _MONITOR),
            ],
            id="copie-elle-meme-depot",
        ),
        pytest.param(
            [
                _file(f"{_SPACE_DIR}/head", b"ref: refs/heads/main\n"),
                _dir(f"{_SPACE_DIR}/Objects"),
                _dir(f"{_SPACE_DIR}/REFS"),
                _dir(f"{_COPY_DIR}"),
            ],
            id="espace-lui-meme-depot",
        ),
        pytest.param(
            [
                _file(f"{_COPY_DIR}/HEAD", b"ref: refs/heads/main\n"),
                _file(f"{_COPY_DIR}/commondir", _ELSEWHERE),
            ],
            id="copie-renvoyee-ailleurs",
        ),
    ],
)
def test_depot_git_hors_de_son_dossier_refuse(
    members: list[tuple[tarfile.TarInfo, bytes | None]], tmp_path: Path
) -> None:
    """Critère 2 : refusé au contrôle, et de même à l'extraction (mêmes règles)."""
    archive, part = _volume(members)
    with pytest.raises(RestoreRefused) as caught:
        scan_volume(archive, "work", part)
    assert caught.value.code == "restore_git_config"
    with pytest.raises(RestoreRefused) as caught:
        extract_volume(archive, "work", part, tmp_path / "extrait")
    assert caught.value.code == "restore_git_config"


@pytest.mark.parametrize(
    ("members", "kept"),
    [
        pytest.param(
            _copy(
                ("livres/roman.yaml", b"titre: Le roman\n", 0o644), ("docs/lien", "../livres", 0)
            ),
            "docs/lien",
            id="lien-hors-de-git",
        ),
        pytest.param(
            _copy((".git/hooks/pre-commit.sample", _SCRIPT, 0o755)),
            ".git/hooks/pre-commit.sample",
            id="exemple-de-crochet",
        ),
        # Ce que git écrit pour une copie liée : chaque vue de brouillon en laisse un.
        pytest.param(
            _copy(
                (".git/worktrees/x/commondir", b"../..\n", 0o644),
                (".git/worktrees/x/gitdir", b"/ailleurs/main.views/x/.git\n", 0o644),
            ),
            ".git/worktrees/x/commondir",
            id="copie-liee",
        ),
        pytest.param(
            _copy((".git/refs/heads/commondir", b"0" * 40 + b"\n", 0o644)),
            ".git/refs/heads/commondir",
            id="branche-nommee-commondir",
        ),
        pytest.param(
            _copy(("objects/livre.yaml", b"x", 0o644), ("refs/livre.yaml", b"x", 0o644)),
            "objects/livre.yaml",
            id="dossiers-objects-et-refs-sans-HEAD",
        ),
        # Des branches nommées ainsi : leurs copies sont des dossiers, pas un dépôt.
        pytest.param(
            [
                *_copy(),
                *(_dir(f"{_SPACE_DIR}/{name}/.git") for name in ("HEAD", "objects", "refs")),
            ],
            ".git/HEAD",
            id="copies-nommees-HEAD-objects-refs",
        ),
    ],
)
def test_depot_git_ordinaire_admis(
    members: list[tuple[tarfile.TarInfo, bytes | None]], kept: str, tmp_path: Path
) -> None:
    """Critère 2, cas admis : contrôle puis extraction passent, le contenu est là."""
    archive, part = _volume(members)
    scan_volume(archive, "work", part)
    extract_volume(archive, "work", part, tmp_path / "extrait")
    assert os.path.lexists(tmp_path / "extrait" / _COPY_DIR / kept)
    assert (tmp_path / "extrait" / _COPY_DIR / ".git" / "config").is_file()


def test_sauvegarde_avec_une_vue_de_brouillon_admise(
    archive_a: bytes, instance_a: InstanceA
) -> None:
    """Critère 4 : la sauvegarde d'une instance qui a une vue de brouillon porte le renvoi
    de sa copie liée ; les contrôles l'admettent (l'aller-retour complet la restaure)."""
    archive = zipfile.ZipFile(io.BytesIO(archive_a))
    with tarfile.open(fileobj=io.BytesIO(archive.read("volumes/work.tar"))) as tar:
        assert f"{instance_a.space}/main/.git/worktrees/x/commondir" in tar.getnames()
    work = next(v for v in json.loads(archive.read(MANIFEST))["volumes"] if v["name"] == "work")
    scan_volume(archive, "work", Part(work["entry"], work["bytes"], work["sha256"]))


async def test_hors_des_espaces_rien_n_est_extrait_a_la_racine(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes, instance_a: InstanceA
) -> None:
    """La racine du volume de travail sert de HOME à git : un `.gitconfig` venu de l'archive
    n'y est jamais écrit."""
    source = zipfile.ZipFile(io.BytesIO(archive_a))
    work_tar = source.read("volumes/work.tar")
    original = tarfile.open(fileobj=io.BytesIO(work_tar))
    members = [
        (m, original.extractfile(m).read() if m.isreg() else None)  # type: ignore[union-attr]
        for m in original.getmembers()
    ]
    members.append(_file(".gitconfig", b"[core]\n\tfsmonitor = touch /tmp/ossie-pris\n"))
    crafted = _rewrite(archive_a, replace={"volumes/work.tar": _tar(members)})
    done = await _restore(admin_b, crafted)
    assert done["state"] == "done", done
    assert not (settings.work_volume_path / ".gitconfig").exists()
    assert (settings.work_volume_path / str(instance_a.space) / "main" / ".git").is_dir()


# --- Piège 3 : archive qui gonfle --------------------------------------------------------


async def test_taille_annoncee_differente_refusee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    def bigger(meta: dict[str, Any]) -> None:
        meta["volumes"][0]["bytes"] += 1

    await _refused(
        app, admin_b, settings, _rewrite(archive_a, manifest=bigger), "restore_archive_incomplete"
    )


def test_fichiers_plus_gros_que_le_tar_refuses() -> None:
    """Un membre qui annonce plus que la taille du tar (fichier creux, par exemple)."""
    rules = _TarRules("snapshots", 1000)
    info = tarfile.TarInfo("index/gros.json")
    info.size = 10**12
    with pytest.raises(RestoreRefused) as caught:
        rules.admit(info)
    assert caught.value.code == "restore_archive_incomplete"


async def test_place_insuffisante_refusee(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    archive_a: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = shutil.disk_usage

    def tiny(path: Any) -> Any:
        usage = real(path)
        return type(usage)(usage.total, usage.used, 1024)

    monkeypatch.setattr(restore_module.shutil, "disk_usage", tiny)
    before = await _state_of_b(app, settings)
    # Refusé dès l'en-tête de l'envoi, avant d'écrire le moindre octet.
    answer = await admin_b.post(
        f"{RESTORE}/upload", content=archive_a, headers={"content-type": "application/zip"}
    )
    assert answer.status_code == 507 and answer.json()["error"] == "restore_disk_space"
    assert await _state_of_b(app, settings) == before
    assert not app.state.restore.partial.exists() and not app.state.restore.upload.exists()


# --- Piège 8 : un échec au milieu laisse l'état d'avant ------------------------------------


async def test_echec_au_milieu_laisse_l_etat_d_avant(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    archive_a: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = await _state_of_b(app, settings)
    real = restore_job.db_restore

    async def failing(*args: Any, **kwargs: Any) -> Any:
        async def boom() -> None:
            raise RuntimeError("panne provoquée")

        return await real(*args, **kwargs, after_load=boom)

    monkeypatch.setattr(restore_job, "db_restore", failing)
    done = await _restore(admin_b, archive_a)
    assert done["state"] == "failed" and done["changed"] is False, done
    assert done["error"]["code"] == "restore_failed"
    # La base et les volumes sont ceux d'avant, l'application sert, la session tient.
    assert await _state_of_b(app, settings) == before
    assert (await admin_b.get("/api/session")).json()["authenticated"] is True
    assert (await admin_b.get("/api/health")).status_code == 200
    for volume in volumes(settings):
        assert not volume.staging.exists()
    assert not marker_path(settings).exists()


# --- Piège 9 : arrêt brutal ----------------------------------------------------------------


async def test_arret_apres_la_bascule_repris_au_demarrage(
    app: FastAPI,
    admin_b: AsyncClient,
    settings: Settings,
    archive_a: bytes,
    instance_a: InstanceA,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La base a basculé, l'échange des volumes n'a pas pu se faire : l'instance refuse de
    servir, puis le démarrage suivant mène l'échange au bout."""

    async def cannot(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disque indisponible")

    monkeypatch.setattr(restore_job, "finish_volumes", cannot)
    done = await _restore(admin_b, archive_a)
    assert done["state"] == "failed" and done["changed"] is True, done
    assert marker_path(settings).exists()
    refused = await admin_b.get("/api/health")
    assert refused.status_code == 503 and refused.json()["error"] == "restore_in_progress"
    monkeypatch.undo()
    restarted = create_app(settings)
    async with (
        LifespanManager(restarted, startup_timeout=60),
        AsyncClient(transport=ASGITransport(app=restarted), base_url="http://test") as http,
    ):
        assert (await http.get("/api/health")).status_code == 200
        await login(http, ADMIN_EMAIL, ADMIN_PASSWORD)
        status = (await http.get(f"{RESTORE}/status")).json()
        assert status["state"] == "done" and status["recovered"] is True
    repo = settings.work_volume_path / str(instance_a.space) / "main"
    assert _git(repo, "rev-parse", "HEAD") == instance_a.commit
    assert not marker_path(settings).exists()


async def test_arret_avant_la_bascule_rien_n_a_change(
    app: FastAPI, admin_b: AsyncClient, settings: Settings
) -> None:
    before = await _state_of_b(app, settings)
    marker = marker_path(settings)
    restore_job.write_json(marker, {"id": str(uuid.uuid4()), "step": "extracted"})
    for volume in volumes(settings):
        (volume.new / "a-moitie").mkdir(parents=True)
    restarted = create_app(settings)
    async with (
        LifespanManager(restarted, startup_timeout=60),
        AsyncClient(transport=ASGITransport(app=restarted), base_url="http://test") as http,
    ):
        assert (await http.get("/api/health")).status_code == 200
        await login(http, B_EMAIL, B_PASSWORD)
        status = (await http.get(f"{RESTORE}/status")).json()
        assert status["state"] == "failed" and status["changed"] is False
        assert status["error"]["code"] == "restore_interrupted"
    assert not marker.exists()
    for volume in volumes(settings):
        assert not volume.staging.exists()
    assert await _state_of_b(app, settings) == before


# --- Piège 12 : ancienne sauvegarde de la même instance -------------------------------------


async def test_un_cookie_emis_avant_la_restauration_ne_vaut_plus(
    app: FastAPI, admin_b: AsyncClient, settings: Settings
) -> None:
    """La sauvegarde de B restaurée dans B : le compte existe dans l'archive, avec le même
    identifiant, et le cookie d'avant serait reconnu sans la révocation."""
    answer = await admin_b.post("/api/admin/backup")
    assert answer.status_code == 200
    ready = await _upload(admin_b, answer.content)
    assert ready["summary"]["your_account_present"] is True
    assert ready["summary"]["your_account_admin"] is True
    cookie = dict(admin_b.cookies)
    done = await _restore(admin_b, answer.content)
    assert done["state"] == "done", done
    admin_b.cookies.clear()
    admin_b.cookies.update(cookie)
    assert (await admin_b.get("/api/session")).json()["authenticated"] is False
    await login(admin_b, B_EMAIL, B_PASSWORD)
    assert (await admin_b.get("/api/session")).json()["authenticated"] is True


# --- Droits, envoi, ménage ------------------------------------------------------------------


async def test_sans_la_capacite_403(app: FastAPI, client: AsyncClient, archive_a: bytes) -> None:
    """Critère 6."""
    assert (await client.post(f"{RESTORE}/upload", content=b"x")).status_code == 401
    await client.post("/api/setup", json={"email": B_EMAIL, "password": B_PASSWORD})
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO users (email, password_hash, role) VALUES ($1, $2, 'user')",
            "vendeur@example.com",
            hash_password("motdepasse-solide"),
        )
    await login(client, "vendeur@example.com", "motdepasse-solide")
    assert (await client.post(f"{RESTORE}/upload", content=archive_a)).status_code == 403
    assert (await client.get(f"{RESTORE}/status")).status_code == 403
    start = await client.post(f"{RESTORE}/start", json={"token": "x", "confirmation": "RESTORE"})
    assert start.status_code == 403
    assert (await client.delete(RESTORE)).status_code == 403


async def test_archive_envoyee_sans_type_controlee_comme_les_autres(
    admin_b: AsyncClient, archive_a: bytes
) -> None:
    """Ticket a824c514 : l'archive part en flux quel que soit son type déclaré. Envoyée
    sans `Content-Type` par qui tient le droit, elle est reçue entière et contrôlée."""
    answer = await admin_b.post(f"{RESTORE}/upload", content=archive_a)
    assert answer.status_code == 202, answer.text
    assert "content-type" not in answer.request.headers
    assert answer.json()["total"] == len(archive_a)
    ready = await _wait(admin_b, answer.json()["id"], {"ready", "refused"})
    assert ready["state"] == "ready", ready


async def test_archive_abandonnee_supprimee(
    app: FastAPI, admin_b: AsyncClient, settings: Settings, archive_a: bytes
) -> None:
    """Piège 21 : une archive envoyée puis laissée, ou abandonnée, ne reste pas."""
    ready = await _upload(admin_b, archive_a)
    state = app.state.restore
    assert state.upload.exists()
    assert not purge_stale(state)
    assert purge_stale(state, now=state.upload.stat().st_mtime + STALE_SECONDS + 1)
    assert not state.upload.exists()
    assert (await admin_b.get(f"{RESTORE}/status")).json()["error"]["code"] == "restore_expired"
    stale = await admin_b.post(
        f"{RESTORE}/start", json={"token": ready["id"], "confirmation": "RESTORE"}
    )
    assert stale.status_code == 409 and stale.json()["error"] == "restore_not_found"
    await _upload(admin_b, archive_a)
    assert (await admin_b.delete(RESTORE)).status_code == 204
    assert not state.upload.exists()


async def test_envoi_interrompu_ne_laisse_rien(
    app: FastAPI, admin_b: AsyncClient, settings: Settings
) -> None:
    """Piège 21 : la connexion coupée au milieu de l'envoi."""
    cookie = "; ".join(f"{k}={v}" for k, v in admin_b.cookies.items())
    messages = [
        {"type": "http.request", "body": b"PK" + b"x" * 1000, "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive() -> dict[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"{RESTORE}/upload",
        "raw_path": f"{RESTORE}/upload".encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"test"), (b"cookie", cookie.encode())],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    # La déconnexion remonte, ou se termine en 500 : seul compte ce qui reste sur le disque.
    with contextlib.suppress(Exception):
        await app(scope, receive, send)
    state = app.state.restore
    assert not state.partial.exists() and not state.upload.exists()


def test_route_d_envoi_sans_tampon_dans_nginx() -> None:
    """Pièges 4 et 5 : la route d'envoi accepte une grosse archive sans la mettre en
    tampon sur le disque de nginx, et ne coupe pas un envoi de plusieurs minutes."""
    path = Path(__file__).parents[2] / "frontend" / "nginx.conf"
    if not path.exists():
        pytest.skip("frontal absent de cette copie du dépôt (banc de test du serveur)")
    conf = path.read_text()
    block = conf.split("location = /api/admin/restore/upload", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 0;" in block
    assert "proxy_request_buffering off;" in block
    assert "proxy_read_timeout 3600s;" in block
