"""Supprimer une source supprime aussi ses assets, dans le brouillon (ticket docflow
74367161, qui remplace ce21a9e8 : garder les assets laissait des orphelins sous une
source qui n'existe plus). Des orphelins laissés avant ce ticket restent lisibles
et la source se redéclare au même slug."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.manifest import parse_manifest
from ossie_studio.sources.service import (
    SourceExistsError,
    _remove_source_fn,
    _write_manifest_fn,
    read_sources_tree,
)
from ossie_studio.tree_guard import LinkedPathError, writing_under
from tests.link_repo import linked_tree
from tests.linked_assets import (
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)
from tests.raw_helpers import forge_collect, raw_in_repo
from tests.space_fixture import (
    ApiSpace,
    draft_write,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_curation_assets import _files
from tests.test_raw_explorer import _manifest


def _source(root: Path, with_asset: bool) -> Path:
    src = root / "sources" / "app"
    (src / "raw").mkdir(parents=True)
    (src / "manifest.yaml").write_text(_manifest("app"), encoding="utf-8")
    (src / "raw" / "order.schema.yaml").write_text("{}", encoding="utf-8")
    if with_asset:
        (src / "assets").mkdir()
        (src / "assets" / "order.schema.yaml").write_text("{}", encoding="utf-8")
        (src / "assets" / "order.extend.yaml").write_text("description: x\n", encoding="utf-8")
    return src


def test_suppression_retire_aussi_les_assets(tmp_path: Path) -> None:
    src = _source(tmp_path, with_asset=True)
    _remove_source_fn("app")(tmp_path)
    assert not src.exists()
    assert read_sources_tree(tmp_path) == []


def test_suppression_sans_asset_retire_tout(tmp_path: Path) -> None:
    src = _source(tmp_path, with_asset=False)
    _remove_source_fn("app")(tmp_path)
    assert not src.exists()


@pytest.mark.parametrize(
    ("links", "target"),
    [({"sources": "{outside}"}, "app"), ({"sources/app": "../stockage"}, None)],
    ids=["sources_lie_hors_de_la_vue", "source_liee_dans_le_depot"],
)
def test_suppression_a_travers_un_dossier_lie_refusee(
    tmp_path: Path, links: dict[str, str], target: str | None
) -> None:
    """Ticket 2d2b77d2 : `safe_source_path` résolvait le lien, et `rmtree` supprimait le
    dossier visé (hors de la vue, ou un autre dossier du dépôt)."""
    files = {"LISEZMOI.md": "x"} if target else {"stockage/manifest.yaml": _manifest("app")}
    tree = linked_tree(tmp_path, files, links)
    victim = tree.outside / target if target else tree.root / "stockage"
    if target:
        victim.mkdir()
        (victim / "manifest.yaml").write_text(_manifest("app"), encoding="utf-8")
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        _remove_source_fn("app")(tree.root)
    assert (victim / "manifest.yaml").is_file()


def test_orphelins_anciens_ignores_et_redeclaration_acceptee(tmp_path: Path) -> None:
    """Assets orphelins laissés par une suppression d'avant le ticket 74367161."""
    src = _source(tmp_path, with_asset=True)
    (src / "manifest.yaml").unlink()
    shutil.rmtree(src / "raw")
    assert read_sources_tree(tmp_path) == []
    manifest = parse_manifest(_manifest("app"))
    _write_manifest_fn(manifest, must_be_new=True)(tmp_path)
    assert (src / "manifest.yaml").is_file() and (src / "assets" / "order.schema.yaml").is_file()
    with pytest.raises(SourceExistsError):
        _write_manifest_fn(manifest, must_be_new=True)(tmp_path)


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_suppression_par_le_brouillon_retire_les_assets(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": None})
    assert r.status_code == 200, r.text
    r = await sp.client.put(
        f"{cur}/enrich", json={"path": "order.schema.yaml", "obj": {"description": "Commande."}}
    )
    assert r.status_code == 200, r.text
    before = (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"]
    assert [(a["path"], a["orphan"]) for a in before] == [("order.schema.yaml", False)]

    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []
    assert (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"] == []
    # Brouillon : le manifeste publié porte une marque de suppression (le raw n'est
    # qu'en base, ticket 1e5b3664) ; l'asset créé dans le brouillon puis supprimé n'y
    # laisse rien.
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    states = {o["path"]: o["state"] for o in draft if o["path"].startswith("sources/app/")}
    assert states.get("sources/app/manifest.yaml") == "deleted"
    assert states and all(state == "deleted" for state in states.values())
    assert not any("/assets/" in path for path in states)


async def test_assets_publies_marques_supprimes_dans_le_brouillon(sp: ApiSpace) -> None:
    files = _files()
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    files["sources/app/assets/order.extend.yaml"] = "description: Commande.\n"
    await forge_collect(sp.app, sp, files)
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    states = {o["path"]: o["state"] for o in draft}
    assert states["sources/app/assets/order.schema.yaml"] == "deleted"
    assert states["sources/app/assets/order.extend.yaml"] == "deleted"
    assert states["sources/app/manifest.yaml"] == "deleted"
    assert (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"] == []


# --- Assets orphelins d'une source supprimée (ticket 014d0d80) ------------------------------


def _orphans() -> dict[str, str]:
    files = _files()
    files["sources/old/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    files["sources/old/assets/order.extend.yaml"] = "description: Commande.\n"
    return files


async def test_orphelins_listes_puis_supprimes_dans_le_brouillon(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _orphans())
    r = await sp.client.get(f"{sp.base}/sources/orphan-assets")
    assert r.status_code == 200, r.text
    assert r.json()["sources"] == [
        {
            "source": "old",
            "files": [
                "sources/old/assets/order.extend.yaml",
                "sources/old/assets/order.schema.yaml",
            ],
        }
    ]

    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/old")
    assert r.status_code == 204, r.text
    assert (await sp.client.get(f"{sp.base}/sources/orphan-assets")).json()["sources"] == []
    states = {
        o["path"]: o["state"] for o in (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    }
    assert states == {
        "sources/old/assets/order.extend.yaml": "deleted",
        "sources/old/assets/order.schema.yaml": "deleted",
    }
    # Rejouer : plus rien à supprimer.
    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/old")
    assert r.status_code == 404


async def test_une_source_vivante_nest_jamais_supprimee_par_ce_geste(sp: ApiSpace) -> None:
    files = _files()
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    await forge_collect(sp.app, sp, files)
    assert (await sp.client.get(f"{sp.base}/sources/orphan-assets")).json()["sources"] == []
    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/app")
    assert r.status_code == 404
    assert (await sp.client.get(f"{sp.base}/draft")).json()["objects"] == []


def test_validation_distingue_la_source_supprimee(tmp_path: Path) -> None:
    from ossie_studio.drafts.validation import OrphanAssetRule
    from ossie_studio.sources.raw_reads import RawState

    src = _source(tmp_path, with_asset=True)
    # Raw lu en base (ticket 8e38a05e) : l'objet n'y est plus, le fichier de la vue
    # n'y change rien.
    gone = RawState(files={"app": {}})
    assert [f.message_code for f in OrphanAssetRule(gone).check(tmp_path)] == ["asset_orphan"]
    present = RawState(files={"app": {"order.schema.yaml": "x"}})
    (src / "raw" / "order.schema.yaml").unlink()
    assert OrphanAssetRule(present).check(tmp_path) == []
    (src / "manifest.yaml").unlink()
    found = OrphanAssetRule(gone).check(tmp_path)
    assert [(f.message_code, f.args) for f in found] == [
        ("asset_source_missing", {"source": "app"})
    ]


# --- Nettoyage du code descendu et de l'index à la publication (ticket 822c2080) -----------


async def _scan_count(app: FastAPI, sp: ApiSpace) -> int:
    async with app.state.pool.acquire() as conn:
        count: int = await conn.fetchval(
            "SELECT count(*) FROM scan_files WHERE space_id = $1 AND source_slug = 'app'",
            uuid.UUID(sp.space_id),
        )
    return count


async def _index_app(app: FastAPI, sp: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, statut) "
            "VALUES ($1, 'app', 'a.cs', 'c', 'ok')",
            uuid.UUID(sp.space_id),
        )


async def test_source_publiee_index_part_avec_le_raw_code_tout_de_suite(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    removed: list[str] = []

    async def remove(_space_id: uuid.UUID, slug: str) -> None:
        removed.append(slug)

    monkeypatch.setattr(app.state.source_downloader, "remove", remove)
    await forge_collect(sp.app, sp, _files())
    await _index_app(app, sp)

    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    # Suppression dans le brouillon seulement : le raw quitte la base (ticket 1e5b3664) et
    # l'index de travail, par espace, part avec lui (décision de Gael, ticket e59f8a26) ;
    # le code descendu part tout de suite aussi.
    assert await _scan_count(app, sp) == 0 and removed == ["app"]

    await set_credential(app, sp)
    r = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "retire app"})
    assert r.status_code == 200, r.text
    assert forge_read(sp, "sources/app/manifest.yaml") is None
    # La publication retire de nouveau le code et l'index restés (sans effet ici).
    assert await _scan_count(app, sp) == 0 and set(removed) == {"app"}


async def test_source_jamais_publiee_nettoyee_tout_de_suite(
    app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    removed: list[str] = []

    async def remove(_space_id: uuid.UUID, slug: str) -> None:
        removed.append(slug)

    monkeypatch.setattr(app.state.source_downloader, "remove", remove)
    files = _files()
    # La source n'existe que dans le brouillon (déclarée, jamais publiée).
    for path in ("sources/app/manifest.yaml", "sources/app/raw/order.schema.yaml"):
        await draft_write(app, sp, path, load_schema(files[path]))
    await _index_app(app, sp)
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    assert await _scan_count(app, sp) == 0 and removed == ["app"]


def test_sources_retirees_par_une_publication() -> None:
    from ossie_studio.sources.source_actions import removed_source_slugs

    assert removed_source_slugs(
        [
            "sources/app/manifest.yaml",
            "sources/app/raw/a.schema.yaml",
            "sources/b/assets/x.schema.yaml",
            "sources/../manifest.yaml",
            "domaines/d.yaml",
        ]
    ) == ["app"]


# --- Collecte d'une source supprimée dans le brouillon (ticket 8d1c07a3) --------------------
#
# Le refus d'écrire le raw d'une source disparue se teste désormais à la collecte en base
# (`test_collect_service.test_collecte_d_une_source_non_declaree_n_inscrit_rien`) :
# `_mirror_raw`, qui recopiait raw dans le brouillon, n'existe plus (ticket 1e5b3664).


async def test_collecte_refusee_apres_suppression_dans_le_brouillon(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    before = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    r = await sp.client.post(f"{sp.base}/sources/app/collect")
    assert r.status_code == 404, r.text
    assert r.json()["error"] == "source_not_found"
    assert (await sp.client.get(f"{sp.base}/draft")).json()["objects"] == before


# --- Raw retiré de la base à la suppression (ticket 1e5b3664) -------------------------------


async def test_suppression_retire_le_raw_de_la_base_annuler_ne_le_rend_pas(
    sp: ApiSpace,
) -> None:
    """Décision de Gael : supprimer une source retire tout de suite son raw de la base,
    pour l'espace. Annuler la suppression rend la source au brouillon, sans ses objets :
    il faut la recollecter."""
    await forge_collect(sp.app, sp, _files())
    assert await raw_in_repo(sp.app, sp, "app")
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    assert await raw_in_repo(sp.app, sp, "app") == {}

    r = await sp.client.post(f"{sp.base}/draft/revert", json={"prefixes": ["sources/app/"]})
    assert r.status_code == 200, r.text
    assert [s["slug"] for s in (await sp.client.get(f"{sp.base}/sources")).json()["sources"]] == [
        "app"
    ]
    assert await raw_in_repo(sp.app, sp, "app") == {}


# --- Ce qui dépend d'une source (ticket 298a55a5) ----------------------------------------


def _impacts_root(root: Path) -> None:
    from ossie_studio.contrats.format import (
        Contract,
        ContractDocument,
        ContractVersion,
        dump_contract,
    )
    from ossie_studio.domains.documents import AssetRef, Dataset, Domain, DomainField, write_domain

    src = _source(root, with_asset=True)  # order : `.extend.yaml` enrichi
    (src / "assets" / "client.schema.yaml").write_text("{}", encoding="utf-8")
    contract = Contract(
        key="COMMANDES",
        name="API commandes",
        format="openapi",
        versions=(
            ContractVersion(name="v1", source="app", path="api/openapi.yaml"),
            ContractVersion(name="v2", file="versions/v2.yaml"),
            ContractVersion(name="v3", source="autre", path="openapi.yaml"),
        ),
        documents=(ContractDocument(key="guide", subject="Guide", source="app", path="docs/a.md"),),
        domain="ventes",
    )
    (root / "contrats").mkdir(parents=True)
    (root / "contrats" / "ventes.commandes.contrat.yaml").write_text(
        dump_contract(contract), encoding="utf-8"
    )
    field = [DomainField(name="id", expression="id", property="id")]
    write_domain(
        root,
        Domain(
            name="ventes",
            label="Ventes",
            datasets=[
                Dataset(
                    "commandes",
                    "app.order",
                    False,
                    True,
                    AssetRef("app", "order.schema.yaml"),
                    fields=field,
                ),
                Dataset("brut", "raw:app/order.schema.yaml", False, False, fields=field),
                Dataset("autre", "raw:autre/x.schema.yaml", False, False, fields=field),
            ],
        ),
    )


def test_impacts_assets_contrats_et_domaines(tmp_path: Path) -> None:
    from ossie_studio.sources.source_impacts import source_impacts

    _impacts_root(tmp_path)
    impacts = source_impacts(tmp_path, "app").payload()
    assert impacts["assets"] == [
        {"path": "client.schema.yaml", "enriched": False},
        {"path": "order.schema.yaml", "enriched": True},
    ]
    assert impacts["contracts"] == [
        {"contract": "COMMANDES", "name": "API commandes", "kind": "version", "item": "v1"},
        {"contract": "COMMANDES", "name": "API commandes", "kind": "document", "item": "guide"},
    ]
    # Chaque dataset dit son asset ; seul le dérivé qui le nomme est convertible en
    # dataset manuel (ticket f131a8a5).
    assert impacts["datasets"] == [
        {
            "domain": "ventes",
            "label": "Ventes",
            "dataset": "commandes",
            "asset": "order.schema.yaml",
            "convertible": True,
        },
        {
            "domain": "ventes",
            "label": "Ventes",
            "dataset": "brut",
            "asset": "order.schema.yaml",
            "convertible": False,
        },
    ]
    empty = source_impacts(tmp_path, "inconnue").payload()
    assert empty == {"assets": [], "contracts": [], "datasets": []}


@pytest.mark.parametrize("form", LINK_FORMS)
def test_impacts_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # Ticket aa40657e : la fenêtre de suppression comptait (et nommait) un asset atteint à
    # travers un lien du dépôt.
    from ossie_studio.sources.source_impacts import source_impacts

    tree = linked_assets(tmp_path, form)
    leak = source_impacts(tree.root, LEAK_SOURCE).payload()["assets"]
    # Forme « fichier » : seul le voisin ordinaire `autre.schema.yaml` de `crm` reste.
    assert leak == ([{"path": "autre.schema.yaml", "enriched": False}] if form == "fichier" else [])
    plain = source_impacts(tree.root, PLAIN_SOURCE).payload()["assets"]
    assert plain == ([{"path": PLAIN_NAME, "enriched": False}] if has_plain(form) else [])
    assert tree.intact()


async def test_route_des_impacts(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    r = await sp.client.get(f"{sp.base}/sources/app/impacts")
    assert r.status_code == 200, r.text
    assert r.json() == {"assets": [], "contracts": [], "datasets": []}
    assert (await sp.client.get(f"{sp.base}/sources/..%2Fx/impacts")).status_code in (404, 400)


# --- Bout en bout : source publiée supprimée (ticket 4de5cdde) -----------------------------


async def _readiness(app: FastAPI, sp: ApiSpace) -> dict[str, object]:
    from tests.space_fixture import run_passes

    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    r = await sp.client.get(f"{sp.base}/draft/readiness")
    assert r.status_code == 200, r.text
    data: dict[str, object] = r.json()
    return data


def _published_with_asset() -> dict[str, str]:
    files = _files()
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    files["sources/app/assets/order.extend.yaml"] = "description: Commande.\n"
    return files


async def test_un_autre_utilisateur_voit_toujours_la_source(app: FastAPI, sp: ApiSpace) -> None:
    from ossie_studio.drafts.workdir import DraftWorkdir
    from ossie_studio.sources.service import read_sources_tree
    from tests.conftest import create_plain_user

    await forge_collect(sp.app, sp, _published_with_asset())
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    await create_plain_user(app, "autre@example.org", "mot-de-passe-solide")
    async with app.state.pool.acquire() as conn:
        other = await conn.fetchval("SELECT id FROM users WHERE email = 'autre@example.org'")
    view = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        other,
        uuid.UUID(sp.branch_id),
    )
    entries = await view.read_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, read_sources_tree
    )
    assert [e.slug for e in entries] == ["app"]
    # Et pour l'auteur, elle a disparu.
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []


async def test_conflit_asset_modifie_ailleurs_garder_ou_supprimer(
    app: FastAPI, sp: ApiSpace
) -> None:
    await forge_collect(sp.app, sp, _published_with_asset())
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    # Un autre publie une modification de l'asset entre-temps.
    await forge_collect(
        sp.app, sp, {"sources/app/assets/order.extend.yaml": "description: Commande client.\n"}
    )
    await set_credential(app, sp)
    ready = await _readiness(app, sp)
    assert "sources/app/assets/order.extend.yaml" in ready["conflicts"]  # type: ignore[operator]
    refused = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "retire app"})
    assert refused.status_code == 409
    # La personne confirme la suppression : le conflit est levé, la publication passe.
    r = await sp.client.post(
        f"{sp.base}/draft/merge",
        json={"path": "sources/app/assets/order.extend.yaml", "delete": True},
    )
    assert r.status_code == 200, r.text
    assert (await _readiness(app, sp))["conflicts"] == []
    r = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "retire app"})
    assert r.status_code == 200, r.text
    assert forge_read(sp, "sources/app/manifest.yaml") is None
    assert forge_read(sp, "sources/app/assets/order.extend.yaml") is None


async def test_contrat_lie_bloque_la_publication(app: FastAPI, sp: ApiSpace) -> None:
    """Ticket 8557af9d (qui remplace le constat de 4de5cdde, « signalé sans bloquer ») :
    une version de contrat dont la source disparaît bloque la publication, jusqu'à sa
    migration dans l'espace Contrats ou son retrait."""
    from ossie_studio.contrats.format import Contract, ContractVersion, dump_contract

    files = _published_with_asset()
    files["contrats/ventes.commandes.contrat.yaml"] = dump_contract(
        Contract(
            key="COMMANDES",
            name="API commandes",
            format="openapi",
            versions=(ContractVersion(name="v1", source="app", path="api/openapi.yaml"),),
            domain="ventes",
        )
    )
    await forge_collect(sp.app, sp, files)
    impacts = (await sp.client.get(f"{sp.base}/sources/app/impacts")).json()
    assert [c["item"] for c in impacts["contracts"]] == ["v1"]
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    await set_credential(app, sp)
    ready = await _readiness(app, sp)
    assert ready["reasons"] == ["validation_errors"]
    removed = await sp.client.delete(f"{sp.base}/contrats/COMMANDES/versions/v1")
    assert removed.status_code == 200, removed.text
    ready = await _readiness(app, sp)
    assert ready["reasons"] == []
