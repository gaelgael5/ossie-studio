from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from pathlib import Path

import pytest
import structlog
from fastapi import FastAPI

from ossie_studio.drafts.revert import Selection, plan_revert
from ossie_studio.drafts.store import DraftObject
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.parsers.base import (
    STATUT_EN_ATTENTE,
    STATUT_IGNORE,
    STATUT_TRAITE,
    PluginContext,
    PluginError,
    PluginResult,
)
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.csharp import CSharpParser
from ossie_studio.parsers.demo import DemoJsonSchemaParser, _key_from_path
from ossie_studio.sources.collect import (
    FILE_TOO_LARGE,
    MAX_ANALYSED_FILE_BYTES,
    PLUGIN_CRASHED,
    RAW_REMOVED,
    SOURCE_CHANGED,
    STEP_CRASHED,
    CollectionError,
    CollectReport,
    SourceCollector,
    SourceMeta,
    _read_source_files,
)
from ossie_studio.sources.collect_core import (
    TechEntry,
    TechManifest,
    dump_tech_manifest,
    parse_tech_manifest,
    schema_index_name,
)
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.exclusion_prune import Pruned, db_prune_excluded_raw, prune_excluded
from ossie_studio.sources.manifest import SourceManifest, dump_manifest, manifest_from_mapping
from ossie_studio.sources.raw_store import (
    STATE_MODIFIED,
    STATE_NEW,
    STATE_UNCHANGED,
    CollectionInfo,
    db_delete_raw,
    db_get_raw_collection,
    db_get_raw_object,
    db_list_raw_objects,
    db_load_raw_files,
    db_store_collection,
)
from ossie_studio.sources.service import declare_source, delete_source, update_source
from ossie_studio.sources.source_actions import collect_error
from ossie_studio.spaces.views import DraftState, DraftViewManager
from tests.draft_helpers import DraftCollector, draft_workdir, raw_copy_dir
from tests.link_repo import SECRET_TEXT, linked_tree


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


# --- Borne d'un fichier analysé (ticket e4b892f0, H6) -----------------------------------

_BIG = "x" * (MAX_ANALYSED_FILE_BYTES + 1)


async def test_un_fichier_de_plus_de_5_mo_est_en_erreur_nommee_et_la_collecte_continue(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Décision de Gael (19/12/2026) : au-delà de 5 Mo, un fichier n'est remis à aucun
    parseur ni à aucune étape ; il est en erreur nommée, les autres sont collectés. Un
    fichier que rien ne lit reste ignoré ; Markdown garde son propre réglage."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    gros = json.dumps({"title": "Gros", "type": "object", "description": _BIG})
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "a.schema.json": _schema("A"),
            "gros.schema.json": gros,
            "Acme/Acme.csproj": f"<Project><!-- {_BIG} --></Project>",
            "assets/photo.png": _BIG,
            "LISEZMOI.md": f"# Titre\n\n{_BIG}",
        },
    )
    report = await _collect(collector, space, src)
    errors = {e.source: e for e in report.errors}
    assert errors["gros.schema.json"].cause == FILE_TOO_LARGE
    assert errors["gros.schema.json"].detail == "5121 KB > 5120 KB"
    assert errors["Acme/Acme.csproj"].cause == FILE_TOO_LARGE
    assert errors["LISEZMOI.md"].cause == "too_large"  # le réglage du parseur Markdown
    assert "assets/photo.png" not in errors
    statuts = {f.path: (f.statut, f.message) for f in report.files}
    assert statuts["gros.schema.json"] == ("erreur", f"{FILE_TOO_LARGE}\n5121 KB > 5120 KB")
    assert statuts["assets/photo.png"][0] == STATUT_IGNORE
    raw = _raw(tmp_path, space)
    assert (raw / "a.schema.yaml").is_file()
    assert not (raw / "gros.schema.yaml").exists()


