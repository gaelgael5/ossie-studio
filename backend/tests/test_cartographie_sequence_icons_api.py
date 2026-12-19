"""Écran « Icônes des séquences » (feature 2299a04a, epic 35d47731) : routes du catalogue
d'icônes, écriture dans le brouillon de la personne, droits « Cartographie : lire » et
« Cartographie : modifier ». Le format et les refus sont testés par
`test_cartographie_sequence_icons.py` (enabler 45ff9e2d) ; ici, ce que l'écran en reçoit.
Exemples inventés (librairie, Acme)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.sequence_icons import base_icons, icon_path
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
OPEN = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
SVG = OPEN + '<rect width="24" height="24" fill="currentColor"/></svg>'
SCRIPTED = OPEN + "<script>alert(1)</script></svg>"
TYPE = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {"cartographie/types/application.schema.yaml": TYPE})
    return space


def _url(space: ApiSpace, name: str = "") -> str:
    return f"{space.base}/cartographie/icones-sequences" + (f"/{name}" if name else "")


def _icons(answer: dict[str, object]) -> dict[str, dict[str, object]]:
    return {i["name"]: i for i in answer["icons"]}  # type: ignore[attr-defined,index]


async def test_catalogue_d_un_espace_neuf(space: ApiSpace) -> None:
    """Critère 1 : le jeu de base, d'origine Ossie, avec le SVG pour l'aperçu."""
    answer = (await space.client.get(_url(space))).json()
    icons = _icons(answer)
    assert sorted(icons) == sorted(base_icons())
    assert all(i["origin"] == "ossie" and i["svg"] and i["state"] is None for i in icons.values())
    assert answer["problems"] == []


async def test_ajouter_remplacer_retirer(space: ApiSpace) -> None:
    """Critères 2 et 4 : l'icône ajoutée est d'origine « espace », dans le brouillon ; une
    icône qui porte le nom d'une icône d'Ossie la remplace, et la retirer la fait revenir."""
    added = await space.client.post(_url(space), json={"name": "serveur-acme", "svg": SVG})
    assert added.status_code == 201, added.text
    icon = _icons(added.json())["serveur-acme"]
    assert (icon["origin"], icon["overrides"], icon["state"]) == ("espace", False, "created")
    assert icon["path"] == icon_path("serveur-acme")
    again = await space.client.post(_url(space), json={"name": "serveur-acme", "svg": SVG})
    assert (again.status_code, again.json()["error"]) == (409, "carto_sequence_icon_exists")

    smaller = SVG.replace("24", "16")
    replaced = await space.client.put(_url(space, "serveur-acme"), json={"svg": smaller})
    assert replaced.status_code == 200, replaced.text
    assert 'viewBox="0 0 16 16"' in _icons(replaced.json())["serveur-acme"]["svg"]

    over = await space.client.post(_url(space), json={"name": "serveur", "svg": SVG})
    assert _icons(over.json())["serveur"]["overrides"] is True
    removed = await space.client.delete(_url(space, "serveur"))
    assert removed.json()["restored"] is True
    back = _icons(removed.json())["serveur"]
    assert (back["origin"], back["overrides"]) == ("ossie", False)
    gone = await space.client.delete(_url(space, "serveur-acme"))
    assert gone.json()["restored"] is False
    assert "serveur-acme" not in _icons(gone.json())


async def test_refus_rien_n_est_ecrit(space: ApiSpace) -> None:
    """Critère 3 : un SVG avec `<script>` ou un nom invalide est refusé avec son code."""
    scripted = await space.client.post(_url(space), json={"name": "piege", "svg": SCRIPTED})
    assert (scripted.status_code, scripted.json()["error"]) == (400, "carto_sequence_icon_script")
    named = await space.client.post(_url(space), json={"name": "Serveur Acme", "svg": SVG})
    assert named.json()["error"] == "carto_sequence_icon_name_invalid"
    retire = await space.client.delete(_url(space, "personne"))
    assert (retire.status_code, retire.json()["error"]) == (404, "carto_sequence_icon_not_found")
    icons = _icons((await space.client.get(_url(space))).json())
    assert "piege" not in icons and icons["personne"]["origin"] == "ossie"


async def test_types_qui_emploient_une_icone(space: ApiSpace) -> None:
    """Critère 5 : le type porte l'association (`x-sequence-icon`) ; le catalogue dit quels
    types emploient chaque icône, pour la confirmation de retrait."""
    await space.client.post(_url(space), json={"name": "serveur-acme", "svg": SVG})
    forge_edit(
        space,
        {"cartographie/types/application.schema.yaml": TYPE + "x-sequence-icon: personne\n"},
    )
    icons = _icons((await space.client.get(_url(space))).json())
    assert icons["personne"]["types"] == ["application"]
    assert icons["serveur-acme"]["types"] == []


async def test_lecteur_lit_sans_ecrire(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : « Cartographie : lire » suffit à lire ; écrire demande « modifier »."""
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
        body = {"name": "serveur-acme", "svg": SVG}
        assert (await ana.post(_url(space), json=body)).status_code == 403
        assert (await ana.put(_url(space, "personne"), json={"svg": SVG})).status_code == 403
        assert (await ana.delete(_url(space, "personne"))).status_code == 403
