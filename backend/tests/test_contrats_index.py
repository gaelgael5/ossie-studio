"""L'espace Contrats dans l'index des documents (ticket docflow 050b96ea, epic « Contrats —
espace Contrats et formats GraphQL / WSDL »).

Comme les processus et les décisions : `list_documents` liste les contrats et leurs
documents par l'index, sans relire les fichiers. Un contrat déposé n'est pas collecté
dans raw : l'index est le seul moyen de le retrouver par la recherche.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI

from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.contrat_documents import (
    contrat_documents,
    contrat_documents_indexed,
    contrats,
    contrats_indexed,
)
from ossie_studio.mcp_surface.document_type_base import Item, ListQuery
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_contrats_expose import _root
from tests.test_mcp_contrats import _call, space  # noqa: F401

_COMMANDES = """\
cle: CTR-COMMANDES
nom: API des commandes
format: openapi
documents:
  - cle: fonctionnel
    sujet: Ce que fait l'API
  - cle: readme
    sujet: Lisez-moi
    source: depot
    chemin: docs/README.md
"""
_STOCK = "cle: CTR-STOCK\nnom: Stock\nformat: graphql\n"
_FONCTIONNEL = "# Fonctionnel\n\nChaque commande est rejouable : idempotence garantie.\n"
_FILES = {
    "contrats/ctr-commandes/contrat.yaml": _COMMANDES,
    "contrats/ctr-commandes/documents/fonctionnel.md": _FONCTIONNEL,
    "contrats/ctr-stock/contrat.yaml": _STOCK,
}


async def _list(app: FastAPI, space: ApiSpace, document_type: str, **args: Any) -> list[Any]:
    error, body = await _call(app, "list_documents", space, document_type=document_type, **args)
    assert not error, body
    return list(body["documents"])


async def test_la_recherche_retrouve_un_contrat_par_son_nom(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 1 ; la liste rend la clé, le nom, le format et les versions."""
    forge_edit(space, _FILES)
    found = await _list(app, space, "contrat", search="commandes")
    assert [(d["identity"], d["name"]) for d in found] == [
        ({"key": "CTR-COMMANDES"}, "API des commandes")
    ]
    assert (found[0]["format"], found[0]["versions"]) == ("openapi", [])
    assert found[0]["documents"] == ["fonctionnel", "readme"]
    graphql = await _list(app, space, "contrat", filters={"format": "graphql"})
    assert [d["identity"]["key"] for d in graphql] == ["CTR-STOCK"]


async def test_un_mot_d_un_document_redige_retrouve_le_document_et_son_contrat(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 2."""
    forge_edit(space, _FILES)
    found = await _list(app, space, "contrat", search="idempotence")
    assert [d["identity"]["key"] for d in found] == ["CTR-COMMANDES"]
    docs = await _list(app, space, "contrat_document", search="idempotence")
    assert [d["identity"] for d in docs] == [{"key": "CTR-COMMANDES", "document": "fonctionnel"}]
    assert docs[0]["path"] == "contrats/ctr-commandes/documents/fonctionnel.md"
    assert docs[0]["version"] == git_blob_sha(_FONCTIONNEL.encode())


async def test_un_document_marque_depuis_raw_n_apparait_qu_une_fois(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 3 : une seule entrée, sous le contrat qui l'expose, avec sa source et son
    chemin ; son texte reste celui d'un document de raw, il n'est pas indexé ici."""
    forge_edit(space, _FILES)
    docs = await _list(app, space, "contrat_document", search="lisez-moi")
    [readme] = docs
    assert readme["identity"] == {"key": "CTR-COMMANDES", "document": "readme"}
    assert (readme["origin"], readme["source"], readme["chemin"]) == (
        "raw",
        "depot",
        "docs/README.md",
    )
    assert readme["path"] == "sources/depot/raw/docs/docs/README.md"
    assert readme["version"] == git_blob_sha("# Dépôt\n".encode())
    assert await _list(app, space, "contrat_document", search="Dépôt") == []


async def test_un_contrat_supprime_disparait_de_l_index(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Critère 4 : le contrat, et ses documents rédigés avec lui."""
    forge_edit(space, _FILES)
    assert len(await _list(app, space, "contrat")) == 2
    forge_edit(
        space,
        {
            "contrats/ctr-commandes/contrat.yaml": None,
            "contrats/ctr-commandes/documents/fonctionnel.md": None,
        },
    )
    assert [d["identity"]["key"] for d in await _list(app, space, "contrat")] == ["CTR-STOCK"]
    assert await _list(app, space, "contrat", search="idempotence") == []
    assert await _list(app, space, "contrat_document") == []


def _snapshot(root: Path) -> Snapshot:
    """Ce que l'index garde des fichiers de la copie de travail."""
    files = {}
    for file in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = file.relative_to(root).as_posix()
        data = file.read_bytes()
        files[rel] = (git_blob_sha(data), index_file(rel, data).facts)
    return Snapshot((), files)


def _shown(items: list[Item]) -> list[tuple[Any, ...]]:
    return [(i.identity, i.name, i.path, i.summary, i.text) for i in items]


def test_meme_liste_avec_ou_sans_index(tmp_path: Path) -> None:
    """Les listes tirées de l'index rendent exactement celles des fichiers ; la version
    est l'empreinte du fichier (calculée par la liste quand on lit les fichiers)."""
    root = _root(tmp_path)
    for rel, text in _FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    snap = _snapshot(root)
    listers = [(contrats, contrats_indexed), (contrat_documents, contrat_documents_indexed)]
    for on_files, on_index in listers:
        for query in (ListQuery({}, {}), ListQuery({"key": "CTR-COMMANDES"}, {})):
            from_files, from_index = on_files(root, query), on_index(snap, query)
            assert from_files and _shown(from_index) == _shown(from_files)
            assert [i.version for i in from_index] == [
                git_blob_sha((root / i.path).read_bytes()) for i in from_files
            ]
    [commandes, _stock] = contrats(root, ListQuery({}, {}))
    assert commandes.text.endswith("idempotence garantie.\n")
