"""Ticket bdc43b2a : un texte qu'un fichier collecté porte et que PostgreSQL refuse ne
bloque plus l'espace.

Les faits d'un fichier raw partent en base dans une colonne `jsonb`. La garde par fichier
(ticket 4bda1580) entourait leur calcul, pas leur écriture : un seul texte refusé (un
caractère nul, un demi-caractère UTF-16 isolé) faisait échouer la collecte, puis chaque
lecture de Sources, de l'Explorateur et de la Curation de tout l'espace.

D'abord de bout en bout, par l'API et sur une vraie base : des sources Git déclarées, la
collecte, puis les lectures, puis l'objet retenu et le libellé d'une source (l'asset et
le manifeste passent par l'index des documents, qui avait le même défaut). Ensuite
l'écriture elle-même, sur une vraie connexion : le lot d'abord, la ligne à ligne
seulement en repli."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.db.text import REPLACEMENT
from ossie_studio.doc_index import service as doc_index_service
from ossie_studio.doc_index.extract import INDEXER_VERSION
from ossie_studio.sources import collect_core, raw_index
from ossie_studio.sources.raw_index import db_raw_index, db_refresh_raw_facts
from ossie_studio.sources.raw_store import CollectionInfo, db_store_collection
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_collect_service import _make_bare_with
from tests.test_raw_store import _space

_LIVRE = "namespace Acme.Librairie;\npublic class Livre { public string Titre { get; set; } }\n"
# Un schéma Avro valide : l'échappement JSON du caractère nul est du JSON valide.
_AVRO_NUL = (
    '{"type": "record", "name": "Commande", "namespace": "acme", '
    '"doc": "fin de champ \\u0000", "fields": [{"name": "id", "type": "string"}]}'
)
_PARSERS = ["csharp", "avro", "openapi"]


def _avro(name: str, field: str = "id") -> str:
    return (
        f'{{"type": "record", "name": "{name}", "namespace": "acme", '
        f'"fields": [{{"name": "{field}", "type": "string"}}]}}'
    )


def _openapi(title: str, prop: str = "titre", schema_title: str = "Livre") -> str:
    return (
        f"openapi: 3.0.3\ninfo:\n  title: {title}\n  version: '1.0'\npaths: {{}}\n"
        "components:\n  schemas:\n    Livre:\n      type: object\n"
        f"      title: {schema_title}\n      properties:\n        {prop}: {{type: string}}\n"
    )


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
async def conn(app: FastAPI) -> asyncpg.Connection:
    async with app.state.pool.acquire() as connection:
        yield connection


class _Journal:
    """Faux journal : la configuration garde chaque journaliseur à sa première
    utilisation, `structlog.testing.capture_logs` ne verrait rien."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __getattr__(self, level: str) -> Callable[..., None]:
        def record(event: str, **fields: Any) -> None:
            self.events.append({"event": event, "level": level, **fields})

        return record

    def named(self, *names: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["event"] in names]


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> _Journal:
    """Ce que journalisent l'écriture des faits, l'index des documents et `log_crash`."""
    found = _Journal()
    monkeypatch.setattr(raw_index, "log", found)
    monkeypatch.setattr(doc_index_service, "log", found)
    monkeypatch.setattr(collect_core, "log", found)
    return found


async def _declare(
    sp: ApiSpace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repos: dict[str, dict[str, str]]
) -> None:
    """Déclare une source Git par dépôt (slug → fichiers). La collecte lit des dépôts
    locaux ; la forge factice ne sert qu'à vérifier la déclaration."""
    from ossie_studio.sources import source_actions

    urls = {
        f"octocat/{slug}": _make_bare_with(tmp_path, f"depot-{slug}", files)[0]
        for slug, files in repos.items()
    }

    class _LocalStrategy:
        def git_clone_url(self, _base: str, repository: str) -> str:
            return urls[repository]

        def git_username(self) -> str:
            return "x"

    for slug in repos:
        body = {
            "slug": slug,
            "label": slug,
            "type": "git",
            "connection": "github",
            "parameters": {"repository": f"octocat/{slug}", "branch": "main", "parsers": _PARSERS},
        }
        r = await sp.client.post(f"{sp.base}/sources", json=body)
        assert r.status_code == 201, r.text
    monkeypatch.setattr(source_actions, "get_strategy", lambda _forge: _LocalStrategy())


