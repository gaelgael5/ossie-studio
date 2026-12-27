"""Lien public d'un contrat (ticket docflow a5207031) : diffusion depuis la fiche, page lue
sans compte dans l'état publié, désactivation, réactivation par un nouveau lien, secret
absent du dépôt et des journaux.

L'exemple est abstrait et inventé : « Contrat de test », versions 1.0 et 1.1, `FICHIER_B`
avec une colonne qui commande `TypeLigne`. Publier, ici, c'est pousser sur la branche de
base de la forge (`forge_edit`), comme le font les autres tests de l'état publié."""

from __future__ import annotations

import io
import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pypdf import PdfReader

from ossie_studio.contrats.pdf import RENDERERS
from ossie_studio.logging import protect_access_logs
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, set_credential
from tests.test_contrats_api import _as

KEY = "CTR-TEST"
_FILES = "contrats/tests.ctr-test"


def _manifest(note_11: str = "", updated_11: str = "2026-12-09T08:30:00+00:00") -> str:
    note = f"\n  note: {note_11}" if note_11 else ""
    return f"""cle: CTR-TEST
nom: Contrat de test
format: fichiers
description: Les échanges de fichiers entre la Partie A et la Partie B.
versions:
- version: '1.0'
  contenu: fichiers/1.0.yaml
  note: Première diffusion.
  mis_a_jour_le: '2026-12-08T10:00:00+00:00'
- version: '1.1'
  contenu: fichiers/1.1.yaml{note}
  mis_a_jour_le: '{updated_11}'
"""


def _content(control: bool) -> str:
    rules = (
        """  commande: TypeLigne
  regles:
  - valeur: TYPE_1
    emetteur: partie-a
    description: Ligne d'en-tête.
"""
        if control
        else ""
    )
    return f"""parties:
- cle: partie-a
  nom: Partie A
- cle: partie-b
  nom: Partie B
listes:
- cle: types
  nom: Type de ligne
  valeurs:
  - valeur: TYPE_1
  - valeur: TYPE_2
fichiers:
- cle: fichier-b
  nom: FICHIER_B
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
  - nom: TypeLigne
    type: texte
    obligation: obligatoire
    liste: types
{rules}"""


def _published(domain: str = "tests") -> dict[str, str | None]:
    prefix = f"contrats/{domain}.ctr-test"
    return {
        f"{prefix}.contrat.yaml": _manifest(),
        f"{prefix}.1.0.fichiers.yaml": _content(control=False),
        f"{prefix}.1.1.fichiers.yaml": _content(control=True),
    }


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, _published())
    return sp


@pytest.fixture
async def anonymous(app: FastAPI) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def _diffusion(space: ApiSpace, key: str = KEY) -> str:
    return f"{space.base}/contrats/{key}/diffusion"


