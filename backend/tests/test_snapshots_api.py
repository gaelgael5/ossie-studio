"""Exposer un modèle ArchiMate sur un site tiers, par l'API (ticket 713ea657) : prendre un
cliché de la version publiée, le servir sans compte par un lien qui porte son GUID, noter le
dernier chargement ; droits, refus de sécurité et survie au redémarrage."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.app import create_app
from ossie_studio.config import Settings
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit
from tests.test_cartographie_models import MODEL, space  # noqa: F401 (fixture)
from tests.test_contrats_api import _as
from tests.test_snapshots_units import png, svg

SLUG = "boutique-applicatif"
POINTERS = f"cartographie/modeles/{SLUG}.extend.yaml"
FRAME = {"cx": 210.0, "cy": 100.0, "zoom": 1.5, "width": 100, "height": 100}


@pytest.fixture
async def anonymous(app: FastAPI) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def _url(space: ApiSpace) -> str:
    return f"{space.base}/cliches"


async def _list(client: AsyncClient, space: ApiSpace, key: str = SLUG) -> dict[str, Any]:
    answer = await client.get(_url(space), params={"genre": "modeles", "cle": key})
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _take(
    client: AsyncClient,
    space: ApiSpace,
    *,
    fmt: str = "png",
    image: bytes | None = None,
    fingerprint: str | None = None,
    frame: dict[str, Any] | None = None,
    key: str = SLUG,
    view: str = "VUE-COOPERATION",
) -> Any:
    if fingerprint is None:
        fingerprint = (await _list(client, space, key))["fingerprint"]
    size = frame or FRAME
    if image is None:
        width, height = size["width"] * 2, size["height"] * 2
        image = png(width, height) if fmt == "png" else svg("<g/>", width, height)
    return await client.post(
        _url(space),
        data={
            "genre": "modeles",
            "cle": key,
            "vue": view,
            "format": fmt,
            "cadre": json.dumps(size),
            "empreinte": fingerprint or "",
        },
        files={"image": (f"cliche.{fmt}", image, f"image/{fmt}")},
    )


def _volume_files(app: FastAPI) -> list[str]:
    """Les fichiers du volume des clichés (hors écritures en cours), relatifs à sa racine."""
    root: Path = app.state.snapshots.root
    if not root.exists():
        return []
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.parent.name != "tmp"
    )


def _volume_read(app: FastAPI, rel: str) -> str:
    return (app.state.snapshots.root / rel).read_text()


def _volume_state(app: FastAPI) -> dict[str, bytes]:
    """Le contenu de chaque fichier du volume des clichés : une action refusée n'y change
    rien."""
    root: Path = app.state.snapshots.root
    return {rel: (root / rel).read_bytes() for rel in _volume_files(app)}


def _volume_remove(app: FastAPI, rel: str) -> None:
    (app.state.snapshots.root / rel).unlink()


async def _draft_pointers(app: FastAPI, space: ApiSpace) -> str | None:
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        path = root / POINTERS
        return path.read_text() if path.is_file() else None

    found: str | None = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return found


# --- Parcours : cadre, cliché, lien ------------------------------------------------------


async def test_liste_vide_et_reglages_du_cadre(space: ApiSpace) -> None:
    data = await _list(space.client, space)
    assert data["items"] == []
    assert data["published"] is True
    assert data["draft_changed"] is False
    assert data["can_expose"] is True
    assert data["frame"]["scale"] == 2
    assert [(p["width"], p["height"]) for p in data["frame"]["presets"]] == [
        (800, 600),
        (1200, 800),
        (1600, 900),
    ]
    assert data["formats"] == ["png", "svg"]


async def test_cliche_png_servi_sans_compte(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    image = png(200, 200)
    created = await _take(space.client, space, image=image)
    assert created.status_code == 201, created.text
    body = created.json()
    guid = body["id"]
    assert body["path"] == f"/public/cliches/{guid}.png"
    assert body["last_loaded_at"] is None

    # Le lien s'ouvre sans compte (navigation privée), tel quel, avec le bon type.
    shown = await anonymous.get(body["path"])
    assert shown.status_code == 200
    assert shown.content == image
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert shown.headers["cache-control"] == "no-cache"
    assert shown.headers["cross-origin-resource-policy"] == "cross-origin"
    assert "default-src 'none'" in shown.headers["content-security-policy"]
    assert "sandbox" in shown.headers["content-security-policy"]
    assert shown.headers["etag"] and shown.headers["last-modified"]
    assert "set-cookie" not in shown.headers
    # Le même lien sans extension, depuis un autre site (`<img>` d'une page tierce).
    again = await anonymous.get(
        f"/public/cliches/{guid}", headers={"Origin": "https://wiki.example", "Referer": "x"}
    )
    assert (again.status_code, again.content) == (200, image)

    # Chaque chargement met à jour la date du dernier chargement.
    first = (await _list(space.client, space))["items"][0]["last_loaded_at"]
    assert first is not None
    await anonymous.get(body["path"])
    second = (await _list(space.client, space))["items"][0]["last_loaded_at"]
    assert second is not None and second > first

    # Le pointeur est dans le brouillon de la personne, sans paramètre de calcul.
    assert await _draft_pointers(app, space) == f"cliches:\n- {guid}\n"

    # Au journal d'audit, le document exposé, jamais le GUID (il suffit à ouvrir l'image).
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, object_id::text AS id, object_label, detail::text AS detail"
            " FROM audit_log WHERE object_type = 'diagram_snapshot'"
        )
    assert [(r["action"], r["object_label"]) for r in rows] == [
        ("created", f"cartographie/modeles/{SLUG}.modele.yaml")
    ]
    assert all(guid not in r["id"] + r["detail"] for r in rows)


async def test_revalidation_et_head(space: ApiSpace, anonymous: AsyncClient) -> None:
    body = (await _take(space.client, space, fmt="svg")).json()
    shown = await anonymous.get(body["path"])
    assert shown.headers["content-type"] == "image/svg+xml"
    etag = shown.headers["etag"]
    loaded = (await _list(space.client, space))["items"][0]["last_loaded_at"]

    unchanged = await anonymous.get(body["path"], headers={"If-None-Match": etag})
    assert (unchanged.status_code, unchanged.content) == (304, b"")
    assert unchanged.headers["etag"] == etag
    since = await anonymous.get(
        body["path"], headers={"If-Modified-Since": shown.headers["last-modified"]}
    )
    assert since.status_code == 304

    # HEAD : les en-têtes, sans corps ni chargement noté.
    head = await anonymous.head(body["path"])
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-length"] == str(len(shown.content))
    after = (await _list(space.client, space))["items"][0]["last_loaded_at"]
    assert after is not None and loaded is not None and after > loaded  # les deux 304


async def test_deux_cliches_deux_guid(app: FastAPI, space: ApiSpace) -> None:
    first = (await _take(space.client, space)).json()
    second = (await _take(space.client, space, fmt="svg")).json()
    assert first["id"] != second["id"]
    items = (await _list(space.client, space))["items"]
    assert [(i["id"], i["format"], i["pointed"]) for i in items] == [
        (first["id"], "png", True),
        (second["id"], "svg", True),
    ]
    assert _volume_files(app) == sorted(
        [
            f"{first['id']}.png",
            f"{second['id']}.svg",
            f"index/{first['id']}.json",
            f"index/{second['id']}.json",
        ]
    )
    entry = json.loads(_volume_read(app, f"index/{first['id']}.json"))
    assert entry["document"] == f"cartographie/modeles/{SLUG}.modele.yaml"
    assert entry["view"] == "VUE-COOPERATION"
    assert entry["frame"] == FRAME
    assert entry["format"] == "png"
    assert entry["fingerprint"] == (await _list(space.client, space))["fingerprint"]
    assert await _draft_pointers(app, space) == f"cliches:\n- {first['id']}\n- {second['id']}\n"


async def test_la_liste_donne_le_nom_de_la_vue_publiee(space: ApiSpace) -> None:
    """Ticket f77ca91b : la liste montre une vue par son nom, lu dans la version publiée du
    modèle. Une vue sans nom, ou qui n'existe plus dans la version publiée, n'en a pas :
    l'écran montre alors sa clé."""
    named = (await _take(space.client, space)).json()
    unnamed = (await _take(space.client, space, view="VUE-2")).json()
    names = {i["id"]: i["view_name"] for i in (await _list(space.client, space))["items"]}
    assert names == {named["id"]: "Coopération applicative", unnamed["id"]: None}
    forge_edit(
        space,
        {
            f"cartographie/modeles/{SLUG}.modele.yaml": MODEL.replace(
                "- id: VUE-COOPERATION\n  nom: Coopération applicative",
                "- id: VUE-AUTRE\n  nom: Autre vue",
            )
        },
    )
    names = {i["id"]: i["view_name"] for i in (await _list(space.client, space))["items"]}
    assert names == {named["id"]: None, unnamed["id"]: None}


