"""Le type de document DMN dans les primitives MCP communes et l'index (ticket docflow
970e183d, epic « Cartographie — décisions DMN ») : un agent écrit, lit et modifie une
décision avec le même validateur que l'écran ; l'emplacement se déduit ; l'index liste
et retrouve les décisions."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.cartographie.decision import new_decision_xml, with_description
from ossie_studio.mcp_surface import write_guide
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_mcp_document_writes import _call, _draft, _patch, _write, space  # noqa: F401

DECISION_TYPE = "title: Décision\nx-archimate: BusinessProcess\nx-details: dmn\ntype: object\n"
STANDARD = {"primitive": "describe_standard", "standard": "dmn"}


@pytest.fixture
async def dmn_space(space: ApiSpace) -> ApiSpace:  # noqa: F811
    forge_edit(
        space,
        {
            "cartographie/types/decision.schema.yaml": DECISION_TYPE,
            "cartographie/objets/decision/dec-remise.yaml": (
                "cle: DEC-REMISE\ntype: decision\nnom: Remise client\n"
            ),
        },
    )
    return space


def _entry(key: str, content: str, **extra: Any) -> dict[str, Any]:
    return {"document_type": "decision", "identity": {"key": key}, "content": content, **extra}


async def test_un_agent_ecrit_une_decision_visible_dans_l_onglet(
    app: FastAPI, dmn_space: ApiSpace
) -> None:
    """Critère 1 : rangée sous cartographie/decisions/, visible dans l'onglet Décisions ;
    relue par read_document et modifiée par XPath (préfixe `dmn:`)."""
    content = new_decision_xml("DMN-REMISE", "Remise", "DEC-REMISE", "decision")
    error, body = await _write(app, dmn_space, [_entry("DMN-REMISE", content)])
    assert not error, body
    written = body["documents"][0]
    assert written["path"] == "cartographie/decisions/dmn-remise.dmn"
    assert (await _draft(app, dmn_space, written["path"])) == content.encode()
    tab = await dmn_space.client.get(f"{dmn_space.base}/cartographie/decisions")
    assert [d["key"] for d in tab.json()["decisions"]] == ["DMN-REMISE"]

    error, read = await _call(
        app, "read_document", dmn_space, document_type="decision",
        identity={"key": "DMN-REMISE"}, view="draft",
    )  # fmt: skip
    assert not error, read
    assert read["content"] == content
    error, patched = await _patch(
        app, dmn_space, "decision", {"key": "DMN-REMISE"}, read["version"],
        [{"op": "set", "path": "//dmn:decision/@name", "value": "Remise accordée"}],
    )  # fmt: skip
    assert not error, patched
    text = (await _draft(app, dmn_space, written["path"]) or b"").decode()
    assert 'name="Remise accordée"' in text and "urban:reference" in text


async def test_chemin_fourni_refuse(app: FastAPI, dmn_space: ApiSpace) -> None:
    """Critère 2 : l'emplacement se déduit ; un chemin fourni est refusé."""
    content = new_decision_xml("DMN-REMISE", "Remise")
    error, body = await _write(
        app, dmn_space, [_entry("DMN-REMISE", content, path="ailleurs/remise.dmn")]
    )
    assert error, body
    assert body["errors"][0]["code"] == "write_path_forbidden"
    assert (await _draft(app, dmn_space, "cartographie/decisions/dmn-remise.dmn")) is None


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("<pas du xml", "carto_decision_unreadable"),
        (
            new_decision_xml("DMN-REMISE", "Remise", "DEC-INCONNUE", "decision"),
            "carto_decision_invalid",
        ),
    ],
)
async def test_dmn_invalide_ou_cle_inexistante_refuse(
    app: FastAPI, dmn_space: ApiSpace, content: str, code: str
) -> None:
    """Critère 3 : refusé, rien n'est écrit, l'erreur renvoie vers le standard DMN."""
    error, body = await _write(app, dmn_space, [_entry("DMN-REMISE", content)])
    assert error, body
    assert body["errors"][0]["code"] == code
    assert body["errors"][0]["aide"] == STANDARD
    assert (await _draft(app, dmn_space, "cartographie/decisions/dmn-remise.dmn")) is None


async def test_l_index_liste_et_retrouve_une_decision(app: FastAPI, dmn_space: ApiSpace) -> None:
    """Critère 4 : list_documents (par l'index) rend la clé, le nom et l'objet détaillé,
    avec le filtre `detail_of` ; la recherche retrouve la décision par son nom."""
    content = new_decision_xml("DMN-REMISE", "Remise fidélité", "DEC-REMISE", "decision")
    forge_edit(dmn_space, {"cartographie/decisions/dmn-remise.dmn": content})
    error, listed = await _call(app, "list_documents", dmn_space, document_type="decision")
    assert not error, listed
    [found] = listed["documents"]
    assert (found["identity"], found["name"]) == ({"key": "DMN-REMISE"}, "Remise fidélité")
    assert found["detail_of"] == "DEC-REMISE"
    error, filtered = await _call(
        app, "list_documents", dmn_space, document_type="decision",
        filters={"detail_of": "DEC-AUTRE"},
    )  # fmt: skip
    assert not error and filtered["documents"] == []
    error, searched = await _call(
        app, "list_documents", dmn_space, document_type="decision", search="fidélité"
    )
    assert not error, searched
    assert [d["identity"]["key"] for d in searched["documents"]] == ["DMN-REMISE"]


def test_le_standard_dmn_decrit_versions_dessin_et_rattachements() -> None:
    text = write_guide.standards()["dmn"]["markdown"]
    for expected in ("1.2 to 1.6", "dmndi:DMNDI", "x-details: dmn", "inputData", "knowledgeSource"):
        assert expected in text, expected


async def test_modifiee_par_xpath_la_decision_garde_sa_description(
    app: FastAPI, dmn_space: ApiSpace
) -> None:
    """Ticket 000d3a27, critère 6 : la description d'une décision (`description` du
    `definitions`) survit à une modification par XPath, et l'écran la relit."""
    content = with_description(
        new_decision_xml("DMN-REMISE", "Remise", "DEC-REMISE", "decision"), "Dix pour cent"
    )
    error, body = await _write(app, dmn_space, [_entry("DMN-REMISE", content)])
    assert not error, body
    error, patched = await _patch(
        app, dmn_space, "decision", {"key": "DMN-REMISE"}, body["documents"][0]["version"],
        [{"op": "set", "path": "//dmn:decision/@name", "value": "Remise accordée"}],
    )  # fmt: skip
    assert not error, patched
    text = (await _draft(app, dmn_space, "cartographie/decisions/dmn-remise.dmn") or b"").decode()
    assert "Dix pour cent</description>" in text and 'name="Remise accordée"' in text
    screen = await dmn_space.client.get(f"{dmn_space.base}/cartographie/decisions/DMN-REMISE")
    assert screen.json()["description"] == "Dix pour cent"
