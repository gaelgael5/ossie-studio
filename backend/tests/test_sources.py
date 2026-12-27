from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.sources.manifest import (
    ManifestError,
    manifest_from_mapping,
    parse_manifest,
)
from ossie_studio.sources.paths import is_valid_source_slug, safe_source_path
from ossie_studio.sources.service import read_sources_tree
from tests.conftest import bootstrap_admin, create_plain_user, login, wire_fake_idp
from tests.fake_forge import GOOD_TOKEN, fake_github_app
from tests.space_connection_helpers import insert_space


# ---------------------------------------------------------------------------
# Unités : garde de chemin, manifeste, lecture d'arbre (sans git)
# ---------------------------------------------------------------------------
def test_manifeste_cles_inconnues_non_textuelles_refus_nomme() -> None:
    """Ticket 68c4c00a : des clés inconnues de types différents (`1`, `true`, `null`,
    une date) levaient TypeError au tri ; refus nommé, une entrée par clé, ordre stable."""
    with pytest.raises(ManifestError) as exc:
        parse_manifest("1: a\ntrue: b\nnull: c\n2024-01-01: d\n")
    unknown = [f for f in exc.value.fields if f.startswith("unknown_key:")]
    # `true` et `1` sont la même clé pour un dictionnaire Python (True == 1) : trois
    # clés inconnues, toutes signalées.
    assert unknown == ["unknown_key:1", "unknown_key:2024-01-01", "unknown_key:None"]
    # Manifeste par ailleurs valide, `on: true` et `notes: x` ajoutés (critère 2).
    head = "version: 2\nslug: cmd\nlabel: Commandes\ntype: git\nconnection: c1\n"
    with pytest.raises(ManifestError) as top:
        parse_manifest(head + "parameters: {repository: org/api, branch: main}\non: true\n"
                       "notes: x\n")  # fmt: skip
    assert [f for f in top.value.fields if f.startswith("unknown_key:")] == [
        "unknown_key:True",
        "unknown_key:notes",
    ]
    # Même cause dans les clés de `parameters`.
    with pytest.raises(ManifestError) as params:
        parse_manifest(head + "parameters: {repository: org/api, branch: main, on: x, notes: y}\n")
    assert {"unknown_key:parameters.True", "unknown_key:parameters.notes"} <= set(
        params.value.fields
    )


def test_slug_valide_et_invalide() -> None:
    assert is_valid_source_slug("api-boutique")
    assert not is_valid_source_slug("API")
    assert not is_valid_source_slug("../evil")
    assert not is_valid_source_slug("a/b")
    assert not is_valid_source_slug("")


@pytest.mark.parametrize("slug", ["crm\n", "crm\r\n", "\ncrm", "crm\n\n"])
def test_slug_avec_saut_de_ligne_refuse(slug: str) -> None:
    """Ticket 9f2c134d : `$` accepte un saut de ligne final ; le slug devient un nom de
    dossier, il est refusé comme tout slug invalide, y compris dans un manifeste."""
    assert not is_valid_source_slug(slug)
    with pytest.raises(ManifestError) as exc:
        manifest_from_mapping({"slug": slug, "label": "CRM", "type": "git"})
    assert "slug_invalid" in exc.value.fields
    assert is_valid_source_slug("crm")


def test_safe_source_path_refuse_la_traversee(tmp_path: Path) -> None:
    (tmp_path / "sources").mkdir()
    assert safe_source_path(tmp_path, "ok").name == "ok"
    with pytest.raises(ValueError):
        safe_source_path(tmp_path, "../../etc")


