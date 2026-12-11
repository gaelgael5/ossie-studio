"""Exposer un diagramme de datasets sur un site tiers, par l'API (ticket 91a40b5e) : le
diagramme d'un domaine, celui d'un dataset et un diagramme ajouté, avec le socle des autres
genres (cadre, cliché, lien sans compte, liste, recadrage, suppression, resynchronisation à
la publication).

Un diagramme de datasets n'est pas un fichier : il est généré à chaque ouverture. Son
empreinte porte sur ce qu'il montre (texte, annexe, schémas des datasets) et ses GUID vont
dans son fichier de mise en page (`*.class.yaml`, décision de Gael du 10 décembre 2026)."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.snapshots import classes as classes_module
from ossie_studio.snapshots.genres import clear_fingerprint_memo
from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, admin_workdir, make_api_space, set_credential
from tests.test_contrats_api import _as
from tests.test_domain_files_api import _dataset, _ventes
from tests.test_snapshots_api import (  # noqa: F401 (fixture)
    FRAME,
    _volume_files,
    _volume_read,
    anonymous,
)
from tests.test_snapshots_sync_api import _publish, _reasons, _resync, _sync
from tests.test_snapshots_units import png, svg

GENRE = "classes"
IMAGE = (int(FRAME["width"]) * 2, int(FRAME["height"]) * 2)


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(sp: ApiSpace) -> str:
    return f"{sp.base}/cliches"


async def _list(sp: ApiSpace, key: str) -> dict[str, Any]:
    answer = await sp.client.get(_url(sp), params={"genre": GENRE, "cle": key})
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _take(sp: ApiSpace, key: str, fmt: str = "png") -> dict[str, Any]:
    fingerprint = (await _list(sp, key))["fingerprint"]
    image = png(*IMAGE) if fmt == "png" else svg("<rect/>", *IMAGE)
    media = "image/svg+xml" if fmt == "svg" else "image/png"
    created = await sp.client.post(
        _url(sp),
        data={
            "genre": GENRE,
            "cle": key,
            "format": fmt,
            "cadre": json.dumps(FRAME),
            "empreinte": fingerprint or "",
        },
        files={"image": (f"cliche.{fmt}", image, media)},
    )
    assert created.status_code == 201, created.text
    data: dict[str, Any] = created.json()
    return data


async def _draft_doc(app: FastAPI, sp: ApiSpace, rel: str) -> Any:
    """Le fichier dans le brouillon de l'administrateur, lu en YAML ; None s'il n'y est pas."""
    workdir = await admin_workdir(app, sp)

    def read(root: Path) -> Any:
        path = root / rel
        return yaml.safe_load(path.read_text()) if path.is_file() else None

    return await workdir.read_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, read
    )


def _ref(domain: str, dataset: str) -> dict[str, str]:
    return {"domain": domain, "dataset": dataset}


async def _published_domain(app: FastAPI, sp: ApiSpace) -> None:
    """Le domaine `ventes` (Client web, Commande, Panier virtuel) et un diagramme ajouté
    « Vue A » qui montre Client web et Commande, publiés."""
    domain = await _ventes(sp)
    created = await sp.client.post(f"{domain}/class-diagrams", json={"name": "Vue A"})
    assert created.status_code == 201, created.text
    objects = [_ref("ventes", "Client web"), _ref("ventes", "Commande")]
    saved = await sp.client.put(
        f"{domain}/class-diagrams/vue-a", json={"name": "Vue A", "objects": objects, "links": []}
    )
    assert saved.status_code == 200, saved.text
    await set_credential(app, sp)
    published = await _publish(app, sp, sp.client, "Le domaine ventes")
    assert published.status_code == 200, published.text


KEYS = ("ventes", "ventes/Commande", "ventes:vue-a")


