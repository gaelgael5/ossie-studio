"""Fichiers joints d'un contrat (Gael, 24/12/2026 : « Je voudrais pouvoir ajouter des
documents à uploader dans les contrats »). Décisions de Gael : tout type de fichier, rangé
dans le dépôt de l'espace (brouillon, publication), 10 Mo au plus ; téléchargeable depuis la
fiche et la page publique ; cité en annexe du PDF d'une version, par son nom.

L'exemple est abstrait et inventé : « Contrat de test », `FICHIER_A`, une librairie."""

from __future__ import annotations

import io
import random
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pypdf import PdfReader

from ossie_studio.api.contrats import attachment_headers
from ossie_studio.contrats.associate import (
    KIND_DOCUMENT,
    REPLACES,
    SAME,
    associate,
    plan_association,
)
from ossie_studio.contrats.format import (
    ATTACHMENT_MAX_BYTES,
    ATTACHMENT_NAME_MAX,
    attachment_name,
)
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

KEY = "CTR-JOINT"
_PREFIX = "contrats/tests.ctr-joint"
_MANIFEST = """cle: CTR-JOINT
nom: Contrat de test
format: fichiers
versions:
- version: '1.0'
  contenu: fichiers/1.0.yaml
  mis_a_jour_le: '2026-12-08T10:00:00+00:00'
"""
_CONTENT = """parties:
- cle: partie-a
  nom: Partie A
fichiers:
- cle: fichier-a
  nom: FICHIER_A
  emetteurs:
  - partie-a
  forme:
    type: separateur
    separateur: ;
    encodage: utf-8
  colonnes:
  - nom: Identifiant
    type: texte
    obligation: obligatoire
"""
# Un en-tête de PDF suivi d'octets qui ne sont pas de l'UTF-8 : un vrai binaire.
_BINARY = b"%PDF-1.4\n\xff\xfe\x00\x01" + bytes(range(256))


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {f"{_PREFIX}.contrat.yaml": _MANIFEST, f"{_PREFIX}.1.0.fichiers.yaml": _CONTENT},
    )
    return sp


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/{KEY}{rest}"


async def _attach(
    client: AsyncClient,
    space: ApiSpace,
    name: str,
    data: bytes,
    *,
    document: str = "catalogue",
    subject: str = "Catalogue imprimable",
    version: str = "",
) -> Response:
    return await client.post(
        _url(space, "/fichiers-joints"),
        data={"document": document, "subject": subject, "version": version},
        files={"file": (name, data, "application/octet-stream")},
    )


def _refused(response: Response, status: int, code: str) -> None:
    assert (response.status_code, response.json().get("error")) == (status, code), response.text


def _document(detail: dict[str, Any], key: str) -> dict[str, Any]:
    found: dict[str, Any] = next(d for d in detail["document_list"] if d["key"] == key)
    return found


def _pages(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


# --- Joindre, lire, télécharger --------------------------------------------------------------


async def test_joindre_un_fichier_puis_le_telecharger_tel_quel(space: ApiSpace) -> None:
    added = await _attach(space.client, space, "Catalogue.PDF", _BINARY)
    assert added.status_code == 201, added.text
    entry = _document(added.json(), "catalogue")
    assert (entry["origin"], entry["file"], entry["available"]) == ("file", "Catalogue.PDF", True)
    assert entry["problems"] == []

    read = (await space.client.get(_url(space, "/documents/catalogue"))).json()
    assert (read["origin"], read["file"], read["size"]) == ("file", "Catalogue.PDF", len(_BINARY))
    # Un fichier joint n'a pas de texte et ne s'écrit pas comme un document rédigé.
    assert (read["text"], read["editable"], read["available"]) == (None, False, True)

    got = await space.client.get(_url(space, "/documents/catalogue/fichier"))
    assert got.status_code == 200, got.text
    assert got.content == _BINARY
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"Catalogue.PDF\"; filename*=UTF-8''Catalogue.PDF"
    )

    # Rangé dans le brouillon, sous la clé du document et l'extension du nom d'origine.
    changes = (await space.client.get(f"{space.base}/draft")).text
    assert f"{_PREFIX}.catalogue.piece-jointe.pdf" in changes


