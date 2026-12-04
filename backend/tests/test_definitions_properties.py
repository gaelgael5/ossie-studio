"""Une propriété d'un type de la cartographie renvoie à une définition du glossaire (ticket
docflow 0a62d480, epic « Définitions d'entreprise » b4ec4298).

Le renvoi est la clé de la définition dans la section `proprietes` du fichier d'extension
du type, jamais dans son JSON Schema ; il est enregistré avec le type, suit un renommage,
part avec la propriété. La fiche de la définition liste les propriétés qui y renvoient ;
une définition supprimée laisse un avertissement (non bloquant) sur le fichier d'extension.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.definitions.format import Definition, save_definition
from ossie_studio.definitions.properties import PropertyRef, property_refs
from ossie_studio.definitions.rules import DefinitionRule
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_definitions import _as

SCHEMA = "cartographie/types/application.schema.yaml"
EXTEND = "cartographie/types/application.extend.yaml"
FILES: dict[str, str | None] = {
    SCHEMA: (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        "properties:\n  statut_client:\n    type: string\n    title: Statut client\n"
        "  criticite:\n    type: integer\n"
    ),
    "cartographie/objets/application/app-crm.yaml": (
        "cle: APP-CRM\ntype: application\nnom: CRM\nproprietes:\n  statut_client: actif\n"
    ),
}
CLIENT_ACTIF: dict[str, Any] = {
    "key": "client-actif",
    "term": "Client actif",
    "text": "Client ayant commandé dans les 12 derniers mois.",
}


def _seed(root: Path) -> None:
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text or "", encoding="utf-8")


def test_renvois_lus_dans_les_fichiers_d_extension(tmp_path: Path) -> None:
    _seed(tmp_path)
    (tmp_path / EXTEND).write_text(
        "proprietes:\n  statut_client:\n    definition: client-actif\n"
        "  criticite:\n    unite: pts\n",
        encoding="utf-8",
    )
    assert list(property_refs(tmp_path)) == [
        PropertyRef("application", "statut_client", "client-actif")
    ]
    # La définition absente : avertissement sur le fichier d'extension du type.
    found = [(f.level, f.path, f.message_code, f.args) for f in DefinitionRule().check(tmp_path)]
    assert found == [
        (
            "warning",
            EXTEND,
            "property_definition_missing",
            {"type": "application", "property": "statut_client", "key": "client-actif"},
        )
    ]
    save_definition(tmp_path, Definition("client-actif", "Client actif", "x"), create=True)
    assert DefinitionRule().check(tmp_path) == []


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    created = await space.client.post(f"{space.base}/definitions", json=CLIENT_ACTIF)
    assert created.status_code == 201, created.text
    return space


def _carto(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _save(space: ApiSpace, settings: dict[str, Any], document: Any = None) -> Any:
    if document is None:
        document = (await space.client.get(_carto(space, "/types/application"))).json()["document"]
    return await space.client.put(
        _carto(space, "/types/application"), json={"schema": document, "proprietes": settings}
    )


async def _draft_text(app: FastAPI, space: ApiSpace, path: str) -> str | None:
    """Le fichier tel que le brouillon de l'administrateur le voit."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        file = root / path
        return file.read_text(encoding="utf-8") if file.is_file() else None

    text: str | None = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return text


