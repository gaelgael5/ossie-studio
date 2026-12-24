"""Extracteur dbt Cloud (ticket 8871061f) : la structure d'un environnement de déploiement
dans raw, lue par la Discovery API simulée (`tests/dbt_cloud_account.py`, données
inventées d'une librairie en ligne)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.dbt_cloud import (
    QUOTA_EXCEEDED,
    TOKEN_REFUSED,
    DbtAccess,
)
from ossie_studio.models import GitSpace
from ossie_studio.parsers.base import FileRow, PluginContext, PluginResult
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.sources.collect import CollectionError, CollectReport, SourceCollector
from ossie_studio.sources.collect_core import checksum, parse_tech_manifest, schema_index_name
from ossie_studio.sources.dbt_cloud_env import (
    COLUMN_LINEAGE_UNAVAILABLE,
    COLUMNS_UNREAD,
    FIELDS_REDUCED,
    NOT_APPLIED,
    READ_INCOMPLETE,
    TYPE_UNAVAILABLE,
    EnvironmentRead,
    EnvironmentReader,
)
from ossie_studio.sources.dbt_extract import EXTRACTOR_ID, DbtCloudExtractor, node_to_source
from ossie_studio.sources.explorer import ExplorerObject, SourceEntries, object_folder
from ossie_studio.sources.manifest import ManifestError, manifest_from_mapping
from tests.dbt_cloud_account import (
    ACCESS_URL,
    ACCOUNT_ID,
    DISCOVERY_URL,
    ENVIRONMENT_ID,
    TOKEN,
    FakeDbtAccount,
)
from tests.draft_helpers import DraftCollector
from tests.test_collect_service import _base_branch, _stored
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_dbt_cloud_connections import account as account  # fixture réutilisée
from tests.test_sources import branch as branch  # fixture réutilisée

INDEX = schema_index_name(EXTRACTOR_ID)
ACCESS = DbtAccess.from_params(
    {"account_id": ACCOUNT_ID, "access_url": ACCESS_URL, "discovery_url": DISCOVERY_URL}, TOKEN
)
ALL_IDS = [
    "exposure.librairie.tableau_ventes",
    "macro.librairie.centimes_en_euros",
    "metric.librairie.chiffre_affaires",
    "model.librairie.commandes",
    "seed.librairie.pays",
    "semantic_model.librairie.commandes",
    "snapshot.librairie.clients_historique",
    "source.librairie.boutique.clients",
    "test.librairie.not_null_commandes_id.5a1b",
]


class Raw:
    """`raw/` d'une source, en mémoire."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def read_index(self, name: str) -> str | None:
        return self.files.get(name)

    def read_output(self, path: str) -> str | None:
        return self.files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self.files)

    def find_schema(self, name: str) -> str | None:
        return None


def read_env(environment: str = ENVIRONMENT_ID) -> EnvironmentRead:
    return asyncio.run(EnvironmentReader(ACCESS, environment).read())


def collect(raw: Raw, *, force: bool = False) -> tuple[EnvironmentRead, PluginResult]:
    """Une collecte, comme `SourceCollector.collect_dbt_cloud`, appliquée à `raw`."""
    read = read_env()
    contents = {uid: node_to_source(node) for uid, node in read.nodes.items()}
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(contents.items())],
        contents=contents,
        raw=raw,
        params={},
        force=force,
        branch="main",
    )
    result = DbtCloudExtractor().run(context)
    for action in result.writes:
        raw.files[action.path] = action.content
    for path in result.deletes:
        raw.files.pop(path, None)
    return read, result


def schema_of(raw: Raw, unique_id: str) -> dict[str, Any]:
    schema = load_schema(raw.files[f"{unique_id}.schema.yaml"])
    assert isinstance(schema, dict)
    return schema


def written(result: PluginResult) -> list[str]:
    return sorted(a.path for a in result.writes if a.path != INDEX)


def notes(read: EnvironmentRead) -> list[tuple[str, str, str]]:
    return [(n.source, n.cause, n.detail) for n in read.notes]


# === Lecture et schémas ==========================================================================


def test_chaque_type_de_noeud_devient_un_objet_raw(account: FakeDbtAccount) -> None:
    raw = Raw()
    read, result = collect(raw)
    assert sorted(read.nodes) == ALL_IDS
    assert written(result) == [f"{uid}.schema.yaml" for uid in ALL_IDS]
    kinds = {schema_of(raw, uid)["x-kind"] for uid in ALL_IDS}
    assert kinds == {
        "model", "source", "seed", "snapshot", "test", "exposure", "metric",
        "semantic_model", "macro",
    }  # fmt: skip
    for uid in ALL_IDS:
        validate_schema(schema_of(raw, uid))
    assert read.project == "entrepot"


