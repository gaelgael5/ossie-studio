"""Onglet « Décisions » côté serveur (ticket docflow c5a78542, epic « Cartographie —
décisions DMN ») : vérifier et importer un fichier DMN (gardé tel quel), créer,
rattacher, supprimer ; la fiche d'un objet connaît ses décisions ; droits."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import decision_path, new_decision_xml, with_definitions_id
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
DISH = (Path(__file__).parent / "fixtures" / "dmn" / "dmnjs-dish-1_3.dmn").read_text("utf-8")


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/decision.schema.yaml": (
                "title: Décision\nx-archimate: BusinessProcess\nx-details: dmn\ntype: object\n"
            ),
            "cartographie/types/processus.schema.yaml": (
                "title: Processus\nx-archimate: BusinessProcess\nx-details: bpmn\ntype: object\n"
            ),
            "cartographie/objets/decision/dec-remise.yaml": (
                "cle: DEC-REMISE\ntype: decision\nnom: Remise client\n"
            ),
            "cartographie/objets/processus/prc-vente.yaml": (
                "cle: PRC-VENTE\ntype: processus\nnom: Vente\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
        },
    )
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/decisions{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def test_verifier_puis_importer_un_fichier_dmnjs(space: ApiSpace) -> None:
    """Critère 1 : vérifications et aperçu ; rangé sous decisions/<clé>.dmn, contenu
    identique hormis l'`id` ; commit local (dans le brouillon)."""
    checked = await space.client.post(
        _url(space, "/verifier"), json={"content": DISH, "filename": "dish.dmn"}
    )
    assert checked.status_code == 200, checked.text
    body: dict[str, Any] = checked.json()
    assert body["valid"] and body["has_diagram"] and body["version"] == "1.3"
    assert (body["decisions"], body["inputs"], body["sources"]) == (3, 2, 2)
    assert body["unattached_inputs"] == 2
    assert (body["name"], body["suggested_key"]) == ("Dish", "DMN-DISH")
    assert {b["kind"] for b in body["preview"]["boxes"]} >= {"decision", "input", "source"}

    imported = await space.client.post(
        _url(space, "/importer"), json={"key": "DMN-DISH", "name": "Dish", "content": DISH}
    )
    assert imported.status_code == 201, imported.text
    item = imported.json()
    assert (item["key"], item["path"], item["state"]) == (
        "DMN-DISH",
        "cartographie/decisions/dmn-dish.dmn",
        "created",
    )
    assert item["detail_of"] is None
    detail = (await space.client.get(_url(space, "/DMN-DISH"))).json()
    assert detail["content"] == with_definitions_id(DISH, "DMN-DISH")
    assert decision_path("DMN-DISH") in await _draft_paths(space)
    listed = (await space.client.get(_url(space))).json()["decisions"]
    assert [d["key"] for d in listed] == ["DMN-DISH"]


async def test_import_invalide_ou_sans_dessin_refuse(space: ApiSpace) -> None:
    """Critère 2 : refusé avec le message, rien n'est écrit."""
    checked = await space.client.post(_url(space, "/verifier"), json={"content": "<pas du xml"})
    assert checked.json()["valid"] is False
    assert checked.json()["error"]["code"] == "decision_unreadable"
    bad = await space.client.post(
        _url(space, "/importer"), json={"key": "DMN-X", "content": "<pas du xml"}
    )
    assert (bad.status_code, bad.json()["error"]) == (400, "carto_decision_unreadable")
    no_drawing = DISH.split("<dmndi:DMNDI>")[0] + "</definitions>\n"
    refused = await space.client.post(
        _url(space, "/importer"), json={"key": "DMN-X", "content": no_drawing}
    )
    assert refused.json()["error"] == "carto_decision_invalid"
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {"decision_no_diagram"}
    assert (await space.client.get(_url(space))).json()["decisions"] == []


