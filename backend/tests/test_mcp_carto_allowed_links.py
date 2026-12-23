"""Liens permis par type d'objet de cartographie, lus par le MCP (ticket 8349628a, epic
« MCP — retrouver les contrats et leurs liens »). La lecture d'un `carto_type`
(`x-liens-permis`) et la liste des types (`liens_permis`) montrent les sortes de lien que
le fichier d'extension du type permet ; un type sans section en montre une liste vide. Le
document ne les écrit pas : elles se règlent depuis la fiche du type."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI

from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface.document_type_base import ListQuery
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_mcp_document_writes import (  # noqa: F401 — même espace que les écritures
    _call,
    _write,
    space,
)

ALL = "role"  # les trois sortes
ONE = "document-metier"  # dataset seulement
NONE = "affectation"  # pas de section


def _publish_extends(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(
        space,
        {
            f"cartographie/types/{ALL}.extend.yaml": (
                "liens_permis:\n- contrat\n- dataset\n- documentation\n"
            ),
            f"cartographie/types/{ONE}.extend.yaml": "liens_permis:\n- dataset\n",
        },
    )


async def _listed(app: FastAPI, space: ApiSpace, view: str | None = None) -> dict[str, Any]:  # noqa: F811
    args: dict[str, Any] = {"document_type": "carto_type"}
    if view is not None:
        args["view"] = view
    error, body = await _call(app, "list_documents", space, **args)
    assert not error, body
    return {item["identity"]["slug"]: item["liens_permis"] for item in body["documents"]}


async def _read(app: FastAPI, space: ApiSpace, slug: str, view: str = "draft") -> dict[str, Any]:  # noqa: F811
    error, doc = await _call(
        app, "read_document", space, document_type="carto_type", identity={"slug": slug}, view=view
    )
    assert not error, doc
    return doc


async def test_liste_et_lecture_montrent_les_liens_permis(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    _publish_extends(space)
    listed = await _listed(app, space)
    assert listed[ALL] == ["contrat", "dataset", "documentation"]
    assert listed[ONE] == ["dataset"]
    # Sans section : une liste vide, explicitement.
    assert listed[NONE] == []
    assert (await _read(app, space, ALL))["content"]["x-liens-permis"] == [
        "contrat",
        "dataset",
        "documentation",
    ]
    assert (await _read(app, space, ONE))["content"]["x-liens-permis"] == ["dataset"]
    assert (await _read(app, space, NONE))["content"]["x-liens-permis"] == []


async def test_le_brouillon_montre_ses_liens_permis(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Cochés depuis la fiche du type dans le brouillon : vus en vue `draft` seulement."""
    allowed = await space.client.put(
        f"{space.base}/cartographie/types/{NONE}/liens-permis", json={"contrat": True}
    )
    assert allowed.status_code == 200, allowed.text
    assert (await _listed(app, space, "draft"))[NONE] == ["contrat"]
    assert (await _listed(app, space))[NONE] == []
    assert (await _read(app, space, NONE))["content"]["x-liens-permis"] == ["contrat"]


async def test_l_ecriture_ne_change_pas_les_liens_permis(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Renvoyés tels que lus : le type s'écrit. Changés : refusé, rien n'est écrit."""
    _publish_extends(space)
    doc = await _read(app, space, ONE)
    entry = {"document_type": "carto_type", "identity": {"slug": ONE}}
    same = {**doc["content"], "title": "Document"}
    error, body = await _write(app, space, [{**entry, "content": same, "version": doc["version"]}])
    assert not error, body
    doc = await _read(app, space, ONE)
    assert (doc["content"]["title"], doc["content"]["x-liens-permis"]) == ("Document", ["dataset"])
    changed = {**doc["content"], "x-liens-permis": ["contrat", "dataset"]}
    error, body = await _write(
        app, space, [{**entry, "content": changed, "version": doc["version"]}]
    )
    assert error
    assert "x-liens-permis" in str(body)
    assert (await _read(app, space, ONE))["content"]["x-liens-permis"] == ["dataset"]


def test_liste_des_fichiers_et_liste_de_l_index_disent_la_meme_chose(tmp_path: Path) -> None:
    """La liste lue dans les fichiers et celle tirée de l'index (faits du fichier
    d'extension) rendent les mêmes liens permis, illisible compris."""
    files = {
        f"cartographie/types/{ALL}.schema.yaml": "title: Rôle\nx-archimate: BusinessRole\n",
        f"cartographie/types/{ALL}.extend.yaml": "liens_permis:\n- documentation\n- contrat\n",
        f"cartographie/types/{ONE}.schema.yaml": "title: Doc\nx-archimate: BusinessObject\n",
        f"cartographie/types/{ONE}.extend.yaml": "liens_permis: [inconnu\n",
        f"cartographie/types/{NONE}.schema.yaml": "title: Aff\nx-archimate: Assignment\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    query = ListQuery({}, {})
    from_files = {
        i.identity["slug"]: i.summary["liens_permis"] for i in lists.carto_types(tmp_path, query)
    }
    docs = []
    facts: dict[str, tuple[str, dict[str, Any] | None]] = {}
    for rel, text in files.items():
        indexed = index_file(rel, text.encode())
        docs += [
            IndexedDoc(rel, "b", d.document_type, d.identity, d.name, d.fields)
            for d in indexed.documents
        ]
        facts[rel] = ("b", indexed.facts)
    snap = Snapshot(tuple(docs), facts)
    from_index = {
        i.identity["slug"]: i.summary["liens_permis"]
        for i in lists.carto_types_indexed(snap, query)
    }
    assert from_files == from_index == {ALL: ["contrat", "documentation"], ONE: [], NONE: []}
