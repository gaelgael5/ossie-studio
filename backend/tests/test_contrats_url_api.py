"""Version d'un contrat par URL, routes (ticket docflow 88b24cc4). Le réseau est remplacé
par une doublure de `read_contract_url` : les protections réseau sont éprouvées dans
`test_contrats_url_fetch.py`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import contrats_url
from ossie_studio.contrats.url_contract import Candidate, UrlChoice, UrlContract
from ossie_studio.contrats.url_fetch import UrlFetchError
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_contracts_graphql_wsdl import _WSDL11
from tests.test_definitions_properties import _draft_text

URL = "https://api.exemple.test/v3/api-docs"
_V1 = '{"openapi": "3.0.3", "info": {"title": "Commandes", "version": "1.2.0"}, "paths": {"/c": {"get": {"responses": {"200": {"description": "ok"}}}}}}'  # noqa: E501
_V2 = _V1.replace('"1.2.0"', '"1.3.0"')


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    created = await sp.client.post(
        f"{sp.base}/contrats",
        json={"key": "CTR-A", "name": "A", "format": "openapi", "domain": "ventes"},
    )
    assert created.status_code == 201, created.text
    return sp


class Remote:
    """Le serveur distant : ce qu'il rend à chaque lecture (un contrat, un choix ou un
    refus), et les URL lues."""

    def __init__(self) -> None:
        self.answer: UrlContract | UrlChoice | UrlFetchError = UrlContract(
            URL, "contrat.json", _V1.encode()
        )
        self.read: list[str] = []

    async def __call__(self, url: str, max_bytes: int) -> UrlContract | UrlChoice:
        self.read.append(url)
        if isinstance(self.answer, UrlFetchError):
            raise self.answer
        return self.answer


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> Remote:
    fake = Remote()
    monkeypatch.setattr(contrats_url, "read_contract_url", fake)
    return fake


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/contrats/CTR-A{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def test_url_publique_cree_la_version_avec_copie_url_et_date(
    app: FastAPI, space: ApiSpace, remote: Remote
) -> None:
    """Critère 1 : version créée, copie sous versions/, contrat.yaml porte URL et date."""
    analysis = (
        await space.client.post(_url(space, "/versions/url/analyser"), json={"url": URL})
    ).json()
    assert (analysis["valid"], analysis["suggested_name"], analysis["url"]) == (True, "1.2.0", URL)
    added = await space.client.put(_url(space, "/versions/1.2.0/url"), json={"url": URL})
    assert added.status_code == 200, added.text
    [version] = added.json()["versions"]
    assert (version["url"], version["origin"], version["file"]) == (
        URL,
        "deposited",
        "versions/1.2.0.yaml",
    )
    assert version["fetched_at"].endswith("Z")
    # Le JSON reçu est rangé en YAML (Gael, 08/12/2026), même document.
    assert "contrats/ventes.ctr-a.1.2.0.version.yaml" in await _draft_paths(space)
    manifest = await _draft_text(app, space, "contrats/ventes.ctr-a.contrat.yaml")
    assert manifest is not None and f"url: {URL}" in manifest and "recupere_le:" in manifest
    copy = await _draft_text(app, space, "contrats/ventes.ctr-a.1.2.0.version.yaml")
    assert copy is not None and yaml.safe_load(copy) == json.loads(_V1)


async def test_page_swagger_ui_a_deux_contrats_propose_puis_lit_le_choisi(
    space: ApiSpace, remote: Remote
) -> None:
    """Critère 2 : les deux sont proposés ; celui choisi est récupéré."""
    remote.answer = UrlChoice((Candidate(f"{URL}/a", "a"), Candidate(f"{URL}/b", "b")))
    analysis = (
        await space.client.post(_url(space, "/versions/url/analyser"), json={"url": URL})
    ).json()
    assert analysis == {
        "choices": [{"url": f"{URL}/a", "name": "a"}, {"url": f"{URL}/b", "name": "b"}]
    }
    remote.answer = UrlContract(f"{URL}/b", "contrat.json", _V1.encode())
    added = await space.client.put(_url(space, "/versions/v1/url"), json={"url": f"{URL}/b"})
    assert added.json()["versions"][0]["url"] == f"{URL}/b"
    assert remote.read[-1] == f"{URL}/b"


async def test_url_protegee_rien_n_est_ecrit_puis_depot_garde_l_url(
    space: ApiSpace, remote: Remote
) -> None:
    """Critère 3 : aucune version vide ; le fichier déposé ensuite garde l'URL."""
    remote.answer = UrlFetchError("contract_url_protected", URL)
    refused = await space.client.put(_url(space, "/versions/v1/url"), json={"url": URL})
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_url_protected")
    assert not any(".version." in p for p in await _draft_paths(space))
    deposited = await space.client.put(
        _url(space, "/versions/v1"), json={"filename": "openapi.json", "content": _V1, "url": URL}
    )
    [version] = deposited.json()["versions"]
    assert (version["url"], version["file"]) == (URL, "versions/v1.yaml")
    # Remplacé plus tard par un fichier, sans URL donnée : la version garde son URL.
    replaced = await space.client.put(
        _url(space, "/versions/v1"),
        json={"filename": "openapi.json", "content": _V2, "replace": True},
    )
    assert replaced.json()["versions"][0]["url"] == URL


