"""Écran « Séquences » côté serveur (feature docflow 63b54833, epic « Cartographie —
diagrammes de séquence ») : vérifier et importer un fichier Mermaid (gardé tel quel),
créer, rattacher, lire le contenu pour l'éditeur, enregistrer, supprimer ; la fiche d'un
objet connaît ses séquences ; droits. Import d'un diagramme de séquence collecté dans raw
(ticket 4ddec033) : une copie, son origine notée dans l'annexe."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.sequence import annex_path, sequence_path
from tests.conftest import create_plain_user, login
from tests.raw_helpers import forge_collect, store_raw
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space
from tests.test_raw_explorer import _manifest

PASSWORD = "motdepasse-solide"
MERMAID = """sequenceDiagram
  participant C as Client
  participant A as API
  %% @m-7f3a
  C->>A: Créer la commande
"""


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/interaction.schema.yaml": (
                "title: Interaction applicative\nx-archimate: ApplicationInteraction\n"
                "x-details: sequence\ntype: object\n"
            ),
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
            "cartographie/objets/interaction/int-commande.yaml": (
                "cle: INT-COMMANDE\ntype: interaction\nnom: Commande\n"
            ),
            "cartographie/objets/application/app-boutique.yaml": (
                "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
            ),
            "cartographie/objets/application/app-erp.yaml": (
                "cle: APP-ERP\ntype: application\nnom: ERP\n"
            ),
            "cartographie/objets/flux/flx-commande.yaml": (
                "cle: FLX-COMMANDE\ntype: flux\nsource: application/APP-BOUTIQUE\n"
                "cible: application/APP-ERP\nnom: Commande\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
        },
    )
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/sequences{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def test_verifier_puis_importer_un_fichier_mermaid(space: ApiSpace) -> None:
    """Le Mermaid est rangé tel quel sous sequences/<clé>.mmd, le nom et le rattachement
    dans l'annexe ; les deux fichiers sont dans le brouillon."""
    checked = await space.client.post(
        _url(space, "/verifier"), json={"content": MERMAID, "filename": "commande.mmd"}
    )
    assert checked.status_code == 200, checked.text
    assert checked.json() == {
        "valid": True,
        "error": None,
        "name": "commande",
        "suggested_key": "SEQ-COMMANDE",
    }
    refused = await space.client.post(
        _url(space, "/verifier"), json={"content": "flowchart LR\n", "filename": "x.mmd"}
    )
    assert refused.json()["valid"] is False
    assert refused.json()["error"]["code"] == "sequence_not_mermaid"

    imported = await space.client.post(
        _url(space, "/importer"),
        json={
            "key": "SEQ-COMMANDE",
            "name": "Passage de commande",
            "content": MERMAID,
            "detail_of": "INT-COMMANDE",
        },
    )
    assert imported.status_code == 201, imported.text
    item: dict[str, Any] = imported.json()
    assert (item["key"], item["name"], item["state"]) == (
        "SEQ-COMMANDE",
        "Passage de commande",
        "created",
    )
    assert item["detail_of"] == {
        "key": "INT-COMMANDE",
        "ref": "interaction/INT-COMMANDE",
        "name": "Commande",
        "exists": True,
    }
    assert {sequence_path("SEQ-COMMANDE"), annex_path("SEQ-COMMANDE")} <= await _draft_paths(space)
    detail = (await space.client.get(_url(space, "/SEQ-COMMANDE"))).json()
    assert detail["content"] == MERMAID
    assert "detaille: interaction/INT-COMMANDE" in detail["annex"]
    assert detail["problems"] == []
    listed = (await space.client.get(_url(space))).json()["sequences"]
    assert [s["key"] for s in listed] == ["SEQ-COMMANDE"]
    # La fiche de l'interaction connaît la séquence qui la détaille.
    card = await space.client.get(f"{space.base}/cartographie/objets/interaction/INT-COMMANDE")
    assert card.json()["sequences"] == ["SEQ-COMMANDE"]


