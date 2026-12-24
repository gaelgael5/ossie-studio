"""Icônes et écart des séquences : validation avant publication et primitives MCP (feature
docflow b5d89076, epic 35d47731 « Séquences : icônes des participants et écart entre
participants »). La validation signale sans bloquer une icône citée absente du catalogue
(par une séquence ou un type), un SVG déposé à la main que l'enabler refuserait, un écart
invalide ; un agent lit et écrit les icônes (`icone_sequence`) et le réglage d'écart de
l'espace (`reglage_sequences`) par les primitives communes, avec les refus de l'écran.
Exemples inventés : une librairie en ligne."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from tests.space_fixture import ApiSpace, forge_edit, run_passes
from tests.test_mcp_document_writes import _call, _draft, _patch, _write, space  # noqa: F401
from tests.test_mcp_sequences import MERMAID, seq_space  # noqa: F401

ICONS = "cartographie/sequences/icones"
SETTINGS = "cartographie/personnalisation/sequence.yaml"
ANNEX = "cartographie/sequences/seq-librairie.extend.yaml"
CAISSE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor"><rect x="3" y="9" width="18" height="11"/></svg>\n'
)
BOUTIQUE = {"cle": "APP-BOUTIQUE", "type": "application", "nom": "Boutique"}


def _icon(name: str, content: Any = CAISSE, **extra: Any) -> dict[str, Any]:
    return {
        "document_type": "icone_sequence",
        "identity": {"name": name},
        "content": content,
        **extra,
    }


async def _read(app: FastAPI, where: ApiSpace, kind: str, identity: dict) -> dict[str, Any]:
    error, read = await _call(
        app, "read_document", where, document_type=kind, identity=identity, view="draft"
    )
    assert not error, read
    return read


async def _icons(app: FastAPI, where: ApiSpace) -> dict[str, dict[str, Any]]:
    error, listed = await _call(
        app, "list_documents", where, document_type="icone_sequence", view="draft"
    )
    assert not error, listed
    return {d["identity"]["name"]: d for d in listed["documents"]}


def _summary(item: dict[str, Any]) -> tuple[Any, ...]:
    return (item["origin"], item["overrides"], item["types"])


async def _problems(app: FastAPI, where: ApiSpace) -> dict[str, list[tuple[str, str, bool, dict]]]:
    """Les problèmes de la règle « carto » relevés par la validation du brouillon, par
    fichier : (code, niveau, bloquant, arguments)."""
    answer = await where.client.post(f"{where.base}/draft/validation/passes")
    assert answer.status_code == 200, answer.text
    await run_passes(app)
    state = await where.client.get(f"{where.base}/draft/validation/state", params={"filter": "all"})
    assert state.status_code == 200, state.text
    return {
        f["path"]: [
            (p["message_code"], p["level"], p["blocking"], p["args"])
            for p in f["problems"]
            if p["rule"] == "carto"
        ]
        for f in state.json()["files"]
    }


@pytest.fixture
async def drawing_space(seq_space: ApiSpace) -> ApiSpace:  # noqa: F811
    """Une librairie : le type application propose l'icône d'Ossie « serveur », le type
    flux propose « caisse », une icône de l'espace."""
    forge_edit(
        seq_space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\n"
                "x-sequence-icon: serveur\ntype: object\n"
            ),
            "cartographie/types/flux.schema.yaml": (
                "title: Flux\nx-archimate: Flow\nx-sequence-icon: caisse\ntype: object\n"
            ),
            f"{ICONS}/caisse.svg": CAISSE,
        },
    )
    return seq_space


# --- Validation avant publication (critères 1 à 4) -----------------------------------------


