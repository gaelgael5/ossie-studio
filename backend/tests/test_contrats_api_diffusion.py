"""Diffuser un contrat OpenAPI : page publique et PDF (ticket docflow 4fe25600, epic « Diffuser
un contrat d'API — page publique et PDF »).

L'exemple est abstrait et inventé : « Contrat d'API de test » (`CTR-API-TEST`), versions
publiées `1.0` (`GET /elements`, `POST /elements`) et `1.1` (ajoute `GET
/elements/{identifiant}`), objet `Element`, adresse `https://api.exemple.test/v1`, schéma
complémentaire `Evenement` (JSON Schema) rattaché à `POST /elements`. Publier, ici, c'est
pousser sur la branche de base de la forge (`forge_edit`), comme les autres tests de
l'état publié."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from html import unescape
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader

from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

KEY = "CTR-API-TEST"
PREFIX = "contrats/tests.ctr-api-test"
SECRET_EXAMPLE = "EXEMPLE_NON_DIFFUSE"

_HEAD = """openapi: 3.0.3
info:
  title: API de test
  version: {declared}
  description: "Les éléments de test. <script>alert(1)</script>
    ![logo](https://exemple.test/logo.png)"
servers:
- url: https://api.exemple.test/v1
paths:
  /elements:
    get:
      summary: Lister les éléments
      operationId: listerElements
      responses:
        '200':
          description: La liste des éléments.
          content:
            application/json:
              schema:
                type: array
                items: {{$ref: '#/components/schemas/Element'}}
              example: [{{identifiant: {secret}, libelle: x}}]
    post:
      summary: Créer un élément
      operationId: creerElement
      requestBody:
        required: true
        content:
          application/json:
            schema: {{$ref: '#/components/schemas/Element'}}
      responses:
        '201': {{description: L'élément créé.}}
"""
_ONE = """  /elements/{identifiant}:
    get:
      summary: Lire un élément
      parameters:
      - name: identifiant
        in: path
        required: true
        schema: {type: string}
      responses:
        '200':
          description: L'élément.
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Element'}
"""
_DELETE = """    delete:
      summary: Supprimer un élément
      responses:
        '204': {description: Supprimé.}
"""
_TAIL = """components:
  schemas:
    Element:
      type: object
      required: [identifiant]
      properties:
        identifiant: {type: string, description: Identifiant de l'élément.}
        libelle: {type: string}
"""


def _api(declared: str, *, one: bool, delete: bool = False) -> str:
    head = _HEAD.format(declared=declared, secret=SECRET_EXAMPLE)
    return head + (_ONE if one else "") + (_DELETE if delete else "") + _TAIL


V10 = _api("1.0.0", one=False)
V11 = _api("1.1.0", one=True)


def _manifest(updated_11: str = "2026-12-09T08:30:00Z", extra: str = "") -> str:
    return f"""cle: {KEY}
nom: Contrat d'API de test
format: openapi
description: Les échanges d'éléments entre la Partie A et la Partie B.
versions:
- version: '1.0'
  fichier: versions/1.0.yaml
  mis_a_jour_le: '2026-12-01T10:00:00Z'
- version: '1.1'
  fichier: versions/1.1.yaml
  mis_a_jour_le: '{updated_11}'
{extra}schemas:
- cle: evenement
  nom: Evenement
  operation: POST /elements
  format: json-schema
  reconnaissance: le champ type vaut EVENEMENT
  versions:
  - version: '1.0'
    fichier: schemas/evenement/1.0.json
"""


_EVENT = '{"type": "object", "properties": {"type": {"const": "EVENEMENT"}}}\n'


def _published() -> dict[str, str | None]:
    return {
        f"{PREFIX}.contrat.yaml": _manifest(),
        f"{PREFIX}.1.0.version.yaml": V10,
        f"{PREFIX}.1.1.version.yaml": V11,
        f"{PREFIX}.evenement.1.0.schema.json": _EVENT,
    }


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Any) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, _published())
    return sp


@pytest.fixture
async def anonymous(app: FastAPI) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def _share(space: ApiSpace) -> str:
    response = await space.client.post(f"{space.base}/contrats/{KEY}/diffusion")
    assert response.status_code == 201, response.text
    path: str = response.json()["link"]["path"]
    return path


def _text(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def _fiche_pdf(space: ApiSpace, name: str) -> str:
    return f"{space.base}/contrats/{KEY}/versions/{name}/pdf"


def _assert_nothing_withheld_shown(text: str) -> None:
    """Critère 4 : ni texte brut, ni fichier d'origine, ni relations Flux, ni exemples."""
    for withheld in ("openapi: 3.0.3", "$ref", "components:", SECRET_EXAMPLE, "Flux",
                     "/telecharger", "fichier d'origine"):  # fmt: skip
        assert withheld not in text, withheld


# --- Critères 1, 2, 4 et 9 : le lien ouvre la version publiée, sans compte -------------------


async def test_contrat_openapi_diffuse_sans_compte(space: ApiSpace, anonymous: AsyncClient) -> None:
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    assert detail["shareable"] is True
    path = await _share(space)

    page = await anonymous.get(path)
    assert page.status_code == 200
    html = unescape(page.text)
    for shown in ("Contrat d'API de test", "Version 1.1", "09/12/2026", "API de test", "1.1.0",
                  "https://api.exemple.test/v1", "Cette API sait faire 3 choses.",
                  "Ce que tu donnes", "Ce que tu reçois", "Identifiant de l'élément.",
                  "JSON Schema", "le champ type vaut EVENEMENT"):  # fmt: skip
        assert shown in html, shown
    # Les trois actions, dans l'ordre du contrat ; le schéma complémentaire sous POST.
    listing, create = html.index("Lister les éléments"), html.index("Créer un élément")
    read = html.index("Lire un élément")
    assert listing < create < html.index("Evenement") < read
    assert "/elements/{identifiant}" in html
    assert 'id="objet-1"' in page.text and "Element" in html
    _assert_nothing_withheld_shown(html)
    # Critère 9 : le HTML d'une description reste du texte, l'image n'est pas demandée.
    assert "<script" not in page.text and "&lt;script&gt;alert(1)" in page.text
    assert "<img" not in page.text and "exemple.test/logo.png" not in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-robots-tag"] == "noindex, nofollow"

    older = await anonymous.get(path, params={"version": "1.0"})
    assert older.status_code == 200
    old_html = unescape(older.text)
    assert "Version 1.0" in old_html and "Cette API sait faire 2 choses." in old_html
    assert "Lire un élément" not in old_html and "/elements/{identifiant}" not in old_html
    pdf = await anonymous.get(f"{path}/pdf", params={"version": "1.0"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == 'attachment; filename="ctr-api-test-1.0.pdf"'
    text = _text(pdf.content)
    for shown in ("Version 1.0", "Lister les éléments", "Créer un élément", "Evenement",
                  "https://api.exemple.test/v1", "Identifiant de l'élément."):  # fmt: skip
        assert shown in text, shown
    assert "Lire un élément" not in text and "Brouillon" not in text
    _assert_nothing_withheld_shown(text)


# --- Critère 3 : un lecteur télécharge le PDF de chaque version depuis la fiche ---------------


async def test_pdf_de_la_fiche_pour_un_lecteur(app: FastAPI, space: ApiSpace) -> None:
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    try:
        response = await reader.get(_fiche_pdf(space, "1.1"))
        assert response.status_code == 200, response.text
        text = _text(response.content)
        for shown in ("Version 1.1", "Lister les éléments", "Créer un élément",
                      "Lire un élément", "Evenement", "Element", "09/12/2026"):  # fmt: skip
            assert shown in text, shown
        assert "Brouillon" not in text
        _assert_nothing_withheld_shown(text)
        assert (await reader.get(_fiche_pdf(space, "1.0"))).status_code == 200
    finally:
        await reader.aclose()


# --- Critère 5 : un dépôt en brouillon ne se voit pas ; publié, sa date change ----------------


def _day(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%d/%m/%Y")


async def test_redepot_en_brouillon_puis_publication(
    space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = await _share(space)
    changed = _api("1.1.0", one=True, delete=True)
    deposit = await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/1.1",
        json={"filename": "api.yaml", "content": changed, "replace": True},
    )
    assert deposit.status_code == 200, deposit.text
    shown = unescape((await anonymous.get(path)).text)
    assert "Supprimer un élément" not in shown and "09/12/2026" in shown

    # Dans le brouillon : la date de la 1.1 suit le dépôt, celle de la 1.0 ne bouge pas.
    versions = {
        v["name"]: v["updated_at"]
        for v in (await space.client.get(f"{space.base}/contrats/{KEY}")).json()["versions"]
    }
    assert versions["1.0"] == "2026-12-01T10:00:00Z"
    assert versions["1.1"] != "2026-12-09T08:30:00Z"
    draft_pdf = _text((await space.client.get(_fiche_pdf(space, "1.1"))).content)
    assert "Supprimer un élément" in draft_pdf and "Brouillon" in draft_pdf
    # Le même fichier redéposé : la version n'a pas changé, sa date non plus.
    again = await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/1.1",
        json={"filename": "api.yaml", "content": changed, "replace": True},
    )
    assert again.status_code == 200, again.text
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    assert {v["name"]: v["updated_at"] for v in detail["versions"]} == versions

    # Publié : le nouveau contenu et la nouvelle date ; la 1.0 garde la sienne.
    forge_edit(
        space,
        {
            f"{PREFIX}.contrat.yaml": _manifest(updated_11=versions["1.1"]),
            f"{PREFIX}.1.1.version.yaml": changed,
        },
    )
    published = unescape((await anonymous.get(path)).text)
    assert "Supprimer un élément" in published
    assert f"Mise à jour le</th><td>{_day(versions['1.1'])}" in published
    older = unescape((await anonymous.get(path, params={"version": "1.0"})).text)
    assert "Mise à jour le</th><td>01/12/2026" in older


# --- Critère 6 : une version marquée depuis raw, datée de sa collecte -------------------------

_RAW_API = _api("2.0.0", one=True).replace("Lister les éléments", "Lister les éléments (raw)")


async def test_version_marquee_depuis_raw(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    extra = "- version: '2.0'\n  source: depot\n  chemin: api/openapi.yaml\n"
    manifest = _manifest().replace("schemas:\n", extra + "schemas:\n", 1)
    forge_edit(space, {f"{PREFIX}.contrat.yaml": manifest, **source_manifest("depot")})
    await store_source_raw(
        app, space.space_id, "depot", raw_copies({"api/openapi.yaml": ("openapi", _RAW_API)})
    )
    path = await _share(space)
    today = datetime.now(UTC).strftime("%d/%m/%Y")

    page = await anonymous.get(path)  # la dernière version : 2.0
    html = unescape(page.text)
    assert page.status_code == 200 and "Version 2.0" in html
    assert "Lister les éléments (raw)" in html and "2.0.0" in html
    assert f"Mise à jour le</th><td>{today}" in html
    pdf = await anonymous.get(f"{path}/pdf", params={"version": "2.0"})
    assert pdf.status_code == 200 and "Lister les éléments (raw)" in _text(pdf.content)
    fiche = await space.client.get(_fiche_pdf(space, "2.0"))
    assert fiche.status_code == 200 and today in _text(fiche.content)

    # La copie disparue (source vidée) : la page le dit pour cette version, sans erreur.
    await store_source_raw(app, space.space_id, "depot", {})
    gone = await anonymous.get(path, params={"version": "2.0"})
    assert gone.status_code == 200
    assert "Cette version ne peut pas être affichée" in unescape(gone.text)
    assert "Télécharger le PDF" not in gone.text
    redirected = await anonymous.get(f"{path}/pdf", params={"version": "2.0"})
    assert redirected.status_code == 303
    assert redirected.headers["location"] == f"{path}?version=2.0"
    other = await anonymous.get(path, params={"version": "1.1"})
    assert other.status_code == 200 and "Lire un élément" in unescape(other.text)


# --- Critère 7 : une version Swagger 2.0 se rend depuis sa conversion OpenAPI 3 ---------------

_SWAGGER = (
    '{"swagger": "2.0", "info": {"title": "API convertie", "version": "3.0.0"}, '
    '"host": "api.exemple.test", "basePath": "/v3", '
    '"paths": {"/elements": {"post": {"summary": "Créer depuis Swagger", '
    '"parameters": [{"name": "e", "in": "body", "schema": {"$ref": "#/definitions/Element"}}], '
    '"responses": {"200": {"description": "ok"}}}}}, '
    '"definitions": {"Element": {"type": "object", '
    '"properties": {"identifiant": {"type": "string"}}}}}'
)


async def test_version_swagger_convertie(space: ApiSpace) -> None:
    deposit = await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/3.0",
        json={"filename": "swagger.json", "content": _SWAGGER},
    )
    assert deposit.status_code == 200, deposit.text
    response = await space.client.get(_fiche_pdf(space, "3.0"))
    assert response.status_code == 200, response.text
    text = _text(response.content)
    for shown in ("API convertie", "Créer depuis Swagger", "https://api.exemple.test/v3",
                  "Le paquet envoyé", "identifiant", "Brouillon"):  # fmt: skip
        assert shown in text, shown
    assert '"swagger"' not in text


# --- Critère 8 : une version illisible le dit, sans PDF ; les autres restent lisibles ---------


async def test_version_illisible(space: ApiSpace, anonymous: AsyncClient) -> None:
    extra = "- version: '1.2'\n  fichier: versions/1.2.yaml\n"
    forge_edit(
        space,
        {
            f"{PREFIX}.contrat.yaml": _manifest().replace("schemas:\n", extra + "schemas:\n", 1),
            f"{PREFIX}.1.2.version.yaml": "openapi: 3.0.3\ninfo: [\n",
        },
    )
    path = await _share(space)
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    broken = next(v for v in detail["versions"] if v["name"] == "1.2")
    assert broken["problems"]  # la fiche ne propose pas son PDF
    refused = await space.client.get(_fiche_pdf(space, "1.2"))
    assert refused.status_code == 422

    page = await anonymous.get(path)  # la dernière version : 1.2
    assert page.status_code == 200
    html = unescape(page.text)
    assert "Version 1.2" in html and "Cette version ne peut pas être affichée" in html
    assert "Télécharger le PDF" not in html
    for technical in ("yaml_invalid", "contract_version", "Traceback", "info: ["):
        assert technical not in html, technical
    redirected = await anonymous.get(f"{path}/pdf", params={"version": "1.2"})
    assert redirected.status_code == 303
    assert redirected.headers["location"] == f"{path}?version=1.2"

    readable = await anonymous.get(path, params={"version": "1.1"})
    assert readable.status_code == 200 and "Lire un élément" in unescape(readable.text)
    assert (await anonymous.get(f"{path}/pdf", params={"version": "1.1"})).status_code == 200