async def test_creer_rattacher_detacher(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"key": "SEQ-NEUVE", "name": "Neuve", "detail_of": None}
    )
    assert created.status_code == 201, created.text
    assert created.json()["detail_of"] is None
    missing = await space.client.post(_url(space), json={"key": "SEQ-X", "name": " "})
    assert (missing.status_code, missing.json()["error"]) == (400, "carto_sequence_name_missing")
    attached = await space.client.post(
        _url(space, "/SEQ-NEUVE/rattacher"), json={"detail_of": "interaction/INT-COMMANDE"}
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["detail_of"]["ref"] == "interaction/INT-COMMANDE"
    wrong = await space.client.post(
        _url(space, "/SEQ-NEUVE/rattacher"), json={"detail_of": "application/APP-ERP"}
    )
    assert (wrong.status_code, wrong.json()["error"]) == (400, "carto_sequence_invalid")
    assert [p["code"] for p in wrong.json()["error_args"]["problems"]] == [
        "sequence_detail_not_sequence"
    ]
    detached = await space.client.post(_url(space, "/SEQ-NEUVE/rattacher"), json={})
    assert detached.json()["detail_of"] is None
    exists = await space.client.post(_url(space), json={"key": "SEQ-NEUVE", "name": "Encore"})
    assert (exists.status_code, exists.json()["error"]) == (409, "carto_sequence_exists")


async def test_importer_une_sequence_vers_un_objet_verrouille(space: ApiSpace) -> None:
    """Bug 8e3d90ce (critère 4) : l'import rattache comme « Créer » ; vers un objet
    verrouillé, refusé, rien n'est écrit."""
    lock = f"{space.base}/cartographie/objets/interaction/INT-COMMANDE/verrou"
    assert (await space.client.put(lock, json={"locked": True})).status_code == 200
    before = await _draft_paths(space)
    chosen = {"key": "SEQ-I", "name": "I", "content": MERMAID, "detail_of": "INT-COMMANDE"}
    refused = await space.client.post(_url(space, "/importer"), json=chosen)
    assert (refused.status_code, refused.json()["error"]) == (403, "carto_object_locked")
    assert refused.json()["error_args"]["key"] == "interaction/INT-COMMANDE"
    assert await _draft_paths(space) == before
    # Sans objet détaillé, l'import passe comme avant ; verrou levé, le rattaché aussi.
    free = await space.client.post(
        _url(space, "/importer"), json={"key": "SEQ-I", "name": "I", "content": MERMAID}
    )
    assert free.status_code == 201, free.text
    assert (await space.client.put(lock, json={"locked": False})).status_code == 200
    attached = await space.client.post(_url(space, "/importer"), json={**chosen, "key": "SEQ-J"})
    assert attached.status_code == 201, attached.text
    assert attached.json()["detail_of"]["ref"] == "interaction/INT-COMMANDE"


async def test_enregistrer_ou_supprimer_une_sequence_d_un_objet_verrouille(
    space: ApiSpace,
) -> None:
    """Décision de Gael (ticket 8e3d90ce) : l'enregistrement de l'éditeur qui change le
    rattachement (clé `detaille` de l'annexe, que l'écran n'envoie pas) vers ou depuis un
    objet verrouillé est refusé ; éditer le Mermaid et l'annexe reste libre, rattachement
    repris ; la suppression d'une séquence rattachée à un objet verrouillé est refusée."""
    lock = f"{space.base}/cartographie/objets/interaction/INT-COMMANDE/verrou"
    for key, detail in (("SEQ-A", "INT-COMMANDE"), ("SEQ-B", None)):
        body = {"key": key, "name": key, "content": MERMAID, "detail_of": detail}
        assert (await space.client.post(_url(space, "/importer"), json=body)).status_code == 201
    assert (await space.client.put(lock, json={"locked": True})).status_code == 200

    def refused(answer: Any) -> None:
        assert (answer.status_code, answer.json()["error"]) == (403, "carto_object_locked")
        assert answer.json()["error_args"]["key"] == "interaction/INT-COMMANDE"

    edited = MERMAID + "  A-->>C: 201 Created\n"
    kept = await space.client.put(
        _url(space, "/SEQ-A"), json={"mermaid": edited, "extend": {"version": 1, "nom": "A2"}}
    )
    assert kept.status_code == 200, kept.text
    detached = {"mermaid": edited, "extend": {"version": 1, "detaille": None}}
    refused(await space.client.put(_url(space, "/SEQ-A"), json=detached))
    carried = {"mermaid": edited, "extend": {"version": 1, "detaille": "interaction/INT-COMMANDE"}}
    refused(await space.client.put(_url(space, "/SEQ-B"), json=carried))
    assert (await space.client.get(_url(space, "/SEQ-B"))).json()["detail_of"] is None
    free = await space.client.put(_url(space, "/SEQ-B"), json={"mermaid": edited})
    assert free.status_code == 200, free.text
    refused(await space.client.delete(_url(space, "/SEQ-A")))
    assert (await space.client.get(_url(space, "/SEQ-A"))).status_code == 200
    assert (await space.client.delete(_url(space, "/SEQ-B"))).status_code == 200
    assert (await space.client.put(lock, json={"locked": False})).status_code == 200
    assert (await space.client.delete(_url(space, "/SEQ-A"))).status_code == 200


async def test_contenu_pour_l_editeur_puis_enregistrer(space: ApiSpace) -> None:
    """Ce que reçoit le composant (`setSource({ mermaid, extend })`), et l'enregistrement
    de ce qu'il rend : le nom et le rattachement absents de l'annexe rendue sont repris."""
    await space.client.post(
        _url(space, "/importer"),
        json={"key": "SEQ-C", "name": "C", "content": MERMAID, "detail_of": "INT-COMMANDE"},
    )
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["mermaid"] == MERMAID
    assert content["extend"] == {"version": 1, "nom": "C", "detaille": "interaction/INT-COMMANDE"}
    assert [r["ref"] for r in content["references"]] == ["interaction/INT-COMMANDE"]
    edited = MERMAID + "  A-->>C: 201 Created\n"
    extend = {
        "version": 1,
        "items": {
            "C": {"objet": "application/APP-BOUTIQUE"},
            "A": {"objet": "application/APP-ERP", "description": "L'**ERP**."},
            "m-7f3a": {"flux": "flux/FLX-COMMANDE"},
        },
    }
    saved = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": edited, "extend": extend}
    )
    assert saved.status_code == 200, saved.text
    assert (saved.json()["participants_linked"], saved.json()["messages_linked"]) == (2, 1)
    assert saved.json()["name"] == "C"
    after = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert after["mermaid"] == edited
    assert after["extend"]["detaille"] == "interaction/INT-COMMANDE"
    assert after["extend"]["items"]["A"]["description"] == "L'**ERP**."
    bad = await space.client.put(
        _url(space, "/SEQ-C"),
        json={"mermaid": edited, "extend": {"items": {"m-7f3a": {"flux": "flux/FLX-ABSENT"}}}},
    )
    assert (bad.status_code, bad.json()["error"]) == (400, "carto_sequence_invalid")
    not_mermaid = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": "flowchart LR\n", "extend": None}
    )
    assert not_mermaid.json()["error"] == "carto_sequence_not_mermaid"