@pytest.mark.parametrize(
    ("answer", "status", "code"),
    [
        (
            UrlFetchError("contract_url_unreachable", "api.exemple.test"),
            502,
            "contract_url_unreachable",
        ),
        (UrlFetchError("contract_url_forbidden", "10.0.0.1"), 422, "contract_url_forbidden"),
        (UrlContract(URL, "contrat.json", b'{"hello": "world"}'), 422, "contract_url_not_contract"),
        # Swagger 2.0 reconnu mais inconvertible (référence absente) : refusé comme un dépôt.
        (
            UrlContract(
                URL,
                "swagger.json",
                b'{"swagger": "2.0", "info": {}, "paths": {}, '
                b'"definitions": {"A": {"$ref": "#/definitions/B"}}}',
            ),
            422,
            "contract_version_malformed",
        ),
        # Critère 5 : un autre format que celui du contrat, refusé comme un dépôt.
        (
            UrlContract(URL, "service.wsdl", _WSDL11.encode()),
            422,
            "contract_version_format_mismatch",
        ),
    ],
)
async def test_url_injoignable_ou_pas_un_contrat_rien_n_est_ecrit(
    space: ApiSpace, remote: Remote, answer: UrlContract | UrlFetchError, status: int, code: str
) -> None:
    """Critères 4 et 5 : message explicite, rien n'est écrit."""
    remote.answer = answer
    refused = await space.client.put(_url(space, "/versions/v1/url"), json={"url": URL})
    assert (refused.status_code, refused.json()["error"]) == (status, code)
    assert not any(".version." in p for p in await _draft_paths(space))


async def test_rafraichir_sans_changement_aucun_commit_sinon_nouvelle_copie(
    app: FastAPI, space: ApiSpace, remote: Remote
) -> None:
    """Critère 6 : sans changement, aucun commit ; avec, nouvelle copie."""
    await space.client.put(_url(space, "/versions/v1/url"), json={"url": URL})
    state = (await space.client.get(_url(space, "/versions/v1/etat-url"))).json()
    assert state == {"state": "current", "code": None}
    same = (await space.client.post(_url(space, "/versions/v1/rafraichir"))).json()
    assert (same["changed"], same["revision"]) == (False, None)

    remote.answer = UrlContract(URL, "contrat.json", _V2.encode())
    state = (await space.client.get(_url(space, "/versions/v1/etat-url"))).json()
    assert state["state"] == "changed"
    changed = (await space.client.post(_url(space, "/versions/v1/rafraichir"))).json()
    assert changed["changed"] is True and changed["revision"] is not None
    copy = await _draft_text(app, space, "contrats/ventes.ctr-a.v1.version.yaml")
    assert copy is not None and yaml.safe_load(copy) == json.loads(_V2)

    remote.answer = UrlFetchError("contract_url_protected", URL)
    state = (await space.client.get(_url(space, "/versions/v1/etat-url"))).json()
    assert state == {"state": "unreadable", "code": "contract_url_protected"}


_SWAGGER = (
    '{"swagger": "2.0", "info": {"title": "Commandes", "version": "2.1.0"}, '
    '"host": "api.exemple.test", "basePath": "/v2", '
    '"paths": {"/c": {"post": {"parameters": [{"name": "c", "in": "body", '
    '"schema": {"$ref": "#/definitions/Commande"}}], '
    '"responses": {"200": {"description": "ok"}}}}}, '
    '"definitions": {"Commande": {"type": "object"}}}'
)


