"""Écran « Séquences » côté serveur (feature docflow 63b54833, epic « Cartographie —
diagrammes de séquence ») : vérifier et importer un fichier Mermaid (gardé tel quel),
créer, rattacher, lire le contenu pour l'éditeur, enregistrer, supprimer ; la fiche d'un
objet connaît ses séquences ; droits."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.sequence import annex_path, sequence_path
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space

PASSWORD = "motdepasse-solide"
MERMAID = """sequenceDiagram
  participant C as Client
  participant A as API
  %% @m-7f3a
  C->>A: Créer la commande
"""


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/interaction.schema.yaml": (
                "title: Interaction applicative\nx-archimate: ApplicationInteraction\n"
                "x-details: sequence\ntype: object\n"
            ),
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
            "cartographie/objets/interaction/int-commande.yaml": (
                "cle: INT-COMMANDE\ntype: interaction\nnom: Commande\n"
            ),
            "cartographie/objets/application/app-boutique.yaml": (
                "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
            ),
            "cartographie/objets/application/app-erp.yaml": (
                "cle: APP-ERP\ntype: application\nnom: ERP\n"
            ),
            "cartographie/objets/flux/flx-commande.yaml": (
                "cle: FLX-COMMANDE\ntype: flux\nsource: application/APP-BOUTIQUE\n"
                "cible: application/APP-ERP\nnom: Commande\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
        },
    )
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/sequences{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def test_verifier_puis_importer_un_fichier_mermaid(space: ApiSpace) -> None:
    """Le Mermaid est rangé tel quel sous sequences/<clé>.mmd, le nom et le rattachement
    dans l'annexe ; les deux fichiers sont dans le brouillon."""
    checked = await space.client.post(
        _url(space, "/verifier"), json={"content": MERMAID, "filename": "commande.mmd"}
    )
    assert checked.status_code == 200, checked.text
    assert checked.json() == {
        "valid": True,
        "error": None,
        "name": "commande",
        "suggested_key": "SEQ-COMMANDE",
    }
    refused = await space.client.post(
        _url(space, "/verifier"), json={"content": "flowchart LR\n", "filename": "x.mmd"}
    )
    assert refused.json()["valid"] is False
    assert refused.json()["error"]["code"] == "sequence_not_mermaid"

    imported = await space.client.post(
        _url(space, "/importer"),
        json={
            "key": "SEQ-COMMANDE",
            "name": "Passage de commande",
            "content": MERMAID,
            "detail_of": "INT-COMMANDE",
        },
    )
    assert imported.status_code == 201, imported.text
    item: dict[str, Any] = imported.json()
    assert (item["key"], item["name"], item["state"]) == (
        "SEQ-COMMANDE",
        "Passage de commande",
        "created",
    )
    assert item["detail_of"] == {
        "key": "INT-COMMANDE",
        "ref": "interaction/INT-COMMANDE",
        "name": "Commande",
        "exists": True,
    }
    assert {sequence_path("SEQ-COMMANDE"), annex_path("SEQ-COMMANDE")} <= await _draft_paths(space)
    detail = (await space.client.get(_url(space, "/SEQ-COMMANDE"))).json()
    assert detail["content"] == MERMAID
    assert "detaille: interaction/INT-COMMANDE" in detail["annex"]
    assert detail["problems"] == []
    listed = (await space.client.get(_url(space))).json()["sequences"]
    assert [s["key"] for s in listed] == ["SEQ-COMMANDE"]
    # La fiche de l'interaction connaît la séquence qui la détaille.
    card = await space.client.get(f"{space.base}/cartographie/objets/interaction/INT-COMMANDE")
    assert card.json()["sequences"] == ["SEQ-COMMANDE"]


