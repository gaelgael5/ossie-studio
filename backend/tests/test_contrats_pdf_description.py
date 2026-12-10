"""La description du contrat dans le PDF, comme sur la page publique (ticket docflow 2a5ac812,
epic « Diffuser un contrat d'API »).

La description est celle du contrat, pas d'une version : le PDF de chaque version montre la
description actuelle, et une description changée dans un brouillon marque « Brouillon » le
PDF de toutes les versions sur la fiche. Les exemples sont abstraits et inventés : le
« Contrat de test » (`CTR-TEST`, contrat de fichiers) de `test_contrats_public.py` et le
« Contrat d'API de test » (`CTR-API-TEST`) de `test_contrats_api_diffusion.py`."""

from __future__ import annotations

import io
from collections.abc import Callable
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractVersion
from ossie_studio.contrats.pdf import PdfContent, PdfSource, render_pdf
from ossie_studio.contrats.pdf.avro import avro_render
from ossie_studio.contrats.pdf.document import contract_html
from ossie_studio.contrats.pdf.graphql import graphql_render
from ossie_studio.contrats.pdf.openapi import openapi_render
from ossie_studio.contrats.pdf.wsdl import wsdl_render
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from tests import test_contrats_api_diffusion as api
from tests import test_contrats_public as files
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_pdf_avro import AVPR_10
from tests.test_contrats_pdf_graphql import SDL_10
from tests.test_contrats_pdf_openapi import _DOC
from tests.test_contrats_pdf_wsdl import WSDL_10

DESCRIPTION = "Les échanges d'éléments entre la Partie A et la Partie B."
RICH = """# Contexte

Un paragraphe avec un [lien](https://exemple.test/doc).

- premier point
- second point

<script>alert(1)</script>

![logo](https://exemple.test/logo.png)
"""


def _text(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def _contract(fmt: str, description: str) -> Contract:
    return Contract(
        "CTR-TEST", "Contrat de test", fmt,
        versions=(ContractVersion("1.0", file="versions/1.0"),),
        description=description, domain="tests",
    )  # fmt: skip


Render = Callable[[bytes, str, Contract, str], PdfContent]


# --- Critères 1 et 2 : la page de titre de chaque format porte la description ---------------


@pytest.mark.parametrize(
    ("fmt", "render", "data", "rel"),
    [
        ("openapi", openapi_render, _DOC, "v.yaml"),
        ("graphql", graphql_render, SDL_10, "schema.graphql"),
        ("wsdl", wsdl_render, WSDL_10, "service.wsdl"),
        ("avro", avro_render, AVPR_10, "element.avpr"),
    ],
)
def test_page_de_titre_de_chaque_format(fmt: str, render: Render, data: str, rel: str) -> None:
    contract = _contract(fmt, DESCRIPTION)
    content = render(data.encode(), rel, contract, "1.0")
    html = unescape(contract_html(PdfSource(contract, contract.versions[0], content)))
    # Sous « Version … », avant le tableau Contrat / Version / Mise à jour le.
    assert html.count(DESCRIPTION) == 1
    version, facts = html.index('class="running-version"'), html.index("Mise à jour le")
    assert version < html.index(DESCRIPTION) < facts


# --- Critère 3 : du markdown mis en forme, rien d'interprété ni de chargé --------------------


def test_description_en_markdown() -> None:
    contract = _contract("openapi", RICH)
    content = openapi_render(_DOC.encode(), "v.yaml", contract, "1.0")
    source = PdfSource(contract, contract.versions[0], content)
    html = contract_html(source)
    assert '<div class="description"><h2>Contexte</h2>' in html  # titre descendu d'un niveau
    assert "<li>premier point</li>" in html and 'href="https://exemple.test/doc"' in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<script" not in html
    assert "<img" not in html and "logo.png" not in html
    text = _text(render_pdf(source))
    for shown in ("Contexte", "premier point", "second point", "<script>alert(1)</script>"):
        assert shown in text, shown


# --- Critère 4 : sans description, la page de titre ne change pas ---------------------------


@pytest.mark.parametrize("empty", ["", "   \n"])
def test_sans_description(empty: str) -> None:
    contract = _contract("openapi", empty)
    content = openapi_render(_DOC.encode(), "v.yaml", contract, "1.0")
    html = contract_html(PdfSource(contract, contract.versions[0], content))
    assert 'class="description"' not in html
    page = public_page_html(
        PublicPage(
            PdfSource(contract, contract.versions[0], content), empty, contract.versions, "/p/x"
        )
    )
    assert 'class="description"' not in page


def test_page_publique_au_meme_endroit() -> None:
    contract = _contract("openapi", DESCRIPTION)
    content = openapi_render(_DOC.encode(), "v.yaml", contract, "1.0")
    source = PdfSource(contract, contract.versions[0], content)
    page = unescape(public_page_html(PublicPage(source, DESCRIPTION, contract.versions, "/p/x")))
    assert f'<p class="subtitle">Version 1.0</p><div class="description"><p>{DESCRIPTION}' in page


# --- Critères 1 et 5 : par la fiche et le lien public, chaque version ----------------------


@pytest.fixture
async def anonymous(app: FastAPI) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, api._published())
    return sp


