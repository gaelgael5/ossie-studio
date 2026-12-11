"""Import de la cartographie : une relation dont la source ou la cible change est
remplacée (ticket 91d9830f).

Décision de Gael (11 décembre 2026) : « Remplacer le flux » — puisque le fichier fait foi,
la relation prend les bouts de la ligne sous la même clé. Une relation encore utilisée
(dessinée dans un modèle, citée par une autre relation) est gardée et la ligne est en
erreur, avec un message qui dit quel bout change, d'où à où, et ce qui l'utilise. Les
numéros de critère sont ceux du ticket ; le critère 5 (agent) est dans
`test_mcp_document_writes.py`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FLUX_TEMPLATE = '{"cle": $.cle, "nom": $.nom, "source": $.source, "cible": $.cible}'
FLUX_DIR = "cartographie/objets/flux"
# CR2-3752 est dessinée dans le modèle Paiements ; CR2-3753 est citée par l'association
# ASSO-1 ; CR2-3751 n'est utilisée nulle part.
MODEL = """\
id: MOD-PAIEMENTS
nom: Paiements
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/paiements.graphique.yaml
documents:
- cartographie/objets/application/paie.yaml
- cartographie/objets/application/sage.yaml
- cartographie/objets/flux/cr2-3752.yaml
elements: [PAIE, SAGE]
relationships: [CR2-3752]
vues:
- id: VUE-1
  nom: Vue
  noeuds:
  - {id: N1, element: PAIE}
  - {id: N2, element: SAGE}
  connexions:
  - {id: C1, relationship: CR2-3752, de: N1, vers: N2}
"""
GRAPHIC = """\
vues:
  VUE-1:
    noeuds:
      N1: {x: 40, y: 60, l: 200, h: 80}
      N2: {relatif: N1, dx: 300, dy: 0}
"""


def _flux(key: str, source: str, target: str, extra: str = "") -> str:
    return (
        f"cle: {key}\ntype: flux\nnom: Flux {key}\nsource: application/{source}\n"
        f"cible: application/{target}\n{extra}"
    )


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {
        "cartographie/types/application.schema.yaml": (
            "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        ),
        "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
        "cartographie/types/association.schema.yaml": (
            "title: Association\nx-archimate: Association\ntype: object\n"
        ),
        # Tags gouvernés et verrou posés à la main : un remplacement les garde.
        f"{FLUX_DIR}/cr2-3751.yaml": _flux(
            "CR2-3751", "PAIE", "SAGE", "tags:\n- critique\nlocked: true\n"
        ),
        # Bouts écrits en clés seules (forme d'avant) : ils valent application/PAIE et
        # application/SAGE (critère 4).
        f"{FLUX_DIR}/cr2-3752.yaml": (
            "cle: CR2-3752\ntype: flux\nnom: Flux CR2-3752\nsource: PAIE\ncible: SAGE\n"
        ),
        f"{FLUX_DIR}/cr2-3753.yaml": _flux("CR2-3753", "PAIE", "SAGE"),
        "cartographie/objets/association/asso-1.yaml": (
            "cle: ASSO-1\ntype: association\nnom: Note\nsource: application/CRM\n"
            "cible: flux/CR2-3753\n"
        ),
        "cartographie/regles/standard.rules.yaml": "lang: fr\n",
        "cartographie/modeles/paiements.modele.yaml": MODEL,
        "cartographie/modeles/paiements.graphique.yaml": GRAPHIC,
    }
    for key in ("PAIE", "SAGE", "CRM", "PARCEL21"):
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {key}\n"
        )
    forge_edit(space, files)
    created = await space.client.post(
        _url(space), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        _url(space, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    saved = await space.client.put(
        _url(space, "/fichier/template"), json={"template": FLUX_TEMPLATE}
    )
    assert saved.json()["template_problems"] == []
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/types/flux/imports{rest}"


def _csv(*rows: str) -> bytes:
    return ("cle;nom;source;cible\n" + "\n".join(rows) + "\n").encode()


async def _trial(space: ApiSpace, content: bytes) -> dict[str, Any]:
    answer = await space.client.put(
        _url(space, "/fichier/exemple"), files={"file": ("f.csv", content, "text/csv")}
    )
    assert answer.status_code == 200, answer.text
    answer = await space.client.post(
        _url(space, "/fichier/essai"), json={"template": FLUX_TEMPLATE}
    )
    assert answer.status_code == 200, answer.text
    report: dict[str, Any] = answer.json()
    return report


async def _import(space: ApiSpace, content: bytes) -> Any:
    return await space.client.post(
        _url(space, "/fichier/import"),
        data={"mode": "merge"},
        files={"file": ("f.csv", content, "text/csv")},
    )


async def _relation(space: ApiSpace, key: str) -> dict[str, Any]:
    answer = await space.client.get(f"{space.base}/cartographie/objets/flux/{key}")
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


async def _draft_states(app: FastAPI, prefix: str) -> list[tuple[str, str]]:
    """(chemin, état) des fichiers du brouillon sous `prefix` : ce que la publication
    portera dans l'historique Git (créé, modifié, supprimé)."""
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT path, base_blob IS NULL AS created, content IS NULL AS deleted "
            "FROM draft_objects WHERE path LIKE $1 ORDER BY path",
            f"{prefix}%",
        )
    return [
        (r["path"], "deleted" if r["deleted"] else "created" if r["created"] else "modified")
        for r in rows
    ]


