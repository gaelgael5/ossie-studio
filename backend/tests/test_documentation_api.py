"""L'espace « Documentation » par l'API (ticket docflow ecd59686, epic 7609b4d5).

Arborescence des répertoires et des documents de `documentation/`, documents locaux et
liens externes créés dans le brouillon puis publiés, copie de raw en lecture seule,
répertoires (créer, renommer, supprimer, déplacer un document), capacités
`documentation:read` / `documentation:write`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.documentation.format import Origin, dump_annex
from ossie_studio.sources.collect_core import checksum
from tests.conftest import create_plain_user, login
from tests.raw_helpers import source_manifest, store_raw
from tests.space_fixture import (
    ApiSpace,
    forge_edit,
    forge_read,
    forge_symlink,
    make_api_space,
    set_credential,
)

PASSWORD = "motdepasse-solide"
README = "# Lisez-moi\n\nVersion 1.\n"
ANNEX = dump_annex(Origin("crm", "README.md", checksum(README.encode())))


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/documentation{rest}"


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def _tree(space: ApiSpace) -> dict[str, Any]:
    response = await space.client.get(_url(space))
    assert response.status_code == 200, response.text
    tree: dict[str, Any] = response.json()
    return tree


async def _create(space: ApiSpace, body: dict[str, Any]) -> Any:
    return await space.client.post(_url(space, "/documents"), json=body)


# Une arborescence vide ; `contracts` : les contrats documentés (ticket cdebc9cc) ; `themes` :
# les répertoires thématiques (ticket 5c0bd047).
EMPTY_TREE: dict[str, list[object]] = {
    "directories": [],
    "documents": [],
    "problems": [],
    "contracts": [],
    "themes": [],
}


async def test_espace_sans_documentation(space: ApiSpace) -> None:
    """Critère 1 : un espace sans `documentation/` rend une arborescence vide."""
    assert await _tree(space) == EMPTY_TREE
    missing = await space.client.get(_url(space, "/documents/guide"))
    assert (missing.status_code, missing.json()["error"]) == (404, "documentation_not_found")


async def test_document_local_cree_edite_publie(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : un document local créé, édité puis publié se retrouve dans
    `documentation/<chemin>/<slug>.md`."""
    folder = await space.client.post(
        _url(space, "/repertoires"), json={"slug": "architecture", "title": "Architecture"}
    )
    assert folder.status_code == 201, folder.text
    created = await _create(
        space, {"directory": "architecture", "slug": "guide", "title": "Guide d'architecture"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["id"], body["nature"], body["title"], body["state"], body["readonly"]) == (
        "architecture/guide",
        "local",
        "Guide d'architecture",
        "created",
        False,
    )
    # Sans texte, le document commence par son titre.
    assert body["text"] == "# Guide d'architecture\n"
    edited = await space.client.put(
        _url(space, "/documents/architecture/guide"),
        json={"text": "# Guide\n\nLes principes.\n"},
    )
    assert edited.status_code == 200, edited.text
    assert (edited.json()["title"], edited.json()["text"]) == (
        "Guide",
        "# Guide\n\nLes principes.\n",
    )
    read = (await space.client.get(_url(space, "/documents/architecture/guide"))).json()
    assert read["text"] == "# Guide\n\nLes principes.\n"
    assert await _draft(space) == {
        "documentation/architecture/guide.md": "created",
        "documentation/architecture/repertoire.yaml": "created",
    }
    tree = await _tree(space)
    assert [(d["id"], d["title"], d["parent"], d["state"]) for d in tree["directories"]] == [
        ("architecture", "Architecture", "", "created")
    ]
    assert [(d["id"], d["directory"], d["nature"]) for d in tree["documents"]] == [
        ("architecture/guide", "architecture", "local")
    ]
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "doc"})
    assert published.status_code == 200, published.text
    assert forge_read(space, "documentation/architecture/guide.md") == "# Guide\n\nLes principes.\n"
    assert (await _tree(space))["documents"][0]["state"] is None


