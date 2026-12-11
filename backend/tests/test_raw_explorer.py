"""Explorateur raw : index en lecture seule de la couche raw (module + API)."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.doc_index.extract import index_file
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources import explorer_service
from ossie_studio.sources.collect_core import (
    TechEntry,
    TechManifest,
    checksum,
    dump_tech_manifest,
)
from ossie_studio.sources.explorer import (
    BADGE_ERROR,
    BADGE_EXCLUDED,
    BADGE_MODIFIED,
    BADGE_NEW,
    BADGE_RETAINED,
    ObjectTag,
    SearchCriteria,
    SearchFacets,
    SourceIndex,
    build_source_index,
    clear_caches,
    collect_source_entries,
    git_blob_id,
    list_source_slugs,
    match_counts,
    search_objects,
    subtree_file_counts,
)
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from ossie_studio.sources.raw_facts import IndexedSources, file_facts
from ossie_studio.sources.raw_index import RawIndex, with_raw
from ossie_studio.tree_guard import LinkedPathError
from tests.conftest import create_plain_user, login
from tests.linked_assets import LEAK_NAME, LEAK_SOURCE, leak_source_dir, linked_assets
from tests.raw_helpers import forge_collect, store_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _schema(title: str, kind: str = "class", fields: int = 1, **extra: object) -> str:
    data: dict[str, object] = {
        "$id": f"{title.lower()}.schema.yaml",
        "title": title,
        "type": "object",
        "x-kind": kind,
        "properties": {f"f{i}": {"type": "string"} for i in range(fields)},
    }
    data.update(extra)
    return dump_schema(data)


_GIT_PARAMS = {"repository": "org/app", "branch": "main", "parsers": ["csharp"]}


def _manifest(slug: str, type_: str = "git", triage: list | None = None, **params: object) -> str:
    if type_ == "git" and not params:
        params = dict(_GIT_PARAMS)
    return dump_manifest(
        SourceManifest(
            slug=slug,
            label=slug.upper(),
            type=type_,
            connection="c",
            parameters=dict(params),
            triage=list(triage or []),
        )
    )


def _tech(entries: dict[str, tuple[list[str], str]]) -> str:
    return dump_tech_manifest(
        TechManifest(
            parsers={},
            entries={
                src: TechEntry(checksum="x", destinations=dests, branch="main", parser=parser)
                for src, (dests, parser) in entries.items()
            },
        )
    )


def _git_files(slug: str = "app") -> dict[str, str]:
    raw = f"sources/{slug}/raw"
    return {
        f"sources/{slug}/manifest.yaml": _manifest(slug),
        f"{raw}/order.schema.yaml": _schema("Order", fields=3),
        f"{raw}/status.schema.yaml": _schema("Status", kind="enum", fields=0),
        f"{raw}/customer.schema.yaml": _schema("Customer", kind="record", fields=2),
        f"{raw}/manifest-csharp.yaml": _tech(
            {
                "src/Domain/Order.cs": (["order.schema.yaml", "status.schema.yaml"], "csharp"),
                "src/Domain/Sub/Customer.cs": (["customer.schema.yaml"], "csharp"),
            }
        ),
        f"{raw}/docs-index.yaml": (
            "version: 2\ndocuments:\n"
            "- {path: docs/guide.md, crc: a, title: Guide, sections: [Un, Deux],"
            " mentions: [], resources: []}\n"
        ),
        f"{raw}/docs/docs/guide.md": "# Guide\n",
    }


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


# --- Module ------------------------------------------------------------------


def test_git_arborescence_d_origine(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    assert index.collected and index.type == "git"
    assert set(index.folders) == {"", "src", "src/Domain", "src/Domain/Sub", "docs"}
    domain = index.folders["src/Domain"]
    assert {o.file for o in domain.objects} == {"order.schema.yaml", "status.schema.yaml"}
    assert domain.folders == {"src/Domain/Sub"}
    order = next(o for o in domain.objects if o.file == "order.schema.yaml")
    assert (order.title, order.kind, order.fields) == ("Order", "class", 3)
    assert order.origin == "src/Domain/Order.cs" and order.parser == "csharp"
    assert [d.title for d in index.folders["docs"].documents] == ["Guide"]
    assert index.folders["docs"].documents[0].sections == 2


def test_trois_modes_regroupent_les_memes_objets(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    by_mode = {m: build_source_index(tmp_path, "app", m) for m in ("origin", "kind", "parser")}
    for index in by_mode.values():
        files = sorted(o.file for f in index.folders.values() for o in f.objects)
        assert files == ["customer.schema.yaml", "order.schema.yaml", "status.schema.yaml"]
    assert set(by_mode["kind"].folders) == {"", "class", "enum", "record", "documents"}
    assert set(by_mode["parser"].folders) == {"", "csharp", "markdown"}


def test_base_de_donnees_base_schema(tmp_path: Path) -> None:
    raw = "sources/entrepot/raw"
    _write(
        tmp_path,
        {
            "sources/entrepot/manifest.yaml": _manifest(
                "entrepot", "postgresql", database="ventes"
            ),
            f"{raw}/public.orders.schema.yaml": _schema("orders", kind="table"),
            f"{raw}/audit.v_log.schema.yaml": _schema("v_log", kind="view"),
            f"{raw}/manifest-postgresql.yaml": _tech(
                {
                    "public.orders": (["public.orders.schema.yaml"], "postgresql"),
                    "audit.v_log": (["audit.v_log.schema.yaml"], "postgresql"),
                }
            ),
        },
    )
    index = build_source_index(tmp_path, "entrepot", "origin")
    assert index.folders[""].folders == {"ventes"}
    assert index.folders["ventes"].folders == {"ventes/public", "ventes/audit"}
    assert [o.title for o in index.folders["ventes/public"].objects] == ["orders"]


def test_badges_retenu_ecarte_erreur_et_absents_sans_information(tmp_path: Path) -> None:
    files = _git_files()
    files["sources/app/assets/order.schema.yaml"] = _schema("Order")
    files["sources/app/raw/broken.schema.yaml"] = "{ pas du json"
    _write(tmp_path, files)
    plain = build_source_index(tmp_path, "app", "kind")
    badges = {o.file: o.badges for f in plain.folders.values() for o in f.objects}
    assert badges["order.schema.yaml"] == (BADGE_RETAINED,)
    assert badges["status.schema.yaml"] == ()  # hors git ni règle : aucun badge
    assert badges["broken.schema.yaml"] == (BADGE_ERROR,)  # illisible, mais les autres s'affichent

    # Règle de tri + fichier d'origine en erreur à la dernière collecte.
    (tmp_path / "sources/app/manifest.yaml").write_text(
        _manifest("app", triage=[{"target": "object-name", "kind": "glob", "pattern": "Status"}])
    )
    index = build_source_index(
        tmp_path, "app", "kind", error_origins={"src/Domain/Sub/Customer.cs"}
    )
    badges = {o.file: o for f in index.folders.values() for o in f.objects}
    assert BADGE_EXCLUDED in badges["status.schema.yaml"].badges
    assert badges["status.schema.yaml"].excluded_by
    assert badges["customer.schema.yaml"].badges == (BADGE_ERROR,)


def _indexed(root: Path) -> dict[str, tuple[str, dict[str, Any] | None]]:
    """Les fichiers de `sources/` tels que l'index des documents les garde."""
    return {
        rel: (git_blob_sha(file.read_bytes()), index_file(rel, file.read_bytes()).facts)
        for file in (root / "sources").rglob("*")
        if file.is_file() and (rel := file.relative_to(root).as_posix())
    }


