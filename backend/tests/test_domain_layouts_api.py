"""Mise en page des diagrammes d'un domaine, par l'API (ticket docflow 05744921) : les
routes de lecture et d'écriture, les droits, le brouillon et la publication. Les règles
des fichiers `.class.yaml` eux-mêmes sont dans `tests/test_domain_layouts.py`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential
from tests.test_documentation_copies import _as
from tests.test_domain_files_api import VENTES_FILES, _draft_paths, _ventes

DOMAIN = {"Client web": {"x": 40, "y": 60}, "Commande": {"x": 320.5, "y": 60}}
DATASET = {"Client web": {"x": 0, "y": 0}, "Panier": {"x": 280, "y": -12.25}}
EMPTY = {"positions": {}, "extend": {"version": 1, "items": {}}, "ignored": []}
EMPTY_DATASET = {"positions": {}, "ignored": []}
JSON = {"content-type": "application/json"}
CLASS_TEXT = (
    "positions:\n  Client web:\n    x: 40\n    y: 60\n  Commande:\n    x: 320.5\n    y: 60\n"
    "version: 1\n"
)


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _dataset_layout(domain: str, dataset: str) -> str:
    return f"{domain}/datasets/{dataset}/diagram/layout"


async def _publish(sp: ApiSpace, app: FastAPI, comment: str) -> None:
    await set_credential(app, sp)
    published = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": comment})
    assert published.status_code == 200, published.text
    assert await _draft_paths(sp) == {}


async def test_mise_en_page_du_domaine_brouillon_et_publication(sp: ApiSpace, app: FastAPI) -> None:
    """Critères 1, 3, 4, 12 et 13 : la mise en page est une modification du brouillon
    comme une autre, seule dans son fichier ; elle se publie."""
    domain = await _ventes(sp)
    layout = f"{domain}/diagram/layout"
    await _publish(sp, app, "ventes")

    # Critère 4 : fichier absent, aucune position, sans erreur.
    empty = await sp.client.get(layout)
    assert (empty.status_code, empty.json()) == (200, EMPTY)

    written = await sp.client.put(layout, json={"positions": DOMAIN})
    assert written.status_code == 200, written.text
    body = written.json()
    assert (body["positions"], body["ignored"]) == (DOMAIN, [])
    # L'annexe à donner au composant, par identifiant de boîte du diagramme du domaine.
    diagram = (await sp.client.get(f"{domain}/diagram")).json()
    ids = {e["dataset"]: e["id"] for e in diagram["entities"]}
    assert ids == {"Client web": "Client_web", "Commande": "Commande", "Panier": "Panier"}
    assert body["extend"] == {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 40, "y": 60}},
            "Commande": {"position": {"x": 320.5, "y": 60}},
        },
    }
    assert (await sp.client.get(layout)).json() == body
    # Critères 1 et 12 : le seul changement à publier est ce fichier.
    assert await _draft_paths(sp) == {"domaines/ventes.class.yaml": "created"}
    # Critère 13 : la même mise en page, renvoyée dans un autre ordre, ne change rien.
    again = await sp.client.put(layout, json={"positions": dict(reversed(DOMAIN.items()))})
    assert again.status_code == 200 and again.json() == body
    assert await _draft_paths(sp) == {"domaines/ventes.class.yaml": "created"}

    before = {path: forge_read(sp, path) for path in VENTES_FILES}
    await _publish(sp, app, "mise en page")
    assert forge_read(sp, "domaines/ventes.class.yaml") == CLASS_TEXT
    # Critère 1 : aucun autre fichier du domaine n'a changé d'un octet.
    assert {path: forge_read(sp, path) for path in VENTES_FILES} == before
    assert None not in before.values()
    assert (await sp.client.get(layout)).json() == body

    # Une position déplacée : une modification ; la dernière retirée : le fichier part.
    moved = {"Commande": {"x": 1, "y": 2}}
    assert (await sp.client.put(layout, json={"positions": moved})).json()["positions"] == moved
    assert await _draft_paths(sp) == {"domaines/ventes.class.yaml": "modified"}
    cleared = await sp.client.put(layout, json={"positions": {}})
    assert (cleared.status_code, cleared.json()) == (200, EMPTY)
    assert await _draft_paths(sp) == {"domaines/ventes.class.yaml": "deleted"}
    await _publish(sp, app, "sans mise en page")
    assert forge_read(sp, "domaines/ventes.class.yaml") is None


async def test_mise_en_page_d_un_dataset_independante(sp: ApiSpace, app: FastAPI) -> None:
    """Critères 2, 5, 6 et 7 : un fichier par dataset, qui suit son dataset."""
    domain = await _ventes(sp)
    await _publish(sp, app, "ventes")
    assert (await sp.client.put(f"{domain}/diagram/layout", json={"positions": DOMAIN})).is_success
    own = _dataset_layout(domain, "Client web")
    written = await sp.client.put(own, json={"positions": DATASET})
    assert written.status_code == 200, written.text
    assert written.json() == {"positions": DATASET, "ignored": []}
    assert (await sp.client.get(own)).json() == {"positions": DATASET, "ignored": []}
    # Critère 2 : deux fichiers, deux mises en page indépendantes.
    assert await _draft_paths(sp) == {
        "domaines/ventes.class.yaml": "created",
        "domaines/ventes.client-web.class.yaml": "created",
    }
    assert (await sp.client.get(f"{domain}/diagram/layout")).json()["positions"] == DOMAIN
    assert (await sp.client.get(_dataset_layout(domain, "Commande"))).json() == EMPTY_DATASET
    await _publish(sp, app, "mises en page")
    assert forge_read(sp, "domaines/ventes.class.yaml") == CLASS_TEXT

    # Critère 6 : renommer le dataset renomme son fichier, ses positions suivent.
    renamed = {
        "name": "Client",
        "consultable": True,
        "source": "crm.client",
        "description": "Le dataset Client web.",
        "fields": [{"name": "id", "expression": "id", "datatype": "Integer", "previous": "id"}],
        "confirm": True,
    }
    r = await sp.client.put(f"{domain}/datasets/Client web", json=renamed)
    assert r.status_code == 200, r.text
    paths = await _draft_paths(sp)
    assert paths["domaines/ventes.client-web.class.yaml"] == "deleted"
    assert paths["domaines/ventes.client.class.yaml"] == "created"
    assert paths["domaines/ventes.class.yaml"] == "modified"
    assert (await sp.client.get(_dataset_layout(domain, "Client"))).json()["positions"] == {
        "Client": DATASET["Client web"],
        "Panier": DATASET["Panier"],
    }
    assert (await sp.client.get(f"{domain}/diagram/layout")).json()["positions"] == {
        "Client": DOMAIN["Client web"],
        "Commande": DOMAIN["Commande"],
    }
    missing = await sp.client.get(own)
    assert (missing.status_code, missing.json()["error"]) == (404, "dataset_not_found")

    # Critère 5 : retirer un dataset retire sa position partout, et son fichier.
    around = {"Client": {"x": 5, "y": 5}, "Panier": DATASET["Panier"]}
    placed = await sp.client.put(_dataset_layout(domain, "Panier"), json={"positions": around})
    assert placed.json() == {"positions": around, "ignored": []}
    assert (await sp.client.delete(f"{domain}/datasets/Client")).status_code == 204
    paths = await _draft_paths(sp)
    assert "domaines/ventes.client.class.yaml" not in paths
    assert paths["domaines/ventes.client-web.class.yaml"] == "deleted"
    assert (await sp.client.get(f"{domain}/diagram/layout")).json()["positions"] == {
        "Commande": DOMAIN["Commande"]
    }
    assert (await sp.client.get(_dataset_layout(domain, "Panier"))).json() == {
        "positions": {"Panier": DATASET["Panier"]},
        "ignored": [],
    }
    assert paths["domaines/ventes.panier.class.yaml"] == "created"

    # Critère 7 : supprimer le domaine emporte toutes ses mises en page.
    assert (await sp.client.delete(domain)).status_code == 204
    paths = await _draft_paths(sp)
    assert all(state == "deleted" for state in paths.values()), paths
    assert "domaines/ventes.class.yaml" in paths
    assert "domaines/ventes.panier.class.yaml" not in paths  # jamais publié : rien à supprimer
    await _publish(sp, app, "sans le domaine")
    assert forge_read(sp, "domaines/ventes.class.yaml") is None
    assert forge_read(sp, "domaines/ventes.client-web.class.yaml") is None


async def test_annexe_du_composant_en_entree(sp: ApiSpace) -> None:
    """L'écran peut renvoyer l'annexe du composant telle quelle au diagramme du domaine :
    seules les positions des boîtes connues sont gardées, rangées par nom de dataset."""
    domain = await _ventes(sp)
    layout = f"{domain}/diagram/layout"
    annex = {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 12, "y": 34}, "description": "ignorée"},
            "Commande": {"description": "sans position"},
            "Disparue": {"position": {"x": 9, "y": 9}},
        },
    }
    written = await sp.client.put(layout, json={"extend": annex})
    assert written.status_code == 200, written.text
    assert written.json() == {
        "positions": {"Client web": {"x": 12, "y": 34}},
        "extend": {"version": 1, "items": {"Client_web": {"position": {"x": 12, "y": 34}}}},
        "ignored": [],
    }
    # Une annexe sans aucune boîte placée retire la mise en page.
    cleared = await sp.client.put(layout, json={"extend": {"version": 1, "items": {}}})
    assert (cleared.status_code, cleared.json()) == (200, EMPTY)
    # Une position envoyée par nom pour un dataset inconnu n'est pas gardée, et c'est dit.
    sent = await sp.client.put(
        layout, json={"positions": {"Commande": {"x": 1, "y": 2}, "Fantôme": {"x": 3, "y": 4}}}
    )
    assert sent.json()["positions"] == {"Commande": {"x": 1, "y": 2}}
    assert sent.json()["ignored"] == ["Fantôme"]
    assert (await sp.client.get(layout)).json()["ignored"] == []
    # Le diagramme d'un dataset n'est pas encore généré (ticket 947f7416) : sa mise en
    # page s'échange par nom de dataset seulement.
    refused = await sp.client.put(_dataset_layout(domain, "Commande"), json={"extend": annex})
    assert refused.status_code == 422, refused.text


@pytest.mark.parametrize(
    ("dataset", "position"),
    [
        ("Commande", b'{"x": "12", "y": 3}'),  # texte à la place d'un nombre
        # Nombres non finis (`NaN`, `1e999`) : refusés dès la lecture du corps, pour toute
        # l'API (décision de Gael, ticket c2fd0ee1), voir le test suivant.
        ("Commande", b'{"x": 1}'),
        ("Commande", b'"ici"'),
        ("Fantome", b'{"x": true, "y": 3}'),  # refusée même pour un dataset inconnu
    ],
)
async def test_valeur_invalide_refusee_rien_ecrit(
    sp: ApiSpace, dataset: str, position: bytes
) -> None:
    """Critère 9 : un code d'erreur stable, et rien n'est écrit — pour le diagramme du
    domaine comme pour celui d'un dataset."""
    domain = await _ventes(sp)
    before = await _draft_paths(sp)
    payload = b'{"positions": {"%s": %s}}' % (dataset.encode(), position)
    for layout in (f"{domain}/diagram/layout", _dataset_layout(domain, "Commande")):
        assert (await sp.client.put(layout, json={"positions": DOMAIN})).is_success
        kept = (await sp.client.get(layout)).json()
        refused = await sp.client.put(layout, content=payload, headers=JSON)
        assert refused.status_code == 400, refused.text
        assert refused.json() == {
            "error": "diagram_position_invalid",
            "error_args": {"detail": dataset},
        }
        assert (await sp.client.get(layout)).json() == kept
    assert await _draft_paths(sp) == {
        **before,
        "domaines/ventes.class.yaml": "created",
        "domaines/ventes.commande.class.yaml": "created",
    }