async def test_liens_survivent_au_redemarrage(settings: Settings, space: ApiSpace) -> None:
    body = (await _take(space.client, space)).json()
    restarted = create_app(settings)
    async with (
        LifespanManager(restarted, startup_timeout=60),
        AsyncClient(transport=ASGITransport(app=restarted), base_url="http://test") as http,
    ):
        shown = await http.get(body["path"])
    assert shown.status_code == 200
    assert shown.content[:8] == b"\x89PNG\r\n\x1a\n"


# --- Ce que le lien ne dit pas -----------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        # GUID écrits en dur : les lanceurs parallèles doivent collecter les mêmes tests.
        "/public/cliches/3f6d2a1e-7b4c-4e8a-9d21-5c0b8e7a6f13.png",
        "/public/cliches/3f6d2a1e-7b4c-4e8a-9d21-5c0b8e7a6f13",
        "/public/cliches/pas-un-guid.png",
        "/public/cliches/..%2Findex%2Fx.json",
        "/public/cliches/%2E%2E",
    ],
)
async def test_guid_inconnu_404_sans_rien_dire(anonymous: AsyncClient, path: str) -> None:
    answer = await anonymous.get(path)
    assert answer.status_code == 404
    assert answer.content in (b"", b'{"detail":"Not Found"}')


