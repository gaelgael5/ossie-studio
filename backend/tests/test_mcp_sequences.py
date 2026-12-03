"""Le type de document « sequence » dans les primitives MCP communes (feature docflow
b81d7bf6, epic « Cartographie — diagrammes de séquence », partie qui ne lit pas le
Mermaid) : un agent écrit, lit, modifie et liste un diagramme de séquence avec le même
validateur que l'écran ; l'emplacement se déduit ; la version couvre les deux fichiers."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from tests.space_fixture import ApiSpace, forge_edit
from tests.test_mcp_document_writes import _call, _draft, _patch, _write, space  # noqa: F401

MERMAID = """sequenceDiagram
  participant C as Client
  participant A as ERP
  %% @m-7f3a
  C->>A: Créer la commande
"""
BOUTIQUE = {"cle": "APP-BOUTIQUE", "type": "application", "nom": "Boutique"}
FLOW = {"cle": "FLX-COMMANDE", "type": "flux", "nom": "Commande"}
EXTEND = {
    "version": 1,
    "nom": "Passage de commande",
    "detaille": "interaction-applicative/INT-COMMANDE",
    "items": {"C": {"reference": BOUTIQUE}},
}


@pytest.fixture
async def seq_space(space: ApiSpace) -> ApiSpace:  # noqa: F811
    forge_edit(
        space,
        {
            "cartographie/types/interaction-applicative.schema.yaml": (
                "title: Interaction applicative\nx-archimate: ApplicationInteraction\n"
                "x-details: sequence\ntype: object\n"
            ),
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
            "cartographie/objets/interaction-applicative/int-commande.yaml": (
                "cle: INT-COMMANDE\ntype: interaction-applicative\nnom: Commande\n"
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


def _entry(key: str, content: Any, **extra: Any) -> dict[str, Any]:
    return {"document_type": "sequence", "identity": {"key": key}, "content": content, **extra}


async def test_un_agent_ecrit_lit_modifie_et_liste_une_sequence(
    app: FastAPI, seq_space: ApiSpace
) -> None:
    error, body = await _write(
        app, seq_space, [_entry("SEQ-COMMANDE", {"mermaid": MERMAID, "extend": EXTEND})]
    )
    assert not error, body
    written = body["documents"][0]
    assert written["path"] == "cartographie/sequences/seq-commande.mmd"
    assert (await _draft(app, seq_space, written["path"])) == MERMAID.encode()
    annex = await _draft(app, seq_space, "cartographie/sequences/seq-commande.extend.yaml")
    assert annex is not None and b"detaille: interaction-applicative/INT-COMMANDE" in annex
    screen = await seq_space.client.get(f"{seq_space.base}/cartographie/sequences")
    assert [s["key"] for s in screen.json()["sequences"]] == ["SEQ-COMMANDE"]

    error, read = await _call(
        app, "read_document", seq_space, document_type="sequence",
        identity={"key": "SEQ-COMMANDE"}, branch="draft",
    )  # fmt: skip
    assert not error, read
    assert read["content"] == {"mermaid": MERMAID, "extend": EXTEND}
    error, patched = await _patch(
        app, seq_space, "sequence", {"key": "SEQ-COMMANDE"}, read["version"],
        [{"op": "add", "path": "$.extend.items['m-7f3a']", "value": {"reference": FLOW}}],
    )  # fmt: skip
    assert not error, patched
    annex = await _draft(app, seq_space, "cartographie/sequences/seq-commande.extend.yaml")
    assert annex is not None and b"cle: FLX-COMMANDE" in annex and b"flux:" not in annex
    # Le Mermaid n'a pas bougé ; seule l'annexe a changé, et la version avec elle.
    assert (await _draft(app, seq_space, written["path"])) == MERMAID.encode()
    error, again = await _call(
        app, "read_document", seq_space, document_type="sequence",
        identity={"key": "SEQ-COMMANDE"}, branch="draft",
    )  # fmt: skip
    assert not error and again["version"] != read["version"]

    error, listed = await _call(
        app, "list_documents", seq_space, document_type="sequence",
        filters={"detail_of": "INT-COMMANDE"}, branch="draft",
    )  # fmt: skip
    assert not error, listed
    assert [d["identity"]["key"] for d in listed["documents"]] == ["SEQ-COMMANDE"]


async def test_refus_nommes(app: FastAPI, seq_space: ApiSpace) -> None:
    """Un contenu qui n'a pas la forme d'une séquence, un diagramme qui n'est pas un
    sequenceDiagram, une référence cassée ou un chemin fourni : refusés, rien n'est écrit."""
    error, body = await _write(app, seq_space, [_entry("SEQ-A", MERMAID)])
    assert error and "write_content_invalid" in str(body), body
    error, body = await _write(
        app, seq_space, [_entry("SEQ-A", {"mermaid": "flowchart LR\n", "extend": None})]
    )
    assert error and "sequence_not_mermaid" in str(body), body
    broken = {**EXTEND, "items": {"m-7f3a": {"reference": {"cle": "FLX-ABSENT", "type": "flux"}}}}
    error, body = await _write(
        app, seq_space, [_entry("SEQ-A", {"mermaid": MERMAID, "extend": broken})]
    )
    assert error and "sequence_flow_unknown" in str(body), body
    # Un message lié à un objet qui n'est pas une relation Flux.
    not_flow = {**EXTEND, "items": {"m-7f3a": {"reference": BOUTIQUE}}}
    error, body = await _write(
        app, seq_space, [_entry("SEQ-A", {"mermaid": MERMAID, "extend": not_flow})]
    )
    assert error and "sequence_flow_not_flow" in str(body), body
    error, body = await _write(
        app,
        seq_space,
        [_entry("SEQ-A", {"mermaid": MERMAID, "extend": EXTEND}, path="ailleurs/a.mmd")],
    )
    assert error and "write_path_forbidden" in str(body), body
    assert (await _draft(app, seq_space, "cartographie/sequences/seq-a.mmd")) is None