async def test_rechercher_les_contrats_ne_lit_pas_un_fichier_de_plus_de_5_mo(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """« Rechercher les contrats » montre ce que la collecte prendrait : un contrat
    au-delà de la borne n'est pas analysé."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    small = "type Query { livre: String }\n"
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {"api/petit.graphql": small, "api/gros.graphql": f"# {_BIG}\n{small}"},
    )
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=src,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [c.path for c in found] == ["api/petit.graphql"]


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

    async def read_catalog(self, params, secret_value, *, schemas, exclusions, query_timeout):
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
    schema = load_schema((raw / "app.client.schema.yaml").read_text(encoding="utf-8"))
    assert schema["x-kind"] == "table" and schema["x-primary-key"] == ["id"]
    # Même règle que la collecte Git (ticket 1e5b3664) : rien dans le brouillon.
    assert await _draft(collector) == (0, {})
    _assert_no_raw_in_work(tmp_path)
    # Idempotent : une 2e collecte sans changement ne change rien.
    second = await _collect_sql(collector, space, _FakeEngine([obj]))
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)


async def test_collect_sql_deux_objets_de_meme_cle_de_travail_nommes_en_erreur(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Ticket a27e55ed (décision de Gael du 11/12/2026) : la table `c` du schéma `a.b` et
    la table `b.c` du schéma `a` ont la même clé de travail `a.b.c`. Avant, la seconde
    écrasait la première sans rien dire ; maintenant la collecte les nomme toutes les deux
    en erreur `key_collision`, n'écrit aucune des deux, et l'objet déjà collecté reste."""
    from ossie_studio.databases.base import CatalogColumn, CatalogObject
    from ossie_studio.sources.collect_core import KEY_COLLISION

    def table(schema: str, name: str, column: str) -> CatalogObject:
        col = CatalogColumn(name=column, schema={"type": "string"}, required=False, position=1)
        return CatalogObject(schema=schema, name=name, kind="table", columns=(col,))

    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    first = await _collect_sql(collector, space, _FakeEngine([table("a.b", "c", "UN")]))
    assert first.errors == [] and first.added == 1
    raw = _raw(tmp_path, space, "db")
    before = (raw / "a-b.c.schema.yaml").read_text(encoding="utf-8")
    both = [table("a", "b.c", "DEUX"), table("a.b", "c", "UN")]
    for _ in range(2):  # dite à chaque collecte tant qu'elle dure
        report = await _collect_sql(collector, space, _FakeEngine(both))
        found = [(e.source, e.cause, e.detail) for e in report.errors]
        assert found == [
            (
                "a.b.c",
                KEY_COLLISION,
                "a.b.c: b.c (schéma a), c (schéma a.b)",
            )
        ]
        assert (report.added, report.modified, report.deleted) == (0, 0, 0)
        assert (raw / "a-b.c.schema.yaml").read_text(encoding="utf-8") == before
        assert not (raw / "a.b-c.schema.yaml").exists()


async def test_collect_sql_signale_les_schemas_inaccessibles(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    engine = _FakeEngine([], errors=[("prive", "insufficient_privilege")])
    report = await _collect_sql(collector, space, engine)
    assert any(e.source == "prive" for e in report.errors)


async def test_collect_sql_lecture_du_catalogue_trop_longue_code_stable_verrou_rendu(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 098123c3 (décision de Gael du 11/12/2026) : le délai réglé est donné au
    moteur ; une lecture qui le dépasse arrête la collecte avec `collect_catalog_timeout`,
    rien n'est inscrit, et le verrou de la source est rendu."""
    from ossie_studio.databases.base import DbEngineError

    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    assert collector.catalog_timeout == 600
    collector.catalog_timeout = 7.0
    seen: list[float] = []

    class _Stuck:
        async def read_catalog(self, params, secret_value, *, schemas, exclusions, query_timeout):
            seen.append(query_timeout)
            raise DbEngineError("collect_catalog_timeout")

    with pytest.raises(CollectionError) as caught:
        await _collect_sql(collector, space, _Stuck())
    assert caught.value.code == "collect_catalog_timeout" and seen == [7.0]
    async with collector._pool.acquire() as conn:
        assert await db_load_raw_files(conn, space.id, "db") == {}
    # Verrou rendu : la collecte suivante démarre et inscrit.
    report = await _collect_sql(collector, space, _FakeEngine([]))
    assert report.errors == []


async def test_delai_de_lecture_du_catalogue_lu_dans_les_reglages(app: FastAPI) -> None:
    """Le délai vient des réglages (COLLECT_CATALOG_TIMEOUT_SECONDS, 10 minutes)."""
    assert app.state.settings.collect_catalog_timeout_seconds == 600
    assert app.state.source_collector.catalog_timeout == 600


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


async def test_depot_change_la_collecte_suivante_repart_de_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Décision de Gael du 11/12/2026 (ticket 1cd69f74) : après un changement de dépôt, la
    collecte suivante est complète. Le raw ne garde rien de l'ancien dépôt, le compte rendu
    ne compte pas ses objets « supprimés » ; la collecte d'après redevient incrémentale."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    commun = _schema("Commun")
    src_a, _ = _make_bare_with(
        tmp_path, "a", {"a.schema.json": _schema("A"), "commun.schema.json": commun}
    )
    src_b, _ = _make_bare_with(
        tmp_path, "b", {"b.schema.json": _schema("B"), "commun.schema.json": commun}
    )
    await _collect(collector, space, src_a)
    report = await _collect(collector, space, src_b)
    assert (report.added, report.modified, report.deleted, report.unchanged) == (2, 0, 0, 0)
    stored = await _stored(collector, space)
    assert "a.schema.yaml" not in stored
    assert {"b.schema.yaml", "commun.schema.yaml"} <= stored.keys()
    assert set((await _states(collector, space)).values()) == {STATE_NEW}
    again = await _collect(collector, space, src_b)
    assert (again.added, again.modified, again.deleted, again.read) == (0, 0, 0, 0)


async def test_depot_change_clone_en_echec_la_collecte_reussie_suivante_repart_de_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 1cd69f74 : le nouveau dépôt est d'abord injoignable (adresse fausse), puis
    corrigé. La collecte qui réussit repart encore de rien : l'échec n'a pas perdu le
    changement de dépôt."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src_a, _ = _make_bare_with(tmp_path, "a", {"a.schema.json": _schema("A")})
    src_b, _ = _make_bare_with(tmp_path, "b", {"b.schema.json": _schema("B")})
    await _collect(collector, space, src_a)
    with pytest.raises(CollectionError):
        await _collect(collector, space, f"file://{tmp_path}/absent.git")
    report = await _collect(collector, space, src_b)
    assert (report.added, report.deleted) == (1, 0)
    assert "a.schema.yaml" not in await _stored(collector, space)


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
    assert (await _states(collector, space, "db"))["app.client.schema.yaml"] == STATE_NEW
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "db")
    assert collection is not None and collection.source_head == ""

    await _collect_sql(collector, space, _FakeEngine([table("client"), table("commande")]))
    states = await _states(collector, space, "db")
    assert states["app.commande.schema.yaml"] == STATE_NEW
    assert states["app.client.schema.yaml"] == STATE_UNCHANGED

    await _collect_sql(collector, space, _FakeEngine([table("commande")]))
    states = await _states(collector, space, "db")
    assert "app.client.schema.yaml" not in states
    assert states["app.commande.schema.yaml"] == STATE_UNCHANGED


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


def test_lecture_du_code_descendu_ne_suit_aucun_lien_symbolique(tmp_path: Path) -> None:
    """Ticket dc80d3d8 : le dépôt d'une source porte de vrais liens symboliques (recréés
    par git) vers des fichiers du serveur. Aucun n'est lu : ni lien absolu, ni relatif
    qui sort du clone, ni chaîne, ni lien cassé, ni dossier lié, ni lien qui reste dans
    le clone ; les fichiers ordinaires, exclusions et sous-répertoires comme avant."""
    tree = linked_tree(
        tmp_path,
        files={"docs/guide.md": "# Guide\n", "docs/exclu.md": "x\n", "src/a.py": "a = 1\n"},
        links={
            "docs/README.md": "{secret}",
            "docs/relatif.md": "../../serveur/secret.env",
            "docs/chaine.md": "README.md",
            "docs/interne.md": "guide.md",
            "docs/casse.md": "nulle-part.md",
            "docs/dossier": "{outside}",
        },
    )
    files = _read_source_files(tree.root, exclusions=["docs/exclu.md"])
    # `.git` : le fichier que `git worktree add` pose à la racine de l'arbre extrait.
    files.pop(".git")
    assert files == {"docs/guide.md": b"# Guide\n", "src/a.py": b"a = 1\n"}
    assert all(SECRET_TEXT.encode() not in data for data in files.values())
    assert _read_source_files(tree.root, directories=["docs"], patterns=["*.md"]) == {
        "docs/exclu.md": b"x\n",
        "docs/guide.md": b"# Guide\n",
    }


# --- Bug 96ac63ca : deux courses restantes de la collecte ---
#
# 1. Un fichier du code descendu listé puis disparu avant sa lecture arrête la collecte
#    sous un code nommé : sauté, il passait pour un fichier retiré du dépôt.
# 2. L'élagage des exclusions lit et élague sous le verrou de l'inscription d'une collecte.


def _vanishing_after_listing(monkeypatch: pytest.MonkeyPatch, victim: str) -> None:
    """Le parcours du code descendu liste `victim`, qui disparaît juste après."""
    real = Path.rglob

    def rglob(self: Path, pattern: str) -> object:
        found = list(real(self, pattern))
        if (self / victim).exists():
            (self / victim).unlink()
        return iter(found)

    monkeypatch.setattr(Path, "rglob", rglob)


def test_fichier_liste_puis_disparu_arrete_la_lecture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "code"
    for rel in ("a.py", "pkg/b.py", "exclu/c.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x = 1\n", encoding="utf-8")
    assert _read_source_files(root) == {
        "a.py": b"x = 1\n",
        "exclu/c.py": b"x = 1\n",
        "pkg/b.py": b"x = 1\n",
    }

    _vanishing_after_listing(monkeypatch, "pkg/b.py")
    with pytest.raises(CollectionError) as caught:
        _read_source_files(root)
    assert caught.value.code == SOURCE_CHANGED
    monkeypatch.undo()

    # Disparu entre le contrôle et la lecture.
    (root / "pkg" / "b.py").write_text("x = 1\n", encoding="utf-8")
    real_read = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.name == "b.py":
            self.unlink()
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with pytest.raises(CollectionError) as caught:
        _read_source_files(root)
    assert caught.value.code == SOURCE_CHANGED
    monkeypatch.undo()

    # Un fichier exclu qui disparaît ne compte pas : il n'aurait pas été lu.
    (root / "pkg" / "b.py").write_text("x = 1\n", encoding="utf-8")
    _vanishing_after_listing(monkeypatch, "exclu/c.py")
    assert _read_source_files(root, exclusions=["exclu"]) == {
        "a.py": b"x = 1\n",
        "pkg/b.py": b"x = 1\n",
    }


async def test_collecte_dont_un_fichier_disparait_pendant_la_lecture_n_inscrit_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : la collecte échoue sous un code nommé et le raw reste celui d'avant ;
    avant, l'objet du fichier disparu quittait le raw comme si le fichier avait quitté
    le dépôt."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    first = await _collect(collector, space, src)
    before = await _stored(collector, space)
    assert f"{_key_from_path('b.schema.json')}.schema.yaml" in before

    (work / "a.schema.json").write_text(_schema("A2"), encoding="utf-8")
    _push(work)
    _vanishing_after_listing(monkeypatch, "b.schema.json")
    with pytest.raises(CollectionError) as caught:
        await _collect(collector, space, src)
    assert caught.value.code == SOURCE_CHANGED
    assert await _stored(collector, space) == before
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
    assert collection is not None and collection.source_head == first.source_commit
    # Pour l'écran et l'agent : un refus nommé, et non `collect_failed` (502).
    refusal = collect_error(caught.value.code)
    assert (refusal.code, refusal.status) == ("collect_source_changed", 409)


async def test_elagage_pendant_l_inscription_d_une_collecte_s_applique_sur_son_etat(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Critère 2, rendu déterministe : une collecte inscrit son état (transaction ouverte)
    quand l'élagage des exclusions démarre. L'élagage attend la fin de l'inscription et
    s'applique sur l'état de la collecte ; avant, il réécrivait l'index technique d'après
    l'état lu avant elle, et l'entrée ajoutée par la collecte disparaissait."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "tests/t.schema.json": _schema("T")}
    )
    await _collect(collector, space, src)
    before = await _stored(collector, space)
    tests_schema = f"{_key_from_path('tests/t.schema.json')}.schema.yaml"
    (index,) = [p for p in before if p.startswith("manifest") and "tests/t" in before[p]]
    tech = parse_tech_manifest(before[index])
    model = tech.entries["tests/t.schema.json"]
    tech.entries["b.schema.json"] = TechEntry(
        checksum="c" * 64,
        destinations=["b.schema.yaml"],
        branch=model.branch,
        parser=model.parser,
    )
    after = {**before, index: dump_tech_manifest(tech), "b.schema.yaml": _schema("B")}

    pool = collector._pool
    async with pool.acquire() as collecting, pool.acquire() as pruning, pool.acquire() as watch:
        inscription = collecting.transaction()
        await inscription.start()
        await db_store_collection(
            collecting,
            space.id,
            "api",
            before=before,
            after=after,
            info=CollectionInfo(source_head="suivante"),
            require_existing=True,
        )
        task = asyncio.create_task(db_prune_excluded_raw(pruning, space.id, "api", ["tests"]))
        pid = pruning.get_server_pid()
        for _ in range(500):
            waiting = await watch.fetchval(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid = $1", pid
            )
            if waiting == "Lock":
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("l'élagage n'a pas attendu le verrou de l'inscription")
        await inscription.commit()
        removed = await asyncio.wait_for(task, timeout=10)

    assert removed == [tests_schema]
    stored = await _stored(collector, space)
    entries = parse_tech_manifest(stored[index]).entries
    assert "b.schema.json" in entries and "tests/t.schema.json" not in entries
    assert "b.schema.yaml" in stored and tests_schema not in stored


# --- Bug d9de1dd8 : un parseur qui lève une exception inattendue n'arrête pas la collecte ---
#
# Les autres parseurs de la source sont collectés et inscrits, le compte rendu nomme le
# parseur en échec, et ce qu'il avait produit à la collecte précédente reste tel quel.

_TRAP = "PIEGE"
_CRASH = "AttributeError: 'str' object has no attribute 'get'"
_FOO_A = "namespace App; public class Foo { public int A { get; set; } }"
_FOO_AB = _FOO_A.replace("}", "} public int B { get; set; }", 1)


class _FragilePlugin(DemoJsonSchemaParser):
    """Le parseur de démonstration sous un autre nom : `run` lève une exception inattendue
    dès qu'un de ses fichiers porte `PIEGE` (le défaut d'un parseur sur un fichier tiers)."""

    id = "fragile"
    label = "Fragile"

    def __init__(self) -> None:
        self.log_context: dict[str, object] = {}

    def run(self, context: PluginContext) -> PluginResult:
        self.log_context = dict(structlog.contextvars.get_contextvars())
        if any(_TRAP.encode() in data for data in context.contents.values()):
            raise AttributeError("'str' object has no attribute 'get'")
        return super().run(context)


class _PickyFragilePlugin(_FragilePlugin):
    """Le même, qui reconnaît ses fichiers par leur contenu (comme un parseur de contrats)."""

    def claims(self, path: str, content: bytes) -> bool:
        if path.startswith("illisible/"):
            raise ValueError("contenu non reconnu")
        return not path.startswith("autre/")


def _use_plugins(monkeypatch: pytest.MonkeyPatch, *plugins: object) -> None:
    monkeypatch.setattr(
        "ossie_studio.sources.collect.select_code_plugins", lambda _parsers: list(plugins)
    )


async def test_parseur_en_echec_les_autres_sont_inscrits_et_ses_sorties_restent(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critères 1 et 2, avec un parseur dont le défaut ne dépend d'aucun parseur réel."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    _use_plugins(monkeypatch, _FragilePlugin(), CSharpParser())
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "src/Foo.cs": _FOO_A}
    )
    first = await _collect(collector, space, src)
    assert first.errors == []
    before = await _stored(collector, space)
    assert {"a.schema.yaml", "manifest-fragile.yaml", "app-foo.schema.yaml"} <= before.keys()

    (work / "a.schema.json").write_text(_TRAP, encoding="utf-8")
    (work / "src" / "Foo.cs").write_text(_FOO_AB, encoding="utf-8")
    (work / "src" / "Bar.cs").write_text(_FOO_A.replace("Foo", "Bar"), encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, src)

    assert report.errors == [PluginError(source="fragile", cause=PLUGIN_CRASHED, detail=_CRASH)]
    after = await _stored(collector, space)
    # Les autres parseurs : inscrits (objet modifié, objet ajouté).
    assert set(load_schema(after["app-foo.schema.yaml"])["properties"]) == {"A", "B"}
    assert "app-bar.schema.yaml" in after
    assert (report.added, report.modified, report.deleted) == (1, 1, 0)
    # Le parseur en échec : schéma et index de la collecte précédente, octet pour octet.
    assert after["a.schema.yaml"] == before["a.schema.yaml"]
    assert after["manifest-fragile.yaml"] == before["manifest-fragile.yaml"]
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
    assert collection is not None and collection.source_head == report.source_commit

    # Le défaut corrigé, la collecte suivante relit le fichier.
    (work / "a.schema.json").write_text(_schema("A2"), encoding="utf-8")
    _push(work)
    fixed = await _collect(collector, space, src)
    assert fixed.errors == [] and fixed.modified == 1
    assert load_schema((await _stored(collector, space))["a.schema.yaml"])["title"] == "A2"


async def test_parseur_en_echec_ses_fichiers_sont_en_attente_dans_la_table_de_travail(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un parseur qui reconnaît ses fichiers par leur contenu partage ses motifs avec
    d'autres : seuls les fichiers qu'il aurait pris portent l'échec, pas tous ceux du motif."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    _use_plugins(monkeypatch, _PickyFragilePlugin(), CSharpParser())
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "a.schema.json": _TRAP,
            "b.schema.json": _schema("B"),
            "autre/c.schema.json": _schema("C"),
            "illisible/d.schema.json": _schema("D"),
            "src/Foo.cs": _FOO_A,
        },
    )
    report = await _collect(collector, space, src)
    rows = {f.path: (f.statut, f.message) for f in report.files}
    waiting = (STATUT_EN_ATTENTE, f"{PLUGIN_CRASHED}\nfragile: {_CRASH}")
    assert rows == {
        "a.schema.json": waiting,
        "b.schema.json": waiting,
        # Non reconnu par le parseur : il ne l'aurait pas pris.
        "autre/c.schema.json": (STATUT_IGNORE, ""),
        # La reconnaissance lève : c'est peut-être le fichier fautif, il porte l'échec.
        "illisible/d.schema.json": waiting,
        "src/Foo.cs": (STATUT_TRAITE, ""),
    }
    assert [e.source for e in report.errors] == ["fragile"]


