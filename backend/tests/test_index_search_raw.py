"""Recherche par l'index (1/6, ticket 4618ee38) : schémas raw, schémas d'assets,
extensions raw et points d'entrée listés par l'index des documents, sans relire
`raw/` ni `assets/`.

Gael : l'index est « un outil de validation **et un outil de recherche** » ; « tout
mettre dans l'index des documents », pour qu'il n'y ait qu'un seul index à terme.

Raw hors du dépôt de travail (ticket 69c297b7) : les listes des types raw lisent raw
en base. Bascule (ticket 1e5b3664) : les listes « par la lecture des fichiers » ont
disparu avec raw du dépôt ; la référence des comparaisons est la base (`raw_objects`),
et un `raw/` resté dans un dépôt d'avant l'epic ne change rien à la réponse."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.parsers.application import module_key
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.sources import source_actions
from ossie_studio.sources.collect_core import checksum
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.mcp_helpers import call_tool
from tests.raw_helpers import collect_raw, forge_and_collect, raw_in_repo
from tests.space_fixture import ApiSpace, draft_write, forge_edit
from tests.test_mcp_application import AGENT, KEY, PROJECTS, RAW, space  # noqa: F401

ASSETS = "sources/boutique/assets"
API = f"{module_key(PROJECTS['Api'])}.schema.yaml"


def _class(name: str, **props: Any) -> str:
    schema: dict[str, Any] = {
        "$id": f"{name.lower()}.schema.yaml",
        "title": name,
        "type": "object",
        "x-kind": "class",
    }
    if props:
        schema["properties"] = {k: {"type": v} for k, v in props.items()}
    return dump_schema(schema)


# Les ancres choisies : travail humain, dans le dépôt hors de raw (ticket 1e5b3664).
VIEW = f"sources/boutique/views/{module_key(PROJECTS['Api'])}.view.yaml"
BOTTOM = {"side": "bottom", "at": 0.25}
# Les types dont chaque document vient d'un fichier raw, lu en base (`index_raw`).
RAW_TYPES = {"schema_raw", "extension_raw", "point_entree", "vue_module"}


@pytest.fixture
async def boutique(app: FastAPI, space: ApiSpace) -> ApiSpace:  # noqa: F811
    """La source « boutique » de la cartographie applicative, avec des règles de tri,
    des assets (complet, partiel, orphelin), une extension d'asset, une vue de module
    aux ancres choisies et un schéma illisible. Raw en base, et recopié dans le dépôt
    comme le faisait la collecte avant la bascule : un `raw/` resté, que rien ne lit."""
    manifest = SourceManifest(
        slug="boutique",
        label="Boutique",
        type="git",
        connection="gh",
        parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
        triage=[{"target": "object-name", "pattern": "Fant*", "kind": "glob", "label": "fantômes"}],
    )
    application = schema_file(module_key(PROJECTS["Application"]))
    await forge_and_collect(
        app,
        space,
        {
            "sources/boutique/manifest.yaml": dump_manifest(manifest),
            f"{RAW}/client.schema.yaml": _class("Client", id="string", nom="string"),
            f"{RAW}/casse.schema.yaml": "title: [ouvert\n",
            VIEW: dump_schema({"links": {application: {"from": BOTTOM, "to": "auto"}}}),
            f"{ASSETS}/commande.schema.yaml": _class("Commande"),
            f"{ASSETS}/commande.extend.yaml": dump_schema({"object": {"description": "Une."}}),
            f"{ASSETS}/client.schema.yaml": _class("Client", id="string"),
            f"{ASSETS}/fantome.schema.yaml": _class("Fantome"),
        },
    )
    forge_edit(space, _leftover(await _raw(app, space)))
    return space


async def _raw(app: FastAPI, space: ApiSpace) -> dict[str, str]:  # noqa: F811
    """Le raw de l'espace en base, par chemin du dépôt."""
    return {**await raw_in_repo(app, space, "boutique"), **await raw_in_repo(app, space, "vide")}


