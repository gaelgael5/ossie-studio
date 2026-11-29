"""Recherche par l'index (6/6, ticket 3ad04bfc) : modèles, graphiques, règles et processus
de la cartographie listés par l'index des documents, sans relire `cartographie/`."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.diagram import read_diagram
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.mcp_surface import document_reads, document_type_lists
from ossie_studio.mcp_surface.caller import McpCaller
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space

KEY = "models-index-key"
AGENT = "models-index-agent"
TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "document": ("Document", "BusinessObject"),
    "acces": ("Accès", "Access"),
}
OBJECTS = {
    "cartographie/objets/application/app-02.yaml": "cle: APP-02\ntype: application\nnom: Stock\n",
    "cartographie/objets/processus/prc-01.yaml": "cle: PRC-01\ntype: processus\nnom: Encaisser\n",
    "cartographie/objets/document/doc-01.yaml": "cle: DOC-01\ntype: document\nnom: Ticket\n",
    "cartographie/objets/acces/rel-01.yaml": (
        "cle: REL-01\ntype: acces\nsource: PRC-01\ncible: document/DOC-01\nnom: Écrit\n"
    ),
}
VENTE = """\
id: MOD-VENTE
nom: Vente
description: La vente au comptoir.
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/vente.graphique.yaml
documents:
- cartographie/objets/processus/prc-01.yaml
- cartographie/objets/document/doc-01.yaml
- cartographie/objets/acces/rel-01.yaml
elements: [PRC-01, DOC-01]
relationships: [REL-01]
vues:
- id: VUE-1
  nom: Principale
  point_de_vue: layered
  noeuds:
  - {id: N1, element: PRC-01}
  - {id: N2, element: DOC-01}
  connexions:
  - {id: C1, relationship: REL-01, de: N1, vers: N2}
"""
# Des problèmes qui dépendent de toute la cartographie et des autres fichiers.
STOCK = """\
id: MOD-STOCK
nom: Stock
regles: cartographie/regles/maison.rules.yaml
graphique: cartographie/modeles/stock.graphique.yaml
documents:
- cartographie/objets/application/app-02.yaml
- cartographie/objets/application/absent.yaml
elements: [APP-02]
relationships: []
vues: []
"""
# Un chemin de règles qui sort du dossier des règles : jamais ouvert.
DETOUR = VENTE.replace("MOD-VENTE", "MOD-DETOUR").replace(
    "cartographie/regles/standard.rules.yaml",
    "cartographie/regles/../regles/standard.rules.yaml",
)
CARTO = {
    "cartographie/modeles/vente.modele.yaml": VENTE,
    "cartographie/modeles/vente.graphique.yaml": (
        "vues:\n  VUE-1:\n    noeuds:\n      N1: {x: 40, y: 60, l: 120, h: 55}\n"
        "      N9: {x: 0, y: 0, l: 10, h: 10}\n"
    ),
    "cartographie/modeles/stock.modele.yaml": STOCK.replace("\n", "\r\n"),  # fins CRLF
    "cartographie/modeles/detour.modele.yaml": DETOUR,
    "cartographie/modeles/casse.modele.yaml": "id: [ouvert\n",
    "cartographie/modeles/orphelin.graphique.yaml": "vues: {}\n",
    "cartographie/regles/standard.rules.yaml": "lang: fr\n",
    "cartographie/regles/maison.rules.yaml": "lang: fr\nelements:\n- {type: Inconnu}\n",
    "cartographie/regles/casse.rules.yaml": "lang: [ouvert\n",
    "cartographie/processus/prc-vente.bpmn": new_process_xml(
        "PRC-VENTE", "Vente au comptoir", "PRC-01", "processus"
    ),
    "cartographie/processus/prc-stock.bpmn": new_process_xml("PRC-STOCK", "Stock").replace(
        "\n", "\r\n"
    ),
    "cartographie/processus/prc-casse.bpmn": "<pas du xml\n",
    "cartographie/processus/prc-autre.bpmn": "<?xml version='1.0'?>\n<racine/>\n",
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {title}\nx-archimate: {arch}\ntype: object\n"
        )
        for slug, (title, arch) in TYPES.items()
    }
    files.update(OBJECTS)
    files.update(CARTO)
    forge_edit(api_space, files)
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _call(app: FastAPI, token: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(app, token, "list_documents", args)
    if result.is_error:
        return True, json.loads(result.content[0].text)
    data: dict[str, Any] = result.structured_content
    return False, data


def _from_files(monkeypatch: pytest.MonkeyPatch) -> None:
    real = document_reads.resolve_document_type

    def without_index(name: str) -> Any:
        return dataclasses.replace(real(name), index_lister=None)

    monkeypatch.setattr(document_reads, "resolve_document_type", without_index)


def _no_carto_file_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real_text, real_bytes = Path.read_text, Path.read_bytes

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if "/cartographie/" in self.as_posix():
            seen.append(self.as_posix())
        return real_text(self, *args, **kwargs)

    def read_bytes(self: Path) -> bytes:
        if "/cartographie/" in self.as_posix():
            seen.append(self.as_posix())
        return real_bytes(self)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("les fichiers de la cartographie ne doivent pas être lus")

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    for name in ("read_cartographie", "DiskFiles"):
        monkeypatch.setattr(document_type_lists, name, forbidden)
    return seen


CASES: list[tuple[str, dict[str, Any]]] = [
    ("carto_modele", {}),
    ("carto_modele", {"filters": {"contains": "PRC-01"}}),
    ("carto_modele", {"filters": {"contains": "acces/REL-01"}}),
    ("carto_modele", {"filters": {"contains": "application/APP-02"}}),
    ("carto_modele", {"identity": {"slug": "stock"}}),
    ("carto_modele", {"search": "vente"}),
    ("carto_graphique", {}),
    ("carto_regles", {}),
    ("carto_regles", {"search": "maison"}),
    ("processus", {}),
    ("processus", {"filters": {"detail_of": "PRC-01"}}),
    ("processus", {"search": "comptoir"}),
]


@pytest.mark.parametrize(("document_type", "extra"), CASES)
async def test_meme_liste_sans_lire_les_fichiers(
    app: FastAPI,
    space: ApiSpace,
    monkeypatch: pytest.MonkeyPatch,
    document_type: str,
    extra: dict[str, Any],
) -> None:
    """Critères 1 et 2 : la même réponse qu'avec la lecture des fichiers (problèmes des
    modèles compris), sans lire aucun fichier de la cartographie."""
    args = {"space_id": space.space_id, "branch_id": space.branch_id}
    args.update(document_type=document_type, **extra)
    with monkeypatch.context() as files:
        _from_files(files)
        before = await _call(app, KEY, args)
    seen = _no_carto_file_read(monkeypatch)
    after = await _call(app, KEY, args)
    assert after == before
    assert seen == []


async def test_les_listes_rendent_ce_qu_on_attend(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 et non-vacuité : problèmes calculés contre toute la cartographie, fichiers
    illisibles listés comme avant."""
    ids = {"space_id": space.space_id, "branch_id": space.branch_id}

    async def listed(document_type: str) -> dict[str, dict[str, Any]]:
        error, found = await _call(app, KEY, {**ids, "document_type": document_type})
        assert not error, found
        key = "key" if document_type == "processus" else "slug"
        return {d["identity"][key]: d for d in found["documents"]}

    models = await listed("carto_modele")
    assert models["vente"]["readable"] is True and models["vente"]["problems"] == []
    assert models["vente"]["version"]
    codes = {p["code"] for p in models["stock"]["problems"]}
    assert {"model_document_missing", "rules_type_unknown", "graphic_missing"} <= codes
    codes = {p["code"] for p in models["detour"]["problems"]}
    assert {"model_rules_path_invalid", "rules_missing"} <= codes
    assert models["casse"]["readable"] is False
    assert list(await listed("carto_graphique")) == ["vente"]
    assert set(await listed("carto_regles")) == {"casse", "maison", "standard"}
    processes = await listed("processus")
    assert processes["PRC-VENTE"]["detail_of"] == "PRC-01"
    assert processes["PRC-STOCK"]["readable"] is True
    assert processes["PRC-CASSE"]["readable"] is False
    assert processes["PRC-AUTRE"]["readable"] is False


