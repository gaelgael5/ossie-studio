"""Créer un élément depuis un thème, et les documents locaux au thème (ticket docflow
628de858, epic « Thèmes »).

Gael : « Vu du thème c'est moi qui les crée, mais en réalité ils sont bien rangés dans les
bons répertoires aux bons endroits. » Un élément créé depuis un thème passe par la création
habituelle de sa catégorie (il est rangé à sa place), puis le thème reçoit sa référence. Un
document **local au thème**, lui, est rangé dans le répertoire du thème.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from tests.space_fixture import ApiSpace, forge_edit
from tests.test_themes_api import (
    ELEMENTS,
    MANIFEST,
    PUBLISHED,
    SLUG,
    _add,
    _as,
    _create,
    _draft,
    _theme,
    _url,
    space,  # noqa: F401 — la fixture
)

BOUTIQUE = {"type": "carto_objet", "id": "application/APP-BOUTIQUE"}
BOUTIQUE_FILE = "cartographie/objets/application/app-boutique.yaml"
NOTES_FILE = f"themes/{SLUG}/notes.md"


async def _document(space: ApiSpace, body: dict[str, Any], slug: str = SLUG) -> Any:  # noqa: F811
    return await space.client.post(_url(space, f"/{slug}/documents"), json=body)


async def test_un_objet_cree_depuis_un_theme_est_a_sa_place_et_dans_le_theme(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 1 : l'objet créé depuis un thème existe dans
    `cartographie/objets/<type>/<clé>.yaml` et apparaît dans le thème — comme un objet
    ajouté par recherche, rien ne l'en distingue."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space)).status_code == 201
    created = await space.client.post(
        f"{space.base}/cartographie/objets",
        json={
            "key": "APP-BOUTIQUE",
            "type": "application",
            "name": "Boutique",
            "documentation": "",
            "properties": {},
        },
    )
    assert created.status_code == 201, created.text
    added = await _add(space, [BOUTIQUE])
    assert added.status_code == 200, added.text
    assert await _draft(space) == {BOUTIQUE_FILE: "created", MANIFEST: "created"}
    assert (await _theme(space))["elements"] == [
        {
            **BOUTIQUE,
            "title": "Boutique",
            "object_type": "application",
            "object_type_title": "Application",
            "relation": False,
            "exists": True,
        }
    ]


async def test_un_element_qui_n_a_pas_ete_enregistre_n_entre_pas_dans_le_theme(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 4 : si l'enregistrement de l'élément échoue, aucune référence n'est ajoutée
    au thème — la référence d'un élément qui n'existe pas est refusée, rien n'est écrit."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space)).status_code == 201
    refused = await space.client.post(
        f"{space.base}/cartographie/objets",
        json={"key": "pas une clé", "type": "application", "name": "Boutique"},
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_object_invalid")
    added = await _add(space, [BOUTIQUE])
    assert (added.status_code, added.json()["error"]) == (422, "theme_reference_unknown")
    assert await _draft(space) == {MANIFEST: "created"}
    assert (await _theme(space))["elements"] == []


async def test_creer_un_document_local_au_theme(space: ApiSpace) -> None:  # noqa: F811
    """Critère 2 : un document local au thème est créé dans `themes/<slug>/`, pas dans
    `documentation/` ; sans texte, il commence par son titre."""
    assert (await _create(space)).status_code == 201
    created = await _document(space, {"slug": " notes ", "title": " Notes d'atelier "})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["revision"]
    assert body | {"revision": None} == {
        "slug": "notes",
        "title": "Notes d'atelier",
        "path": NOTES_FILE,
        "state": "created",
        "text": "# Notes d'atelier\n",
        "revision": None,
    }
    assert await _draft(space) == {MANIFEST: "created", NOTES_FILE: "created"}
    theme = await _theme(space)
    assert theme["documents"] == [
        {"slug": "notes", "title": "Notes d'atelier", "path": NOTES_FILE, "state": "created"}
    ]
    # Un document local n'est pas une référence : la liste des éléments ne bouge pas.
    assert theme["elements"] == []
    # Avec un texte, c'est lui qui est écrit ; sans titre ni texte, un document vide.
    texte = await _document(space, {"slug": "plan", "title": "Plan", "text": "Déjà écrit.\n"})
    assert (texte.status_code, texte.json()["text"]) == (201, "Déjà écrit.\n")
    vide = await _document(space, {"slug": "vide"})
    assert (vide.status_code, vide.json()["text"], vide.json()["title"]) == (201, "", "vide")


async def test_modifier_un_document_local_au_theme(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(space, {MANIFEST: "label: Parcours client\n", NOTES_FILE: "# Notes\n"})
    saved = await space.client.put(
        _url(space, f"/{SLUG}/documents/notes"), json={"text": "# Compte rendu\n\nRelu.\n"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() | {"revision": None} == {
        "slug": "notes",
        "title": "Compte rendu",
        "path": NOTES_FILE,
        "state": "modified",
        "text": "# Compte rendu\n\nRelu.\n",
        "revision": None,
    }
    assert await _draft(space) == {NOTES_FILE: "modified"}
    read = await space.client.get(_url(space, f"/{SLUG}/documents/notes"))
    assert read.json()["text"] == "# Compte rendu\n\nRelu.\n"


async def test_document_local_refuse_sans_rien_ecrire(space: ApiSpace) -> None:  # noqa: F811
    """Critère 3 côté serveur : une création refusée ne laisse rien."""
    forge_edit(space, {MANIFEST: "label: Parcours client\n", NOTES_FILE: "# Notes\n"})
    for body, slug, status, code in (
        ({"slug": "notes", "title": "Autres notes"}, SLUG, 409, "theme_document_exists"),
        ({"slug": "Pas Un Slug", "title": "X"}, SLUG, 422, "theme_document_slug_invalid"),
        ({"slug": "manifest", "title": "X"}, "absent", 404, "theme_not_found"),
    ):
        refused = await _document(space, body, slug)
        assert (refused.status_code, refused.json()["error"]) == (status, code), refused.text
    missing = await space.client.put(_url(space, f"/{SLUG}/documents/absent"), json={"text": "x"})
    assert (missing.status_code, missing.json()["error"]) == (404, "theme_document_not_found")
    unknown = await space.client.put(_url(space, f"/{SLUG}/documents/notes"), json={"titre": "x"})
    assert unknown.status_code == 422
    assert await _draft(space) == {}


async def test_droits_sur_les_documents_locaux(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Créer ou modifier un document local demande `themes:write`."""
    forge_edit(space, {**ELEMENTS, MANIFEST: PUBLISHED, NOTES_FILE: "# Notes\n"})
    reader = await _as(app, "ana@example.org", ["spaces:read", "themes:read"])
    try:
        assert (await reader.get(_url(space, f"/{SLUG}/documents/notes"))).status_code == 200
        for call in (
            reader.post(_url(space, f"/{SLUG}/documents"), json={"slug": "x", "title": "X"}),
            reader.put(_url(space, f"/{SLUG}/documents/notes"), json={"text": "x"}),
        ):
            assert (await call).status_code == 403
    finally:
        await reader.aclose()