def _leftover(raw: dict[str, str]) -> dict[str, str]:
    """Le raw resté dans le dépôt, sauf les `.view.yaml` : le type `vue_module` lit
    encore ceux du dépôt (ancres posées à l'écran, `doc_index.service.indexable`) tant
    qu'ils n'ont pas leur dossier."""
    return {p: t for p, t in raw.items() if not p.endswith(".view.yaml")}


def _check_against_database(
    document_type: str, listing: tuple[bool, dict[str, Any]], raw: dict[str, str]
) -> None:
    """Référence « la base » : un document d'un type raw vient d'un fichier de
    `raw_objects` ; un document qui est un fichier entier a la version que la base en
    rend (l'empreinte sha256 de son contenu, ticket 69c297b7). Un point d'entrée a sa
    propre version (celle de l'entrée, pas du fichier)."""
    error, data = listing
    if error or document_type not in RAW_TYPES:
        return
    for doc in data["documents"]:
        assert doc["path"] in raw, doc
        if document_type != "point_entree":
            assert doc["version"] == checksum(raw[doc["path"]].encode("utf-8")), doc


def _ids(api_space: ApiSpace, **extra: Any) -> dict[str, Any]:
    return {"space_id": api_space.space_id, "branch_id": api_space.branch_id, **extra}