async def test_parseur_en_echec_journalise_avec_le_parseur_la_source_et_la_pile(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : la ligne du compte rendu ne remplace pas la trace du défaut."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    plugin = _FragilePlugin()
    _use_plugins(monkeypatch, plugin)
    events: list[tuple[str, dict[str, object]]] = []

    class _Spy:
        def error(self, event: str, **kw: object) -> None:
            events.append((event, kw))

    monkeypatch.setattr("ossie_studio.sources.collect_core.log", _Spy())
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _TRAP})
    await _collect(collector, space, src)
    assert [name for name, _ in events] == ["collect_plugin_crashed"]
    crash = events[0][1]
    assert (crash["plugin"], crash["slug"], crash["space_id"]) == ("fragile", "api", str(space.id))
    assert (crash["error_type"], crash["error"]) == (
        "AttributeError",
        "'str' object has no attribute 'get'",
    )
    assert str(crash["traceback"]).startswith("Traceback") and "in run" in str(crash["traceback"])
    # Dans le fil du parseur, le journal connaît la source : une erreur rattrapée plus près
    # (un groupe de fichiers, dans `run_collection`) la porte aussi.
    assert plugin.log_context == {"space_id": str(space.id), "slug": "api", "plugin": "fragile"}
    # Et ce contexte ne déborde pas sur la suite de la tâche.
    assert structlog.contextvars.get_contextvars() == {}