@pytest.fixture
async def files_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, files._published())
    return sp


async def _pdf(http: AsyncClient, url: str, **params: str) -> str:
    response = await http.get(url, params=params)
    assert response.status_code == 200, response.text
    return _text(response.content)


async def test_chaque_version_montre_la_description_actuelle(
    api_space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = await api._share(api_space)
    old = "Les échanges d'éléments entre la Partie A et la Partie B."
    for name in ("1.0", "1.1"):
        assert old in await _pdf(anonymous, f"{path}/pdf", version=name)
        assert old in await _pdf(api_space.client, api._fiche_pdf(api_space, name))

    new = "Les nouveaux échanges entre la Partie A et la Partie B."
    forge_edit(
        api_space,
        {f"{api.PREFIX}.contrat.yaml": api._manifest().replace(old, new)},
    )
    for name in ("1.0", "1.1"):
        public = await _pdf(anonymous, f"{path}/pdf", version=name)
        fiche = await _pdf(api_space.client, api._fiche_pdf(api_space, name))
        for text in (public, fiche):
            assert new in text and old not in text and "Brouillon" not in text


# --- Critères 6 et 7 : « Brouillon » sur la fiche d'un contrat de fichiers -----------------

_OLD = "Les échanges de fichiers entre la Partie A et la Partie B."
_NEW = "Les échanges de fichiers revus entre la Partie A et la Partie B."


def _fiche(space: ApiSpace, name: str) -> str:
    return f"{space.base}/contrats/{files.KEY}/versions/{name}/pdf"


async def test_description_changee_en_brouillon(
    files_space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = (await files._share(files_space))["link"]["path"]
    changed = await files_space.client.put(
        f"{files_space.base}/contrats/{files.KEY}/description", json={"description": _NEW}
    )
    assert changed.status_code == 200, changed.text
    for name in ("1.0", "1.1"):
        fiche = await _pdf(files_space.client, _fiche(files_space, name))
        assert _NEW in fiche and "Brouillon" in fiche, name
        public = await _pdf(anonymous, f"{path}/pdf", version=name)
        assert _OLD in public and _NEW not in public and "Brouillon" not in public, name


async def test_note_seule_en_brouillon(files_space: ApiSpace) -> None:
    noted = await files_space.client.put(
        f"{files_space.base}/contrats/{files.KEY}/versions/1.1/note",
        json={"note": "Note en brouillon."},
    )
    assert noted.status_code == 200, noted.text
    frozen = await _pdf(files_space.client, _fiche(files_space, "1.0"))
    assert _OLD in frozen and "Brouillon" not in frozen
    last = await _pdf(files_space.client, _fiche(files_space, "1.1"))
    assert "Note en brouillon." in last and "Brouillon" in last


async def test_description_remise_a_l_identique_en_brouillon(files_space: ApiSpace) -> None:
    """Le manifeste reste modifié (une note), mais la description est celle publiée : la
    version figée ne porte pas « Brouillon »."""
    base = f"{files_space.base}/contrats/{files.KEY}"
    for text in (_NEW, _OLD):
        response = await files_space.client.put(f"{base}/description", json={"description": text})
        assert response.status_code == 200, response.text
    noted = await files_space.client.put(f"{base}/versions/1.1/note", json={"note": "Note."})
    assert noted.status_code == 200, noted.text
    frozen = await _pdf(files_space.client, _fiche(files_space, "1.0"))
    assert _OLD in frozen and "Brouillon" not in frozen