def test_manifest_valide_et_rejets() -> None:
    manifest = manifest_from_mapping(
        {
            "version": 2,
            "slug": "cmd",
            "label": "Commandes",
            "type": "git",
            "connection": "c1",
            "parameters": {"repository": "org/api", "branch": "main", "parsers": ["markdown"]},
        }
    )
    assert manifest.type == "git"
    # Clé inconnue refusée.
    with pytest.raises(ManifestError) as exc:
        manifest_from_mapping(
            {
                "version": 2,
                "slug": "cmd",
                "label": "Commandes",
                "type": "git",
                "connection": "c1",
                "parameters": {"repository": "org/api", "branch": "main", "parsers": ["markdown"]},
                "schema": "x",
            }
        )
    assert "unknown_key:schema" in exc.value.fields
    # Git sans dépôt ni branche refusé.
    with pytest.raises(ManifestError) as exc2:
        manifest_from_mapping(
            {
                "version": 2,
                "slug": "c",
                "label": "l",
                "type": "git",
                "connection": "c1",
                "parameters": {},
            }
        )
    assert "repository_required" in exc2.value.fields
    assert "branch_required" in exc2.value.fields


@pytest.mark.parametrize(
    "branch", ["--upload-pack=touch x", "-b", ".cache", "a..b", "a:b", "main lock", "x.lock"]
)
def test_manifest_branche_invalide_refusee(branch: str) -> None:
    """Ticket 65931471 : un nom de branche que git lirait comme une option, ou qui n'est
    pas un nom de branche git, est refusé à la déclaration comme dans un manifeste poussé
    hors d'Ossie."""
    from ossie_studio.sources.manifest import parse_manifest

    params = {"repository": "org/api", "branch": branch, "parsers": ["markdown"]}
    with pytest.raises(ManifestError) as refused:
        manifest_from_mapping(
            {"version": 2, "slug": "c", "label": "l", "type": "git", "connection": "c1",
             "parameters": params}
        )  # fmt: skip
    assert "branch_invalid" in refused.value.fields
    pushed = (
        "version: 2\nslug: c\nlabel: l\ntype: git\nconnection: c1\nparameters:\n"
        f"  repository: org/api\n  branch: '{branch}'\n  parsers: [markdown]\n"
    )
    with pytest.raises(ManifestError) as read:
        parse_manifest(pushed)
    assert "branch_invalid" in read.value.fields
    for valid in ("main", "feature/acme-42", "release-1.2"):
        params["branch"] = valid
        manifest_from_mapping(
            {"version": 2, "slug": "c", "label": "l", "type": "git", "connection": "c1",
             "parameters": params}
        )  # fmt: skip


def test_manifest_roundtrip_yaml() -> None:
    from ossie_studio.sources.manifest import dump_manifest

    manifest = manifest_from_mapping(
        {
            "version": 2,
            "slug": "cmd",
            "label": "Commandes",
            "type": "postgres",
            "connection": "db1",
            "parameters": {"database": "ventes", "schemas": ["public"]},
        }
    )
    text = dump_manifest(manifest)
    assert parse_manifest(text).parameters["database"] == "ventes"


def test_manifest_version_1_cles_francaises_converti() -> None:
    from ossie_studio.sources.manifest import dump_manifest

    # Un dépôt existant garde des manifestes version 1 (clés françaises) : ils
    # restent lisibles et sont convertis vers les clés anglaises.
    legacy = (
        "version: 1\nslug: cmd\nlabel: Commandes\ntype: git\nconnexion: c1\n"
        "parametres:\n  depot: org/api\n  branche: main\n  repertoires: [src]\n"
        "  parseurs: [markdown]\n  exclusions: ['**/test/**']\n"
        "tri:\n  - {target: object-name, pattern: 'Tmp*', kind: glob}\n"
    )
    manifest = parse_manifest(legacy)
    assert manifest.connection == "c1"
    assert manifest.parameters == {
        "repository": "org/api",
        "branch": "main",
        "directories": ["src"],
        "parsers": ["markdown"],
        "exclusions": ["**/test/**"],
    }
    assert manifest.triage == [{"target": "object-name", "pattern": "Tmp*", "kind": "glob"}]
    # Réécrit, il passe en version 2, clés anglaises uniquement.
    text = dump_manifest(manifest)
    assert text.startswith("version: 2\n")
    for french in ("connexion", "parametres", "depot", "branche", "repertoires", "parseurs"):
        assert f"{french}:" not in text
    assert "triage:" in text and "\ntri:" not in text
    # Base de données : `base` devient `database`.
    db = parse_manifest(
        "version: 1\nslug: v\nlabel: V\ntype: postgres\nconnexion: db1\n"
        "parametres:\n  base: ventes\n"
    )
    assert db.parameters == {"database": "ventes"}


