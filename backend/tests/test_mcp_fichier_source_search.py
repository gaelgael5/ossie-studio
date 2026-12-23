"""Chercher dans le code des sources Git par le MCP (epic dc7f2b03, ticket 69060bdc ;
choix de Gael du 23/12/2026) : `list_documents` sur `fichier_source` avec `filters.text`
(texte littéral) ou `filters.pattern` (expression RE2), sur une source ou sur toutes les
sources Git de l'espace, au commit du clone. Au plus 200 lignes trouvées, 2 lignes de
contexte ; `.git`, les exclusions du manifeste, les binaires et les gros fichiers ne sont
jamais lus.

Même espace et même dépôt de source que `test_mcp_fichier_source.py` (une petite boutique
en ligne)."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from ossie_studio.mcp_surface.source_files import MAX_MATCHES
from tests.space_fixture import ApiSpace
from tests.test_mcp_fichier_source import (  # noqa: F401 — même espace
    AGENT,
    NO_SOURCES,
    _ok,
    _refusal,
    space,
)


def _search(space: ApiSpace, source: str | None = "boutique", **filters: Any) -> dict[str, Any]:  # noqa: F811
    args: dict[str, Any] = {
        "space": space.space_id,
        "document_type": "fichier_source",
        "filters": filters,
    }
    if source is not None:
        args["identity"] = {"source": source}
    return args


def _found(data: dict[str, Any]) -> list[tuple[str, int, str]]:
    return [(d["path"], d["line"], d["text"]) for d in data["documents"]]


async def test_texte_litteral_ligne_et_contexte(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    data = await _ok(app, AGENT, "list_documents", _search(space, text="Commande"))
    assert _found(data) == [
        ("src/commandes/service.py", 1, "class ServiceCommandes:"),
        ("src/commandes/service.py", 5, "        return Commande(total)"),
    ]
    last = data["documents"][1]
    assert last["identity"] == {"source": "boutique", "path": "src/commandes/service.py"}
    assert last["before"] == [
        "        '''Valide le panier puis crée la commande.'''",
        "        total = sum(l.prix for l in panier)",
    ]
    assert last["after"] == []
    assert data["truncated"] is False
    [searched] = data["sources"]
    assert searched["source"] == "boutique" and len(searched["commit"]) == 40
    # Le chemin et la ligne se reprennent tels quels pour lire le fichier.
    read = await _ok(
        app,
        AGENT,
        "read_document",
        {
            "space": space.space_id,
            "document_type": "fichier_source",
            "identity": last["identity"],
            "line_start": last["line"],
            "line_end": last["line"],
        },
    )
    assert read["content"]["text"] == "        return Commande(total)\n"


async def test_sans_la_casse_et_par_expression(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    folded = await _ok(
        app, AGENT, "list_documents", _search(space, text="commande", case="insensitive")
    )
    assert [line for _p, line, _t in _found(folded)] == [1, 3, 5]
    pattern = await _ok(app, AGENT, "list_documents", _search(space, pattern=r"def \w+\(self"))
    assert _found(pattern) == [("src/commandes/service.py", 2, "    def passer(self, panier):")]


async def test_toutes_les_sources_de_l_espace(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Sans source nommée : toutes les sources Git ; celles qui ne se lisent pas sont dites."""
    data = await _ok(app, AGENT, "list_documents", _search(space, None, text="TITRES"))
    assert _found(data) == [("src/catalogue/livres.py", 1, "TITRES = []")]
    assert data["documents"][0]["identity"]["source"] == "boutique"
    assert data["sources_skipped"] == [
        {"source": "entrepot", "reason": "source_not_git"},
        {"source": "neuve", "reason": "source_not_downloaded"},
    ]
    # Une source nommée qui ne se lit pas est refusée.
    refused = await _refusal(app, AGENT, "list_documents", _search(space, "neuve", text="x"))
    assert refused["error"] == "source_not_downloaded"


async def test_rien_de_trouve_et_fichiers_jamais_lus(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    data = await _ok(app, AGENT, "list_documents", _search(space, text="introuvable"))
    assert (data["documents"], data["total"], data["truncated"]) == ([], 0, False)
    # « boutique » est dans le message du commit (`.git`), « généré » dans un fichier exclu
    # par le manifeste, « PNG » dans un binaire : aucun n'est lu.
    for wanted in ("boutique", "généré", "PNG"):
        data = await _ok(app, AGENT, "list_documents", _search(space, text=wanted))
        assert data["documents"] == [], wanted


async def test_plafond_dit_dans_la_reponse(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    data = await _ok(app, AGENT, "list_documents", _search(space, text="x = 1"))
    assert data["total"] == MAX_MATCHES
    assert data["truncated"] is True
    # Dans un répertoire seulement : le gros fichier est hors de `src/commandes`.
    narrowed = await _ok(
        app, AGENT, "list_documents", _search(space, text="x = 1", directory="src/commandes")
    )
    assert (narrowed["total"], narrowed["truncated"]) == (0, False)


async def test_recherches_refusees(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    cases = {
        "source_search_both": {"text": "a", "pattern": "a"},
        "list_filter_invalid": {"text": ""},
        "source_search_pattern_invalid": {"pattern": "(?=a)b"},
        "source_file_path_outside": {"text": "a", "directory": "../autre"},
    }
    for code, filters in cases.items():
        refused = await _refusal(app, AGENT, "list_documents", _search(space, **filters))
        assert refused["error"] == code, (code, refused)
    refused = await _refusal(app, NO_SOURCES, "list_documents", _search(space, text="Commande"))
    assert refused["error"] in ("primitive_forbidden", "forbidden")
