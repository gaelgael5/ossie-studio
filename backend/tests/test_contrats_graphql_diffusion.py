"""Diffuser un contrat GraphQL : lecture facile dans la fiche, page publique et PDF (ticket
docflow 9a218c2b, epic « Diffuser un contrat d'API — page publique et PDF »).

L'exemple est abstrait et inventé : « Contrat GraphQL de test » (`CTR-GQL-TEST`), versions
publiées `1.0` (`Query.elements`, `Mutation.creerElement`, types `Element`, `Statut`,
`ElementEntree`) et `1.1` (ajoute `Subscription.elementCree`) ; la `1.0` existe aussi en
introspection JSON (`1.0-introspection`). Schéma complémentaire `Evenement` (JSON Schema)
rattaché à `Mutation.creerElement`. Publier, ici, c'est pousser sur la branche de base de la
forge (`forge_edit`), comme les autres tests de l'état publié."""

from __future__ import annotations

import io
import json
from html import unescape
from typing import Any

import pytest
from fastapi import FastAPI
from graphql import build_ast_schema, introspection_from_schema, parse
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader

from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

KEY = "CTR-GQL-TEST"
PREFIX = "contrats/tests.ctr-gql-test"

V10 = '''"""Les éléments de test. <script>alert(1)</script> ![logo](https://exemple.test/logo.png)"""
type Query {
  "Liste les éléments."
  elements(filtre: String): [Element!]!
}

type Mutation {
  creerElement(entree: ElementEntree!): Element
}

"""Un élément **simple**."""
type Element {
  "Identifiant de l'élément."
  identifiant: ID!
  libelle: String
  statut: Statut
}

enum Statut { ACTIF INACTIF }

input ElementEntree { libelle: String! }
'''
V11 = (
    V10
    + """
type Subscription {
  "Prévient à chaque élément créé."
  elementCree: Element!
}
"""
)
# Ce que le fichier contient et que la lecture ne montre jamais tel quel.
SDL_TEXT = "type Query {"


def _introspection(sdl: str) -> str:
    return json.dumps({"data": introspection_from_schema(build_ast_schema(parse(sdl)))})


def _manifest(extra: str = "") -> str:
    return f"""cle: {KEY}
nom: Contrat GraphQL de test
format: graphql
description: Les échanges d'éléments entre la Partie A et la Partie B.
versions:
- version: '1.0'
  fichier: versions/1.0.graphql
  mis_a_jour_le: '2026-12-01T10:00:00Z'
- version: '1.1'
  fichier: versions/1.1.graphql
  mis_a_jour_le: '2026-12-09T08:30:00Z'
{extra}schemas:
- cle: evenement
  nom: Evenement
  operation: Mutation.creerElement
  format: json-schema
  reconnaissance: le champ type vaut EVENEMENT
  versions:
  - version: '1.0'
    fichier: schemas/evenement/1.0.json
"""


_EVENT = '{"type": "object", "properties": {"type": {"const": "EVENEMENT"}}}\n'


def _published(extra: str = "", files: dict[str, str] | None = None) -> dict[str, str | None]:
    return {
        f"{PREFIX}.contrat.yaml": _manifest(extra),
        f"{PREFIX}.1.0.version.graphql": V10,
        f"{PREFIX}.1.1.version.graphql": V11,
        f"{PREFIX}.evenement.1.0.schema.json": _EVENT,
        **(files or {}),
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
    """Critère 8 : ni texte brut, ni fichier d'origine, ni relations Flux, ni exemples."""
    for withheld in (SDL_TEXT, "__schema", "Flux", "/telecharger", "fichier d'origine"):
        assert withheld not in text, withheld


# --- Critère 1 : la fiche sert la lecture facile, le texte reste ------------------------------


async def test_fiche_lecture_facile(space: ApiSpace) -> None:
    response = await space.client.get(f"{space.base}/contrats/{KEY}/versions/1.0")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["readable_error"] is None and SDL_TEXT in body["text"]
    view = body["view"]
    assert view["kind"] == "graphql"
    assert [(r["root"], [o["label"] for o in r["operations"]]) for r in view["roots"]] == [
        ("query", ["Query.elements"]),
        ("mutation", ["Mutation.creerElement"]),
    ]
    elements = view["roots"][0]["operations"][0]
    assert elements["type"] == {
        "before": "[", "name": "Element", "after": "!]!", "anchor": "gql-type-Element",
        "undescribed": False,
    }  # fmt: skip
    assert elements["arguments"][0]["name"] == "filtre"
    types = {t["name"]: t for t in view["types"]}
    assert list(types) == ["Element", "ElementEntree", "Statut"]
    assert types["Element"]["anchor"] == "gql-type-Element"
    assert types["Statut"]["values"] == ["ACTIF", "INACTIF"]
    assert "<strong>simple</strong>" in types["Element"]["description"]


# --- Critère 2 : le lien ouvre la 1.1 ; la 1.0 n'a pas elementCree ; même contenu en PDF ------


async def test_contrat_graphql_diffuse_sans_compte(space: ApiSpace, anonymous: AsyncClient) -> None:
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    assert detail["shareable"] is True
    path = await _share(space)

    page = await anonymous.get(path)
    assert page.status_code == 200
    html = unescape(page.text)
    for shown in ("Contrat GraphQL de test", "Version 1.1", "09/12/2026", "Le schéma GraphQL",
                  "Ce schéma propose 3 opérations", "elements", "creerElement", "elementCree",
                  "Prévient à chaque élément créé.", "ElementEntree",
                  "Identifiant de l'élément.", "ACTIF", "INACTIF", "Evenement",
                  "le champ type vaut EVENEMENT"):  # fmt: skip
        assert shown in html, shown
    # Les types s'écrivent comme en GraphQL ; critère 9 : leurs liens restent dans la page.
    assert '[<a href="#gql-type-Element">Element</a>!]!' in page.text
    assert 'id="gql-type-Element"' in page.text
    hrefs = [part.split('"', 1)[0] for part in page.text.split('href="')[1:]]
    assert hrefs and all(h.startswith((path, "#")) for h in hrefs)
    assert all(f'id="{h[1:]}"' in page.text for h in hrefs if h.startswith("#"))
    # Le schéma complémentaire sous son opération, avant les types.
    assert html.index("creerElement") < html.index("Evenement") < html.index("Les types du schéma")
    _assert_nothing_withheld_shown(html)
    # Critère 5 : le HTML d'une description reste du texte, l'image n'est pas demandée.
    assert "<script" not in page.text and "&lt;script&gt;alert(1)" in page.text
    assert "<img" not in page.text and "exemple.test/logo.png" not in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]

    older = await anonymous.get(path, params={"version": "1.0"})
    assert older.status_code == 200
    old_html = unescape(older.text)
    assert "Version 1.0" in old_html and "Ce schéma propose 2 opérations" in old_html
    assert "elementCree" not in old_html and "Abonnements — être prévenu" not in old_html

    for name, present, absent in (
        ("1.1", "elementCree", None),
        ("1.0", "creerElement", "elementCree"),
    ):
        pdf = await anonymous.get(f"{path}/pdf", params={"version": name})
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert (
            pdf.headers["content-disposition"] == f'attachment; filename="ctr-gql-test-{name}.pdf"'
        )
        text = _text(pdf.content)
        for shown in (f"Version {name}", "elements", present, "Element", "Statut", "ACTIF",
                      "ElementEntree", "Evenement", "Identifiant de l'élément."):  # fmt: skip
            assert shown in text, shown
        assert absent is None or absent not in text
        assert "Brouillon" not in text
        _assert_nothing_withheld_shown(text)