def test_manifest_version_2_refuse_les_cles_francaises() -> None:
    with pytest.raises(ManifestError) as exc:
        parse_manifest(
            "version: 2\nslug: cmd\nlabel: C\ntype: git\nconnexion: c1\n"
            "parametres:\n  depot: org/api\n  branche: main\n  parseurs: [markdown]\n"
        )
    assert "unknown_key:connexion" in exc.value.fields
    assert "unknown_key:parametres" in exc.value.fields


def test_read_sources_tree_signale_les_erreurs(tmp_path: Path) -> None:
    base = tmp_path / "sources"
    (base / "bonne").mkdir(parents=True)
    (base / "bonne" / "manifest.yaml").write_text(
        "version: 1\nslug: bonne\nlabel: B\ntype: git\nconnexion: c1\n"
        "parametres:\n  depot: org/api\n  branche: main\n  parseurs:\n    - markdown\n",
        encoding="utf-8",
    )
    (base / "sans-manifeste").mkdir()
    entries = {e.slug: e for e in read_sources_tree(tmp_path)}
    assert entries["bonne"].manifest is not None
    assert entries["sans-manifeste"].error == "manifest_missing"


# ---------------------------------------------------------------------------
# Intégration : API git-backed
# ---------------------------------------------------------------------------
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


