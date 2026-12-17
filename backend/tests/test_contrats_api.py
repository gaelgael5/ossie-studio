"""L'espace Contrats côté serveur (ticket docflow 872a2cd7) et ses capacités (ticket
68127c0e), epic « Contrats — espace Contrats et formats GraphQL / WSDL ».

Créer un contrat, y déposer une version (sans collecte : rien dans raw), lire sa
version, ajouter et rédiger des documents sans limite ; lecture seule sans
`contrats:write`, rien sans `contrats:read`.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from tests.conftest import create_plain_user, login
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, forge_symlink, make_api_space
from tests.test_contracts_graphql_wsdl import _SDL, _WSDL11

PASSWORD = "motdepasse-solide"

_OPENAPI = """openapi: 3.1.0
info:
  title: API Commandes
  version: 1.0.0
paths:
  /commandes:
    get:
      summary: Lister les commandes
      responses:
        '200':
          description: ok
"""


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def _create(space: ApiSpace, key: str, fmt: str) -> None:
    created = await space.client.post(
        _url(space), json={"key": key, "name": key, "format": fmt, "domain": "ventes"}
    )
    assert created.status_code == 201, created.text


async def test_creer_et_deposer_une_version_openapi(space: ApiSpace) -> None:
    """Critère 1 : rangé sous contrats/ctr-commandes/versions/, dans le brouillon,
    aucun schéma ajouté dans raw."""
    await _create(space, "CTR-COMMANDES", "openapi")
    analysis = await space.client.post(
        _url(space, "/CTR-COMMANDES/versions/analyser"),
        json={"filename": "openapi.yaml", "content": _OPENAPI},
    )
    body = analysis.json()
    # Ticket ac698745 : la version lue dans le fichier (info.version).
    assert (body["valid"], body["suggested_name"], body["replaces"]) == (True, "1.0.0", False)
    assert body["suggested_from"] == "file"
    assert (body["title"], body["operations"]) == ("API Commandes", 1)

    deposited = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v1"),
        json={"filename": "openapi.yaml", "content": _OPENAPI},
    )
    assert deposited.status_code == 200, deposited.text
    [version] = deposited.json()["versions"]
    assert (version["name"], version["origin"], version["available"]) == ("v1", "deposited", True)
    paths = await _draft_paths(space)
    assert "contrats/ventes.ctr-commandes.v1.version.yaml" in paths
    assert not any(p.startswith("sources/") for p in paths)

    shown = (await space.client.get(_url(space, "/CTR-COMMANDES/versions/v1"))).json()
    assert shown["text"] == _OPENAPI
    assert shown["readable"]["operations"][0]["summary"] == "Lister les commandes"
    # Redéposer la même version demande de confirmer le remplacement.
    again = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v1"),
        json={"filename": "openapi.yaml", "content": _OPENAPI},
    )
    assert (again.status_code, again.json()["error"]) == (409, "contract_version_taken")
    replaced = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v1"),
        json={"filename": "openapi.yaml", "content": _OPENAPI, "replace": True},
    )
    assert replaced.status_code == 200
    download = await space.client.get(_url(space, "/CTR-COMMANDES/versions/v1/telecharger"))
    assert download.content == _OPENAPI.encode()
    assert "ctr-commandes-v1.yaml" in download.headers["content-disposition"]

    listed = (await space.client.get(_url(space))).json()
    [item] = listed["contracts"]
    assert (item["key"], item["format"], item["versions_deposited"]) == (
        "CTR-COMMANDES",
        "openapi",
        1,
    )
    assert item["state"] == "created"
    # La dernière version, pour la vignette (08/12/2026).
    assert item["latest_version"] == "v1"
    assert item["latest_version_ref"] == "v1"


_SWAGGER_YAML = """swagger: '2.0'
info:
  title: API Articles
  version: 3.0.1
paths:
  /articles:
    post:
      consumes: [application/x-www-form-urlencoded]
      parameters:
        - {name: poids, in: formData, type: number, required: true}
      responses:
        '201':
          description: créé
          schema: {$ref: '#/definitions/Article'}
definitions:
  Article:
    type: object
    properties:
      poids: {type: number}