async def test_lien_externe(space: ApiSpace) -> None:
    """Critère 4 : un lien dont l'URL est vide ou invalide n'est pas enregistré."""
    for url in ("", "confluence.example.com/x"):
        refused = await _create(
            space, {"slug": "wiki", "nature": "link", "title": "Wiki", "url": url}
        )
        assert (refused.status_code, refused.json()["error"]) == (
            422,
            "documentation_link_url_invalid",
        )
    untitled = await _create(
        space, {"slug": "wiki", "nature": "link", "title": " ", "url": "https://x.example"}
    )
    assert untitled.json()["error"] == "documentation_link_title_missing"
    assert await _draft(space) == {}
    created = await _create(
        space,
        {
            "slug": "wiki",
            "nature": "link",
            "title": "Wiki",
            "url": "https://confluence.example.com/x",
        },
    )
    assert created.status_code == 201, created.text
    assert (created.json()["nature"], created.json()["url"], created.json()["text"]) == (
        "link",
        "https://confluence.example.com/x",
        "",
    )
    renamed = await space.client.put(_url(space, "/documents/wiki"), json={"title": "Confluence"})
    assert (renamed.json()["title"], renamed.json()["url"]) == (
        "Confluence",
        "https://confluence.example.com/x",
    )
    broken = await space.client.put(_url(space, "/documents/wiki"), json={"url": "ftp://x"})
    assert broken.json()["error"] == "documentation_link_url_invalid"
    assert await _draft(space) == {"documentation/wiki.link.yaml": "created"}


