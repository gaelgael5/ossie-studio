"""Garder chaque PDF produit tant que son contenu ne change pas (ticket docflow 8fd811ef,
epic « Diffuser un contrat d'API »).

La clé du cache est tirée de la page HTML remise à WeasyPrint : un PDF déjà produit est
resservi aussitôt, octet pour octet, et tout ce qui change le PDF change la clé. Les
exemples sont abstraits et inventés : le gros contrat OpenAPI de
`test_contrats_pdf_openapi.py` et le « Contrat d'API de test » (`CTR-API-TEST`) de
`test_contrats_api_diffusion.py`."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf import cache as cache_module
from ossie_studio.contrats.pdf.cache import PdfCache, pdf_key
from ossie_studio.contrats.pdf.document import contract_html, pdf_from_html
from ossie_studio.contrats.pdf.openapi import openapi_render
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api_diffusion import (
    KEY,
    PREFIX,
    _api,
    _fiche_pdf,
    _manifest,
    _published,
    _share,
    _text,
)
from tests.test_contrats_pdf_openapi import _DOC, _big, _contract

_MB = 1024 * 1024


@pytest.fixture
def productions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Les mises en pages réellement faites (une entrée par PDF produit)."""
    made: list[str] = []
    real: Callable[[str], bytes] = pdf_from_html

    def counted(page: str) -> bytes:
        made.append(pdf_key(page))
        return real(page)

    monkeypatch.setattr(cache_module, "pdf_from_html", counted)
    return made


def _small(name: str = "Contrat d'API de test") -> PdfSource:
    contract = replace(_contract(), name=name)
    content = openapi_render(_DOC.encode(), "v.yaml", contract, "1.0")
    return PdfSource(contract, contract.versions[0], content)


# --- Critères 1 et 8 : le second PDF du gros contrat est immédiat et identique --------------


async def test_second_pdf_du_gros_contrat_immediat(productions: list[str]) -> None:
    contract = _contract()
    content = openapi_render(_big().encode(), "v.yaml", contract, "1.0")
    source = PdfSource(contract, contract.versions[0], content)
    cache = PdfCache(64 * _MB)
    first = await cache.pdf(source)
    started = time.monotonic()
    second = await cache.pdf(source)
    elapsed = time.monotonic() - started
    assert second == first and len(productions) == 1
    assert elapsed < 1, f"{elapsed:.2f} s"


async def test_le_pdf_garde_est_celui_que_produit_render_pdf() -> None:
    source = _small()
    cache = PdfCache(64 * _MB)
    assert await cache.pdf(source) == render_pdf(source)
    assert await cache.pdf(source) == render_pdf(source)
    # La même source relue : la même page, donc la même clé (la clé tient d'une fois à l'autre).
    assert contract_html(source) == contract_html(_small())


# --- Critère 5 : borne de taille, les moins récemment servis partent d'abord ----------------


async def test_borne_ecarte_les_moins_recemment_servis(productions: list[str]) -> None:
    a, b, c = _small("Contrat A"), _small("Contrat B"), _small("Contrat C")
    sizes = [len(render_pdf(s)) for s in (a, b, c)]
    cache = PdfCache(sum(sizes) - 1)  # les trois ne tiennent pas ensemble
    pdf_a, pdf_b = await cache.pdf(a), await cache.pdf(b)
    assert await cache.pdf(a) == pdf_a  # A est servi : B devient le moins récent
    pdf_c = await cache.pdf(c)
    assert len(productions) == 3 and len(cache) == 2 and cache.size <= cache.max_bytes
    # A et C restent gardés ; B, écarté, est reproduit à l'identique.
    assert await cache.pdf(a) == pdf_a and await cache.pdf(c) == pdf_c
    assert len(productions) == 3
    assert await cache.pdf(b) == pdf_b
    assert len(productions) == 4


async def test_pdf_plus_grand_que_la_borne_servi_sans_etre_garde(
    productions: list[str],
) -> None:
    source = _small()
    cache = PdfCache(10)
    assert await cache.pdf(source) == render_pdf(source)
    assert len(cache) == 0 and cache.size == 0
    await cache.pdf(source)
    assert len(productions) == 2