async def _share(space: ApiSpace, status: int = 201) -> dict[str, Any]:
    response = await space.client.post(_diffusion(space))
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _pages(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def _assert_inactive(response: Response) -> None:
    assert response.status_code == 404
    assert "Lien inactif" in response.text
    assert "Contrat de test" not in response.text and KEY not in response.text


# --- Critères 1 et 2 : créer le lien, l'ouvrir sans compte, choisir une version ---------------


async def test_creer_le_lien_et_l_ouvrir_sans_compte(
    space: ApiSpace, anonymous: AsyncClient
) -> None:
    state = (await space.client.get(_diffusion(space))).json()
    assert state == {"published": True, "can_share": True, "link": None}
    shared = await _share(space)
    link = shared["link"]
    assert link["path"].startswith("/public/contrats/") and len(link["path"]) == 17 + 43
    assert "@" in link["created_by"]
    assert link["created_at"]

    page = await anonymous.get(link["path"])
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    html = page.text
    assert "Contrat de test" in html and "Les échanges de fichiers" in html
    assert "Version 1.1" in html and "09/12/2026" in html  # mise à jour le
    assert "FICHIER_B" in html and "TypeLigne = TYPE_1" in html
    assert "Brouillon" not in html

    older = await anonymous.get(link["path"], params={"version": "1.0"})
    assert older.status_code == 200 and "Version 1.0" in older.text
    assert "Règles par valeur" not in older.text  # la 1.0 n'a pas de colonne qui commande
    pdf = await anonymous.get(f"{link['path']}/pdf", params={"version": "1.0"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == 'attachment; filename="ctr-test-1.0.pdf"'
    text = _pages(pdf.content)
    assert "Version 1.0" in text and "Brouillon" not in text

    unknown = await anonymous.get(link["path"], params={"version": "9.9"})
    assert unknown.status_code == 303 and unknown.headers["location"] == link["path"]

    # Créer à nouveau rend le même lien, actif.
    again = await _share(space, status=200)
    assert again["link"]["path"] == link["path"]


# --- Critère 3 : jamais un brouillon ; la publication apparaît --------------------------------


async def test_un_brouillon_n_apparait_pas_la_publication_si(
    space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = (await _share(space))["link"]["path"]
    noted = await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/1.1/note", json={"note": "Note en brouillon."}
    )
    assert noted.status_code == 200, noted.text
    shown = (await anonymous.get(path)).text
    assert "Note en brouillon." not in shown and "Brouillon" not in shown

    forge_edit(
        space,
        {
            f"{_FILES}.contrat.yaml": _manifest(
                note_11="Ajout de TYPE_2.", updated_11="2026-12-10T09:15:00+00:00"
            )
        },
    )
    published = (await anonymous.get(path)).text
    assert "Ajout de TYPE_2." in published and "10/12/2026" in published


# --- Critères 4 et 12 : désactiver ; réactiver donne une autre adresse ------------------------


async def test_desactiver_puis_reactiver(space: ApiSpace, anonymous: AsyncClient) -> None:
    path = (await _share(space))["link"]["path"]
    removed = await space.client.delete(_diffusion(space))
    assert removed.status_code == 200 and removed.json()["link"] is None
    _assert_inactive(await anonymous.get(path))
    _assert_inactive(await anonymous.get(f"{path}/pdf"))

    renewed = (await _share(space))["link"]["path"]
    assert renewed != path
    assert (await anonymous.get(renewed)).status_code == 200
    _assert_inactive(await anonymous.get(path))


# --- Critère 5 : sans « Contrats : diffuser » ------------------------------------------------


async def test_lecteur_voit_l_etat_sans_pouvoir_diffuser(app: FastAPI, space: ApiSpace) -> None:
    await _share(space)
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    writer = await _as(app, "omar@example.org", ["spaces:read", "contrats:read", "contrats:write"])
    outsider = await _as(app, "lea@example.org", ["spaces:read"])
    try:
        for who in (reader, writer):
            state = (await who.get(_diffusion(space))).json()
            assert state["can_share"] is False and state["published"] is True
            assert state["link"]["path"] is None and state["link"]["created_at"]
            assert (await who.post(_diffusion(space))).status_code == 403
            assert (await who.delete(_diffusion(space))).status_code == 403
        assert (await outsider.get(_diffusion(space))).status_code == 403
    finally:
        for who in (reader, writer, outsider):
            await who.aclose()


# --- Critère 6 : un secret inventé ou modifié ne se distingue pas d'un lien désactivé ---------


async def test_secret_invente_comme_lien_desactive(space: ApiSpace, anonymous: AsyncClient) -> None:
    path = (await _share(space))["link"]["path"]
    secret = path.rsplit("/", 1)[1]
    flipped = ("A" if secret[0] != "A" else "B") + secret[1:]
    invented = await anonymous.get(f"/public/contrats/{flipped}")
    malformed = await anonymous.get("/public/contrats/abc")
    await space.client.delete(_diffusion(space))
    revoked = await anonymous.get(path)
    for response in (invented, malformed, revoked):
        _assert_inactive(response)
    assert invented.text == malformed.text == revoked.text
    keep = ("content-type", "cache-control", "x-robots-tag", "referrer-policy",
            "content-security-policy")  # fmt: skip
    assert {k: invented.headers[k] for k in keep} == {k: revoked.headers[k] for k in keep}


# --- Critère 7 : rien d'autre que la page ; pas d'indexation ; pas de session ----------------


async def test_page_isolee_sans_session(space: ApiSpace, anonymous: AsyncClient) -> None:
    path = (await _share(space))["link"]["path"]
    page = await anonymous.get(path)
    assert page.headers["x-robots-tag"] == "noindex, nofollow"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert "set-cookie" not in page.headers
    html = page.text
    assert '<meta name="robots" content="noindex, nofollow">' in html
    assert "<script" not in html and "/api/" not in html
    hrefs = [part.split('"', 1)[0] for part in html.split('href="')[1:]]
    # Les liens restent dans la page : ses versions, son PDF, ou une ancre du document.
    assert hrefs and all(h.startswith((path, "#")) for h in hrefs)
    # Connecté ou non, la même page : la session n'est pas lue.
    logged = await space.client.get(path)
    assert logged.text == page.text


# --- Critères 8 et 9 : contrat retiré ; changement de domaine ---------------------------------


async def test_contrat_retire_puis_domaine_change(space: ApiSpace, anonymous: AsyncClient) -> None:
    path = (await _share(space))["link"]["path"]
    moved = {rel: None for rel in _published()}
    forge_edit(space, {**moved, **_published(domain="echanges")})
    page = await anonymous.get(path)
    assert page.status_code == 200 and "Contrat de test" in page.text

    forge_edit(space, {rel: None for rel in _published(domain="echanges")})
    _assert_inactive(await anonymous.get(path))


# --- Ticket D3 : une version qui a une vue se désigne par sa référence ------------------------

_VIEWS = "contrats/tests.ctr-livres"


def _with_views() -> dict[str, str | None]:
    """Le contrat d'une librairie publié sous deux vues, avec deux versions de même nom :
    `1.0@interne`, puis `1.0@partenaires` (la dernière), qui a un fichier joint."""
    return {
        "contrats/_reglages/vues.yaml": (
            "vues:\n- cle: partenaires\n  libelle: Partenaires\n  format: fichiers\n"
            "- cle: interne\n  libelle: Interne\n  format: fichiers\n"
        ),
        f"{_VIEWS}.contrat.yaml": """cle: CTR-LIVRES
nom: Catalogue de livres
format: fichiers
versions:
- version: '1.0'
  vue: interne
  contenu: fichiers/1.0@interne.yaml
  mis_a_jour_le: '2026-12-07T10:00:00+00:00'
- version: '1.0'
  vue: partenaires
  contenu: fichiers/1.0@partenaires.yaml
  mis_a_jour_le: '2026-12-08T10:00:00+00:00'
documents:
- cle: tarifs
  sujet: Grille des tarifs
  version: 1.0@partenaires
  fichier: tarifs.csv
""",
        f"{_VIEWS}.1.0@interne.fichiers.yaml": _content(control=False),
        f"{_VIEWS}.1.0@partenaires.fichiers.yaml": _content(control=True),
        f"{_VIEWS}.tarifs.piece-jointe.csv": "titre;prix\nRoman;12\n",
    }


async def test_version_avec_une_vue_ouverte_sans_boucle(
    space: ApiSpace, anonymous: AsyncClient
) -> None:
    forge_edit(space, _with_views())
    shared = await space.client.post(_diffusion(space, "CTR-LIVRES"))
    assert shared.status_code == 201, shared.text
    path = shared.json()["link"]["path"]

    # La dernière version publiée : `1.0` de la vue `partenaires`, sans redirection.
    page = await anonymous.get(path)
    assert page.status_code == 200, page.headers.get("location")
    assert "Version 1.0 (partenaires)" in page.text
    assert "TypeLigne = TYPE_1" in page.text  # le contenu de la vue partenaires

    # Chaque lien de la page répond, sans renvoyer à la page de départ.
    other = f"{path}?version=1.0%40interne"
    pdf = f"{path}/pdf?version=1.0%40partenaires"
    attachment = f"{path}/fichier?version=1.0%40partenaires&amp;document=tarifs"
    for href in (other, pdf, attachment):
        assert f'href="{href}"' in page.text, href
    interne = await anonymous.get(other)
    assert interne.status_code == 200
    assert "Version 1.0 (interne)" in interne.text and "TypeLigne = TYPE_1" not in interne.text
    got_pdf = await anonymous.get(pdf)
    assert got_pdf.status_code == 200 and got_pdf.headers["content-type"] == "application/pdf"
    assert "ctr-livres-1.0_partenaires.pdf" in got_pdf.headers["content-disposition"]
    got_file = await anonymous.get(attachment.replace("&amp;", "&"))
    assert got_file.status_code == 200 and got_file.content == b"titre;prix\nRoman;12\n"
    # Le fichier joint de la vue partenaires n'est pas celui de la vue interne.
    assert "tarifs.csv" not in interne.text
    hidden = await anonymous.get(
        f"{path}/fichier", params={"version": "1.0@interne", "document": "tarifs"}
    )
    assert hidden.status_code == 404

    # Le nom seul, ambigu entre deux vues, ne désigne aucune version : une seule
    # redirection vers la dernière publiée, qui répond.
    bare = await anonymous.get(path, params={"version": "1.0"})
    assert bare.status_code == 303 and bare.headers["location"] == path


# --- Critère 10 : un format sans rendu ne se diffuse pas ; un contrat non publié non plus ----
# (OpenAPI, GraphQL, WSDL et Avro se diffusent depuis les tickets 4fe25600, 9a218c2b, 48c488ed
# et c25b606e. Le test retire le rendu d'Avro, pour rester juste quel que soit `WITHOUT_PDF` ;
# le format `messages`, déclaré sans PDF, a son propre test dans test_contrats_messages_api.)


async def test_contrat_d_api_et_contrat_non_publie(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(RENDERERS, "avro")
    forge_edit(
        space, {"contrats/tests.ctr-api.contrat.yaml": "cle: CTR-API\nnom: API\nformat: avro\n"}
    )
    refused = await space.client.post(_diffusion(space, "CTR-API"))
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_share_unsupported")
    detail = (await space.client.get(f"{space.base}/contrats/CTR-API")).json()
    assert detail["shareable"] is False
    assert (await space.client.get(f"{space.base}/contrats/{KEY}")).json()["shareable"] is True

    created = await space.client.post(
        f"{space.base}/contrats",
        json={"key": "CTR-NEUF", "name": "Neuf", "format": "fichiers", "domain": "Tests"},
    )
    assert created.status_code == 201, created.text
    state = (await space.client.get(_diffusion(space, "CTR-NEUF"))).json()
    assert (state["published"], state["link"]) == (False, None)
    unpublished = await space.client.post(_diffusion(space, "CTR-NEUF"))
    assert (unpublished.status_code, unpublished.json()["error"]) == (409, "contract_not_published")


def _refs_containing(space: ApiSpace, text: str) -> list[str]:
    """Les branches de la forge dont un fichier contient `text`."""
    git_dir = space.url.removeprefix("file://")
    refs = subprocess.run(
        ["git", "--git-dir", git_dir, "for-each-ref", "--format=%(refname)"],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    return [
        ref
        for ref in refs
        if subprocess.run(
            ["git", "--git-dir", git_dir, "grep", "-q", "-F", text, ref], capture_output=True
        ).returncode
        == 0
    ]


# --- Critère 11 : le secret n'est ni dans le dépôt, ni dans les journaux ----------------------


async def test_secret_absent_du_depot_et_des_journaux(app: FastAPI, space: ApiSpace) -> None:
    path = (await _share(space))["link"]["path"]
    secret = path.rsplit("/", 1)[1]
    assert _refs_containing(space, secret) == []

    # Le journal d'accès d'uvicorn : la ligne garde sa forme, le secret est masqué.
    protect_access_logs()
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 0, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"{path}/pdf?version=1.0", "1.1", 200), None,
    )  # fmt: skip
    logging.getLogger("uvicorn.access").handle(record)
    assert secret not in record.getMessage()
    assert '"GET /public/contrats/***/pdf?version=1.0 HTTP/1.1" 200' in record.getMessage()

    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, object_label, detail::text AS detail FROM audit_log"
            " WHERE object_type = 'contract_public_link'"
        )
    assert [(r["action"], r["object_label"]) for r in rows] == [("created", KEY)]
    assert all(secret not in r["detail"] for r in rows)


# --- Ticket F9 : un contrat supprimé ferme son lien pour de bon --------------------------------


async def _publish(app: FastAPI, space: ApiSpace, comment: str) -> None:
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": comment})
    assert published.status_code == 200, published.text


async def _link_rows(app: FastAPI) -> list[Any]:
    async with app.state.pool.acquire() as conn:
        return list(
            await conn.fetch(
                "SELECT contract_key, revoked_at FROM contract_public_links ORDER BY created_at"
            )
        )


async def _delete_contract(space: ApiSpace, key: str = KEY) -> None:
    deleted = await space.client.delete(f"{space.base}/contrats/{key}")
    assert deleted.status_code in (200, 204), deleted.text


async def test_contrat_supprime_puis_cle_reprise_le_lien_reste_mort(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = (await _share(space))["link"]["path"]
    await _delete_contract(space)
    await _publish(app, space, "retire le contrat")
    _assert_inactive(await anonymous.get(path))
    rows = await _link_rows(app)
    assert [r["revoked_at"] is not None for r in rows] == [True]
    async with app.state.pool.acquire() as conn:
        audit = await conn.fetchrow(
            "SELECT action, object_label, detail FROM audit_log"
            " WHERE object_type = 'contract_public_link' ORDER BY id DESC LIMIT 1"
        )
    assert (audit["action"], audit["object_label"]) == ("deleted", KEY)
    assert audit["detail"]["reason"] == "contract_removed"

    # Un autre contrat reprend la clé : personne ne l'a diffusé.
    forge_edit(space, _published())
    _assert_inactive(await anonymous.get(path))
    _assert_inactive(await anonymous.get(f"{path}/pdf"))
    assert (await space.client.get(_diffusion(space))).json()["link"] is None


async def test_suppression_restee_au_brouillon_garde_le_lien(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = (await _share(space))["link"]["path"]
    await _delete_contract(space)
    page = await anonymous.get(path)
    assert page.status_code == 200 and "Contrat de test" in page.text
    reverted = await space.client.post(f"{space.base}/draft/revert", json={"all": True})
    assert reverted.status_code == 200, reverted.text
    # Le contrat change de domaine, puis une autre publication de l'espace : le lien d'un
    # contrat toujours publié reste ouvert.
    forge_edit(space, {rel: None for rel in _published()} | _published(domain="echanges"))
    created = await space.client.post(
        f"{space.base}/contrats",
        json={
            "key": "CTR-AUTRE",
            "name": "Autre contrat",
            "format": "fichiers",
            "domain": "tests",
        },
    )
    assert created.status_code == 201, created.text
    await _publish(app, space, "autre contrat")
    page = await anonymous.get(path)
    assert page.status_code == 200 and "Contrat de test" in page.text
    assert [r["revoked_at"] for r in await _link_rows(app)] == [None]


async def test_contrat_absorbe_garde_son_lien_apres_suppression(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    path = (await _share(space))["link"]["path"]
    # Un autre contrat, dans un autre domaine, déclare avoir absorbé CTR-TEST.
    absorbing = {
        rel.replace("tests.ctr-test", "echanges.ctr-suite"): text
        for rel, text in _published().items()
    }
    absorbing["contrats/echanges.ctr-suite.contrat.yaml"] = (
        _manifest()
        .replace("cle: CTR-TEST", "cle: CTR-SUITE")
        .replace("nom: Contrat de test", "nom: Contrat de test suite\nremplace:\n- CTR-TEST")
    )
    forge_edit(space, absorbing)
    await _delete_contract(space)
    await _publish(app, space, "retire l'ancien contrat")
    page = await anonymous.get(path)
    assert page.status_code == 200 and "Contrat de test suite" in page.text
    assert [r["revoked_at"] for r in await _link_rows(app)] == [None]


async def test_etat_publie_illisible_ne_ferme_pas_le_lien(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ossie_studio.contrats import public_links

    await _share(space)
    await _delete_contract(space)

    def unreadable(_root: Path, _keys: list[str]) -> list[str]:
        raise OSError("illisible")

    monkeypatch.setattr(public_links, "orphan_keys", unreadable)
    await _publish(app, space, "retire le contrat")
    assert [r["revoked_at"] for r in await _link_rows(app)] == [None]


def test_cles_orphelines_sans_conclure_sur_un_manifeste_illisible(tmp_path: Path) -> None:
    from ossie_studio.contrats.public_links import orphan_keys

    (tmp_path / "contrats").mkdir()
    for rel, text in _published().items():
        (tmp_path / rel).write_text(text or "", encoding="utf-8")
    assert orphan_keys(tmp_path, ["CTR-TEST", "ctr-test", "CTR-PARTI"]) == ["CTR-PARTI"]
    (tmp_path / "contrats/tests.ctr-casse.contrat.yaml").write_text(": [", encoding="utf-8")
    assert orphan_keys(tmp_path, ["CTR-PARTI"]) is None