async def test_supprimer(space: ApiSpace) -> None:
    await space.client.post(_url(space), json={"key": "SEQ-A", "name": "A"})
    deleted = await space.client.delete(_url(space, "/SEQ-A"))
    assert deleted.status_code == 200, deleted.text
    assert (await space.client.get(_url(space, "/SEQ-A"))).status_code == 404
    assert (await space.client.get(_url(space))).json()["sequences"] == []
    assert forge_read(space, "cartographie/objets/interaction/int-commande.yaml") is not None


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Sans `cartographie:write`, la liste et la fiche se lisent ; ni création, ni import,
    ni rattachement, ni enregistrement, ni suppression."""
    forge_edit(space, {sequence_path("SEQ-A"): MERMAID})
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        assert (await ana.get(_url(space))).status_code == 200
        assert (await ana.get(_url(space, "/SEQ-A"))).status_code == 200
        assert (await ana.get(_url(space, "/SEQ-A/contenu"))).status_code == 200
        assert (await ana.post(_url(space), json={"key": "SEQ-B", "name": "B"})).status_code == 403
        importing = await ana.post(_url(space, "/importer"), json={"key": "SEQ-B", "content": ""})
        assert importing.status_code == 403
        assert (await ana.post(_url(space, "/SEQ-A/rattacher"), json={})).status_code == 403
        saving = await ana.put(_url(space, "/SEQ-A"), json={"mermaid": MERMAID})
        assert saving.status_code == 403
        assert (await ana.delete(_url(space, "/SEQ-A"))).status_code == 403


async def test_boite_a_outils_apercu_et_composant_servi(space: ApiSpace) -> None:
    """La boîte à outils montre tous les objets (types non restreints) et les relations
    Flux ; la liste donne l'aperçu lu par le parseur du composant ; le composant
    urban-sequence est servi par l'application, sans cache."""
    await space.client.post(
        _url(space, "/importer"), json={"key": "SEQ-C", "name": "C", "content": MERMAID}
    )
    tools = (await space.client.get(_url(space, "/SEQ-C/outils"))).json()
    # Par nom : Boutique, Commande, ERP.
    assert [o["ref"] for o in tools["objets"]] == [
        "application/APP-BOUTIQUE",
        "interaction/INT-COMMANDE",
        "application/APP-ERP",
    ]
    assert tools["objets"][0]["icon"].startswith("<svg")
    assert tools["objets"][0]["type_label"] == "Application"
    assert tools["flux"] == [
        {
            "ref": "flux/FLX-COMMANDE",
            "key": "FLX-COMMANDE",
            "type": "flux",
            "name": "Commande",
            "source": "application/APP-BOUTIQUE",
            "target": "application/APP-ERP",
            "source_name": "Boutique",
            "target_name": "ERP",
        }
    ]
    [item] = (await space.client.get(_url(space))).json()["sequences"]
    assert (item["participants_count"], item["messages_count"]) == (2, 1)
    assert item["preview"]["participants"][0] == {
        "id": "C",
        "label": "Client",
        "type": "participant",
    }
    assert item["preview"]["messages"] == [{"from": "C", "to": "A", "arrow": "solid-arrow"}]
    unreadable = await space.client.post(
        _url(space, "/verifier"),
        json={"content": "sequenceDiagram\n  end\n", "filename": "x.mmd"},
    )
    assert unreadable.json()["error"]["code"] == "sequence_unreadable"
    module = await space.client.get("/api/sequence/urban-sequence.js")
    assert module.status_code == 200
    assert module.headers["cache-control"] == "no-cache"
    assert (await space.client.get("/api/sequence/urban-sequence.css")).status_code == 200