@pytest.mark.parametrize("position", [b'{"x": 1e999, "y": 3}', b'{"x": NaN, "y": 3}'])
async def test_position_non_finie_refusee_a_la_lecture_rien_ecrit(
    sp: ApiSpace, position: bytes
) -> None:
    """Décision de Gael (ticket c2fd0ee1) : refus nommé dès la lecture du corps."""
    domain = await _ventes(sp)
    layout = f"{domain}/diagram/layout"
    assert (await sp.client.put(layout, json={"positions": DOMAIN})).is_success
    kept = (await sp.client.get(layout)).json()
    payload = b'{"positions": {"Commande": %s}}' % position
    refused = await sp.client.put(layout, content=payload, headers=JSON)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error_args"]["problems"] == [
        {"field": "", "type": "json_number_not_finite"}
    ]
    assert (await sp.client.get(layout)).json() == kept


@pytest.mark.parametrize(
    ("payload", "code", "detail"),
    [
        (
            b'{"extend": {"version": 1, "items": {"Commande": {"position": {"x": "a", "y": 1}}}}}',
            "diagram_position_invalid",
            "Commande",
        ),
        (
            b'{"extend": {"version": 1, "items": {"Client_web": {"position": null}}}}',
            "diagram_position_invalid",
            "Client web",
        ),
        (b'{"extend": {"version": 1, "items": [1, 2]}}', "diagram_layout_invalid", ""),
        (b'{"extend": {"version": 1}}', "diagram_layout_invalid", ""),
        (b"{}", "diagram_layout_invalid", ""),
        (b'{"positions": {}, "extend": {"version": 1, "items": {}}}', "diagram_layout_invalid", ""),
    ],
)
async def test_annexe_ou_demande_inexploitable_refusee(
    sp: ApiSpace, payload: bytes, code: str, detail: str
) -> None:
    """Critère 9, diagramme du domaine : une position invalide dans l'annexe est refusée
    et non ignorée ; une demande sans positions exploitables n'efface pas la mise en page."""
    domain = await _ventes(sp)
    layout = f"{domain}/diagram/layout"
    assert (await sp.client.put(layout, json={"positions": DOMAIN})).is_success
    kept = (await sp.client.get(layout)).json()
    refused = await sp.client.put(layout, content=payload, headers=JSON)
    assert (refused.status_code, refused.json()["error"]) == (400, code), refused.text
    assert refused.json()["error_args"] == {"detail": detail}
    assert (await sp.client.get(layout)).json() == kept


