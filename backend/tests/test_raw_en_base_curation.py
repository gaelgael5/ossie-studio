"""Le travail humain lit raw en base (epic « Raw hors du dépôt de travail », ticket
8e38a05e) : retenir, assets orphelins (Curation, domaines, publication), règles de tri
et de tags, sans aucun fichier sous `sources/<source>/raw/` dans le dépôt. Les assets
restent dans Git."""

from __future__ import annotations

import hashlib
import shutil
import uuid
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.domains.derive import dataset_from_asset
from ossie_studio.domains.documents import Domain, write_domain
from ossie_studio.domains.follow import ASSET_OK, ASSET_ORPHAN, asset_states
from ossie_studio.domains.rules import DomainRule
from ossie_studio.drafts.validation import OrphanAssetRule, run_rules
from ossie_studio.governance import files as governance_files
from ossie_studio.governance.tag_rules import parse_rule, rule_document, rule_path
from ossie_studio.models import GitSpace
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources import curation_actions
from ossie_studio.sources.asset_files import dump_asset, load_asset
from ossie_studio.sources.curation import (
    build_asset,
    build_review,
    curation_objects,
    read_source_assets,
)
from ossie_studio.sources.curation_actions import CurationTarget
from ossie_studio.sources.explorer_service import explorer_sources
from ossie_studio.sources.manifest import SourceManifest, manifest_from_mapping
from ossie_studio.sources.raw_facts import file_facts
from ossie_studio.sources.raw_index import db_raw_index, with_raw
from ossie_studio.sources.raw_reads import db_raw_docs, db_raw_state, db_review_raw
from ossie_studio.sources.raw_store import db_get_raw_object
from ossie_studio.sources.service import declare_source
from ossie_studio.sources.tri import SQL_SCHEMA_KEY, compile_rules
from tests.draft_helpers import DraftCollector
from tests.raw_helpers import store_raw
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space
from tests.test_collect_service import (  # noqa: F401
    _base_branch,
    _collect,
    _make_bare_with,
    _push,
    _schema,
    setup,
)
from tests.test_raw_explorer import _git_files, _warehouse_files

BRANCH = "work/principale"


def _manifest() -> SourceManifest:
    return manifest_from_mapping(
        {
            "version": 2,
            "slug": "api",
            "label": "API",
            "type": "git",
            "connection": "c1",
            "parameters": {"repository": "org/api", "branch": "main", "parsers": ["markdown"]},
        }
    )


def _drop_raw(root: Path) -> None:
    shutil.rmtree(root / "sources" / "api" / "raw", ignore_errors=True)


async def _commit(collector: DraftCollector, space: GitSpace, intent: str, fn: Any) -> None:
    await collector.dw.commit_to_branch(
        space.id, BRANCH, space.repo_url, "x", None, "a@a", "a@a", intent, fn
    )