# --- Import depuis raw (ticket 4ddec033) ----------------------------------------------

RAW = "sources/app/raw/diagrams"
RAW_SEQUENCE = """sequenceDiagram
  participant C as Client
  participant API as API Commandes
  C->>API: POST /commandes
  API-->>C: 201
"""
RAW_FLOWCHART = "flowchart TD\n  A[Début] --> B[Fin]\n"
RAW_CLASSES = "@startuml\nclass Commande\nclass Ligne\nCommande *-- Ligne\n@enduml\n"
RAW_PLANTUML = "@startuml\nactor Client\nClient -> Boutique : commande\n@enduml\n"


async def test_importer_depuis_raw_une_copie_avec_son_origine(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critères : les diagrammes de séquence collectés sont listés (Mermaid et PlantUML),
    ni un flowchart ni un diagramme de classes ; l'import d'un `.mmd` crée une séquence
    identique dont l'origine (source, chemin de la copie) est dans l'annexe et dans la
    fiche ; le diagramme change ensuite (recollecte, raw en base) : la séquence ne
    change pas ; l'enregistrement de l'éditeur garde l'origine."""
    await forge_collect(
        app,
        space,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            f"{RAW}/docs/commande.mmd/1.mmd": RAW_SEQUENCE,
            f"{RAW}/docs/flux.mmd/1.mmd": RAW_FLOWCHART,
            f"{RAW}/docs/modele.puml/1.puml": RAW_CLASSES,
            f"{RAW}/docs/boutique.puml/1.puml": RAW_PLANTUML,
        },
    )
    raw = f"{space.base}/raw-explorer"
    listed = await space.client.get(f"{raw}/diagrams", params={"kind": "sequence"})
    assert listed.status_code == 200, listed.text
    assert {(d["source"], d["path"], d["format"]) for d in listed.json()["diagrams"]} == {
        ("app", "docs/boutique.puml/1.puml", "plantuml"),
        ("app", "docs/commande.mmd/1.mmd", "mermaid"),
    }
    chosen = await space.client.get(
        f"{raw}/app/diagram", params={"path": "docs/commande.mmd/1.mmd"}
    )
    text = chosen.json()["text"]
    assert text == RAW_SEQUENCE

    checked = await space.client.post(
        _url(space, "/verifier"),
        json={"content": text, "filename": "docs/commande.mmd/1.mmd", "name": "Commande"},
    )
    assert checked.json() == {
        "valid": True,
        "error": None,
        "name": "Commande",
        "suggested_key": "SEQ-COMMANDE",
    }
    origin = {"source": "app", "path": "docs/commande.mmd/1.mmd"}
    imported = await space.client.post(
        _url(space, "/importer"),
        json={"key": "SEQ-COMMANDE", "name": "Commande", "content": text, "origin": origin},
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["origin"] == origin
    detail = (await space.client.get(_url(space, "/SEQ-COMMANDE"))).json()
    assert detail["content"] == RAW_SEQUENCE
    assert detail["origin"] == origin
    assert "origine:\n  source: app\n  chemin: docs/commande.mmd/1.mmd\n" in detail["annex"]
    assert detail["problems"] == []
    [item] = (await space.client.get(_url(space))).json()["sequences"]
    assert item["origin"] == origin

    # Le diagramme change à une recollecte : la séquence importée, une copie, ne bouge pas.
    await store_raw(
        app, space.space_id, {f"{RAW}/docs/commande.mmd/1.mmd": RAW_SEQUENCE + "  C->>API: GET\n"}
    )
    changed = await space.client.get(
        f"{raw}/app/diagram", params={"path": "docs/commande.mmd/1.mmd"}
    )
    assert changed.json()["text"].endswith("C->>API: GET\n")
    after = (await space.client.get(_url(space, "/SEQ-COMMANDE"))).json()
    assert after["content"] == RAW_SEQUENCE

    # L'éditeur n'envoie pas l'origine (clé d'Ossie) : le serveur la garde.
    saved = await space.client.put(
        _url(space, "/SEQ-COMMANDE"),
        json={"mermaid": RAW_SEQUENCE + "  API-->>C: fin\n", "extend": {"version": 1}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["origin"] == origin
    content = (await space.client.get(_url(space, "/SEQ-COMMANDE/contenu"))).json()
    assert content["extend"]["origine"] == {"source": "app", "chemin": "docs/commande.mmd/1.mmd"}


async def test_importer_depuis_raw_origine_refusee(space: ApiSpace) -> None:
    """Une origine qui n'est pas le chemin d'une copie de diagramme est refusée ; rien
    n'est écrit. Un fichier importé sans origine n'en a pas."""
    for bad in (
        {"source": "app", "path": "../../cartographie/x/1.mmd"},
        {"source": "app", "path": "docs/commande.mmd"},
        {"source": "Pas un slug", "path": "docs/commande.mmd/1.mmd"},
    ):
        refused = await space.client.post(
            _url(space, "/importer"),
            json={"key": "SEQ-X", "name": "X", "content": MERMAID, "origin": bad},
        )
        assert (refused.status_code, refused.json()["error"]) == (
            400,
            "carto_sequence_origin_invalid",
        ), bad
    assert (await space.client.get(_url(space))).json()["sequences"] == []
    plain = await space.client.post(
        _url(space, "/importer"), json={"key": "SEQ-X", "name": "X", "content": MERMAID}
    )
    assert plain.json()["origin"] is None
    assert "origine" not in (await space.client.get(_url(space, "/SEQ-X"))).json()["annex"]


# --- Objets liés au diagramme entier (ticket d5c307a2, urban-sequence 1.0.0) ----------


def _object_url(space: ApiSpace, ref: str = "") -> str:
    return f"{space.base}/cartographie/objets{'/' + ref if ref else ''}"


async def test_objets_lies_au_diagramme(space: ApiSpace) -> None:
    """Critères 1 à 4, 6 et 7 : les objets liés partent avec l'annexe (`diagram.references`,
    `{ cle, type, nom }`), sont relus avec leur nom à jour, comptés dans la liste et connus
    de la fiche de chaque objet cité ; un objet supprimé est signalé, l'enregistrement
    reste possible ; retirer le dernier retire l'entrée `diagram`."""
    await space.client.post(
        _url(space, "/importer"),
        json={"key": "SEQ-C", "name": "C", "content": MERMAID, "detail_of": "INT-COMMANDE"},
    )
    created = await space.client.post(
        _object_url(space), json={"key": "APP-CRM", "type": "application", "name": "CRM"}
    )
    assert created.status_code == 201, created.text
    references = [
        {"cle": "APP-CRM", "type": "application", "nom": "CRM"},
        # L'objet détaillé peut aussi figurer parmi les objets liés.
        {"cle": "INT-COMMANDE", "type": "interaction", "nom": "Commande"},
    ]
    linked = {"version": 1, "diagram": {"references": references}}
    saved = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": linked}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["references_count"] == 2
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    # Le nom et le rattachement ne bougent pas.
    assert content["extend"] == {**linked, "nom": "C", "detaille": "interaction/INT-COMMANDE"}
    listed = (await space.client.get(_url(space))).json()["sequences"]
    assert [s["references_count"] for s in listed] == [2]
    # Une séquence qui détaille l'interaction sans la citer.
    await space.client.post(
        _url(space), json={"key": "SEQ-D", "name": "D", "detail_of": "INT-COMMANDE"}
    )
    card = (await space.client.get(_object_url(space, "interaction/INT-COMMANDE"))).json()
    assert card["sequences"] == ["SEQ-C", "SEQ-D"]
    assert card["sequences_citing"] == [{"key": "SEQ-C", "name": "C"}]
    crm = (await space.client.get(_object_url(space, "application/APP-CRM"))).json()
    assert crm["sequences_citing"] == [{"key": "SEQ-C", "name": "C"}]
    erp = (await space.client.get(_object_url(space, "application/APP-ERP"))).json()
    assert erp["sequences_citing"] == []

    # Renommer l'objet dans la cartographie : l'ouverture rend le nouveau nom.
    renamed = await space.client.put(
        _object_url(space, "application/APP-CRM"), json={"name": "CRM client"}
    )
    assert renamed.status_code == 200, renamed.text
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["diagram_references"] == [
        {
            "cle": "APP-CRM",
            "type": "application",
            "nom": "CRM client",
            "ref": "application/APP-CRM",
        },
        {
            "cle": "INT-COMMANDE",
            "type": "interaction",
            "nom": "Commande",
            "ref": "interaction/INT-COMMANDE",
        },
    ]

    # Supprimer l'objet cité reste permis : signalé à la lecture, l'enregistrement passe.
    deleted = await space.client.delete(_object_url(space, "application/APP-CRM"))
    assert deleted.status_code in (200, 204), deleted.text
    detail = (await space.client.get(_url(space, "/SEQ-C"))).json()
    assert [(p["code"], p["detail"]) for p in detail["problems"]] == [
        ("sequence_reference_unknown", "application/APP-CRM")
    ]
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["diagram_references"][0]["ref"] is None
    again = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": linked}
    )
    assert again.status_code == 200, again.text

    # Le dernier objet retiré : plus d'entrée `diagram` dans l'annexe écrite.
    emptied = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": {"version": 1}}
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["references_count"] == 0
    annex = (await space.client.get(_url(space, "/SEQ-C"))).json()["annex"]
    assert "diagram" not in annex
    assert "detaille: interaction/INT-COMMANDE" in annex


async def test_reference_incomplete_ecrite_a_la_main(space: ApiSpace) -> None:
    """Critère 9 : une annexe écrite à la main avec une référence sans `type` ou sans `cle`
    est signalée à la lecture ; l'ouverture rend l'annexe telle quelle."""
    forge_edit(
        space,
        {
            sequence_path("SEQ-MAIN"): MERMAID,
            annex_path("SEQ-MAIN"): (
                "version: 1\nnom: À la main\ndiagram:\n  references:\n"
                "    - {cle: APP-ERP}\n    - {type: application, nom: ERP}\n"
            ),
        },
    )
    detail = await space.client.get(_url(space, "/SEQ-MAIN"))
    assert detail.status_code == 200, detail.text
    assert [(p["code"], p["detail"]) for p in detail.json()["problems"]] == [
        ("sequence_reference_invalid", "1"),
        ("sequence_reference_invalid", "2"),
    ]
    content = await space.client.get(_url(space, "/SEQ-MAIN/contenu"))
    assert content.status_code == 200, content.text
    assert content.json()["extend"]["diagram"]["references"] == [
        {"cle": "APP-ERP"},
        {"type": "application", "nom": "ERP"},
    ]
    assert content.json()["diagram_references"] == []
    [item] = (await space.client.get(_url(space))).json()["sequences"]
    assert (item["references_count"], item["errors"]) == (0, 2)


# --- Lien d'un participant ou d'un message : `reference` (ticket 481c0dc1) ---------------

BOUTIQUE = {"cle": "APP-BOUTIQUE", "type": "application", "nom": "Boutique"}
FLOW = {"cle": "FLX-COMMANDE", "type": "flux", "nom": "Commande"}


async def test_liens_des_items_par_la_reference(space: ApiSpace) -> None:
    """Critères 2, 3, 6, 7 et 8 : la grille pose `reference` sur l'entrée d'annexe, écrite
    telle quelle (sans `objet` ni `flux`) ; relue avec le nom à jour ; comptée et connue de
    la fiche de l'objet ; un message lié à autre chose qu'une relation Flux est refusé ; un
    objet supprimé est signalé, l'enregistrement reste possible."""
    await space.client.post(
        _url(space, "/importer"),
        json={"key": "SEQ-C", "name": "C", "content": MERMAID, "detail_of": "INT-COMMANDE"},
    )
    created = await space.client.post(
        _object_url(space), json={"key": "APP-CRM", "type": "application", "name": "CRM"}
    )
    assert created.status_code == 201, created.text
    crm = {"cle": "APP-CRM", "type": "application", "nom": "CRM"}
    linked = {
        "version": 1,
        "items": {
            "C": {"reference": BOUTIQUE},
            "A": {"reference": crm, "description": "Le CRM."},
            "m-7f3a": {"reference": FLOW},
        },
    }
    saved = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": linked}
    )
    assert saved.status_code == 200, saved.text
    assert (saved.json()["participants_linked"], saved.json()["messages_linked"]) == (2, 1)
    annex = (await space.client.get(_url(space, "/SEQ-C"))).json()["annex"]
    assert "reference:" in annex and "objet:" not in annex and "flux:" not in annex
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["extend"]["items"]["m-7f3a"] == {"reference": FLOW}
    assert content["item_references"] == [
        {**BOUTIQUE, "item": "C", "ref": "application/APP-BOUTIQUE"},
        {**crm, "item": "A", "ref": "application/APP-CRM"},
        {**FLOW, "item": "m-7f3a", "ref": "flux/FLX-COMMANDE"},
    ]
    card = (await space.client.get(_object_url(space, "flux/FLX-COMMANDE"))).json()
    assert card["sequences_citing"] == [{"key": "SEQ-C", "name": "C"}]

    # Critère 7 : un message lié à un objet qui n'est pas une relation Flux.
    wrong = {"version": 1, "items": {"m-7f3a": {"reference": BOUTIQUE}}}
    refused = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": MERMAID, "extend": wrong}
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_sequence_invalid")
    assert [p["code"] for p in refused.json()["error_args"]["problems"]] == [
        "sequence_flow_not_flow"
    ]

    # Critère 8 : renommer l'objet ; la réouverture rend le nouveau nom.
    renamed = await space.client.put(
        _object_url(space, "application/APP-CRM"), json={"name": "CRM client"}
    )
    assert renamed.status_code == 200, renamed.text
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["item_references"][1] == {
        **crm,
        "nom": "CRM client",
        "item": "A",
        "ref": "application/APP-CRM",
    }

    # Critère 6 : l'objet supprimé ; la séquence s'ouvre, le lien est signalé, elle s'enregistre.
    deleted = await space.client.delete(_object_url(space, "application/APP-CRM"))
    assert deleted.status_code in (200, 204), deleted.text
    detail = (await space.client.get(_url(space, "/SEQ-C"))).json()
    assert [(p["code"], p["detail"], p["field"]) for p in detail["problems"]] == [
        ("sequence_object_unknown", "application/APP-CRM", "A")
    ]
    content = (await space.client.get(_url(space, "/SEQ-C/contenu"))).json()
    assert content["item_references"][1]["ref"] is None
    edited = MERMAID + "  A-->>C: 201 Created\n"
    again = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": edited, "extend": content["extend"]}
    )
    assert again.status_code == 200, again.text

    # Critère 3 : retirer le lien efface `reference`.
    unlinked = {"version": 1, "items": {"C": {}, "A": {"description": "Le CRM."}, "m-7f3a": {}}}
    cleared = await space.client.put(
        _url(space, "/SEQ-C"), json={"mermaid": edited, "extend": unlinked}
    )
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["participants_linked"], cleared.json()["messages_linked"]) == (0, 0)
    assert "reference" not in (await space.client.get(_url(space, "/SEQ-C"))).json()["annex"]