async def test_la_validation_signale_sans_bloquer(app: FastAPI, drawing_space: ApiSpace) -> None:
    """Critères 1, 3 et 4 : une icône citée absente du catalogue (avec l'alias), un SVG
    déposé à la main avec un `<script>`, un écart de -5 : signalés, aucun ne bloque ; le
    fichier piégé reste en place."""
    forge_edit(
        drawing_space,
        {
            "cartographie/sequences/seq-librairie.mmd": MERMAID,
            ANNEX: (
                "version: 1\nnom: Commande en librairie\nparticipant_gap: -5\nitems:\n"
                "  C:\n    icon: inconnue\n  A:\n    icon: serveur\n"
            ),
            f"{ICONS}/piege.svg": (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">'
                "<script>alert(1)</script></svg>"
            ),
        },
    )
    problems = await _problems(app, drawing_space)
    assert sorted(problems[ANNEX]) == [
        ("sequence_gap_invalid", "warning", False, {"detail": "-5", "field": "participant_gap"}),
        (
            "sequence_participant_icon_unknown",
            "warning",
            False,
            {"detail": "inconnue", "field": "C"},
        ),
    ]
    assert problems[f"{ICONS}/piege.svg"] == [
        ("sequence_icon_script", "warning", False, {"detail": "<script>"})
    ]
    # L'icône d'Ossie citée par le participant A et celle de l'espace citée par le type
    # flux sont au catalogue : rien n'est signalé pour elles.
    assert problems["cartographie/types/flux.schema.yaml"] == []
    assert problems[f"{ICONS}/caisse.svg"] == []
    # Signalé, jamais corrigé ni supprimé d'office.
    assert await _draft(app, drawing_space, f"{ICONS}/piege.svg") is not None


async def test_un_type_qui_cite_une_icone_retiree_est_signale(
    app: FastAPI, drawing_space: ApiSpace
) -> None:
    """Critère 2 : l'icône « caisse » retirée de l'espace par un agent ; le type flux qui la
    propose est signalé, sans bloquer. Un réglage d'écart invalide écrit à la main aussi."""
    read = await _read(app, drawing_space, "icone_sequence", {"name": "caisse"})
    removed = _icon("caisse", None, delete=True, version=read["version"])
    error, body = await _write(app, drawing_space, [removed])
    assert not error, body
    assert await _draft(app, drawing_space, f"{ICONS}/caisse.svg") is None
    forge_edit(drawing_space, {SETTINGS: "participant_gap: 12px\n"})
    problems = await _problems(app, drawing_space)
    assert problems["cartographie/types/flux.schema.yaml"] == [
        (
            "type_sequence_icon_unknown",
            "warning",
            False,
            {"detail": "caisse", "field": "x-sequence-icon"},
        )
    ]
    assert [(c, b) for c, _l, b, _a in problems[SETTINGS]] == [("sequence_gap_invalid", False)]


# --- Primitives MCP : les icônes (critères 5 à 7) ----------------------------------------


async def test_un_agent_liste_et_lit_les_icones(app: FastAPI, drawing_space: ApiSpace) -> None:
    """Critère 5 : le catalogue, jeu de base d'Ossie et icônes de l'espace, avec leur
    origine et les types qui les proposent ; le SVG relu tel quel."""
    found = await _icons(app, drawing_space)
    assert {"serveur", "personne", "base-de-donnees", "caisse"} <= set(found)
    assert _summary(found["serveur"]) == ("ossie", False, ["application"])
    assert _summary(found["caisse"]) == ("espace", False, ["flux"])
    assert found["caisse"]["path"] == f"{ICONS}/caisse.svg"

    # La vue publiée (sans `view`) se liste de même, sur ses fichiers.
    error, published = await _call(
        app, "list_documents", drawing_space, document_type="icone_sequence"
    )
    assert not error, published
    assert {"serveur", "caisse"} <= {d["identity"]["name"] for d in published["documents"]}

    own = await _read(app, drawing_space, "icone_sequence", {"name": "caisse"})
    assert own["content"] == CAISSE
    base = await _read(app, drawing_space, "icone_sequence", {"name": "serveur"})
    assert base["content"].startswith("<svg") and 'viewBox="0 0 24 24"' in base["content"]

    error, absent = await _call(
        app, "read_document", drawing_space, document_type="icone_sequence",
        identity={"name": "absente"}, view="draft",
    )  # fmt: skip
    assert error and "not_found" in str(absent), absent
    error, bad = await _call(
        app, "read_document", drawing_space, document_type="icone_sequence",
        identity={"name": "../types/flux"}, view="draft",
    )  # fmt: skip
    assert error and "write_identity_invalid" in str(bad), bad