def test_ce_que_porte_un_modele(account: FakeDbtAccount) -> None:
    raw = Raw()
    collect(raw)
    model = schema_of(raw, "model.librairie.commandes")
    assert model["title"] == "commandes"
    assert model["description"] == "Une ligne par commande."
    assert model["x-dbt-unique-id"] == "model.librairie.commandes"
    assert model["x-dbt-package"] == "librairie"
    assert model["x-dbt-path"] == "models/marts/commandes.sql"
    assert model["x-dbt-tags"] == ["finance", "marts"]
    assert model["x-dbt-meta"] == {"owner": "equipe-ventes", "niveau": 2}
    assert model["x-dbt-owner"] == "equipe-ventes"
    assert model["x-dbt-group"] == "ventes"
    # Les trois noms dans l'entrepôt, tels quels.
    assert (model["x-dbt-database"], model["x-dbt-schema"], model["x-dbt-alias"]) == (
        "ANALYTICS",
        "MARTS",
        "FCT_COMMANDES",
    )
    assert model["x-dbt-materialization"] == "table"
    assert model["x-dbt-parents"] == [
        "seed.librairie.pays",
        "source.librairie.boutique.clients",
    ]
    assert model["x-dbt-children"] == ["exposure.librairie.tableau_ventes"]
    assert model["x-dbt-details"] == {"access": "public"}
    assert sorted(model["properties"]) == ["client_id", "email", "id"]
    assert model["properties"]["email"] == {
        "description": "Colonne email",
        "x-dbt-type": "TEXT",
        "x-dbt-tags": ["pii"],
    }
    # Lignage colonne, quand l'API le rend.
    assert model["properties"]["client_id"]["x-dbt-lineage"] == [
        "source.librairie.boutique.clients.id"
    ]


def test_source_exposure_metrique(account: FakeDbtAccount) -> None:
    raw = Raw()
    collect(raw)
    source = schema_of(raw, "source.librairie.boutique.clients")
    assert source["x-dbt-alias"] == "CLIENTS"
    assert source["x-dbt-details"] == {"sourceName": "boutique"}
    exposure = schema_of(raw, "exposure.librairie.tableau_ventes")
    assert exposure["x-dbt-details"] == {
        "exposureType": "dashboard",
        "ownerName": "Équipe ventes",
        "url": "https://bi.example.com/ventes",
    }
    metric = schema_of(raw, "metric.librairie.chiffre_affaires")
    assert metric["x-dbt-parents"] == ["semantic_model.librairie.commandes"]
    test = schema_of(raw, "test.librairie.not_null_commandes_id.5a1b")
    assert test["x-dbt-details"] == {"columnName": "id", "testType": "GENERIC_DATA_TEST"}


def test_colonnes_absentes_signalees(account: FakeDbtAccount) -> None:
    """Critère 5 : `dbt docs generate` jamais lancé pour le seed — collecté sans colonnes,
    et le journal le dit."""
    raw = Raw()
    read, _ = collect(raw)
    seed = schema_of(raw, "seed.librairie.pays")
    assert "properties" not in seed
    assert seed["x-dbt-columns-unread"] is True
    assert (("", COLUMNS_UNREAD, "1")) in notes(read)


def test_lecture_seule_par_la_discovery_api(account: FakeDbtAccount) -> None:
    read_env()
    assert {(r.method, str(r.url)) for r in account.requests} == {("POST", DISCOVERY_URL)}
    for request in account.requests:
        query = json.loads(request.content)["query"]
        assert query.startswith("query ") and "mutation" not in query
    assert set(account.authorizations) == {f"Bearer {TOKEN}"}


# === Pagination ==================================================================================


def test_plusieurs_milliers_de_noeuds_aucun_perdu(account: FakeDbtAccount) -> None:
    """Critère 2 : la Discovery API pagine ; tous les nœuds sont lus, y compris ceux de la
    dernière page incomplète."""
    model = account.nodes["models"][0]
    account.nodes["models"] = [
        {**model, "uniqueId": f"model.librairie.m{i:04d}", "name": f"m{i:04d}"} for i in range(3210)
    ]
    account.page_size_cap = 100
    read = read_env()
    models = [uid for uid in read.nodes if uid.startswith("model.")]
    assert len(models) == 3210
    assert "model.librairie.m3209" in read.nodes


def test_moins_de_noeuds_que_annonce(account: FakeDbtAccount) -> None:
    account.total_bonus = 1
    with pytest.raises(DbEngineError) as refused:
        read_env()
    assert refused.value.code == READ_INCOMPLETE


# === Recollecte ==================================================================================