async def test_cible_changee_relation_non_utilisee_remplacee(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : la cible de CR2-3751 passe de application/SAGE à application/CRM ;
    relation non utilisée. À l'essai, comptée « remplacée » (pas « modifiée ») ; à
    l'import, la relation a la nouvelle cible et garde sa clé, ses tags et son verrou.
    Condition d'arrêt du ticket : l'historique Git voit une modification du même fichier,
    pas une suppression suivie d'une création."""
    content = _csv("CR2-3751;Flux CR2-3751;application/PAIE;application/CRM")
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["modified"], trial["errors"]) == (1, 0, 0)
    [difference] = [d for d in trial["differences"] if d["kind"] != "kept"]
    assert (difference["key"], difference["kind"]) == ("CR2-3751", "replaced")
    assert difference["changes"] == [
        {"property": "cible", "before": "application/SAGE", "after": "application/CRM"}
    ]
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    assert (done.json()["replaced"], done.json()["modified"]) == (1, 0)
    relation = await _relation(space, "CR2-3751")
    assert (relation["key"], relation["source"], relation["target"]) == (
        "CR2-3751",
        "application/PAIE",
        "application/CRM",
    )
    assert "tags:\n- critique\n" in relation["yaml"]
    assert "locked: true" in relation["yaml"]
    assert await _draft_states(app, FLUX_DIR) == [(f"{FLUX_DIR}/cr2-3751.yaml", "modified")]
    # Le journal de l'exécution compte la ligne remplacée.
    run = await space.client.get(_url(space, f"/fichier/executions/{done.json()['run_id']}"))
    assert run.json()["counts"]["replaced"] == 1


async def test_cible_changee_relation_dessinee_dans_un_modele(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 2 : CR2-3752 est dessinée dans le modèle Paiements. La ligne est en
    erreur ; le message nomme le bout, l'ancienne et la nouvelle valeur, et le modèle ;
    la relation n'est pas modifiée, même avec la stratégie « tous les absents »."""
    strategy = await space.client.put(_url(space, "/fichier/suppression"), json={"deletion": "all"})
    assert strategy.status_code == 200, strategy.text
    content = _csv(
        "CR2-3752;Flux CR2-3752;PAIE;CRM",
        # Une ligne valide, pour que l'import (partiel) s'applique.
        "CR2-3751;Flux CR2-3751;PAIE;SAGE",
        "CR2-3753;Flux CR2-3753;PAIE;SAGE",
    )
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["errors"]) == (0, 1)
    [error] = trial["error_details"]
    assert (error["where"], error["code"], error["field"], error["key"]) == (
        "ligne 2",
        "import_relation_ends_in_use",
        "cible",
        "CR2-3752",
    )
    assert error["message"] == (
        "CR2-3752 : cible actuelle application/SAGE, le fichier donne application/CRM ; "
        "dessinée dans le modèle Paiements. Relation encore utilisée : elle n'est pas "
        "remplacée."
    )
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    assert done.json()["deleted"] == 0
    relation = await _relation(space, "CR2-3752")
    assert (relation["source"], relation["target"]) == ("application/PAIE", "application/SAGE")
    assert all(path != f"{FLUX_DIR}/cr2-3752.yaml" for path, _s in await _draft_states(app, ""))


