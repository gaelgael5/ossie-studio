"""Export d'un diagramme de séquence (epic fcb186f5, ticket d4cf683f) : Mermaid tel que
rangé (adapté en version 10), PlantUML traduit du modèle du parseur `urban_sequence`, et
ce qui ne se traduit pas compté."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.export_sequence import sequence_to_mermaid, sequence_to_plantuml
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

SEQUENCE = """\
sequenceDiagram
    autonumber
    actor C as Client
    participant B@{ "type" : "database" } as Base de données
    participant S as Service
    C->>+S: Demande
    alt accepté
        S-->>C: Réponse
    else refusé
        S-xC: Erreur
    end
    loop chaque minute
        S-)B: Ping
    end
    Note over C,S: Une note
    rect rgb(240,240,240)
        S->C: trait sans pointe
    end
"""


def test_mermaid_tel_que_range_et_adapte_en_version_10() -> None:
    v11 = sequence_to_mermaid(SEQUENCE, "11")
    assert v11.text == SEQUENCE
    assert (v11.participants, v11.messages, v11.skipped) == (3, 5, {})
    v10 = sequence_to_mermaid(SEQUENCE, "10")
    assert "participant B as Base de données" in v10.text
    assert "@{" not in v10.text
    assert v10.skipped == {"mermaid11": 1}
    with pytest.raises(ExportError):
        sequence_to_mermaid(SEQUENCE, "9")


def test_plantuml_memes_participants_et_messages_dans_l_ordre() -> None:
    out = sequence_to_plantuml(SEQUENCE, "Commande", "1.2023+")
    lines = out.text.splitlines()
    assert lines[:7] == [
        "@startuml",
        "title Commande",
        "autonumber",
        'actor "Client" as C',
        'participant "Base de données" as B',
        'participant "Service" as S',
        "C -> S : Demande",
    ]
    assert lines[7:] == [
        "alt accepté",
        "  S --> C : Réponse",
        "else refusé",
        "  S ->x C : Erreur",
        "end",
        "loop chaque minute",
        "  S ->> B : Ping",
        "end",
        "note over C, S : Une note",
        "group",
        "  S -> C : trait sans pointe",
        "end",
        "@enduml",
    ]
    # Rendu au plus proche et compté : la zone colorée, le trait sans pointe, l'activation.
    assert out.skipped == {"rect": 1, "arrows": 1, "activations": 1}
    assert (out.participants, out.messages) == (3, 5)


def test_plantuml_alias_hors_forme_entre_guillemets_et_blocs_imbriques() -> None:
    text = "sequenceDiagram\n    A->>B: x\n    opt o\n    loop l\n    B->>A: y\n    end\n    end\n"
    out = sequence_to_plantuml(text, "", "1.2023+")
    assert "opt o\n  loop l\n    B -> A : y\n  end\nend" in out.text
    assert "title" not in out.text


def test_plantuml_guillemets_d_un_libelle_ou_d_un_alias_remplaces() -> None:
    """Ticket 8b848f61 : un guillemet double dans un libellé ou un alias entre guillemets
    fermait la chaîne trop tôt ; messages, notes et titre gardent les leurs."""
    text = (
        'sequenceDiagram\n  participant S as Service "paiement"\n  participant C as Client\n'
        '  participant Le "bon" as B\n  C->>S: Payer "vite" ; fin\n  C->>Le "bon": ok\n'
        "  Note over C,S: une note\n"
    )
    lines = sequence_to_plantuml(text, 'Titre "x"', "1.2023+").text.splitlines()
    assert lines == [
        "@startuml",
        'title Titre "x"',
        "participant \"Service 'paiement'\" as S",
        'participant "Client" as C',
        "participant \"B\" as \"Le 'bon'\"",
        'C -> S : Payer "vite" ; fin',
        "C -> \"Le 'bon'\" : ok",
        "note over C, S : une note",
        "@enduml",
    ]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    built = await make_api_space(client, app, tmp_path)
    forge_edit(
        built,
        {
            "cartographie/sequences/seq-a.mmd": SEQUENCE,
            "cartographie/sequences/seq-a.extend.yaml": "version: 1\nnom: Commande\n",
        },
    )
    return built


async def test_route_d_export(space: ApiSpace) -> None:
    base = f"{space.base}/cartographie/sequences"
    puml = await space.client.get(f"{base}/SEQ-A/export", params={"format": "plantuml"})
    assert puml.status_code == 200, puml.text
    body = puml.json()
    assert body["filename"] == "seq-a.puml"
    assert body["text"].startswith("@startuml\ntitle Commande\n")
    mmd = await space.client.get(f"{base}/SEQ-A/export", params={"version": "10"})
    assert (mmd.json()["filename"], mmd.json()["skipped"]) == ("seq-a.mmd", {"mermaid11": 1})
    for params, code, status in (
        ({"format": "svg"}, "export_format_unknown", 422),
        ({"genre": "flowchart"}, "export_genre_unknown", 422),
        ({"version": "9"}, "export_version_unknown", 422),
    ):
        refused = await space.client.get(f"{base}/SEQ-A/export", params=params)
        assert (refused.status_code, refused.json()["error"]) == (status, code), params
    missing = await space.client.get(f"{base}/SEQ-ZZ/export")
    assert missing.status_code == 404
    formats = (await space.client.get(f"{base}/export/formats")).json()["formats"]
    assert formats["svg"] == {"genres": ["drawing"], "versions": ["1.1"], "client": True}
    assert formats["plantuml"]["genres"] == ["sequence"]