async def _declare_only(sp: ApiSpace, slug: str, label: str = "") -> None:
    """Déclare une source sans la collecter (son raw est posé en base par le test)."""
    body = {
        "slug": slug,
        "label": label or slug,
        "type": "git",
        "connection": "github",
        "parameters": {"repository": f"octocat/{slug}", "branch": "main", "parsers": _PARSERS},
    }
    r = await sp.client.post(f"{sp.base}/sources", json=body)
    assert r.status_code == 201, r.text


def _manifest(slug: str, label: str) -> str:
    """Le manifeste d'une source Git écrit à la main, `label` avec ses échappements YAML."""
    return (
        f'version: 2\nslug: {slug}\nlabel: "{label}"\ntype: git\nconnection: github\n'
        f"parameters:\n  repository: octocat/{slug}\n  branch: main\n"
        f"  parsers: [{', '.join(_PARSERS)}]\n"
    )


async def _collect(sp: ApiSpace, slug: str) -> dict[str, Any]:
    r = await sp.client.post(f"{sp.base}/sources/{slug}/collect")
    assert r.status_code == 200, r.text
    report: dict[str, Any] = r.json()
    return report


async def _reads(sp: ApiSpace, slugs: list[str]) -> dict[str, int]:
    """Les lectures que le défaut mettait en erreur 500, pour chaque source de l'espace."""
    urls = [f"{sp.base}/raw-explorer", f"{sp.base}/sources"]
    for slug in slugs:
        urls.append(f"{sp.base}/raw-explorer/{slug}/tree")
        urls.append(f"{sp.base}/sources/{slug}/curation")
    return {url.removeprefix(sp.base): (await sp.client.get(url)).status_code for url in urls}


def _all_200(slugs: list[str]) -> dict[str, int]:
    expected = {"/raw-explorer": 200, "/sources": 200}
    for slug in slugs:
        expected[f"/raw-explorer/{slug}/tree"] = 200
        expected[f"/sources/{slug}/curation"] = 200
    return expected


async def _folder(sp: ApiSpace, slug: str, path: str) -> dict[str, Any]:
    """Un dossier de la source dans l'Explorateur : ses objets et ses contrats."""
    r = await sp.client.get(f"{sp.base}/raw-explorer/{slug}/folder", params={"path": path})
    assert r.status_code == 200, r.text
    folder: dict[str, Any] = r.json()
    return folder


async def _curation_titles(sp: ApiSpace, slug: str) -> list[str]:
    listed = (await sp.client.get(f"{sp.base}/sources/{slug}/curation")).json()
    return [o["title"] for o in listed["objects"]]


async def _facts(sp: ApiSpace, slug: str) -> dict[str, tuple[Any, int]]:
    """Chemin raw → (faits, version des faits) tels que rangés en base."""
    assert sp.app is not None
    async with sp.app.state.pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT path, facts, facts_version FROM raw_objects "
            "WHERE space_id = $1 AND source_slug = $2",
            uuid.UUID(sp.space_id),
            slug,
        )
    return {r["path"]: (r["facts"], r["facts_version"]) for r in rows}


# --- De bout en bout : la collecte, puis les lectures ---------------------------------------