async def test_deux_demandes_simultanees_une_seule_production(productions: list[str]) -> None:
    source = _small()
    cache = PdfCache(64 * _MB)
    first, second = await asyncio.gather(cache.pdf(source), cache.pdf(source))
    assert first == second and len(productions) == 1
    assert not cache._flights  # rien ne reste en attente


# --- Critère 6 : le cache en erreur ne gêne pas ; l'erreur est journalisée ------------------


def _broken(*_args: Any) -> None:
    raise RuntimeError("cache indisponible")


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Les erreurs journalisées par le cache. Un faux journal plutôt que `capture_logs` :
    la configuration des journaux garde chaque journaliseur à sa première utilisation
    (`cache_logger_on_first_use`), qui resterait branché sur la capture d'un test
    précédent."""
    events: list[str] = []

    class _Journal:
        def exception(self, event: str, **_kw: Any) -> None:
            events.append(event)

    monkeypatch.setattr(cache_module, "log", _Journal())
    return events


async def test_cache_en_erreur_le_pdf_est_produit(
    monkeypatch: pytest.MonkeyPatch, journal: list[str]
) -> None:
    source = _small()
    cache = PdfCache(64 * _MB)
    monkeypatch.setattr(cache, "get", _broken)
    monkeypatch.setattr(cache, "put", _broken)
    pdf = await cache.pdf(source)
    assert pdf == render_pdf(source)
    # La lecture est tentée avant d'attendre son tour, puis à nouveau une fois le tour venu.
    assert journal == ["pdf_cache_get_failed", "pdf_cache_get_failed", "pdf_cache_put_failed"]


# --- Critères 2, 3, 4, 6 et 7 : par les routes de la fiche et du lien public ----------------

_GUIDE = "guide"
_DOCUMENTS = "documents:\n- cle: guide\n  sujet: Guide d'échange\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Any) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {
            **_published(),
            f"{PREFIX}.contrat.yaml": _manifest(extra=_DOCUMENTS),
            f"{PREFIX}.{_GUIDE}.document.md": "# Guide\n\nPremière rédaction du guide.\n",
        },
    )
    return sp


@pytest.fixture
async def anonymous(app: FastAPI) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def _pdf(http: AsyncClient, url: str, **params: str) -> bytes:
    response = await http.get(url, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    return response.content


async def test_fiche_et_lien_public_partagent_le_pdf_publie(
    space: ApiSpace, anonymous: AsyncClient, productions: list[str]
) -> None:
    path = await _share(space)
    # Produit depuis la fiche (vue sans modification), servi tel quel par le lien public.
    from_fiche = await _pdf(space.client, _fiche_pdf(space, "1.1"))
    assert await _pdf(anonymous, f"{path}/pdf") == from_fiche
    assert len(productions) == 1
    # Et inversement : produit par le lien public, servi tel quel par la fiche.
    public = await _pdf(anonymous, f"{path}/pdf", version="1.0")
    assert await _pdf(space.client, _fiche_pdf(space, "1.0")) == public
    assert len(productions) == 2
    assert "Brouillon" not in _text(from_fiche) and "Brouillon" not in _text(public)


async def test_brouillon_puis_publication(
    space: ApiSpace, anonymous: AsyncClient, productions: list[str]
) -> None:
    path = await _share(space)
    old = await _pdf(anonymous, f"{path}/pdf")
    changed = _api("1.1.0", one=True, delete=True)
    deposit = await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/1.1",
        json={"filename": "api.yaml", "content": changed, "replace": True},
    )
    assert deposit.status_code == 200, deposit.text

    draft = _text(await _pdf(space.client, _fiche_pdf(space, "1.1")))
    assert "Brouillon" in draft and "Supprimer un élément" in draft
    assert len(productions) == 2
    # Le lien public garde l'ancien PDF, sans « Brouillon », sans le produire à nouveau.
    assert await _pdf(anonymous, f"{path}/pdf") == old
    assert len(productions) == 2
    assert "Supprimer un élément" not in _text(old) and "Brouillon" not in _text(old)

    updated = next(
        v["updated_at"]
        for v in (await space.client.get(f"{space.base}/contrats/{KEY}")).json()["versions"]
        if v["name"] == "1.1"
    )
    forge_edit(
        space,
        {
            f"{PREFIX}.contrat.yaml": _manifest(updated_11=updated, extra=_DOCUMENTS),
            f"{PREFIX}.1.1.version.yaml": changed,
        },
    )
    published = _text(await _pdf(anonymous, f"{path}/pdf"))
    assert "Supprimer un élément" in published and "Brouillon" not in published


@pytest.mark.parametrize(
    ("files", "shown"),
    [
        (
            {f"{PREFIX}.{_GUIDE}.document.md": "# Guide\n\nSeconde rédaction du guide.\n"},
            "Seconde rédaction du guide.",
        ),
        (
            {
                f"{PREFIX}.contrat.yaml": _manifest(extra=_DOCUMENTS).replace(
                    "nom: Contrat d'API de test", "nom: Contrat d'API renommé"
                )
            },
            "Contrat d'API renommé",
        ),
    ],
    ids=["document", "nom"],
)
async def test_aucun_pdf_perime(
    space: ApiSpace,
    anonymous: AsyncClient,
    productions: list[str],
    files: dict[str, str | None],
    shown: str,
) -> None:
    path = await _share(space)
    before = _text(await _pdf(anonymous, f"{path}/pdf"))
    assert shown not in before
    forge_edit(space, files)
    after = await _pdf(anonymous, f"{path}/pdf")
    assert shown in _text(after) and len(productions) == 2
    # Côté fiche aussi : la vue relit la forge, le PDF montre le changement.
    assert shown in _text(await _pdf(space.client, _fiche_pdf(space, "1.1")))


async def test_cache_en_erreur_par_la_route(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch, journal: list[str]
) -> None:
    cache: PdfCache = app.state.pdf_cache
    monkeypatch.setattr(cache, "get", _broken)
    pdf = await _pdf(space.client, _fiche_pdf(space, "1.1"))
    assert "Lire un élément" in _text(pdf)
    assert journal == ["pdf_cache_get_failed", "pdf_cache_get_failed"]


async def test_version_illisible_rien_en_cache(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient, productions: list[str]
) -> None:
    extra = "- version: '1.2'\n  fichier: versions/1.2.yaml\n"
    manifest = _manifest(extra=extra + _DOCUMENTS)
    forge_edit(
        space,
        {
            f"{PREFIX}.contrat.yaml": manifest,
            f"{PREFIX}.1.2.version.yaml": "openapi: 3.0.3\ninfo: [\n",
        },
    )
    path = await _share(space)
    assert (await space.client.get(_fiche_pdf(space, "1.2"))).status_code == 422
    redirected = await anonymous.get(f"{path}/pdf", params={"version": "1.2"})
    assert redirected.status_code == 303
    assert redirected.headers["location"] == f"{path}?version=1.2"
    cache: PdfCache = app.state.pdf_cache
    assert not productions and len(cache) == 0
    # Les versions lisibles gardent leur PDF.
    assert "Lire un élément" in _text(await _pdf(anonymous, f"{path}/pdf", version="1.1"))
    assert len(productions) == 1 and len(cache) == 1


async def test_description_absente_du_pdf(
    space: ApiSpace, anonymous: AsyncClient, productions: list[str]
) -> None:
    """La description du contrat est sur la page publique, pas dans le PDF : la changer ne
    change pas le PDF, qui est resservi tel quel (le produire à nouveau donnerait le même)."""
    path = await _share(space)
    before = await _pdf(anonymous, f"{path}/pdf")
    manifest = _manifest(extra=_DOCUMENTS).replace(
        "Les échanges d'éléments", "Les nouveaux échanges d'éléments"
    )
    forge_edit(space, {f"{PREFIX}.contrat.yaml": manifest})
    page = await anonymous.get(path)
    assert "Les nouveaux échanges d" in page.text
    assert await _pdf(anonymous, f"{path}/pdf") == before and len(productions) == 1