@pytest.fixture
async def branch(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> tuple[AsyncClient, str, str, str]:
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
    connection = (await client.get("/api/connections")).json()["connections"][0]
    url = _seed_bare(tmp_path / "git")
    async with app.state.pool.acquire() as conn:
        space_id = await insert_space(conn, name="modele", like=connection["id"], repo_url=url)
    # La forge que citent les sources est la connexion du dépôt, copiée dans l'espace avec
    # le même slug (tickets d6c0e8f2 et fd8c350e : une source ne cite qu'une connexion de
    # son espace, et la connexion du dépôt en est une).
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    branch_id = base.json()["id"]
    # La source référence la connexion par son slug (lisible et stable).
    return client, str(space_id), str(branch_id), connection["slug"]


def _view(tmp_path: Path, space_id: str) -> Path:
    """Ce que voit la personne : la branche publiée avec son brouillon (vue éphémère)."""
    views = [
        p for p in (tmp_path / "work" / space_id / ".work~principale.views").glob("*") if p.is_dir()
    ]
    assert views, "aucune vue de brouillon"
    return views[0]


def _git_body(connection_id: str, **over: object) -> dict[str, object]:
    body: dict[str, object] = {
        "slug": "api-boutique",
        "label": "API boutique",
        "type": "git",
        "connection": connection_id,
        "parameters": {"repository": "octocat/r0", "branch": "main", "directories": ["src"]},
    }
    body.update(over)
    # Une source Git doit choisir au moins un parseur ; on en met un par défaut.
    params = body.get("parameters")
    if isinstance(params, dict) and "parsers" not in params:
        body["parameters"] = {**params, "parsers": ["jsonschema-demo"]}
    return body


async def test_declarer_git_source_ecrit_le_manifeste(
    branch: tuple[AsyncClient, str, str, str], tmp_path: Path
) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(base, json=_git_body(connection_id))
    assert r.status_code == 201, r.text
    listed = (await client.get(base)).json()["sources"]
    assert any(s["slug"] == "api-boutique" and s["ok"] for s in listed)
    # Le manifeste existe dans la copie de travail et ne contient aucun secret.
    manifest = _view(tmp_path, space_id) / "sources" / "api-boutique" / "manifest.yaml"
    content = manifest.read_text(encoding="utf-8")
    assert "type: git" in content
    assert GOOD_TOKEN not in content
    assert connection_id in content  # référence la connexion, pas le secret


async def test_slug_deja_pris_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await client.post(base, json=_git_body(connection_id))
    again = await client.post(base, json=_git_body(connection_id))
    assert again.status_code == 409
    assert again.json()["error"] == "source_slug_taken"


async def test_declarer_sur_une_autre_branche_une_source_collectee_autrement_refuse(
    branch: tuple[AsyncClient, str, str, str], app: FastAPI
) -> None:
    """Décision de Gael (ticket e59f8a26) : le raw est commun à l'espace ; une branche ne
    déclare pas sous le même nom une source collectée avec d'autres réglages. Refus nommé,
    rien d'écrit ; mêmes réglages : déclarée ; sur la branche qui la porte déjà, le refus
    habituel garde sa priorité."""
    from ossie_studio.sources.raw_store import CollectionInfo, db_store_collection

    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    assert (await client.post(base, json=_git_body(connection_id))).status_code == 201
    (declared,) = (await client.get(base)).json()["sources"]
    async with app.state.pool.acquire() as conn:
        await db_store_collection(
            conn,
            uuid.UUID(space_id),
            "api-boutique",
            before={},
            after={"a.schema.yaml": "title: A\n"},
            info=CollectionInfo(
                branch_slug="work/principale",
                source_type="git",
                source_connection=declared["connection"]["slug"],
                source_parameters=declared["parameters"],
            ),
        )
    child = await client.post(
        f"/api/spaces/{space_id}/branches/child", json={"new_ref": "work/feature"}
    )
    assert child.status_code == 201, child.text
    other = f"/api/spaces/{space_id}/branches/{child.json()['id']}/sources"
    divergent = _git_body(
        connection_id,
        parameters={"repository": "octocat/r0", "branch": "main", "directories": ["lib"]},
    )
    refused = await client.post(other, json=divergent)
    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "error": "source_collected_with_other_settings",
        "error_args": {"slug": "api-boutique", "fields": "parameters.directories"},
    }
    assert (await client.get(other)).json()["sources"] == []
    same = await client.post(other, json=_git_body(connection_id))
    assert same.status_code == 201, same.text
    taken = await client.post(base, json=divergent)
    assert taken.status_code == 409 and taken.json()["error"] == "source_slug_taken"


async def test_branche_inexistante_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(
        base,
        json=_git_body(connection_id, parameters={"repository": "octocat/r0", "branch": "absente"}),
    )
    assert r.status_code == 400
    assert "branch_not_found" in r.json()["error_args"]["fields"]


async def test_connexion_mauvais_genre_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, _ = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    unknown = str(uuid.uuid4())
    r = await client.post(base, json=_git_body(unknown))
    # Aucune forge de l'espace ne porte ce slug (ticket d6c0e8f2) : refus nommé.
    assert (r.status_code, r.json()) == (
        400,
        {"error": "source_connection_not_in_space", "error_args": {"connection": unknown}},
    )


async def test_cle_inconnue_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(
        base,
        json=_git_body(
            connection_id, parameters={"repository": "octocat/r0", "branch": "main", "zzz": "x"}
        ),
    )
    assert r.status_code == 400
    assert "unknown_key:parameters.zzz" in r.json()["error_args"]["fields"]


async def test_git_sans_parseur_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    # Corps construit à la main pour ne PAS injecter de parseur par défaut.
    r = await client.post(
        base,
        json={
            "slug": "api-boutique",
            "label": "API boutique",
            "type": "git",
            "connection": connection_id,
            "parameters": {"repository": "octocat/r0", "branch": "main"},
        },
    )
    assert r.status_code == 400
    assert "parsers_required" in r.json()["error_args"]["fields"]


async def test_git_parseur_inconnu_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(
        base,
        json=_git_body(
            connection_id,
            parameters={"repository": "octocat/r0", "branch": "main", "parsers": ["cobol"]},
        ),
    )
    assert r.status_code == 400
    assert r.json()["error"] == "parseur_unknown"
    assert r.json()["error_args"]["id"] == "cobol"


