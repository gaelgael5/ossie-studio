"""Le menu « Thèmes » par l'API (ticket docflow eae7f3df, epic « Thèmes »).

Créer un thème (`themes/<slug>/manifest.yaml`), l'ouvrir, y ajouter des éléments de tous
types trouvés par la recherche, en retirer sans toucher à l'original, voir une référence
cassée, modifier et supprimer le thème, ses documents locaux ; écritures dans le
brouillon, publication, capacités `themes:read` / `themes:write`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import new_process_xml
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential

PASSWORD = "motdepasse-solide"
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
CRM_TEXT = "cle: APP-CRM\ntype: application\nnom: CRM\n"

# Chaque élément à son emplacement habituel, avec son nom là où son service le lit.
ELEMENTS: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    CRM_FILE: CRM_TEXT,
    "cartographie/objets/application/app-erp.yaml": "cle: APP-ERP\ntype: application\nnom: ERP\n",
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

# Un thème déjà publié, qui référence un objet et un document : ce que lit une autre
# personne (le brouillon de l'administrateur ne se voit pas d'un autre compte).
PUBLISHED = (
    "label: Parcours client\nreferences:\n"
    "- type: carto_objet\n  id: application/APP-CRM\n"
    "- type: documentation\n  id: architecture/guide\n"
)

# Ce que l'écran reçoit de chaque élément.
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


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/themes{rest}"


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def _create(
    space: ApiSpace, slug: str = SLUG, label: str = "Parcours client", description: str = ""
) -> Any:
    return await space.client.post(
        _url(space), json={"slug": slug, "label": label, "description": description}
    )


async def _theme(space: ApiSpace, slug: str = SLUG) -> dict[str, Any]:
    response = await space.client.get(_url(space, f"/{slug}"))
    assert response.status_code == 200, response.text
    theme: dict[str, Any] = response.json()
    return theme


async def _add(space: ApiSpace, references: list[dict[str, str]], slug: str = SLUG) -> Any:
    return await space.client.post(
        _url(space, f"/{slug}/references"), json={"references": references}
    )


async def _remove(space: ApiSpace, reference: dict[str, str], slug: str = SLUG) -> Any:
    return await space.client.post(_url(space, f"/{slug}/retraits"), json=reference)


def _keys(theme: dict[str, Any]) -> list[str]:
    return [f"{e['type']}:{e['id']}" for e in theme["elements"]]


def _shown(*keys: str) -> list[dict[str, Any]]:
    return [{**SHOWN[key], "exists": True} for key in keys]


async def test_espace_sans_themes(space: ApiSpace) -> None:
    listed = await space.client.get(_url(space))
    assert (listed.status_code, listed.json()) == (200, {"themes": [], "problems": []})
    missing = await space.client.get(_url(space, "/absent"))
    assert (missing.status_code, missing.json()["error"]) == (404, "theme_not_found")


async def test_creer_un_theme(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : le thème « Parcours client » crée `themes/parcours-client/manifest.yaml`.
    Critère 2 : un thème neuf est vide."""
    created = await _create(space, description=" Ce que traverse un client. ")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body | {"revision": None} == {
        "slug": SLUG,
        "label": "Parcours client",
        "description": "Ce que traverse un client.",
        "path": MANIFEST,
        "state": "created",
        "elements": [],
        "documents": [],
        "problems": [],
        "revision": None,
    }
    assert body["revision"]
    assert await _draft(space) == {MANIFEST: "created"}
    listed = (await space.client.get(_url(space))).json()
    assert listed == {
        "themes": [
            {
                "slug": SLUG,
                "label": "Parcours client",
                "description": "Ce que traverse un client.",
                "path": MANIFEST,
                "references": 0,
                "documents": 0,
                "state": "created",
            }
        ],
        "problems": [],
    }
    # Publié comme les autres documents.
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "thème"})
    assert published.status_code == 200, published.text
    assert forge_read(space, MANIFEST) == (
        "label: Parcours client\ndescription: Ce que traverse un client.\n"
    )
    assert (await _theme(space))["state"] is None


async def test_creation_refusee(space: ApiSpace) -> None:
    assert (await _create(space)).status_code == 201
    taken = await _create(space, label="Autre")
    assert (taken.status_code, taken.json()["error"]) == (409, "theme_slug_taken")
    for slug, label, code in (
        ("Parcours Client", "Parcours client", "theme_slug_invalid"),
        ("", "Parcours client", "theme_slug_invalid"),
        ("autre", "  ", "theme_label_missing"),
        ("autre", "x" * 201, "theme_label_too_long"),
    ):
        refused = await _create(space, slug=slug, label=label)
        assert (refused.status_code, refused.json()["error"]) == (422, code)
    assert await _draft(space) == {MANIFEST: "created"}