async def test_regler_la_definition_d_une_propriete(app: FastAPI, space: ApiSpace) -> None:
    """Critères 1 et 2 : le réglage enregistré avec le type, dans le fichier d'extension ;
    la fiche d'un objet le reçoit ; la fiche de « Client actif » liste la propriété."""
    saved = await _save(space, {"statut_client": {"definition": "client-actif"}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["proprietes"] == {"statut_client": {"definition": "client-actif"}}
    extend = await _draft_text(app, space, EXTEND)
    assert extend == "proprietes:\n  statut_client:\n    definition: client-actif\n"
    # Jamais dans le JSON Schema du type.
    assert "client-actif" not in (await _draft_text(app, space, SCHEMA) or "")
    obj = (await space.client.get(_carto(space, "/objets/application/APP-CRM"))).json()
    assert obj["proprietes"] == {"statut_client": {"definition": "client-actif"}}
    detail = (await space.client.get(f"{space.base}/definitions/client-actif")).json()
    assert detail["properties"] == [
        {
            "type": "application",
            "type_title": "Application",
            "property": "statut_client",
            "property_title": "Statut client",
        }
    ]


async def test_retirer_le_reglage(space: ApiSpace) -> None:
    """Critère 3 : retiré, plus rien pour les fiches."""
    await _save(space, {"statut_client": {"definition": "client-actif", "condition": "true"}})
    removed = await _save(space, {"statut_client": {"condition": "true"}})
    assert removed.status_code == 200, removed.text
    assert removed.json()["proprietes"] == {"statut_client": {"condition": "true"}}
    obj = (await space.client.get(_carto(space, "/objets/application/APP-CRM"))).json()
    assert "definition" not in obj["proprietes"].get("statut_client", {})
    detail = (await space.client.get(f"{space.base}/definitions/client-actif")).json()
    assert detail["properties"] == []


async def test_cle_inconnue_ou_mal_formee_refusee(space: ApiSpace) -> None:
    unknown = await _save(space, {"statut_client": {"definition": "client-perdu"}})
    assert unknown.status_code == 422
    assert unknown.json() == {
        "error": "property_definition_unknown",
        "error_args": {"property": "statut_client", "key": "client-perdu"},
    }
    invalid = await _save(space, {"statut_client": {"definition": "Client Actif!"}})
    assert (invalid.status_code, invalid.json()["error"]) == (422, "property_definition_invalid")


async def test_renommee_garde_son_renvoi_retiree_l_emporte(app: FastAPI, space: ApiSpace) -> None:
    saved = await _save(space, {"statut_client": {"definition": "client-actif"}})
    document = saved.json()["document"]
    document["properties"] = {
        ("statut" if k == "statut_client" else k): v for k, v in document["properties"].items()
    }
    renamed = await space.client.put(_carto(space, "/types/application"), json={"schema": document})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["proprietes"] == {"statut": {"definition": "client-actif"}}
    detail = (await space.client.get(f"{space.base}/definitions/client-actif")).json()
    assert [p["property"] for p in detail["properties"]] == ["statut"]
    # Retirée : le renvoi part avec elle.
    document = dict(document)
    document["properties"] = {k: v for k, v in document["properties"].items() if k != "statut"}
    removed = await space.client.put(
        _carto(space, "/types/application"), json={"schema": document, "drop_removed": True}
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["proprietes"] == {}
    assert await _draft_text(app, space, EXTEND) is None


async def test_definition_supprimee_avertissement_sans_blocage(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 4 : « Client actif » supprimée dans le brouillon : avertissement sur le
    fichier d'extension du type ; le renvoi est gardé ; publication non bloquée."""
    await _save(space, {"statut_client": {"definition": "client-actif"}})
    deleted = await space.client.delete(f"{space.base}/definitions/client-actif")
    assert deleted.status_code == 204, deleted.text
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    entries = [
        (e["path"], e["message_code"], e["blocking"])
        for e in log["entries"]
        if e["rule"] == "definitions"
    ]
    assert entries == [(EXTEND, "property_definition_missing", False)]
    # Le type se réenregistre en gardant le renvoi déjà présent.
    kept = await _save(
        space, {"statut_client": {"definition": "client-actif", "condition": "true"}}
    )
    assert kept.status_code == 200, kept.text
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "x"})
    assert published.status_code == 200, published.text
    assert "definition: client-actif" in (forge_read(space, EXTEND) or "")


async def test_sans_lire_la_cartographie_pas_de_proprietes(app: FastAPI, space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": (
                "cle: client-actif\nterme: Client actif\ndefinition: x\n"
            ),
            EXTEND: "proprietes:\n  statut_client:\n    definition: client-actif\n",
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    try:
        detail = (await reader.get(f"{space.base}/definitions/client-actif")).json()
        assert detail["properties"] == []
    finally:
        await reader.aclose()
    both = await _as(
        app, "bob@example.org", ["spaces:read", "definitions:read", "cartographie:read"]
    )
    try:
        detail = (await both.get(f"{space.base}/definitions/client-actif")).json()
        assert [p["property"] for p in detail["properties"]] == ["statut_client"]
    finally:
        await both.aclose()