def test_recollecte_sans_changement_ne_reecrit_rien(account: FakeDbtAccount) -> None:
    raw = Raw()
    collect(raw)
    before = dict(raw.files)
    _, result = collect(raw)
    assert written(result) == [] and result.deletes == []
    assert result.unchanged == len(ALL_IDS)
    assert raw.files == before


def test_noeud_supprime_disparait_noeud_modifie_mis_a_jour(account: FakeDbtAccount) -> None:
    raw = Raw()
    collect(raw)
    account.nodes["macros"] = []
    account.nodes["seeds"][0]["description"] = "Les pays livrés."
    _, result = collect(raw)
    assert "macro.librairie.centimes_en_euros.schema.yaml" not in raw.files
    assert written(result) == ["seed.librairie.pays.schema.yaml"]
    assert schema_of(raw, "seed.librairie.pays")["description"] == "Les pays livrés."
    assert result.deleted == 1 and result.modified == 1
    entries = parse_tech_manifest(raw.files[INDEX]).entries
    assert "macro.librairie.centimes_en_euros" not in entries


# === Ce que l'API ne donne pas ===================================================================


def test_types_non_confirmes_absents_sans_bloquer(account: FakeDbtAccount) -> None:
    """Décision de Gael (24/12/2026) : modèles sémantiques, macros et lignage colonne sont
    tentés ; si l'API ne les connaît pas, le reste est collecté et le journal le dit."""
    account.unknown_fields = {"semanticModels", "macros", "lineage"}
    read = read_env()
    assert not any(uid.startswith(("macro.", "semantic_model.")) for uid in read.nodes)
    assert len(read.nodes) == len(ALL_IDS) - 2
    assert notes(read)[:3] == [
        ("semanticModels", TYPE_UNAVAILABLE, ""),
        ("macros", TYPE_UNAVAILABLE, ""),
        ("", COLUMN_LINEAGE_UNAVAILABLE, ""),
    ]


def test_champ_inconnu_lecture_reduite(account: FakeDbtAccount) -> None:
    """Un champ de la sélection complète que l'API refuse : le type est relu avec les
    champs documentés, et le journal dit lequel."""
    account.unknown_fields = {"ownerName"}
    read = read_env()
    assert ("exposures", FIELDS_REDUCED, "") in notes(read)
    exposure = read.nodes["exposure.librairie.tableau_ventes"]
    # La simulation rend le nœud entier ; la sélection réduite est celle qui est acceptée.
    assert exposure.name == "tableau_ventes"


def test_type_confirme_refuse_arrete_la_lecture(account: FakeDbtAccount) -> None:
    account.unknown_fields = {"models"}
    with pytest.raises(DbEngineError) as refused:
        read_env()
    assert refused.value.code == "dbt_unexpected_response"


def test_environnement_inconnu(account: FakeDbtAccount) -> None:
    with pytest.raises(DbEngineError) as refused:
        read_env("999")
    assert refused.value.code == "dbt_environment_not_found"


# === De bout en bout : le collecteur, la base ====================================================


async def _collect(collector: SourceCollector, space: GitSpace) -> CollectReport:
    return await collector.collect_dbt_cloud(
        workdir=None,
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="dbt",
        access=ACCESS,
        environment_id=ENVIRONMENT_ID,
        author_email="a@a",
        force=False,
    )


async def test_collecteur_inscrit_puis_ne_reecrit_rien(
    setup: tuple[DraftCollector, GitSpace, Path, Path], account: FakeDbtAccount
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    report = await _collect(collector, space)
    assert (report.added, report.modified, report.deleted) == (len(ALL_IDS), 0, 0)
    assert [(n.cause, n.detail) for n in report.notes] == [(COLUMNS_UNREAD, "1")]
    stored = await _stored(collector, space, "dbt")
    assert sorted(parse_tech_manifest(stored[INDEX]).entries) == ALL_IDS
    again = await _collect(collector, space)
    assert (again.added, again.modified, again.deleted, again.unchanged) == (0, 0, 0, 9)
    assert await _stored(collector, space, "dbt") == stored


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"applied_null": True}, NOT_APPLIED),
        ({"valid_tokens": set()}, TOKEN_REFUSED),
        ({"cut_after": 4, "cut_status": 429}, QUOTA_EXCEEDED),
        ({"cut_after": 4}, "dbt_discovery_unreachable"),
    ],
)
async def test_collecteur_echec_propre_raw_garde(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
    account: FakeDbtAccount,
    change: dict[str, Any],
    code: str,
) -> None:
    """Critères 4 et 6 : environnement sans run réussi, jeton refusé, quota dépassé ou
    coupure en cours — la collecte échoue avec sa cause, raw garde l'état précédent."""
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    await _collect(collector, space)
    before = await _stored(collector, space, "dbt")
    for key, value in change.items():
        setattr(account, key, value)
    account.discovery_calls = 0
    with pytest.raises(CollectionError) as refused:
        await _collect(collector, space)
    assert refused.value.code == code
    assert await _stored(collector, space, "dbt") == before