async def test_recherche_sur_tous_les_types(space: ApiSpace) -> None:
    """La fenêtre « Ajouter » cherche parmi les six types, avec le titre de chaque
    élément ; ceux qui sont déjà dans le thème sont marqués."""
    forge_edit(space, ELEMENTS)
    await _create(space)
    assert (await _add(space, [CRM])).status_code == 200
    found = (await space.client.get(_url(space, f"/{SLUG}/candidats"))).json()
    assert found["types"] == [
        "carto_objet",
        "carto_modele",
        "sequence",
        "processus",
        "decision",
        "documentation",
    ]
    erp = {
        "type": "carto_objet",
        "id": "application/APP-ERP",
        "title": "ERP",
        "object_type": "application",
        "object_type_title": "Application",
        "relation": False,
    }
    assert found["groups"] == [
        {
            "type": "carto_objet",
            "total": 2,
            "elements": [
                {**SHOWN["carto_objet:application/APP-CRM"], "in_theme": True},
                {**erp, "in_theme": False},
            ],
        },
        {
            "type": "carto_modele",
            "total": 1,
            "elements": [{**SHOWN["carto_modele:vue-client"], "in_theme": False}],
        },
        {
            "type": "sequence",
            "total": 1,
            "elements": [{**SHOWN["sequence:SEQ-COMMANDE"], "in_theme": False}],
        },
        {
            "type": "processus",
            "total": 1,
            "elements": [{**SHOWN["processus:PRC-PRISE-COMMANDE"], "in_theme": False}],
        },
        {
            "type": "decision",
            "total": 1,
            "elements": [{**SHOWN["decision:DMN-REMISE"], "in_theme": False}],
        },
        {
            "type": "documentation",
            "total": 2,
            "elements": [
                {**SHOWN["documentation:architecture/guide"], "in_theme": False},
                {**SHOWN["documentation:wiki"], "in_theme": False},
            ],
        },
    ]

    async def search(**params: Any) -> dict[str, list[str]]:
        response = await space.client.get(_url(space, f"/{SLUG}/candidats"), params=params)
        assert response.status_code == 200, response.text
        return {
            g["type"]: [e["id"] for e in g["elements"]]
            for g in response.json()["groups"]
            if g["elements"]
        }

    # Sans casse ni accents, sur le titre comme sur l'identité, tous types confondus.
    assert await search(q="COMMANDE") == {
        "sequence": ["SEQ-COMMANDE"],
        "processus": ["PRC-PRISE-COMMANDE"],
    }
    assert await search(q="guide archi") == {"documentation": ["architecture/guide"]}
    # Le nom du type d'un objet se cherche aussi.
    assert await search(q="application erp") == {"carto_objet": ["application/APP-ERP"]}
    assert await search(q="introuvable") == {}
    assert await search(type="carto_modele") == {"carto_modele": ["vue-client"]}
    limited = await space.client.get(_url(space, f"/{SLUG}/candidats"), params={"limit": 1})
    objects = limited.json()["groups"][0]
    assert (objects["total"], [e["id"] for e in objects["elements"]]) == (
        2,
        ["application/APP-CRM"],
    )
    missing = await space.client.get(_url(space, "/absent/candidats"))
    assert (missing.status_code, missing.json()["error"]) == (404, "theme_not_found")


async def test_ajouter_trois_elements_de_types_differents(space: ApiSpace) -> None:
    """Critère 3 : trois éléments de types différents apparaissent chacun sous son type,
    dans l'ordre des répertoires de l'écran."""
    forge_edit(space, ELEMENTS)
    await _create(space)
    added = await _add(space, [GUIDE, COMMANDE, CRM])
    assert added.status_code == 200, added.text
    assert added.json()["elements"] == _shown(
        "carto_objet:application/APP-CRM",
        "sequence:SEQ-COMMANDE",
        "documentation:architecture/guide",
    )
    # Ajouter de nouveau est sans effet ; le reste s'ajoute.
    again = await _add(space, [CRM, VUE, PRISE, REMISE, WIKI])
    assert again.json()["elements"] == _shown(*SHOWN)
    assert (await _theme(space))["elements"] == _shown(*SHOWN)
    listed = (await space.client.get(_url(space))).json()["themes"][0]
    assert (listed["references"], listed["documents"]) == (7, 0)
    # Seul le manifeste change : les éléments restent à leur place.
    assert await _draft(space) == {MANIFEST: "created"}