async def test_source_changee_relation_utilisee(space: ApiSpace) -> None:
    """Critère 3 : seule la source change ; le message nomme la source. Une relation
    citée par une autre relation est retenue comme une relation dessinée."""
    trial = await _trial(
        space,
        _csv(
            "CR2-3752;Flux CR2-3752;application/PARCEL21;application/SAGE",
            "CR2-3753;Flux CR2-3753;PARCEL21;SAGE",
        ),
    )
    assert (trial["replaced"], trial["errors"]) == (0, 2)
    messages = {e["key"]: (e["field"], e["message"]) for e in trial["error_details"]}
    assert messages == {
        "CR2-3752": (
            "source",
            "CR2-3752 : source actuelle application/PAIE, le fichier donne "
            "application/PARCEL21 ; dessinée dans le modèle Paiements. Relation encore "
            "utilisée : elle n'est pas remplacée.",
        ),
        "CR2-3753": (
            "source",
            "CR2-3753 : source actuelle application/PAIE, le fichier donne "
            "application/PARCEL21 ; citée par la relation association/ASSO-1. Relation "
            "encore utilisée : elle n'est pas remplacée.",
        ),
    }


async def test_source_seule_changee_relation_non_utilisee_remplacee(space: ApiSpace) -> None:
    """Critère 3, relation non utilisée : seule la source change, la relation est
    remplacée (la source suit, la cible reste)."""
    content = _csv("CR2-3751;Flux CR2-3751;PARCEL21;SAGE")
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["errors"]) == (1, 0)
    assert trial["differences"][0]["changes"] == [
        {"property": "source", "before": "application/PAIE", "after": "application/PARCEL21"}
    ]
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    relation = await _relation(space, "CR2-3751")
    assert (relation["source"], relation["target"]) == ("application/PARCEL21", "application/SAGE")


async def test_memes_bouts_mise_a_jour_comme_avant(space: ApiSpace) -> None:
    """Critère 4 : mêmes bouts, nom changé : « modifiée », pas « remplacée », même pour une
    relation dessinée. Le fichier de CR2-3752 écrit ses bouts en clés seules, la ligne en
    `type/CLÉ` : comparés résolus, ils sont les mêmes."""
    content = _csv("CR2-3752;Nouveau nom;application/PAIE;application/SAGE")
    trial = await _trial(space, content)
    assert (trial["modified"], trial["replaced"], trial["errors"]) == (1, 0, 0)
    assert trial["differences"][0]["kind"] == "modified"
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    relation = await _relation(space, "CR2-3752")
    assert (relation["name"], relation["target"]) == ("Nouveau nom", "application/SAGE")


async def test_nouvelle_cible_inexistante_refusee(space: ApiSpace) -> None:
    """Une relation remplacée passe les vérifications d'une création : une nouvelle cible
    qui n'existe pas est refusée comme pour une nouvelle relation."""
    trial = await _trial(space, _csv("CR2-3751;Flux CR2-3751;PAIE;application/ABSENTE"))
    assert (trial["replaced"], trial["errors"]) == (0, 1)
    [error] = trial["error_details"]
    assert (error["code"], error["field"]) == ("carto_object_invalid", "$.cible")
    assert "ABSENTE n'existe ni dans l'espace" in error["message"]
