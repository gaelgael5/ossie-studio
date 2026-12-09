"""Objets raw en base, par espace (ticket 8f46251b) : écart entre deux collectes, version
précédente, états, lectures."""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio.sources.collect_core import checksum
from ossie_studio.sources.raw_store import (
    STATE_MODIFIED,
    STATE_NEW,
    STATE_UNCHANGED,
    CollectionInfo,
    RawRemovedError,
    db_delete_raw,
    db_get_raw_collection,
    db_get_raw_object,
    db_get_raw_objects,
    db_list_raw_collections,
    db_list_raw_objects,
    db_load_raw_files,
    db_prune_raw,
    db_raw_digest,
    db_store_collection,
    diff_raw,
)


async def _space(conn: asyncpg.Connection) -> uuid.UUID:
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


@pytest.fixture
async def conn(app: FastAPI) -> asyncpg.Connection:
    async with app.state.pool.acquire() as connection:
        yield connection


def test_ecart_entre_deux_etats() -> None:
    diff = diff_raw({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "22", "d": "4"})
    assert diff.added == {"d": "4"}
    assert diff.modified == {"b": "22"}
    assert diff.removed == ["c"]
    assert diff.unchanged == ["a"]


async def test_premiere_collecte_tout_est_nouveau(conn: asyncpg.Connection) -> None:
    space_id = await _space(conn)
    files = {"a.schema.yaml": "title: A\n", "docs/README.md": "# R\n"}
    await db_store_collection(
        conn,
        space_id,
        "api",
        before={},
        after=files,
        info=CollectionInfo(source_head="abc", branch_slug="work/p", collected_by="a@a", added=2),
    )
    assert await db_load_raw_files(conn, space_id, "api") == files
    objects = await db_list_raw_objects(conn, space_id, "api")
    assert [o.path for o in objects] == ["a.schema.yaml", "docs/README.md"]
    assert {o.state for o in objects} == {STATE_NEW}
    assert objects[0].checksum == checksum(b"title: A\n")
    assert objects[0].source_head == "abc"
    versions = await db_get_raw_object(conn, space_id, "api", "a.schema.yaml")
    assert versions is not None
    assert versions.previous is None and versions.previous_checksum is None
    collection = await db_get_raw_collection(conn, space_id, "api")
    assert collection is not None
    assert collection.source_head == "abc"
    assert (collection.branch_slug, collection.added) == ("work/p", 2)


async def test_recollecte_garde_la_version_precedente(conn: asyncpg.Connection) -> None:
    space_id = await _space(conn)
    first = {"a.schema.yaml": "title: A\n", "b.schema.yaml": "title: B\n", "c.yaml": "c\n"}
    await db_store_collection(
        conn, space_id, "api", before={}, after=first, info=CollectionInfo(source_head="1")
    )
    second = {"a.schema.yaml": "title: A\n", "b.schema.yaml": "title: B2\n", "d.yaml": "d\n"}
    diff = await db_store_collection(
        conn, space_id, "api", before=first, after=second, info=CollectionInfo(source_head="2")
    )
    assert diff.removed == ["c.yaml"]
    assert await db_load_raw_files(conn, space_id, "api") == second
    states = {o.path: o for o in await db_list_raw_objects(conn, space_id, "api")}
    assert states["a.schema.yaml"].state == STATE_UNCHANGED
    assert states["a.schema.yaml"].source_head == "1"  # contenu produit par la 1re collecte
    assert states["b.schema.yaml"].state == STATE_MODIFIED
    assert states["b.schema.yaml"].source_head == "2"
    assert states["d.yaml"].state == STATE_NEW
    modified = await db_get_raw_object(conn, space_id, "api", "b.schema.yaml")
    assert modified is not None
    assert modified.previous == "title: B\n"
    assert modified.previous_checksum == checksum(b"title: B\n")
    unchanged = await db_get_raw_object(conn, space_id, "api", "a.schema.yaml")
    assert unchanged is not None
    assert unchanged.previous == "title: A\n"
    assert unchanged.previous_checksum == unchanged.current.checksum
    assert await db_get_raw_object(conn, space_id, "api", "c.yaml") is None

    # Une collecte de plus sans changement : plus rien n'est nouveau ni modifié.
    await db_store_collection(
        conn, space_id, "api", before=second, after=second, info=CollectionInfo(source_head="3")
    )
    states = {o.path: o for o in await db_list_raw_objects(conn, space_id, "api")}
    assert {o.state for o in states.values()} == {STATE_UNCHANGED}
    again = await db_get_raw_object(conn, space_id, "api", "b.schema.yaml")
    assert again is not None and again.previous == "title: B2\n"
    collection = await db_get_raw_collection(conn, space_id, "api")
    assert collection is not None and collection.source_head == "3"