async def test_ajout_refuse_en_entier(space: ApiSpace) -> None:
    forge_edit(space, ELEMENTS)
    await _create(space)
    for reference, code in (
        ({"type": "carto_objet", "id": "application/APP-ABSENTE"}, "theme_reference_unknown"),
        ({"type": "contrat", "id": "CRM"}, "theme_reference_type_unknown"),
        ({"type": "sequence", "id": "pas une clé"}, "theme_reference_id_invalid"),
    ):
        refused = await _add(space, [CRM, reference])
        assert (refused.status_code, refused.json()["error"]) == (422, code)
    assert (await _theme(space))["elements"] == []
    empty = await space.client.post(_url(space, f"/{SLUG}/references"), json={"references": []})
    assert empty.status_code == 422
    nowhere = await _add(space, [CRM], slug="absent")
    assert (nowhere.status_code, nowhere.json()["error"]) == (404, "theme_not_found")


async def test_retirer_un_objet_le_laisse_intact(space: ApiSpace) -> None:
    """Critère 4 : retirer un objet du thème le laisse intact dans la cartographie et
    dans les autres thèmes."""
    forge_edit(space, ELEMENTS)
    await _create(space)
    await _create(space, slug="facturation", label="Facturation")
    assert (await _add(space, [CRM, GUIDE])).status_code == 200
    assert (await _add(space, [CRM], slug="facturation")).status_code == 200
    removed = await _remove(space, CRM)
    assert removed.status_code == 200, removed.text
    assert _keys(removed.json()) == ["documentation:architecture/guide"]
    # L'objet n'a pas bougé : ni dans le brouillon, ni dans l'autre thème.
    assert await _draft(space) == {
        MANIFEST: "created",
        "themes/facturation/manifest.yaml": "created",
    }
    assert (await _theme(space, "facturation"))["elements"] == _shown(
        "carto_objet:application/APP-CRM"
    )
    object_file = await space.client.get(f"{space.base}/cartographie/objets/application/APP-CRM")
    assert object_file.status_code == 200, object_file.text
    assert object_file.json()["name"] == "CRM"
    # Une référence que le thème ne contient pas.
    twice = await _remove(space, CRM)
    assert (twice.status_code, twice.json()["error"]) == (422, "theme_reference_not_in_theme")


async def test_reference_cassee(space: ApiSpace) -> None:
    """Critère 5 : une référence dont l'élément a disparu reste dans le thème, s'affiche
    comme cassée et se retire."""
    forge_edit(space, ELEMENTS)
    await _create(space)
    assert (await _add(space, [CRM, GUIDE])).status_code == 200
    # L'objet est supprimé ailleurs ; une référence est mal écrite à la main.
    forge_edit(space, {CRM_FILE: None})
    theme = await _theme(space)
    assert theme["elements"] == [
        {**CRM, "title": "", "exists": False},
        *_shown("documentation:architecture/guide"),
    ]
    removed = await _remove(space, CRM)
    assert removed.status_code == 200, removed.text
    assert _keys(removed.json()) == ["documentation:architecture/guide"]


async def test_reference_mal_ecrite(space: ApiSpace) -> None:
    """Une référence écrite à la main (type inconnu, identité mal formée) est montrée
    cassée, signalée, et se retire comme les autres."""
    forge_edit(
        space,
        {
            MANIFEST: (
                "label: Parcours client\nreferences:\n"
                "- type: contrat\n  id: CRM\n"
                "- type: sequence\n  id: pas une clé\n"
            )
        },
    )
    theme = await _theme(space)
    assert theme["elements"] == [
        {"type": "sequence", "id": "pas une clé", "title": "", "exists": False},
        {"type": "contrat", "id": "CRM", "title": "", "exists": False},
    ]
    assert sorted(p["code"] for p in theme["problems"]) == [
        "theme_reference_id_invalid",
        "theme_reference_type_unknown",
    ]
    for reference in ({"type": "contrat", "id": "CRM"}, {"type": "sequence", "id": "pas une clé"}):
        assert (await _remove(space, reference)).status_code == 200
    emptied = await _theme(space)
    assert (emptied["elements"], emptied["problems"]) == ([], [])


