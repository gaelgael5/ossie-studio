"""Diagrammes associables (ticket docflow 2e089666, epic « Cartographie — types et
objets ») : `x-details` porte une liste de standards, on en ajoute ou on en retire sur
l'écran d'un type ; retirer un standard qui a des documents rattachés est refusé, avec
la liste de ces documents. Les types écrits avec une valeur seule se lisent comme avant."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.format import FORMAT_PATH, effective_details
from ossie_studio.cartographie.model import (
    check_type,
    dump_type,
    ordered_details,
    parse_type,
)
from ossie_studio.doc_index.extract import index_file
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

LEGACY = "title: Processus métier\nx-archimate: BusinessProcess\ntype: object\n"
SINGLE = "title: Processus métier\nx-archimate: BusinessProcess\nx-details: bpmn\ntype: object\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace dont le type « Processus métier » porte `x-details: bpmn` (valeur seule),
    deux processus métier, un acteur, et un type sans détail sur Processus métier."""
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/processus-metier.schema.yaml": SINGLE,
            "cartographie/types/etape.schema.yaml": (
                "title: Étape\nx-archimate: BusinessProcess\ntype: object\n"
            ),
            "cartographie/types/acteur-metier.schema.yaml": (
                "title: Acteur métier\nx-archimate: BusinessActor\ntype: object\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
            "cartographie/objets/processus-metier/prc-vente.yaml": (
                "cle: PRC-VENTE\ntype: processus-metier\nnom: Vente\n"
            ),
            "cartographie/objets/processus-metier/prc-achat.yaml": (
                "cle: PRC-ACHAT\ntype: processus-metier\nnom: Achat\n"
            ),
        },
    )
    return space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _get(space: ApiSpace, rest: str) -> dict[str, Any]:
    answer = await space.client.get(_url(space, rest))
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _put_details(space: ApiSpace, slug: str, details: Any) -> Any:
    document = dict((await _get(space, f"/types/{slug}"))["document"])
    document["x-details"] = details
    return await space.client.put(_url(space, f"/types/{slug}"), json={"schema": document})


async def _attach_three_processes(space: ApiSpace) -> None:
    for key, detail in (
        ("PRC-VENTE-DETAIL", "PRC-VENTE"),
        ("PRC-VENTE-RETOURS", "PRC-VENTE"),
        ("PRC-ACHAT-DETAIL", "PRC-ACHAT"),
    ):
        created = await space.client.post(
            _url(space, "/processus"), json={"key": key, "name": key.title(), "detail_of": detail}
        )
        assert created.status_code == 201, created.text


# --- Le format ----------------------------------------------------------------------------


def test_liste_et_valeur_seule() -> None:
    """Une liste se lit et s'écrit en liste ; une valeur seule reste écrite telle quelle
    (les espaces existants gardent leurs octets) ; chaque valeur est contrôlée."""
    single = parse_type("p", SINGLE)
    assert single.details == ("bpmn",)
    assert dump_type(single) == SINGLE
    both = parse_type(
        "p", "title: P\nx-archimate: BusinessProcess\nx-details:\n- bpmn\n- dmn\ntype: object\n"
    )
    assert both.details == ("bpmn", "dmn")
    assert check_type(both, catalog()) == []
    assert dump_type(both).splitlines()[:5] == [
        "title: P",
        "x-archimate: BusinessProcess",
        "x-details:",
        "- bpmn",
        "- dmn",
    ]
    inline = parse_type(
        "p", "title: P\nx-archimate: BusinessProcess\nx-details: [dmn]\ntype: object\n"
    )
    assert inline.details == ("dmn",)
    # Chaque valeur : inconnue, ou non permise sur le type ArchiMate (signalé une fois).
    wrong = parse_type(
        "p", "title: P\nx-archimate: BusinessProcess\nx-details: [bpmn, uml]\ntype: object\n"
    )
    assert [(p.code, p.detail) for p in check_type(wrong, catalog())] == [
        ("type_details_unknown", "uml")
    ]
    actor = parse_type(
        "a", "title: A\nx-archimate: BusinessActor\nx-details: [bpmn, dmn]\ntype: object\n"
    )
    assert [p.code for p in check_type(actor, catalog())] == ["type_details_not_allowed"]
    # Les standards effectifs, dans l'ordre de la liste fermée, sans ceux non permis.
    assert effective_details("BusinessProcess", ("dmn", "bpmn"), migrated=True) == (
        "bpmn",
        "dmn",
    )
    assert effective_details("BusinessProcess", ("bpmn", "sequence"), migrated=True) == ("bpmn",)
    assert effective_details("BusinessProcess", (), migrated=False) == ()
    # Ce que choisit l'écran : sans doublon, dans l'ordre ; l'inconnu suit, pour le refus.
    assert ordered_details(["dmn", "bpmn", "dmn"]) == ("bpmn", "dmn")
    assert ordered_details("sequence") == ("sequence",)
    assert ordered_details(["uml", "bpmn"]) == ("bpmn", "uml")
    assert ordered_details([]) == ()