async def test_slug_traversant_refuse(branch: tuple[AsyncClient, str, str, str]) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(base, json=_git_body(connection_id, slug="../evil"))
    assert r.status_code == 400
    assert "slug_invalid" in r.json()["error_args"]["fields"]


async def test_slug_avec_saut_de_ligne_jamais_un_nom_de_dossier(
    branch: tuple[AsyncClient, str, str, str], tmp_path: Path
) -> None:
    """Ticket 9f2c134d : à la déclaration, la saisie est rognée (comportement existant) ;
    un saut de ligne n'arrive jamais dans un nom de dossier. Dans l'adresse, le slug n'est
    pas rogné : il est refusé comme tout slug invalide."""
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    r = await client.post(base, json=_git_body(connection_id, slug="crm\n"))
    assert (r.status_code, r.json()["slug"]) == (201, "crm"), r.text
    sources = _view(tmp_path, space_id) / "sources"
    assert sorted(p.name for p in sources.iterdir()) == [".gitkeep", "crm"]
    for path in (f"{base}/crm%0A/impacts", f"{base}/crm%0A"):
        refused = await client.get(path) if path.endswith("impacts") else await client.delete(path)
        assert refused.status_code == 404, (path, refused.text)
        assert refused.json()["error"] == "source_not_found"
    after = _view(tmp_path, space_id) / "sources"
    assert sorted(p.name for p in after.iterdir()) == [".gitkeep", "crm"]


async def test_supprimer_source(branch: tuple[AsyncClient, str, str, str], app: FastAPI) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await client.post(base, json=_git_body(connection_id))
    # Un index de collecte existe pour la source (comme après une collecte).
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, cible, statut, "
            "message) VALUES ($1, 'api-boutique', 'a.cs', 'c', 'raw', 'ok', '')",
            uuid.UUID(space_id),
        )
    deleted = await client.delete(f"{base}/api-boutique")
    assert deleted.status_code == 204
    assert (await client.get(base)).json()["sources"] == []
    # L'index part avec la source.
    async with app.state.pool.acquire() as conn:
        left = await conn.fetchval(
            "SELECT count(*) FROM scan_files WHERE source_slug = 'api-boutique'"
        )
    assert left == 0


async def test_liste_reservee_a_la_capacite(
    branch: tuple[AsyncClient, str, str, str], app: FastAPI
) -> None:
    _client, space_id, branch_id, _ = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await create_plain_user(app, "lambda@example.org", "mot-de-passe-solide")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lambda@example.org", "mot-de-passe-solide")
        r = await other.get(base)
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Intégration : sources OpenAPI (dépôt de contrats)
# ---------------------------------------------------------------------------


