from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI

from ossie_studio.drafts.revert import Selection, plan_revert
from ossie_studio.drafts.store import DraftObject
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.demo import _key_from_path
from ossie_studio.sources.collect import CollectionError, SourceCollector
from ossie_studio.sources.collect_core import (
    TechEntry,
    TechManifest,
    dump_tech_manifest,
    parse_tech_manifest,
)
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.exclusion_prune import Pruned, db_prune_excluded_raw, prune_excluded
from ossie_studio.sources.manifest import SourceManifest, dump_manifest, manifest_from_mapping
from ossie_studio.sources.raw_store import (
    STATE_MODIFIED,
    STATE_NEW,
    STATE_UNCHANGED,
    db_get_raw_collection,
    db_get_raw_object,
    db_list_raw_objects,
    db_load_raw_files,
)
from ossie_studio.sources.service import declare_source, delete_source, update_source
from ossie_studio.spaces.views import DraftState, DraftViewManager
from tests.draft_helpers import DraftCollector, draft_workdir, raw_copy_dir


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.email=a@a", "-c", "user.name=a", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def _schema(title: str) -> str:
    return f'{{"title": "{title}", "type": "object"}}'


def _make_bare_with(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[str, Path]:
    bare = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    work = tmp_path / f"{name}-seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for rel, content in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(content, encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "seed")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")
    return f"file://{bare}", work


def _push(work: Path) -> None:
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "change")
    _git(work, "push", "-q", "origin", "main")


@pytest.fixture
async def setup(app: FastAPI, tmp_path: Path) -> tuple[DraftCollector, GitSpace, Path, Path]:
    space_url, _ = _make_bare_with(tmp_path, "space", {"README.md": "x"})
    manager, workdir, space = await draft_workdir(app, tmp_path, space_url)
    collector = DraftCollector(
        SourceDownloader(tmp_path / "volume"), manager, workdir, tmp_path / "raw-en-base"
    )
    return collector, space, tmp_path, Path(space_url.removeprefix("file://"))


async def _base_branch(collector: SourceCollector, space: GitSpace) -> None:
    await collector._workdir.create_base_branch(
        space.id, "work/principale", space.repo_url, "x", None
    )


def _raw(tmp_path: Path, space: GitSpace, slug: str = "api") -> Path:
    """Le raw de la source tel que la dernière collecte l'a inscrit en base, recopié pour
    lecture par `DraftCollector` (la collecte n'écrit plus dans le brouillon, ticket
    1e5b3664). `space` : gardé pour les tests qui l'importent."""
    del space
    return raw_copy_dir(tmp_path / "raw-en-base", slug)


async def _draft(collector: DraftCollector) -> tuple[int, dict[str, bytes | None]]:
    """(révision, objets) du brouillon de la personne qui collecte."""
    state = await collector.dw._state()
    return state.revision, {o.path: o.content for o in state.objects}


def _assert_no_raw_in_work(tmp_path: Path) -> None:
    """Rien sous `sources/<source>/raw/` dans le volume de travail (dépôts, vues)."""
    found = [p for p in (tmp_path / "work").rglob("raw") if p.parent.parent.name == "sources"]
    assert found == []


async def _nothing_written(
    collector: DraftCollector, tmp_path: Path, space: GitSpace, slug: str = "api"
) -> None:
    """Rien n'a été écrit : ni brouillon, ni raw, en base comme sur le volume de travail
    (une recherche de contrats ou de diagrammes ne collecte pas)."""
    assert await _draft(collector) == (0, {})
    _assert_no_raw_in_work(tmp_path)
    async with collector._pool.acquire() as conn:
        assert await db_load_raw_files(conn, space.id, slug) == {}


async def _collect(collector, space, source_url, *, force=False, exclusions=None):
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=source_url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=force,
        exclusions=exclusions,
    )