async def test_un_agent_ecrit_une_icone_avec_les_refus_de_l_ecran(
    app: FastAPI, drawing_space: ApiSpace
) -> None:
    """Critères 6 et 7 : une icône valide créée dans le brouillon ; un SVG avec `onload`
    refusé avec le code de l'enabler, rien d'écrit ; écrire sous le nom d'une icône d'Ossie
    crée l'icône de l'espace qui la remplace, la supprimer fait revenir celle d'Ossie, qui
    elle ne se supprime pas."""
    livre = CAISSE.replace("<rect", '<path d="M4 4h16v16H4z"/><rect')
    error, body = await _write(app, drawing_space, [_icon("livre", livre)])
    assert not error, body
    assert body["documents"][0]["path"] == f"{ICONS}/livre.svg"
    assert await _draft(app, drawing_space, f"{ICONS}/livre.svg") == livre.encode()

    trapped = CAISSE.replace("<svg ", '<svg onload="alert(1)" ')
    error, body = await _write(app, drawing_space, [_icon("piege", trapped)])
    assert error and "sequence_icon_event_handler" in str(body), body
    assert await _draft(app, drawing_space, f"{ICONS}/piege.svg") is None
    error, body = await _write(app, drawing_space, [_icon("vide", {"svg": CAISSE})])
    assert error and "write_content_invalid" in str(body), body

    # Remplacer l'icône d'Ossie : comme tout document qui existe, avec sa version.
    ossie = await _read(app, drawing_space, "icone_sequence", {"name": "serveur"})
    error, body = await _write(
        app, drawing_space, [_icon("serveur", livre, version=ossie["version"])]
    )
    assert not error, body
    assert _summary((await _icons(app, drawing_space))["serveur"]) == (
        "espace",
        True,
        ["application"],
    )
    own = await _read(app, drawing_space, "icone_sequence", {"name": "serveur"})
    assert own["content"] == livre

    removed = _icon("serveur", None, delete=True, version=own["version"])
    error, body = await _write(app, drawing_space, [removed])
    assert not error, body
    back = await _read(app, drawing_space, "icone_sequence", {"name": "serveur"})
    assert (back["content"], back["version"]) == (ossie["content"], ossie["version"])
    removed = _icon("serveur", None, delete=True, version=back["version"])
    error, body = await _write(app, drawing_space, [removed])
    assert error and "write_delete_unsupported" in str(body), body


async def test_un_agent_modifie_une_icone_par_xpath(app: FastAPI, drawing_space: ApiSpace) -> None:
    """Une icône est du XML : `patch_document` la modifie en XPath, préfixe `svg:`, et le
    résultat repasse par les règles de l'enabler."""
    read = await _read(app, drawing_space, "icone_sequence", {"name": "caisse"})
    error, patched = await _patch(
        app, drawing_space, "icone_sequence", {"name": "caisse"}, read["version"],
        [{"op": "set", "path": "/svg:svg/svg:rect/@width", "value": "16"}],
    )  # fmt: skip
    assert not error, patched
    written = await _draft(app, drawing_space, f"{ICONS}/caisse.svg")
    assert written is not None and b'width="16"' in written
    again = await _read(app, drawing_space, "icone_sequence", {"name": "caisse"})
    error, refused = await _patch(
        app, drawing_space, "icone_sequence", {"name": "caisse"}, again["version"],
        [{"op": "add", "path": "/svg:svg/@onclick", "value": "alert(1)"}],
    )  # fmt: skip
    assert error and "sequence_icon_event_handler" in str(refused), refused


# --- Primitives MCP : le réglage d'écart de l'espace (critère 3 du ticket) ---------------