async def _declare_local_git(
    client: AsyncClient,
    base: str,
    connection_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une source Git dont la collecte lit un dépôt local (le dépôt de la forge factice
    n'existe pas) : deux schémas JSON sous `src/`."""
    from tests.test_collect_service import _make_bare_with

    url, _work = _make_bare_with(
        tmp_path,
        "depot-local",
        {
            "src/a.schema.json": '{"$id": "a.schema.json", "type": "object"}',
            "src/b.schema.json": '{"$id": "b.schema.json", "type": "object"}',
        },
    )

    class _LocalStrategy:
        def git_clone_url(self, _base: str, _repository: str) -> str:
            return url

        def git_username(self) -> str:
            return "x"

    from ossie_studio.sources import source_actions

    r = await client.post(base, json=_git_body(connection_id, slug="api-paiement"))
    assert r.status_code == 201, r.text
    # La déclaration a vérifié la branche auprès de la forge factice ; la collecte lit
    # le dépôt local.
    monkeypatch.setattr(source_actions, "get_strategy", lambda _forge: _LocalStrategy())


async def test_table_de_travail_apres_collecte(
    branch: tuple[AsyncClient, str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await _declare_local_git(client, base, connection_id, tmp_path, monkeypatch)
    await client.post(f"{base}/api-paiement/collect")
    # L'index de travail porte le fichier vu, sa cible et son statut de traitement.
    scan = (await client.get(f"{base}/api-paiement/scan")).json()["fichiers"]
    row = next(f for f in scan if f["path"] == "src/a.schema.json")
    assert row["cible"] == "raw"
    assert row["statut"] == "traité"
    assert row["crc"]


async def test_collecte_longue_suivie_en_tache_de_fond(
    branch: tuple[AsyncClient, str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Collecte « longue » (aucune attente) : 202 tout de suite, la tâche continue
    # côté serveur et l'état se suit jusqu'au rapport — même sans la requête.
    import asyncio

    from ossie_studio.api import sources as sources_api

    monkeypatch.setattr(sources_api, "COLLECT_WAIT_SECONDS", 0.0)
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    assert (await client.get(f"{base}/api-paiement/collect")).json() == {"state": "idle"}
    await _declare_local_git(client, base, connection_id, tmp_path, monkeypatch)
    started = await client.post(f"{base}/api-paiement/collect")
    assert started.status_code == 202, started.text
    assert started.json()["state"] == "running"
    status: dict[str, object] = {}
    for _ in range(200):
        status = (await client.get(f"{base}/api-paiement/collect")).json()
        if status["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert status["state"] == "done", status
    report = status["report"]
    assert isinstance(report, dict) and report["added"] == 2
    # Avancement : toutes les étapes franchies, la barre au bout.
    progress = status["progress"]
    assert isinstance(progress, dict)
    assert progress["done"][-3:] == ["process", "resolve", "write"]
    assert progress["step"] == ""
    assert progress["processed"] == progress["total"] == 2


async def test_arreter_la_collecte_etat_arretee_connexion_rendue_et_droit_exige(
    branch: tuple[AsyncClient, str, str, str], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Décision de Gael (ticket 3abe7ca7) : `POST …/collect/stop`, avec le droit qui permet
    de lancer la collecte. La tâche est annulée, l'état devient « arrêtée », la connexion du
    pool qu'elle tenait est rendue ; sans collecte en cours, rien n'est fait."""
    import asyncio

    import asyncpg

    from ossie_studio.api import sources as sources_api
    from ossie_studio.sources import source_actions

    monkeypatch.setattr(sources_api, "COLLECT_WAIT_SECONDS", 0.0)
    held: list[asyncpg.Connection] = []
    entered = asyncio.Event()

    async def frozen(pool: asyncpg.Pool, *_args: object, **_kw: object) -> dict[str, object]:
        # Une étape qui tient une connexion (ticket 098123c3 : la tâche n'en tient plus
        # d'un bout à l'autre, chaque étape en base emprunte la sienne).
        async with pool.acquire() as conn:
            held.append(conn)
            entered.set()
            await asyncio.Event().wait()  # une base qui ne répond plus
        return {}

    monkeypatch.setattr(source_actions, "collect", frozen)
    client, space_id, branch_id, _ = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources/api/collect"
    idle = await client.post(f"{base}/stop")
    assert idle.status_code == 200 and idle.json() == {"state": "idle"}
    started = await client.post(base)
    assert started.status_code == 202, started.text
    await asyncio.wait_for(entered.wait(), timeout=5)

    await create_plain_user(app, "lambda@example.org", "mot-de-passe-solide")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lambda@example.org", "mot-de-passe-solide")
        assert (await other.post(f"{base}/stop")).status_code == 403
    assert (await client.get(base)).json()["state"] == "running"

    stopped = await client.post(f"{base}/stop")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["state"] == "stopped" and stopped.json()["error"] is None
    assert (await client.get(base)).json()["state"] == "stopped"
    with pytest.raises(asyncpg.InterfaceError):  # rendue au pool : plus utilisable
        await held[0].fetchval("SELECT 1")


async def test_collecte_qui_attend_le_verrou_ou_la_descente_ne_tient_aucune_connexion(
    branch: tuple[AsyncClient, str, str, str],
    app: FastAPI,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 098123c3, critère 2 : pendant l'attente du verrou de la source et pendant la
    descente du code, la tâche de collecte n'emprunte aucune connexion du pool. Avant, elle
    en tenait une d'un bout à l'autre : dix collectes en attente vidaient le pool."""
    import asyncio
    from typing import Literal

    import asyncpg

    from ossie_studio.api import sources as sources_api

    monkeypatch.setattr(sources_api, "COLLECT_WAIT_SECONDS", 0.0)
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await _declare_local_git(client, base, connection_id, tmp_path, monkeypatch)
    pool: asyncpg.Pool = app.state.pool

    async def no_connection_held() -> bool:
        # Les requêtes de l'écran ont rendu les leurs : seule la tâche pourrait en tenir.
        for _ in range(100):
            if pool.get_size() - pool.get_idle_size() == 0:
                return True
            await asyncio.sleep(0.02)
        return False

    waiting = asyncio.Event()

    class _WatchedLock(asyncio.Lock):
        async def acquire(self) -> Literal[True]:
            waiting.set()
            return await super().acquire()

    lock = _WatchedLock()
    await lock.acquire()  # une autre collecte de la même source tourne
    waiting.clear()
    collector = app.state.source_collector
    monkeypatch.setitem(collector._locks, f"{space_id}/api-paiement", lock)

    downloader = app.state.source_downloader
    real_download = downloader.download
    downloading, release = asyncio.Event(), asyncio.Event()

    async def slow_download(*args: object, **kwargs: object) -> str:
        downloading.set()
        await release.wait()  # une forge lente
        result: str = await real_download(*args, **kwargs)
        return result

    monkeypatch.setattr(downloader, "download", slow_download)

    started = await client.post(f"{base}/api-paiement/collect")
    assert started.status_code == 202, started.text
    await asyncio.wait_for(waiting.wait(), timeout=10)
    assert await no_connection_held(), "connexion tenue pendant l'attente du verrou"

    lock.release()
    await asyncio.wait_for(downloading.wait(), timeout=10)
    assert await no_connection_held(), "connexion tenue pendant la descente du code"

    release.set()
    status: dict[str, object] = {}
    for _ in range(200):
        status = (await client.get(f"{base}/api-paiement/collect")).json()
        if status["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert status["state"] == "done", status
    report = status["report"]
    assert isinstance(report, dict) and report["added"] == 2


async def test_collecte_en_echec_rapporte_l_erreur(
    branch: tuple[AsyncClient, str, str, str],
) -> None:
    client, space_id, branch_id, _ = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    failed = await client.post(f"{base}/inconnue/collect")
    assert failed.status_code == 404
    assert failed.json()["error"] == "source_not_found"
    status = (await client.get(f"{base}/inconnue/collect")).json()
    assert status["state"] == "failed"
    assert status["error"]["error"] == "source_not_found"


async def test_rechercher_les_contrats_refuse_une_source_non_git(
    branch: tuple[AsyncClient, str, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ticket 56be38c6 : « Rechercher les contrats » ne vaut que pour une source Git.
    client, space_id, branch_id, _ = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    from ossie_studio.sources import source_actions

    entrepot = manifest_from_mapping(
        {
            "version": 2,
            "slug": "entrepot",
            "label": "Entrepôt",
            "type": "postgres",
            "connection": "pg",
            "parameters": {"database": "ventes"},
        }
    )

    async def existing(*_args: object) -> object:
        return entrepot

    monkeypatch.setattr(source_actions, "existing_manifest", existing)
    r = await client.post(f"{base}/entrepot/openapi-search")
    assert r.status_code == 400, r.text
    assert "not_git_source" in r.text
    monkeypatch.undo()
    r = await client.post(f"{base}/inconnue/openapi-search")
    assert r.status_code == 404, r.text