async def test_lecture_par_prefixe_sans_contenu(conn: asyncpg.Connection) -> None:
    space_id = await _space(conn)
    files = {
        "docs/a.md": "a",
        "docs/b/c.md": "c",
        "docs_x.yaml": "x",  # « _ » n'est pas un joker
        "contracts/api.yaml": "y",
    }
    await db_store_collection(conn, space_id, "api", before={}, after=files, info=CollectionInfo())
    docs = await db_list_raw_objects(conn, space_id, "api", prefix="docs/", with_content=False)
    assert [o.path for o in docs] == ["docs/a.md", "docs/b/c.md"]
    assert all(o.content == "" for o in docs)
    assert [o.path for o in await db_list_raw_objects(conn, space_id, "api", prefix="docs_")] == [
        "docs_x.yaml"
    ]


async def test_raw_par_source_et_suppression(conn: asyncpg.Connection) -> None:
    space_id = await _space(conn)
    for slug in ("api", "db"):
        await db_store_collection(
            conn, space_id, slug, before={}, after={f"{slug}.yaml": slug}, info=CollectionInfo()
        )
    assert [c.source_slug for c in await db_list_raw_collections(conn, space_id)] == ["api", "db"]
    assert await db_load_raw_files(conn, space_id, "api") == {"api.yaml": "api"}
    await db_delete_raw(conn, space_id, "api")
    assert await db_load_raw_files(conn, space_id, "api") == {}
    assert await db_get_raw_collection(conn, space_id, "api") is None
    assert await db_load_raw_files(conn, space_id, "db") == {"db.yaml": "db"}


async def test_index_raw_faits_et_version_precedente(conn: asyncpg.Connection) -> None:
    from ossie_studio.doc_index.extract import INDEXER_VERSION
    from ossie_studio.sources.raw_facts import file_facts as compute_facts
    from ossie_studio.sources.raw_index import db_raw_index, db_refresh_raw_facts

    def file_facts(path: str, data: bytes) -> object:
        # Les faits gardés en base sont du JSON (comme dans l'index des documents).
        return json.loads(json.dumps(compute_facts(path, data)))

    space_id = await _space(conn)
    a = "$id: a.schema.yaml\ntitle: A\ntype: object\n"
    b = "$id: b.schema.yaml\ntitle: B\ntype: object\n"
    first = {"a.schema.yaml": a, "b.schema.yaml": b, "docs/README.md": "# R\n"}
    await db_store_collection(conn, space_id, "api", before={}, after=first, info=CollectionInfo())
    assert await db_refresh_raw_facts(conn, space_id, "api") == 3
    assert await db_refresh_raw_facts(conn, space_id, "api") == 0  # déjà à jour
    index = await db_raw_index(conn, space_id)
    key = "sources/api/raw/a.schema.yaml"
    assert index.files[key] == (
        checksum(a.encode()),
        file_facts(key, a.encode()),
    )
    assert index.files["sources/api/raw/docs/README.md"][1] is None  # pas de faits
    assert index.previous == {}  # tout est nouveau
    assert index.digest

    b2 = b.replace("title: B", "title: B2")
    second = {"a.schema.yaml": a, "b.schema.yaml": b2}
    await db_store_collection(
        conn, space_id, "api", before=first, after=second, info=CollectionInfo()
    )
    index2 = await db_raw_index(conn, space_id)  # recalcule les faits de b
    assert index2.digest != index.digest
    assert index2.files["sources/api/raw/b.schema.yaml"][1] == file_facts(
        "sources/api/raw/b.schema.yaml", b2.encode()
    )
    assert index2.previous == {
        "sources/api/raw/a.schema.yaml": (checksum(a.encode()), None),
        "sources/api/raw/b.schema.yaml": (checksum(b.encode()), None),
    }
    assert set(index2.files) == {"sources/api/raw/a.schema.yaml", "sources/api/raw/b.schema.yaml"}

    # Une extraction plus récente (nouvelle livraison) rend les faits périmés.
    await conn.execute("UPDATE raw_objects SET facts_version = $1", INDEXER_VERSION - 1)
    assert await db_refresh_raw_facts(conn, space_id) == 2
    only = await db_raw_index(conn, space_id, sources=["autre"])
    assert only.files == {}


