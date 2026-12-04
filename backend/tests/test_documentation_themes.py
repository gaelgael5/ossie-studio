"""Les thèmes en répertoires thématiques dans l'arborescence Documentation (ticket docflow
5c0bd047, epic « Thèmes »).

Gael : « Dans la documentation on doit aussi être capable de voir les thèmes comme des
répertoires thématiques que l'on peut explorer comme si c'était dans la documentation. »

L'arborescence rend `themes` : chaque thème avec **tous** ses éléments — objets de la
cartographie, modèles, séquences, processus, décisions, documents référencés — et ses
documents locaux, sous la forme de l'écran d'un thème. Rien n'est écrit sous
`documentation/` ; un thème et ses éléments restent où ils sont.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import new_process_xml
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space
from tests.test_documentation_api import _as

SLUG = "parcours-client"
MANIFEST = f"themes/{SLUG}/manifest.yaml"

CRM = {"type": "carto_objet", "id": "application/APP-CRM"}
VUE = {"type": "carto_modele", "id": "vue-client"}
COMMANDE = {"type": "sequence", "id": "SEQ-COMMANDE"}
PRISE = {"type": "processus", "id": "PRC-PRISE-COMMANDE"}
REMISE = {"type": "decision", "id": "DMN-REMISE"}
GUIDE = {"type": "documentation", "id": "architecture/guide"}
WIKI = {"type": "documentation", "id": "wiki"}

CRM_FILE = "cartographie/objets/application/app-crm.yaml"

# Chaque élément à son emplacement habituel, avec son nom là où son service le lit.
ELEMENTS: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    CRM_FILE: "cle: APP-CRM\ntype: application\nnom: CRM\n",
    "cartographie/modeles/vue-client.modele.yaml": "id: vue-client\nnom: Vue client\n",
    "cartographie/sequences/seq-commande.mmd": "sequenceDiagram\n  A->>B: commande\n",
    "cartographie/sequences/seq-commande.extend.yaml": "version: 1\nnom: Passer commande\n",
    "cartographie/processus/prc-prise-commande.bpmn": new_process_xml(
        "PRC-PRISE-COMMANDE", "Prise de commande"
    ),
    "cartographie/decisions/dmn-remise.dmn": new_decision_xml("DMN-REMISE", "Remise client"),
    "documentation/architecture/guide.md": "# Guide d'architecture\n",
    "documentation/wiki.link.yaml": "titre: Wiki\nurl: https://wiki.example.org\n",
}

# Ce que l'arborescence reçoit de chaque élément, dans l'ordre des répertoires de l'écran
# d'un thème : la forme de l'API des thèmes (`themes.shown`).
SHOWN: dict[str, dict[str, Any]] = {
    "carto_objet:application/APP-CRM": {
        **CRM,
        "title": "CRM",
        "object_type": "application",
        "object_type_title": "Application",
        "relation": False,
    },
    "carto_modele:vue-client": {**VUE, "title": "Vue client"},
    "sequence:SEQ-COMMANDE": {**COMMANDE, "title": "Passer commande"},
    "processus:PRC-PRISE-COMMANDE": {**PRISE, "title": "Prise de commande"},
    "decision:DMN-REMISE": {**REMISE, "title": "Remise client"},
    "documentation:architecture/guide": {
        **GUIDE,
        "title": "Guide d'architecture",
        "nature": "local",
    },
    "documentation:wiki": {
        **WIKI,
        "title": "Wiki",
        "nature": "link",
        "url": "https://wiki.example.org",
    },
}

NOTES = f"themes/{SLUG}/notes.md"
READER = ["spaces:read", "documentation:read"]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, ELEMENTS)
    return api_space


async def _tree(client: AsyncClient, space: ApiSpace) -> Any:
    answer = await client.get(f"{space.base}/documentation")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _themes(client: AsyncClient, space: ApiSpace) -> Any:
    return (await _tree(client, space))["themes"]


async def _create(space: ApiSpace, slug: str = SLUG, label: str = "Parcours client") -> None:
    made = await space.client.post(f"{space.base}/themes", json={"slug": slug, "label": label})
    assert made.status_code == 201, made.text


async def _add(space: ApiSpace, *references: dict[str, str], slug: str = SLUG) -> None:
    added = await space.client.post(
        f"{space.base}/themes/{slug}/references", json={"references": list(references)}
    )
    assert added.status_code == 200, added.text


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def _draft_text(app: FastAPI, space: ApiSpace, rel: str, text: str) -> None:
    """Écrit un fichier tel quel dans le brouillon de l'administrateur (un document local
    au thème n'a pas encore de route de création)."""
    workdir = await admin_workdir(app, space)

    def write(root: Path) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, "a", "a", "écrit", write
    )