async def _call(app: FastAPI, token: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(app, token, "list_documents", args)
    if result.is_error:
        return True, json.loads(result.content[0].text)
    data: dict[str, Any] = result.structured_content
    return False, data


def _no_source_file_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Compte les lectures de fichiers sous `sources/`, et interdit la lecture des
    sources par les fonctions des listes."""
    seen: list[str] = []
    real_text, real_bytes = Path.read_text, Path.read_bytes

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if "/sources/" in self.as_posix():
            seen.append(self.as_posix())
        return real_text(self, *args, **kwargs)

    def read_bytes(self: Path) -> bytes:
        if "/sources/" in self.as_posix():
            seen.append(self.as_posix())
        return real_bytes(self)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("les fichiers des sources ne doivent pas être lus")

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    # Les sources se lisent par le service commun (ticket 29e685a2).
    monkeypatch.setattr(source_actions, "read_entries", forbidden)
    return seen


CASES: list[tuple[str, dict[str, Any]]] = [
    ("schema_raw", {"identity": {"source": "boutique"}}),
    ("schema_raw", {}),
    ("schema_raw", {"identity": {"source": "boutique"}, "filters": {"kind": "module"}}),
    ("schema_raw", {"identity": {"source": "boutique"}, "filters": {"kind": "class"}}),
    ("schema_raw", {"identity": {"source": "boutique"}, "filters": {"module": "Boutique.Api"}}),
    ("schema_raw", {"search": "commande"}),
    ("schema_raw", {"identity": {"source": "inconnue"}}),
    ("schema_raw", {"identity": {"source": "boutique"}, "filters": {"module": "Nope"}}),
    ("extension_raw", {"identity": {"source": "boutique"}}),
    ("extension_raw", {"identity": {"source": "boutique"}, "filters": {"module": "Boutique.Api"}}),
    ("point_entree", {"identity": {"source": "boutique"}}),
    ("point_entree", {}),
    ("point_entree", {"identity": {"source": "boutique"}, "filters": {"module": "Boutique.Api"}}),
    (
        "point_entree",
        {"identity": {"source": "boutique"}, "filters": {"contract_status": "linked"}},
    ),
    ("point_entree", {"identity": {"source": "boutique"}, "filters": {"kind": "http"}}),
    ("schema_asset", {"identity": {"source": "boutique"}}),
    ("schema_asset", {}),
    ("vue_module", {"identity": {"source": "boutique"}}),
    ("vue_module", {}),
    ("vue_module", {"identity": {"source": "boutique", "module": module_key(PROJECTS["Api"])}}),
    ("vue_module", {"identity": {"source": "boutique", "module": "module-inconnu"}}),
]


@pytest.mark.parametrize(("document_type", "extra"), CASES)
async def test_meme_liste_sans_lire_les_fichiers(
    app: FastAPI,
    boutique: ApiSpace,
    monkeypatch: pytest.MonkeyPatch,
    document_type: str,
    extra: dict[str, Any],
) -> None:
    """Critères 1 et 2 : pour chaque type et chaque filtre, la liste se fait sans lire
    aucun fichier des sources. Ticket 1e5b3664 : la référence est la base (les listes
    par la lecture des fichiers ont disparu) ; un `raw/` resté dans le dépôt ne change
    rien à la réponse (refus nommés compris), que rien ne lit plus. Les assets aussi
    (ticket 8e38a05e : rétention et orphelin d'après raw en base)."""
    args = _ids(boutique, document_type=document_type, **extra)
    raw = await _raw(app, boutique)
    with monkeypatch.context() as reads:
        seen = _no_source_file_read(reads)
        with_leftover = await _call(app, KEY, args)
    assert seen == []
    forge_edit(boutique, dict.fromkeys(_leftover(raw)))
    seen = _no_source_file_read(monkeypatch)
    after = await _call(app, KEY, args)
    assert after == with_leftover
    assert seen == []
    _check_against_database(document_type, after, raw)


async def test_les_listes_rendent_ce_qu_on_attend(app: FastAPI, boutique: ApiSpace) -> None:
    """La comparaison porte sur des listes non vides : rétention, règle de tri,
    orphelin, extension, points d'entrée."""
    error, assets = await _call(app, KEY, _ids(boutique, document_type="schema_asset"))
    assert not error
    by_name = {d["identity"]["name"]: d for d in assets["documents"]}
    assert by_name["commande.schema.yaml"]["retained"] == "full"
    assert by_name["client.schema.yaml"]["retained"] == "partial"
    assert by_name["fantome.schema.yaml"]["orphan"] is True
    assert by_name["fantome.schema.yaml"]["excluded_by"] == "fantômes"
    assert all(d["version"] for d in assets["documents"])
    error, points = await _call(app, KEY, _ids(boutique, document_type="point_entree"))
    assert not error and points["total"] == 3
    error, raw = await _call(app, KEY, _ids(boutique, document_type="schema_raw"))
    names = {d["identity"]["name"] for d in raw["documents"]}
    assert "casse.schema.yaml" not in names and API in names
    error, views = await _call(app, KEY, _ids(boutique, document_type="vue_module"))
    assert not error and [d["identity"]["module"] for d in views["documents"]] == [
        module_key(PROJECTS["Api"])
    ]


async def test_objet_collecte_visible_tout_de_suite(app: FastAPI, boutique: ApiSpace) -> None:
    """Critère 3, raw en base (ticket 69c297b7) : un objet apporté par une collecte
    apparaît aussitôt, dans le brouillon comme en vue publiée, sans passe de validation ;
    un schéma écrit à la main sous raw/ dans le brouillon n'est pas lu."""
    await collect_raw(app, boutique, {f"{RAW}/panier.schema.yaml": _class("Panier")})
    await draft_write(
        app, boutique, f"{RAW}/cabas.schema.yaml", {"title": "Cabas", "x-kind": "class"}
    )
    for token, extra in ((AGENT, {"branch": "draft"}), (KEY, {})):
        for search in ("panier", "cabas"):
            args = _ids(boutique, document_type="schema_raw", search=search, **extra)
            error, found = await _call(app, token, args)
            assert not error, found
            names = [d["identity"]["name"] for d in found["documents"]]
            assert names == (["panier.schema.yaml"] if search == "panier" else [])
            assert all("unpublished" not in d for d in found["documents"])


async def test_fichier_ajoute_hors_application(app: FastAPI, boutique: ApiSpace) -> None:
    """Critère 4, raw en base (ticket 69c297b7) : un schéma ajouté sous raw/ par un
    commit extérieur n'est pas lu ; la collecte qui l'apporte le fait apparaître à la
    lecture suivante."""
    args = _ids(boutique, document_type="schema_raw", search="livraison")
    forge_edit(boutique, {f"{RAW}/livraison.schema.yaml": _class("Livraison")})
    assert (await _call(app, KEY, args))[1]["total"] == 0
    await collect_raw(app, boutique, {f"{RAW}/livraison.schema.yaml": _class("Livraison")})
    error, found = await _call(app, KEY, args)
    assert not error and [d["identity"]["name"] for d in found["documents"]] == [
        "livraison.schema.yaml"
    ]
