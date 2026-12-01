"""Historique des valeurs d'un objet de cartographie (ticket docflow 173425d1, epic
« Property grid - Historique des valeurs (Git) ») : les changements par propriété,
commit par commit, tirés de l'historique Git du fichier de l'objet."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.model import type_path
from ossie_studio.cartographie.value_history import (
    changes_between,
    history_page,
    touches,
    uncommitted_entry,
    values_of,
)
from ossie_studio.spaces.workdir import FileVersion
from tests.space_fixture import ApiSpace, forge_edit, git, make_api_space

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  criticite:\n    type: integer\n  description:\n    type: string\n"
    "  contact:\n    type: object\n    properties:\n      equipe:\n        type: string\n"
)


def obj(key: str = "A1", **props: Any) -> str:
    lines = [f"cle: {key}", "type: app", "nom: Boutique"]
    if props:
        lines.append("proprietes:")
        for name, value in props.items():
            if isinstance(value, dict):
                lines.append(f"  {name}:")
                lines.extend(f"    {k}: {v}" for k, v in value.items())
            else:
                lines.append(f"  {name}: {value}")
    return "\n".join(lines) + "\n"


# --- Calcul ---------------------------------------------------------------------------------


def test_changements() -> None:
    before = values_of(obj(criticite=2, contact={"equipe": "web"}))
    after = values_of(obj(criticite=3, description="Vente en ligne", contact={"equipe": "data"}))
    assert isinstance(before, dict) and isinstance(after, dict)
    assert changes_between(before, after) == [
        {"chemin": "contact.equipe", "avant": "web", "apres": "data"},
        {"chemin": "criticite", "avant": 2, "apres": 3},
        {"chemin": "description", "apres": "Vente en ligne"},
    ]
    assert changes_between(after, before)[2] == {"chemin": "description", "avant": "Vente en ligne"}
    assert touches("contact.equipe", "contact") and touches("contact", "contact.equipe")
    assert not touches("criticite_x", "criticite")


def _version(n: int, path: str = "cartographie/objets/app/a1.yaml") -> FileVersion:
    return FileVersion(f"sha{n}", f"auteur{n}", f"2026-11-0{n}T10:00:00+00:00", f"c{n}", path)


async def test_page_illisible_mise_en_forme_et_filtre() -> None:
    """Une version illisible : entrée `illisible`, la suivante se compare à la dernière
    lisible ; une mise en forme seule : omise ; `prop` : seuls ses commits et changements."""
    texts = {
        ("sha5", "f"): obj(criticite=4),
        ("sha4", "f"): "cle: [illisible",
        ("sha3", "f"): obj(criticite=3, description="x"),
        ("sha2", "f"): "# mise en forme\n" + obj(criticite=2),
        ("sha1", "f"): obj(criticite=2),
    }
    versions = [_version(n, "f") for n in (5, 4, 3, 2, 1)]

    async def load(specs: list[tuple[str, str]]) -> dict[tuple[str, str], str | None]:
        return {s: texts.get(s) for s in specs}

    entries, following = await history_page(versions, load)
    assert following is None
    assert [e["commit"] for e in entries] == ["sha5", "sha4", "sha3", "sha1"]
    assert entries[0]["changements"] == [
        {"chemin": "criticite", "avant": 3, "apres": 4},
        {"chemin": "description", "avant": "x"},
    ]
    assert entries[1] == {**entries[1], "illisible": True, "changements": []}
    assert {"chemin": "criticite", "apres": 2} in entries[3]["changements"]
    only, _ = await history_page(versions, load, prop="criticite")
    assert [e["commit"] for e in only] == ["sha5", "sha3", "sha1"]
    assert only[0]["changements"] == [{"chemin": "criticite", "avant": 3, "apres": 4}]
    # Pagination : deux entrées, puis la suite.
    first, cursor = await history_page(versions, load, size=2)
    assert [e["commit"] for e in first] == ["sha5", "sha4"] and cursor == 2
    rest, end = await history_page(versions, load, cursor=cursor, size=2)
    assert [e["commit"] for e in rest] == ["sha3", "sha1"] and end is None
    pending = await uncommitted_entry(obj(criticite=5), versions, load)
    assert pending == {
        "non_commitee": True,
        "changements": [{"chemin": "criticite", "avant": 4, "apres": 5}],
    }
    assert await uncommitted_entry(obj(criticite=4), versions, load) is None


# --- Sur un dépôt Git -------------------------------------------------------------------------


def commit_as(space: ApiSpace, author: str, edits: dict[str, str | None]) -> None:
    """Fait avancer la branche sur la forge, commit signé du nom de `author`."""
    clone = space.tmp / f"forge-{uuid.uuid4().hex[:6]}"
    git(
        space.tmp,
        "clone",
        "-q",
        "-b",
        "work/principale",
        space.url.removeprefix("file://"),
        str(clone),
    )
    for rel, text in edits.items():
        target = clone / rel
        if text is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
    git(clone, "add", "-A")
    git(clone, "-c", f"user.name={author}", "commit", "-q", "-m", f"modifié par {author}")
    git(clone, "push", "-q", "origin", "work/principale")


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space, {type_path("app"): APP, "cartographie/objets/app/old.yaml": obj("OLD", criticite=1)}
    )
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Critères 1 à 5 : trois changements par trois personnes, dans l'ordre inverse ;
    `propriete=criticite` ; brouillon en tête ; fichier renommé (clé changée) ; mise en
    forme seule absente."""
    old, new = "cartographie/objets/app/old.yaml", "cartographie/objets/app/a1.yaml"
    commit_as(api_space, "Bruno", {old: None, new: obj(criticite=1)})  # changement de clé
    commit_as(api_space, "Bruno", {new: obj(criticite=2)})
    commit_as(api_space, "Alice", {new: obj(criticite=3)})
    commit_as(api_space, "Chloé", {new: obj(criticite=3, description="Vente en ligne")})
    commit_as(
        api_space,
        "Chloé",
        {new: "# commentaire\n" + obj(criticite=3, description="Vente en ligne")},
    )
    commit_as(api_space, "Alice", {new: obj(criticite=4, description="Vente en ligne")})
    client = api_space.client
    url = f"{api_space.base}/cartographie/objets/app/A1/historique"
    body = (await client.get(url)).json()
    entries = body["entrees"]
    assert [(e["auteur"], e["changements"]) for e in entries[:3]] == [
        ("Alice", [{"chemin": "criticite", "avant": 3, "apres": 4}]),
        ("Chloé", [{"chemin": "description", "apres": "Vente en ligne"}]),
        ("Alice", [{"chemin": "criticite", "avant": 2, "apres": 3}]),
    ]
    assert entries[0]["message"] == "modifié par Alice" and entries[0]["commit"]
    # Le changement de clé (fichier renommé), et l'historique d'avant : la création.
    assert entries[3]["changements"] == [{"chemin": "criticite", "avant": 1, "apres": 2}]
    assert entries[4]["changements"] == [{"chemin": "cle", "avant": "OLD", "apres": "A1"}]
    assert entries[5]["auteur"] == "forge"
    assert {"chemin": "criticite", "apres": 1} in entries[5]["changements"]
    assert body["suivant"] is None
    only = (await client.get(url, params={"propriete": "criticite"})).json()["entrees"]
    assert [c["chemin"] for e in only for c in e["changements"]] == ["criticite"] * len(only)
    assert [e["changements"][0].get("apres") for e in only[:3]] == [4, 3, 2]
    # Une modification enregistrée (brouillon) non publiée : en tête.
    saved = await client.put(
        f"{api_space.base}/cartographie/objets/app/A1",
        json={"name": "Boutique", "properties": {"criticite": 5, "description": "Vente en ligne"}},
    )
    assert saved.status_code == 200, saved.text
    head = (await client.get(url)).json()["entrees"][0]
    assert head == {
        "non_commitee": True,
        "changements": [{"chemin": "criticite", "avant": 4, "apres": 5}],
    }