async def test_un_agent_regle_l_ecart_de_l_espace(app: FastAPI, drawing_space: ApiSpace) -> None:
    """Le réglage s'écrit, se lit, se liste, se modifie et se retire par les primitives
    communes ; une valeur invalide est refusée avec le code de l'écran, rien n'est écrit."""
    entry = {"document_type": "reglage_sequences", "identity": {}}
    error, listed = await _call(
        app, "list_documents", drawing_space, document_type="reglage_sequences", view="draft"
    )
    assert not error and listed["documents"] == [], listed

    for invalid in (-5, 401, 12.5, "60", True):
        error, body = await _write(
            app, drawing_space, [{**entry, "content": {"participant_gap": invalid}}]
        )
        assert error and "sequence_gap_invalid" in str(body), (invalid, body)
    error, body = await _write(app, drawing_space, [{**entry, "content": {"ecart": 60}}])
    assert error and "write_content_invalid" in str(body), body
    assert await _draft(app, drawing_space, SETTINGS) is None

    error, body = await _write(app, drawing_space, [{**entry, "content": {"participant_gap": 60}}])
    assert not error, body
    assert body["documents"][0]["path"] == SETTINGS
    assert await _draft(app, drawing_space, SETTINGS) == b"participant_gap: 60\n"
    read = await _read(app, drawing_space, "reglage_sequences", {})
    assert read["content"] == {"participant_gap": 60}
    error, listed = await _call(
        app, "list_documents", drawing_space, document_type="reglage_sequences", view="draft"
    )
    assert not error, listed
    [setting] = listed["documents"]
    assert (setting["participant_gap"], setting["default"]) == (60, 42)
    assert "problems" not in setting
    screen = await drawing_space.client.get(
        f"{drawing_space.base}/cartographie/personnalisation/sequence"
    )
    assert screen.json()["participant_gap"] == 60, screen.text

    error, patched = await _patch(
        app, drawing_space, "reglage_sequences", {}, read["version"],
        [{"op": "set", "path": "$.participant_gap", "value": 80}],
    )  # fmt: skip
    assert not error, patched
    assert await _draft(app, drawing_space, SETTINGS) == b"participant_gap: 80\n"

    current = await _read(app, drawing_space, "reglage_sequences", {})
    error, body = await _write(
        app, drawing_space, [{**entry, "delete": True, "version": current["version"]}]
    )
    assert not error, body
    assert await _draft(app, drawing_space, SETTINGS) is None


# --- Une séquence écrite par MCP garde ses icônes et son écart (critère 8) ---------------


async def test_une_sequence_ecrite_par_mcp_garde_icones_et_ecart(
    app: FastAPI, drawing_space: ApiSpace
) -> None:
    extend = {
        "version": 1,
        "nom": "Commande en librairie",
        "participant_gap": 80,
        "items": {"C": {"reference": BOUTIQUE, "icon": "caisse"}, "A": {"icon": "serveur"}},
    }
    entry = {"document_type": "sequence", "identity": {"key": "SEQ-LIBRAIRIE"}}
    error, body = await _write(
        app, drawing_space, [{**entry, "content": {"mermaid": MERMAID, "extend": extend}}]
    )
    assert not error, body
    read = await _read(app, drawing_space, "sequence", {"key": "SEQ-LIBRAIRIE"})
    assert read["content"]["extend"] == extend
    error, patched = await _patch(
        app, drawing_space, "sequence", {"key": "SEQ-LIBRAIRIE"}, read["version"],
        [{"op": "set", "path": "$.extend.nom", "value": "Commande au comptoir"}],
    )  # fmt: skip
    assert not error, patched
    again = await _read(app, drawing_space, "sequence", {"key": "SEQ-LIBRAIRIE"})
    assert again["content"]["extend"] == {**extend, "nom": "Commande au comptoir"}
    screen = await drawing_space.client.get(
        f"{drawing_space.base}/cartographie/sequences/SEQ-LIBRAIRIE/contenu"
    )
    assert screen.status_code == 200, screen.text
    assert screen.json()["participant_gap"]["own"] == 80
