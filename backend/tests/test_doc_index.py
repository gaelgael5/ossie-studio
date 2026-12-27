"""Index des documents (enabler 15863091, epic « Index des documents et validation
avant publication ») : empreinte par contenu, vues par branche et par brouillon,
contenu indexé par type de document, mise à jour à l'enregistrement, comparaison
entre disque et index, reconstruction depuis Git."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio import app as app_module
from ossie_studio.doc_index import service as doc_index_service
from ossie_studio.doc_index import store
from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.store import ViewKey, db_clear_space, db_purge_unused_contents
from ossie_studio.drafts.workdir import DraftWorkdir
from tests.conftest import create_plain_user
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space

BRANCH = "work/principale"
APP = "cartographie/objets/application/app-01.yaml"
DOC = "cartographie/objets/document/doc-01.yaml"
REL = "cartographie/objets/acces/rel-01.yaml"
TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "document": ("Document", "BusinessObject"),
    "acces": ("Accès", "Access"),
}


# --- Ce que l'index retient d'un fichier --------------------------------------------------


def test_objet_et_relation() -> None:
    obj = index_file(APP, b"cle: APP-01\ntype: application\nnom: Caisse\n")
    [doc] = obj.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "carto_objet",
        {"type": "application", "key": "APP-01"},
        "Caisse",
    )
    assert obj.keys == [f"path:{APP}", "carto_objet:application/APP-01", "carto_objet:*/APP-01"]
    assert obj.refs == ["carto_type:application"]
    rel = index_file(
        REL, b"cle: REL-01\ntype: acces\nsource: application/APP-01\ncible: DOC-01\nnom: Lit\n"
    )
    assert rel.refs == [
        "carto_type:acces",
        "carto_objet:application/APP-01",
        "carto_objet:*/DOC-01",
    ]
    # Ce que le service de la cartographie en lit (ticket 06171fd3).
    assert rel.documents[0].fields == {
        "nom": "Lit",
        "source": "application/APP-01",
        "cible": "DOC-01",
        "readable": True,
        "object": {
            "key": "REL-01",
            "type": "acces",
            "name": "Lit",
            "source": "application/APP-01",
            "cible": "DOC-01",
            "excerpt": "",
            "properties": [],
            "tags": [],
            # Texte intégral (version 37) : rien à chercher, ni documentation ni propriété.
            "texts": {},
        },
    }


def test_types_modeles_referentiels_domaines() -> None:
    ctype = index_file(
        "cartographie/types/application.schema.yaml",
        b"title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        b"x-relations:\n  ajoutees:\n    flux: [document]\n",
    )
    assert ctype.documents[0].name == "Application"
    assert ctype.refs == ["carto_type:document"]
    extend = index_file(
        "cartographie/types/application.extend.yaml",
        b"referentiels:\n- referentiel: pays\n  proprietes:\n    pays: code\n",
    )
    assert (extend.documents, extend.refs) == ([], ["carto_type:application", "referentiel:pays"])
    model = index_file(
        "cartographie/modeles/vente.modele.yaml",
        f"id: vente\nnom: Vente\ndocuments: [{APP}]\n"
        f"regles: cartographie/regles/vente.rules.yaml\n".encode(),
    )
    assert model.refs == [f"path:{APP}", "path:cartographie/regles/vente.rules.yaml"]
    ref = index_file(
        "referentiels/pays/modele.schema.yaml",
        b"title: Pays\ntype: object\nx-key: [code]\nx-tags: [entreprise]\n",
    )
    assert ref.documents[0].fields == {"tags": ["entreprise"]}
    assert "referentiel:pays" in ref.keys
    assert index_file("referentiels/pays/valeurs.json", b"[]").keys[1] == "referentiel:pays"
    # Un domaine (ticket 8962ed8d) : `<domaine>.domain.yaml` porte le domaine, ses
    # relations, ses références et ses métriques, qui citent leurs datasets ; chaque
    # dataset est dans son fichier et cite son domaine.
    head = index_file(
        "domaines/ventes.domain.yaml",
        b"version: 1\nlabel: Ventes\nrelationships:\n- name: commande_client\n"
        b"  from: Commandes\n  to: Clients\nreferences:\n- name: panier_client\n"
        b"  from: Paniers\n  to: Clients\nmetrics:\n- name: nb\nmetric_extensions:\n"
        b"  nb:\n    datasets: [Commandes]\n",
    )
    assert [(d.document_type, d.name) for d in head.documents] == [
        ("domaine", "Ventes"),
        ("relation_dataset", "commande_client"),
        ("reference_dataset", "panier_client"),
        ("metrique_dataset", "nb"),
    ]
    assert head.keys == [
        "path:domaines/ventes.domain.yaml",
        "domaine:ventes",
        "relation_dataset:ventes/commande_client",
        "reference_dataset:ventes/panier_client",
        "metrique_dataset:ventes/nb",
    ]
    assert head.refs == [
        "dataset:ventes/Commandes",
        "dataset:ventes/Clients",
        "dataset:ventes/Paniers",
    ]
    for name, title in (("clients.dataset", "Clients"), ("paniers.vdataset", "Paniers")):
        dataset = index_file(
            f"domaines/ventes.{name}.yaml",
            f"version: 0.1.1\nsemantic_model:\n- name: ventes\n  datasets:\n"
            f"  - name: {title}\n".encode(),
        )
        assert [(d.document_type, d.identity) for d in dataset.documents] == [
            ("dataset", {"domain": "ventes", "name": title})
        ]
        assert f"dataset:ventes/{title}" in dataset.keys and dataset.refs == ["domaine:ventes"]
    # Ni domaine ni dataset : l'extension d'un dataset, la mise en page d'un diagramme
    # (`.class.yaml`, ticket 05744921) et les fichiers d'avant le ticket 8962ed8d.
    for other in (
        "domaines/ventes.clients.extend.yaml",
        "domaines/ventes.class.yaml",
        "domaines/ventes.clients.class.yaml",
        "domaines/ventes.ossie.yaml",
        "domaines/ventes.virtuel.ossie.yaml",
        "domaines/ventes.extend.yaml",
    ):
        found = index_file(
            other, b"version: 0.1.1\nsemantic_model:\n- name: ventes\n  datasets:\n  - name: c\n"
        )
        assert (found.documents, found.keys, found.refs) == ([], [f"path:{other}"], []), other
    assert index_file("domaines/ventes.class.yaml", b"version: 1\n").facts is None
    assert index_file("domaines/ventes.ossie.yaml", b"version: 1\n").facts is None


def test_le_secret_cite_par_une_ancienne_declaration_d_import_n_est_plus_indexe() -> None:
    """Ticket b8e6820c : un import par API cite une connexion d'API de l'espace (ticket
    06e4a2f2), plus un secret ; l'index ne garde plus le secret cité par une ancienne
    déclaration (note 37 de l'indexeur), d'un référentiel comme d'un type de la
    cartographie."""
    declaration = b"format: rest\nlabel: Pays\nsecret: jeton-pays\n"
    for path, data in (
        ("referentiels/pays/imports/api.yaml", declaration),
        ("cartographie/imports/application/api.yaml", declaration),
        ("cartographie/imports/application/gql.yaml", b"format: graphql\nsecret: jeton-pays\n"),
    ):
        assert "import_secret" not in (index_file(path, data).facts or {}), path


def test_fichier_inconnu_ou_illisible() -> None:
    assert index_file("README.md", b"# x").keys == ["path:README.md"]
    broken = index_file(APP, b"cle: [ouvert\n")
    assert broken.documents[0].identity == {"type": "application", "key": "APP-01"}
    assert index_file("cartographie/types/x.schema.yaml", b"\xff\xfe").documents[0].name == "x"


def test_manifeste_aux_cles_non_textuelles_indexe() -> None:
    """Ticket 68c4c00a : deux clés inconnues de types différents (`1`, `null`) faisaient
    lever TypeError au tri des clés ; le fichier est indexé, sans faire échouer la vue."""
    path = "sources/src/manifest.yaml"
    indexed = index_file(path, b"1: a\ntrue: b\nnull: c\n2024-01-01: d\n")
    assert f"path:{path}" in indexed.keys


# --- L'index d'un espace --------------------------------------------------------------------


def _object(key: str, ctype: str, name: str, **ends: str) -> str:
    lines = [f"cle: {key}", f"type: {ctype}"]
    lines += [f"{k}: {v}" for k, v in ends.items()]
    return "\n".join([*lines, f"nom: {name}"]) + "\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": f"title: {t}\nx-archimate: {a}\ntype: object\n"
        for slug, (t, a) in TYPES.items()
    }
    files[APP] = _object("APP-01", "application", "Caisse")
    files[DOC] = _object("DOC-01", "document", "Ticket")
    files[REL] = _object(
        "REL-01", "acces", "Lit", source="application/APP-01", cible="document/DOC-01"
    )
    forge_edit(api_space, files)
    return api_space


async def _compare(workdir: DraftWorkdir, space: ApiSpace) -> Any:
    return await workdir.compare_index(uuid.UUID(space.space_id), BRANCH, space.url, "x", None)


async def _write(workdir: DraftWorkdir, space: ApiSpace, edits: dict[str, str | None]) -> None:
    def write(root: Path) -> None:
        for rel, text in edits.items():
            target = root / rel
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), BRANCH, space.url, "x", None, "a", "a", "écrit", write
    )


async def _files(app: FastAPI, key: ViewKey) -> dict[str, tuple[str, str, int]]:
    """chemin → (empreinte, état, contenu) des fichiers d'une vue."""
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT f.path, c.blob, f.status, c.id
            FROM doc_index_file f
            JOIN doc_index_view v ON v.id = f.view_id
            JOIN doc_index_content c ON c.id = f.content_id
            WHERE v.space_id = $1 AND v.branch_id = $2 AND v.user_id IS NOT DISTINCT FROM $3
            """,
            key.space_id,
            key.branch_id,
            key.user_id,
        )
    return {r["path"]: (r["blob"], r["status"], r["id"]) for r in rows}


async def _validate_all(app: FastAPI) -> None:
    """Simule une passe de validation (ticket de la file) : tout est valide."""
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE doc_index_file SET status = 'valide'")


def _keys(app: FastAPI, space: ApiSpace, workdir: DraftWorkdir) -> tuple[ViewKey, ViewKey]:
    draft = ViewKey(uuid.UUID(space.space_id), uuid.UUID(space.branch_id), workdir.user_id)
    return draft.published, draft


async def test_comparer_puis_enregistrer_un_objet(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : l'objet enregistré prend sa nouvelle empreinte dans la vue du brouillon
    et passe `a_valider`, comme la relation qui le cite ; le reste et la vue publiée
    ne bougent pas."""
    workdir = await admin_workdir(app, space)
    published_cmp, _draft_cmp = await _compare(workdir, space)
    assert {APP, DOC, REL} <= set(published_cmp.added)
    published, draft = _keys(app, space, workdir)
    assert (await _files(app, draft)).keys() == (await _files(app, published)).keys()
    await _validate_all(app)
    before = await _files(app, draft)
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse centrale")})
    after = await _files(app, draft)
    assert after[APP][0] != before[APP][0] and after[APP][1] == "a_valider"
    assert after[REL][1] == "a_valider"  # elle cite l'objet
    assert after[DOC][1] == "valide"
    assert {p: s for p, (_b, s, _c) in (await _files(app, published)).items()} == {
        p: "valide" for p in after
    }


async def test_meme_contenu_une_seule_entree(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : deux brouillons qui ont le même contenu pour un fichier partagent
    une seule entrée de contenu (et la vue publiée aussi, pour un fichier inchangé)."""
    admin = await admin_workdir(app, space)
    await create_plain_user(app, "lea@example.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        lea_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
    lea = DraftWorkdir(
        app.state.workdir_manager, app.state.draft_views, app.state.pool, lea_id, admin.branch_id
    )
    await _compare(admin, space)
    await _compare(lea, space)
    same = _object("APP-01", "application", "Caisse renommée")
    await _write(admin, space, {APP: same})
    await _write(lea, space, {APP: same})
    _published, admin_view = _keys(app, space, admin)
    _published, lea_view = _keys(app, space, lea)
    admin_files, lea_files = await _files(app, admin_view), await _files(app, lea_view)
    assert admin_files[APP][2] == lea_files[APP][2]
    assert admin_files[DOC][2] == lea_files[DOC][2]
    async with app.state.pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT count(*) FROM doc_index_content WHERE path = $1 AND blob = $2",
            APP,
            admin_files[APP][0],
        )
    assert count == 1


async def test_modification_hors_application(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : un fichier modifié hors de l'application est détecté et passe
    `a_valider` ; un fichier supprimé est retiré de la vue, et ceux qui le citaient
    passent `a_valider`."""
    workdir = await admin_workdir(app, space)
    await _compare(workdir, space)
    await _validate_all(app)
    forge_edit(space, {DOC: _object("DOC-01", "document", "Ticket de caisse"), APP: None})
    published_cmp, _draft = await _compare(workdir, space)
    assert (published_cmp.changed, published_cmp.removed) == ([DOC], [APP])
    published, draft = _keys(app, space, workdir)
    for key in (published, draft):
        files = await _files(app, key)
        assert APP not in files
        assert files[DOC][1] == "a_valider"
        assert files[REL][1] == "a_valider"  # elle citait les deux


async def test_vider_puis_reconstruire(app: FastAPI, space: ApiSpace) -> None:
    """Critères 4 et 5 : vider l'index puis le reconstruire depuis Git donne le même
    contenu indexé ; rien n'y est stocké qui ne se déduise de Git (la validation, pas
    encore faite, est vide)."""
    workdir = await admin_workdir(app, space)
    await _write(
        workdir,
        space,
        {"cartographie/objets/application/app-02.yaml": _object("APP-02", "application", "Stock")},
    )
    await _compare(workdir, space)

    async def snapshot() -> Any:
        async with app.state.pool.acquire() as conn:
            contents = await conn.fetch(
                "SELECT path, blob, documents::text AS d, keys, refs, problems, rules_version "
                "FROM doc_index_content ORDER BY path, blob"
            )
            views = await conn.fetch(
                "SELECT v.user_id, f.path, c.blob FROM doc_index_file f "
                "JOIN doc_index_view v ON v.id = f.view_id "
                "JOIN doc_index_content c ON c.id = f.content_id ORDER BY 1, 2"
            )
        return [tuple(r) for r in contents], [tuple(r) for r in views]

    first = await snapshot()
    assert all(r[5] is None and r[6] is None for r in first[0])
    assert any(r[1] == "cartographie/objets/application/app-02.yaml" for r in first[1])
    async with app.state.pool.acquire() as conn:
        await db_clear_space(conn, uuid.UUID(space.space_id))
    await _compare(workdir, space)
    assert await snapshot() == first


async def test_brouillon_avant_toute_comparaison(app: FastAPI, space: ApiSpace) -> None:
    """Un enregistrement avant toute comparaison ne fait pas échouer l'écriture : la
    vue du brouillon garde ses fichiers à valider et attend sa comparaison."""
    workdir = await admin_workdir(app, space)
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse 2")})
    _published, draft = _keys(app, space, workdir)
    files = await _files(app, draft)
    assert set(files) == {APP} and files[APP][1] == "a_valider"
    async with app.state.pool.acquire() as conn:
        compared = await conn.fetchval(
            "SELECT compared_at FROM doc_index_view WHERE user_id = $1", workdir.user_id
        )
    assert compared is None
    await _compare(workdir, space)
    assert {APP, DOC, REL} <= set(await _files(app, draft))


# --- Purge des contenus qu'aucune vue ne contient plus (ticket c2c0cc82) -------------------


async def _contents(app: FastAPI, path: str) -> dict[str, tuple[Any, ...]]:
    """empreinte → (documents, clés, citations) des contenus indexés d'un chemin."""
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT blob, documents::text AS d, keys, refs FROM doc_index_content WHERE path = $1",
            path,
        )
    return {r["blob"]: (r["d"], list(r["keys"]), list(r["refs"])) for r in rows}


async def _purge(app: FastAPI) -> int:
    async with app.state.pool.acquire() as conn:
        return await db_purge_unused_contents(conn)


async def test_purge_retire_seulement_les_contenus_sans_vue(app: FastAPI, space: ApiSpace) -> None:
    """Critères 1 et 4 : une version intermédiaire du brouillon est retirée, celles que
    montrent la vue publiée et le brouillon restent ; revue plus tard, elle est
    simplement réindexée, à l'identique."""
    workdir = await admin_workdir(app, space)
    await _compare(workdir, space)
    published, draft = _keys(app, space, workdir)
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v2")})
    middle = (await _files(app, draft))[APP][0]
    indexed = (await _contents(app, APP))[middle]
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v3")})
    kept = {(await _files(app, published))[APP][0], (await _files(app, draft))[APP][0]}
    assert set(await _contents(app, APP)) == kept | {middle}
    # Par le ménage périodique du serveur (critère 2) : le défaut était l'absence d'appel.
    await app_module._purge_once(app)
    assert set(await _contents(app, APP)) == kept
    async with app.state.pool.acquire() as conn:
        orphans = await conn.fetchval(
            "SELECT count(*) FROM doc_index_content c WHERE NOT EXISTS "
            "(SELECT 1 FROM doc_index_file f WHERE f.content_id = c.id)"
        )
    assert orphans == 0
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v2")})
    files = await _files(app, draft)
    assert files[APP][0] == middle and files[APP][1] == "a_valider"
    assert (await _contents(app, APP))[middle] == indexed


async def test_purge_entre_indexation_et_rattachement_l_ecriture_reussit(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : une purge tombe entre le moment où l'enregistrement retrouve un
    contenu déjà indexé (et rattaché à aucune vue) et celui où il le rattache au
    brouillon. Elle ne le retire pas : le rattachement réussit, la vue montre bien la
    version écrite."""
    workdir = await admin_workdir(app, space)
    await _compare(workdir, space)
    _published, draft = _keys(app, space, workdir)
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v2")})
    reused = (await _files(app, draft))[APP][0]
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v3")})
    original, purged = store.db_set_files, []

    async def purge_then_attach(conn: Any, view_id: int, rows: Mapping[str, int]) -> None:
        if APP in rows:
            purged.append(await _purge(app))
        await original(conn, view_id, dict(rows))

    monkeypatch.setattr(store, "db_set_files", purge_then_attach)
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v2")})
    monkeypatch.undo()
    # L'espace est tenu par l'écriture : la purge l'a laissé.
    assert purged and set(purged) == {0}
    assert (await _files(app, draft))[APP][0] == reused
    # Au ménage suivant, la version v3 (plus montrée) part, la v2 reste.
    assert await _purge(app) >= 1
    assert reused in await _contents(app, APP)


async def test_purge_en_echec_les_autres_menages_continuent(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 5 : la purge de l'index échoue ; le ménage périodique ne lève pas et
    fait les ménages suivants."""
    called: list[int] = []

    async def broken(_conn: Any) -> int:
        called.append(1)
        raise OSError("base injoignable")

    later: list[int] = []

    async def companion_tokens(_conn: Any) -> int:
        later.append(1)
        return 0

    monkeypatch.setattr(app_module, "db_purge_unused_contents", broken)
    monkeypatch.setattr(app_module, "db_purge_companion_tokens", companion_tokens)
    await app_module._purge_once(app)
    assert called == [1] and later == [1]


async def test_purge_pendant_une_comparaison_de_vue_la_comparaison_reussit(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3, côté comparaison (hors transaction, comme dans une passe) : la branche
    publiée prend sur la forge un contenu déjà indexé et rattaché à aucune vue ; une
    purge tombe juste avant son rattachement à la vue publiée. Elle ne le retire pas."""
    workdir = await admin_workdir(app, space)
    await _compare(workdir, space)
    published, draft = _keys(app, space, workdir)
    v2 = _object("APP-01", "application", "Caisse v2")
    await _write(workdir, space, {APP: v2})
    reused = (await _files(app, draft))[APP][0]
    await _write(workdir, space, {APP: _object("APP-01", "application", "Caisse v3")})
    forge_edit(space, {APP: v2})
    original, purged = store.db_set_files, []

    async def purge_then_attach(conn: Any, view_id: int, rows: Mapping[str, int]) -> None:
        if APP in rows:
            purged.append(await _purge(app))
        await original(conn, view_id, dict(rows))

    monkeypatch.setattr(store, "db_set_files", purge_then_attach)
    await _compare(workdir, space)
    monkeypatch.undo()
    assert purged and set(purged) == {0}
    assert (await _files(app, published))[APP][0] == reused


# --- Un fichier qui fait lever l'indexation (ticket docflow 3423ad99) -------------------------


def _crashing_on(path: str, exc: BaseException) -> Any:
    def index(file: str, data: bytes) -> Any:
        if file == path:
            raise exc
        return index_file(file, data)

    return index


async def test_un_fichier_qui_fait_lever_l_indexation_n_arrete_pas_la_vue(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 3423ad99 : l'exception d'un seul fichier faisait échouer la comparaison de
    toute la vue. Le fichier fautif reçoit une entrée d'erreur (sa seule clé de chemin),
    journalisée avec son chemin sans son contenu ; les autres sont indexés."""
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        doc_index_service, "log_crash", lambda event, _exc, **ctx: events.append((event, ctx))
    )
    monkeypatch.setattr(
        doc_index_service, "index_file", _crashing_on(DOC, ValueError("YAML exotique"))
    )
    workdir = await admin_workdir(app, space)

    published_cmp, _draft_cmp = await _compare(workdir, space)

    assert {APP, DOC, REL} <= set(published_cmp.added)
    published, _draft = _keys(app, space, workdir)
    assert {APP, DOC, REL} <= (await _files(app, published)).keys()
    async with app.state.pool.acquire() as conn:
        keys = await conn.fetchval("SELECT keys FROM doc_index_content WHERE path = $1", DOC)
        app_keys = await conn.fetchval("SELECT keys FROM doc_index_content WHERE path = $1", APP)
    assert list(keys) == [f"path:{DOC}"]
    assert "carto_objet:application/APP-01" in app_keys
    assert events == [("doc_index_file_failed", {"path": DOC})]


def test_une_annulation_pendant_l_indexation_n_est_pas_avalee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 3423ad99 : la garde porte sur `Exception` ; une annulation remonte."""
    monkeypatch.setattr(
        doc_index_service, "index_file", _crashing_on(DOC, asyncio.CancelledError())
    )
    with pytest.raises(asyncio.CancelledError):
        doc_index_service.index_guarded(DOC, b"cle: DOC-01\n")
    assert doc_index_service.index_guarded(APP, b"cle: APP-01\ntype: application\n").keys


# --- Ce que la base refuse à l'écriture (ticket bdc43b2a) -------------------------------------

APP2 = "cartographie/objets/application/app-02.yaml"
_NUL_APP = 'cle: "APP\\0-02"\ntype: application\nnom: "Cai\\0sse"\n'
# Un titre qui n'est pas un nombre fini : `jsonb` le refuse sans qu'aucun texte soit en
# cause.
ASSET = "sources/api/assets/prix.schema.yaml"
_NAN_ASSET = "$id: prix.schema.yaml\ntitle: .nan\ntype: object\n"


def test_la_garde_rend_un_fichier_que_la_base_peut_ranger() -> None:
    """La garde par fichier va jusqu'à l'écriture : documents, clés, références et faits
    passent par le filtre commun (`db/text.py`). Un fichier sain est rendu tel quel."""
    from ossie_studio.db.text import REPLACEMENT as R

    indexed = doc_index_service.index_guarded(APP2, _NUL_APP.encode())
    [doc] = indexed.documents
    assert (doc.name, doc.identity) == (f"Cai{R}sse", {"type": "application", "key": f"APP{R}-02"})
    assert indexed.keys == [
        f"path:{APP2}",
        f"carto_objet:application/APP{R}-02",
        f"carto_objet:*/APP{R}-02",
    ]
    assert indexed.refs == ["carto_type:application"]
    asset = b'title: "Acme\\0Livre"\ntype: object\nproperties:\n  "id\\0": {type: string}\n'
    facts = doc_index_service.index_guarded("sources/api/assets/a.schema.yaml", asset).facts
    assert facts == {"asset_schema": {"title": f"Acme{R}Livre", "properties": {f"id{R}": True}}}
    data = b"cle: APP-01\ntype: application\nnom: Caisse\n"
    assert doc_index_service.index_guarded(APP, data) == index_file(APP, data)


async def test_un_fichier_au_texte_refuse_par_la_base_n_arrete_pas_la_vue(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket bdc43b2a : le texte ne fait pas lever l'extraction, il faisait refuser
    l'écriture du fichier en base, donc la comparaison de toute la vue. Le fichier est
    indexé, son texte remplacé ; le journal le nomme, sans son contenu."""
    events: list[tuple[str, dict[str, Any]]] = []

    class _Journal:
        def warning(self, event: str, **fields: Any) -> None:
            events.append((event, fields))

    monkeypatch.setattr(doc_index_service, "log", _Journal())
    forge_edit(space, {APP2: _NUL_APP})
    workdir = await admin_workdir(app, space)

    published_cmp, _draft_cmp = await _compare(workdir, space)

    assert {APP, APP2, DOC, REL} <= set(published_cmp.added)
    async with app.state.pool.acquire() as conn:
        keys = await conn.fetchval("SELECT keys FROM doc_index_content WHERE path = $1", APP2)
        name = await conn.fetchval(
            "SELECT documents -> 0 ->> 'name' FROM doc_index_content WHERE path = $1", APP2
        )
    assert list(keys) == [
        f"path:{APP2}",
        "carto_objet:application/APP\ufffd-02",
        "carto_objet:*/APP\ufffd-02",
    ]
    assert name == "Cai\ufffdsse"
    assert events == [("doc_index_text_replaced", {"path": APP2})]


async def test_un_fichier_que_la_base_refuse_pour_une_autre_raison_n_arrete_pas_la_vue(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket bdc43b2a : la garde par fichier entoure aussi l'écriture. Le fichier que
    la base refuse reçoit l'entrée d'erreur d'un fichier qui fait lever l'indexation
    (sa seule clé de chemin), journalisée avec son chemin ; les autres sont rangés, et
    la comparaison suivante ne le relit pas."""
    events: list[tuple[str, str, dict[str, Any]]] = []
    monkeypatch.setattr(
        doc_index_service,
        "log_crash",
        lambda event, exc, **ctx: events.append((event, type(exc).__name__, ctx)),
    )
    forge_edit(space, {ASSET: _NAN_ASSET})
    workdir = await admin_workdir(app, space)

    published_cmp, _draft_cmp = await _compare(workdir, space)

    assert {APP, ASSET, DOC, REL} <= set(published_cmp.added)
    published, _draft = _keys(app, space, workdir)
    assert {APP, ASSET, DOC, REL} <= (await _files(app, published)).keys()
    async with app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT keys, facts FROM doc_index_content WHERE path = $1", ASSET
        )
        app_keys = await conn.fetchval("SELECT keys FROM doc_index_content WHERE path = $1", APP)
    assert list(row["keys"]) == [f"path:{ASSET}"]
    # Un fichier de source garde le motif, comme quand son indexation lève.
    assert row["facts"]["facts_error"].startswith("InvalidTextRepresentationError: ")
    assert "carto_objet:application/APP-01" in app_keys
    assert events == [("doc_index_file_refused", "InvalidTextRepresentationError", {"path": ASSET})]
    again, _draft_again = await _compare(workdir, space)
    assert (again.added, again.changed) == ([], [])
    assert len(events) == 1


async def test_une_base_coupee_n_est_pas_prise_pour_un_fichier_fautif(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seul un refus de la valeur désigne un fichier : une autre erreur de la base
    remonte, sans entrée d'erreur pour un fichier sain."""
    import asyncpg

    events: list[str] = []
    monkeypatch.setattr(
        doc_index_service, "log_crash", lambda event, _exc, **_ctx: events.append(event)
    )

    async def down(*_args: Any) -> int:
        raise asyncpg.PostgresConnectionError("connexion perdue")

    monkeypatch.setattr(store, "db_put_content", down)
    workdir = await admin_workdir(app, space)
    with pytest.raises(asyncpg.PostgresConnectionError):
        await _compare(workdir, space)
    assert events == []


async def test_referentiel_et_domaine_hors_json_la_vue_se_compare(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket f19d34e8 : un modèle de référentiel en `!!binary` et un domaine à alias
    récursif donnaient des faits que `json.dumps` refusait au rangement : toute la
    comparaison échouait. Ils sont illisibles, la vue se compare."""
    model = "referentiels/degressifs/modele.schema.yaml"
    domain = "domaines/ventes.domain.yaml"
    forge_edit(
        space,
        {
            model: "title: X\ntype: object\nx-logo: !!binary aGVsbG8=\n",
            domain: "version: 1\nx-boucle: &a\n  soi: *a\n",
        },
    )
    workdir = await admin_workdir(app, space)

    published_cmp, _draft_cmp = await _compare(workdir, space)

    assert {model, domain, APP} <= set(published_cmp.added)
    async with app.state.pool.acquire() as conn:
        facts = {
            r["path"]: json.loads(r["facts"])
            for r in await conn.fetch(
                "SELECT path, facts::text FROM doc_index_content WHERE path = ANY($1::text[])",
                [model, domain],
            )
        }
    assert facts[model] == {"referentiel_model": {"ok": False}}
    assert facts[domain]["domain_file"]["ok"] is False