@pytest.mark.parametrize("parser_id", ["apex", "kotlin-java", "python", "typescript"])
async def test_parseur_de_code_en_echec_les_autres_parseurs_sont_collectes(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    parser_id: str,
) -> None:
    """Décision de Gael (ticket 5a768c0b) : la garde commune couvre les parseurs de code.
    Le parseur en échec est nommé dans le compte rendu, les autres sont inscrits ; avant,
    l'exception remontait et rien n'était inscrit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)

    class _CodeParser(_FragilePlugin):
        id = parser_id

    _use_plugins(monkeypatch, _CodeParser(), CSharpParser())
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _TRAP, "src/Foo.cs": _FOO_A})
    report = await _collect(collector, space, src)
    assert report.errors == [PluginError(source=parser_id, cause=PLUGIN_CRASHED, detail=_CRASH)]
    assert "app-foo.schema.yaml" in await _stored(collector, space)


# --- Bug 80ff1256 : une étape qui suit les parseurs et lève une exception inattendue ---
#
# Modules, fonctions des modules, résolution des références, liens aux contrats : la
# collecte finit, le compte rendu nomme l'étape, sa pile est au journal, et ce que l'étape
# avait produit (les objets module) garde l'état de la collecte précédente.

_STEP_CRASH = "RuntimeError: panne simulée"
_CSPROJ = (
    '<Project Sdk="Microsoft.NET.Sdk">'
    "<PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>"
)


def _step_crash(*_args: object) -> None:
    raise RuntimeError("panne simulée")


@pytest.mark.parametrize(
    ("function", "step"),
    [
        ("read_project_map", "csharp-projects"),
        ("csharp_module_actions", "csharp-modules"),
        ("read_jvm_projects", "jvm-modules"),
        ("jvm_module_actions", "jvm-modules"),
        ("read_npm_projects", "npm-modules"),
        ("npm_module_actions", "npm-modules"),
        ("read_python_projects", "python-modules"),
        ("python_module_actions", "python-modules"),
        ("sync_module_functions", "module-functions"),
        ("resolve_source_schemas", "schema-resolution"),
        ("sync_contract_links", "contract-links"),
    ],
)
async def test_etape_apres_les_parseurs_en_echec_la_collecte_finit_et_la_nomme(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    function: str,
    step: str,
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"src/App/App.csproj": _CSPROJ, "src/App/Foo.cs": _FOO_A}
    )
    first = await _collect(collector, space, src)
    assert first.errors == []
    before = await _stored(collector, space)
    modules = {path: text for path, text in before.items() if path.startswith("module-")}
    assert modules, "la source doit produire un objet module"

    events: list[tuple[str, dict[str, object]]] = []

    class _Spy:
        def error(self, event: str, **kw: object) -> None:
            events.append((event, kw))

    monkeypatch.setattr("ossie_studio.sources.collect_core.log", _Spy())
    monkeypatch.setattr(f"ossie_studio.sources.collect.{function}", _step_crash)
    (work / "src" / "App" / "Foo.cs").write_text(_FOO_AB, encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, src)

    # La collecte finit et nomme l'étape ; avant, rien n'était inscrit (`collect_failed`).
    assert report.errors == [PluginError(source=step, cause=STEP_CRASHED, detail=_STEP_CRASH)]
    after = await _stored(collector, space)
    # Le parseur est inscrit.
    assert set(load_schema(after["app-foo.schema.yaml"])["properties"]) == {"A", "B"}
    # Les objets module de la collecte précédente restent (jamais retirés par l'échec).
    assert {path: after.get(path) for path in modules} == modules
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
    assert collection is not None and collection.source_head == report.source_commit
    # La pile est au journal, avec l'étape et la source.
    assert [name for name, _ in events] == ["collect_step_crashed"]
    crash = events[0][1]
    assert (crash["step"], crash["slug"], crash["space_id"]) == (step, "api", str(space.id))
    assert str(crash["traceback"]).startswith("Traceback") and "_step_crash" in str(
        crash["traceback"]
    )

    # Le défaut parti, la collecte suivante rejoue l'étape sans erreur.
    monkeypatch.undo()
    (work / "src" / "App" / "Foo.cs").write_text(_FOO_A, encoding="utf-8")
    _push(work)
    fixed = await _collect(collector, space, src)
    assert fixed.errors == []


async def test_fichier_graphql_mal_forme_n_empeche_pas_la_collecte_du_csharp(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Critère 1, avec le fichier du ticket : une introspection GraphQL dont `fields` est
    une liste de chaînes, à côté d'un fichier C# valide."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    introspection = {
        "data": {
            "__schema": {
                "queryType": {"name": "Query"},
                "types": [
                    {
                        "kind": "OBJECT",
                        "name": "Query",
                        "fields": [
                            {"name": "user", "args": [], "type": {"kind": "OBJECT", "name": "User"}}
                        ],
                    },  # noqa: E501
                    {"kind": "OBJECT", "name": "User", "fields": ["id", "name"]},
                    {"kind": "SCALAR", "name": "ID"},
                ],
            }
        }
    }
    src, _ = _make_bare_with(
        tmp_path, "src", {"g/b.json": json.dumps(introspection), "src/Foo.cs": _FOO_A}
    )
    report = await _collect(collector, space, src)
    assert "app-foo.schema.yaml" in await _stored(collector, space)
    # Tant que le parseur GraphQL a ce défaut, l'erreur nomme le parseur ; une fois corrigé
    # (ticket du parseur), elle nommera le fichier. Dans les deux cas elle est dite.
    assert [e.source for e in report.errors if e.source in ("graphql", "g/b.json")] != []


async def test_collecte_annulee_pendant_un_parseur_n_est_pas_avalee(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 5 : la garde rattrape les défauts des parseurs, pas l'annulation."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    class _Slow(_FragilePlugin):
        def run(self, context: PluginContext) -> PluginResult:
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=30)
            return super().run(context)

    _use_plugins(monkeypatch, _Slow())
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    task = asyncio.create_task(_collect(collector, space, src))
    try:
        await asyncio.wait_for(started.wait(), timeout=30)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await _stored(collector, space) == {}


# --- Bug 4e64ba7b : le raw de la source est retiré pendant que la collecte tourne -----------


async def test_raw_retire_ailleurs_pendant_la_collecte_elle_abandonne_sans_rien_ecrire(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Décision de Gael (ticket 4e64ba7b), avec la vraie course : la collecte a lu son état
    de départ et son parseur tourne quand une autre requête retire le raw de la source (ce
    que fait la suppression de la source dans un autre brouillon). La collecte le constate
    et abandonne : ni raw, ni index de travail, ni collecte inscrits — un refus nommé."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()
    release.set()  # première collecte : sans attente

    class _Pausing(DemoJsonSchemaParser):
        def run(self, context: PluginContext) -> PluginResult:
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=30)
            return super().run(context)

    _use_plugins(monkeypatch, _Pausing())
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    await _collect(collector, space, src)
    first = await _stored(collector, space)
    assert {"a.schema.yaml", "b.schema.yaml", "manifest-jsonschema-demo.yaml"} <= first.keys()

    (work / "a.schema.json").write_text(_schema("A2"), encoding="utf-8")
    _push(work)
    started.clear()
    release.clear()
    task = asyncio.create_task(_collect(collector, space, src))
    try:
        await asyncio.wait_for(started.wait(), timeout=30)
        async with collector._pool.acquire() as other:
            await db_delete_raw(other, space.id, "api")
        assert await _stored(collector, space) == {}
    finally:
        release.set()
    with pytest.raises(CollectionError) as exc:
        await task
    assert exc.value.code == RAW_REMOVED
    assert await _stored(collector, space) == {}
    async with collector._pool.acquire() as conn:
        assert await db_get_raw_collection(conn, space.id, "api") is None
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM scan_files WHERE space_id = $1 AND source_slug = 'api'",
                space.id,
            )
            == 0
        )
    # La collecte suivante repart de rien : tout est relu et inscrit, `b` compris.
    await _collect(collector, space, src)
    again = await _stored(collector, space)
    assert sorted(again) == sorted(first)
    assert load_schema(again["a.schema.yaml"])["title"] == "A2"


async def test_raw_present_tout_du_long_la_recollecte_s_inscrit(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Cas nominal de la même règle : une collecte précédente lue au départ et toujours en
    base à l'inscription ; rien n'est abandonné."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    await _collect(collector, space, src)
    (work / "a.schema.json").write_text(_schema("A2"), encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, src)
    assert report.modified == 1
    assert load_schema((await _stored(collector, space))["a.schema.yaml"])["title"] == "A2"


async def test_raw_retire_pendant_la_descente_du_code_la_collecte_abandonne(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Même décision, retrait pendant la descente du code (la suppression de la source
    retire aussi le code descendu, variante du ticket) : constaté de même, rien d'inscrit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _work = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    await _collect(collector, space, src)
    started, release = asyncio.Event(), asyncio.Event()
    original = collector._downloader.download

    async def paused(*args: object, **kwargs: object) -> str:
        started.set()
        await release.wait()
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(collector._downloader, "download", paused)
    task = asyncio.create_task(_collect(collector, space, src))
    await asyncio.wait_for(started.wait(), timeout=30)
    async with collector._pool.acquire() as other:
        await db_delete_raw(other, space.id, "api")
    release.set()
    with pytest.raises(CollectionError) as exc:
        await task
    assert exc.value.code == RAW_REMOVED
    assert await _stored(collector, space) == {}


async def test_collecte_arretee_pendant_les_parseurs_rien_d_inscrit_et_la_suivante_passe(
    setup: tuple[DraftCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Décision de Gael (ticket 3abe7ca7), sur le vrai collecteur : la tâche annulée pendant
    un parseur n'inscrit rien (raw, index, collecte) et rend le verrou de la source — la
    collecte suivante démarre et s'inscrit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    class _Pausing(DemoJsonSchemaParser):
        def run(self, context: PluginContext) -> PluginResult:
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=30)
            return super().run(context)

    _use_plugins(monkeypatch, _Pausing())
    src, _work = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    task = asyncio.create_task(_collect(collector, space, src))
    await asyncio.wait_for(started.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()  # le fil du parseur, qui ne s'interrompt pas, finit sans rien écrire
    assert await _stored(collector, space) == {}
    async with collector._pool.acquire() as conn:
        assert await db_get_raw_collection(conn, space.id, "api") is None
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM scan_files WHERE space_id = $1 AND source_slug = 'api'",
                space.id,
            )
            == 0
        )
    report = await asyncio.wait_for(_collect(collector, space, src), timeout=60)
    assert report.added >= 1 and "a.schema.yaml" in await _stored(collector, space)


# --- Ticket 490a4b3c : libellé et type de la source inscrits avec la collecte ---------------


async def test_collecte_inscrit_le_libelle_et_le_type_de_la_source(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ce que l'Explorateur montre d'une source à qui ne voit pas son manifeste vient de
    la collecte : `source_meta` arrive en base avec le raw."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"a.schema.json": _schema("A")})
    await collector.collect(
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
        source_meta=SourceMeta(
            "API Commandes", "git", "github", {"repository": "o/api", "exclusions": ["docs"]}
        ),
    )
    async with collector._pool.acquire() as conn:
        collection = await db_get_raw_collection(conn, space.id, "api")
        scan = await conn.fetch(
            "SELECT path FROM scan_files WHERE space_id = $1 AND source_slug = 'api'", space.id
        )
    assert collection is not None
    assert (collection.source_label, collection.source_type) == ("API Commandes", "git")
    # Décision de Gael (ticket e59f8a26) : connexion et paramètres collectés, pour refuser
    # une déclaration divergente ; l'index de travail est inscrit avec le raw, par espace.
    assert collection.source_connection == "github"
    assert collection.source_parameters == {"repository": "o/api", "exclusions": ["docs"]}
    assert [r["path"] for r in scan] == ["a.schema.json"]


# --- Ticket 752b7d0e : un parseur retiré du choix de la source -----------------------------


async def _collect_with(
    collector: DraftCollector, space: GitSpace, source_url: str, parsers: list[str]
) -> CollectReport:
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
        force=False,
        parsers=parsers,
    )


async def test_parseur_retire_du_choix_ses_objets_et_index_quittent_le_raw(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 752b7d0e : un parseur retiré du choix de la source n'était plus lancé et
    rien ne retirait ce qu'il avait écrit (l'état raw part du précédent). À la collecte
    suivante, ses objets et ses index quittent le raw ; ceux de l'autre parseur restent.
    Remis, il relit ses fichiers (pas de faux « inchangé »)."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "src/Foo.cs": _FOO_A}
    )
    demo, csharp = DemoJsonSchemaParser().id, CSharpParser().id
    await _collect_with(collector, space, src, [demo, csharp])
    first = await _stored(collector, space)
    assert {"a.schema.yaml", "app-foo.schema.yaml"} <= set(first)
    assert schema_index_name(demo) in first and schema_index_name(csharp) in first

    report = await _collect_with(collector, space, src, [csharp])
    after = await _stored(collector, space)
    assert "a.schema.yaml" not in after
    assert schema_index_name(demo) not in after
    assert "app-foo.schema.yaml" in after and schema_index_name(csharp) in after
    assert after["app-foo.schema.yaml"] == first["app-foo.schema.yaml"]
    assert report.deleted >= 1

    again = await _collect_with(collector, space, src, [demo, csharp])
    assert again.added == 1
    assert "a.schema.yaml" in await _stored(collector, space)