async def test_exposer_les_trois_diagrammes_lien_sans_compte(
    app: FastAPI, sp: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 1 : le diagramme d'un domaine, celui d'un dataset et un diagramme ajouté
    s'exposent (PNG ou SVG) ; le lien s'ouvre sans compte. Les GUID vont dans le fichier
    de mise en page de chaque diagramme ; ses écrans le lisent toujours."""
    await _published_domain(app, sp)
    taken: dict[str, dict[str, Any]] = {}
    for key, fmt in zip(KEYS, ("png", "png", "svg"), strict=True):
        listed = await _list(sp, key)
        assert (listed["published"], listed["draft_changed"], listed["items"]) == (True, False, [])
        assert listed["can_expose"] is True
        taken[key] = await _take(sp, key, fmt)
        entry = json.loads(_volume_read(app, f"index/{taken[key]['id']}.json"))
        assert (entry["genre"], entry["key"], entry["view"]) == (GENRE, key, None)
    assert json.loads(_volume_read(app, f"index/{taken['ventes:vue-a']['id']}.json"))[
        "document"
    ] == ("domaines/ventes.vue-a.diagram.class.yaml")

    assert await _draft_doc(app, sp, "domaines/ventes.class.yaml") == {
        "version": 1,
        "positions": {},
        "cliches": [taken["ventes"]["id"]],
    }
    dataset = await _draft_doc(app, sp, "domaines/ventes.commande.class.yaml")
    assert dataset["cliches"] == [taken["ventes/Commande"]["id"]]
    added = await _draft_doc(app, sp, "domaines/ventes.vue-a.diagram.class.yaml")
    assert (added["name"], added["cliches"]) == ("Vue A", [taken["ventes:vue-a"]["id"]])
    # Les écrans du diagramme lisent toujours ces fichiers.
    layout = await sp.client.get(f"{sp.base}/domains/ventes/diagram/layout")
    assert (layout.status_code, layout.json()["positions"]) == (200, {})
    vue = await sp.client.get(f"{sp.base}/domains/ventes/class-diagrams/vue-a")
    assert vue.status_code == 200, vue.text
    assert vue.json()["name"] == "Vue A"
    # Les pointeurs seuls ne demandent aucun recalcul (critère 3).
    assert (await _sync(sp.client, sp))["items"] == []
    published = await _publish(app, sp, sp.client, "Expose les diagrammes")
    assert published.status_code == 200, published.text

    for key, fmt in zip(KEYS, ("png", "png", "svg"), strict=True):
        [item] = (await _list(sp, key))["items"]
        assert (item["id"], item["state"], item["pointed"]) == (taken[key]["id"], "ok", True)
        served = await anonymous.get(item["path"])
        assert served.status_code == 200
        assert served.headers["content-type"].startswith(f"image/{fmt}")


async def test_schema_modifie_resynchroniser_puis_fusion(
    app: FastAPI, sp: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 2 et 3 : un champ ajouté à « Commande » rend à resynchroniser les clichés
    des diagrammes qui le montrent (domaine, dataset, diagramme ajouté), pas celui de
    « Panier » qui ne le montre pas ; une modification sans effet sur l'image ne bloque
    pas ; après recalcul, la fusion remplace l'image sous le même lien."""
    await _published_domain(app, sp)
    taken = {key: await _take(sp, key) for key in (*KEYS, "ventes/Panier")}
    published = await _publish(app, sp, sp.client, "Expose les diagrammes")
    assert published.status_code == 200, published.text
    old = {key: (await anonymous.get(item["path"])).content for key, item in taken.items()}

    # Ce que l'image ne montre pas : rien à resynchroniser, rien de bloqué.
    edited = await sp.client.patch(
        f"{sp.base}/domains/ventes", json={"label": "Ventes", "description": "Autre texte."}
    )
    assert edited.status_code == 200, edited.text
    assert (await _sync(sp.client, sp))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, sp, sp.client)

    body = {**_dataset("Commande", "crm.commande", "id", "client_id", "total"), "confirm": True}
    saved = await sp.client.put(f"{sp.base}/domains/ventes/datasets/Commande", json=body)
    assert saved.status_code == 200, saved.text
    sync = await _sync(sp.client, sp)
    stale = {i["key"]: i for i in sync["items"]}
    assert sorted(stale) == sorted(KEYS)
    assert {i["state"] for i in sync["items"]} == {"stale"} and sync["stale"] == 3
    assert {i["id"] for i in sync["items"]} == {taken[key]["id"] for key in KEYS}
    assert "snapshots_stale" in await _reasons(app, sp, sp.client)

    new = png(*IMAGE, fill=5)
    for item in sync["items"]:
        answer = await _resync(sp.client, sp, item, new)
        assert answer.status_code == 200, answer.text
        assert answer.json()["state"] == "synced"
    after = await _sync(sp.client, sp)
    assert (after["stale"], {i["state"] for i in after["items"]}) == (0, {"synced"})
    assert "snapshots_stale" not in await _reasons(app, sp, sp.client)
    # Avant la fusion, le lien sert toujours l'image d'avant.
    assert (await anonymous.get(taken["ventes"]["path"])).content == old["ventes"]
    done = await _publish(app, sp, sp.client, "Un champ de plus")
    assert done.status_code == 200, done.text
    for key in KEYS:
        assert (await anonymous.get(taken[key]["path"])).content == new
    assert (await anonymous.get(taken["ventes/Panier"]["path"])).content == old["ventes/Panier"]


