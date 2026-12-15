"""Contrat OpenAPI complet à côté de son découpage (ticket docflow e79d008f).

Gael : « il faut également pouvoir voir le contrat complet… recopié dans le
répertoire sous un nom spécifique contrat.full.openapi.yaml ».
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.models import GitSpace
from ossie_studio.parsers.openapi_full import (
    CONTRACTS_INDEX,
    FULL_CONTRACT_NAME,
    copy_names,
    full_contract_actions,
    parse_contracts_index,
    readable_contract,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.exclusion_prune import db_prune_excluded_raw
from ossie_studio.sources.explorer import (
    FAMILY_OPENAPI,
    build_source_index,
    subtree_file_counts,
)
from ossie_studio.sources.raw_store import db_load_raw_files
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw, setup
from tests.test_openapi_repo import _CONTRAT_COMMANDES, _CONTRAT_FACTURES, _MAL_FORME, _collect
from tests.test_raw_explorer import _manifest, _schema, _tech

__all__ = ["setup"]

_CONTRAT_RICHE = """openapi: 3.0.3
info:
  title: API Articles
  version: 2.0.0
  description: Consulter ses articles.
servers:
  - url: https://api.exemple.fr
paths:
  /articles/{id}:
    parameters:
      - $ref: '#/components/parameters/Id'
    get:
      summary: Lire un article
      parameters:
        - name: lang
          in: query
          schema: {type: string, enum: [fr, en]}
      responses:
        '200':
          description: l'article
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Article'}
        '404':
          $ref: '#/components/responses/Introuvable'
  /articles:
    post:
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: array
              items: {$ref: '#/components/schemas/Article'}
      responses:
        '201': {description: créés}