async def test_un_nom_d_origine_accentue_ou_sans_extension(space: ApiSpace) -> None:
    added = await _attach(space.client, space, "C:\\Mes documents\\Résumé été", b"abc")
    assert added.status_code == 201, added.text
    assert _document(added.json(), "catalogue")["file"] == "Résumé été"
    got = await space.client.get(_url(space, "/documents/catalogue/fichier"))
    assert got.content == b"abc"
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"R_sum_ _t_\"; filename*=UTF-8''R%C3%A9sum%C3%A9%20%C3%A9t%C3%A9"
    )
    changes = (await space.client.get(f"{space.base}/draft")).text
    assert f"{_PREFIX}.catalogue.piece-jointe.bin" in changes


async def test_remplacer_le_fichier_change_son_nom_et_son_extension(space: ApiSpace) -> None:
    assert (await _attach(space.client, space, "catalogue.pdf", _BINARY)).status_code == 201
    replaced = await space.client.put(
        _url(space, "/documents/catalogue/fichier"),
        files={"file": ("catalogue-2027.txt", b"Nouvelle liste.\n", "text/plain")},
    )
    assert replaced.status_code == 200, replaced.text
    assert _document(replaced.json(), "catalogue")["file"] == "catalogue-2027.txt"
    got = await space.client.get(_url(space, "/documents/catalogue/fichier"))
    assert got.content == b"Nouvelle liste.\n"
    changes = (await space.client.get(f"{space.base}/draft")).text
    assert f"{_PREFIX}.catalogue.piece-jointe.txt" in changes
    assert f"{_PREFIX}.catalogue.piece-jointe.pdf" not in changes


async def test_retirer_un_fichier_joint_supprime_son_fichier(space: ApiSpace) -> None:
    assert (await _attach(space.client, space, "catalogue.pdf", _BINARY)).status_code == 201
    removed = await space.client.delete(_url(space, "/documents/catalogue"))
    assert removed.status_code == 200, removed.text
    assert removed.json()["document_list"] == []
    _refused(await space.client.get(_url(space, "/documents/catalogue/fichier")),
             404, "contract_document_not_found")  # fmt: skip
    changes = (await space.client.get(f"{space.base}/draft")).text
    assert "piece-jointe" not in changes


# --- Refus -----------------------------------------------------------------------------------


async def test_plus_de_10_mo_est_refuse_sans_rien_ecrire(space: ApiSpace) -> None:
    _refused(
        await _attach(space.client, space, "gros.bin", b"x" * (ATTACHMENT_MAX_BYTES + 1)),
        413, "contract_attachment_too_large",
    )  # fmt: skip
    detail = (await space.client.get(_url(space))).json()
    assert detail["document_list"] == []
    # 10 Mo tout juste : accepté.
    exact = await _attach(space.client, space, "juste.bin", b"x" * ATTACHMENT_MAX_BYTES)
    assert exact.status_code == 201, exact.text


async def test_cle_prise_nom_vide_version_inconnue(space: ApiSpace) -> None:
    assert (await _attach(space.client, space, "a.pdf", b"a")).status_code == 201
    _refused(await _attach(space.client, space, "b.pdf", b"b"), 409, "contract_document_duplicate")
    _refused(
        await _attach(space.client, space, "/", b"c", document="autre"),
        422, "contract_document_file_name_invalid",
    )  # fmt: skip
    _refused(
        await _attach(space.client, space, "c.pdf", b"c", document="autre", version="9.9"),
        422, "contract_document_version_unknown",
    )  # fmt: skip
    _refused(
        await _attach(space.client, space, "c.pdf", b"c", document="Mauvaise Clé"),
        422, "contract_document_key_invalid",
    )  # fmt: skip


async def test_un_fichier_joint_ne_se_redige_pas_et_n_a_pas_de_pdf(space: ApiSpace) -> None:
    assert (await _attach(space.client, space, "catalogue.pdf", _BINARY)).status_code == 201
    _refused(
        await space.client.put(_url(space, "/documents/catalogue/texte"), json={"text": "x"}),
        422, "contract_document_not_written",
    )  # fmt: skip
    _refused(await space.client.get(_url(space, "/documents/catalogue/pdf")),
             409, "contract_document_attached")  # fmt: skip
    # Un document rédigé n'a pas de fichier à télécharger ni à remplacer.
    written = await space.client.post(
        _url(space, "/documents"), json={"key": "guide", "subject": "Guide", "version": ""}
    )
    assert written.status_code == 201, written.text
    _refused(await space.client.get(_url(space, "/documents/guide/fichier")),
             409, "contract_document_not_attached")  # fmt: skip
    _refused(
        await space.client.put(
            _url(space, "/documents/guide/fichier"), files={"file": ("g.txt", b"g")}
        ),
        409, "contract_document_not_attached",
    )  # fmt: skip