async def test_creer_le_detail_depuis_la_fiche_puis_rattacher(space: ApiSpace) -> None:
    """Critères 3 et 4 : une décision créée pour DEC-REMISE la détaille ; un processus
    métier (`x-details: bpmn`) ne peut pas en avoir."""
    created = await space.client.post(
        _url(space),
        json={"key": "DMN-REMISE", "name": "Remise", "detail_of": "decision/DEC-REMISE"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["detail_of"]["ref"] == "decision/DEC-REMISE"
    assert created.json()["decisions"] == 1
    obj = (await space.client.get(f"{space.base}/cartographie/objets/decision/DEC-REMISE")).json()
    assert obj["decisions"] == ["DMN-REMISE"]

    wrong = await space.client.post(
        _url(space), json={"key": "DMN-VENTE", "name": "Vente", "detail_of": "processus/PRC-VENTE"}
    )
    assert wrong.json()["error"] == "carto_decision_invalid"
    assert {p["code"] for p in wrong.json()["error_args"]["problems"]} == {
        "decision_detail_not_dmn"
    }

    # Rattacher, puis retirer le rattachement : seule la référence change.
    detached = await space.client.post(_url(space, "/DMN-REMISE/rattacher"), json={})
    assert detached.status_code == 200, detached.text
    assert detached.json()["detail_of"] is None
    again = await space.client.post(
        _url(space, "/DMN-REMISE/rattacher"), json={"detail_of": "DEC-REMISE"}
    )
    assert again.json()["detail_of"]["key"] == "DEC-REMISE"
    # Supprimer : le fichier part, l'objet reste.
    deleted = await space.client.delete(_url(space, "/DMN-REMISE"))
    assert deleted.status_code == 200, deleted.text
    assert (await space.client.get(_url(space, "/DMN-REMISE"))).status_code == 404
    obj = await space.client.get(f"{space.base}/cartographie/objets/decision/DEC-REMISE")
    assert obj.status_code == 200 and obj.json()["decisions"] == []


async def test_une_decision_detaille_un_objet_verrouille(space: ApiSpace) -> None:
    """Gael (13/12/2026) : « le verrouillage de l'objet ne sert qu'à empêcher de modifier
    l'objet, pas à empêcher de le référencer ». Vers un objet verrouillé : créer, importer
    (objet choisi ou porté par le fichier), détacher par l'éditeur et supprimer passent ;
    la règle du 06/12 (tickets fb3e6ee5 et 8e3d90ce) qui le refusait est levée."""
    lock = f"{space.base}/cartographie/objets/decision/DEC-REMISE/verrou"
    assert (await space.client.put(lock, json={"locked": True})).status_code == 200
    created = await space.client.post(
        _url(space), json={"key": "DMN-A", "name": "A", "detail_of": "decision/DEC-REMISE"}
    )
    assert created.status_code == 201, created.text
    plain = new_decision_xml("AUTRE", "Importée")
    chosen = {"key": "DMN-I", "name": "I", "content": plain, "detail_of": "decision/DEC-REMISE"}
    carried = {
        "key": "DMN-J",
        "name": "J",
        "content": new_decision_xml("AUTRE", "Importée", "DEC-REMISE", "decision"),
    }
    for body in (chosen, carried):
        imported = await space.client.post(_url(space, "/importer"), json=body)
        assert imported.status_code == 201, imported.text
        assert imported.json()["detail_of"]["ref"] == "decision/DEC-REMISE"
    detached = new_decision_xml("DMN-A", "A")
    saved = await space.client.put(_url(space, "/DMN-A"), json={"content": detached})
    assert saved.status_code == 200, saved.text
    assert (await space.client.get(_url(space, "/DMN-A"))).json()["detail_of"] is None
    assert (await space.client.delete(_url(space, "/DMN-I"))).status_code == 200
    # Le verrou tient toujours : l'objet lui-même ne se modifie pas.
    obj = await space.client.get(f"{space.base}/cartographie/objets/decision/DEC-REMISE")
    assert obj.json()["locked"] is True


async def test_renommer_une_decision_garde_la_cle(space: ApiSpace) -> None:
    await space.client.post(_url(space), json={"key": "DMN-REMISE", "name": "Remise"})
    answer = await space.client.post(
        _url(space, "/DMN-REMISE/renommer"), json={"name": "  Remise en ligne  "}
    )
    assert answer.status_code == 200, answer.text
    assert (answer.json()["key"], answer.json()["name"]) == ("DMN-REMISE", "Remise en ligne")
    content = (await space.client.get(_url(space, "/DMN-REMISE/contenu"))).json()["content"]
    # La décision dessinée, créée sous le même nom, suit (Gael, 20/12/2026).
    assert content == new_decision_xml("DMN-REMISE", "Remise").replace(
        'name="Remise"', 'name="Remise en ligne"'
    )


async def test_renommer_refuse_un_nom_vide_ou_une_decision_absente(space: ApiSpace) -> None:
    await space.client.post(_url(space), json={"key": "DMN-A", "name": "A"})
    empty = await space.client.post(_url(space, "/DMN-A/renommer"), json={"name": "  "})
    assert (empty.status_code, empty.json()["error"]) == (400, "carto_decision_name_missing")
    absent = await space.client.post(_url(space, "/DMN-ABSENT/renommer"), json={"name": "B"})
    assert absent.status_code == 404, absent.text


async def test_creer_refus_nommes(space: ApiSpace) -> None:
    nameless = await space.client.post(_url(space), json={"key": "DMN-A", "name": " "})
    assert nameless.json()["error"] == "carto_decision_name_missing"
    bad = await space.client.post(_url(space), json={"key": "dmn a", "name": "A"})
    assert bad.json()["error"] == "carto_decision_key_invalid"
    await space.client.post(_url(space), json={"key": "DMN-A", "name": "A"})
    taken = await space.client.post(_url(space), json={"key": "DMN-A", "name": "A"})
    assert (taken.status_code, taken.json()["error"]) == (409, "carto_decision_exists")


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : sans `cartographie:write`, la liste et la fiche se lisent ; ni
    création, ni import, ni rattachement, ni suppression."""
    forge_edit(space, {decision_path("DMN-A"): new_decision_xml("DMN-A", "A")})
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
        assert (await ana.get(_url(space, "/DMN-A"))).status_code == 200
        assert (await ana.post(_url(space), json={"key": "DMN-B", "name": "B"})).status_code == 403
        importing = await ana.post(_url(space, "/importer"), json={"key": "DMN-B", "content": ""})
        assert importing.status_code == 403
        attaching = await ana.post(_url(space, "/DMN-A/rattacher"), json={})
        assert attaching.status_code == 403
        renaming = await ana.post(_url(space, "/DMN-A/renommer"), json={"name": "B"})
        assert renaming.status_code == 403
        assert (await ana.delete(_url(space, "/DMN-A"))).status_code == 403


async def test_espace_vide(client: AsyncClient, app: FastAPI, tmp_path: Path) -> None:
    space = await make_api_space(client, app, tmp_path)
    assert (await space.client.get(_url(space))).json() == {"decisions": []}