async def test_anciennes_cles_objet_et_flux(app: FastAPI, seq_space: ApiSpace) -> None:
    """Critère 10 : une écriture qui envoie encore `objet` ou `flux` est acceptée et
    convertie en `reference` ; une annexe ancienne est lue avec la référence équivalente,
    sans que le fichier change."""
    legacy = {
        **EXTEND,
        "items": {
            "C": {"objet": "application/APP-BOUTIQUE", "description": "Le site."},
            "m-7f3a": {"flux": "flux/FLX-COMMANDE"},
        },
    }
    error, body = await _write(
        app, seq_space, [_entry("SEQ-OLD", {"mermaid": MERMAID, "extend": legacy})]
    )
    assert not error, body
    annex = await _draft(app, seq_space, "cartographie/sequences/seq-old.extend.yaml")
    assert annex is not None and b"objet:" not in annex and b"flux:" not in annex
    error, read = await _call(
        app, "read_document", seq_space, document_type="sequence",
        identity={"key": "SEQ-OLD"}, branch="draft",
    )  # fmt: skip
    assert not error, read
    assert read["content"]["extend"]["items"] == {
        "C": {"reference": BOUTIQUE, "description": "Le site."},
        "m-7f3a": {"reference": FLOW},
    }

    # Une annexe ancienne rangée telle quelle (écrite avant `reference`) : lue convertie.
    forge_edit(
        seq_space,
        {
            "cartographie/sequences/seq-legacy.mmd": MERMAID,
            "cartographie/sequences/seq-legacy.extend.yaml": (
                "version: 1\nnom: Ancienne\nitems:\n  C:\n    objet: application/APP-BOUTIQUE\n"
            ),
        },
    )
    error, read = await _call(
        app, "read_document", seq_space, document_type="sequence",
        identity={"key": "SEQ-LEGACY"}, branch="draft",
    )  # fmt: skip
    assert not error, read
    assert read["content"]["extend"] == {
        "version": 1,
        "nom": "Ancienne",
        "items": {"C": {"reference": BOUTIQUE}},
    }
    # Lire ne réécrit rien : le fichier garde ses anciennes clés.
    stored = await _draft(app, seq_space, "cartographie/sequences/seq-legacy.extend.yaml")
    assert stored is not None and b"objet: application/APP-BOUTIQUE" in stored
    error, listed = await _call(
        app, "list_documents", seq_space, document_type="sequence", branch="draft",
    )  # fmt: skip
    assert not error, listed
    keys = {d["identity"]["key"]: d for d in listed["documents"]}
    assert set(keys) == {"SEQ-OLD", "SEQ-LEGACY"}