def _warehouse_files(triage: list[dict[str, str]]) -> dict[str, str]:
    """Une source Snowflake telle que l'extracteur l'écrit : `$id` et nom de fichier
    sans point (`staging-orders`), la clé `SCHÉMA.OBJET` dans le seul manifeste
    technique ; et un objet d'un projet SQL Server, dont le schéma n'est écrit nulle part."""
    raw = "sources/dwh/raw"
    return {
        "sources/dwh/manifest.yaml": _manifest("dwh", "snowflake", triage, database="SALES"),
        f"{raw}/staging-orders.schema.yaml": _schema(
            "ORDERS", kind="table", **{"$id": "staging-orders.schema.yaml"}
        ),
        f"{raw}/app-orders.schema.yaml": _schema(
            "ORDERS", kind="table", **{"$id": "app-orders.schema.yaml"}
        ),
        f"{raw}/staging-tmp.schema.yaml": _schema(
            "Tmp", kind="table", **{"$id": "staging-tmp.schema.yaml"}
        ),
        f"{raw}/manifest-snowflake.yaml": _tech(
            {
                "STAGING.ORDERS": (["staging-orders.schema.yaml"], "snowflake"),
                "APP.ORDERS": (["app-orders.schema.yaml"], "snowflake"),
            }
        ),
        f"{raw}/manifest-sqlserver-projet.yaml": (
            "version: 2\nparser: '1.2'\nfiles: {staging/Tmp.sql: x}\n"
            "outputs: [staging-tmp.schema.yaml]\n"
        ),
    }


def test_regle_schema_sql_ecarte_les_objets_du_schema_dans_les_deux_lectures(
    tmp_path: Path,
) -> None:
    """Ticket ad8e0181 : la règle « Schéma SQL » écarte `STAGING.ORDERS` et pas
    `APP.ORDERS`, que l'Explorateur lise des fichiers ou les faits de l'index, et dans
    la liste de curation. Un objet sans schéma SQL connu n'est pas touché."""
    rule = {"target": "sql-schema", "kind": "glob", "pattern": "staging"}
    _write(tmp_path, _warehouse_files([rule]))
    from_files = build_source_index(tmp_path, "dwh", "kind")
    badges = {o.file: o for f in from_files.folders.values() for o in f.objects}
    assert badges["staging-orders.schema.yaml"].badges == (BADGE_EXCLUDED,)
    assert badges["staging-orders.schema.yaml"].excluded_by == "sql-schema glob: staging"
    assert badges["app-orders.schema.yaml"].badges == ()
    assert badges["staging-tmp.schema.yaml"].badges == ()

    source = IndexedSources(_indexed(tmp_path)).source("dwh")
    from_facts = {o.file: (o.badges, o.excluded_by) for o in source.entries().objects}
    assert from_facts == {name: (o.badges, o.excluded_by) for name, o in badges.items()}

    rules = source.tri_rules()
    assert [o.path for o in source.curation(rules, False)] == [
        "app-orders.schema.yaml",
        "staging-tmp.schema.yaml",
    ]
    hidden = {o.path: (o.excluded, o.excluded_by) for o in source.curation(rules, True)}
    assert hidden["staging-orders.schema.yaml"] == (True, "sql-schema glob: staging")
    assert hidden["app-orders.schema.yaml"] == (False, "")


def test_regle_schema_sql_ecarte_les_tables_d_un_projet_sql_server(tmp_path: Path) -> None:
    """Ticket 2d89ce07 (décision de Gael du 11/12/2026) : une table `STAGING.ORDERS`
    d'un projet SQL Server (source Git) est écartée par une règle « Schéma SQL » de
    motif `STAGING` ; `APP.ORDERS` ne l'est pas. Le parseur écrit le schéma dans le
    schéma raw (`x-db-schema`) ; les deux lectures de l'Explorateur et la curation l'y
    lisent."""
    rule = {"target": "sql-schema", "kind": "glob", "pattern": "STAGING"}
    raw = "sources/db/raw"
    files = {
        "sources/db/manifest.yaml": _manifest("db", triage=[rule]),
        f"{raw}/db.staging.orders.schema.yaml": _schema(
            "ORDERS", kind="table",
            **{"$id": "db.staging.orders.schema.yaml", "x-db-schema": "STAGING"},
        ),
        f"{raw}/db.app.orders.schema.yaml": _schema(
            "ORDERS", kind="table", **{"$id": "db.app.orders.schema.yaml", "x-db-schema": "app"}
        ),
    }  # fmt: skip
    _write(tmp_path, files)
    from_files = build_source_index(tmp_path, "db", "kind")
    badges = {
        o.file: (o.badges, o.excluded_by) for f in from_files.folders.values() for o in f.objects
    }
    assert badges == {
        "db.staging.orders.schema.yaml": ((BADGE_EXCLUDED,), "sql-schema glob: STAGING"),
        "db.app.orders.schema.yaml": ((), ""),
    }
    source = IndexedSources(_indexed(tmp_path)).source("db")
    from_facts = {o.file: (o.badges, o.excluded_by) for o in source.entries().objects}
    assert from_facts == badges
    rules = source.tri_rules()
    assert [o.path for o in source.curation(rules, False)] == ["db.app.orders.schema.yaml"]


