"""Icônes des participants (feature 23c300db) et écart entre participants (feature 150a1bcb)
côté serveur, epic 35d47731 : ce que reçoivent l'éditeur (`…/contenu`), la vignette (liste
des séquences), la boîte à outils (`…/outils`) et l'écran de personnalisation (réglage de
l'écart de l'espace). Le format et les refus du service sont testés par
`test_cartographie_sequence_icons.py` (enabler 45ff9e2d). Exemples inventés (boutique en
ligne, Acme)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.sequence_icons import SETTINGS_PATH, base_icons
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
MERMAID = """sequenceDiagram
  actor C as Client
  participant A as Boutique
  %% @m-7f3a
  C->>A: Commander
"""
APP = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
ACTOR = "title: Acteur\nx-archimate: BusinessActor\ntype: object\n"
SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<rect width="24" height="24" fill="currentColor"/></svg>'
)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": APP + "x-sequence-icon: serveur\n",
            "cartographie/types/acteur.schema.yaml": ACTOR + "x-sequence-icon: fusee\n",
            "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
            "cartographie/objets/application/app-boutique.yaml": (
                "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
            ),
            "cartographie/objets/acteur/act-client.yaml": (
                "cle: ACT-CLIENT\ntype: acteur\nnom: Client final\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
        },
    )
    imported = await space.client.post(
        _url(space, "/importer"), json={"key": "SEQ-C", "name": "Commande", "content": MERMAID}
    )
    assert imported.status_code in (200, 201), imported.text
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/sequences{rest}"


def _settings(space: ApiSpace) -> str:
    return f"{space.base}/cartographie/personnalisation/sequence"


async def _save_annex(space: ApiSpace, extend: dict[str, Any]) -> None:
    saved = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": {"version": 1, **extend}}
    )
    assert saved.status_code == 200, saved.text


async def _content(space: ApiSpace) -> dict[str, Any]:
    answer = await space.client.get(_url(space, "/SEQ-C/contenu"))
    assert answer.status_code == 200, answer.text
    result: dict[str, Any] = answer.json()
    return result


async def _preview(space: ApiSpace) -> dict[str, Any]:
    [item] = (await space.client.get(_url(space))).json()["sequences"]
    preview: dict[str, Any] = item["preview"]
    return preview


async def test_contenu_donne_le_catalogue_et_l_ecart_par_defaut(space: ApiSpace) -> None:
    """L'éditeur reçoit tout le catalogue (choix de la section « Icône ») et l'écart effectif :
    sans réglage nulle part, 42."""
    content = await _content(space)
    assert sorted(content["icons"]) == sorted(base_icons())
    assert all(svg.startswith("<svg") for svg in content["icons"].values())
    assert content["participant_gap"] == {
        "value": 42,
        "source": "defaut",
        "own": None,
        "space": None,
        "default": 42,
        "max": 400,
    }


async def test_icone_choisie_gardee_dans_l_annexe_et_dans_la_vignette(space: ApiSpace) -> None:
    """Critère T3 : l'icône est la clé `icon` de l'entrée du participant, gardée telle quelle ;
    la vignette la dessine, avec le seul SVG des icônes citées. Une icône hors du catalogue
    n'est pas dessinée (le participant garde sa boîte)."""
    await space.client.post(
        f"{space.base}/cartographie/icones-sequences", json={"name": "caisse-acme", "svg": SVG}
    )
    await _save_annex(space, {"items": {"C": {"icon": "personne"}, "A": {"icon": "fusee"}}})
    content = await _content(space)
    assert content["extend"]["items"] == {"C": {"icon": "personne"}, "A": {"icon": "fusee"}}
    assert "caisse-acme" in content["icons"]
    preview = await _preview(space)
    client, boutique = preview["participants"]
    assert client == {"id": "C", "label": "Client", "type": "actor", "icon": "personne"}
    assert "icon" not in boutique
    assert sorted(preview["icons"]) == ["personne"]
    assert preview["participant_gap"] == 42


