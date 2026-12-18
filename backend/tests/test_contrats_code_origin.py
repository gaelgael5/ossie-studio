"""Contrat reconstruit depuis le code : de chaque opération, sa méthode, son fichier à la
ligne dans la forge et sa classe dans l'explorateur raw (ticket docflow 9ec29768).

Exemples inventés : une librairie en ligne, son contrôleur `BooksController` et une
source `librairie` sur une forge GitHub.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.code_origin import read_code_origin
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.code_contracts import (
    SOURCE_NAME_KEY,
    _http_points,
    build_contract,
)
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_FILE = "src/Library/BooksController.cs"


def _function(name: str, verb: str, route: str | None, line: int, **entry: Any) -> dict:
    point: dict[str, Any] = {"kind": "http", "verb": verb, **entry}
    if route is not None:
        point["route"] = route
    return {"name": name, "source": {"file": _FILE, "line": line}, "entryPoint": point}


_METHODS = [
    _function(
        "GetBook",
        "GET",
        "books/{id}",
        12,
        authorization={"requires": [{"roles": ["Librarian", "Admin"], "policy": "CanRead"}]},
    ),
    _function("AddBook", "POST", "books", 30),
    # Même verbe et même chemin qu'un autre : écarté (collision).
    _function("GetBookAgain", "GET", "books/{bookId}", 44),
    # Sans route connue : non placé.
    _function("Hidden", "GET", None, 58),
]


def _document(source: str = "librairie") -> dict[str, Any]:
    return build_contract(
        list(_http_points(_METHODS)),
        {},
        title="BooksController",
        module="library-api",
        class_key="books-controller",
        source_name=source,
    )


def _link(path: str, line: int | None) -> str:
    return f"forge://{path}#{line}"


def test_le_document_reconstruit_nomme_sa_source() -> None:
    assert _document()["info"][SOURCE_NAME_KEY] == "librairie"
    assert SOURCE_NAME_KEY not in _document(source="")["info"]


def test_origine_lue_avec_liens() -> None:
    origin = read_code_origin(_document())
    assert origin is not None
    payload = origin.payload(_link)
    assert payload["source"] == "librairie"
    assert payload["class_file"] == "books-controller.schema.yaml"
    assert payload["module_file"] == "library-api.schema.yaml"
    # Le fichier de la classe : celui de ses méthodes.
    assert (payload["main_file"], payload["main_forge_url"]) == (_FILE, f"forge://{_FILE}#None")
    get = payload["operations"]["GET /books/{id}"]
    assert (get["function"], get["file"], get["line"]) == ("GetBook", _FILE, 12)
    assert get["forge_url"] == f"forge://{_FILE}#12"
    assert get["roles"] == ["Librarian", "Admin"]
    assert get["policies"] == ["CanRead"]
    post = payload["operations"]["POST /books"]
    assert (post["roles"], post["policies"]) == ([], [])
    [unplaced] = payload["unplaced"]
    assert (unplaced["function"], unplaced["line"], unplaced["reason"]) == (
        "Hidden",
        58,
        "route-unknown",
    )
    assert unplaced["forge_url"] == f"forge://{_FILE}#58"
    [collision] = payload["collisions"]
    assert collision["kept"]["function"] == "GetBook"
    assert [d["function"] for d in collision["dropped"]] == ["GetBookAgain"]
    assert collision["dropped"][0]["forge_url"] == f"forge://{_FILE}#44"


def test_sans_forge_le_fichier_et_la_ligne_restent() -> None:
    origin = read_code_origin(_document())
    assert origin is not None
    get = origin.payload(None)["operations"]["GET /books/{id}"]
    assert (get["file"], get["line"], get["forge_url"]) == (_FILE, 12, None)


def test_la_source_de_la_version_l_emporte() -> None:
    origin = read_code_origin(_document(), "autre-source")
    assert origin is not None and origin.source == "autre-source"
    # Une copie d'avant ce ticket : pas de source connue.
    assert read_code_origin(_document(source="")).source == ""  # type: ignore[union-attr]


def test_un_openapi_depose_n_a_pas_d_origine() -> None:
    doc = {"openapi": "3.1.0", "info": {"title": "API", "version": "1"}, "paths": {}}
    assert read_code_origin(doc) is None
    assert read_code_origin("pas un document") is None


def test_methode_de_la_comparaison() -> None:
    origin = read_code_origin(_document())
    assert origin is not None
    # La clé de comparaison ignore le nom des paramètres de chemin.
    found = origin.method_payload("GET /books/{}", _link)
    assert found is not None
    assert (found["function"], found["forge_url"]) == ("GetBook", f"forge://{_FILE}#12")
    assert found["class_file"] == "books-controller.schema.yaml"
    assert origin.method_payload("DELETE /books/{}", _link) is None


# --- API ---------------------------------------------------------------------------------

_CODE = "books-controller.code.openapi.yaml"


def _manifest(connection: str) -> str:
    return (
        "version: 2\nslug: librairie\nlabel: Librairie\ntype: git\n"
        f"connection: {connection}\n"
        "parameters: {repository: acme/librairie, branch: main, parsers: [markdown]}\n"
    )


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    [connection] = (await client.get("/api/connections")).json()["connections"]
    forge_edit(space, {"sources/librairie/manifest.yaml": _manifest(connection["slug"])})
    await store_source_raw(app, space.space_id, "librairie", {_CODE: dump_schema(_document())})
    return space


async def _expose(space: ApiSpace, key: str) -> None:
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": key,
            "name": key,
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "librairie",
            "path": _CODE,
        },
    )
    assert exposed.status_code == 201, exposed.text


async def _deposit(space: ApiSpace, key: str, content: str) -> None:
    url = f"{space.base}/contrats"
    created = await space.client.post(
        url, json={"key": key, "name": key, "format": "openapi", "domain": "ventes"}
    )
    assert created.status_code == 201, created.text
    deposited = await space.client.put(
        f"{url}/{key}/versions/v1", json={"filename": "c.yaml", "content": content}
    )
    assert deposited.status_code == 200, deposited.text


async def test_version_exposee_porte_ses_liens(space: ApiSpace) -> None:
    await _expose(space, "CTR-LIVRES")
    shown = (await space.client.get(f"{space.base}/contrats/CTR-LIVRES/versions/v1")).json()
    code = shown["code"]
    assert code["source"] == "librairie"
    get = code["operations"]["GET /books/{id}"]
    assert get["function"] == "GetBook"
    assert get["forge_url"] == f"https://github.com/acme/librairie/blob/main/{_FILE}#L12"
    assert code["main_forge_url"] == f"https://github.com/acme/librairie/blob/main/{_FILE}"


async def test_copie_deposee_retrouve_sa_source(space: ApiSpace) -> None:
    await _deposit(space, "CTR-COPIE", dump_schema(_document()))
    shown = (await space.client.get(f"{space.base}/contrats/CTR-COPIE/versions/v1")).json()
    assert shown["code"]["source"] == "librairie"
    assert shown["code"]["operations"]["POST /books"]["forge_url"].endswith(f"{_FILE}#L30")


async def test_copie_sans_source_connue_garde_le_texte(space: ApiSpace) -> None:
    # Copie d'une source absente de l'espace : ni lien raw, ni lien forge, aucune erreur.
    await _deposit(space, "CTR-AILLEURS", dump_schema(_document(source="ailleurs")))
    shown = (await space.client.get(f"{space.base}/contrats/CTR-AILLEURS/versions/v1")).json()
    code = shown["code"]
    assert code["source"] == ""
    get = code["operations"]["GET /books/{id}"]
    assert (get["file"], get["line"], get["forge_url"]) == (_FILE, 12, None)


async def test_openapi_depose_sans_origine(space: ApiSpace) -> None:
    plain = "openapi: 3.1.0\ninfo: {title: API, version: '1'}\npaths: {}\n"
    await _deposit(space, "CTR-SIMPLE", plain)
    shown = (await space.client.get(f"{space.base}/contrats/CTR-SIMPLE/versions/v1")).json()
    assert shown["code"] is None


async def test_comparaison_donne_la_methode_dans_le_code(space: ApiSpace) -> None:
    await _expose(space, "CTR-LIVRES")
    await _deposit(space, "CTR-AUTRE", dump_schema(_document(source="")))
    found = await space.client.get(
        f"{space.base}/contrats/comparer",
        params=[("cles", "CTR-LIVRES"), ("cles", "CTR-AUTRE"), ("methode", "GET /books/{}")],
    )
    assert found.status_code == 200, found.text
    code = found.json()["detail"]["code"]
    assert code["CTR-LIVRES"]["function"] == "GetBook"
    assert code["CTR-LIVRES"]["forge_url"].endswith(f"{_FILE}#L12")
    assert code["CTR-LIVRES"]["source"] == "librairie"
    # La copie sans source : la méthode, sans lien.
    assert (code["CTR-AUTRE"]["source"], code["CTR-AUTRE"]["forge_url"]) == ("", None)


async def test_fiche_marque_les_versions_reconstruites(space: ApiSpace) -> None:
    """Ticket 17e78b64 : la fiche dit quelles versions viennent du code (bouton « Générer »
    de la description) — exposée depuis raw, copie déposée ; un OpenAPI ordinaire, non."""

    async def from_code(key: str) -> list[bool]:
        shown = (await space.client.get(f"{space.base}/contrats/{key}")).json()
        return [v["from_code"] for v in shown["versions"]]

    await _expose(space, "CTR-LIVRES")
    assert await from_code("CTR-LIVRES") == [True]
    await _deposit(space, "CTR-COPIE", dump_schema(_document()))
    assert await from_code("CTR-COPIE") == [True]
    plain = "openapi: 3.1.0\ninfo: {title: API, version: '1'}\npaths: {}\n"
    await _deposit(space, "CTR-SIMPLE", plain)
    assert await from_code("CTR-SIMPLE") == [False]