async def test_dataset_ou_domaine_inexistant_introuvable(sp: ApiSpace) -> None:
    """Critère 10."""
    domain = await _ventes(sp)
    absent = f"{sp.base}/domains/absent"
    for url, code in (
        (_dataset_layout(domain, "Fantôme"), "dataset_not_found"),
        (f"{absent}/diagram/layout", "domain_not_found"),
        (_dataset_layout(absent, "Commande"), "domain_not_found"),
    ):
        read = await sp.client.get(url)
        assert (read.status_code, read.json()["error"]) == (404, code), url
        written = await sp.client.put(url, json={"positions": DOMAIN})
        assert (written.status_code, written.json()["error"]) == (404, code), url
    missing = await sp.client.get(_dataset_layout(domain, "Fantôme"))
    assert missing.json()["error_args"] == {"detail": "Fantôme"}
    assert not any(path.endswith(".class.yaml") for path in await _draft_paths(sp))


async def test_droits_lecture_et_ecriture(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 11 : lire demande `curation:read`, écrire `curation:write`."""
    domain = await _ventes(sp)
    layouts = (f"{domain}/diagram/layout", _dataset_layout(domain, "Commande"))
    for layout in layouts:
        assert (await sp.client.put(layout, json={"positions": DOMAIN})).is_success
    await _publish(sp, app, "ventes et mises en page")
    for email, capabilities, read, write in (
        ("sans@example.org", ["spaces:read", "sources:read"], 403, 403),
        ("lecture@example.org", ["spaces:read", "curation:read"], 200, 403),
        ("ecriture@example.org", ["spaces:read", "curation:read", "curation:write"], 200, 200),
    ):
        person = await _as(app, email, capabilities)
        try:
            for layout in layouts:
                got = await person.get(layout)
                assert got.status_code == read, (email, got.text)
                if read == 200:
                    assert got.json()["positions"] == DOMAIN
                put = await person.put(layout, json={"positions": {"Commande": {"x": 5, "y": 5}}})
                assert put.status_code == write, (email, put.text)
                if write == 200:
                    moved = (await person.get(layout)).json()["positions"]
                    assert moved == {"Commande": {"x": 5, "y": 5}}
        finally:
            await person.aclose()
    # Une écriture refusée n'a rien changé ; celle de la troisième personne est dans son
    # brouillon à elle, pas dans ce qui est publié ni dans le brouillon d'une autre.
    for layout in layouts:
        assert (await sp.client.get(layout)).json()["positions"] == DOMAIN
    assert forge_read(sp, "domaines/ventes.class.yaml") == CLASS_TEXT


async def test_fichier_ecrit_a_la_main(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 8 par l'API : la position d'un dataset inconnu est ignorée et signalée ; un
    fichier invalide est refusé à la lecture de la mise en page, pas à celle du domaine."""
    domain = await _ventes(sp)
    layout = f"{domain}/diagram/layout"
    await _publish(sp, app, "ventes")
    hand = "version: 1\npositions:\n  Commande: {x: 1, y: 2}\n  Fantôme: {x: 3, y: 4}\n"
    forge_edit(sp, {"domaines/ventes.class.yaml": hand})
    read = await sp.client.get(layout)
    assert read.status_code == 200, read.text
    assert read.json()["positions"] == {"Commande": {"x": 1, "y": 2}}
    assert read.json()["ignored"] == ["Fantôme"]
    # Retirée à l'écriture suivante.
    moved: dict[str, Any] = {"Commande": {"x": 7, "y": 8}}
    assert (await sp.client.put(layout, json={"positions": moved})).json()["ignored"] == []
    assert (await sp.client.get(layout)).json()["ignored"] == []
    await _publish(sp, app, "mise en page reprise")
    assert "Fantôme" not in (forge_read(sp, "domaines/ventes.class.yaml") or "")

    forge_edit(sp, {"domaines/ventes.class.yaml": "version: 1\npositions:\n  Commande: ici\n"})
    refused = await sp.client.get(layout)
    assert (refused.status_code, refused.json()["error"]) == (400, "class_document_invalid")
    assert refused.json()["error_args"]["detail"].startswith(
        "ventes.class.yaml : positions/Commande : "
    )
    # Le domaine, lui, s'ouvre et se liste : un `.class.yaml` n'est ni un domaine ni un
    # dataset (critère 14).
    opened = await sp.client.get(domain)
    assert opened.status_code == 200 and opened.json()["warnings"] == []
    assert [d["name"] for d in opened.json()["datasets"]] == ["Client web", "Commande", "Panier"]
    listed = (await sp.client.get(f"{sp.base}/domains")).json()["domains"]
    assert [d["name"] for d in listed] == ["ventes"]
    assert (await sp.client.get(f"{domain}/diagram")).status_code == 200