"""


async def test_deposer_un_swagger2_le_convertit_et_garde_l_original(space: ApiSpace) -> None:
    """Ticket 88b24cc4 (Gael, 05/12/2026) : un Swagger 2.0 déposé est converti en
    OpenAPI 3 ; le fichier reçu est gardé tel quel sous versions/swagger2/."""
    await _create(space, "CTR-ARTICLES", "openapi")
    body = (
        await space.client.post(
            _url(space, "/CTR-ARTICLES/versions/analyser"),
            json={"filename": "swagger.yaml", "content": _SWAGGER_YAML},
        )
    ).json()
    assert (body["valid"], body["detected_format"], body["converted_from"]) == (
        True,
        "openapi",
        "swagger-2.0",
    )
    assert (body["suggested_name"], body["schemas"], body["operations"]) == ("3.0.1", 1, 1)
    deposited = await space.client.put(
        _url(space, "/CTR-ARTICLES/versions/3.0.1"),
        json={"filename": "swagger.yaml", "content": _SWAGGER_YAML},
    )
    assert deposited.status_code == 200, deposited.text
    [version] = deposited.json()["versions"]
    assert (version["file"], version["original"], version["problems"]) == (
        "versions/3.0.1.yaml",
        "versions/swagger2/3.0.1.yaml",
        [],
    )
    paths = await _draft_paths(space)
    assert {
        "contrats/ventes.ctr-articles.3.0.1.version.yaml",
        "contrats/ventes.ctr-articles.3.0.1.swagger2.yaml",
    } <= paths
    read = (await space.client.get(_url(space, "/CTR-ARTICLES/versions/3.0.1"))).json()
    assert read["text"].startswith("openapi: 3.0.3")
    assert "requestBody" in read["text"] and read["readable"] is not None


async def test_deposer_un_sdl_graphql(space: ApiSpace) -> None:
    """Critère 2 : version proposée `v1`, texte brut affiché."""
    await _create(space, "CTR-ARTICLES", "graphql")
    analysis = await space.client.post(
        _url(space, "/CTR-ARTICLES/versions/analyser"),
        json={"filename": "schema.graphql", "content": _SDL},
    )
    assert analysis.json()["suggested_name"] == "v1"
    await space.client.put(
        _url(space, "/CTR-ARTICLES/versions/v1"),
        json={"filename": "schema.graphql", "content": _SDL},
    )
    shown = (await space.client.get(_url(space, "/CTR-ARTICLES/versions/v1"))).json()
    assert (shown["text"], shown["readable"]) == (_SDL, None)


async def test_deposer_un_autre_format_refuse(space: ApiSpace) -> None:
    """Critère 3 : refusé avec le message, rien n'est écrit."""
    await _create(space, "CTR-COMMANDES", "openapi")
    analysis = await space.client.post(
        _url(space, "/CTR-COMMANDES/versions/analyser"),
        json={"filename": "service.wsdl", "content": _WSDL11},
    )
    body = analysis.json()
    assert (body["valid"], body["detected_format"]) == (False, "wsdl")
    assert body["error"]["code"] == "contract_version_format_mismatch"
    refused = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v1"),
        json={"filename": "service.wsdl", "content": _WSDL11},
    )
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_version_format_mismatch",
    )
    assert not any("/versions/" in p for p in await _draft_paths(space))


async def test_documents_rediges_sans_limite(space: ApiSpace) -> None:
    """Critères 4 et 5 : `documents/authentification.md` écrit, listé dans le manifeste,
    relu à l'identique ; trois documents ou plus coexistent."""
    await _create(space, "CTR-COMMANDES", "openapi")
    for key in ("authentification", "erreurs", "quotas"):
        added = await space.client.post(
            _url(space, "/CTR-COMMANDES/documents"), json={"key": key, "subject": f"Sujet {key}"}
        )
        assert added.status_code == 201, added.text
    text = "# Authentification\n\nUn jeton **OAuth2** est requis.\n"
    written = await space.client.put(
        _url(space, "/CTR-COMMANDES/documents/authentification/texte"), json={"text": text}
    )
    assert written.status_code == 200
    assert [d["key"] for d in written.json()["document_list"]] == [
        "authentification",
        "erreurs",
        "quotas",
    ]
    read = (await space.client.get(_url(space, "/CTR-COMMANDES/documents/authentification"))).json()
    assert (read["text"], read["editable"], read["origin"]) == (text, True, "written")
    assert "contrats/ventes.ctr-commandes.authentification.document.md" in await _draft_paths(space)
    duplicate = await space.client.post(
        _url(space, "/CTR-COMMANDES/documents"), json={"key": "quotas", "subject": "Encore"}
    )
    assert duplicate.status_code == 409