async def test_mauvaise_extension_ou_image_absente_404(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    body = (await _take(space.client, space)).json()
    wrong = await anonymous.get(f"/public/cliches/{body['id']}.svg")
    assert (wrong.status_code, wrong.content) == (404, b"")
    _volume_remove(app, f"{body['id']}.png")
    gone = await anonymous.get(body["path"])
    assert (gone.status_code, gone.content) == (404, b"")


# --- Droits ------------------------------------------------------------------------------


async def test_sans_le_droit_d_exposer_creation_refusee(app: FastAPI, space: ApiSpace) -> None:
    reader = await _as(app, "lecteur@example.org", ["spaces:read", "cartographie:read"])
    try:
        data = await _list(reader, space)
        assert data["can_expose"] is False
        refused = await _take(reader, space, fingerprint=data["fingerprint"])
        assert refused.status_code == 403
        assert _volume_files(app) == []
    finally:
        await reader.aclose()


async def test_exposer_sans_lire_refuse(app: FastAPI, space: ApiSpace) -> None:
    other = await _as(app, "autre@example.org", ["spaces:read", "diagrammes:expose"])
    try:
        listed = await other.get(_url(space), params={"genre": "modeles", "cle": SLUG})
        assert listed.status_code == 403
        refused = await _take(other, space, fingerprint="x")
        assert refused.status_code == 403
    finally:
        await other.aclose()


async def test_anonyme_refuse(anonymous: AsyncClient, space: ApiSpace) -> None:
    listed = await anonymous.get(_url(space), params={"genre": "modeles", "cle": SLUG})
    assert listed.status_code == 401


async def test_exposer_demande_de_modifier_la_cartographie(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Ticket 61baa446 : prendre, recadrer ou supprimer un cliché d'un modèle écrit son
    pointeur dans un fichier de `cartographie/`, ce qui demande `cartographie:write` en plus
    de « Diagrammes : exposer ». Lire la cartographie ne suffit plus : pas d'« Exposer »
    (`can_expose` faux), la liste reste lisible, les trois actions sont refusées (403) sans
    rien écrire ; le lien public d'un cliché existant s'ouvre toujours sans compte."""
    taken = (await _take(space.client, space)).json()
    before = _volume_state(app)
    pointers = await _draft_pointers(app, space)
    reader = await _as(
        app, "lecteur@example.org", ["spaces:read", "cartographie:read", "diagrammes:expose"]
    )
    writer = await _as(
        app,
        "cartographe@example.org",
        ["spaces:read", "cartographie:read", "cartographie:write", "diagrammes:expose"],
    )
    unexposing = await _as(
        app, "redacteur@example.org", ["spaces:read", "cartographie:read", "cartographie:write"]
    )
    try:
        listed = await _list(reader, space)
        assert listed["can_expose"] is False
        assert [(i["id"], i["path"]) for i in listed["items"]] == [(taken["id"], taken["path"])]
        refused = await _take(reader, space, fingerprint=listed["fingerprint"])
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "forbidden"
        width, height = FRAME["width"] * 2, FRAME["height"] * 2
        reframed = await reader.put(
            f"{_url(space)}/{taken['id']}",
            data={"cadre": json.dumps(FRAME), "empreinte": listed["fingerprint"]},
            files={"image": ("cliche.png", png(width, height, fill=5), "image/png")},
        )
        assert reframed.status_code == 403, reframed.text
        deleted = await reader.delete(
            f"{_url(space)}/{taken['id']}", params={"genre": "modeles", "cle": SLUG}
        )
        assert deleted.status_code == 403, deleted.text
        assert _volume_state(app) == before
        assert await _draft_pointers(app, space) == pointers
        assert (await anonymous.get(taken["path"])).status_code == 200

        # Modifier la cartographie sans le droit d'exposer : toujours rien (critère 4).
        assert (await _list(unexposing, space))["can_expose"] is False
        assert (await _take(unexposing, space)).status_code == 403

        # Avec `cartographie:write` : comme avant.
        mine = await _list(writer, space)
        assert mine["can_expose"] is True
        created = await _take(writer, space, fingerprint=mine["fingerprint"])
        assert created.status_code == 201, created.text
    finally:
        await reader.aclose()
        await writer.aclose()
        await unexposing.aclose()


# --- Refus de l'image et du document -----------------------------------------------------


async def test_svg_piege_refuse_rien_n_est_garde(app: FastAPI, space: ApiSpace) -> None:
    trapped = svg('<rect width="10" height="10" onload="alert(1)"/>', 200, 200)
    refused = await _take(space.client, space, fmt="svg", image=trapped)
    assert refused.status_code == 422
    assert refused.json() == {
        "error": "snapshot_image_invalid",
        "error_args": {"reason": "svg_handler"},
    }
    scripted = svg("<script>alert(1)</script>", 200, 200)
    assert (await _take(space.client, space, fmt="svg", image=scripted)).status_code == 422
    assert _volume_files(app) == []
    assert await _draft_pointers(app, space) is None


async def test_png_qui_n_est_pas_au_double_du_cadre_refuse(space: ApiSpace) -> None:
    refused = await _take(space.client, space, image=png(100, 100))
    assert refused.status_code == 422
    assert refused.json()["error_args"] == {"reason": "size"}
    fake = await _take(space.client, space, image=b"<svg onload='x'/>")
    assert fake.json()["error_args"] == {"reason": "png_signature"}


async def test_cadre_hors_bornes_refuse(space: ApiSpace) -> None:
    refused = await _take(space.client, space, frame={**FRAME, "width": 10})
    assert refused.status_code == 422
    assert refused.json()["error"] == "invalid_request"


async def test_document_modifie_entre_temps_refuse(space: ApiSpace) -> None:
    before = (await _list(space.client, space))["fingerprint"]
    forge_edit(
        space,
        {
            f"cartographie/modeles/{SLUG}.graphique.yaml": (
                "vues:\n  VUE-COOPERATION:\n    noeuds:\n      N1: {x: 0, y: 0, l: 200, h: 80}\n"
            )
        },
    )
    refused = await _take(space.client, space, fingerprint=before)
    assert refused.status_code == 409
    assert refused.json()["error"] == "snapshot_document_changed"


async def test_document_du_seul_brouillon_refuse(space: ApiSpace) -> None:
    created = await space.client.post(
        f"{space.base}/cartographie/modeles", json={"label": "Nouveau", "slug": "nouveau"}
    )
    assert created.status_code == 201, created.text
    data = await _list(space.client, space, "nouveau")
    assert (data["published"], data["fingerprint"], data["draft_changed"]) == (False, None, True)
    refused = await _take(space.client, space, key="nouveau", fingerprint="x")
    assert refused.status_code == 409
    assert refused.json()["error"] == "snapshot_document_unpublished"


async def test_brouillon_qui_modifie_le_document_signale(space: ApiSpace) -> None:
    """Le cliché montre la version publiée : l'écran dit que le brouillon la modifie."""
    published = (await _list(space.client, space))["fingerprint"]
    deleted = await space.client.delete(f"{space.base}/cartographie/modeles/{SLUG}")
    assert deleted.status_code == 200, deleted.text
    data = await _list(space.client, space)
    assert (data["fingerprint"], data["draft_changed"]) == (published, True)
    assert (await _take(space.client, space)).status_code == 201


async def test_genre_ou_cle_inconnus(space: ApiSpace) -> None:
    unknown = await space.client.get(_url(space), params={"genre": "tableaux", "cle": "x"})
    assert unknown.status_code == 404
    bad = await space.client.get(_url(space), params={"genre": "modeles", "cle": "../x"})
    assert bad.status_code == 404