async def test_regles_enregistrees_visibles_tout_de_suite(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : un fichier de règles enregistré dans le brouillon apparaît aussitôt,
    sans passe de validation."""
    await draft_write(app, space, "cartographie/regles/nouvelles.rules.yaml", {"lang": "fr"})
    args = {
        "space_id": space.space_id,
        "branch_id": space.branch_id,
        "document_type": "carto_regles",
        "branch": "draft",
        "identity": {"slug": "nouvelles"},
    }
    error, found = await _call(app, AGENT, args)
    assert not error, found
    assert [d["identity"]["slug"] for d in found["documents"]] == ["nouvelles"]
    assert found["documents"][0]["unpublished"] is True


async def test_processus_ajoute_hors_application(app: FastAPI, space: ApiSpace) -> None:
    """Critère 4 : un processus ajouté par un commit extérieur apparaît à la lecture
    suivante."""
    forge_edit(space, {"cartographie/processus/prc-neuf.bpmn": new_process_xml("PRC-NEUF", "N")})
    ids = {"space_id": space.space_id, "branch_id": space.branch_id}
    error, found = await _call(app, KEY, {**ids, "document_type": "processus"})
    assert not error and "PRC-NEUF" in {d["identity"]["key"] for d in found["documents"]}


def test_un_modele_n_ouvre_pas_de_fichier_hors_du_dossier_des_regles(tmp_path: Path) -> None:
    """Un modèle qui cite des règles par un détour (`..`) ne fait rien ouvrir hors du
    dépôt : le chemin est signalé et compte comme absent."""
    root = tmp_path / "depot"
    (root / "cartographie/regles").mkdir(parents=True)
    (root / "cartographie/modeles").mkdir(parents=True)
    (tmp_path / "secret.rules.yaml").write_text("elements:\n- {type: SECRET}\n")
    detour = "cartographie/regles/../../../secret.rules.yaml"
    model = VENTE.replace("cartographie/regles/standard.rules.yaml", detour)
    (root / "cartographie/modeles/vente.modele.yaml").write_text(model)
    read = read_diagram(root, "vente")
    found = {(p.path, p.code) for p in read.problems}
    assert (detour, "rules_missing") in found
    assert ("cartographie/modeles/vente.modele.yaml", "model_rules_path_invalid") in found
    assert all("SECRET" not in (p.detail or "") for p in read.problems)