# === Manifeste et explorateur ====================================================================


def _manifest(parameters: dict[str, object]) -> dict[str, object]:
    return {
        "version": 2,
        "slug": "dbt",
        "label": "dbt",
        "type": "dbt-cloud",
        "connection": "dbt-acme",
        "parameters": parameters,
    }


def test_manifeste_de_source_dbt_cloud() -> None:
    manifest = manifest_from_mapping(_manifest({"environment_id": "102"}))
    assert manifest.type == "dbt-cloud"
    assert manifest_from_mapping(_manifest({"environment_id": 102})).parameters == {
        "environment_id": 102
    }


@pytest.mark.parametrize(
    ("parameters", "error"),
    [
        ({}, "environment_id_required"),
        ({"environment_id": "abc"}, "environment_id_invalid"),
        ({"environment_id": True}, "environment_id_invalid"),
        ({"environment_id": "102", "jobs": True}, "unknown_key:parameters.jobs"),
    ],
)
def test_manifeste_de_source_dbt_cloud_refus(parameters: dict[str, object], error: str) -> None:
    with pytest.raises(ManifestError) as refused:
        manifest_from_mapping(_manifest(parameters))
    assert error in refused.value.fields


def test_explorateur_par_type_puis_package() -> None:
    entries = SourceEntries(
        slug="dbt",
        label="dbt",
        type="dbt-cloud",
        database="",
        collected=True,
        objects=[],
        documents=[],
    )
    obj = ExplorerObject(
        file="model.librairie.commandes.schema.yaml",
        title="commandes",
        kind="model",
        fields=3,
        origin="model.librairie.commandes",
        parser="dbt-cloud",
        badges=(),
        excluded_by="",
    )
    assert object_folder("origin", entries, obj) == "model/librairie"
    assert object_folder("kind", entries, obj) == "model"


# === De bout en bout : l'API =====================================================================


async def test_api_declarer_puis_collecter_un_environnement(
    branch: tuple[AsyncClient, str, str, str], account: FakeDbtAccount
) -> None:
    client, space_id, branch_id, _forge = branch
    params = {"account_id": ACCOUNT_ID, "access_url": ACCESS_URL, "discovery_url": DISCOVERY_URL}
    r = await client.post(
        f"/api/spaces/{space_id}/connections/databases",
        json={
            "label": "dbt Acme",
            "slug": "dbt-acme",
            "engine": "dbt-cloud",
            "params": params,
            "secret": TOKEN,
        },
    )
    assert r.status_code == 201, r.text
    connection_id = r.json()["id"]

    # Les environnements de déploiement, pour choisir celui de la source.
    r = await client.get(
        f"/api/spaces/{space_id}/connections/databases/{connection_id}/dbt-environments"
    )
    assert r.status_code == 200, r.text
    assert [(e["id"], e["project_name"], e["name"]) for e in r.json()["environments"]] == [
        ("102", "Entrepôt", "Production"),
        ("201", "Finance", "Recette"),
    ]
    assert TOKEN not in r.text

    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    body = {"slug": "dbt", "label": "dbt Production", "type": "dbt-cloud",
            "connection": "dbt-acme", "parameters": {"environment_id": ENVIRONMENT_ID}}  # fmt: skip
    r = await client.post(base, json=body)
    assert r.status_code == 201, r.text
    assert r.json()["connection"]["engine"] == "dbt-cloud"

    r = await client.post(f"{base}/dbt/collect")
    assert r.status_code == 200, r.text
    assert r.json()["added"] == len(ALL_IDS)
    assert {"source": "", "cause": COLUMNS_UNREAD, "detail": "1"} in r.json()["notes"]
    assert TOKEN not in r.text

    explorer = f"/api/spaces/{space_id}/branches/{branch_id}/raw-explorer"
    r = await client.get(f"{explorer}/dbt/tree", params={"mode": "origin"})
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "dbt-cloud" and r.json()["objects"] == len(ALL_IDS)
    r = await client.get(
        f"{explorer}/dbt/folder", params={"mode": "origin", "path": "model/librairie"}
    )
    assert [o["title"] for o in r.json()["objects"]] == ["commandes"]

    # Rien d'appliqué : un refus nommé, pas une erreur 500, et raw intact.
    account.applied_null = True
    r = await client.post(f"{base}/dbt/collect")
    assert (r.status_code, r.json()["error"]) == (409, NOT_APPLIED)
    r = await client.get(f"{explorer}/dbt/tree", params={"mode": "origin"})
    assert r.json()["objects"] == len(ALL_IDS)