async def test_url_swagger2_convertie_original_garde_et_rafraichir_compare_l_original(
    app: FastAPI, space: ApiSpace, remote: Remote
) -> None:
    """Gael, 05/12/2026 : « il faut être capable de le lire puis de le convertir ». La
    version porte la conversion OpenAPI 3 ; le fichier reçu est gardé à côté, et c'est à
    lui que « Rafraîchir » et l'indicateur comparent ce que rend l'URL."""
    remote.answer = UrlContract(URL, "swagger.json", _SWAGGER.encode())
    analysis = (
        await space.client.post(_url(space, "/versions/url/analyser"), json={"url": URL})
    ).json()
    assert (analysis["valid"], analysis["converted_from"]) == (True, "swagger-2.0")
    assert (analysis["openapi"], analysis["suggested_name"], analysis["operations"]) == (
        "3.0.3",
        "2.1.0",
        1,
    )
    added = await space.client.put(_url(space, "/versions/2.1.0/url"), json={"url": URL})
    assert added.status_code == 200, added.text
    [version] = added.json()["versions"]
    assert (version["file"], version["original"], version["url"]) == (
        "versions/2.1.0.yaml",
        "versions/swagger2/2.1.0.json",
        URL,
    )
    assert await _draft_text(app, space, "contrats/ventes.ctr-a.2.1.0.swagger2.json") == _SWAGGER
    converted = await _draft_text(app, space, "contrats/ventes.ctr-a.2.1.0.version.yaml")
    assert converted is not None and yaml.safe_load(converted)["openapi"] == "3.0.3"
    assert "#/components/schemas/Commande" in converted
    read = (await space.client.get(_url(space, "/versions/2.1.0"))).json()
    assert read["readable"] is not None

    state = (await space.client.get(_url(space, "/versions/2.1.0/etat-url"))).json()
    assert state == {"state": "current", "code": None}
    same = (await space.client.post(_url(space, "/versions/2.1.0/rafraichir"))).json()
    assert (same["changed"], same["revision"]) == (False, None)
    remote.answer = UrlContract(URL, "swagger.json", _SWAGGER.replace("2.1.0", "2.1.1").encode())
    changed = (await space.client.post(_url(space, "/versions/2.1.0/rafraichir"))).json()
    assert changed["changed"] is True
    original = await _draft_text(app, space, "contrats/ventes.ctr-a.2.1.0.swagger2.json")
    assert original is not None and "2.1.1" in original


async def test_rafraichir_une_version_sans_url_refuse(space: ApiSpace, remote: Remote) -> None:
    await space.client.put(_url(space, "/versions/v1"), json={"filename": "o.json", "content": _V1})
    refused = await space.client.post(_url(space, "/versions/v1/rafraichir"))
    assert refused.json()["error"] == "contract_version_no_url"
    assert remote.read == []


@pytest.mark.parametrize(
    "url", ["http://[::1", "http://[foo]/x", "https://api..example.com/openapi.json"]
)
async def test_url_mal_formee_refus_nomme_jamais_500(space: ApiSpace, url: str) -> None:
    """Ticket d0290bb2 : la vraie lecture (sans doublure) refuse avant tout réseau."""
    for method, rest in (("post", "/versions/url/analyser"), ("put", "/versions/v1/url")):
        refused = await getattr(space.client, method)(_url(space, rest), json={"url": url})
        assert (refused.status_code, refused.json()["error"]) == (422, "contract_url_invalid")
    deposit = {"filename": "openapi.json", "content": _V1, "url": url}
    refused = await space.client.put(_url(space, "/versions/v1"), json=deposit)
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_version_url_invalid")
    assert not any(".version." in p for p in await _draft_paths(space))


async def test_depot_avec_identifiant_dans_l_url_refuse_rien_ecrit(space: ApiSpace) -> None:
    """Ticket 3ca21178 : l'identifiant serait écrit dans le manifeste, donc dans Git."""
    for url in ("https://jean:motdepasse@portail.exemple.test/o.json",
                "https://jean@portail.exemple.test/o.json"):  # fmt: skip
        deposit = {"filename": "openapi.json", "content": _V1, "url": url}
        refused = await space.client.put(_url(space, "/versions/v1"), json=deposit)
        assert (refused.status_code, refused.json()["error"]) == (
            422,
            "contract_version_url_invalid",
        )
        assert "motdepasse" not in refused.text
    assert not any(".version." in p for p in await _draft_paths(space))