async def test_document_marque_depuis_raw_en_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    """Le markdown se lit en base (ticket fe9b62bd) : la vue ne porte que le manifeste
    de la source."""
    await store_source_raw(app, space.space_id, "depot", {"docs/docs/README.md": "# Dépôt\n"})
    forge_edit(
        space,
        {
            "sources/depot/manifest.yaml": "slug: depot\ntype: git\n",
            "contrats/ventes.ctr-a.contrat.yaml": (
                "cle: CTR-A\nnom: A\nformat: openapi\ndocuments:\n"
                "- cle: readme\n  sujet: README\n  source: depot\n  chemin: docs/README.md\n"
            ),
        },
    )
    read = (await space.client.get(_url(space, "/CTR-A/documents/readme"))).json()
    assert (read["text"], read["editable"], read["origin"]) == ("# Dépôt\n", False, "raw")
    refused = await space.client.put(
        _url(space, "/CTR-A/documents/readme/texte"), json={"text": "x"}
    )
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_document_not_written")
    # Recollecté avec un autre contenu : l'écran suit la base.
    await store_source_raw(app, space.space_id, "depot", {"docs/docs/README.md": "# Dépôt v2\n"})
    read = (await space.client.get(_url(space, "/CTR-A/documents/readme"))).json()
    assert read["text"] == "# Dépôt v2\n"
    # Plus en base : signalé, non bloquant, le contrat reste lisible.
    await store_source_raw(app, space.space_id, "depot", {})
    detail = (await space.client.get(_url(space, "/CTR-A"))).json()
    assert "contract_document_raw_missing" in [p["code"] for p in detail["problems"]]


async def test_renommer_et_supprimer(space: ApiSpace) -> None:
    await _create(space, "CTR-A", "wsdl")
    renamed = await space.client.patch(_url(space, "/CTR-A"), json={"name": "Service A"})
    assert renamed.json()["name"] == "Service A"
    assert (await space.client.delete(_url(space, "/CTR-A"))).status_code == 204
    assert (await space.client.get(_url(space, "/CTR-A"))).status_code == 404
    duplicate_key = await space.client.post(
        _url(space),
        json={"key": "mauvaise clé", "name": "X", "format": "openapi", "domain": "ventes"},
    )
    assert (duplicate_key.status_code, duplicate_key.json()["error"]) == (
        422,
        "contract_key_invalid",
    )