async def test_renommer_et_supprimer_des_diagrammes_exposes(
    app: FastAPI, sp: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 4 et 5 : renommer un dataset ou un diagramme ajouté garde le lien (le GUID
    suit le fichier de mise en page, l'index prend la nouvelle clé à la fusion) ; supprimer
    un diagramme liste son cliché à la publication, et son lien rend 404 après la fusion ;
    la liste, le recadrage et la suppression marchent comme pour les autres genres."""
    await _published_domain(app, sp)
    taken = {key: await _take(sp, key) for key in ("ventes/Client web", *KEYS[1:])}
    published = await _publish(app, sp, sp.client, "Expose les diagrammes")
    assert published.status_code == 200, published.text
    client_id, commande_id, vue_id = (taken[key]["id"] for key in taken)

    rename = {**_dataset("Client", "crm.client", "id"), "confirm": True}
    renamed = await sp.client.put(f"{sp.base}/domains/ventes/datasets/Client web", json=rename)
    assert renamed.status_code == 200, renamed.text
    vue = (await sp.client.get(f"{sp.base}/domains/ventes/class-diagrams/vue-a")).json()
    objects = [_ref(o["domain"], o["dataset"]) for o in vue["objects"]]
    assert objects[0] == _ref("ventes", "Client")
    moved = await sp.client.put(
        f"{sp.base}/domains/ventes/class-diagrams/vue-a",
        json={"name": "Vue B", "objects": objects, "links": []},
    )
    assert moved.status_code == 200, moved.text
    removed = await sp.client.delete(f"{sp.base}/domains/ventes/datasets/Commande")
    assert removed.status_code == 204, removed.text

    assert (await _draft_doc(app, sp, "domaines/ventes.client.class.yaml"))["cliches"] == [
        client_id
    ]
    assert (await _draft_doc(app, sp, "domaines/ventes.vue-b.diagram.class.yaml"))["cliches"] == [
        vue_id
    ]
    assert await _draft_doc(app, sp, "domaines/ventes.commande.class.yaml") is None
    # La liste du diagramme renommé montre son cliché, pas un pointeur perdu.
    [listed] = (await _list(sp, "ventes/Client"))["items"]
    assert (listed["id"], listed["state"]) == (client_id, "ok")

    sync = await _sync(sp.client, sp)
    states = {i["id"]: (i["state"], i["key"]) for i in sync["items"]}
    assert states == {
        client_id: ("stale", "ventes/Client"),
        commande_id: ("removed", "ventes/Commande"),
        vue_id: ("stale", "ventes:vue-b"),
    }
    new = png(*IMAGE, fill=9)
    for item in sync["items"]:
        if item["state"] == "stale":
            answer = await _resync(sp.client, sp, item, new)
            assert answer.status_code == 200, answer.text
    done = await _publish(app, sp, sp.client, "Renomme et retire")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(taken["ventes/Commande"]["path"])).status_code == 404
    for snapshot_id, key, document in (
        (client_id, "ventes/Client", "domaines/ventes.client.class.yaml"),
        (vue_id, "ventes:vue-b", "domaines/ventes.vue-b.diagram.class.yaml"),
    ):
        entry = json.loads(_volume_read(app, f"index/{snapshot_id}.json"))
        assert (entry["key"], entry["document"]) == (key, document)
        assert (await anonymous.get(f"/public/cliches/{snapshot_id}.png")).content == new

    # Recadrer puis supprimer, comme pour les autres genres.
    listed_after = await _list(sp, "ventes/Client")
    [item] = listed_after["items"]
    assert (item["id"], item["pointed"]) == (client_id, True)
    frame = {**FRAME, "cx": 150.0}
    reframed = await sp.client.put(
        f"{_url(sp)}/{client_id}",
        data={"cadre": json.dumps(frame), "empreinte": listed_after["fingerprint"]},
        files={"image": ("cliche.png", png(*IMAGE, fill=3), "image/png")},
    )
    assert reframed.status_code == 200, reframed.text
    assert reframed.json()["frame"]["cx"] == 150.0
    deleted = await sp.client.delete(
        f"{_url(sp)}/{client_id}", params={"genre": GENRE, "cle": "ventes/Client"}
    )
    assert deleted.status_code == 200, deleted.text
    assert (await anonymous.get(f"/public/cliches/{client_id}.png")).status_code == 404
    # Plus de GUID ni de position : le fichier de mise en page part avec le dernier.
    assert await _draft_doc(app, sp, "domaines/ventes.client.class.yaml") is None
    # Un diagramme ajouté supprimé : son cliché est listé, son lien part à la fusion.
    gone = await sp.client.delete(f"{sp.base}/domains/ventes/class-diagrams/vue-b")
    assert gone.status_code == 204, gone.text
    sync = await _sync(sp.client, sp)
    assert [(i["id"], i["state"]) for i in sync["items"]] == [(vue_id, "removed")]
    done = await _publish(app, sp, sp.client, "Retire la vue")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(f"/public/cliches/{vue_id}.png")).status_code == 404


@pytest.fixture
def drawings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Les diagrammes générés pour une empreinte (le calcul coûteux, ticket 94ec5892)."""
    clear_fingerprint_memo()
    done: list[str] = []
    real = classes_module._drawing

    def counted(root: Path, target: classes_module.ClassTarget) -> object:
        done.append(classes_module.key_of(target))
        return real(root, target)

    monkeypatch.setattr(classes_module, "_drawing", counted)
    yield done
    clear_fingerprint_memo()


async def test_lectures_de_la_publication_sans_recalcul(
    app: FastAPI, sp: ApiSpace, drawings: list[str]
) -> None:
    """Ticket 94ec5892. Critère 1 : deux lectures de l'état d'une même publication sans
    changement, la seconde ne génère aucun diagramme. Critère 2 : une position déplacée ou
    un schéma modifié, relus, sont recalculés et rendent le cliché « à resynchroniser ».
    Critère 3 : un domaine cité par un diagramme ajouté qui change, le diagramme ajouté est
    recalculé."""
    await _published_domain(app, sp)
    await _ventes(sp, "autre")
    vue = (await sp.client.get(f"{sp.base}/domains/ventes/class-diagrams/vue-a")).json()
    objects = [_ref(o["domain"], o["dataset"]) for o in vue["objects"]]
    saved = await sp.client.put(
        f"{sp.base}/domains/ventes/class-diagrams/vue-a",
        json={"name": "Vue A", "objects": [*objects, _ref("autre", "Panier")], "links": []},
    )
    assert saved.status_code == 200, saved.text
    published = await _publish(app, sp, sp.client, "Un domaine cité")
    assert published.status_code == 200, published.text
    taken = {key: await _take(sp, key) for key in KEYS}
    published = await _publish(app, sp, sp.client, "Expose les diagrammes")
    assert published.status_code == 200, published.text

    # Une modification que l'image ne montre pas : la publication touche le domaine.
    edited = await sp.client.patch(
        f"{sp.base}/domains/ventes", json={"label": "Ventes", "description": "Autre texte."}
    )
    assert edited.status_code == 200, edited.text
    drawings.clear()
    assert (await _sync(sp.client, sp))["items"] == []
    assert sorted(set(drawings)) == sorted(KEYS)
    drawings.clear()
    assert (await _sync(sp.client, sp))["items"] == []
    assert drawings == []

    # Critère 2 : une boîte déplacée dans le diagramme du domaine entier.
    moved = await sp.client.put(
        f"{sp.base}/domains/ventes/diagram/layout",
        json={"positions": {"Client web": {"x": 40, "y": 60}}},
    )
    assert moved.status_code == 200, moved.text
    drawings.clear()
    sync = await _sync(sp.client, sp)
    assert [(i["key"], i["state"]) for i in sync["items"]] == [("ventes", "stale")]
    assert "ventes" in drawings
    drawings.clear()
    assert [i["key"] for i in (await _sync(sp.client, sp))["items"]] == ["ventes"]
    assert drawings == []

    # Critère 3 : un champ ajouté au dataset cité de l'autre domaine.
    body = {**_dataset("Panier", "", "client", "total", consultable=False), "confirm": True}
    changed = await sp.client.put(f"{sp.base}/domains/autre/datasets/Panier", json=body)
    assert changed.status_code == 200, changed.text
    drawings.clear()
    sync = await _sync(sp.client, sp)
    assert sorted((i["key"], i["state"]) for i in sync["items"]) == [
        ("ventes", "stale"),
        ("ventes:vue-a", "stale"),
    ]
    assert drawings.count("ventes:vue-a") >= 1
    assert {i["id"] for i in sync["items"]} == {taken["ventes"]["id"], taken["ventes:vue-a"]["id"]}


async def _try_take(client: AsyncClient, sp: ApiSpace, key: str, fingerprint: str) -> Any:
    return await client.post(
        _url(sp),
        data={
            "genre": GENRE,
            "cle": key,
            "format": "png",
            "cadre": json.dumps(FRAME),
            "empreinte": fingerprint,
        },
        files={"image": ("cliche.png", png(*IMAGE), "image/png")},
    )


async def test_exposer_demande_de_modifier_les_domaines(
    app: FastAPI, sp: ApiSpace, anonymous: AsyncClient
) -> None:
    """Ticket d3278ec4 : prendre, recadrer ou supprimer un cliché d'un diagramme de
    datasets demande `curation:write` (le pointeur va dans un fichier du domaine). Avec la
    seule lecture des domaines : pas d'« Exposer » (`can_expose` faux), la liste reste
    lisible, les trois actions sont refusées (403) sans rien écrire ; le lien public d'un
    cliché existant s'ouvre toujours sans compte. Avec `curation:write` : comme avant."""
    await _published_domain(app, sp)
    taken = await _take(sp, "ventes")
    published = await _publish(app, sp, sp.client, "Expose le diagramme")
    assert published.status_code == 200, published.text
    before = _volume_files(app)
    reader = await _as(
        app, "lectrice@example.org", ["spaces:read", "curation:read", "diagrammes:expose"]
    )
    writer = await _as(
        app,
        "curatrice@example.org",
        ["spaces:read", "curation:read", "curation:write", "diagrammes:expose"],
    )
    try:
        for key in KEYS:
            listed = await reader.get(_url(sp), params={"genre": GENRE, "cle": key})
            assert listed.status_code == 200, listed.text
            assert listed.json()["can_expose"] is False
        listed = (await reader.get(_url(sp), params={"genre": GENRE, "cle": "ventes"})).json()
        assert [i["id"] for i in listed["items"]] == [taken["id"]]
        # Critère 3 : les trois actions, refusées sans rien écrire.
        refused = await _try_take(reader, sp, "ventes/Commande", listed["fingerprint"])
        assert refused.status_code == 403, refused.text
        reframed = await reader.put(
            f"{_url(sp)}/{taken['id']}",
            data={"cadre": json.dumps(FRAME), "empreinte": listed["fingerprint"]},
            files={"image": ("cliche.png", png(*IMAGE, fill=3), "image/png")},
        )
        assert reframed.status_code == 403, reframed.text
        deleted = await reader.delete(
            f"{_url(sp)}/{taken['id']}", params={"genre": GENRE, "cle": "ventes"}
        )
        assert deleted.status_code == 403, deleted.text
        assert _volume_files(app) == before
        draft = await reader.get(f"{sp.base}/draft")
        assert (draft.status_code, draft.json()["objects"]) == (200, []), draft.text
        # Critère 4 : le lien public s'ouvre toujours sans compte.
        assert (await anonymous.get(taken["path"])).status_code == 200

        # Critère 1 : avec `curation:write`, l'exposition marche comme avant.
        params = {"genre": GENRE, "cle": "ventes/Commande"}
        mine = (await writer.get(_url(sp), params=params)).json()
        assert mine["can_expose"] is True
        created = await _try_take(writer, sp, "ventes/Commande", mine["fingerprint"])
        assert created.status_code == 201, created.text
    finally:
        await reader.aclose()
        await writer.aclose()


async def test_lecture_des_domaines_requise(app: FastAPI, sp: ApiSpace) -> None:
    """Le droit de lire un diagramme de datasets est celui de lire les domaines."""
    await _published_domain(app, sp)
    other = await _as(app, "autre@example.org", ["spaces:read", "diagrammes:expose"])
    try:
        listed = await other.get(_url(sp), params={"genre": GENRE, "cle": "ventes"})
        assert listed.status_code == 403
    finally:
        await other.aclose()
    unknown = await sp.client.get(_url(sp), params={"genre": GENRE, "cle": "Ventes/../x"})
    assert unknown.status_code == 404