async def test_retenir_apres_collecte_puis_orphelin_sans_raw_dans_le_depot(
    setup: tuple[DraftCollector, GitSpace, Path, Path],  # noqa: F811
) -> None:
    """Critères 1 et 2 : retenir après une collecte donne le contenu du raw en base ;
    supprimer le fichier côté source et recollecter rend l'asset orphelin pour la
    Curation, le domaine et la publication. Raw retiré de la vue à chaque étape."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path, "src", {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    )
    await _collect(collector, space, src)
    await declare_source(collector.dw, space, BRANCH, "x", None, "a@a", "a@a", _manifest())
    await _commit(collector, space, "sans raw", _drop_raw)

    target = CurationTarget(collector.dw, space, BRANCH, "x", None, "a@a")
    await curation_actions.retain(target, "api", "a.schema.yaml", None)
    async with collector._pool.acquire() as conn:
        stored = await db_get_raw_object(conn, space.id, "api", "a.schema.yaml")
    assert stored is not None
    expected = build_asset(load_schema(stored.current.content), None, None, "raw/a.schema.yaml")

    def retained(root: Path) -> tuple[str, bool]:
        asset = load_asset(root / "sources/api/assets/a.schema.yaml")
        return dump_asset(asset), (root / "sources/api/raw").exists()

    text, has_raw = await collector.dw.read_branch(
        space.id, BRANCH, space.repo_url, "x", None, retained
    )
    assert text == dump_asset(expected) and not has_raw

    # Un domaine dérive un dataset de l'asset.
    asset_a = load_schema(stored.current.content)

    def with_domain(root: Path) -> None:
        dataset = dataset_from_asset(("api", "a.schema.yaml"), asset_a, "A")
        write_domain(root, Domain(name="ventes", datasets=[dataset]))

    await _commit(collector, space, "domaine", with_domain)

    # Le fichier disparaît côté source ; la collecte suivante le retire de la base (et
    # le recopie encore dans le brouillon jusqu'au ticket 6 : on l'en retire).
    (work / "a.schema.json").unlink()
    _push(work)
    report = await _collect(collector, space, src)
    assert report.deleted >= 1
    await _commit(collector, space, "sans raw", _drop_raw)
    async with collector._pool.acquire() as conn:
        raw = await db_raw_state(conn, space.id)
        docs = await db_raw_docs(conn, space.id, "api")
    assert not raw.has("api", "a.schema.yaml") and raw.has("api", "b.schema.yaml")

    def check(root: Path) -> dict[str, Any]:
        assert not (root / "sources/api/raw").exists()
        domain = Domain(
            name="ventes",
            datasets=[dataset_from_asset(("api", "a.schema.yaml"), asset_a, "A")],
        )
        return {
            "curation": {
                o.path: o.orphan for o in curation_objects(docs, read_source_assets(root, "api"))
            },
            "publication": [
                (f.path, f.message_code) for f in run_rules(root, [OrphanAssetRule()], raw)
            ],
            "domain_rule": [
                (f.message_code, f.args.get("datasets"))
                for f in run_rules(root, [DomainRule()], raw)
                if f.message_code == "domain_assets_orphan"
            ],
            "domain_state": asset_states(root, domain, raw)["A"].state,
        }

    seen = await collector.dw.read_branch(space.id, BRANCH, space.repo_url, "x", None, check)
    assert seen["curation"] == {"a.schema.yaml": True, "b.schema.yaml": False}
    assert seen["publication"] == [("sources/api/assets/a.schema.yaml", "asset_orphan")]
    assert seen["domain_rule"] == [("domain_assets_orphan", "A")]
    assert seen["domain_state"] == ASSET_ORPHAN


async def test_ecrans_sans_aucun_raw_dans_le_depot(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Critère 4 par l'API : le dépôt n'a que le manifeste ; raw est en base. Curation,
    détail d'un objet, retenir, domaine et validation de la publication."""
    sp: ApiSpace = await make_api_space(client, app, tmp_path)
    files = _git_files()
    forge_edit(sp, {"sources/app/manifest.yaml": files["sources/app/manifest.yaml"]})
    await store_raw(app, uuid.UUID(sp.space_id), files)
    cur = f"{sp.base}/sources/app/curation"

    listed = (await sp.client.get(cur)).json()["objects"]
    assert {o["path"]: o["retained"] for o in listed} == {
        "customer.schema.yaml": "none",
        "order.schema.yaml": "none",
        "status.schema.yaml": "none",
    }
    detail = await sp.client.get(f"{cur}/object", params={"path": "order.schema.yaml"})
    assert detail.status_code == 200, detail.text
    assert [f["name"] for f in detail.json()["fields"]] == ["f0", "f1", "f2"]
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": None})
    assert r.status_code == 200, r.text
    absent = await sp.client.post(f"{cur}/retain", json={"path": "absent.schema.yaml"})
    assert absent.status_code >= 400
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": "order.schema.yaml"}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200
    ds = (await sp.client.get(f"{api}/ventes")).json()["datasets"][0]
    assert ds["asset_state"] == ASSET_OK

    # Recollecte sans l'objet : orphelin partout, sans rien supprimer.
    await store_raw(app, uuid.UUID(sp.space_id), {"sources/app/raw/order.schema.yaml": None})
    listed = (await sp.client.get(cur)).json()["objects"]
    assert {o["path"]: o["orphan"] for o in listed}["order.schema.yaml"] is True
    ds = (await sp.client.get(f"{api}/ventes")).json()["datasets"][0]
    assert ds["asset_state"] == ASSET_ORPHAN
    log = (await sp.client.get(f"{sp.base}/draft/validation")).json()
    codes = {(e["path"], e["message_code"]) for e in log["entries"]}
    assert ("sources/app/assets/order.schema.yaml", "asset_orphan") in codes
    assert any(code == "domain_assets_orphan" for _path, code in codes)
    # Ni la forge ni le brouillon n'ont de raw.
    assert forge_read(sp, "sources/app/raw/order.schema.yaml") is None
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    assert not any("/raw/" in o["path"] for o in draft)