async def test_premiere_collecte_ecrit_les_schemas(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    report = await _collect(collector, space, src)
    assert report.added == 2
    raw = _raw(tmp_path, space)
    assert (raw / "a.schema.yaml").is_file() and (raw / "b.schema.yaml").is_file()
    assert (raw / "manifest-jsonschema-demo.yaml").is_file()


async def test_csharp_classes_partielles_une_seule_collecte(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:

    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "foo1.cs": "namespace App; public partial class Foo { public int A { get; set; } }",
            "foo2.cs": "namespace App; public partial class Foo { public int B { get; set; } }",
        },
    )
    await _collect(collector, space, src)
    raw = _raw(tmp_path, space)
    # Les deux parties fusionnent en un seul schéma dès la première collecte.
    schema = load_schema((raw / "app-foo.schema.yaml").read_text(encoding="utf-8"))
    assert set(schema["properties"]) == {"A", "B"}


async def test_resolution_references_croisees_entre_fichiers(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:

    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    # Deux classes C# dans deux fichiers : chacune son schéma, donc deux groupes
    # distincts. Le parseur laisse Ligne en x-unresolved-type ; le socle résout.
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "commande.cs": "namespace App; public class Commande { public Ligne L { get; set; } }",
            "ligne.cs": "namespace App; public class Ligne { public int N { get; set; } }",
        },
    )
    report = await _collect(collector, space, src)
    assert report.resolved == 1
    raw = _raw(tmp_path, space)
    commande = load_schema((raw / "app-commande.schema.yaml").read_text(encoding="utf-8"))
    assert commande["properties"]["L"]["$ref"] == "app-ligne.schema.yaml"
    # Idempotent : une 2e collecte sans changement ne change rien.
    second = await _collect(collector, space, src)
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)


async def test_markdown_copie_les_documents_et_exclut_node_modules(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {"README.md": "# Titre\n\ntexte", "node_modules/pkg/x.md": "# ignore\n"},
    )
    await _collect(collector, space, src)
    raw = _raw(tmp_path, space)
    # Le document est recopié sous raw/docs/ en conservant son chemin, et indexé.
    assert (raw / "docs" / "README.md").is_file()
    assert (raw / "docs-index.yaml").is_file()
    # node_modules est exclu du scan par défaut.
    assert not (raw / "docs" / "node_modules").exists()


async def test_collecte_idempotente(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    await _collect(collector, space, src)
    second = await _collect(collector, space, src)
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)
    assert second.unchanged == 1