async def test_copie_de_raw_en_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : une copie de raw ne s'édite pas ; l'arborescence dit l'état de son
    original."""
    forge_edit(
        space,
        {
            **source_manifest("crm"),
            "documentation/lisez-moi.md": README,
            "documentation/lisez-moi.extend.yaml": ANNEX,
        },
    )
    await store_raw(app, space.space_id, {"sources/crm/raw/docs/README.md": README})
    copy = (await _tree(space))["documents"][0]
    assert (copy["nature"], copy["readonly"], copy["title"]) == ("raw_copy", True, "Lisez-moi")
    assert copy["origin"] == {"source": "crm", "path": "README.md", "state": "current"}
    refused = await space.client.put(_url(space, "/documents/lisez-moi"), json={"text": "x"})
    assert (refused.status_code, refused.json()["error"]) == (409, "documentation_readonly")
    assert await _draft(space) == {}
    # Une collecte modifie l'original, puis le retire : la copie reste lisible.
    await store_raw(app, space.space_id, {"sources/crm/raw/docs/README.md": README + "Suite.\n"})
    assert (await _tree(space))["documents"][0]["origin"]["state"] == "changed"
    await store_raw(app, space.space_id, {"sources/crm/raw/docs/README.md": None})
    read = (await space.client.get(_url(space, "/documents/lisez-moi"))).json()
    assert (read["origin"]["state"], read["text"]) == ("missing", README)
    # Supprimer la copie retire ses deux fichiers.
    deleted = await space.client.delete(_url(space, "/documents/lisez-moi"))
    assert deleted.status_code == 204, deleted.text
    assert await _draft(space) == {
        "documentation/lisez-moi.md": "deleted",
        "documentation/lisez-moi.extend.yaml": "deleted",
    }


async def test_repertoires_et_deplacement(space: ApiSpace) -> None:
    for body in (
        {"slug": "archives", "title": "Archives"},
        {"parent": "archives", "slug": "2025"},
    ):
        created = await space.client.post(_url(space, "/repertoires"), json=body)
        assert created.status_code == 201, created.text
    assert created.json() | {"revision": None} == {
        "id": "archives/2025",
        "parent": "archives",
        "slug": "2025",
        "title": "2025",
        "state": "created",
        "revision": None,
    }
    twice = await space.client.post(_url(space, "/repertoires"), json={"slug": "archives"})
    assert (twice.status_code, twice.json()["error"]) == (409, "documentation_directory_exists")
    bad = await space.client.post(_url(space, "/repertoires"), json={"slug": "Avec Espace"})
    assert (bad.status_code, bad.json()["error"]) == (422, "documentation_directory_invalid")
    renamed = await space.client.put(
        _url(space, "/repertoires/archives/2025"), json={"title": "Année 2025"}
    )
    assert (renamed.json()["id"], renamed.json()["title"]) == ("archives/2025", "Année 2025")

    await _create(space, {"slug": "guide", "title": "Guide"})
    moved = await space.client.post(
        _url(space, "/deplacements"), json={"id": "guide", "directory": "archives/2025"}
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["id"], moved.json()["title"]) == ("archives/2025/guide", "Guide")
    nowhere = await space.client.post(
        _url(space, "/deplacements"), json={"id": "archives/2025/guide", "directory": "absent"}
    )
    assert (nowhere.status_code, nowhere.json()["error"]) == (
        404,
        "documentation_directory_not_found",
    )
    # Un répertoire non vide demande confirmation.
    refused = await space.client.delete(_url(space, "/repertoires/archives"))
    assert refused.status_code == 409
    assert refused.json() == {
        "error": "documentation_directory_not_empty",
        "error_args": {"directory": "archives", "count": "2"},
    }
    confirmed = await space.client.delete(
        _url(space, "/repertoires/archives"), params={"recursive": "true"}
    )
    assert confirmed.status_code == 204, confirmed.text
    assert await _tree(space) == EMPTY_TREE
    assert await _draft(space) == {}


async def test_slug_pris_et_emplacement_invalide(space: ApiSpace) -> None:
    assert (await _create(space, {"slug": "guide"})).status_code == 201
    same = await _create(
        space, {"slug": "guide", "nature": "link", "title": "G", "url": "https://x.example"}
    )
    assert (same.status_code, same.json()["error"]) == (409, "documentation_document_exists")
    bad = await _create(space, {"directory": "a/../b", "slug": "guide"})
    assert (bad.status_code, bad.json()["error"]) == (422, "documentation_id_invalid")


async def test_problemes_de_fichiers_ecrits_a_la_main(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "documentation/README.md": "# X\n",
            "documentation/lien.link.yaml": "titre: Lien\nurl: pas-une-url\n",
        },
    )
    tree = await _tree(space)
    assert tree["problems"] == [
        {
            "path": "documentation/README.md",
            "code": "documentation_name_invalid",
            "args": {"name": "README.md"},
        }
    ]
    assert [(d["id"], [p["code"] for p in d["problems"]]) for d in tree["documents"]] == [
        ("lien", ["documentation_link_url_invalid"])
    ]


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
    """`documentation:read` seul lit ; sans lui, l'API répond 403."""
    forge_edit(space, {"documentation/guide.md": "# Guide\n"})
    reader = await _as(app, "ana@example.org", ["spaces:read", "documentation:read"])
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.get(_url(space, "/documents/guide"))).status_code == 200
        for call in (
            reader.post(_url(space, "/documents"), json={"slug": "x"}),
            reader.put(_url(space, "/documents/guide"), json={"text": "x"}),
            reader.delete(_url(space, "/documents/guide")),
            reader.post(_url(space, "/deplacements"), json={"id": "guide", "directory": ""}),
            reader.post(_url(space, "/repertoires"), json={"slug": "x"}),
            reader.put(_url(space, "/repertoires/x"), json={"title": "X"}),
            reader.delete(_url(space, "/repertoires/x")),
        ):
            assert (await call).status_code == 403
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "definitions:read"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
        assert (await outsider.get(_url(space, "/documents/guide"))).status_code == 403
    finally:
        await outsider.aclose()


async def test_document_lie_a_un_fichier_du_serveur_introuvable(
    space: ApiSpace, legacy_symlinks: None
) -> None:
    """Ticket 15e80eea, critère 1 : `documentation/secret.md` est, sur la forge, un lien
    symbolique vers un fichier du serveur. Le document est introuvable, son contenu
    n'est jamais rendu, et l'arborescence ne le liste pas."""
    secret = space.tmp / "secret.env"
    secret.write_text("SECRET_DB_PASSWORD=hunter2\n")
    forge_symlink(space, {"documentation/secret.md": str(secret)})
    answer = await space.client.get(_url(space, "/documents/secret"))
    assert (answer.status_code, answer.json()["error"]) == (404, "documentation_not_found")
    assert "hunter2" not in answer.text
    assert await _tree(space) == EMPTY_TREE