async def test_retenir_un_lot_avec_un_objet_a_propriete_non_schema(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Bug 6d90adf8, critères 1 et 2 : un objet dont une propriété vaut une chaîne
    (`id: string`, déjà en base) se retient seul et dans un lot, sans erreur 500 ; les
    autres objets du lot sont retenus."""
    sp: ApiSpace = await make_api_space(client, app, tmp_path)
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = yaml.safe_dump(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "properties": {"id": "string", "total": {"type": "number"}},
        }
    )
    forge_edit(sp, {"sources/app/manifest.yaml": files["sources/app/manifest.yaml"]})
    await store_raw(app, uuid.UUID(sp.space_id), files)
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": ["id"]})
    assert r.status_code == 200, r.text
    paths = ["order.schema.yaml", "customer.schema.yaml"]
    r = await sp.client.post(f"{cur}/retain-many", json={"paths": paths})
    assert r.status_code == 200, r.text
    listed = (await sp.client.get(cur)).json()["objects"]
    retained = {o["path"]: o["retained"] for o in listed}
    assert retained["order.schema.yaml"] != "none" and retained["customer.schema.yaml"] != "none"

    # L'asset porte maintenant `id: string` : les écrans en aval le lisent sans erreur.
    detail = await sp.client.get(f"{cur}/object", params={"path": "order.schema.yaml"})
    assert detail.status_code == 200, detail.text
    assert (await sp.client.get(f"{cur}/review")).status_code == 200
    enrich = {"path": "order.schema.yaml", "fields": {"total": {"business_name": "montant"}}}
    r = await sp.client.put(f"{cur}/enrich", json=enrich)
    assert r.status_code == 200, r.text
    assets = f"{sp.base}/curation-assets"
    assert (await sp.client.get(assets)).status_code == 200
    key = {"source": "app", "path": "order.schema.yaml"}
    r = await sp.client.get(f"{assets}/asset", params=key)
    assert r.status_code == 200, r.text
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": "order.schema.yaml"}]}
    r = await sp.client.post(f"{api}/ventes/assets", json=body)
    assert r.status_code == 200, r.text
    assert (await sp.client.get(f"{api}/ventes")).status_code == 200
    assert (await sp.client.get(f"{sp.base}/draft/validation")).status_code == 200


def _schemas() -> dict[str, str]:
    """Le raw d'une source : schémas, manifeste technique et un DTO tiré d'un dossier
    généré (règles de tri sur le nom, la nature et le fichier d'origine)."""
    files = {k: v for k, v in _git_files().items() if "/raw/" in k}
    files["sources/app/raw/orderdto.schema.yaml"] = yaml.safe_dump(
        {
            "$id": "orderdto.schema.yaml",
            "title": "OrderDto",
            "type": "object",
            "x-kind": "class",
            "x-source": {"file": "src/Generated/OrderDto.cs"},
            "properties": {"id": {"type": "string"}},
        }
    )
    return files


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


async def test_regles_de_tri_memes_resultats_en_base(app: FastAPI, tmp_path: Path) -> None:
    """Critère « règles de tri » : sur le raw en base, les mêmes objets cachés, en
    conflit et retenus que sur les schémas collectés eux-mêmes (référence : leurs
    textes lus directement ; le dépôt ne porte plus raw, ticket 1e5b3664)."""
    space_id = await _space(app)
    files = _schemas()
    disk = tmp_path / "disk"
    _write(
        disk,
        {
            "sources/app/assets/customer.schema.yaml": files[
                "sources/app/raw/customer.schema.yaml"
            ],
            "sources/app/assets/gone.schema.yaml": '{"title": "Gone"}',
        },
    )
    await store_raw(app, space_id, files)
    async with app.state.pool.acquire() as conn:
        docs = await db_raw_docs(conn, space_id, "app")
    rules = compile_rules(
        [
            {"target": "object-name", "pattern": "Cust*", "kind": "glob"},
            {"target": "object-type", "pattern": "enum", "kind": "glob"},
            {"target": "file-path", "pattern": "/.*Generated.*/", "kind": "regex"},
        ]
    )
    assets = read_source_assets(disk, "app")
    collected = {
        rel.rsplit("/", 1)[1]: load_schema(text)
        for rel, text in files.items()
        if rel.count("/") == 3 and rel.endswith(".schema.yaml")
    }
    for show in (False, True):
        from_db = curation_objects(docs, assets, rules, show)
        assert from_db == curation_objects(collected, assets, rules, show)
    shown = {o.path: (o.retained, o.excluded, o.excluded_by != "") for o in from_db}
    assert shown["customer.schema.yaml"] == ("full", False, True)  # retenu : conflit montré
    assert shown["status.schema.yaml"] == ("none", True, True)
    assert shown["orderdto.schema.yaml"] == ("none", True, True)


async def test_regle_schema_sql_ecarte_en_base_dans_la_liste_et_la_revue(app: FastAPI) -> None:
    """Ticket ad8e0181 : sur le raw en base d'une source base de données, la règle
    « Schéma SQL » écarte les objets du schéma `STAGING` de la liste de curation et des
    nouveautés de la revue — sans nouvelle collecte : le schéma se lit dans le manifeste
    technique déjà inscrit, et les faits gardés ne changent pas."""
    space_id = await _space(app)
    await store_raw(app, space_id, _warehouse_files([]))
    async with app.state.pool.acquire() as conn:
        docs = await db_raw_docs(conn, space_id, "dwh")
        base, head = await db_review_raw(conn, space_id, "dwh", [])
        # Les faits gardés en base n'ont pas reçu le schéma SQL : il est posé à la lecture.
        index = await db_raw_index(conn, space_id, sources=["dwh"])
    kept = index.files["sources/dwh/raw/staging-orders.schema.yaml"][1]
    assert SQL_SCHEMA_KEY not in kept["raw_schema"]["doc"]
    assert docs["staging-orders.schema.yaml"][SQL_SCHEMA_KEY] == "STAGING"
    assert docs["app-orders.schema.yaml"][SQL_SCHEMA_KEY] == "APP"
    # Projet SQL Server : le schéma n'est écrit nulle part, la règle ne s'y applique pas.
    assert SQL_SCHEMA_KEY not in docs["staging-tmp.schema.yaml"]

    rules = compile_rules([{"target": "sql-schema", "pattern": "staging", "kind": "glob"}])
    listed = curation_objects(docs, {}, rules, False)
    assert [o.path for o in listed] == ["app-orders.schema.yaml", "staging-tmp.schema.yaml"]
    hidden = {o.path: o.excluded for o in curation_objects(docs, {}, rules, True)}
    assert hidden["staging-orders.schema.yaml"] is True

    # Première collecte : tout est nouveau ; la revue ne remonte pas l'objet écarté.
    assert base == {}
    review = build_review(base, head, {}, rules)
    assert [(o.path, o.status) for o in review.objects] == [
        ("app-orders.schema.yaml", "new"),
        ("staging-tmp.schema.yaml", "new"),
    ]


async def test_regle_de_tags_par_regex_tague_les_memes_objets(app: FastAPI, tmp_path: Path) -> None:
    """Critère « règles de tags » : une règle de tags par expression régulière sur le nom
    tague les mêmes objets, raw lu en base (`with_raw`) ou dans le dépôt."""
    space_id = await _space(app)
    files = _schemas()
    rule, errors = parse_rule(
        "commandes", {"sources": ["git"], "when": {"name": ["/Order.*/"]}, "tags": ["cmd"]}
    )
    assert rule is not None, errors
    view = {
        "sources/app/manifest.yaml": _git_files()["sources/app/manifest.yaml"],
        rule_path("commandes"): yaml.safe_dump(rule_document(rule)),
    }

    def indexed(texts: dict[str, str]) -> dict[str, tuple[str, Any]]:
        out: dict[str, tuple[str, Any]] = {}
        for path, text in texts.items():
            data = text.encode("utf-8")
            facts = file_facts(path, data) or governance_files.file_facts(path, data)
            out[path] = (hashlib.sha256(data).hexdigest(), facts)
        return out

    await store_raw(app, space_id, files)
    async with app.state.pool.acquire() as conn:
        raw = await db_raw_index(conn, space_id)

    def tagged(entries: Any) -> dict[str, tuple[str, ...]]:
        return {
            o.title: tuple(t.tag for t in o.tags)
            for s in entries
            for o in s.objects
            if any(t.tag == "cmd" for t in o.tags)
        }

    from_repo = tagged(explorer_sources(indexed({**view, **files}), None))
    from_db = tagged(explorer_sources(with_raw(indexed(view), raw), None))
    assert from_db == from_repo
    assert set(from_db) == {"Order", "OrderDto"}


async def _space(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        slug = f"s-{uuid.uuid4().hex[:8]}"
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ($1, 's', 'github', '\\x00')",
            slug,
        )
        connection_id = await conn.fetchval(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
            "VALUES ($1, $1, 'github', 'https://g', $1, 'i', 'valid') RETURNING id",
            slug,
        )
        space_id: uuid.UUID = await conn.fetchval(
            "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, 'file:///x', 'valid') RETURNING id",
            slug,
            connection_id,
        )
    return space_id