# --- Bug 4bda1580 : un fichier dont les faits ne se calculent pas ne bloque plus l'espace ---

_OK = "$id: ok.schema.yaml\ntitle: Ok\ntype: object\n"
_CASSE = "$id: casse.schema.yaml\ntitle: Casse\ntype: object\n"


class _FakeRawConn:
    """Ce que `db_refresh_raw_facts` demande à la base : les lignes à recalculer, puis
    les mises à jour (gardées pour être relues par le test)."""

    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows
        self.updates: list[tuple[Any, ...]] = []

    async def fetch(self, *_args: object) -> list[dict[str, str]]:
        return self.rows

    async def executemany(self, _query: str, args: list[tuple[Any, ...]]) -> None:
        self.updates.extend(args)


def _row(path: str, content: str, crc: str) -> dict[str, str]:
    return {"source_slug": "api", "path": path, "content": content, "checksum": crc}


def _failing_facts(monkeypatch: pytest.MonkeyPatch, failing: str) -> object:
    """`file_facts` qui lève sur `failing` (tout défaut, présent ou futur, du calcul)."""
    from ossie_studio.sources import raw_facts

    real = raw_facts.file_facts

    def file_facts(path: str, data: bytes) -> object:
        if path.endswith(failing):
            raise TypeError("'bool' object is not iterable")
        return real(path, data)

    monkeypatch.setattr(raw_facts, "file_facts", file_facts)
    return real