def test_badges_nouveau_et_modifie_par_rapport_a_la_tete_publiee(tmp_path: Path) -> None:
    """Un seul index (ticket ae14a99b) : l'écart se mesure entre la vue et la vue publiée
    de l'index des documents."""
    _write(tmp_path, _git_files())
    published = IndexedSources(_indexed(tmp_path))
    # Copie publiée telle quelle : aucun badge.
    base = published.source("app").raw_blobs()
    entries = published.source("app").entries(base)
    assert all(not o.badges for o in entries.objects)
    # Ma vue = publié + brouillon (fichiers modifiés par-dessus).
    (tmp_path / "sources/app/raw/order.schema.yaml").write_text(_schema("Order", fields=4))
    (tmp_path / "sources/app/raw/invoice.schema.yaml").write_text(_schema("Invoice"))
    mine = IndexedSources(_indexed(tmp_path)).source("app").entries(base)
    badges = {o.file: o.badges for o in mine.objects}
    assert badges["order.schema.yaml"] == (BADGE_MODIFIED,)
    assert badges["invoice.schema.yaml"] == (BADGE_NEW,)
    assert badges["status.schema.yaml"] == ()


def test_badges_par_rapport_a_la_collecte_precedente() -> None:
    """Raw en base (ticket e9016242) : les objets viennent de la base, pas du `raw/` de la
    vue, et « nouveau » / « modifié » se disent par rapport à la collecte d'avant
    (`RawIndex.previous`, empreintes de la base), quelle que soit la vue lue."""
    files = _git_files()
    raw = {
        path: (checksum(text.encode()), file_facts(path, text.encode()))
        for path, text in files.items()
        if "/raw/" in path
    }
    order, status = (f"sources/app/raw/{name}.schema.yaml" for name in ("order", "status"))
    # Order modifié, Status inchangé, Customer nouveau (absent de la collecte d'avant).
    previous: dict[str, tuple[str, None]] = {order: ("avant", None), status: (raw[status][0], None)}
    # La vue garde un vieux raw/ (avant la bascule) : il est ignoré.
    ghost = "sources/app/raw/ghost.schema.yaml"
    view = {
        path: ("blob", file_facts(path, text.encode()))
        for path, text in {**files, ghost: _schema("Ghost")}.items()
        if path == ghost or "/raw/" not in path
    }
    (entries,) = explorer_service.explorer_sources(
        with_raw(view, RawIndex("d", raw, previous)), previous
    )
    badges = {o.file: o.badges for o in entries.objects}
    assert badges == {
        "order.schema.yaml": (BADGE_MODIFIED,),
        "status.schema.yaml": (),
        "customer.schema.yaml": (BADGE_NEW,),
    }
    assert [d.title for d in entries.documents] == ["Guide"]