async def test_un_fichier_au_texte_refuse_par_la_base_ne_bloque_ni_la_collecte_ni_l_espace(
    sp: ApiSpace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: _Journal
) -> None:
    """Critère 1, le scénario du ticket : la collecte se termine, les lectures de
    Sources, de l'Explorateur et de la Curation répondent pour la source fautive comme
    pour l'autre, et l'objet du fichier fautif est listé."""
    await _declare(
        sp,
        tmp_path,
        monkeypatch,
        {
            "app": {"src/Livre.cs": _LIVRE},
            "contrats": {"src/Livre.cs": _LIVRE, "schemas/commande.avsc": _AVRO_NUL},
        },
    )
    await _collect(sp, "app")
    assert await _reads(sp, ["app"]) == _all_200(["app"])

    report = await _collect(sp, "contrats")
    assert report["errors"] == []
    assert await _reads(sp, ["app", "contrats"]) == _all_200(["app", "contrats"])
    # L'objet du fichier fautif est listé, dans l'Explorateur comme en Curation.
    listed = await _folder(sp, "contrats", "schemas")
    [commande] = listed["objects"]
    assert (commande["title"], commande["origin"]) == ("Commande", "schemas/commande.avsc")
    assert "error" not in commande["badges"]
    assert await _curation_titles(sp, "contrats") == ["Livre", "Commande"]
    assert await _curation_titles(sp, "app") == ["Livre"]
    # Le caractère est remplacé dans les faits seulement ; le journal nomme le fichier.
    facts, version = (await _facts(sp, "contrats"))[commande["file"]]
    assert facts["raw_schema"]["summary"]["description"] == f"fin de champ {REPLACEMENT}"
    assert version == INDEXER_VERSION
    assert journal.named("raw_facts_text_replaced") == [
        {
            "event": "raw_facts_text_replaced",
            "level": "warning",
            "source": "contrats",
            "path": commande["file"],
        }
    ]
    # Le contenu d'origine n'est pas touché : ni le raw rangé en base, ni la copie du
    # contrat, qui est celle du dépôt.
    assert sp.app is not None
    async with sp.app.state.pool.acquire() as connection:
        content = await connection.fetchval(
            "SELECT content FROM raw_objects WHERE source_slug = 'contrats' AND path = $1",
            commande["file"],
        )
    assert 'description: "fin de champ \\0"' in content
    r = await sp.client.get(
        f"{sp.base}/raw-explorer/contrats/contract",
        params={"path": listed["contracts"][0]["path"]},
    )
    assert r.status_code == 200 and r.json()["yaml"] == _AVRO_NUL


@pytest.mark.parametrize(
    ("files", "folder", "kind", "title"),
    [
        (
            {"api/openapi.yaml": _openapi('"Acme\\0API"')},
            "api",
            "contracts",
            f"Acme{REPLACEMENT}API",
        ),
        (
            {"schemas/commande.avsc": _avro("Commande \\ud83d")},
            "schemas",
            "contracts",
            f"acme.Commande {REPLACEMENT}",
        ),
        (
            {"schemas/commande.avsc": _avro("R\\udce9sum\\udce9")},
            "schemas",
            "contracts",
            f"acme.R{REPLACEMENT}sum{REPLACEMENT}",
        ),
        (
            {"api/openapi.yaml": _openapi("Librairie", prop='"titre\\0"', schema_title="Ouvrage")},
            "api",
            "objects",
            "Ouvrage",
        ),
        (
            {"schemas/commande.avsc": _avro("Commande", field="id\\u0000")},
            "schemas",
            "objects",
            "Commande",
        ),
    ],
    ids=["titre-yaml-nul", "demi-caractere-haut", "demi-caractere-bas", "cle-yaml", "cle-json"],
)
async def test_memes_resultats_pour_chaque_texte_que_la_base_refuse(
    sp: ApiSpace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    folder: str,
    kind: str,
    title: str,
) -> None:
    """Critère 2 : caractère nul d'un titre YAML, demi-caractère UTF-16 isolé (haut, bas),
    et caractère dans une clé (nom de propriété) : la collecte se termine, les lectures
    répondent, l'objet du fichier fautif est listé."""
    await _declare(
        sp,
        tmp_path,
        monkeypatch,
        {"app": {"src/Livre.cs": _LIVRE}, "contrats": {"src/Livre.cs": _LIVRE, **files}},
    )
    await _collect(sp, "app")
    await _collect(sp, "contrats")
    assert await _reads(sp, ["app", "contrats"]) == _all_200(["app", "contrats"])
    assert title in [item["title"] for item in (await _folder(sp, "contrats", folder))[kind]]
    stored = await _facts(sp, "contrats")
    assert {version for _facts_, version in stored.values()} == {INDEXER_VERSION}
    if kind == "objects":
        # La clé est remplacée comme une valeur : le nom de la propriété reste lisible.
        [names] = [
            f["raw_schema"]["summary"]["field_names"]
            for f, _version in stored.values()
            if f and "raw_schema" in f and f["raw_schema"]["summary"]["title"] == title
        ]
        assert names == [f"{'titre' if folder == 'api' else 'id'}{REPLACEMENT}"]