async def test_pdf_de_la_fiche_pour_un_lecteur(app: FastAPI, space: ApiSpace) -> None:
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    try:
        response = await reader.get(_fiche_pdf(space, "1.1"))
        assert response.status_code == 200, response.text
        text = _text(response.content)
        for shown in ("Version 1.1", "elementCree", "creerElement", "Evenement", "09/12/2026"):
            assert shown in text, shown
        _assert_nothing_withheld_shown(text)
    finally:
        await reader.aclose()


# --- Critère 3 : l'introspection donne la même lecture que le SDL -----------------------------


async def test_introspection_meme_lecture(space: ApiSpace, anonymous: AsyncClient) -> None:
    extra = "- version: '1.0-introspection'\n  fichier: versions/1.0-introspection.json\n"
    forge_edit(
        space,
        _published(extra, {f"{PREFIX}.1.0-introspection.version.json": _introspection(V10)}),
    )
    base = f"{space.base}/contrats/{KEY}/versions"
    sdl = (await space.client.get(f"{base}/1.0")).json()
    introspected = (await space.client.get(f"{base}/1.0-introspection")).json()
    assert introspected["readable_error"] is None
    assert introspected["view"] == sdl["view"]

    path = await _share(space)
    page = unescape((await anonymous.get(path, params={"version": "1.0-introspection"})).text)
    for shown in ("Ce schéma propose 2 opérations", "creerElement", "ElementEntree", "INACTIF"):
        assert shown in page, shown
    _assert_nothing_withheld_shown(page)
    pdf = await anonymous.get(f"{path}/pdf", params={"version": "1.0-introspection"})
    assert pdf.status_code == 200 and "creerElement" in _text(pdf.content)


# --- Critère 7 : une version illisible le dit, sans PDF ; les autres restent lisibles ---------


async def test_version_illisible(space: ApiSpace, anonymous: AsyncClient) -> None:
    extra = "- version: '1.2'\n  fichier: versions/1.2.graphql\n"
    forge_edit(space, _published(extra, {f"{PREFIX}.1.2.version.graphql": "type Query {\n"}))

    # La fiche : la lecture facile dit que le fichier ne se lit pas, le texte reste servi.
    version = await space.client.get(f"{space.base}/contrats/{KEY}/versions/1.2")
    assert version.status_code == 200, version.text
    body = version.json()
    assert body["view"] is None and body["readable_error"]
    assert body["text"] == "type Query {\n"
    refused = await space.client.get(_fiche_pdf(space, "1.2"))
    assert refused.status_code == 422
    assert refused.json()["error"] == "contract_version_content_unreadable"

    path = await _share(space)
    page = await anonymous.get(path)  # la dernière version : 1.2
    assert page.status_code == 200
    html = unescape(page.text)
    assert "Version 1.2" in html and "Cette version ne peut pas être affichée" in html
    assert "Télécharger le PDF" not in html
    for technical in ("Syntax Error", "contract_version", "Traceback", "type Query {"):
        assert technical not in html, technical
    redirected = await anonymous.get(f"{path}/pdf", params={"version": "1.2"})
    assert redirected.status_code == 303
    assert redirected.headers["location"] == f"{path}?version=1.2"

    readable = await anonymous.get(path, params={"version": "1.1"})
    assert readable.status_code == 200 and "elementCree" in unescape(readable.text)