async def test_modifier_un_theme(space: ApiSpace) -> None:
    await _create(space, description="Avant.")
    renamed = await space.client.put(
        _url(space, f"/{SLUG}"), json={"label": " Parcours  du client "}
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["slug"], renamed.json()["label"], renamed.json()["description"]) == (
        SLUG,
        "Parcours du client",
        "Avant.",
    )
    described = await space.client.put(_url(space, f"/{SLUG}"), json={"description": "Après."})
    assert (described.json()["label"], described.json()["description"]) == (
        "Parcours du client",
        "Après.",
    )
    unnamed = await space.client.put(_url(space, f"/{SLUG}"), json={"label": ""})
    assert (unnamed.status_code, unnamed.json()["error"]) == (422, "theme_label_missing")
    missing = await space.client.put(_url(space, "/absent"), json={"label": "X"})
    assert (missing.status_code, missing.json()["error"]) == (404, "theme_not_found")
    # Le slug, donc le répertoire, n'a pas bougé.
    assert await _draft(space) == {MANIFEST: "created"}


async def test_documents_locaux_et_suppression_du_theme(space: ApiSpace) -> None:
    """Un document local vit dans le répertoire du thème : il se lit, se supprime, et
    part avec le thème. Les éléments référencés ne sont jamais touchés."""
    forge_edit(
        space,
        {
            **ELEMENTS,
            MANIFEST: "label: Parcours client\nreferences:\n- type: documentation\n  id: wiki\n",
            f"themes/{SLUG}/notes.md": "# Notes d'atelier\n\nÀ relire.\n",
            f"themes/{SLUG}/a-faire.md": "Sans titre.\n",
        },
    )
    theme = await _theme(space)
    assert theme["documents"] == [
        {"slug": "a-faire", "title": "a-faire", "path": f"themes/{SLUG}/a-faire.md", "state": None},
        {
            "slug": "notes",
            "title": "Notes d'atelier",
            "path": f"themes/{SLUG}/notes.md",
            "state": None,
        },
    ]
    assert theme["elements"] == _shown("documentation:wiki")
    listed = (await space.client.get(_url(space))).json()["themes"][0]
    assert (listed["references"], listed["documents"], listed["state"]) == (1, 2, None)
    read = await space.client.get(_url(space, f"/{SLUG}/documents/notes"))
    assert read.status_code == 200, read.text
    assert read.json() == {
        "slug": "notes",
        "title": "Notes d'atelier",
        "path": f"themes/{SLUG}/notes.md",
        "state": None,
        "text": "# Notes d'atelier\n\nÀ relire.\n",
    }
    missing = await space.client.get(_url(space, f"/{SLUG}/documents/absent"))
    assert (missing.status_code, missing.json()["error"]) == (404, "theme_document_not_found")
    # Supprimer un document local : son fichier part, le thème est modifié.
    deleted = await space.client.delete(_url(space, f"/{SLUG}/documents/a-faire"))
    assert deleted.status_code == 204, deleted.text
    assert await _draft(space) == {f"themes/{SLUG}/a-faire.md": "deleted"}
    after = await _theme(space)
    assert ([d["slug"] for d in after["documents"]], after["state"]) == (["notes"], "modified")
    twice = await space.client.delete(_url(space, f"/{SLUG}/documents/a-faire"))
    assert (twice.status_code, twice.json()["error"]) == (404, "theme_document_not_found")
    # Supprimer le thème : son répertoire part, documents locaux compris ; l'original
    # référencé reste.
    gone = await space.client.delete(_url(space, f"/{SLUG}"))
    assert gone.status_code == 204, gone.text
    assert await _draft(space) == {
        MANIFEST: "deleted",
        f"themes/{SLUG}/a-faire.md": "deleted",
        f"themes/{SLUG}/notes.md": "deleted",
    }
    assert (await space.client.get(_url(space))).json() == {"themes": [], "problems": []}
    assert (await space.client.get(_url(space, f"/{SLUG}"))).status_code == 404
    wiki = await space.client.get(f"{space.base}/documentation/documents/wiki")
    assert (wiki.status_code, wiki.json()["title"]) == (200, "Wiki")
    again = await space.client.delete(_url(space, f"/{SLUG}"))
    assert (again.status_code, again.json()["error"]) == (404, "theme_not_found")
    # La vue du brouillon, refaite, garde le répertoire vidé de ses fichiers : ce n'est ni
    # un thème ni un problème, et le slug est de nouveau libre.
    assert (await space.client.get(_url(space))).json() == {"themes": [], "problems": []}
    recreated = await _create(space)
    assert recreated.status_code == 201, recreated.text
    assert (recreated.json()["documents"], recreated.json()["state"]) == ([], "modified")