def test_git_blob_id_identique_a_git(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"bonjour\n")
    expected = subprocess.run(
        ["git", "hash-object", str(tmp_path / "f")], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert git_blob_id(b"bonjour\n") == expected


def test_recherche_insensible_a_la_casse(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    found = search_objects(index, SearchCriteria(text="ORD"))
    assert [(folder, o.file) for folder, o in found] == [("src/Domain", "order.schema.yaml")]
    assert search_objects(index, SearchCriteria(text="  ")) == []


def _tagged(index: SourceIndex, tags: dict[str, str], visibility: dict[str, str]) -> None:
    """Pose des tags et des visibilités sur l'index (les règles ne sont pas l'objet ici)."""
    for folder in index.folders.values():
        folder.objects = [
            replace(
                o,
                tags=(ObjectTag(tag=tags[o.file], rule="r", rule_name="R"),)
                if o.file in tags
                else (),
                visibility=visibility.get(o.file, o.visibility),
            )
            for o in folder.objects
        ]


def test_recherche_criteres_combines_portee_et_facettes(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    _tagged(
        index,
        {"order.schema.yaml": "technique/service", "customer.schema.yaml": "technique/service"},
        {
            "order.schema.yaml": "public",
            "customer.schema.yaml": "internal",
            "status.schema.yaml": "public",
        },
    )
    files = lambda found: sorted(o.file for _, o in found)  # noqa: E731
    # Un filtre seul, sans texte, lance la recherche.
    tag = SearchCriteria(tag="technique/service")
    assert files(search_objects(index, tag)) == ["customer.schema.yaml", "order.schema.yaml"]
    # Tag ET visibilité ET texte.
    both = SearchCriteria(tag="technique/service", visibilities=frozenset({"public"}))
    assert files(search_objects(index, both)) == ["order.schema.yaml"]
    assert search_objects(index, replace(both, text="cust")) == []
    # Portée : le dossier `src` (sans objet direct) et tous ses sous-dossiers.
    facets = SearchFacets()
    assert files(search_objects(index, tag, "src", facets)) == [
        "customer.schema.yaml",
        "order.schema.yaml",
    ]
    assert facets.tags == {"technique/service"}
    assert facets.visibilities == {"public", "internal"}
    assert facets.kinds == {"class", "enum", "record"}
    assert files(search_objects(index, tag, "src/Domain/Sub")) == ["customer.schema.yaml"]
    # Un préfixe de nom n'est pas un sous-dossier.
    assert search_objects(index, tag, "sr") == []
    # Aucun critère : rien (l'écran montre le dossier), mais les facettes sont là.
    facets = SearchFacets()
    assert search_objects(index, SearchCriteria(), "src", facets) == []
    assert facets.tags == {"technique/service"}


def test_compteurs_de_l_arbre_filtre(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    _tagged(index, {"customer.schema.yaml": "donnees/adresse"}, {})
    # Cumul vers les parents ; les dossiers sans objet correspondant sont absents.
    assert match_counts(index, SearchCriteria(tag="donnees/adresse")) == {
        "": 1,
        "src": 1,
        "src/Domain": 1,
        "src/Domain/Sub": 1,
    }
    counts = match_counts(index, SearchCriteria(kind="enum"))
    assert counts == {"": 1, "src": 1, "src/Domain": 1}
    assert "docs" not in counts  # les documents ne comptent pas
    assert match_counts(index, SearchCriteria(text="zzz")) == {}


def test_critere_objets_modifies(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    badges = {"order.schema.yaml": (BADGE_NEW,), "status.schema.yaml": (BADGE_MODIFIED,)}
    for folder in index.folders.values():
        folder.objects = [replace(o, badges=badges.get(o.file, ())) for o in folder.objects]
    found = search_objects(index, SearchCriteria(changed=True))
    assert sorted(o.file for _, o in found) == ["order.schema.yaml", "status.schema.yaml"]
    combined = SearchCriteria(changed=True, kind="enum")
    assert [o.file for _, o in search_objects(index, combined)] == ["status.schema.yaml"]
    assert match_counts(index, SearchCriteria(changed=True))["src/Domain"] == 2


def test_recherche_limite_appliquee_apres_filtrage(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    _tagged(index, {"status.schema.yaml": "x"}, {})
    # La limite à 1 ne coupe pas avant le filtre : Status reste trouvé.
    found = search_objects(index, SearchCriteria(tag="x"), limit=1)
    assert [o.file for _, o in found] == ["status.schema.yaml"]


def test_manifeste_non_conforme_reste_explorable(tmp_path: Path) -> None:
    files = _git_files()
    files["sources/app/manifest.yaml"] = "version: 2\nslug: app\nlabel: App\ntype: git\n"
    _write(tmp_path, files)
    index = build_source_index(tmp_path, "app", "origin")
    assert index.type == "git" and "src/Domain" in index.folders


def test_source_jamais_collectee(tmp_path: Path) -> None:
    _write(tmp_path, {"sources/app/manifest.yaml": _manifest("app")})
    index = build_source_index(tmp_path, "app", "origin")
    assert not index.collected and index.objects == [] and set(index.folders) == {""}


def test_schema_relu_seulement_s_il_change(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    first = build_source_index(tmp_path, "app", "kind")
    assert any(o.title == "Order" for o in first.objects)
    (tmp_path / "sources/app/raw/order.schema.yaml").write_text(_schema("Commande", fields=5))
    second = build_source_index(tmp_path, "app", "kind")
    assert any(o.title == "Commande" and o.fields == 5 for o in second.objects)


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_sources_arbre_dossier_recherche(sp: ApiSpace, app: FastAPI) -> None:
    # Raw en base seulement (ticket e9016242) : le dépôt n'a aucun fichier sous raw/.
    await forge_collect(app, sp, _git_files())
    base = f"{sp.base}/raw-explorer"

    r = await sp.client.get(base)
    assert r.status_code == 200, r.text
    (source,) = r.json()["sources"]
    assert source["slug"] == "app" and source["collected"] is True
    assert source["objects"] == 3 and source["documents"] == 1

    r = await sp.client.get(f"{base}/app/tree", params={"mode": "origin"})
    assert r.status_code == 200, r.text
    folders = {f["path"]: f for f in r.json()["folders"]}
    assert folders["src/Domain"]["files"] == 3  # sous-arbre compris
    assert folders[""]["files"] == 4  # 3 objets + 1 document
    assert folders["src/Domain"]["items"] == 3  # 2 objets + 1 sous-dossier

    r = await sp.client.get(f"{base}/app/folder", params={"mode": "origin", "path": "src/Domain"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["path"] for f in body["folders"]] == ["src/Domain/Sub"]
    assert [o["title"] for o in body["objects"]] == ["Order", "Status"]
    # Première collecte de la source : tout est nouveau (pas de collecte d'avant).
    assert body["objects"][0]["badges"] == ["new"]

    r = await sp.client.get(f"{base}/search", params={"q": "cust", "source": "app"})
    assert [(x["folder"], x["file"]) for x in r.json()["results"]] == [
        ("src/Domain/Sub", "customer.schema.yaml")
    ]


async def test_api_recherche_plusieurs_sources_et_portee(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, {**_git_files("app"), **_git_files("crm")})
    url = f"{sp.base}/raw-explorer/search"

    # Aucune source demandée : toutes ; chaque résultat dit sa source.
    r = await sp.client.get(url, params={"kind": "record"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(x["source"], x["folder"], x["file"]) for x in body["results"]] == [
        ("app", "src/Domain/Sub", "customer.schema.yaml"),
        ("crm", "src/Domain/Sub", "customer.schema.yaml"),
    ]
    assert body["truncated"] is False
    assert body["tree_counts"]["app"] == {"": 1, "src": 1, "src/Domain": 1, "src/Domain/Sub": 1}
    assert body["facets"]["kinds"] == ["class", "enum", "record"]

    # Une source et un dossier : le dossier et ses sous-dossiers seulement.
    params: dict[str, str | list[str]] = {"source": "app", "path": "src/Domain/Sub", "q": "o"}
    r = await sp.client.get(url, params=params)
    assert [x["file"] for x in r.json()["results"]] == ["customer.schema.yaml"]
    assert r.json()["facets"]["kinds"] == ["record"]

    # Plusieurs sources : le dossier ne vaut plus (un chemin n'a pas de sens
    # d'une source à l'autre) ; une source inconnue est ignorée.
    params = {"source": ["app", "crm", "inconnue"], "path": "src/Domain/Sub", "kind": "enum"}
    r = await sp.client.get(url, params=params)
    assert r.status_code == 200, r.text
    assert [x["source"] for x in r.json()["results"]] == ["app", "crm"]

    # Visibilité à choix multiple (aucun objet n'en porte ici) et mode invalide.
    r = await sp.client.get(url, params={"visibility": ["public", "private"]})
    assert r.json()["results"] == []
    r = await sp.client.get(url, params={"mode": "nimporte"})
    assert r.status_code == 400


async def test_api_erreurs(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, _git_files())
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/app/tree", params={"mode": "nimporte"})
    assert r.status_code == 400 and r.json()["error"] == "raw_explorer_mode_invalid"
    r = await sp.client.get(f"{base}/app/folder", params={"path": "absent"})
    assert r.status_code == 404 and r.json()["error"] == "raw_explorer_folder_not_found"
    r = await sp.client.get(f"{base}/inconnue/tree")
    assert r.status_code == 404 and r.json()["error"] == "source_not_found"
    r = await sp.client.get(f"{base}/..%2Fx/tree")
    assert r.status_code == 404


async def test_api_regle_schema_sql_ecarte_une_source_deja_collectee(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Le scénario du ticket ad8e0181, par les routes : la source base est déjà
    collectée, la personne ajoute une règle « Schéma SQL » ; les objets du schéma
    `STAGING` portent le badge « écarté » dans l'Explorateur, quittent la liste de
    curation et les nouveautés de la revue, sans nouvelle collecte."""
    await forge_collect(app, sp, _warehouse_files([]))
    curation = f"{sp.base}/sources/dwh/curation"
    rule = {"target": "sql-schema", "kind": "glob", "pattern": "STAGING", "label": "Zone de dépôt"}
    r = await sp.client.put(f"{curation}/rules", json={"rules": [rule]})
    assert r.status_code == 200, r.text

    r = await sp.client.get(
        f"{sp.base}/raw-explorer/dwh/folder", params={"mode": "kind", "path": "table"}
    )
    assert r.status_code == 200, r.text
    objects = {o["file"]: o for o in r.json()["objects"]}
    assert "excluded" in objects["staging-orders.schema.yaml"]["badges"]
    assert objects["staging-orders.schema.yaml"]["excluded_by"] == "Zone de dépôt"
    assert "excluded" not in objects["app-orders.schema.yaml"]["badges"]
    assert "excluded" not in objects["staging-tmp.schema.yaml"]["badges"]

    r = await sp.client.get(curation)
    assert r.status_code == 200, r.text
    assert [o["path"] for o in r.json()["objects"]] == [
        "app-orders.schema.yaml",
        "staging-tmp.schema.yaml",
    ]
    r = await sp.client.get(curation, params={"show_excluded": "true"})
    shown = {o["path"]: o["excluded"] for o in r.json()["objects"]}
    assert shown["staging-orders.schema.yaml"] is True

    r = await sp.client.get(f"{curation}/review")
    assert r.status_code == 200, r.text
    assert [(o["path"], o["status"]) for o in r.json()["objects"]] == [
        ("app-orders.schema.yaml", "new"),
        ("staging-tmp.schema.yaml", "new"),
    ]


async def test_api_espace_sans_source(sp: ApiSpace) -> None:
    r = await sp.client.get(f"{sp.base}/raw-explorer")
    assert r.status_code == 200 and r.json()["sources"] == []


async def test_api_reservee_a_la_capacite(sp: ApiSpace, app: FastAPI) -> None:
    await create_plain_user(app, "lambda@example.org", "mot-de-passe-solide")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lambda@example.org", "mot-de-passe-solide")
        r = await other.get(f"{sp.base}/raw-explorer")
    assert r.status_code == 403


def test_tech_manifest_illisible_ne_bloque_pas(tmp_path: Path) -> None:
    files = _git_files()
    files["sources/app/raw/manifest-csharp.yaml"] = ": : pas du yaml ["
    _write(tmp_path, files)
    index = build_source_index(tmp_path, "app", "origin")
    # Sans manifeste technique, les objets restent visibles (à la racine).
    assert len(index.folders[""].objects) == 3
    assert (
        load_schema((tmp_path / "sources/app/raw/order.schema.yaml").read_text())["title"]
        == "Order"
    )


def test_comptes_de_fichiers_incluent_les_documents(tmp_path: Path) -> None:
    _write(tmp_path, _git_files())
    counts = subtree_file_counts(build_source_index(tmp_path, "app", "origin"))
    assert counts["docs"] == 1  # un dossier de documents seuls n'affiche pas 0
    assert counts["src"] == 3 and counts[""] == 4


async def test_api_index_reutilise_puis_reconstruit(
    sp: ApiSpace, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    await forge_collect(app, sp, _git_files())
    base = f"{sp.base}/raw-explorer"
    # Un seul index (ticket ae14a99b) : les sources se reconstruisent depuis l'index des
    # documents ; on compte les reconstructions.
    builds: list[object] = []
    real_build = explorer_service._build

    async def counting(conn: object, view: object, everything: bool, *rest: str) -> object:
        builds.append(view)
        # `rest` : les sources en attente de la vue (ticket 15183a72).
        return await real_build(conn, view, everything, *rest)  # type: ignore[arg-type]

    monkeypatch.setattr(explorer_service, "_build", counting)
    assert (await sp.client.get(base)).status_code == 200
    assert len(builds) == 1
    # Rien n'a changé : l'index est relu, pas reconstruit.
    r = await sp.client.get(f"{base}/app/folder", params={"path": "src/Domain"})
    assert r.status_code == 200
    assert len(builds) == 1
    # Une collecte (raw en base, ticket e9016242) : ni la tête publiée ni le brouillon
    # ne bougent, mais l'empreinte du raw change, l'index suit aussitôt.
    await store_raw(app, sp.space_id, {"sources/app/raw/invoice.schema.yaml": _schema("Invoice")})
    r = await sp.client.get(f"{base}/search", params={"q": "invoice"})
    assert [x["file"] for x in r.json()["results"]] == ["invoice.schema.yaml"]
    assert len(builds) == 2
    # Un commit sur la forge (hors raw) : la signature change aussi.
    forge_edit(sp, {"governance/tag-rules/x.yaml": "name: X\ntags: [x]\nwhen: {kind: [enum]}\n"})
    app.state.workdir_manager._head_cache.clear()  # pas d'attente du délai de fetch
    assert (await sp.client.get(base)).status_code == 200
    assert len(builds) == 3


def test_namespace_garde_dans_l_index(tmp_path: Path) -> None:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = _schema("Order", **{"x-namespace": "App.Domain"})
    _write(tmp_path, files)
    # Un seul index (ticket ae14a99b) : relu depuis ce que l'index des documents garde.
    indexed = {
        rel: ("blob", index_file(rel, file.read_bytes()).facts)
        for file in (tmp_path / "sources").rglob("*")
        if file.is_file() and (rel := file.relative_to(tmp_path).as_posix())
    }
    reread = IndexedSources(indexed).source("app").entries()
    order = next(o for o in reread.objects if o.title == "Order")
    assert order.namespace == "App.Domain"
    assert next(o for o in reread.objects if o.title == "Status").namespace == ""


# --- Bug 490a4b3c : le raw des sources déclarées dans le brouillon d'un autre ---------------
#
# Ana (l'administrateur de l'espace) déclare `erp` dans son brouillon et la collecte : le
# raw est en base pour l'espace. Bob a `sources:read` : il explore ce raw sans que le
# brouillon d'Ana soit publié, en lecture, et rien du manifeste d'Ana ne lui est montré.

_ANA_LABEL = "ERP du brouillon d'Ana"


async def _ana_declares_and_collects(app: FastAPI, sp: ApiSpace) -> None:
    import uuid as _uuid

    from ossie_studio.sources.raw_store import CollectionInfo, db_store_collection
    from tests.space_fixture import admin_workdir

    manifest = dump_manifest(
        SourceManifest(
            slug="erp",
            label=_ANA_LABEL,
            type="git",
            connection="c",
            parameters={**_GIT_PARAMS, "repository": "org/secret-erp"},
            triage=[],
        )
    )
    workdir = await admin_workdir(app, sp)

    def write(root: Path) -> None:
        target = root / "sources/erp/manifest.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(manifest, encoding="utf-8")

    await workdir.commit_to_branch(
        _uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, "a", "a", "erp", write
    )
    raw = {
        path.split("/raw/", 1)[1]: text
        for path, text in _git_files("erp").items()
        if "/raw/" in path
    }
    async with app.state.pool.acquire() as conn:
        await db_store_collection(
            conn,
            _uuid.UUID(sp.space_id),
            "erp",
            before={},
            after=raw,
            # Ce que la collecte inscrit avec le raw (migration 0095) : le libellé lu dans le
            # manifeste à ce moment-là — différent de celui du brouillon, pour le distinguer.
            info=CollectionInfo(
                branch_slug="work/principale",
                collected_by="admin@example.org",
                source_label="ERP",
                source_type="git",
            ),
        )


async def _reader(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    from tests.test_documentation_copies import _as

    return await _as(app, email, capabilities)


async def test_api_source_d_un_autre_brouillon_explorable_en_lecture(
    sp: ApiSpace, app: FastAPI
) -> None:
    await _ana_declares_and_collects(app, sp)
    base = f"{sp.base}/raw-explorer"
    bob = await _reader(app, "bob@example.org", ["spaces:read", "sources:read"])
    try:
        r = await bob.get(base)
        assert r.status_code == 200, r.text
        (erp,) = r.json()["sources"]
        # Critère 3 et 5 : libellé et type de la collecte en base, jamais du manifeste
        # d'Ana ; la marque « collectée par …, pas encore publiée ».
        assert (erp["slug"], erp["label"], erp["type"]) == ("erp", "ERP", "git")
        assert (erp["declared"], erp["collected_by"]) == (False, "admin@example.org")
        assert erp["collected"] is True and erp["objects"] == 3
        # Critère 1 : arborescence (rangée par fichier d'origine, type git), dossier,
        # recherche, fiche, graphe et diagramme de classes.
        r = await bob.get(f"{base}/erp/tree", params={"mode": "origin"})
        assert r.status_code == 200, r.text
        assert "src/Domain" in {f["path"] for f in r.json()["folders"]}
        r = await bob.get(f"{base}/erp/folder", params={"mode": "origin", "path": "src/Domain"})
        assert [o["title"] for o in r.json()["objects"]] == ["Order", "Status"]
        r = await bob.get(f"{base}/search", params={"q": "cust"})
        assert [(x["source"], x["file"]) for x in r.json()["results"]] == [
            ("erp", "customer.schema.yaml")
        ]
        params = {"file": "order.schema.yaml"}
        r = await bob.get(f"{base}/erp/object", params=params)
        assert r.status_code == 200, r.text
        # Le manifeste d'Ana (dépôt, connexion) n'est pas lu : pas de lien vers la forge.
        assert r.json()["title"] == "Order" and r.json()["forge_url"] is None
        assert "secret-erp" not in r.text and _ANA_LABEL not in r.text
        for view in ("graph", "class-diagram"):
            r = await bob.get(f"{base}/erp/{view}", params=params)
            assert r.status_code == 200, (view, r.text)
    finally:
        await bob.aclose()

    # Pour Ana, qui la déclare dans sa vue : rien ne change (libellé de son manifeste).
    (mine,) = (await sp.client.get(base)).json()["sources"]
    assert (mine["label"], mine["declared"]) == (_ANA_LABEL, True)


async def test_api_source_d_un_autre_brouillon_exige_sources_read_sur_l_espace(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Critère 2 : sans `sources:read` sur l'espace, rien ; avec `sources:read` sur un
    autre espace seulement, rien non plus — puis l'équipe rattachée à cet espace : oui."""
    import uuid as _uuid

    from tests.test_space_rights import _attach, _profile, _space, _user_in_team

    await _ana_declares_and_collects(app, sp)
    base = f"{sp.base}/raw-explorer"
    eve = await _reader(app, "eve@example.org", ["spaces:read", "curation:read"])
    try:
        assert (await eve.get(base)).status_code == 403
        assert (await eve.get(f"{base}/erp/tree")).status_code == 403
    finally:
        await eve.aclose()

    reader = await _profile(app, "lecteur-sources", ["spaces:read", "sources:read"])
    plain = await _profile(app, "simple", ["spaces:read"])
    _user, team = await _user_in_team(app, "zoe@example.org", "equipe-z", base_profile=plain)
    await _attach(app, await _space(app, "autre"), team, reader)
    zoe = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        await login(zoe, "zoe@example.org", "motdepasse-solide")
        assert (await zoe.get(base)).status_code == 403
        await _attach(app, _uuid.UUID(sp.space_id), team, reader)
        r = await zoe.get(base)
        assert r.status_code == 200, r.text
        assert [s["slug"] for s in r.json()["sources"]] == ["erp"]
    finally:
        await zoe.aclose()


async def test_api_source_d_un_autre_brouillon_suit_la_base(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 6 et écueil du cache : une collecte d'Ana rafraîchit l'explorateur de Bob,
    la suppression de la source (raw retiré) l'en fait disparaître, sans erreur."""
    import uuid as _uuid

    from ossie_studio.sources.raw_store import db_delete_raw

    base = f"{sp.base}/raw-explorer"
    bob = await _reader(app, "bob@example.org", ["spaces:read", "sources:read"])
    try:
        assert (await bob.get(base)).json()["sources"] == []
        await _ana_declares_and_collects(app, sp)
        assert [s["slug"] for s in (await bob.get(base)).json()["sources"]] == ["erp"]
        async with app.state.pool.acquire() as conn:
            await db_delete_raw(conn, _uuid.UUID(sp.space_id), "erp")
        r = await bob.get(base)
        assert r.status_code == 200 and r.json()["sources"] == []
        r = await bob.get(f"{base}/erp/tree")
        assert r.status_code == 404 and r.json()["error"] == "source_not_found"
    finally:
        await bob.aclose()


async def test_api_source_d_un_autre_brouillon_ecritures_refusees(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Critère 4 : retenir un objet d'une source que la vue ne déclare pas est refusé,
    même avec tous les droits ; la collecte aussi. Rien n'est écrit dans le brouillon."""
    from tests.raw_helpers import store_source_raw

    raw = {p.split("/raw/", 1)[1]: t for p, t in _git_files("erp").items() if "/raw/" in p}
    await store_source_raw(app, sp.space_id, "erp", raw)
    curation = f"{sp.base}/sources/erp/curation"
    r = await sp.client.post(f"{curation}/retain", json={"path": "order.schema.yaml"})
    assert r.status_code == 404 and r.json()["error"] == "source_not_found", r.text
    r = await sp.client.post(f"{curation}/retain-many", json={"paths": ["order.schema.yaml"]})
    assert r.status_code == 404 and r.json()["error"] == "source_not_found", r.text
    r = await sp.client.post(f"{sp.base}/sources/erp/collect")
    assert r.status_code == 404, r.text
    # L'explorateur la montre pourtant (lecture) : le refus vient bien de l'écriture.
    (erp,) = (await sp.client.get(f"{sp.base}/raw-explorer")).json()["sources"]
    assert erp["declared"] is False and erp["label"] == "erp"  # collecte sans libellé : le slug
    folder = await sp.client.get(f"{sp.base}/raw-explorer/erp/folder", params={"path": ""})
    assert all("retained" not in o["badges"] for o in folder.json()["objects"])


async def test_api_source_d_un_autre_brouillon_retraits_de_gouvernance_permis(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Décision de Gael (ticket 15183a72) : sur une source que la vue ne déclare pas,
    retirer et remettre un tag ou une classification posés par règle réussit ; le retrait
    s'écrit dans la gouvernance du brouillon de la personne."""
    from tests.raw_helpers import store_source_raw

    raw = {p.split("/raw/", 1)[1]: t for p, t in _git_files("erp").items() if "/raw/" in p}
    await store_source_raw(app, sp.space_id, "erp", raw)
    (erp,) = (await sp.client.get(f"{sp.base}/raw-explorer")).json()["sources"]
    assert erp["declared"] is False
    obj = "erp/order.schema.yaml"
    tags = f"{sp.base}/governance/tag-removals"
    classes = f"{sp.base}/governance/classification-removals"
    r = await sp.client.post(tags, json={"object": obj, "tag": "donnees/personnelles"})
    assert r.status_code == 200, r.text
    removal = {"object": obj, "field": "id", "scheme": "gdpr", "rule": "ids", "title": "Order"}
    r = await sp.client.post(classes, json=removal)
    assert r.status_code == 200, r.text
    assert (await sp.client.get(tags)).json()["removals"] == [
        {"object": obj, "tag": "donnees/personnelles", "title": ""}
    ]
    assert (await sp.client.get(classes)).json()["removals"] == [removal]
    r = await sp.client.post(f"{tags}/restore", json={"object": obj, "tag": "donnees/personnelles"})
    assert r.status_code == 200, r.text
    r = await sp.client.post(f"{classes}/restore", json=removal)
    assert r.status_code == 200, r.text
    assert (await sp.client.get(tags)).json()["removals"] == []
    assert (await sp.client.get(classes)).json()["removals"] == []


# --- Bug e59f8a26 : « dernière collecte » et erreurs quand on regarde depuis une autre branche


async def _collected_from(
    app: FastAPI, sp: ApiSpace, branch: str, errors: list[str], seen: list[str]
) -> None:
    """Une collecte de `app` lancée depuis `branch` : le raw de l'espace et son index de
    travail (par espace, ticket e59f8a26), comme les inscrit `SourceCollector._run`."""
    import uuid as _uuid

    from ossie_studio.parsers.base import STATUT_ERREUR, STATUT_TRAITE
    from ossie_studio.sources.collect import FileStatus
    from ossie_studio.sources.raw_store import (
        CollectionInfo,
        db_load_raw_files,
        db_store_collection,
    )
    from ossie_studio.sources.scan_service import db_replace_scan_files

    space = _uuid.UUID(sp.space_id)
    raw = {p.split("/raw/", 1)[1]: t for p, t in _git_files().items() if "/raw/" in p}
    async with app.state.pool.acquire() as conn:
        before = await db_load_raw_files(conn, space, "app")
        await db_store_collection(
            conn, space, "app", before=before, after=raw, info=CollectionInfo(branch_slug=branch)
        )
        await db_replace_scan_files(
            conn,
            space_id=space,
            source_slug="app",
            files=[
                FileStatus(path, "c", "", STATUT_ERREUR if path in errors else STATUT_TRAITE)
                for path in seen
            ],
        )


async def test_api_derniere_collecte_et_erreurs_d_une_collecte_lancee_d_une_autre_branche(
    sp: ApiSpace, app: FastAPI
) -> None:
    forge_edit(sp, {"sources/app/manifest.yaml": _manifest("app")})
    child = await sp.client.post(
        f"/api/spaces/{sp.space_id}/branches/child", json={"new_ref": "work/feature"}
    )
    assert child.status_code == 201, child.text
    feature = f"/api/spaces/{sp.space_id}/branches/{child.json()['id']}"
    order, customer = "src/Domain/Order.cs", "src/Domain/Sub/Customer.cs"
    # Une vieille collecte depuis `feature` (Customer en erreur, Order pas encore vu)…
    await _collected_from(app, sp, "work/feature", errors=[customer], seen=[customer])
    # … puis la dernière, depuis la branche principale : Order en erreur, Customer corrigé.
    await _collected_from(app, sp, "work/principale", errors=[order], seen=[order, customer])

    # Critère 1 : vu depuis `feature`, ce que dit la dernière collecte de l'espace.
    for base in (sp.base, feature):
        (source,) = (await sp.client.get(f"{base}/raw-explorer")).json()["sources"]
        assert source["last_collect"]["files"] == 2, base
        assert source["last_collect"]["errors"] == 1, base
        r = await sp.client.get(f"{base}/raw-explorer/app/folder", params={"path": "src/Domain"})
        badges = {o["file"]: o["badges"] for o in r.json()["objects"]}
        assert BADGE_ERROR in badges["order.schema.yaml"], base
        r = await sp.client.get(
            f"{base}/raw-explorer/app/folder", params={"path": "src/Domain/Sub"}
        )
        assert all(BADGE_ERROR not in o["badges"] for o in r.json()["objects"]), base
        scan = (await sp.client.get(f"{base}/sources/app/scan")).json()["fichiers"]
        assert sorted(f["path"] for f in scan) == [order, customer], base

    # Critère 3 : la source est retirée de l'espace puis recollectée depuis `feature`,
    # sans erreur : les lignes laissées sur la branche principale ne se montrent plus.
    import uuid as _uuid

    from ossie_studio.sources.raw_store import db_delete_raw

    async with app.state.pool.acquire() as conn:
        await db_delete_raw(conn, _uuid.UUID(sp.space_id), "app")
    await _collected_from(app, sp, "work/feature", errors=[], seen=[customer])
    (source,) = (await sp.client.get(f"{sp.base}/raw-explorer")).json()["sources"]
    assert (source["last_collect"]["files"], source["last_collect"]["errors"]) == (1, 0)
    scan = (await sp.client.get(f"{sp.base}/sources/app/scan")).json()["fichiers"]
    assert [f["path"] for f in scan] == [customer]


async def test_api_raw_retire_l_index_de_travail_part_avec_lui_sur_toute_branche(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Décision de Gael (ticket e59f8a26) : l'index est par espace et décrit le raw ; le raw
    retiré (suppression dans un brouillon), une source redéclarée sous le même nom ne
    montre plus l'index de l'ancienne, ni « dernière collecte », sur aucune branche
    (critère 3). Le garder jusqu'à la publication (ticket 822c2080) le contredisait."""
    import uuid as _uuid

    from ossie_studio.sources.raw_store import db_delete_raw

    forge_edit(sp, {"sources/app/manifest.yaml": _manifest("app")})
    await _collected_from(app, sp, "work/principale", errors=[], seen=["src/Domain/Order.cs"])
    child = await sp.client.post(
        f"/api/spaces/{sp.space_id}/branches/child", json={"new_ref": "work/feature"}
    )
    assert child.status_code == 201, child.text
    feature = f"/api/spaces/{sp.space_id}/branches/{child.json()['id']}"
    async with app.state.pool.acquire() as conn:
        await db_delete_raw(conn, _uuid.UUID(sp.space_id), "app")
    for base in (sp.base, feature):
        scan = (await sp.client.get(f"{base}/sources/app/scan")).json()["fichiers"]
        assert scan == [], base
        sources = (await sp.client.get(f"{base}/raw-explorer")).json()["sources"]
        assert [s["last_collect"] for s in sources if s["slug"] == "app"] == [None], base


# --- Asset retenu atteint à travers un lien symbolique (ticket aa40657e) ---------------


@pytest.mark.parametrize("form", ["fichier", "dossier_assets"])
def test_objet_dont_l_asset_est_en_lien_symbolique_non_retenu(tmp_path: Path, form: str) -> None:
    # `collect_source_entries` comptait comme retenu un objet dont l'asset n'existait qu'à
    # travers un lien (`is_file()` suit le lien).
    tree = linked_assets(tmp_path, form)
    raw = leak_source_dir(tree, form) / "raw"
    raw.mkdir()
    for name in (LEAK_NAME, "autre.schema.yaml"):
        (raw / name).write_text(_schema("Objet"), encoding="utf-8")
    badges = {o.file: o.badges for o in collect_source_entries(tree.root, LEAK_SOURCE).objects}
    assert BADGE_RETAINED not in badges[LEAK_NAME]
    # Forme « fichier » : l'asset ordinaire voisin reste retenu.
    assert (BADGE_RETAINED in badges["autre.schema.yaml"]) == (form == "fichier")
    assert tree.intact()


@pytest.mark.parametrize("form", ["fichier", "dossier_assets", "dossier_source", "dossier_sources"])
def test_liste_des_sources_ignore_un_dossier_de_source_en_lien(tmp_path: Path, form: str) -> None:
    # Ticket 2850728e (constat 3) : `list_source_slugs` suivait le lien d'un dossier de
    # source (ou de `sources/`) et listait une source dont aucune lecture n'est permise.
    tree = linked_assets(tmp_path, form)
    (leak_source_dir(tree, form) / "manifest.yaml").write_text("slug: crm\n", encoding="utf-8")
    listed = list_source_slugs(tree.root)
    assert (LEAK_SOURCE in listed) == (form in ("fichier", "dossier_assets"))
    assert tree.intact()


@pytest.mark.parametrize("form", ["dossier_source", "dossier_sources"])
def test_source_en_lien_symbolique_refusee_par_l_explorateur(tmp_path: Path, form: str) -> None:
    # Le dossier de la source lui-même passe par un lien : refusé (`safe_source_path`,
    # ticket 2d2b77d2), rien n'est lu à travers lui.
    tree = linked_assets(tmp_path, form)
    with pytest.raises(LinkedPathError):
        collect_source_entries(tree.root, LEAK_SOURCE)