async def test_qui_lit_telecharge_qui_ecrit_joint(app: FastAPI, space: ApiSpace) -> None:
    assert (await _attach(space.client, space, "catalogue.pdf", _BINARY)).status_code == 201
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    outsider = await _as(app, "omar@example.org", ["spaces:read"])
    try:
        assert (await _attach(reader, space, "x.pdf", b"x", document="x")).status_code == 403
        refused = await outsider.get(_url(space, "/documents/catalogue/fichier"))
        assert refused.status_code == 403, refused.text
    finally:
        await reader.aclose()
        await outsider.aclose()


# --- Le PDF d'une version et la page publique ------------------------------------------------


_PUBLISHED_MANIFEST = (
    _MANIFEST
    + "documents:\n- cle: tarifs\n  sujet: Grille des tarifs\n  fichier: tarifs 2027.csv\n"
)


async def test_le_pdf_d_une_version_cite_le_fichier_joint_en_annexe(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            f"{_PREFIX}.contrat.yaml": _PUBLISHED_MANIFEST,
            f"{_PREFIX}.tarifs.piece-jointe.csv": "titre;prix\nRoman;12\n",
        },
    )
    pdf = await space.client.get(_url(space, "/versions/1.0/pdf"))
    assert pdf.status_code == 200, pdf.text
    text = _pages(pdf.content)
    assert "Fichiers joints" in text and "Grille des tarifs" in text and "tarifs 2027.csv" in text
    # Son contenu n'est pas recopié, et le PDF n'est pas un brouillon.
    assert "Roman;12" not in text and "Brouillon" not in text
    # Remplacé dans le brouillon : le PDF de la version porte « Brouillon ».
    replaced = await space.client.put(
        _url(space, "/documents/tarifs/fichier"),
        files={"file": ("tarifs 2027.csv", b"titre;prix\nRoman;13\n")},
    )
    assert replaced.status_code == 200, replaced.text
    pdf = await space.client.get(_url(space, "/versions/1.0/pdf"))
    assert "Brouillon" in _pages(pdf.content)