async def test_description_ecrite_relue_et_retiree(space: ApiSpace) -> None:
    # Gael, 07/12/2026 : « sur les contrats il manque un champ pour la description ».
    await _create(space, "CTR-A", "openapi")
    assert (await space.client.get(_url(space, "/CTR-A"))).json()["description"] == ""
    text = "Les commandes en ligne.\n\n| Qui | Quoi |\n|---|---|\n| Catalogue | Vendre |"
    saved = await space.client.put(
        _url(space, "/CTR-A/description"), json={"description": f"  {text}\n"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["description"] == text
    listed = (await space.client.get(_url(space))).json()["contracts"]
    assert [c["description"] for c in listed if c["key"] == "CTR-A"] == [text]
    # Le reste du contrat ne bouge pas : le nom survit à la description, et inversement.
    await space.client.patch(_url(space, "/CTR-A"), json={"name": "API A"})
    detail = (await space.client.get(_url(space, "/CTR-A"))).json()
    assert (detail["name"], detail["description"]) == ("API A", text)
    cleared = await space.client.put(_url(space, "/CTR-A/description"), json={"description": ""})
    assert cleared.json()["description"] == ""


def test_description_absente_du_manifeste_si_vide() -> None:
    from ossie_studio.contrats.format import Contract, parse_contract

    assert "description" not in Contract(key="CTR-A", name="A", format="openapi").mapping()
    with_text = Contract(key="CTR-A", name="A", format="openapi", description="Texte")
    assert with_text.mapping()["description"] == "Texte"
    assert (
        parse_contract("cle: CTR-A\nnom: A\nformat: openapi\ndescription: 12\n").description == ""
    )


def test_capacites_au_catalogue() -> None:
    """Ticket 68127c0e : deux capacités, déclinables par espace."""
    assert {"contrats:read", "contrats:write"} <= ALL_CAPABILITIES
    assert {"contrats:read", "contrats:write"} <= SPACE_SCOPED
    # Ticket a5207031 : « Contrats : diffuser » (lien public), déclinable par espace ;
    # seul Administrateur l'a d'office (il a tout le catalogue).
    assert "contrats:share" in ALL_CAPABILITIES
    assert "contrats:share" in SPACE_SCOPED


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 68127c0e, critères 1 et 2 (côté serveur) : `contrats:read` seul lit ;
    sans `contrats:read`, l'API refuse."""
    await _create(space, "CTR-A", "openapi")
    forge_edit(
        space, {"contrats/ventes.ctr-a.contrat.yaml": "cle: CTR-A\nnom: A\nformat: openapi\n"}
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.get(_url(space, "/CTR-A"))).status_code == 200
        created = await reader.post(
            _url(space), json={"key": "CTR-B", "name": "B", "format": "wsdl", "domain": "ventes"}
        )
        assert created.status_code == 403
        deposit = await reader.put(_url(space, "/CTR-A/versions/v1"), json={"content": _OPENAPI})
        assert deposit.status_code == 403
        assert (await reader.delete(_url(space, "/CTR-A"))).status_code == 403
        # Supprimer un domaine est une écriture (Gael, 15/12/2026).
        assert (await reader.delete(_url(space, "/domaines/ventes"))).status_code == 403
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "cartographie:read"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
        assert (await outsider.get(_url(space, "/CTR-A"))).status_code == 403
    finally:
        await outsider.aclose()


# --- domaines (Gael, 07/12/2026) ------------------------------------------------------


async def test_domaine_obligatoire_slugifie_et_change(space: ApiSpace) -> None:
    """Le domaine est obligatoire à la création, saisi librement puis slugifié ; le changer
    renomme les fichiers du contrat ; la liste donne les domaines présents."""
    for empty in ("", "  ", "!!"):
        refused = await space.client.post(
            _url(space), json={"key": "CTR-A", "name": "A", "format": "openapi", "domain": empty}
        )
        assert (refused.status_code, refused.json()["error"]) == (422, "contract_domain_invalid")
    created = await space.client.post(
        _url(space),
        json={"key": "CTR-A", "name": "A", "format": "openapi", "domain": "Ventes en ligne"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["domain"] == "ventes-en-ligne"
    assert created.json()["path"] == "contrats/ventes-en-ligne.ctr-a.contrat.yaml"
    moved = await space.client.put(_url(space, "/CTR-A/domaine"), json={"domain": "Catalogue"})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["domain"], moved.json()["path"]) == (
        "catalogue",
        "contrats/catalogue.ctr-a.contrat.yaml",
    )
    paths = await _draft_paths(space)
    assert "contrats/catalogue.ctr-a.contrat.yaml" in paths
    assert "contrats/ventes-en-ligne.ctr-a.contrat.yaml" not in paths
    listed = (await space.client.get(_url(space))).json()
    # Le domaine quitté reste, avec son fichier et son libellé ; chacun a le sien (07/12/2026).
    assert listed["domains"] == [
        {"slug": "catalogue", "label": "Catalogue", "contracts": 1, "links": []},
        {"slug": "ventes-en-ligne", "label": "Ventes en ligne", "contracts": 0, "links": []},
    ]
    assert listed["contracts"][0]["domain_label"] == "Catalogue"
    assert [c["domain"] for c in listed["contracts"]] == ["catalogue"]
    refused = await space.client.put(_url(space, "/CTR-A/domaine"), json={"domain": ""})
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_domain_invalid")


# --- liens d'un domaine (Gael, 07/12/2026 : « référencer des liens URL ») -----------------


async def test_liens_d_un_domaine_ecrits_relus_et_refus(space: ApiSpace) -> None:
    await space.client.post(_url(space, "/domaines"), json={"label": "Ventes"})
    links = [
        {"label": "Portail développeur", "url": "https://dev.example.com/"},
        {"label": "", "url": "http://wiki.example.com/ventes"},
    ]
    saved = await space.client.put(_url(space, "/domaines/ventes/liens"), json={"links": links})
    assert saved.status_code == 200, saved.text
    expected = [
        {"label": "Portail développeur", "url": "https://dev.example.com/"},
        # Sans libellé, l'adresse en tient lieu.
        {"label": "http://wiki.example.com/ventes", "url": "http://wiki.example.com/ventes"},
    ]
    assert saved.json()["domain"]["links"] == expected
    listed = (await space.client.get(_url(space))).json()["domains"]
    assert listed == [{"slug": "ventes", "label": "Ventes", "contracts": 0, "links": expected}]
    # Un contrat créé ensuite dans le domaine ne touche pas au fichier : liens gardés.
    await _create(space, "CTR-A", "openapi")
    assert (await space.client.get(_url(space))).json()["domains"][0]["links"] == expected
    for url in ("javascript:alert(1)", "/relatif", "ftp://x.example.com", ""):
        refused = await space.client.put(
            _url(space, "/domaines/ventes/liens"), json={"links": [{"label": "x", "url": url}]}
        )
        assert (refused.status_code, refused.json()["error"]) == (
            422,
            "contract_domain_link_invalid",
        )
    unknown = await space.client.put(_url(space, "/domaines/inconnu/liens"), json={"links": []})
    assert (unknown.status_code, unknown.json()["error"]) == (404, "contract_domain_not_found")
    cleared = await space.client.put(_url(space, "/domaines/ventes/liens"), json={"links": []})
    assert cleared.json()["domain"]["links"] == []


async def test_liens_d_un_slug_de_fichier_de_contrat_refuses_manifeste_intact(
    space: ApiSpace,
) -> None:
    """Ticket 799adf87 : `ventes.api.contrat` nomme le manifeste du contrat `API` ;
    l'écriture des liens le remplaçait."""
    await _create(space, "API", "openapi")
    before = (await space.client.get(_url(space, "/API"))).json()
    body = {"links": [{"label": "Portail", "url": "https://dev.example.com"}]}
    for slug in ("ventes.api.contrat", "Ventes"):
        refused = await space.client.put(_url(space, f"/domaines/{slug}/liens"), json=body)
        assert (refused.status_code, refused.json()["error"]) == (404, "contract_domain_not_found")
    assert (await space.client.get(_url(space, "/API"))).json() == before


# --- domaines sans contrat, bouton « Nouveau domaine » (Gael, 07/12/2026) ----------------


async def test_nouveau_domaine_vide_liste_et_refus(space: ApiSpace) -> None:
    """Un domaine se crée sans contrat : son fichier `contrats/<domaine>.yaml` porte le
    libellé ; un libellé vide ou un domaine déjà pris est refusé."""
    created = await space.client.post(_url(space, "/domaines"), json={"label": "Paiement client"})
    assert created.status_code == 201, created.text
    assert created.json()["domain"] == {
        "slug": "paiement-client",
        "label": "Paiement client",
        "contracts": 0,
        "links": [],
    }
    assert "contrats/paiement-client.yaml" in await _draft_paths(space)
    listed = (await space.client.get(_url(space))).json()
    assert listed["domains"] == [
        {"slug": "paiement-client", "label": "Paiement client", "contracts": 0, "links": []}
    ]
    assert listed["contracts"] == [] and listed["problems"] == []
    for label, code, status in (
        ("  ", "contract_domain_invalid", 422),
        ("Paiement-Client", "contract_domain_taken", 409),
    ):
        refused = await space.client.post(_url(space, "/domaines"), json={"label": label})
        assert (refused.status_code, refused.json()["error"]) == (status, code)


async def test_contrat_range_dans_un_domaine_cree(space: ApiSpace) -> None:
    """Un contrat créé dans un domaine décrit garde son libellé ; un domaine utilisé par un
    contrat est pris, même avant d'avoir été créé par le bouton."""
    await space.client.post(_url(space, "/domaines"), json={"label": "Paiement client"})
    created = await space.client.post(
        _url(space),
        json={"key": "CTR-PAY", "name": "Pay", "format": "openapi", "domain": "paiement-client"},
    )
    assert created.status_code == 201, created.text
    assert (created.json()["domain"], created.json()["domain_label"]) == (
        "paiement-client",
        "Paiement client",
    )
    listed = (await space.client.get(_url(space))).json()
    assert listed["domains"] == [
        {"slug": "paiement-client", "label": "Paiement client", "contracts": 1, "links": []}
    ]
    await _create(space, "CTR-V", "openapi")
    refused = await space.client.post(_url(space, "/domaines"), json={"label": "Ventes"})
    assert (refused.status_code, refused.json()["error"]) == (409, "contract_domain_taken")


async def test_supprimer_un_domaine_vide(space: ApiSpace) -> None:
    """Gael, 15/12/2026 : « Je veux pouvoir supprimer un domaine vide ». Le fichier du
    domaine disparaît du brouillon ; un domaine qui range un contrat est refusé (409)
    jusqu'à ce que le contrat soit supprimé ; un domaine inconnu donne 404."""
    await space.client.post(_url(space, "/domaines"), json={"label": "Paiement client"})
    deleted = await space.client.delete(_url(space, "/domaines/paiement-client"))
    assert deleted.status_code == 204, deleted.text
    assert "contrats/paiement-client.yaml" not in await _draft_paths(space)
    assert (await space.client.get(_url(space))).json()["domains"] == []

    await _create(space, "CTR-V", "openapi")
    refused = await space.client.delete(_url(space, "/domaines/ventes"))
    assert (refused.status_code, refused.json()["error"]) == (409, "contract_domain_not_empty")
    assert [d["slug"] for d in (await space.client.get(_url(space))).json()["domains"]] == [
        "ventes"
    ]
    assert (await space.client.delete(_url(space, "/CTR-V"))).status_code == 204
    # Le contrat parti, son domaine reste listé (son fichier) et se supprime.
    assert [d["contracts"] for d in (await space.client.get(_url(space))).json()["domains"]] == [0]
    assert (await space.client.delete(_url(space, "/domaines/ventes"))).status_code == 204
    assert (await space.client.get(_url(space))).json()["domains"] == []

    unknown = await space.client.delete(_url(space, "/domaines/inconnu"))
    assert (unknown.status_code, unknown.json()["error"]) == (404, "contract_domain_not_found")


async def test_version_liee_a_un_fichier_du_serveur_jamais_rendue(
    space: ApiSpace, legacy_symlinks: None
) -> None:
    """Ticket 15e80eea, critère 1 : le fichier d'une version est, sur la forge, un lien
    symbolique vers un fichier du serveur. La version est indisponible — ni la fiche ni
    le téléchargement ne rendent la cible — et rien n'échoue en 500."""
    secret = space.tmp / "secret.env"
    secret.write_text("SECRET_DB_PASSWORD=hunter2\n")
    forge_edit(
        space,
        {
            "contrats/d.api.contrat.yaml": (
                "cle: API\nnom: Mon API\nformat: openapi\nversions:\n"
                "- version: v1\n  fichier: versions/v1.yaml\n"
            )
        },
    )
    forge_symlink(space, {"contrats/d.api.v1.version.yaml": str(secret)})
    for rest in ("/API/versions/v1", "/API/versions/v1/telecharger"):
        answer = await space.client.get(_url(space, rest))
        assert answer.status_code < 500, answer.text
        assert "hunter2" not in answer.text
        assert answer.json()["error"] == "contract_version_unavailable", answer.text


# --- Le serveur reste disponible pendant un calcul long (ticket cec00d29) ------------

# Durée simulée d'un calcul lourd (un contrat de quelques Mo) ; la boucle d'événements ne
# doit jamais rester prise plus de la moitié de ce temps.
_SLOW = 1.0


def _slowed[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    def slow(*args: P.args, **kwargs: P.kwargs) -> R:
        time.sleep(_SLOW)  # calcul bloquant, comme le chargement YAML qu'il simule
        return fn(*args, **kwargs)

    return slow


async def _longest_pause[R](request: Awaitable[R]) -> tuple[R, float]:
    """La réponse, et la plus longue pause de la boucle pendant la requête : une tâche
    voisine s'y réveille toutes les 10 ms, comme le ferait une autre requête."""
    gaps: list[float] = []
    done = asyncio.Event()

    async def tick() -> None:
        last = time.perf_counter()
        while not done.is_set():
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    ticker = asyncio.create_task(tick())
    try:
        response = await request
    finally:
        done.set()
        await ticker
    return response, max(gaps)


async def test_analyse_depot_et_fiche_ne_bloquent_pas_les_autres_requetes(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : pendant l'analyse, le dépôt et la lecture de la fiche, le reste du
    serveur répond ; le calcul ne tourne plus dans la boucle d'événements."""
    from ossie_studio.api import contrats as api
    from ossie_studio.contrats import operations

    await _create(space, "CTR-LENT", "openapi")
    body = {"filename": "openapi.yaml", "content": _OPENAPI}
    monkeypatch.setattr(api, "check_deposit", _slowed(api.check_deposit))
    analysed, pause = await _longest_pause(
        space.client.post(_url(space, "/CTR-LENT/versions/analyser"), json=body)
    )
    assert (analysed.status_code, analysed.json()["valid"]) == (200, True)
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant l'analyse"

    monkeypatch.setattr(api, "deposit_version", _slowed(api.deposit_version))
    deposited, pause = await _longest_pause(
        space.client.put(_url(space, "/CTR-LENT/versions/v1"), json=body)
    )
    assert deposited.status_code == 200, deposited.text
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant le dépôt"

    monkeypatch.setattr(operations, "file_operations", _slowed(operations.file_operations))
    shown, pause = await _longest_pause(space.client.get(_url(space, "/CTR-LENT")))
    assert shown.json()["operations"] == ["GET /commandes"]
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant la lecture de la fiche"


async def test_ecritures_simultanees_toujours_l_une_apres_l_autre(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 6 : l'écriture sortie de la boucle tient toujours le verrou de la vue —
    deux dépôts simultanés arrivent tous les deux dans le manifeste."""
    from ossie_studio.api import contrats as api

    await _create(space, "CTR-DEUX", "openapi")
    monkeypatch.setattr(api, "deposit_version", _slowed(api.deposit_version))
    body = {"filename": "openapi.yaml", "content": _OPENAPI}
    first, second = await asyncio.gather(
        space.client.put(_url(space, "/CTR-DEUX/versions/v1"), json=body),
        space.client.put(_url(space, "/CTR-DEUX/versions/v2"), json=body),
    )
    assert (first.status_code, second.status_code) == (200, 200), first.text + second.text
    shown = (await space.client.get(_url(space, "/CTR-DEUX"))).json()
    assert [v["name"] for v in shown["versions"]] == ["v1", "v2"]


def test_analyse_avant_depot_un_seul_chargement_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    """Critère 2 : un JSON reçu est rangé en YAML puis analysé une fois (le contrôle du
    dépôt, le nom proposé et le résumé chargeaient chacun le document)."""
    import yaml

    from ossie_studio.api.contrats import analysis_payload
    from ossie_studio.contrats.format import Contract

    document = {
        "openapi": "3.0.3",
        "info": {"title": "Un seul chargement", "version": "3.2.1"},
        "paths": {"/a": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    calls = [0]
    original = yaml.load

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(yaml, "load", counted)
    contract = Contract(key="API", name="x", format="openapi", domain="d")
    payload = analysis_payload(contract, "api.json", json.dumps(document).encode())
    assert (payload["valid"], payload["converted_to_yaml"]) == (True, True)
    assert (payload["suggested_name"], payload["operations"]) == ("3.2.1", 1)
    assert calls[0] == 1


def test_analyse_avant_depot_cas_limites() -> None:
    """Critère 5 : JSON illisible refusé et nommé ; YAML gardé tel quel ; au-delà de la
    limite de 5 Mo, refus avant tout calcul."""
    from ossie_studio.api.contrats import MAX_VERSION_BYTES, _checked, analysis_payload
    from ossie_studio.contrats.format import Contract
    from ossie_studio.errors import ApiError

    contract = Contract(key="API", name="x", format="openapi", domain="d")
    broken = analysis_payload(contract, "api.json", b'{"openapi": "3.0.1", "info": {')
    assert broken["valid"] is False
    assert broken["error"]["code"] in (  # type: ignore[index]
        "contract_version_malformed",
        "contract_version_format_mismatch",
    )
    kept = analysis_payload(contract, "api.yaml", _OPENAPI.encode())
    assert (kept["valid"], kept["converted_to_yaml"], kept["operations"]) == (True, False, 1)
    assert len(_checked("x" * MAX_VERSION_BYTES, MAX_VERSION_BYTES)) == MAX_VERSION_BYTES
    with pytest.raises(ApiError) as refused:
        _checked("x" * (MAX_VERSION_BYTES + 1), MAX_VERSION_BYTES)
    assert refused.value.code == "contract_file_too_large"