def test_index_garde_la_liste() -> None:
    """L'index des documents garde `x-details` en liste (None : clé absente)."""

    def details(text: str) -> Any:
        [document] = index_file("cartographie/types/p.schema.yaml", text.encode()).documents
        return document.fields["details"]

    assert details(SINGLE) == ["bpmn"]
    assert details(LEGACY) is None
    assert details(
        "title: P\nx-archimate: BusinessProcess\nx-details: [bpmn, dmn]\ntype: object\n"
    ) == ["bpmn", "dmn"]


# --- L'écran d'un type ----------------------------------------------------------------------


async def test_ajouter_dmn_au_processus_metier(space: ApiSpace) -> None:
    """Critère 1 : le type montre ses diagrammes BPMN rattachés ; on ajoute DMN, le type
    accepte les deux, et la fiche de ses objets les deux standards ; une décision DMN se
    rattache désormais à l'un de ses objets."""
    await _attach_three_processes(space)
    detail = await _get(space, "/types/processus-metier")
    assert detail["details"] == ["bpmn"]
    assert [(d["standard"], d["key"], d["detail_of"]) for d in detail["detail_documents"]] == [
        ("bpmn", "PRC-ACHAT-DETAIL", "processus-metier/PRC-ACHAT"),
        ("bpmn", "PRC-VENTE-DETAIL", "processus-metier/PRC-VENTE"),
        ("bpmn", "PRC-VENTE-RETOURS", "processus-metier/PRC-VENTE"),
    ]
    added = await _put_details(space, "processus-metier", ["bpmn", "dmn"])
    assert added.status_code == 200, added.text
    assert added.json()["details"] == ["bpmn", "dmn"]
    assert "x-details:\n- bpmn\n- dmn\n" in added.json()["yaml"]
    assert len(added.json()["detail_documents"]) == 3
    obj = await _get(space, "/objets/processus-metier/PRC-VENTE")
    assert obj["details"] == ["bpmn", "dmn"]
    listed = await _get(space, "/objets")
    assert {o["key"]: o["details"] for o in listed["objects"]}["PRC-VENTE"] == ["bpmn", "dmn"]
    types = {t["slug"]: t["details"] for t in (await _get(space, "/types"))["types"]}
    assert types["processus-metier"] == ["bpmn", "dmn"]
    # Une décision DMN rattachée à un processus métier : acceptée.
    decision = await space.client.post(
        _url(space, "/decisions"),
        json={"key": "DMN-VENTE", "name": "Vente", "detail_of": "processus-metier/PRC-VENTE"},
    )
    assert decision.status_code == 201, decision.text
    assert decision.json()["errors"] == 0
    detail = await _get(space, "/types/processus-metier")
    assert ("dmn", "DMN-VENTE") in {(d["standard"], d["key"]) for d in detail["detail_documents"]}