async def test_theme_illisible(space: ApiSpace) -> None:
    """Un manifeste illisible est signalé, les autres thèmes restent lus ; le thème ne
    s'ouvre pas, il se supprime."""
    forge_edit(
        space,
        {
            MANIFEST: "label: [\n",
            "themes/facturation/manifest.yaml": "label: Facturation\n",
            "themes/LISEZ-MOI.txt": "x\n",
        },
    )
    listed = (await space.client.get(_url(space))).json()
    assert [t["slug"] for t in listed["themes"]] == ["facturation"]
    assert sorted((p["path"], p["code"]) for p in listed["problems"]) == [
        ("themes/LISEZ-MOI.txt", "theme_file_unknown"),
        (MANIFEST, "theme_unreadable"),
    ]
    opened = await space.client.get(_url(space, f"/{SLUG}"))
    assert (opened.status_code, opened.json()["error"]) == (422, "theme_unreadable")
    renamed = await space.client.put(_url(space, f"/{SLUG}"), json={"label": "X"})
    assert (renamed.status_code, renamed.json()["error"]) == (422, "theme_unreadable")
    assert (await space.client.delete(_url(space, f"/{SLUG}"))).status_code == 204
    assert await _draft(space) == {MANIFEST: "deleted"}


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """`themes:read` lit, `themes:write` écrit ; sans `themes:read`, l'API répond 403."""
    forge_edit(space, {**ELEMENTS, MANIFEST: PUBLISHED, f"themes/{SLUG}/notes.md": "# Notes\n"})
    reader = await _as(
        app,
        "ana@example.org",
        ["spaces:read", "themes:read", "cartographie:read", "documentation:read"],
    )
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.get(_url(space, f"/{SLUG}"))).status_code == 200
        for call in (
            reader.post(_url(space), json={"slug": "x", "label": "X"}),
            reader.put(_url(space, f"/{SLUG}"), json={"label": "X"}),
            reader.delete(_url(space, f"/{SLUG}")),
            reader.get(_url(space, f"/{SLUG}/candidats")),
            reader.post(_url(space, f"/{SLUG}/references"), json={"references": [VUE]}),
            reader.post(_url(space, f"/{SLUG}/retraits"), json=CRM),
            reader.delete(_url(space, f"/{SLUG}/documents/notes")),
        ):
            assert (await call).status_code == 403
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "documentation:read"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
        assert (await outsider.get(_url(space, f"/{SLUG}"))).status_code == 403
        assert (await outsider.get(_url(space, f"/{SLUG}/documents/notes"))).status_code == 403
    finally:
        await outsider.aclose()


async def test_elements_que_la_personne_ne_peut_pas_lire(app: FastAPI, space: ApiSpace) -> None:
    """Comme pour les objets cités d'une définition : sans le droit de lire l'espace d'un
    élément, la référence est rendue seule (ni titre ni existence), la recherche ne
    propose pas ce type et on n'en ajoute pas."""
    forge_edit(space, {**ELEMENTS, MANIFEST: PUBLISHED})
    writer = await _as(
        app, "eve@example.org", ["spaces:read", "themes:read", "themes:write", "documentation:read"]
    )
    try:
        theme = (await writer.get(_url(space, f"/{SLUG}"))).json()
        assert theme["elements"] == [
            {**CRM, "title": "", "exists": None},
            *_shown("documentation:architecture/guide"),
        ]
        found = (await writer.get(_url(space, f"/{SLUG}/candidats"))).json()
        assert found["types"] == ["documentation"]
        assert [g["type"] for g in found["groups"]] == ["documentation"]
        refused = await writer.post(
            _url(space, f"/{SLUG}/references"), json={"references": [VUE, WIKI]}
        )
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
        added = await writer.post(_url(space, f"/{SLUG}/references"), json={"references": [WIKI]})
        assert added.status_code == 200, added.text
        # Retirer ne demande pas de lire l'élément : le lien est au thème.
        removed = await writer.post(_url(space, f"/{SLUG}/retraits"), json=CRM)
        assert removed.status_code == 200, removed.text
        assert [(e["type"], e["id"]) for e in removed.json()["elements"]] == [
            ("documentation", "architecture/guide"),
            ("documentation", "wiki"),
        ]
    finally:
        await writer.aclose()
