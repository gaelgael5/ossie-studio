"""Renommer un objet affiché redemande le recalcul des images exposées, par l'API (ticket
540dbded). La publication qui renomme un objet ne touche pas le document du diagramme :
elle retrouve les documents exposés qui montrent cet objet, et leurs clichés deviennent
« à resynchroniser » comme pour une modification du document. Espace, objets et documents
abstraits et inventés."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests import test_snapshots_decisions_api as decisions
from tests import test_snapshots_processes_api as processes
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, set_credential
from tests.test_cartographie_models import MODEL, space  # noqa: F401 (fixture)
from tests.test_snapshots_api import SLUG, _take, anonymous  # noqa: F401 (fixture)
from tests.test_snapshots_sync_api import (
    IMAGE,
    _draft_text,
    _exposed,
    _publish,
    _reasons,
    _resync,
    _served,
    _sync,
)
from tests.test_snapshots_units import png, svg

APP = "cartographie/objets/application/app-boutique.yaml"
APP_TEXT = "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique en ligne\n"
FACTURE = "cartographie/objets/document-metier/obj-facture.yaml"
COMMANDE = "cartographie/objets/document-metier/obj-commande.yaml"


async def _states(client: AsyncClient, space: ApiSpace) -> list[tuple[str, str]]:
    return sorted((i["id"], i["state"]) for i in (await _sync(client, space))["items"])


# --- Modèles ArchiMate -------------------------------------------------------------------


async def test_renommer_un_element_affiche_bloque_puis_l_image_suit(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 1 : la publication bloque « à resynchroniser » ; après recalcul, la fusion
    remplace l'image sous le même lien."""
    first, second = await _exposed(app, space)
    old = [await _served(anonymous, first), await _served(anonymous, second)]
    await _draft_text(app, space, APP, APP_TEXT.replace("Boutique en ligne", "Boutique web"))

    sync = await _sync(space.client, space)
    assert sorted((i["id"], i["state"]) for i in sync["items"]) == sorted(
        [(first["id"], "stale"), (second["id"], "stale")]
    )
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    refused = await _publish(app, space, space.client, "Renomme la boutique")
    assert refused.status_code == 409
    assert "snapshots_stale" in refused.json()["error_args"]["reasons"]

    images = {"png": png(*IMAGE, fill=5), "svg": svg('<rect width="5"/>', *IMAGE)}
    for entry in sync["items"]:
        done = await _resync(space.client, space, entry, images[entry["format"]])
        assert done.status_code == 200, done.text
        assert done.json()["state"] == "synced"
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    assert [await _served(anonymous, first), await _served(anonymous, second)] == old
    published = await _publish(app, space, space.client, "Renomme la boutique")
    assert published.status_code == 200, published.text
    assert [await _served(anonymous, first), await _served(anonymous, second)] == [
        images["png"],
        images["svg"],
    ]
    assert (await _sync(space.client, space))["items"] == []


async def test_objet_non_affiche_ou_propriete_non_dessinee_ne_bloquent_pas(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 3 et 4 : renommer un objet qu'aucun cliché n'affiche, ou changer une
    propriété d'un objet affiché que l'image ne montre pas (sa documentation)."""
    first, second = await _exposed(app, space)
    old = [await _served(anonymous, first), await _served(anonymous, second)]
    await _draft_text(
        app, space, FACTURE, "cle: OBJ-FACTURE\ntype: document-metier\nnom: Facture client\n"
    )
    await _draft_text(app, space, APP, APP_TEXT + "documentation: Vend en ligne.\n")
    assert (await _sync(space.client, space))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    published = await _publish(app, space, space.client, "Documente")
    assert published.status_code == 200, published.text
    assert [await _served(anonymous, first), await _served(anonymous, second)] == old


async def test_objet_affiche_par_plusieurs_documents(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : chaque cliché de chaque document qui montre l'objet est à resynchroniser."""
    copy = MODEL.replace("MOD-BOUTIQUE-APPLICATIF", "MOD-BOUTIQUE-COPIE").replace(
        "boutique-applicatif.graphique", "boutique-copie.graphique"
    )
    forge_edit(
        space,
        {
            "cartographie/modeles/boutique-copie.modele.yaml": copy,
            "cartographie/modeles/boutique-copie.graphique.yaml": "vues: {}\n",
        },
    )
    await set_credential(app, space)
    taken = [
        (await _take(space.client, space)).json(),
        (await _take(space.client, space, key="boutique-copie")).json(),
    ]
    assert all("id" in t for t in taken), taken
    published = await _publish(app, space, space.client, "Expose deux modèles")
    assert published.status_code == 200, published.text
    await _draft_text(app, space, APP, APP_TEXT.replace("Boutique en ligne", "Boutique web"))
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)