components:
  parameters:
    Id: {name: id, in: path, schema: {type: string}}
  responses:
    Introuvable: {description: pas d'article}
  schemas:
    Article:
      type: object
      properties:
        numero: {type: string}
"""


# --- nommage --------------------------------------------------------------------


def test_un_seul_contrat_dans_le_dossier_prend_le_nom_en_dur() -> None:
    assert copy_names(["api/specs/geo/Geo.yaml"]) == {
        "api/specs/geo/Geo.yaml": f"api/specs/geo/{FULL_CONTRACT_NAME}"
    }


def test_plusieurs_contrats_dans_un_dossier_gardent_le_suffixe() -> None:
    names = copy_names(["api/library/BOOKS.yaml", "api/library/AUTHORS.yaml", "openapi.json"])
    assert names == {
        "api/library/BOOKS.yaml": f"api/library/BOOKS.{FULL_CONTRACT_NAME}",
        "api/library/AUTHORS.yaml": f"api/library/AUTHORS.{FULL_CONTRACT_NAME}",
        "openapi.json": FULL_CONTRACT_NAME,
    }


def test_copie_disparue_supprimee_et_index_vide_reecrit() -> None:
    previous = yaml.safe_dump({"contracts": [{"path": f"a/{FULL_CONTRACT_NAME}", "source": "a/x"}]})
    writes, deletes = full_contract_actions({}, previous)
    assert deletes == [f"contracts/a/{FULL_CONTRACT_NAME}"]
    assert [w.path for w in writes] == [CONTRACTS_INDEX]
    assert parse_contracts_index(writes[0].content) == {}
    # Ni contrat ni index précédent : rien à écrire.
    assert full_contract_actions({}, None) == ([], [])


# --- vue lisible ----------------------------------------------------------------


def test_vue_lisible_resout_parametres_et_reponses_partages() -> None:
    doc = yaml.safe_load(_CONTRAT_RICHE)
    view = readable_contract(doc, {"Article": "x-article.schema.yaml"})
    assert (view["title"], view["version"], view["servers"]) == (
        "API Articles",
        "2.0.0",
        ["https://api.exemple.fr"],
    )
    get, post = view["operations"]
    assert (get["method"], get["path"], get["summary"]) == (
        "GET",
        "/articles/{id}",
        "Lire un article",
    )
    params = {p["name"]: p for p in get["parameters"]}
    assert params["id"]["in"] == "path" and params["id"]["required"] is True
    assert params["lang"]["required"] is False
    assert params["lang"]["schema"]["enum"] == ["fr", "en"]
    ok, missing = get["responses"]
    assert ok["schema"] == {"kind": "ref", "name": "Article", "file": "x-article.schema.yaml"}
    assert (missing["code"], missing["description"]) == ("404", "pas d'article")
    assert post["body"]["required"] is True
    assert post["body"]["schema"]["kind"] == "list"
    assert post["body"]["schema"]["of"]["name"] == "Article"
    assert view["objects"] == [{"name": "Article", "file": "x-article.schema.yaml"}]


def test_vue_lisible_contrat_sans_operation() -> None:
    view = readable_contract(yaml.safe_load(_CONTRAT_FACTURES), {})
    assert view["operations"] == []
    assert view["objects"] == [{"name": "Commande", "file": ""}]


# --- collecte et explorateur ------------------------------------------------------


async def test_collecte_copie_les_contrats_valides_tels_quels(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {
        "api/library/BOOKS.yaml": _CONTRAT_COMMANDES,
        "api/library/AUTHORS.json": _CONTRAT_FACTURES,
        "api/articles/articles.yaml": _CONTRAT_RICHE,
        "api/casse/broken.yaml": _MAL_FORME,
    }
    url, work = _make_bare_with(tmp_path, "src", files)
    await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    seul = raw / "contracts" / "api" / "articles" / FULL_CONTRACT_NAME
    assert seul.read_text(encoding="utf-8") == _CONTRAT_RICHE
    books = raw / "contracts" / "api" / "library" / f"BOOKS.{FULL_CONTRACT_NAME}"
    authors = raw / "contracts" / "api" / "library" / f"AUTHORS.{FULL_CONTRACT_NAME}"
    assert books.read_text(encoding="utf-8") == _CONTRAT_COMMANDES
    assert authors.read_text(encoding="utf-8") == _CONTRAT_FACTURES
    # Contrat mal formé : aucune copie (son erreur reste signalée par la collecte).
    assert not (raw / "contracts" / "api" / "casse").exists()
    index = parse_contracts_index((raw / CONTRACTS_INDEX).read_text(encoding="utf-8"))
    assert index[f"api/articles/{FULL_CONTRACT_NAME}"].operations == 2
    assert index[f"api/articles/{FULL_CONTRACT_NAME}"].title == "API Articles"

    # L'explorateur range la copie dans le dossier de ses schémas (source Git).
    view = raw.parent.parent.parent
    (raw.parent / "manifest.yaml").write_text(
        "version: 2\nslug: api\nlabel: API\ntype: git\n", encoding="utf-8"
    )
    tree = build_source_index(view, "api")
    folder = tree.folders["api/articles"]
    assert [c.path for c in folder.contracts] == [f"api/articles/{FULL_CONTRACT_NAME}"]
    assert folder.objects  # les schémas découpés sont toujours là
    counts = subtree_file_counts(tree, FAMILY_OPENAPI)
    assert counts["api/articles"] == len(folder.objects) + 1

    # Le contrat AUTHORS disparaît : sa copie aussi ; BOOKS, désormais seul dans son
    # dossier, prend le nom en dur (les noms se recalculent à chaque collecte).
    (work / "api/library/AUTHORS.json").unlink()
    _push(work)
    await _collect(collector, space, url)
    assert not authors.exists() and not books.exists()
    assert (raw / "contracts" / "api" / "library" / FULL_CONTRACT_NAME).read_text(
        encoding="utf-8"
    ) == _CONTRAT_COMMANDES


async def test_exclure_un_repertoire_retire_la_copie_du_contrat(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", {"api/articles/articles.yaml": _CONTRAT_RICHE})
    await _collect(collector, space, url)
    # Raw en base, seule copie depuis la bascule (ticket 1e5b3664) : l'exclusion l'y élague.
    async with collector._pool.acquire() as conn:
        removed = await db_prune_excluded_raw(conn, space.id, "api", ["api"])
        stored = await db_load_raw_files(conn, space.id, "api")
    assert f"contracts/api/articles/{FULL_CONTRACT_NAME}" in removed
    assert f"contracts/api/articles/{FULL_CONTRACT_NAME}" not in stored
    assert parse_contracts_index(stored[CONTRACTS_INDEX]) == {}


# --- API -------------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_dossier_et_vue_lisible_du_contrat(sp: ApiSpace, app: FastAPI) -> None:
    """Raw en base (ticket e9016242) : contrat lisible et texte (téléchargement) sans
    aucun fichier sous raw/ dans le dépôt."""
    raw = "sources/app/raw"
    copy = f"api/articles/{FULL_CONTRACT_NAME}"
    await forge_collect(
        app,
        sp,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            # Le schéma découpé, au nom que le parseur lui donne.
            f"{raw}/api-articles-articles-2-0-0-article.schema.yaml": _schema("Article", fields=1),
            f"{raw}/manifest-openapi.yaml": _tech(
                {
                    "api/articles/articles.yaml": (
                        ["api-articles-articles-2-0-0-article.schema.yaml"],
                        "openapi",
                    )
                }
            ),
            f"{raw}/contracts/{copy}": _CONTRAT_RICHE,
            f"{raw}/{CONTRACTS_INDEX}": yaml.safe_dump(
                {
                    "contracts": [
                        {
                            "path": copy,
                            "source": "api/articles/articles.yaml",
                            "title": "API Articles",
                            "version": "2.0.0",
                            "operations": 2,
                        }
                    ]
                }
            ),
        },
    )
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/app/folder", params={"path": "api/articles"})
    assert r.status_code == 200, r.text
    assert [c["path"] for c in r.json()["contracts"]] == [copy]
    r = await sp.client.get(f"{base}/app/tree", params={"family": "openapi"})
    folders = {f["path"]: f["files"] for f in r.json()["folders"]}
    assert folders["api/articles"] == 2  # le schéma découpé + le contrat complet

    r = await sp.client.get(f"{base}/app/contract", params={"path": copy})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["yaml"] == _CONTRAT_RICHE
    view = body["readable"]
    assert [(o["method"], o["path"]) for o in view["operations"]] == [
        ("GET", "/articles/{id}"),
        ("POST", "/articles"),
    ]
    # L'objet du contrat est relié à son schéma découpé.
    assert view["objects"] == [
        {"name": "Article", "file": "api-articles-articles-2-0-0-article.schema.yaml"}
    ]

    r = await sp.client.get(f"{base}/app/contract", params={"path": "absent/" + FULL_CONTRACT_NAME})
    assert r.status_code == 404
    r = await sp.client.get(f"{base}/app/contract", params={"path": "../x"})
    assert r.status_code == 404


def test_detail_des_objets_proprietes_heritage_et_cycle() -> None:
    doc = yaml.safe_load(
        """openapi: 3.0.3
info: {title: T, version: '1'}
paths: {}
components:
  schemas:
    Base:
      type: object
      required: [id]
      properties:
        id: {type: string, description: Identifiant}
    Article:
      description: Un article.
      allOf:
        - $ref: '#/components/schemas/Base'
        - type: object
          properties:
            poids: {type: number}
            suivant: {$ref: '#/components/schemas/Article'}
            etat: {type: string, enum: [OK, KO]}
            depot:
              allOf:
                - $ref: '#/components/schemas/Base'
                - description: Le dépôt.
"""
    )
    detail = readable_contract(doc, {"Article": "c.schema.yaml"})["schemas"]["Article"]
    assert detail["description"] == "Un article." and detail["file"] == "c.schema.yaml"
    assert detail["extends"] == ["Base"]
    props = {p["name"]: p for p in detail["properties"]}
    assert set(props) == {"id", "poids", "suivant", "etat", "depot"}
    # Une référence décrite (`allOf` d'une référence et d'une description) se lit
    # comme la référence seule.
    assert props["depot"]["schema"] == {"kind": "ref", "name": "Base", "file": ""}
    assert props["id"]["required"] is True and props["id"]["description"] == "Identifiant"
    assert props["suivant"]["schema"] == {"kind": "ref", "name": "Article", "file": "c.schema.yaml"}
    assert props["etat"]["schema"]["enum"] == ["OK", "KO"]
    assert detail["shape"]["kind"] == "object"


def test_corps_et_reponse_en_ligne_deviennent_des_objets_consultables() -> None:
    doc = yaml.safe_load(
        """openapi: 3.0.3
info: {title: BOOKS, version: '1.2'}
paths:
  /event:
    post:
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              required: [transactions]
              properties:
                transactions:
                  type: array
                  items: {$ref: '#/components/schemas/Transaction'}
      responses:
        '200':
          description: ok
          content:
            application/json:
              schema:
                type: array
                items:
                  type: object
                  properties:
                    id: {type: string, description: Numéro}
        '400':
          description: ko
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Transaction'}
components:
  schemas:
    Transaction:
      type: object
      properties:
        code: {type: string}
"""
    )
    view = readable_contract(doc, {})
    (op,) = view["operations"]
    assert op["body"]["inline"] == {"key": "~body:0", "card": "1"}
    body = view["schemas"]["~body:0"]
    assert body["inline"] == "body"
    (prop,) = body["properties"]
    assert prop["name"] == "transactions" and prop["required"] is True
    assert prop["schema"] == {
        "kind": "list",
        "of": {"kind": "ref", "name": "Transaction", "file": ""},
    }
    ok, ko = op["responses"]
    assert ok["inline"] == {"key": "~resp:0:200", "card": "n"}
    assert view["schemas"]["~resp:0:200"]["code"] == "200"
    assert view["schemas"]["~resp:0:200"]["properties"][0]["description"] == "Numéro"
    # Une référence nommée reste une référence : pas d'objet en ligne.
    assert ko["inline"] is None
    assert [o["name"] for o in view["objects"]] == ["Transaction"]


def test_liste_sans_nom_devient_une_liste_avec_un_item_consultable() -> None:
    doc = yaml.safe_load(
        """openapi: 3.0.3
info: {title: List Reading Lists, version: '2.3.0'}
paths: {}
components:
  schemas:
    ResponseBody:
      type: object
      properties:
        lists:
          type: array
          description: Les listes de lecture.
          items:
            type: object
            required: [listNumber]
            properties:
              listNumber: {type: string, description: Numéro de la liste}
              books:
                type: array
                items:
                  type: object
                  properties:
                    isbn: {type: string}
              reader:
                type: object
                properties:
                  nickname: {type: string}
        tags: {type: array, items: {type: string}}
        refs: {type: array, items: {$ref: '#/components/schemas/ResponseBody'}}
"""
    )
    schemas = readable_contract(doc, {})["schemas"]
    props = {p["name"]: p for p in schemas["ResponseBody"]["properties"]}
    # La liste sans nom devient un nœud liste…
    assert props["lists"]["schema"] == {
        "kind": "ref",
        "name": "~ResponseBody/lists",
        "file": "",
    }
    liste = schemas["~ResponseBody/lists"]
    assert (liste["inline"], liste["title"], liste["description"]) == (
        "list",
        "lists",
        "Les listes de lecture.",
    )
    (item_prop,) = liste["properties"]
    assert item_prop["name"] == "item"
    assert item_prop["schema"] == {
        "kind": "list",
        "of": {"kind": "ref", "name": "~ResponseBody/lists/item", "file": ""},
    }
    # … qui contient « item », consultable comme un objet.
    item = schemas["~ResponseBody/lists/item"]
    assert (item["inline"], item["title"]) == ("object", "item")
    item_props = {p["name"]: p for p in item["properties"]}
    assert item_props["listNumber"]["required"] is True
    assert item_props["listNumber"]["description"] == "Numéro de la liste"
    # Imbriqués, à toute profondeur.
    assert schemas["~ResponseBody/lists/item/books"]["inline"] == "list"
    assert schemas["~ResponseBody/lists/item/books/item"]["properties"][0]["name"] == "isbn"
    assert schemas["~ResponseBody/lists/item/reader"]["inline"] == "object"
    # Inchangés : liste de valeurs simples, liste d'objets nommés.
    assert props["tags"]["schema"]["kind"] == "list"
    assert props["refs"]["schema"] == {
        "kind": "list",
        "of": {"kind": "ref", "name": "ResponseBody", "file": ""},
    }


def test_vue_lisible_choix_d_une_enumeration() -> None:
    """Ticket 407d6b87 : une énumération porte tous ses choix (pas seulement les douze de
    sa forme), avec la valeur et la description collectées dans le code ; un objet n'en
    porte pas."""
    doc = {
        "openapi": "3.0.3",
        "info": {"title": "Librairie", "version": "1"},
        "paths": {},
        "components": {
            "schemas": {
                "Format": {
                    "enum": ["Poche", "Broche", "Relie"],
                    "x-enum-members": [
                        {"name": "Poche", "value": 1, "description": "Petit format"},
                        {"name": "Broche", "value": 2},
                        {"name": "Relie"},
                    ],
                },
                "Taille": {"type": "integer", "enum": list(range(20))},
                "Livre": {
                    "type": "object",
                    "properties": {"format": {"$ref": "#/components/schemas/Format"}},
                },
            }
        },
    }
    schemas = readable_contract(doc, {})["schemas"]
    assert schemas["Format"]["choices"] == [
        {"name": "Poche", "value": 1, "description": "Petit format"},
        {"name": "Broche", "value": 2},
        {"name": "Relie"},
    ]
    assert len(schemas["Taille"]["choices"]) == 20
    assert schemas["Taille"]["choices"][19] == {"name": "19"}
    assert len(schemas["Taille"]["shape"]["enum"]) == 12
    assert "choices" not in schemas["Livre"]