async def test_la_page_publique_propose_le_fichier_joint(app: FastAPI, space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            f"{_PREFIX}.contrat.yaml": _PUBLISHED_MANIFEST,
            f"{_PREFIX}.tarifs.piece-jointe.csv": "titre;prix\nRoman;12\n",
        },
    )
    shared = await space.client.post(_url(space, "/diffusion"))
    assert shared.status_code == 201, shared.text
    path = shared.json()["link"]["path"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        page = await anon.get(path)
        assert page.status_code == 200, page.text
        assert "Fichiers joints" in page.text and "tarifs 2027.csv" in page.text
        href = f"{path}/fichier?version=1.0&amp;document=tarifs"
        assert f'href="{href}"' in page.text
        got = await anon.get(f"{path}/fichier", params={"version": "1.0", "document": "tarifs"})
        assert got.status_code == 200, got.text
        assert got.content == b"titre;prix\nRoman;12\n"
        assert got.headers["content-disposition"].startswith(
            'attachment; filename="tarifs 2027.csv"'
        )
        assert got.headers["x-content-type-options"] == "nosniff"
        assert got.headers["cache-control"] == "no-store"
        # Ce que la page ne montre pas : rien, comme un lien inactif.
        unknown = await anon.get(f"{path}/fichier", params={"document": "inconnu"})
        assert unknown.status_code == 404 and "Lien inactif" in unknown.text
        forged = await anon.get("/public/contrats/" + "x" * 43 + "/fichier?document=tarifs")
        assert forged.status_code == 404 and "Lien inactif" in forged.text
        # Un fichier joint ajouté dans un brouillon n'est pas publié : la page l'ignore.
        added = await _attach(space.client, space, "brouillon.pdf", b"b", document="brouillon")
        assert added.status_code == 201, added.text
        hidden = await anon.get(f"{path}/fichier", params={"document": "brouillon"})
        assert hidden.status_code == 404


# --- Associer deux contrats : un fichier joint se compare par son contenu --------------------


def _joined(root: Path, key: str, content: str) -> None:
    prefix = f"contrats/ventes.{key.lower()}"
    (root / "contrats").mkdir(exist_ok=True)
    (root / f"{prefix}.contrat.yaml").write_text(
        f"cle: {key}\nnom: {key}\nformat: openapi\ndocuments:\n"
        "- cle: tarifs\n  sujet: Tarifs\n  fichier: tarifs.csv\n"
    )
    (root / f"{prefix}.tarifs.piece-jointe.csv").write_text(content)


def test_associer_compare_deux_fichiers_joints_par_leur_contenu(tmp_path: Path) -> None:
    _joined(tmp_path, "CTR-A", "Roman;12\n")
    _joined(tmp_path, "CTR-B", "Roman;12\n")
    _joined(tmp_path, "CTR-C", "Roman;13\n")
    same = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert [(s.kind, s.action, s.origin) for s in same.steps if s.kind == KIND_DOCUMENT] == [
        (KIND_DOCUMENT, SAME, "file")
    ]
    differs = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-C"])
    assert [s.action for s in differs.steps if s.kind == KIND_DOCUMENT] == [REPLACES]
    done = associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-C"], confirmed=True)
    assert done is not None
    kept = tmp_path / "contrats/ventes.ctr-a.tarifs.piece-jointe.csv"
    assert kept.read_text() == "Roman;13\n"


def test_un_guillemet_dans_le_nom_ne_casse_pas_l_en_tete() -> None:
    headers = attachment_headers('devis "final"\\v2.pdf')
    assert headers["Content-Disposition"] == (
        'attachment; filename="devis _final__v2.pdf"; '
        "filename*=UTF-8''devis%20%22final%22%5Cv2.pdf"
    )


# --- Un nom d'origine coupé reste stable (ticket D20c) ----------------------------------------

_LONG_SPACED = "a" * 199 + " " + "rapport final.pdf"


async def test_nom_coupe_juste_apres_une_espace_est_joint(space: ApiSpace) -> None:
    added = await _attach(space.client, space, _LONG_SPACED, b"abc")
    assert added.status_code == 201, added.text
    kept = _document(added.json(), "catalogue")["file"]
    assert kept == "a" * 199
    assert len(kept) <= ATTACHMENT_NAME_MAX and kept == kept.strip()


def _names() -> list[str]:
    """Des noms de 0 à 400 caractères qui mêlent espaces, points, tabulations, barres
    obliques et caractères non imprimables, tirés d'une graine fixe."""
    pieces = ["a", "é", " ", ".", "\t", "/", "\\", "\x00", "\u200b", "\u3000", "\n", "z"]
    draw = random.Random(20261226)  # noqa: S311 - des noms de test, rien de secret
    return ["".join(draw.choice(pieces) for _ in range(draw.randint(0, 400))) for _ in range(2000)]


@pytest.mark.parametrize(
    "name",
    [
        _LONG_SPACED,
        "a" * ATTACHMENT_NAME_MAX,
        "",
        ".",
        "..",
        "     ",
        " " * 300 + "b",
        "." + " " * 250 + "x",
        "a" * 199 + "\t" + "b" * 50,
        None,
    ],
)
def test_nom_d_origine_stable_cas_limites(name: str | None) -> None:
    kept = attachment_name(name)
    assert attachment_name(kept) == kept
    assert len(kept) <= ATTACHMENT_NAME_MAX and kept == kept.strip()
    assert kept not in (".", "..")


def test_nom_d_origine_stable_sur_des_noms_tires_au_hasard() -> None:
    for name in _names():
        kept = attachment_name(name)
        assert attachment_name(kept) == kept, repr(name)
        assert len(kept) <= ATTACHMENT_NAME_MAX


def test_nom_court_inchange() -> None:
    assert attachment_name("  dossier/Catalogue final.pdf  ") == "Catalogue final.pdf"
    assert attachment_name("C:\\docs\\Résumé\x07 été ") == "Résumé été"
    assert attachment_name(" .. ") == ""