async def test_objet_supprime_alors_qu_un_cliche_l_affiche(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : le cliché est à resynchroniser ; pas d'erreur serveur."""
    first, second = await _exposed(app, space)
    await _draft_text(app, space, COMMANDE, None)
    assert await _states(space.client, space) == sorted(
        [(first["id"], "stale"), (second["id"], "stale")]
    )


# --- Processus BPMN et décisions DMN -------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures"
PROCESS_KEY, DECISION_KEY = "PRC-VENTE-DETAIL", "DMN-REMISE"
ROLE = "cartographie/objets/role/rol-vendeur.yaml"
PRINCIPLE = "cartographie/objets/principe/pri-regle.yaml"


@pytest.fixture
async def carto(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un processus et une décision publiés, rattachés à des objets de la cartographie."""
    made = await make_api_space(client, app, tmp_path)
    types = {
        "processus-metier": "BusinessProcess\nx-details: bpmn",
        "collaboration": "BusinessCollaboration",
        "acteur": "BusinessActor",
        "role": "BusinessRole",
        "objet-metier": "BusinessObject",
        "decision": "BusinessProcess\nx-details: dmn",
        "document-metier": "BusinessObject",
        "principe": "Principle",
    }
    objects = {
        "processus-metier/prc-prise-commande": ("PRC-PRISE-COMMANDE", "Prise de commande"),
        "collaboration/col-vente-en-ligne": ("COL-VENTE-EN-LIGNE", "Vente en ligne"),
        "acteur/act-client": ("ACT-CLIENT", "Client"),
        "role/rol-vendeur": ("ROL-VENDEUR", "Vendeur"),
        "objet-metier/obj-commande": ("OBJ-COMMANDE", "Commande"),
        "decision/dec-remise": ("DEC-REMISE", "Remise"),
        "document-metier/obj-client": ("OBJ-CLIENT", "Client final"),
        "principe/pri-regle": ("PRI-REGLE", "Règle tarifaire"),
    }
    edits = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {slug}\nx-archimate: {archimate}\ntype: object\n"
        )
        for slug, archimate in types.items()
    }
    for rel, (key, name) in objects.items():
        kind = rel.split("/")[0]
        edits[f"cartographie/objets/{rel}.yaml"] = f"cle: {key}\ntype: {kind}\nnom: {name}\n"
    edits["cartographie/format.yaml"] = "version: 2\n"
    edits["cartographie/processus/prc-vente-detail.bpmn"] = (
        FIXTURES / "bpmn" / "bpmn-io-rattache.bpmn"
    ).read_text(encoding="utf-8")
    edits["cartographie/decisions/dmn-remise.dmn"] = (
        FIXTURES / "dmn" / "urban-dmn-enregistre.dmn"
    ).read_text(encoding="utf-8")
    forge_edit(made, edits)
    return made


async def test_processus_et_decision_suivent_le_nom_de_leurs_objets(
    app: FastAPI, carto: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 2 : un couloir du processus et une source de connaissance du graphe des
    décisions montrent le nom de leur objet ; les renommer bloque leurs deux clichés, et la
    fusion remplace les images sous les mêmes liens."""
    await set_credential(app, carto)
    process = (await processes._take(carto.client, carto, PROCESS_KEY)).json()
    decision = (await decisions._take(carto.client, carto, DECISION_KEY)).json()
    assert "id" in process and "id" in decision, (process, decision)
    published = await _publish(app, carto, carto.client, "Expose processus et décision")
    assert published.status_code == 200, published.text
    old = [await _served(anonymous, process), await _served(anonymous, decision)]

    await _draft_text(app, carto, ROLE, "cle: ROL-VENDEUR\ntype: role\nnom: Vendeur conseil\n")
    assert await _states(carto.client, carto) == [(process["id"], "stale")]
    await _draft_text(app, carto, PRINCIPLE, "cle: PRI-REGLE\ntype: principe\nnom: Barème\n")
    sync = await _sync(carto.client, carto)
    assert sorted((i["id"], i["state"]) for i in sync["items"]) == sorted(
        [(process["id"], "stale"), (decision["id"], "stale")]
    )
    assert "snapshots_stale" in await _reasons(app, carto, carto.client)

    images: dict[str, bytes] = {}
    for entry in sync["items"]:
        images[entry["id"]] = png(*IMAGE, fill=len(images) + 3)
        done = await _resync(carto.client, carto, entry, images[entry["id"]])
        assert done.status_code == 200, done.text
    assert [await _served(anonymous, process), await _served(anonymous, decision)] == old
    merged = await _publish(app, carto, carto.client, "Renomme deux objets")
    assert merged.status_code == 200, merged.text
    assert await _served(anonymous, process) == images[process["id"]]
    assert await _served(anonymous, decision) == images[decision["id"]]