LEGACY = """version: 1
nom: Ancienne
detaille: interaction/INT-COMMANDE
origine:
  source: app
  chemin: docs/commande.mmd/1.mmd
diagram:
  references:
  - cle: APP-ERP
    type: application
    nom: ERP
items:
  C:
    # Le site, côté client
    description: Le **site**.
    objet: application/APP-BOUTIQUE
  m-7f3a:
    flux: flux/FLX-COMMANDE
"""


async def test_annexe_ancienne_ouverte_puis_enregistree(space: ApiSpace) -> None:
    """Critère 5 : une annexe avec `objet` et `flux` s'ouvre avec la référence équivalente
    (le composant dessine ses marqueurs) sans que le fichier change ; l'enregistrement de
    ce que rend l'éditeur la réécrit avec `reference`, le reste de l'annexe inchangé."""
    forge_edit(space, {sequence_path("SEQ-OLD"): MERMAID, annex_path("SEQ-OLD"): LEGACY})
    detail = (await space.client.get(_url(space, "/SEQ-OLD"))).json()
    assert detail["problems"] == []
    assert (detail["participants_linked"], detail["messages_linked"]) == (1, 1)
    content = (await space.client.get(_url(space, "/SEQ-OLD/contenu"))).json()
    assert content["extend"]["items"] == {
        "C": {"description": "Le **site**.", "reference": BOUTIQUE},
        "m-7f3a": {"reference": FLOW},
    }
    assert [r["item"] for r in content["item_references"]] == ["C", "m-7f3a"]
    # Rien n'est réécrit sans enregistrement.
    assert (await space.client.get(_url(space, "/SEQ-OLD"))).json()["annex"] == LEGACY
    assert annex_path("SEQ-OLD") not in await _draft_paths(space)
    # Ce que rend l'éditeur : l'annexe ouverte, sans les clés gardées par le serveur.
    extend = {k: v for k, v in content["extend"].items() if k not in ("nom", "detaille", "origine")}
    saved = await space.client.put(
        _url(space, "/SEQ-OLD"), json={"mermaid": MERMAID, "extend": extend}
    )
    assert saved.status_code == 200, saved.text
    annex = (await space.client.get(_url(space, "/SEQ-OLD"))).json()["annex"]
    assert annex == LEGACY.replace(
        "    objet: application/APP-BOUTIQUE\n",
        "    reference:\n      cle: APP-BOUTIQUE\n      type: application\n      nom: Boutique\n",
    ).replace(
        "    flux: flux/FLX-COMMANDE\n",
        "    reference:\n      cle: FLX-COMMANDE\n      type: flux\n      nom: Commande\n",
    )
