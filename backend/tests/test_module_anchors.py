"""Vue « Application » : déplacer les ancres des liens (epic « Cartographie
applicative dans raw », ticket a1fd0663). Le choix va dans le `.view.yaml` du
module de départ, dans le brouillon de la personne ; seule l'entrée du lien
change.

Depuis la bascule (ticket 1e5b3664), ce fichier est du travail humain hors de raw,
sous `sources/<source>/views/`, et ne garde que les ancres choisies ; les liens se
calculent depuis le module en base, et la collecte ne touche plus aux vues. Un
`.view.yaml` resté sous `raw/` n'est lu par personne."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.parsers.application import (
    DEFAULT_LINK,
    module_key,
    module_schema,
    set_view_link,
    view_file,
)
from ossie_studio.parsers.conventions import ConventionError, dump_schema, load_schema, schema_file
from ossie_studio.sources.explorer import clear_caches
from tests.conftest import create_plain_user, login
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, forge_read, make_api_space
from tests.test_raw_explorer import _manifest

RAW = "sources/app/raw"
VIEWS = "sources/app/views"
API = "src/Boutique.Api/Boutique.Api.csproj"
DOMAIN = "src/Boutique.Domain/Boutique.Domain.csproj"
INFRA = "src/Boutique.Infra/Boutique.Infra.csproj"
KNOWN = [API, DOMAIN, INFRA]
API_ID, DOMAIN_ID, INFRA_ID = (schema_file(module_key(p)) for p in KNOWN)
API_VIEW = f"{VIEWS}/{view_file(module_key(API))}"
BOTTOM = {"side": "bottom", "at": 0.25}
TOP = {"side": "top", "at": 0.5}


def _module(project: str, deps: tuple[str, ...] = ()) -> str:
    return dump_schema(
        module_schema(
            project=project,
            name=project.rsplit("/", 1)[-1].removesuffix(".csproj"),
            language="csharp",
            nature="library",
            dependencies=deps,
            known_projects=KNOWN,
        )
    )


def _view(links: dict[str, Any]) -> str:
    return dump_schema({"links": links})


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    # Les modules vivent en base (ticket e9016242) ; le `.view.yaml`, travail humain,
    # vit dans le dépôt sous `views/` (ticket 1e5b3664), avec les seules ancres
    # choisies : le lien Api → Infra en a une, elle doit rester.
    await forge_collect(
        app,
        space,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            f"{RAW}/{API_ID}": _module(API, (DOMAIN, INFRA)),
            f"{RAW}/{DOMAIN_ID}": _module(DOMAIN),
            f"{RAW}/{INFRA_ID}": _module(INFRA, (DOMAIN,)),
            API_VIEW: _view({INFRA_ID: {"from": BOTTOM, "to": "auto"}}),
        },
    )
    return space


async def _put(client: AsyncClient, sp: ApiSpace, **body: Any) -> Any:
    payload = {"module": API_ID, "target": DOMAIN_ID, "from": "auto", "to": "auto", **body}
    return await client.put(f"{sp.base}/raw-explorer/app/module/link", json=payload)


async def _anchors(sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.get(f"{sp.base}/raw-explorer/app/application")
    assert r.status_code == 200, r.text
    return {m["id"]: m["anchors"] for m in r.json()["modules"]}


async def _draft_view(app: FastAPI, sp: ApiSpace) -> dict[str, Any] | None:
    workdir = await admin_workdir(app, sp)
    text = await workdir.read_file(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, API_VIEW
    )
    if text is None:
        return None
    data: dict[str, Any] = load_schema(text)
    return data


async def _draft_paths(sp: ApiSpace) -> dict[str, str]:
    body = (await sp.client.get(f"{sp.base}/draft")).json()
    return {o["path"]: o["state"] for o in body["objects"]}


async def _application(sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.get(f"{sp.base}/raw-explorer/app/application")
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


# --- Critères 1 et 2 : déplacer l'arrivée, écrit dans le brouillon, gardé à la réouverture --


async def test_deplacer_l_arrivee_d_un_lien(app: FastAPI, sp: ApiSpace) -> None:
    r = await _put(sp.client, sp, to=TOP)
    assert r.status_code == 200, r.text
    assert r.json() == {"module": API_ID, "target": DOMAIN_ID, "from": "auto", "to": TOP}
    # Écrit dans le `.view` du module de départ, sous `views/`, dans le brouillon ;
    # l'autre entrée est gardée telle quelle. Rien sous raw/.
    view = await _draft_view(app, sp)
    assert view is not None
    assert view["links"] == {
        DOMAIN_ID: {"from": "auto", "to": TOP},
        INFRA_ID: {"from": BOTTOM, "to": "auto"},
    }
    assert await _draft_paths(sp) == {API_VIEW: "modified"}
    # La publication n'a rien reçu : le brouillon seul porte le changement.
    published = load_schema(forge_read(sp, API_VIEW) or "")
    assert DOMAIN_ID not in published["links"]
    # Rouvrir la vue : l'ancre est appliquée (les liens sans choix n'apparaissent pas).
    clear_caches()
    anchors = await _anchors(sp)
    assert anchors[API_ID] == {
        DOMAIN_ID: {"from": "auto", "to": TOP},
        INFRA_ID: {"from": BOTTOM, "to": "auto"},
    }
    assert anchors[DOMAIN_ID] == {}
    # Même choix une seconde fois : rien à écrire.
    again = await _put(sp.client, sp, to=TOP)
    assert again.status_code == 200


# --- Critère 5 : remettre l'ancre calculée ------------------------------------------------


async def test_remettre_l_ancre_calculee(app: FastAPI, sp: ApiSpace) -> None:
    await _put(sp.client, sp, to=TOP)
    r = await _put(sp.client, sp)  # auto aux deux bouts
    assert r.status_code == 200, r.text
    # Seules les ancres choisies restent dans le fichier (ticket 1e5b3664).
    view = await _draft_view(app, sp)
    assert view is not None and view["links"] == {INFRA_ID: {"from": BOTTOM, "to": "auto"}}
    assert DOMAIN_ID not in (await _anchors(sp))[API_ID]
    # La dernière ancre choisie remise à `auto` : le fichier part.
    r = await _put(sp.client, sp, target=INFRA_ID)
    assert r.status_code == 200, r.text
    assert await _draft_view(app, sp) is None
    assert await _draft_paths(sp) == {API_VIEW: "deleted"}
    assert (await _anchors(sp))[API_ID] == {}


# --- Ticket 1e5b3664 : ancre posée → fichier humain sous views/, affichage identique ------


async def test_ancre_posee_cree_le_fichier_sous_views_affichage_identique(
    app: FastAPI, sp: ApiSpace
) -> None:
    forge_edit(sp, {API_VIEW: None})  # aucune ancre choisie
    clear_caches()
    before = await _application(sp)
    assert {m["id"]: m["anchors"] for m in before["modules"]}[API_ID] == {}
    r = await _put(sp.client, sp, to=TOP)
    assert r.status_code == 200, r.text
    # Le fichier naît sous views/, avec la seule entrée choisie.
    assert await _draft_paths(sp) == {API_VIEW: "created"}
    assert await _draft_view(app, sp) == {"links": {DOMAIN_ID: {"from": "auto", "to": TOP}}}
    # L'affichage : mêmes modules et mêmes liens (calculés depuis les modules en base),
    # seule l'ancre choisie s'ajoute.
    clear_caches()
    after = await _application(sp)

    def without_anchors(view: dict[str, Any]) -> list[dict[str, Any]]:
        return [{k: v for k, v in m.items() if k != "anchors"} for m in view["modules"]]

    assert without_anchors(after) == without_anchors(before)
    anchors = {m["id"]: m["anchors"] for m in after["modules"]}
    assert anchors == {
        API_ID: {DOMAIN_ID: {"from": "auto", "to": TOP}},
        DOMAIN_ID: {},
        INFRA_ID: {},
    }


async def test_un_view_reste_sous_raw_est_ignore(sp: ApiSpace) -> None:
    """Un `.view.yaml` d'avant la bascule, resté sous raw/ dans le dépôt : personne ne
    le lit ; une ancre posée va sous views/."""
    old = f"{RAW}/{view_file(module_key(API))}"
    forge_edit(sp, {old: _view({DOMAIN_ID: {"from": TOP, "to": TOP}})})
    clear_caches()
    assert (await _anchors(sp))[API_ID] == {INFRA_ID: {"from": BOTTOM, "to": "auto"}}
    r = await _put(sp.client, sp, to=TOP)
    assert r.status_code == 200, r.text
    assert await _draft_paths(sp) == {API_VIEW: "modified"}
    kept = load_schema(forge_read(sp, old) or "")
    assert kept["links"] == {DOMAIN_ID: {"from": TOP, "to": TOP}}


# --- Critère 6 : sans le droit de collecter, pas d'écriture ---------------------------------


async def test_droits_et_erreurs(app: FastAPI, sp: ApiSpace) -> None:
    await create_plain_user(app, "lecteur@example.org", "mot-de-passe-lecteur")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur@example.org", "mot-de-passe-lecteur")
        assert (await _put(other, sp, to=TOP)).status_code == 403
    # Un lien que le module n'a pas, un module inconnu, une ancre hors bornes.
    assert (await _put(sp.client, sp, target=API_ID)).status_code == 404
    assert (await _put(sp.client, sp, module="inconnu.schema.yaml")).status_code == 404
    assert (await _put(sp.client, sp, to={"side": "top", "at": 2})).status_code == 422
    assert (await _put(sp.client, sp, to={"side": "milieu", "at": 0.5})).status_code == 422
    # Un `.view` illisible n'est jamais écrasé.
    forge_edit(sp, {API_VIEW: "links: [pas, valide"})
    clear_caches()
    refused = await _put(sp.client, sp, to=TOP)
    assert refused.status_code == 409
    assert refused.json()["error"] == "view_unreadable"


# --- Critères 3 et 4 : la collecte ne touche plus aux ancres (ticket 1e5b3664) ------------
#
# `sync_module_views`, qui réécrivait les `.view.yaml` à la collecte, n'existe plus : la
# collecte ne produit aucun `.view.yaml` (`test_application_collect`), et un lien disparu
# n'est plus dessiné puisque les liens se calculent depuis le module en base.


def test_une_seule_entree_change() -> None:
    text = _view({INFRA_ID: {"from": TOP, "to": "auto"}})
    updated = set_view_link(text, DOMAIN_ID, {"from": "auto", "to": TOP})
    assert updated is not None
    assert load_schema(updated)["links"][INFRA_ID] == {"from": TOP, "to": "auto"}
    assert set_view_link(updated, DOMAIN_ID, {"from": "auto", "to": TOP}) is None
    # Remise à `auto` : l'entrée part, les autres restent.
    back = set_view_link(updated, DOMAIN_ID, DEFAULT_LINK)
    assert back is not None
    assert load_schema(back) == {"links": {INFRA_ID: {"from": TOP, "to": "auto"}}}
    # Fichier absent : créé avec la seule ancre choisie ; `auto` n'écrit rien.
    created = set_view_link(None, DOMAIN_ID, {"from": TOP, "to": "auto"})
    assert created is not None
    assert load_schema(created) == {"links": {DOMAIN_ID: {"from": TOP, "to": "auto"}}}
    assert set_view_link(None, DOMAIN_ID, DEFAULT_LINK) is None
    with pytest.raises(ConventionError):
        set_view_link("links: [", DOMAIN_ID, DEFAULT_LINK)


# --- Bug 490a4b3c : une source que la vue ne déclare pas se lit, ses ancres ne s'écrivent pas


async def test_ancres_refusees_sur_une_source_non_declaree(app: FastAPI, sp: ApiSpace) -> None:
    """Le raw de `erp` est en base (collectée depuis le brouillon d'un autre) mais la vue
    ne la déclare pas : la vue « Application » s'ouvre, déplacer une ancre est refusé et
    rien n'est écrit dans le brouillon."""
    from tests.raw_helpers import store_raw

    await store_raw(
        app,
        sp.space_id,
        {
            f"sources/erp/raw/{API_ID}": _module(API, (DOMAIN, INFRA)),
            f"sources/erp/raw/{DOMAIN_ID}": _module(DOMAIN),
            f"sources/erp/raw/{INFRA_ID}": _module(INFRA, (DOMAIN,)),
        },
    )
    r = await sp.client.get(f"{sp.base}/raw-explorer/erp/application")
    assert r.status_code == 200, r.text
    assert {m["id"] for m in r.json()["modules"]} == {API_ID, DOMAIN_ID, INFRA_ID}
    before = await _draft_paths(sp)
    payload = {"module": API_ID, "target": DOMAIN_ID, "from": "auto", "to": TOP}
    r = await sp.client.put(f"{sp.base}/raw-explorer/erp/module/link", json=payload)
    assert r.status_code == 404 and r.json()["error"] == "raw_explorer_object_not_found"
    assert await _draft_paths(sp) == before