async def test_un_espace_deja_bloque_redevient_lisible_a_la_premiere_lecture(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Critère 3 : l'état laissé par le défaut (raw inscrit, faits jamais écrits) se
    répare à la première lecture, sans migration et sans nouvelle collecte."""
    await _declare_only(sp, "app")
    await _declare_only(sp, "contrats")
    sain = "$id: livre.schema.yaml\ntitle: Livre\ntype: object\n"
    fautif = '$id: commande.schema.yaml\ntitle: Commande\ndescription: "fin de champ \\0"\n'
    await store_source_raw(app, sp.space_id, "app", {"livre.schema.yaml": sain})
    await store_source_raw(
        app, sp.space_id, "contrats", {"livre.schema.yaml": sain, "commande.schema.yaml": fautif}
    )
    before = await _facts(sp, "contrats")
    assert set(before.values()) == {(None, 0)}  # rien d'écrit par le défaut

    assert await _reads(sp, ["app", "contrats"]) == _all_200(["app", "contrats"])
    assert await _curation_titles(sp, "contrats") == ["Commande", "Livre"]
    facts, version = (await _facts(sp, "contrats"))["commande.schema.yaml"]
    assert facts["raw_schema"]["summary"]["description"] == f"fin de champ {REPLACEMENT}"
    assert version == INDEXER_VERSION
    # Réparé une fois : les lectures suivantes n'ont plus rien à recalculer.
    async with app.state.pool.acquire() as connection:
        assert await db_refresh_raw_facts(connection, uuid.UUID(sp.space_id)) == 0


async def test_une_ligne_refusee_pour_une_autre_raison_n_empeche_pas_les_autres(
    sp: ApiSpace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: _Journal
) -> None:
    """Critère 4, de bout en bout : un titre qui n'est pas un nombre fini, que `jsonb`
    refuse sans qu'aucun texte soit en cause. La collecte se termine, les lectures
    répondent, la ligne garde le badge « erreur » et la trace, les autres sont écrites."""
    contract = _openapi("Librairie", schema_title=".nan")
    await _declare(
        sp,
        tmp_path,
        monkeypatch,
        {
            "app": {"src/Livre.cs": _LIVRE},
            "contrats": {"src/Livre.cs": _LIVRE, "api/openapi.yaml": contract},
        },
    )
    await _collect(sp, "app")
    await _collect(sp, "contrats")
    assert await _reads(sp, ["app", "contrats"]) == _all_200(["app", "contrats"])
    [refused] = (await _folder(sp, "contrats", "api"))["objects"]
    assert "error" in refused["badges"]
    stored = await _facts(sp, "contrats")
    facts, version = stored[refused["file"]]
    assert facts["facts_error"].startswith("InvalidTextRepresentationError: ")
    assert facts["raw_schema"]["summary"]["error"] is True
    # À la version courante : la ligne n'est pas recalculée à chaque lecture.
    assert version == INDEXER_VERSION
    # Les autres lignes de la source sont écrites, avec leurs vrais faits.
    assert await _curation_titles(sp, "contrats") == ["Livre"]
    assert {v for _f, v in stored.values()} == {INDEXER_VERSION}
    assert [f for f, _v in stored.values() if f and "facts_error" in f] == [facts]
    # Le journal nomme la source et le chemin, avec la pile.
    [crash] = journal.named("raw_facts_refused")
    assert (crash["source"], crash["path"]) == ("contrats", refused["file"])
    assert (crash["level"], crash["error_type"]) == ("error", "InvalidTextRepresentationError")
    assert str(crash["traceback"]).startswith("Traceback")
    # Une fois : les lectures qui ont suivi la collecte n'ont rien recalculé.
    assert len(journal.named("raw_facts_batch_refused")) == 1


# --- L'objet retenu : son asset passe par l'index des documents ------------------------------


async def _retain(sp: ApiSpace, slug: str, path: str) -> None:
    r = await sp.client.post(f"{sp.base}/sources/{slug}/curation/retain", json={"path": path})
    assert r.status_code == 200, r.text


async def _indexed_asset(sp: ApiSpace, slug: str, name: str) -> tuple[list[str], Any]:
    """Les clés et les faits que l'index des documents garde de l'asset."""
    assert sp.app is not None
    async with sp.app.state.pool.acquire() as connection:
        row = await connection.fetchrow(
            "SELECT keys, facts FROM doc_index_content WHERE space_id = $1 AND path = $2",
            uuid.UUID(sp.space_id),
            f"sources/{slug}/assets/{name}",
        )
    assert row is not None
    return list(row["keys"]), row["facts"]


@pytest.mark.parametrize(
    ("files", "retained", "asset"),
    [
        (
            {"api/openapi.yaml": _openapi("Librairie", schema_title='"Acme\\0Livre"')},
            "api-openapi-1-0-livre.schema.yaml",
            {"title": f"Acme{REPLACEMENT}Livre", "properties": {"titre": True}},
        ),
        (
            {"schemas/commande.avsc": _avro("Commande", field="id\\u0000")},
            "schemas-commande-avsc-acme-commande.schema.yaml",
            {"title": "Commande", "properties": {f"id{REPLACEMENT}": True}},
        ),
    ],
    ids=["titre", "cle"],
)
async def test_retenir_l_objet_du_fichier_fautif_ne_rebloque_pas_l_espace(
    sp: ApiSpace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    journal: _Journal,
    files: dict[str, str],
    retained: str,
    asset: dict[str, Any],
) -> None:
    """L'objet listé se retient : son asset, copie du raw, porte le même texte dans le
    dépôt de l'espace, et l'index des documents le rangeait en base sans le filtre. Les
    lectures répondent encore ; l'index nomme le fichier au journal."""
    await _declare(sp, tmp_path, monkeypatch, {"contrats": {"src/Livre.cs": _LIVRE, **files}})
    await _collect(sp, "contrats")
    await _retain(sp, "contrats", retained)

    assert await _reads(sp, ["contrats"]) == _all_200(["contrats"])
    listed = (await sp.client.get(f"{sp.base}/sources/contrats/curation")).json()["objects"]
    assert {o["path"]: o["retained"] for o in listed}[retained] != "none"
    keys, facts = await _indexed_asset(sp, "contrats", retained)
    assert keys == [f"path:sources/contrats/assets/{retained}", f"schema_asset:contrats/{retained}"]
    assert {k: facts["asset_schema"][k] for k in asset} == asset
    assert journal.named("doc_index_text_replaced") == [
        {
            "event": "doc_index_text_replaced",
            "level": "warning",
            "path": f"sources/contrats/assets/{retained}",
        }
    ]


async def test_retenir_un_objet_refuse_pour_une_autre_raison_ne_rebloque_pas_l_espace(
    sp: ApiSpace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: _Journal
) -> None:
    """Même garde pour ce que la base refuse sans qu'un texte soit en cause : l'asset
    reçoit l'entrée d'erreur de l'index (sa clé de chemin, `facts_error`), le journal
    le nomme, les lectures répondent."""
    contract = _openapi("Librairie", schema_title=".nan")
    files = {"src/Livre.cs": _LIVRE, "api/openapi.yaml": contract}
    await _declare(sp, tmp_path, monkeypatch, {"contrats": files})
    await _collect(sp, "contrats")
    retained = "api-openapi-1-0-livre.schema.yaml"
    await _retain(sp, "contrats", retained)

    assert await _reads(sp, ["contrats"]) == _all_200(["contrats"])
    keys, facts = await _indexed_asset(sp, "contrats", retained)
    assert keys == [f"path:sources/contrats/assets/{retained}"]
    assert facts["facts_error"].startswith("InvalidTextRepresentationError: ")
    refused = journal.named("doc_index_file_refused")
    assert [(e["path"], e["level"], e["error_type"]) for e in refused] == [
        (f"sources/contrats/assets/{retained}", "error", "InvalidTextRepresentationError")
    ]


async def test_une_source_declaree_avec_un_texte_refuse_ne_bloque_pas_l_espace(
    sp: ApiSpace, journal: _Journal
) -> None:
    """Le même défaut par une autre porte : le manifeste d'une source est un fichier du
    dépôt de l'espace, que l'index des documents range en base. Un libellé au texte
    refusé mettait en erreur Sources et l'Explorateur dès la déclaration.

    Depuis le ticket aba7b174, l'écran refuse ce libellé à la déclaration : le manifeste
    est poussé hors d'Ossie, la seule porte qui reste. La source est en erreur, nommée."""
    forge_edit(sp, {"sources/app/manifest.yaml": _manifest("app", label="Acme\\0App")})

    assert await _reads(sp, ["app"]) == _all_200(["app"])
    listed = (await sp.client.get(f"{sp.base}/sources")).json()["sources"]
    assert [(s["slug"], s["ok"], s["error"]) for s in listed] == [
        ("app", False, "label_unstorable")
    ]
    assert [e["path"] for e in journal.named("doc_index_text_replaced")] == [
        "sources/app/manifest.yaml"
    ]


# --- L'écriture des faits, sur une vraie connexion ------------------------------------------

_SAIN = "$id: {name}.schema.yaml\ntitle: {name}\ntype: object\n"
_PAS_FINI = "$id: prix.schema.yaml\ntitle: .nan\ntype: object\n"


class _Counting:
    """La connexion du test, qui compte les allers-retours d'écriture."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn
        self.batches: list[int] = []
        self.single = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def executemany(self, query: str, args: list[tuple[Any, ...]]) -> None:
        self.batches.append(len(args))
        await self._conn.executemany(query, args)

    async def execute(self, query: str, *args: Any) -> str:
        self.single += 1
        status: str = await self._conn.execute(query, *args)
        return status


async def _stored(conn: asyncpg.Connection, space_id: uuid.UUID) -> dict[str, tuple[Any, int]]:
    rows = await conn.fetch(
        "SELECT path, facts, facts_version FROM raw_objects WHERE space_id = $1", space_id
    )
    return {r["path"]: (r["facts"], r["facts_version"]) for r in rows}


async def test_des_milliers_de_fichiers_sains_s_ecrivent_en_un_seul_lot(
    conn: asyncpg.Connection,
) -> None:
    """Critère 5 : pas un aller-retour en base par fichier."""
    space_id = await _space(conn)
    files = {f"objet-{i}.schema.yaml": _SAIN.format(name=f"objet-{i}") for i in range(3000)}
    await db_store_collection(conn, space_id, "api", before={}, after=files, info=CollectionInfo())
    counting = _Counting(conn)
    assert await db_refresh_raw_facts(counting, space_id) == 3000  # type: ignore[arg-type]
    assert (counting.batches, counting.single) == ([3000], 0)
    stored = await _stored(conn, space_id)
    assert {version for _facts, version in stored.values()} == {INDEXER_VERSION}
    assert stored["objet-2999.schema.yaml"][0]["raw_schema"]["summary"]["title"] == "objet-2999"


@pytest.mark.parametrize("in_transaction", [False, True], ids=["hors-transaction", "transaction"])
async def test_la_ligne_a_ligne_n_arrive_qu_en_repli_et_n_ecarte_que_la_ligne_refusee(
    conn: asyncpg.Connection, journal: _Journal, in_transaction: bool
) -> None:
    """Critères 4 et 5 : le lot d'abord ; refusé, chaque ligne est écrite seule, et celle
    que la base refuse reçoit des faits d'erreur. Dans une transaction (la tâche de
    collecte, une action de curation), le refus n'emporte pas ce qui l'entoure."""
    space_id = await _space(conn)
    files = {f"objet-{i}.schema.yaml": _SAIN.format(name=f"objet-{i}") for i in range(20)}
    files["prix.schema.yaml"] = _PAS_FINI
    await db_store_collection(conn, space_id, "api", before={}, after=files, info=CollectionInfo())
    counting = _Counting(conn)
    if in_transaction:
        async with conn.transaction():
            assert await db_refresh_raw_facts(counting, space_id) == 21  # type: ignore[arg-type]
            # La transaction qui entoure l'écriture reste utilisable.
            assert await conn.fetchval("SELECT 1") == 1
    else:
        assert await db_refresh_raw_facts(counting, space_id) == 21  # type: ignore[arg-type]
    # Un lot refusé, puis une écriture par ligne et une de plus pour les faits d'erreur.
    assert (counting.batches, counting.single) == ([21], 22)
    stored = await _stored(conn, space_id)
    assert {version for _facts, version in stored.values()} == {INDEXER_VERSION}
    failed, _version = stored.pop("prix.schema.yaml")
    assert failed["facts_error"].startswith("InvalidTextRepresentationError: ")
    assert failed["raw_schema"]["doc"] is None
    assert (failed["raw_schema"]["summary"]["error"], failed["raw_schema"]["summary"]["title"]) == (
        True,
        "",
    )
    for path, (facts, _v) in stored.items():
        assert "facts_error" not in facts
        assert facts["raw_schema"]["summary"]["title"] == path.removesuffix(".schema.yaml")
    assert [(e["event"], e.get("source"), e.get("path")) for e in journal.events] == [
        ("raw_facts_batch_refused", None, None),
        ("raw_facts_refused", "api", "prix.schema.yaml"),
    ]
    # Plus rien à recalculer : ni la ligne refusée, ni les autres.
    assert await db_refresh_raw_facts(counting, space_id) == 0  # type: ignore[arg-type]
    index = await db_raw_index(conn, space_id)
    assert index.files["sources/api/raw/prix.schema.yaml"][1] == failed


async def test_le_motif_d_un_calcul_qui_leve_passe_par_le_meme_filtre(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le motif des faits d'erreur (ticket 4bda1580) cite parfois un morceau du fichier :
    un texte que la base refuse n'y bloque pas l'écriture non plus."""
    from ossie_studio.sources import raw_facts

    real = raw_facts.file_facts

    def file_facts(path: str, data: bytes) -> object:
        if path.endswith("casse.schema.yaml"):
            raise ValueError("valeur inattendue : 'a\x00b\ud83d'")
        return real(path, data)

    monkeypatch.setattr(raw_facts, "file_facts", file_facts)
    space_id = await _space(conn)
    files = {"ok.schema.yaml": _SAIN.format(name="ok"), "casse.schema.yaml": "title: Casse\n"}
    await db_store_collection(conn, space_id, "api", before={}, after=files, info=CollectionInfo())
    counting = _Counting(conn)
    assert await db_refresh_raw_facts(counting, space_id) == 2  # type: ignore[arg-type]
    assert (counting.batches, counting.single) == ([2], 0)  # le lot passe du premier coup
    facts, version = (await _stored(conn, space_id))["casse.schema.yaml"]
    assert facts["facts_error"] == (
        f"ValueError: valeur inattendue : 'a{REPLACEMENT}b{REPLACEMENT}'"
    )
    assert version == INDEXER_VERSION


