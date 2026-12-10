"""Diffuser un contrat WSDL : lecture facile dans la fiche, page publique et PDF (ticket
docflow 48c488ed, epic « Diffuser un contrat d'API — page publique et PDF »).

L'exemple est abstrait et inventé : « Contrat SOAP de test » (`CTR-SOAP-TEST`), versions
publiées `1.0` (service `ServiceElements` à `https://soap.exemple.test/elements`,
opérations `LireElement` et `CreerElement`, types `Element` et `StatutElement`) et `1.1`
(ajoute `SupprimerElement`). Schéma complémentaire `Evenement` (JSON Schema) rattaché à
`CreerElement`. Publier, ici, c'est pousser sur la branche de base de la forge
(`forge_edit`), comme les autres tests de l'état publié."""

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
from tests.test_contrats_pdf_wsdl import WSDL_10, WSDL_11

KEY = "CTR-SOAP-TEST"
PREFIX = "contrats/tests.ctr-soap-test"
# Ce que le fichier contient et que la lecture ne montre jamais tel quel.
XML_TEXT = "<wsdl:definitions"


def _manifest(extra: str = "") -> str:
    return f"""cle: {KEY}
nom: Contrat SOAP de test
format: wsdl
description: Les échanges d'éléments entre la Partie A et la Partie B.
versions:
- version: '1.0'
  fichier: versions/1.0.wsdl
  mis_a_jour_le: '2026-12-01T10:00:00Z'
- version: '1.1'
  fichier: versions/1.1.wsdl
  mis_a_jour_le: '2026-12-09T08:30:00Z'
{extra}schemas:
- cle: evenement
  nom: Evenement
  operation: CreerElement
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
        f"{PREFIX}.1.0.version.wsdl": WSDL_10,
        f"{PREFIX}.1.1.version.wsdl": WSDL_11,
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
    for withheld in (XML_TEXT, "xs:complexType", "Flux", "/telecharger", "fichier d'origine"):
        assert withheld not in text, withheld


# --- Critère 1 : la fiche sert la lecture facile, le texte reste ------------------------------


async def test_fiche_lecture_facile(space: ApiSpace) -> None:
    response = await space.client.get(f"{space.base}/contrats/{KEY}/versions/1.0")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["readable_error"] is None and XML_TEXT in body["text"]
    view = body["view"]
    assert view["kind"] == "wsdl"
    assert view["services"][0]["ports"][0]["address"] == "https://soap.exemple.test/elements"
    (interface,) = view["interfaces"]
    assert [o["label"] for o in interface["operations"]] == ["LireElement", "CreerElement"]
    lire = interface["operations"][0]
    assert lire["input"]["parts"][0]["type"]["name"] == "LireElementRequete"
    assert lire["output"]["parts"][0]["type"]["name"] == "LireElementReponse"
    assert lire["faults"][0]["name"] == "ErreurElement"
    types = {t["name"]: t for t in view["types"]}
    assert types["Element"]["anchor"] == "wsdl-type-Element"
    assert [(f["name"], f["required"]) for f in types["Element"]["fields"]] == [
        ("identifiant", True),
        ("libelle", False),
        ("statut", True),
    ]
    assert types["StatutElement"]["restriction"]["values"] == ["ACTIF", "INACTIF"]


# --- Critère 2 : le lien ouvre la 1.1 ; la 1.0 n'a pas SupprimerElement ; même contenu en PDF -


async def test_contrat_wsdl_diffuse_sans_compte(space: ApiSpace, anonymous: AsyncClient) -> None:
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    assert detail["shareable"] is True
    path = await _share(space)

    page = await anonymous.get(path)
    assert page.status_code == 200
    html = unescape(page.text)
    for shown in ("Contrat SOAP de test", "Version 1.1", "09/12/2026", "Le contrat WSDL",
                  "Ce contrat propose 3 opérations.", "ServiceElements",
                  "https://soap.exemple.test/elements", "SOAP 1.1", "LireElement",
                  "CreerElement", "SupprimerElement", "Les erreurs possibles", "ErreurElement",
                  "Identifiant de l'élément.", "ACTIF", "INACTIF", "Evenement",
                  "le champ type vaut EVENEMENT"):  # fmt: skip
        assert shown in html, shown
    # Critère 9 : les liens vers les types restent dans la page, et trouvent leur cible.
    assert '<a href="#wsdl-type-Element">Element</a>' in page.text
    hrefs = [part.split('"', 1)[0] for part in page.text.split('href="')[1:]]
    assert hrefs and all(h.startswith((path, "#")) for h in hrefs)
    assert all(f'id="{h[1:]}"' in page.text for h in hrefs if h.startswith("#"))
    # Le schéma complémentaire sous son opération, avant les types.
    create = html.index("CreerElement</span>")
    assert create < html.index("Evenement") < html.index("Les types du contrat")
    _assert_nothing_withheld_shown(html)
    # Critère 5 : la documentation reste du texte, l'image n'est pas demandée.
    assert "<script" not in page.text and "&lt;script&gt;alert(1)" in page.text
    assert "<img" not in page.text and "exemple.test/logo.png" not in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]

    older = await anonymous.get(path, params={"version": "1.0"})
    assert older.status_code == 200
    old_html = unescape(older.text)
    assert "Version 1.0" in old_html and "Ce contrat propose 2 opérations." in old_html
    assert "SupprimerElement" not in old_html

    for name, absent in (("1.1", None), ("1.0", "SupprimerElement")):
        pdf = await anonymous.get(f"{path}/pdf", params={"version": name})
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        disposition = f'attachment; filename="ctr-soap-test-{name}.pdf"'
        assert pdf.headers["content-disposition"] == disposition
        text = _text(pdf.content)
        for shown in (f"Version {name}", "ServiceElements", "https://soap.exemple.test/elements",
                      "LireElement", "CreerElement", "ErreurElement", "Element",
                      "StatutElement", "ACTIF", "Evenement",
                      "Identifiant de l'élément."):  # fmt: skip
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
        for shown in ("Version 1.1", "SupprimerElement", "LireElement", "Evenement", "09/12/2026"):
            assert shown in text, shown
        _assert_nothing_withheld_shown(text)
    finally:
        await reader.aclose()


# --- Une version marquée depuis raw se lit dans la copie de la collecte -----------------------


async def test_version_marquee_depuis_raw(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    extra = "- version: '2.0'\n  source: depot\n  chemin: api/service.wsdl\n"
    forge_edit(space, {f"{PREFIX}.contrat.yaml": _manifest(extra), **source_manifest("depot")})
    raw_wsdl = WSDL_11.replace("SupprimerElement", "ArchiverElement")
    await store_source_raw(
        app, space.space_id, "depot", raw_copies({"api/service.wsdl": ("wsdl", raw_wsdl)})
    )
    path = await _share(space)
    today = datetime.now(UTC).strftime("%d/%m/%Y")
    html = unescape((await anonymous.get(path)).text)  # la dernière version : 2.0
    assert "Version 2.0" in html and "ArchiverElement" in html
    assert f"Mise à jour le</th><td>{today}" in html
    pdf = await anonymous.get(f"{path}/pdf", params={"version": "2.0"})
    assert pdf.status_code == 200 and "ArchiverElement" in _text(pdf.content)
    version = await space.client.get(f"{space.base}/contrats/{KEY}/versions/2.0")
    assert version.status_code == 200, version.text
    operations = version.json()["view"]["interfaces"][0]["operations"]
    assert [o["name"] for o in operations][-1] == "ArchiverElement"


# --- Critère 7 : une version illisible le dit, sans PDF ; les autres restent lisibles ---------


async def test_version_illisible(space: ApiSpace, anonymous: AsyncClient) -> None:
    extra = "- version: '1.2'\n  fichier: versions/1.2.wsdl\n"
    broken = '<wsdl:definitions xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/">\n'
    forge_edit(space, _published(extra, {f"{PREFIX}.1.2.version.wsdl": broken}))

    # La fiche : la lecture facile dit que le fichier ne se lit pas, le texte reste servi.
    version = await space.client.get(f"{space.base}/contrats/{KEY}/versions/1.2")
    assert version.status_code == 200, version.text
    body = version.json()
    assert body["view"] is None and body["readable_error"]
    assert body["text"] == broken
    refused = await space.client.get(_fiche_pdf(space, "1.2"))
    assert refused.status_code == 422
    assert refused.json()["error"] == "contract_version_content_unreadable"

    path = await _share(space)
    page = await anonymous.get(path)  # la dernière version : 1.2
    assert page.status_code == 200
    html = unescape(page.text)
    assert "Version 1.2" in html and "Cette version ne peut pas être affichée" in html
    assert "Télécharger le PDF" not in html
    for technical in ("syntax", "contract_version", "Traceback", XML_TEXT):
        assert technical not in html, technical
    redirected = await anonymous.get(f"{path}/pdf", params={"version": "1.2"})
    assert redirected.status_code == 303
    assert redirected.headers["location"] == f"{path}?version=1.2"

    readable = await anonymous.get(path, params={"version": "1.1"})
    assert readable.status_code == 200 and "SupprimerElement" in unescape(readable.text)