async def test_fichier_modifie(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    await _collect(collector, space, src)
    (work / "b.schema.json").write_text('{"title": "B2", "type": "object"}', encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, src)
    assert report.modified == 1
    assert report.unchanged == 1


async def test_fichier_supprime(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    await _collect(collector, space, src)
    (work / "b.schema.json").unlink()
    _push(work)
    report = await _collect(collector, space, src)
    assert report.deleted == 1
    assert not (_raw(tmp_path, space) / "b.schema.yaml").exists()


async def test_collecte_forcee_relit_tout(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    await _collect(collector, space, src)
    forced = await _collect(collector, space, src, force=True)
    assert forced.read == 1  # relu malgré checksum identique
    assert (forced.added, forced.modified, forced.deleted) == (0, 0, 0)  # sortie déterministe


class _FakeEngine:
    """Faux moteur : rend un catalogue figé, sans vraie base."""

    def __init__(self, objects: list, errors: list[tuple[str, str]] | None = None) -> None:
        self._objects = objects
        self._errors = errors or []

    async def read_catalog(self, params, secret_value, *, schemas, exclusions):
        from ossie_studio.databases.base import CatalogRead

        return CatalogRead(objects=list(self._objects), errors=list(self._errors), queries=1)


async def _collect_sql(collector, space, engine, *, force=False):
    return await collector.collect_sql(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="db",
        engine=engine,
        dialect="postgres",
        db_params={},
        secret_value="",
        schemas=None,
        exclusions=None,
        author_email="a@a",
        force=force,
    )


async def test_collect_sql_ecrit_les_schemas(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:

    from ossie_studio.databases.base import CatalogColumn, CatalogObject

    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    obj = CatalogObject(
        schema="app",
        name="client",
        kind="table",
        columns=(CatalogColumn(name="id", schema={"type": "string"}, required=True, position=1),),
        primary_key=("id",),
    )
    report = await _collect_sql(collector, space, _FakeEngine([obj]))
    assert report.added == 1
    raw = _raw(tmp_path, space, "db")
    assert (raw / "manifest-postgres.yaml").is_file()
    schema = load_schema((raw / "app-client.schema.yaml").read_text(encoding="utf-8"))
    assert schema["x-kind"] == "table" and schema["x-primary-key"] == ["id"]
    # Même règle que la collecte Git (ticket 1e5b3664) : rien dans le brouillon.
    assert await _draft(collector) == (0, {})
    _assert_no_raw_in_work(tmp_path)
    # Idempotent : une 2e collecte sans changement ne change rien.
    second = await _collect_sql(collector, space, _FakeEngine([obj]))
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)


async def test_collect_sql_signale_les_schemas_inaccessibles(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    engine = _FakeEngine([], errors=[("prive", "insufficient_privilege")])
    report = await _collect_sql(collector, space, engine)
    assert any(e.source == "prive" for e in report.errors)


async def test_exclusion_retire_tout_de_suite_coherente_avec_la_collecte(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Tickets 64e7b42f et 8e38a05e : exclure retire aussitôt du raw de l'espace en base
    schémas et documents du répertoire, par la règle de la collecte. Depuis la bascule
    (ticket 1e5b3664), la base est la seule copie du raw. La collecte suivante (avec
    l'exclusion) n'a plus rien à faire."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "a.schema.json": _schema("A"),
            "tests/t.schema.json": _schema("T"),
            "tests/README.md": "# Tests\n",
            "README.md": "# Racine\n",
        },
    )
    await _collect(collector, space, src)
    tests_schema = f"{_key_from_path('tests/t.schema.json')}.schema.yaml"
    collected = await _stored(collector, space)
    assert tests_schema in collected and "docs/tests/README.md" in collected

    async def exclude_in_db() -> list[str]:
        async with collector._pool.acquire() as conn:
            return await db_prune_excluded_raw(conn, space.id, "api", ["tests"])

    assert sorted(await exclude_in_db()) == sorted([tests_schema, "docs/tests/README.md"])
    async with collector._pool.acquire() as conn:
        stored = await db_load_raw_files(conn, space.id, "api")
        index = await db_get_raw_object(conn, space.id, "api", "docs-index.yaml")
    assert tests_schema not in stored and "docs/tests/README.md" not in stored
    assert "a.schema.yaml" in stored and "docs/README.md" in stored
    assert "tests/README.md" not in stored["docs-index.yaml"]
    # L'index réécrit garde son état depuis la collecte d'avant (ici la première : nouveau).
    assert index is not None and index.current.state == STATE_NEW and index.previous is None
    # Idempotent : rien de plus à retirer.
    assert await exclude_in_db() == []
    # La collecte suivante, exclusion comprise, n'a plus rien à retirer de la base.
    report = await _collect(collector, space, src, exclusions=["tests"])
    assert report.deleted == 0
    async with collector._pool.acquire() as conn:
        assert await db_load_raw_files(conn, space.id, "api") == stored


async def test_modifier_les_exclusions_d_une_source_retire_aussi_en_base(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 8e38a05e : enregistrer les exclusions d'une source git (l'écran, l'agent)
    retire ses objets exclus du raw de l'espace en base, sans attendre la collecte
    suivante. Le brouillon ne reçoit que le manifeste (ticket 1e5b3664)."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "tests/t.schema.json": _schema("T")}
    )
    await _collect(collector, space, src)
    tests_schema = f"{_key_from_path('tests/t.schema.json')}.schema.yaml"

    args = _source_args(collector, space)
    await declare_source(*args, _manifest([]))
    async with collector._pool.acquire() as conn:
        assert tests_schema in await db_load_raw_files(conn, space.id, "api")
    await update_source(*args, _manifest(["tests"]))
    async with collector._pool.acquire() as conn:
        stored = await db_load_raw_files(conn, space.id, "api")
    assert tests_schema not in stored and "a.schema.yaml" in stored
    _, objects = await _draft(collector)
    assert sorted(objects) == ["sources/api/manifest.yaml"]


def test_exclusion_garde_un_schema_partage_et_suit_la_regle_de_la_collecte() -> None:
    """La règle pure, sur l'état raw d'une source (chemin relatif à `raw/` → contenu)."""
    manifest = TechManifest(
        entries={
            "src/A.cs": TechEntry("x", ["a.schema.yaml"], "main", "csharp"),
            "tests/A.Part.cs": TechEntry(
                "x", ["a.schema.yaml"], "main", "csharp"
            ),  # classe partielle
            "tests/T.cs": TechEntry("x", ["t.schema.yaml"], "main", "csharp"),
            "src/Gen/G.g.cs": TechEntry("x", ["g.schema.yaml"], "main", "csharp"),
            "src/Lib/S.cs": TechEntry("x", ["s.schema.yaml"], "main", "csharp"),
        }
    )
    files = {n: "{}" for n in ("a.schema.yaml", "t.schema.yaml", "g.schema.yaml", "s.schema.yaml")}
    files["manifest-csharp.yaml"] = dump_tech_manifest(manifest)
    pruned = prune_excluded(files, ["tests", "src/Lib", "**/*.g.cs"])
    assert sorted(pruned.removed) == ["g.schema.yaml", "s.schema.yaml", "t.schema.yaml"]
    # a.schema.yaml reste : encore produit par src/A.cs.
    left = parse_tech_manifest(pruned.rewritten["manifest-csharp.yaml"])
    assert sorted(left.entries) == ["src/A.cs"]
    # Idempotente : l'état élagué ne donne plus rien ; une source sans raw non plus.
    after = {p: c for p, c in files.items() if p not in pruned.removed} | pruned.rewritten
    assert prune_excluded(after, ["tests"]) == Pruned()
    assert prune_excluded({}, ["tests"]) == Pruned()


async def test_repertoire_exclu_retire_a_la_collecte_suivante(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "a.schema.json": _schema("A"),
            "tests/t.schema.json": _schema("T"),
            "node_modules/n.schema.json": _schema("N"),
        },
    )
    await _collect(collector, space, src)
    raw = _raw(tmp_path, space)
    tests_schema = f"{_key_from_path('tests/t.schema.json')}.schema.yaml"
    assert (raw / tests_schema).is_file()
    # Le répertoire est exclu dans la configuration : la collecte suivante (un
    # simple rafraîchissement) retire ses schémas et ne les reprend plus.
    report = await _collect(collector, space, src, exclusions=["tests"])
    assert report.deleted == 1
    assert not (raw / tests_schema).exists()
    assert (raw / "a.schema.yaml").is_file()
    # Les défauts restent appliqués malgré une exclusion saisie.
    assert not any(p.name.startswith("node") for p in raw.iterdir())
    again = await _collect(collector, space, src, exclusions=["tests"])
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)


# --- Raw en base, par espace (ticket 8f46251b) --------------------------------------------


async def _stored(collector: DraftCollector, space: GitSpace, slug: str = "api") -> dict[str, str]:
    async with collector._pool.acquire() as conn:
        return await db_load_raw_files(conn, space.id, slug)


async def _states(collector: DraftCollector, space: GitSpace, slug: str = "api") -> dict[str, str]:
    async with collector._pool.acquire() as conn:
        return {o.path: o.state for o in await db_list_raw_objects(conn, space.id, slug)}


async def test_la_collecte_inscrit_le_raw_en_base_seulement(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 1e5b3664 : la collecte inscrit ses objets en base et n'écrit rien dans le
    brouillon ni sous `raw/` du volume de travail."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {"a.schema.json": _schema("A"), "b.schema.json": _schema("B"), "README.md": "# R\n"},
    )
    report = await _collect(collector, space, src)
    stored = await _stored(collector, space)
    assert {"a.schema.yaml", "b.schema.yaml", "docs/README.md"} <= stored.keys()
    assert await _draft(collector) == (0, {})
    _assert_no_raw_in_work(tmp_path)
    assert set((await _states(collector, space)).values()) == {STATE_NEW}
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
    assert collection is not None
    assert collection.source_head == report.source_commit
    assert collection.branch_slug == "work/principale"
    assert collection.added == report.added


async def test_recollecte_sans_changement_ne_reevalue_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A"), "README.md": "# R\n"})
    await _collect(collector, space, src)
    before = await _stored(collector, space)
    again = await _collect(collector, space, src)
    assert again.read == 0  # « 0 réévalué »
    assert again.added == again.modified == again.deleted == 0
    assert await _stored(collector, space) == before
    assert set((await _states(collector, space)).values()) == {STATE_UNCHANGED}


async def test_seul_l_objet_modifie_porte_modifie_et_garde_sa_version_precedente(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    await _collect(collector, space, src)
    old_b = (await _stored(collector, space))["b.schema.yaml"]
    (work / "b.schema.json").write_text(_schema("B2"), encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, src)
    assert report.read == 1
    states = await _states(collector, space)
    assert states["b.schema.yaml"] == STATE_MODIFIED
    assert states["a.schema.yaml"] == STATE_UNCHANGED
    async with collector._pool.acquire() as conn:
        versions = await db_get_raw_object(conn, space.id, "api", "b.schema.yaml")
    assert versions is not None
    assert versions.previous == old_b
    assert "B2" in versions.current.content


async def test_source_base_table_ajoutee_puis_supprimee(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    from ossie_studio.databases.base import CatalogColumn, CatalogObject

    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)

    def table(name: str) -> CatalogObject:
        return CatalogObject(
            schema="app",
            name=name,
            kind="table",
            columns=(
                CatalogColumn(name="id", schema={"type": "string"}, required=True, position=1),
            ),
            primary_key=("id",),
        )

    await _collect_sql(collector, space, _FakeEngine([table("client")]))
    assert (await _states(collector, space, "db"))["app-client.schema.yaml"] == STATE_NEW
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "db")
    assert collection is not None and collection.source_head == ""

    await _collect_sql(collector, space, _FakeEngine([table("client"), table("commande")]))
    states = await _states(collector, space, "db")
    assert states["app-commande.schema.yaml"] == STATE_NEW
    assert states["app-client.schema.yaml"] == STATE_UNCHANGED

    await _collect_sql(collector, space, _FakeEngine([table("commande")]))
    states = await _states(collector, space, "db")
    assert "app-client.schema.yaml" not in states
    assert states["app-commande.schema.yaml"] == STATE_UNCHANGED


async def test_deux_branches_le_raw_est_celui_de_la_derniere_collecte(
    app: FastAPI, setup: tuple[DraftCollector, GitSpace, Path, Path]
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    # Une seconde branche de l'espace, vue par la même personne.
    async with app.state.pool.acquire() as conn:
        other_id = await conn.fetchval(
            "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
            "VALUES ($1, 'Autre', 'autre', 'child', 'work/autre') RETURNING id",
            space.id,
        )
    await collector._workdir.create_base_branch(space.id, "work/autre", space.repo_url, "x", None)
    other = DraftWorkdir(
        collector._workdir,
        DraftViewManager(collector._workdir),
        app.state.pool,
        collector.dw.user_id,
        other_id,
    )
    src, _ = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "tests/t.schema.json": _schema("T")}
    )
    tests_schema = f"{_key_from_path('tests/t.schema.json')}.schema.yaml"

    # La branche principale exclut `tests` ; l'autre non.
    await _collect(collector, space, src, exclusions=["tests"])
    assert tests_schema not in await _stored(collector, space)
    await collector.collect(
        workdir=other,
        space=space,
        branch_slug="work/autre",
        branch_label="autre",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=src,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="b@b",
        force=False,
    )
    stored = await _stored(collector, space)
    assert tests_schema in stored
    # Aucune des deux branches ne reçoit de raw (ticket 1e5b3664).
    _assert_no_raw_in_work(tmp_path)
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
    assert collection is not None
    assert (collection.branch_slug, collection.collected_by) == ("work/autre", "b@b")

    # La principale recollecte : la base suit.
    await _collect(collector, space, src, exclusions=["tests"])
    assert tests_schema not in await _stored(collector, space)


# --- Bascule : la collecte n'écrit plus dans Git (ticket 1e5b3664) -------------------------


def _manifest(exclusions: list[str]) -> SourceManifest:
    parameters = {"repository": "org/api", "branch": "main", "parsers": ["markdown"]}
    return manifest_from_mapping(
        {
            "version": 2,
            "slug": "api",
            "label": "API",
            "type": "git",
            "connection": "c1",
            "parameters": {**parameters, "exclusions": exclusions},
        }
    )


def _source_args(
    collector: DraftCollector, space: GitSpace
) -> tuple[DraftWorkdir, GitSpace, str, str, None, str, str]:
    return (collector.dw, space, "work/principale", "x", None, "a@a", "a@a")


async def _collect_declared(collector: DraftCollector, space: GitSpace, src: str):  # type: ignore[no-untyped-def]
    """Comme l'écran : la source doit être déclarée dans la vue de la personne."""
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=src,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        require_manifest=True,
    )