async def test_retirer_un_standard_avec_documents_rattaches(space: ApiSpace) -> None:
    """Critère 2 : retirer BPMN d'un type qui a des processus rattachés est refusé, les
    processus listés ; rien n'est écrit."""
    await _attach_three_processes(space)
    assert (await _put_details(space, "processus-metier", ["bpmn", "dmn"])).status_code == 200
    refused = await _put_details(space, "processus-metier", ["dmn"])
    assert (refused.status_code, refused.json()["error"]) == (409, "carto_type_details_in_use")
    documents = refused.json()["error_args"]["documents"]
    assert [(d["standard"], d["key"]) for d in documents] == [
        ("bpmn", "PRC-ACHAT-DETAIL"),
        ("bpmn", "PRC-VENTE-DETAIL"),
        ("bpmn", "PRC-VENTE-RETOURS"),
    ]
    assert documents[0]["detail_of"] == "processus-metier/PRC-ACHAT"
    assert (await _get(space, "/types/processus-metier"))["details"] == ["bpmn", "dmn"]
    # Une liste vide retirerait aussi BPMN : refusée de même.
    emptied = await _put_details(space, "processus-metier", [])
    assert emptied.json()["error"] == "carto_type_details_in_use"


async def test_retirer_un_standard_sans_document(space: ApiSpace) -> None:
    """Critère 3 : un standard sans document rattaché se retire ; tous retirés, la clé
    disparaît du fichier et le type n'a plus de détail."""
    added = await _put_details(space, "processus-metier", ["bpmn", "dmn"])
    assert added.status_code == 200, added.text
    removed = await _put_details(space, "processus-metier", ["bpmn"])
    assert removed.status_code == 200, removed.text
    assert removed.json()["details"] == ["bpmn"]
    assert removed.json()["document"]["x-details"] == "bpmn"  # valeur seule, comme avant
    none = await _put_details(space, "processus-metier", [])
    assert none.status_code == 200, none.text
    assert none.json()["details"] == []
    assert "x-details" not in none.json()["document"]
    assert (await _get(space, "/objets/processus-metier/PRC-VENTE"))["details"] == []


async def test_ajouter_un_standard_non_permis(space: ApiSpace) -> None:
    """Critère 4 côté serveur : seuls les standards permis pour le type ArchiMate de base
    s'ajoutent (pas de séquence sur un processus métier, rien sur un acteur)."""
    refused = await _put_details(space, "processus-metier", ["bpmn", "sequence"])
    assert refused.status_code == 400
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "type_details_not_allowed"
    }
    actor = await _put_details(space, "acteur-metier", ["bpmn"])
    assert actor.status_code == 400
    assert (await _get(space, "/types/acteur-metier"))["details"] == []


async def test_espace_existant_valeur_seule(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 6 : un espace d'avant (type sans `x-details`, puis `x-details: bpmn`) s'ouvre
    et se rattache comme avant ; la migration écrit toujours la valeur seule."""
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/processus-metier.schema.yaml": LEGACY,
            "cartographie/objets/processus-metier/prc-vente.yaml": (
                "cle: PRC-VENTE\ntype: processus-metier\nnom: Vente\n"
            ),
        },
    )
    assert (await _get(space, "/types/processus-metier"))["details"] == ["bpmn"]
    created = await space.client.post(
        _url(space, "/processus"),
        json={"key": "PRC-VENTE-DETAIL", "name": "Vente", "detail_of": "PRC-VENTE"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["errors"] == 0
    detail = await _get(space, "/types/processus-metier")
    assert detail["document"]["x-details"] == "bpmn"
    assert detail["yaml"] == SINGLE
    assert [d["key"] for d in detail["detail_documents"]] == ["PRC-VENTE-DETAIL"]
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert FORMAT_PATH in {o["path"] for o in draft["objects"]}