def _shown(*keys: str) -> list[dict[str, Any]]:
    return [{**SHOWN[key], "exists": True} for key in keys]


async def test_espace_sans_theme(space: ApiSpace) -> None:
    """Sans thème, la liste est vide ; le reste de l'arborescence ne change pas."""
    tree = await _tree(space.client, space)
    assert tree["themes"] == []
    assert [d["id"] for d in tree["documents"]] == ["architecture/guide", "wiki"]


async def test_un_element_ajoute_a_un_theme_apparait_sans_autre_action(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 1 : un élément ajouté à un thème apparaît dans l'arborescence Documentation
    à la lecture suivante — **tous** les types, pas seulement les documents — ; aucun
    fichier n'est créé sous `documentation/`."""
    before = await _tree(space.client, space)
    await _create(space)
    # Un thème neuf est déjà un répertoire, vide.
    assert await _themes(space.client, space) == [
        {"slug": SLUG, "label": "Parcours client", "elements": [], "documents": []}
    ]
    # Un objet de la cartographie ajouté au thème : il y est, sans autre action.
    await _add(space, CRM)
    assert await _themes(space.client, space) == [
        {
            "slug": SLUG,
            "label": "Parcours client",
            "elements": _shown("carto_objet:application/APP-CRM"),
            "documents": [],
        }
    ]
    # Les autres types de même, dans l'ordre des répertoires de l'écran du thème ; un
    # document local au thème aussi, avec son état dans le brouillon.
    await _add(space, GUIDE, WIKI, REMISE, PRISE, COMMANDE, VUE)
    await _draft_text(app, space, NOTES, "# Notes d'atelier\n\nÀ relire.\n")
    tree = await _tree(space.client, space)
    assert tree["themes"] == [
        {
            "slug": SLUG,
            "label": "Parcours client",
            "elements": _shown(*SHOWN),
            "documents": [
                {"slug": "notes", "title": "Notes d'atelier", "path": NOTES, "state": "created"}
            ],
        }
    ]
    # Les vrais répertoires et documents ne changent pas : rien sous `documentation/`.
    for key in ("directories", "documents", "problems", "contracts"):
        assert tree[key] == before[key]
    assert await _draft(space) == {MANIFEST: "created", NOTES: "created"}
    # Retiré du thème, l'élément quitte le répertoire thématique ; il reste à sa place.
    removed = await space.client.post(f"{space.base}/themes/{SLUG}/retraits", json=CRM)
    assert removed.status_code == 200, removed.text
    (theme,) = await _themes(space.client, space)
    assert theme["elements"] == _shown(*[key for key in SHOWN if not key.startswith("carto_objet")])


async def test_documentation_theme_objet_retour(space: ApiSpace) -> None:
    """Critère 2, côté serveur : l'arborescence donne de l'objet de quoi ouvrir son écran
    (son type et son identité, ceux de sa route), et la relire au retour rend le même
    thème dans le même ordre — la vue de l'écran, portée par son adresse, retrouve donc
    les mêmes répertoires."""
    await _create(space, "facturation", "Facturation")
    await _create(space)
    await _add(space, GUIDE, COMMANDE, CRM)
    await _add(space, CRM, slug="facturation")
    themes = await _themes(space.client, space)
    # Triés par label ; dans un thème, par type dans l'ordre de l'écran du thème.
    assert [t["slug"] for t in themes] == ["facturation", SLUG]
    crm, sequence, guide = themes[1]["elements"]
    assert [(e["type"], e["id"]) for e in (crm, sequence, guide)] == [
        ("carto_objet", "application/APP-CRM"),
        ("sequence", "SEQ-COMMANDE"),
        ("documentation", "architecture/guide"),
    ]
    # L'identité de la référence est celle de l'écran de l'objet.
    opened = await space.client.get(f"{space.base}/cartographie/objets/{crm['id']}")
    assert (opened.status_code, opened.json()["name"]) == (200, crm["title"])
    # Au retour : la même arborescence.
    assert await _themes(space.client, space) == themes


async def test_une_reference_cassee_apparait_comme_telle_sans_erreur(space: ApiSpace) -> None:
    """Critère 3 : une référence dont l'élément a disparu, ou mal écrite à la main, reste
    dans le répertoire thématique, marquée cassée (`exists` faux) ; l'arborescence se lit
    sans erreur et les autres éléments ne changent pas."""
    await _create(space)
    await _add(space, CRM, GUIDE)
    # L'objet est supprimé ailleurs : la référence reste, cassée.
    forge_edit(space, {CRM_FILE: None})
    assert (await _themes(space.client, space))[0]["elements"] == [
        {**CRM, "title": "", "exists": False},
        *_shown("documentation:architecture/guide"),
    ]
    # Des références mal écrites à la main (type inconnu, identité mal formée), et un
    # thème au manifeste illisible : le premier est montré, le second passé.
    forge_edit(
        space,
        {
            "themes/a-la-main/manifest.yaml": (
                "label: À la main\nreferences:\n"
                "- type: contrat\n  id: CRM\n"
                "- type: sequence\n  id: pas une clé\n"
            ),
            "themes/illisible/manifest.yaml": "label: [\n",
        },
    )
    tree = await _tree(space.client, space)
    assert [t["slug"] for t in tree["themes"]] == ["a-la-main", SLUG]
    assert tree["themes"][0]["elements"] == [
        {"type": "sequence", "id": "pas une clé", "title": "", "exists": False},
        {"type": "contrat", "id": "CRM", "title": "", "exists": False},
    ]
    # Un problème de thème n'est pas un problème de la Documentation.
    assert tree["problems"] == []


async def test_sans_le_droit_de_lire_les_themes(app: FastAPI, space: ApiSpace) -> None:
    """Qui lit la Documentation sans lire les thèmes ne voit pas de répertoire thématique.
    Qui lit les thèmes sans lire la cartographie voit ses éléments « non visibles »
    (`exists` nul, sans titre), comme sur l'écran du thème. Le thème est publié (posé sur
    la forge) : chacun le lit dans sa propre vue."""
    forge_edit(
        space,
        {
            MANIFEST: (
                "label: Parcours client\nreferences:\n"
                "- type: carto_objet\n  id: application/APP-CRM\n"
                "- type: documentation\n  id: architecture/guide\n"
            ),
            NOTES: "# Notes d'atelier\n",
        },
    )
    reader = await _as(app, "ana@example.org", READER)
    themes = await _as(app, "bob@example.org", [*READER, "themes:read"])
    both = await _as(app, "eve@example.org", [*READER, "themes:read", "cartographie:read"])
    documents = [{"slug": "notes", "title": "Notes d'atelier", "path": NOTES, "state": None}]
    try:
        assert await _themes(reader, space) == []
        assert await _themes(themes, space) == [
            {
                "slug": SLUG,
                "label": "Parcours client",
                "elements": [
                    {**CRM, "title": "", "exists": None},
                    *_shown("documentation:architecture/guide"),
                ],
                "documents": documents,
            }
        ]
        assert await _themes(both, space) == [
            {
                "slug": SLUG,
                "label": "Parcours client",
                "elements": _shown(
                    "carto_objet:application/APP-CRM", "documentation:architecture/guide"
                ),
                "documents": documents,
            }
        ]
    finally:
        await reader.aclose()
        await themes.aclose()
        await both.aclose()