async def test_collecte_reelle_brouillon_inchange_rien_sous_raw(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Critère du ticket : une collecte réelle d'une source déclarée, depuis un dépôt
    Git jetable, inscrit ses objets en base ; le brouillon (le manifeste déclaré)
    reste tel quel et rien n'apparaît sous `raw/`, ni dans le brouillon ni sur le
    volume de travail. Une recollecte après un changement non plus."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    await declare_source(*_source_args(collector, space), _manifest([]))
    draft = await _draft(collector)
    assert sorted(draft[1]) == ["sources/api/manifest.yaml"]
    src, work = _make_bare_with(tmp_path, "src", {"README.md": "# R\n", "b.md": "# B\n"})

    report = await _collect_declared(collector, space, src)
    assert report.added == 2
    assert {"docs/README.md", "docs/b.md"} <= (await _stored(collector, space)).keys()
    assert await _draft(collector) == draft
    _assert_no_raw_in_work(tmp_path)

    (work / "b.md").write_text("# B2\n", encoding="utf-8")
    _push(work)
    again = await _collect_declared(collector, space, src)
    assert again.modified == 1
    assert "B2" in (await _stored(collector, space))["docs/b.md"]
    assert await _draft(collector) == draft
    _assert_no_raw_in_work(tmp_path)


async def test_collecte_d_une_source_non_declaree_n_inscrit_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Remplace le test de `_mirror_raw` (ticket 8d1c07a3) : la source a disparu de la
    vue de la personne (supprimée pendant la collecte) ; la collecte est refusée et
    son raw ne reste pas en base."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"README.md": "# R\n"})
    with pytest.raises(CollectionError) as caught:
        await _collect_declared(collector, space, src)
    assert caught.value.code == "source_not_found"
    assert await _stored(collector, space) == {}
    async with collector._pool.acquire() as conn:
        assert await db_get_raw_collection(conn, space.id, "api") is None
    assert await _draft(collector) == (0, {})


async def test_suppression_vide_la_base_annuler_puis_recollecter_rend_les_objets(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 1e5b3664 (décision de Gael) : supprimer une source publiée retire tout de
    suite son raw de la base, pour l'espace. Annuler la suppression rend la source au
    brouillon, sans son raw ; la recollecte le rend."""
    collector, space, tmp_path, _ = setup
    seed = tmp_path / "space-seed"
    (seed / "sources" / "api").mkdir(parents=True)
    (seed / "sources" / "api" / "manifest.yaml").write_text(
        dump_manifest(_manifest([])), encoding="utf-8"
    )
    _push(seed)  # la source est publiée sur la branche
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"README.md": "# R\n"})
    await _collect_declared(collector, space, src)
    collected = await _stored(collector, space)
    assert collected

    await delete_source(*_source_args(collector, space), "api")
    assert (await _draft(collector))[1] == {"sources/api/manifest.yaml": None}
    assert await _stored(collector, space) == {}
    async with collector._pool.acquire() as conn:
        assert await db_get_raw_collection(conn, space.id, "api") is None

    # « Annuler » sur la source : le brouillon perd la marque de suppression.
    async def undo(
        _ctx: object, before: DraftState, _tx: object
    ) -> tuple[None, list[DraftObject] | None]:
        reverted, kept = plan_revert(before.objects, Selection(prefixes=("sources/api/",)))
        return None, (kept if reverted.paths else None)

    await collector.dw.replace_objects(space.id, "work/principale", space.repo_url, "x", None, undo)
    assert (await _draft(collector))[1] == {}
    assert await _stored(collector, space) == {}  # le raw ne revient pas tout seul
    report = await _collect_declared(collector, space, src)
    assert report.added == 1
    assert await _stored(collector, space) == collected


# --- Bug 58995a14 : une partie d'un objet exclue ou supprimée --------------------------------


def test_exclure_une_partie_fait_relire_les_autres_parties() -> None:
    """Exclure un fichier qui composait un objet avec d'autres : l'objet reste en attendant
    la collecte suivante, et les autres fichiers seront relus (empreinte effacée) ; un
    fichier sans lien avec l'exclu garde la sienne."""
    manifest = TechManifest(
        entries={
            "src/A.cs": TechEntry("c1", ["a.schema.yaml"], "main", "csharp"),
            "gen/A.Part.cs": TechEntry("c2", ["a.schema.yaml"], "main", "csharp"),
            "src/B.cs": TechEntry("c3", ["b.schema.yaml"], "main", "csharp"),
        }
    )
    files = {"a.schema.yaml": "{}", "b.schema.yaml": "{}"}
    files["manifest-csharp.yaml"] = dump_tech_manifest(manifest)
    pruned = prune_excluded(files, ["gen"])
    assert pruned.removed == []
    left = parse_tech_manifest(pruned.rewritten["manifest-csharp.yaml"])
    assert sorted(left.entries) == ["src/A.cs", "src/B.cs"]
    assert left.entries["src/A.cs"].checksum == ""
    assert left.entries["src/B.cs"].checksum == "c3"


async def _partial_classes(tmp_path: Path) -> tuple[str, Path]:
    return _make_bare_with(
        tmp_path,
        "src",
        {
            "foo1.cs": "namespace App; public partial class Foo { public int A { get; set; } }",
            "gen/foo2.cs": "namespace App; public partial class Foo { public int B { get; set; } }",
        },
    )


async def _foo_properties(collector: DraftCollector, space: GitSpace) -> set[str]:
    stored = await _stored(collector, space)
    return set(load_schema(stored["app-foo.schema.yaml"])["properties"])


async def test_classe_partielle_un_fichier_supprime_puis_collecte(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Critère 1 de bout en bout : le fichier retiré du dépôt, la collecte suivante
    réécrit l'objet et le manifeste technique ne le cite plus."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = await _partial_classes(tmp_path)
    await _collect(collector, space, src)
    assert await _foo_properties(collector, space) == {"A", "B"}
    (work / "gen" / "foo2.cs").unlink()
    _push(work)
    report = await _collect(collector, space, src)
    assert report.modified == 1 and report.deleted == 0
    assert await _foo_properties(collector, space) == {"A"}
    manifest = parse_tech_manifest((await _stored(collector, space))["manifest-csharp.yaml"])
    assert sorted(manifest.entries) == ["foo1.cs"]


@pytest.mark.parametrize("prune_first", [True, False], ids=["retrait-immediat", "collecte-seule"])
async def test_classe_partielle_un_fichier_exclu_comme_une_suppression(
    setup: tuple[DraftCollector, GitSpace, Path, Path], prune_first: bool
) -> None:
    """Critère 5 : exclure le répertoire d'une partie donne, à la collecte suivante, le même
    résultat qu'une suppression — que l'exclusion ait d'abord retiré ce qu'elle pouvait de
    la base (enregistrement des exclusions) ou non."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = await _partial_classes(tmp_path)
    await _collect(collector, space, src)
    if prune_first:
        async with collector._pool.acquire() as conn:
            # L'objet reste : encore produit par foo1.cs, il ne peut être réécrit sans
            # relire le code.
            assert await db_prune_excluded_raw(conn, space.id, "api", ["gen"]) == []
        assert await _foo_properties(collector, space) == {"A", "B"}
    await _collect(collector, space, src, exclusions=["gen"])
    assert await _foo_properties(collector, space) == {"A"}
    manifest = parse_tech_manifest((await _stored(collector, space))["manifest-csharp.yaml"])
    assert sorted(manifest.entries) == ["foo1.cs"]
    # Puis plus rien à relire.
    again = await _collect(collector, space, src, exclusions=["gen"])
    assert again.modified == 0 and again.deleted == 0