async def test_boite_a_outils_propose_l_icone_du_type(space: ApiSpace) -> None:
    """L'icône proposée au lien est celle du type de l'objet (`x-sequence-icon`), seulement si
    elle est au catalogue ; sinon rien n'est proposé."""
    tools = (await space.client.get(_url(space, "/SEQ-C/outils"))).json()
    icons = {o["key"]: o["sequence_icon"] for o in tools["objets"]}
    assert icons == {"APP-BOUTIQUE": "serveur", "ACT-CLIENT": None}


async def test_ecart_de_l_espace_puis_de_la_sequence(space: ApiSpace) -> None:
    """Critères T4 : l'écart de l'espace s'applique aux séquences sans valeur propre ; la
    valeur d'une séquence (racine de son annexe) prime ; la retirer rend celle de l'espace."""
    put = await space.client.put(_settings(space), json={"participant_gap": 60})
    assert put.status_code == 200, put.text
    assert put.json()["participant_gap"] == 60
    assert put.json()["revision"]
    gap = (await _content(space))["participant_gap"]
    assert (gap["value"], gap["source"], gap["own"], gap["space"]) == (60, "espace", None, 60)
    assert (await _preview(space))["participant_gap"] == 60

    await _save_annex(space, {"participant_gap": 80})
    gap = (await _content(space))["participant_gap"]
    assert (gap["value"], gap["source"], gap["own"], gap["space"]) == (80, "sequence", 80, 60)
    assert (await _preview(space))["participant_gap"] == 80

    await _save_annex(space, {})
    gap = (await _content(space))["participant_gap"]
    assert (gap["value"], gap["source"]) == (60, "espace")


async def test_reglage_de_l_espace_dans_le_brouillon(space: ApiSpace) -> None:
    """Le réglage s'écrit dans le brouillon de la personne ; le retirer (null) supprime la
    clé, et le fichier quand il n'en reste rien."""
    assert (await space.client.get(_settings(space))).json() == {
        "path": SETTINGS_PATH,
        "participant_gap": None,
        "default": 42,
        "max": 400,
        "problems": [],
    }
    await space.client.put(_settings(space), json={"participant_gap": 0})
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert SETTINGS_PATH in {o["path"] for o in draft["objects"]}
    assert (await space.client.get(_settings(space))).json()["participant_gap"] == 0
    removed = await space.client.put(_settings(space), json={"participant_gap": None})
    assert removed.json()["participant_gap"] is None
    assert (await _content(space))["participant_gap"]["source"] == "defaut"


@pytest.mark.parametrize("value", [-1, 401, "60", True, 12.5])
async def test_ecart_invalide_refuse(space: ApiSpace, value: object) -> None:
    """Critère 5 de T4 : hors de 0 à 400, texte, booléen ou décimal : refusé, rien d'écrit."""
    answer = await space.client.put(_settings(space), json={"participant_gap": value})
    assert answer.status_code in (400, 422), answer.text
    if answer.status_code == 400:
        assert answer.json()["error"] == "carto_sequence_gap_invalid"
    assert (await space.client.get(_settings(space))).json()["participant_gap"] is None


async def test_reglage_illisible_signale(space: ApiSpace) -> None:
    """Un réglage écrit à la main et invalide est signalé ; l'écart retombe sur 42."""
    forge_edit(space, {SETTINGS_PATH: "participant_gap: beaucoup\n"})
    settings = (await space.client.get(_settings(space))).json()
    assert settings["participant_gap"] is None
    assert [p["code"] for p in settings["problems"]] == ["sequence_gap_invalid"]
    assert (await _content(space))["participant_gap"]["value"] == 42


async def test_lecteur_lit_le_reglage_sans_l_ecrire(app: FastAPI, space: ApiSpace) -> None:
    """« Cartographie : lire » suffit à lire le réglage ; l'écrire demande « modifier »."""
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
        assert (await ana.get(_settings(space))).status_code == 200
        refused = await ana.put(_settings(space), json={"participant_gap": 60})
        assert refused.status_code == 403