class _Refusing:
    """Une base qui refuse toute écriture, quelle que soit la ligne."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.attempts = 0

    async def fetch(self, *_args: object) -> list[dict[str, str]]:
        return [
            {
                "source_slug": "api",
                "path": f"{n}.schema.yaml",
                "content": "title: A\n",
                "checksum": n,
            }
            for n in ("a", "b")
        ]

    def is_in_transaction(self) -> bool:
        return False

    async def executemany(self, _query: str, _args: list[tuple[Any, ...]]) -> None:
        self.attempts += 1
        raise self.error

    async def execute(self, _query: str, *_args: Any) -> str:
        self.attempts += 1
        raise self.error


async def test_une_base_coupee_n_est_pas_prise_pour_un_fichier_fautif(journal: _Journal) -> None:
    """Seul un refus de la valeur désigne une ligne : une connexion perdue remonte dès
    le lot, sans ligne à ligne, et aucun fichier sain ne reçoit de faits d'erreur."""
    down = _Refusing(asyncpg.PostgresConnectionError("connexion perdue"))
    with pytest.raises(asyncpg.PostgresConnectionError):
        await db_refresh_raw_facts(down, uuid.uuid4())  # type: ignore[arg-type]
    assert down.attempts == 1
    assert journal.events == []


async def test_des_faits_d_erreur_refuses_eux_aussi_l_erreur_remonte(journal: _Journal) -> None:
    """L'erreur n'est pas avalée : quand la base refuse jusqu'aux faits d'erreur, la
    lecture échoue comme avant."""
    refusing = _Refusing(asyncpg.DataError("valeur refusée"))
    with pytest.raises(asyncpg.DataError):
        await db_refresh_raw_facts(refusing, uuid.uuid4())  # type: ignore[arg-type]
    # Le lot, la première ligne, ses faits d'erreur : l'erreur remonte dès là.
    assert refusing.attempts == 3
    assert [(e["event"], e.get("path")) for e in journal.events] == [
        ("raw_facts_batch_refused", None),
        ("raw_facts_refused", "a.schema.yaml"),
    ]