async def test_creer_rattacher_detacher(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"key": "SEQ-NEUVE", "name": "Neuve", "detail_of": None}
    )
    assert created.status_code == 201, created.text
    assert created.json()["detail_of"] is None
    missing = await space.client.post(_url(space), json={"key": "SEQ-X", "name": " "})
    assert (missing.status_code, missing.json()["error"]) == (400, "carto_sequence_name_missing")
    attached = await space.client.post(
        _url(space, "/SEQ-NEUVE/rattacher"), json={"detail_of": "interaction/INT-COMMANDE"}
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["detail_of"]["ref"] == "interaction/INT-COMMANDE"
    wrong = await space.client.post(
        _url(space, "/SEQ-NEUVE/rattacher"), json={"detail_of": "application/APP-ERP"}
    )
    assert (wrong.status_code, wrong.json()["error"]) == (400, "carto_sequence_invalid")
    assert [p["code"] for p in wrong.json()["error_args"]["problems"]] == [
        "sequence_detail_not_sequence"
    ]
    detached = await space.client.post(_url(space, "/SEQ-NEUVE/rattacher"), json={})
    assert detached.json()["detail_of"] is None
    exists = await space.client.post(_url(space), json={"key": "SEQ-NEUVE", "name": "Encore"})
    assert (exists.status_code, exists.json()["error"]) == (409, "carto_sequence_exists")


async def test_contenu_pour_l_editeur_puis_enregistrer(space: ApiSpace) -> None:
    """Ce que reçoit le composant (`setSource({ mermaid, extend })`), et l'enregistrement
    de ce qu'il rend : le nom et le rattachement absents de l'annexe rendue sont repris."""
    await space.client.post(
        _url(space, "/importer"),
        json={"key": "SEQ-C", "name": "C", "content": MERMAID, "detail_of": "INT-COMMANDE"},
    )
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["mermaid"] == MERMAID
    assert content["extend"] == {"version": 1, "nom": "C", "detaille": "interaction/INT-COMMANDE"}
    assert [r["ref"] for r in content["references"]] == ["interaction/INT-COMMANDE"]
    edited = MERMAID + "  A-->>C: 201 Created\n"
    extend = {
        "version": 1,
        "items": {
            "C": {"objet": "application/APP-BOUTIQUE"},
            "A": {"objet": "application/APP-ERP", "description": "L'**ERP**."},
            "m-7f3a": {"flux": "flux/FLX-COMMANDE"},
        },
    }
    saved = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": edited, "extend": extend}
    )
    assert saved.status_code == 200, saved.text
    assert (saved.json()["participants_linked"], saved.json()["messages_linked"]) == (2, 1)
    assert saved.json()["name"] == "C"
    after = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert after["mermaid"] == edited
    assert after["extend"]["detaille"] == "interaction/INT-COMMANDE"
    assert after["extend"]["items"]["A"]["description"] == "L'**ERP**."
    bad = await space.client.put(
        _url(space, "/SEQ-C"),
        json={"mermaid": edited, "extend": {"items": {"m-7f3a": {"flux": "flux/FLX-ABSENT"}}}},
    )
    assert (bad.status_code, bad.json()["error"]) == (400, "carto_sequence_invalid")
    not_mermaid = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": "flowchart LR\n", "extend": None}
    )
    assert not_mermaid.json()["error"] == "carto_sequence_not_mermaid"


async def test_supprimer(space: ApiSpace) -> None:
    await space.client.post(_url(space), json={"key": "SEQ-A", "name": "A"})
    deleted = await space.client.delete(_url(space, "/SEQ-A"))
    assert deleted.status_code == 200, deleted.text
    assert (await space.client.get(_url(space, "/SEQ-A"))).status_code == 404
    assert (await space.client.get(_url(space))).json()["sequences"] == []
    assert forge_read(space, "cartographie/objets/interaction/int-commande.yaml") is not None


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Sans `cartographie:write`, la liste et la fiche se lisent ; ni création, ni import,
    ni rattachement, ni enregistrement, ni suppression."""
    forge_edit(space, {sequence_path("SEQ-A"): MERMAID})
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        assert (await ana.get(_url(space))).status_code == 200
        assert (await ana.get(_url(space, "/SEQ-A"))).status_code == 200
        assert (await ana.get(_url(space, "/SEQ-A/contenu"))).status_code == 200
        assert (await ana.post(_url(space), json={"key": "SEQ-B", "name": "B"})).status_code == 403
        importing = await ana.post(_url(space, "/importer"), json={"key": "SEQ-B", "content": ""})
        assert importing.status_code == 403
        assert (await ana.post(_url(space, "/SEQ-A/rattacher"), json={})).status_code == 403
        saving = await ana.put(_url(space, "/SEQ-A"), json={"mermaid": MERMAID})
        assert saving.status_code == 403
        assert (await ana.delete(_url(space, "/SEQ-A"))).status_code == 403


async def test_boite_a_outils_apercu_et_composant_servi(space: ApiSpace) -> None:
    """La boîte à outils montre tous les objets (types non restreints) et les relations
    Flux ; la liste donne l'aperçu lu par le parseur du composant ; le composant
    urban-sequence est servi par l'application, sans cache."""
    await space.client.post(
        _url(space, "/importer"), json={"key": "SEQ-C", "name": "C", "content": MERMAID}
    )
    tools = (await space.client.get(_url(space, "/SEQ-C/outils"))).json()
    # Par nom : Boutique, Commande, ERP.
    assert [o["ref"] for o in tools["objets"]] == [
        "application/APP-BOUTIQUE",
        "interaction/INT-COMMANDE",
        "application/APP-ERP",
    ]
    assert tools["objets"][0]["icon"].startswith("<svg")
    assert tools["objets"][0]["type_label"] == "Application"
    assert tools["flux"] == [
        {
            "ref": "flux/FLX-COMMANDE",
            "key": "FLX-COMMANDE",
            "name": "Commande",
            "source": "application/APP-BOUTIQUE",
            "target": "application/APP-ERP",
            "source_name": "Boutique",
            "target_name": "ERP",
        }
    ]
    [item] = (await space.client.get(_url(space))).json()["sequences"]
    assert (item["participants_count"], item["messages_count"]) == (2, 1)
    assert item["preview"]["participants"][0] == {
        "id": "C",
        "label": "Client",
        "type": "participant",
    }
    assert item["preview"]["messages"] == [{"from": "C", "to": "A", "arrow": "solid-arrow"}]
    unreadable = await space.client.post(
        _url(space, "/verifier"),
        json={"content": "sequenceDiagram\n  end\n", "filename": "x.mmd"},
    )
    assert unreadable.json()["error"]["code"] == "sequence_unreadable"
    module = await space.client.get("/api/sequence/urban-sequence.js")
    assert module.status_code == 200
    assert module.headers["cache-control"] == "no-cache"
    assert (await space.client.get("/api/sequence/urban-sequence.css")).status_code == 200