async def test_refresh_raw_facts_fichier_qui_leve_recoit_des_faits_d_erreur(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ossie_studio.doc_index.extract import INDEXER_VERSION
    from ossie_studio.sources.raw_index import db_refresh_raw_facts

    real = _failing_facts(monkeypatch, "casse.schema.yaml")
    rows = [_row("ok.schema.yaml", _OK, "c1"), _row("casse.schema.yaml", _CASSE, "c2")]
    conn = _FakeRawConn(rows)
    assert await db_refresh_raw_facts(conn, uuid.uuid4()) == 2  # type: ignore[arg-type]
    by_path = {u[2]: u for u in conn.updates}
    assert by_path["ok.schema.yaml"][3] == real("sources/api/raw/ok.schema.yaml", _OK.encode())  # type: ignore[operator]
    facts = by_path["casse.schema.yaml"][3]
    # Même forme qu'un schéma illisible (badge « erreur ») : pas de format nouveau.
    assert facts["raw_schema"]["summary"]["error"] is True
    assert facts["raw_schema"]["summary"]["blob"]
    assert facts["raw_schema"]["doc"] is None
    assert facts["facts_error"] == "TypeError: 'bool' object is not iterable"
    # Version courante (plus recalculé à chaque lecture), garde sur l'empreinte conservée.
    assert {u[4] for u in conn.updates} == {INDEXER_VERSION}
    assert by_path["casse.schema.yaml"][5] == "c2"


async def test_refresh_raw_facts_fichier_hors_schema_qui_leve_garde_la_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ossie_studio.sources.raw_index import db_refresh_raw_facts

    _failing_facts(monkeypatch, "manifest-openapi.yaml")
    conn = _FakeRawConn([_row("manifest-openapi.yaml", "version: 2\n", "c")])
    assert await db_refresh_raw_facts(conn, uuid.uuid4()) == 1  # type: ignore[arg-type]
    assert conn.updates[0][3] == {"facts_error": "TypeError: 'bool' object is not iterable"}


async def test_refresh_raw_facts_schema_required_true_ne_leve_plus() -> None:
    """Le contrat du ticket : `required: true` à la racine d'un schéma déjà en base."""
    from ossie_studio.sources.raw_index import db_refresh_raw_facts

    bad = _CASSE + "required: true\nproperties:\n  id: {type: string}\n"
    conn = _FakeRawConn([_row("casse.schema.yaml", bad, "c")])
    assert await db_refresh_raw_facts(conn, uuid.uuid4()) == 1  # type: ignore[arg-type]
    summary = conn.updates[0][3]["raw_schema"]["summary"]
    assert (summary["error"], summary["fields"]) == (False, 1)


async def test_raw_empoisonne_en_base_recoit_des_faits_d_erreur_une_fois(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : une ligne déjà en base dont le calcul lève ne bloque plus les lectures,
    reçoit des faits d'erreur à la version courante et n'est plus recalculée."""
    from ossie_studio.sources.raw_index import db_raw_index, db_refresh_raw_facts

    space_id = await _space(conn)
    after = {"ok.schema.yaml": _OK, "casse.schema.yaml": _CASSE}
    await db_store_collection(conn, space_id, "api", before={}, after=after, info=CollectionInfo())
    _failing_facts(monkeypatch, "casse.schema.yaml")
    index = await db_raw_index(conn, space_id)
    assert index.files["sources/api/raw/casse.schema.yaml"][1]["raw_schema"]["summary"]["error"]
    assert not index.files["sources/api/raw/ok.schema.yaml"][1]["raw_schema"]["summary"]["error"]
    assert await db_refresh_raw_facts(conn, space_id) == 0


async def test_lecture_groupee_des_versions(conn: asyncpg.Connection) -> None:
    """Ticket 8e38a05e : retenir ou rafraîchir plusieurs objets lit leurs versions en une
    requête ; un chemin absent n'y est pas."""
    space_id = await _space(conn)
    first = {"a.schema.yaml": "title: A\n", "b.schema.yaml": "title: B\n"}
    await db_store_collection(
        conn, space_id, "api", before={}, after=first, info=CollectionInfo(source_head="1")
    )
    second = {"a.schema.yaml": "title: A2\n", "b.schema.yaml": "title: B\n"}
    await db_store_collection(
        conn, space_id, "api", before=first, after=second, info=CollectionInfo(source_head="2")
    )
    found = await db_get_raw_objects(
        conn, space_id, "api", ["a.schema.yaml", "b.schema.yaml", "absent.schema.yaml"]
    )
    assert sorted(found) == ["a.schema.yaml", "b.schema.yaml"]
    assert found["a.schema.yaml"].current.content == "title: A2\n"
    assert found["a.schema.yaml"].previous == "title: A\n"
    assert found["b.schema.yaml"] == await db_get_raw_object(conn, space_id, "api", "b.schema.yaml")
    assert await db_get_raw_objects(conn, space_id, "api", []) == {}


async def test_retrait_hors_collecte(conn: asyncpg.Connection) -> None:
    """Ticket 8e38a05e : une exclusion retire des objets et réécrit des index hors
    collecte. Un index inchangé passe « modifié » (sa version de la collecte d'avant est
    gardée), un nouveau reste nouveau, un contenu identique n'est pas touché."""
    space_id = await _space(conn)
    first = {"m.yaml": "m1\n", "x.schema.yaml": "title: X\n", "i.yaml": "i1\n"}
    await db_store_collection(
        conn, space_id, "api", before={}, after=first, info=CollectionInfo(source_head="1")
    )
    second = {**first, "n.yaml": "n1\n"}
    await db_store_collection(
        conn, space_id, "api", before=first, after=second, info=CollectionInfo(source_head="2")
    )
    await db_prune_raw(
        conn,
        space_id,
        "api",
        rewritten={"m.yaml": "m2\n", "n.yaml": "n2\n", "i.yaml": "i1\n"},
        removed=["x.schema.yaml"],
    )
    assert await db_load_raw_files(conn, space_id, "api") == {
        "m.yaml": "m2\n",
        "n.yaml": "n2\n",
        "i.yaml": "i1\n",
    }
    found = await db_get_raw_objects(conn, space_id, "api", ["m.yaml", "n.yaml", "i.yaml"])
    assert found["m.yaml"].current.state == STATE_MODIFIED
    assert found["m.yaml"].previous == "m1\n"
    assert found["m.yaml"].current.checksum == checksum(b"m2\n")
    assert found["n.yaml"].current.state == STATE_NEW and found["n.yaml"].previous is None
    assert found["i.yaml"].current.state == STATE_UNCHANGED
    collection = await db_get_raw_collection(conn, space_id, "api")
    assert collection is not None and collection.source_head == "2"


async def test_l_empreinte_suit_le_retrait_hors_collecte(conn: asyncpg.Connection) -> None:
    """Migration 0073 : une exclusion change le raw sans collecte ; l'empreinte qui sert
    de clé aux caches (Explorateur, contrats) doit bouger, sinon ils montrent encore les
    objets exclus."""
    space_id = await _space(conn)
    files = {"a.schema.yaml": "title: A\n", "b.schema.yaml": "title: B\n"}
    await db_store_collection(conn, space_id, "api", before={}, after=files, info=CollectionInfo())
    before = await db_raw_digest(conn, space_id)
    await db_prune_raw(conn, space_id, "api", rewritten={}, removed=["b.schema.yaml"])
    after = await db_raw_digest(conn, space_id)
    assert after and after != before
    # Rien à retirer ni à réécrire : l'empreinte ne bouge pas.
    await db_prune_raw(conn, space_id, "api", rewritten={}, removed=[])
    assert await db_raw_digest(conn, space_id) == after


# --- Bug 4e64ba7b : le raw de la source change pendant qu'une collecte tourne ---------------
#
# Une collecte lit l'état raw à son départ, travaille plusieurs minutes, puis l'inscrit.
# Entre-temps une autre requête peut retirer ce raw (source supprimée dans un autre
# brouillon, exclusion enregistrée). Ces tests rejouent cet ordre d'écritures en base.

_RAW_V1 = {"manifest-x.yaml": "v1\n", "a.schema.yaml": "title: A\n", "b.schema.yaml": "title: B\n"}
_RAW_V2 = {**_RAW_V1, "manifest-x.yaml": "v2\n", "a.schema.yaml": "title: A2\n"}


async def test_raw_retire_pendant_une_collecte_l_etat_inscrit_est_complet(
    conn: asyncpg.Connection,
) -> None:
    """Critère 1 : `b` n'a pas changé entre les deux collectes, mais il a été retiré de
    la base entre la lecture du départ et l'inscription — il doit y être à la fin. Sans
    `require_existing` (collecteur sans collecte lue au départ) ; la collecte qui en avait
    lu une abandonne, test suivant (décision de Gael)."""
    space_id = await _space(conn)
    await db_store_collection(
        conn, space_id, "api", before={}, after=_RAW_V1, info=CollectionInfo(source_head="1")
    )
    before = await db_load_raw_files(conn, space_id, "api")  # départ de la 2e collecte
    await db_delete_raw(conn, space_id, "api")  # suppression depuis un autre brouillon
    await db_store_collection(
        conn, space_id, "api", before=before, after=_RAW_V2, info=CollectionInfo(source_head="2")
    )
    assert await db_load_raw_files(conn, space_id, "api") == _RAW_V2
    # Les états restent ceux de l'écart entre le départ de la collecte et son résultat.
    found = await db_get_raw_objects(conn, space_id, "api", list(_RAW_V2))
    assert {path: v.current.state for path, v in found.items()} == {
        "manifest-x.yaml": STATE_MODIFIED,
        "a.schema.yaml": STATE_MODIFIED,
        "b.schema.yaml": STATE_UNCHANGED,
    }
    assert found["a.schema.yaml"].previous == "title: A\n"
    assert found["b.schema.yaml"].previous == "title: B\n"
    collection = await db_get_raw_collection(conn, space_id, "api")
    assert collection is not None and collection.source_head == "2"


async def test_raw_retire_pendant_une_collecte_qui_l_avait_lu_rien_n_est_inscrit(
    conn: asyncpg.Connection,
) -> None:
    """Décision de Gael (ticket 4e64ba7b) : la collecte a lu une collecte précédente ; le
    raw a quitté la base depuis (source supprimée dans un brouillon). L'inscription lève
    `RawRemovedError` et n'écrit rien : ni objets, ni ligne de collecte, ni index."""
    space_id = await _space(conn)
    await db_store_collection(
        conn, space_id, "api", before={}, after=_RAW_V1, info=CollectionInfo(source_head="1")
    )
    before = await db_load_raw_files(conn, space_id, "api")
    await db_delete_raw(conn, space_id, "api")
    with pytest.raises(RawRemovedError):
        await db_store_collection(
            conn,
            space_id,
            "api",
            before=before,
            after=_RAW_V2,
            info=CollectionInfo(source_head="2"),
            require_existing=True,
        )
    assert await db_load_raw_files(conn, space_id, "api") == {}
    assert await db_get_raw_collection(conn, space_id, "api") is None


async def test_collecte_qui_avait_lu_un_raw_toujours_present_s_inscrit(
    conn: asyncpg.Connection,
) -> None:
    """Même règle, cas nominal : la collecte lue au départ est toujours là."""
    space_id = await _space(conn)
    await db_store_collection(
        conn, space_id, "api", before={}, after=_RAW_V1, info=CollectionInfo(source_head="1")
    )
    before = await db_load_raw_files(conn, space_id, "api")
    await db_store_collection(
        conn,
        space_id,
        "api",
        before=before,
        after=_RAW_V2,
        info=CollectionInfo(source_head="2"),
        require_existing=True,
    )
    assert await db_load_raw_files(conn, space_id, "api") == _RAW_V2
    collection = await db_get_raw_collection(conn, space_id, "api")
    assert collection is not None and collection.source_head == "2"


async def test_retrait_du_raw_emporte_l_index_de_travail_de_la_source(
    conn: asyncpg.Connection,
) -> None:
    """Décision de Gael (ticket e59f8a26) : l'index de travail, par espace, décrit le raw
    et part avec lui ; celui d'une autre source reste."""
    space_id = await _space(conn)
    for slug in ("api", "crm"):
        await db_store_collection(
            conn, space_id, slug, before={}, after=_RAW_V1, info=CollectionInfo()
        )
        await conn.execute(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, statut) "
            "VALUES ($1, $2, 'a.cs', 'c', 'traite')",
            space_id,
            slug,
        )
    await db_delete_raw(conn, space_id, "api")
    rows = await conn.fetch("SELECT source_slug FROM scan_files WHERE space_id = $1", space_id)
    assert [r["source_slug"] for r in rows] == ["crm"]


async def test_connexion_et_parametres_inscrits_avec_la_collecte(
    conn: asyncpg.Connection,
) -> None:
    """Décision de Gael (ticket e59f8a26, migration 0097) : la collecte inscrit la
    connexion et les paramètres de la source, rendus tels quels (JSON) ; une collecte qui
    n'en donne pas laisse les paramètres inconnus (None)."""
    space_id = await _space(conn)
    params = {"repository": "o/api", "branch": "main", "exclusions": ["docs", "tests"]}
    info = CollectionInfo(source_connection="github", source_parameters=params)
    await db_store_collection(conn, space_id, "api", before={}, after=_RAW_V1, info=info)
    found = await db_get_raw_collection(conn, space_id, "api")
    assert found is not None
    assert (found.source_connection, found.source_parameters) == ("github", params)
    await db_store_collection(
        conn, space_id, "api", before=_RAW_V1, after=_RAW_V1, info=CollectionInfo()
    )
    found = await db_get_raw_collection(conn, space_id, "api")
    assert found is not None and found.source_parameters is None


@pytest.mark.parametrize(
    "after",
    [_RAW_V2, {**_RAW_V1, "a.schema.yaml": "title: A2\n"}],
    ids=["index-modifie-par-la-collecte", "index-inchange-pour-la-collecte"],
)
async def test_raw_elague_pendant_une_collecte_l_etat_inscrit_est_complet(
    conn: asyncpg.Connection, after: dict[str, str]
) -> None:
    """Critère 2 : une exclusion enregistrée pendant la collecte retire `b` et réécrit
    l'index. La collecte, partie avec les anciennes exclusions, inscrit ce qu'elle a
    calculé — l'objet et l'index qui le cite, jamais l'un sans l'autre."""
    space_id = await _space(conn)
    await db_store_collection(
        conn, space_id, "api", before={}, after=_RAW_V1, info=CollectionInfo(source_head="1")
    )
    before = await db_load_raw_files(conn, space_id, "api")
    await db_prune_raw(
        conn,
        space_id,
        "api",
        rewritten={"manifest-x.yaml": "v1 sans b\n"},
        removed=["b.schema.yaml"],
    )
    await db_store_collection(
        conn, space_id, "api", before=before, after=after, info=CollectionInfo(source_head="2")
    )
    assert await db_load_raw_files(conn, space_id, "api") == after
    found = await db_get_raw_objects(conn, space_id, "api", ["b.schema.yaml", "manifest-x.yaml"])
    assert found["b.schema.yaml"].current.state == STATE_UNCHANGED
    index_changed = after["manifest-x.yaml"] != _RAW_V1["manifest-x.yaml"]
    assert found["manifest-x.yaml"].current.state == (
        STATE_MODIFIED if index_changed else STATE_UNCHANGED
    )
    assert found["manifest-x.yaml"].previous == "v1\n"


async def test_objet_inscrit_par_ailleurs_pendant_une_collecte_ne_reste_pas(
    conn: asyncpg.Connection,
) -> None:
    """L'état après une collecte est celui qu'elle a calculé : un fichier arrivé en base
    entre son départ et son inscription, qu'elle ne connaît pas, n'y reste pas."""
    space_id = await _space(conn)
    await db_store_collection(
        conn, space_id, "api", before={}, after=_RAW_V1, info=CollectionInfo(source_head="1")
    )
    before = await db_load_raw_files(conn, space_id, "api")
    elsewhere = {**_RAW_V1, "c.schema.yaml": "title: C\n"}
    await db_store_collection(
        conn, space_id, "api", before=before, after=elsewhere, info=CollectionInfo(source_head="x")
    )
    await db_store_collection(
        conn, space_id, "api", before=before, after=_RAW_V2, info=CollectionInfo(source_head="2")
    )
    assert await db_load_raw_files(conn, space_id, "api") == _RAW_V2


async def test_libelle_et_type_de_la_source_inscrits_avec_la_collecte(
    conn: asyncpg.Connection,
) -> None:
    """Ticket 490a4b3c (migration 0094) : la collecte inscrit le libellé et le type de la
    source, que l'Explorateur montre à qui ne voit pas son manifeste ; la collecte
    suivante les remplace ; une collecte qui n'en donne pas les laisse vides."""
    space_id = await _space(conn)
    info = CollectionInfo(source_head="1", source_label="ERP", source_type="git")
    await db_store_collection(conn, space_id, "erp", before={}, after=_RAW_V1, info=info)
    found = await db_get_raw_collection(conn, space_id, "erp")
    assert found is not None and (found.source_label, found.source_type) == ("ERP", "git")
    renamed = CollectionInfo(source_head="2", source_label="ERP Ventes", source_type="git")
    await db_store_collection(conn, space_id, "erp", before=_RAW_V1, after=_RAW_V1, info=renamed)
    (listed,) = await db_list_raw_collections(conn, space_id)
    assert listed.source_label == "ERP Ventes"
    await db_store_collection(
        conn, space_id, "erp", before=_RAW_V1, after=_RAW_V1, info=CollectionInfo()
    )
    found = await db_get_raw_collection(conn, space_id, "erp")
    assert found is not None and (found.source_label, found.source_type) == ("", "")


def test_fusion_d_une_vue_avec_le_raw_de_la_base() -> None:
    from ossie_studio.sources.raw_index import RawIndex, with_raw

    view = {
        "sources/api/manifest.yaml": ("m", {"manifest": {}}),
        "sources/api/assets/a.schema.yaml": ("x", None),
        "sources/api/raw/a.schema.yaml": ("ancien", None),  # raw resté dans le dépôt
        "sources/api/raw/module-app.view.yaml": ("ancien", None),  # vue d'avant la bascule
        "sources/api/views/module-app.view.yaml": ("ancres", {"module_view": [["b", "top:1"]]}),
        "governance/tags.yaml": ("g", None),
    }
    raw = RawIndex(
        digest="d",
        files={
            "sources/api/raw/a.schema.yaml": ("base", {"raw_schema": {}}),
            "sources/api/raw/b.schema.yaml": ("b", None),
        },
        previous={},
    )
    merged = with_raw(view, raw)
    assert merged["sources/api/raw/a.schema.yaml"] == ("base", {"raw_schema": {}})
    assert merged["sources/api/raw/b.schema.yaml"] == ("b", None)
    # Plus de cas particulier pour les `.view.yaml` (ticket 1e5b3664) : sous raw/, la
    # vue n'apporte rien ; les ancres choisies vivent sous views/, gardées telles quelles.
    assert "sources/api/raw/module-app.view.yaml" not in merged
    assert merged["sources/api/views/module-app.view.yaml"][0] == "ancres"
    assert merged["sources/api/manifest.yaml"][0] == "m"
    assert merged["governance/tags.yaml"][0] == "g"
    assert merged["sources/api/assets/a.schema.yaml"][0] == "x"
