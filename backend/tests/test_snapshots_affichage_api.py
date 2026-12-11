"""Tout ce qui change l'image d'un cliché redemande le recalcul, par l'API (ticket 88dbc03a,
principe posé par Gael le 10 décembre 2026 : une image exposée ne doit jamais devenir fausse
en silence).

Une publication qui ne touche que le fichier de règles d'un modèle, les étiquettes d'un type
de relation ou la personnalisation DMN rend « à resynchroniser » les clichés dont l'image
change, et eux seuls ; le sens d'un accès dessiné aussi. Espace, objets et documents
abstraits et inventés."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from tests import test_snapshots_decisions_api as decisions
from tests.space_fixture import ApiSpace, set_credential
from tests.test_cartographie_models import space  # noqa: F401 (fixture)
from tests.test_snapshots_api import anonymous  # noqa: F401 (fixture)
from tests.test_snapshots_names_api import (
    DECISION_KEY,
    PRINCIPLE,
    _states,
    carto,  # noqa: F401 (fixture)
)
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

RULES = "cartographie/regles/standard.rules.yaml"
OTHER_RULES = "cartographie/regles/metier.rules.yaml"
ACCESS = "cartographie/objets/acces/rel-ecrit-commande.yaml"
ACCESS_TEXT = (
    "cle: REL-ECRIT-COMMANDE\ntype: acces\nsource: APP-BOUTIQUE\n"
    "cible: OBJ-COMMANDE\nnom: Écrit la commande\nproprietes:\n  acces: {sens}\n"
)


def _stale(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return sorted((i["id"], i["state"]) for i in items)


async def _resync_all(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient, taken: list[dict[str, Any]]
) -> None:
    """Recalcule chaque image à resynchroniser, publie, et vérifie que la fusion remplace
    les images sous les mêmes liens."""
    sync = await _sync(space.client, space)
    images = {"png": png(*IMAGE, fill=6), "svg": svg('<rect width="6"/>', *IMAGE)}
    for entry in sync["items"]:
        done = await _resync(space.client, space, entry, images[entry["format"]])
        assert done.status_code == 200, done.text
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    published = await _publish(app, space, space.client, "Recalcule les images")
    assert published.status_code == 200, published.text
    for item in taken:
        assert await _served(anonymous, item) == images[item["format"]]
    assert (await _sync(space.client, space))["items"] == []


async def test_regles_publiees_seules_bloquent_les_modeles_qui_les_lisent(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 1 et 7 : le fichier de règles qu'un autre modèle citerait, ou un champ de la
    règle que l'image ne dessine pas, ne bloque rien ; la règle qui change ce qu'écrit un
    nœud affiché rend les deux clichés du modèle « à resynchroniser »."""
    taken = await _exposed(app, space)
    old = [await _served(anonymous, item) for item in taken]
    await _draft_text(app, space, OTHER_RULES, "lang: fr\nelements:\n- type: application\n"
                      "  name: $.cle\n")  # fmt: skip
    await _draft_text(app, space, RULES, "lang: fr\nelements:\n- type: application\n"
                      "  name: $.nom\n  documentation: $.cle\n")  # fmt: skip
    assert (await _sync(space.client, space))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, space, space.client)

    await _draft_text(app, space, RULES, "lang: fr\nelements:\n- type: application\n"
                      "  name: $.cle\n")  # fmt: skip
    sync = await _sync(space.client, space)
    assert _stale(sync["items"]) == sorted((t["id"], "stale") for t in taken)
    refused = await _publish(app, space, space.client, "Affiche les clés")
    assert refused.status_code == 409
    assert "snapshots_stale" in refused.json()["error_args"]["reasons"]
    assert [await _served(anonymous, item) for item in taken] == old
    await _resync_all(app, space, anonymous, taken)


async def test_etiquettes_d_un_type_de_relation_publiees_seules(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 2 : les étiquettes du type d'une relation affichée, posées à l'écran du type
    (fichier d'extension seul), rendent les clichés « à resynchroniser » ; changer
    seulement leur couleur aussi."""
    taken = await _exposed(app, space)
    url = f"{space.base}/cartographie/types/acces/etiquettes"
    saved = await space.client.put(url, json={"labels": [{"valeur": "$.cle"}]})
    assert saved.status_code == 200, saved.text
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)
    await _resync_all(app, space, anonymous, taken)

    saved = await space.client.put(
        url, json={"labels": [{"valeur": "$.cle", "couleur": "#AA0000"}]}
    )
    assert saved.status_code == 200, saved.text
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)


async def test_sens_d_un_acces_dessine_bloque_la_documentation_non(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 3 : changer le sens de l'accès affiché change les flèches du trait ; sa
    documentation, que l'image ne montre pas, ne bloque rien."""
    taken = await _exposed(app, space)
    await _draft_text(
        app, space, ACCESS, ACCESS_TEXT.format(sens="Write") + "documentation: Une note.\n"
    )
    assert (await _sync(space.client, space))["items"] == []
    await _draft_text(app, space, ACCESS, ACCESS_TEXT.format(sens="Read"))
    assert await _states(space.client, space) == sorted((t["id"], "stale") for t in taken)
    await _resync_all(app, space, anonymous, taken)


async def test_motif_dmn_bloque_la_couleur_non(
    app: FastAPI, carto: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 4 et 5 : la couleur réglée pour un type DMN ne bloque aucun cliché (elle est
    écrite dans le fichier de la décision à la pose) ; son motif de trait rend « à
    resynchroniser » la décision qui montre un nœud de ce type, et le contenu que l'écran
    redessine porte le nouveau motif. Critère 6 : renommer l'objet bloque toujours."""
    await set_credential(app, carto)
    decision = (await decisions._take(carto.client, carto, DECISION_KEY)).json()
    assert "id" in decision, decision
    published = await _publish(app, carto, carto.client, "Expose la décision")
    assert published.status_code == 200, published.text
    old = await _served(anonymous, decision)
    url = f"{carto.base}/cartographie/personnalisation/dmn"

    colors = {"styles": {"Principle": {"fond": "#FFF4CC", "trait": "#C9A400"}}}
    assert (await carto.client.put(url, json=colors)).status_code == 200
    assert (await _sync(carto.client, carto))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, carto, carto.client)

    dashed = {"styles": {"Principle": {"fond": "#FFF4CC", "motif": "dashed"}}}
    saved = await carto.client.put(url, json=dashed)
    assert saved.status_code == 200, saved.text
    sync = await _sync(carto.client, carto)
    assert _stale(sync["items"]) == [(decision["id"], "stale")]
    content = await carto.client.get(f"{carto.base}/cartographie/decisions/{DECISION_KEY}/contenu")
    assert content.status_code == 200, content.text
    assert content.json()["styles"]["principe"]["motif"] == "dashed"
    refused = await _publish(app, carto, carto.client, "Tirets")
    assert refused.status_code == 409
    assert await _served(anonymous, decision) == old

    image = png(*IMAGE, fill=4)
    done = await _resync(carto.client, carto, sync["items"][0], image)
    assert done.status_code == 200, done.text
    merged = await _publish(app, carto, carto.client, "Tirets")
    assert merged.status_code == 200, merged.text
    assert await _served(anonymous, decision) == image

    await _draft_text(app, carto, PRINCIPLE, "cle: PRI-REGLE\ntype: principe\nnom: Barème\n")
    assert await _states(carto.client, carto) == [(decision["id"], "stale")]
