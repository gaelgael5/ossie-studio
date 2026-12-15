"""Import de la cartographie : une relation dont la source ou la cible change est
remplacée (ticket 91d9830f).

Décision de Gael (11 décembre 2026) : « Remplacer le flux » — puisque le fichier fait foi,
la relation prend les bouts de la ligne sous la même clé. Une relation encore utilisée
(dessinée dans un modèle, citée par une autre relation) est gardée et la ligne est en
erreur, avec un message qui dit quel bout change, d'où à où, et ce qui l'utilise. Les
numéros de critère sont ceux du ticket ; le critère 5 (agent) est dans
`test_mcp_document_writes.py`.

Ticket 976a3dc3 (fin du fichier) : la personne peut forcer ces lignes, une par une ou
toutes ; les modèles ne sont pas touchés et signalent le trait incohérent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from jsonschema import Draft202012Validator

from ossie_studio.cartographie.diagram import contract_schema
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FLUX_TEMPLATE = '{"cle": $.cle, "nom": $.nom, "source": $.source, "cible": $.cible}'
FLUX_DIR = "cartographie/objets/flux"
# FLX-0102 est dessinée dans le modèle Virements ; FLX-0103 est citée par l'association
# ASSO-1 ; FLX-0101 n'est utilisée nulle part.
MODEL = """\
id: MOD-VIREMENTS
nom: Virements
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/virements.graphique.yaml
documents:
- cartographie/objets/application/paie.yaml
- cartographie/objets/application/treso.yaml
- cartographie/objets/flux/flx-0102.yaml
elements: [PAIE, TRESO]
relationships: [FLX-0102]
vues:
- id: VUE-1
  nom: Vue
  noeuds:
  - {id: N1, element: PAIE}
  - {id: N2, element: TRESO}
  connexions:
  - {id: C1, relationship: FLX-0102, de: N1, vers: N2}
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
        f"{FLUX_DIR}/flx-0101.yaml": _flux(
            "FLX-0101", "PAIE", "TRESO", "tags:\n- critique\nlocked: true\n"
        ),
        # Bouts écrits en clés seules (forme d'avant) : ils valent application/PAIE et
        # application/TRESO (critère 4).
        f"{FLUX_DIR}/flx-0102.yaml": (
            "cle: FLX-0102\ntype: flux\nnom: Flux FLX-0102\nsource: PAIE\ncible: TRESO\n"
        ),
        f"{FLUX_DIR}/flx-0103.yaml": _flux("FLX-0103", "PAIE", "TRESO"),
        "cartographie/objets/association/asso-1.yaml": (
            "cle: ASSO-1\ntype: association\nnom: Note\nsource: application/CRM\n"
            "cible: flux/FLX-0103\n"
        ),
        "cartographie/regles/standard.rules.yaml": "lang: fr\n",
        "cartographie/modeles/virements.modele.yaml": MODEL,
        "cartographie/modeles/virements.graphique.yaml": GRAPHIC,
    }
    for key in ("PAIE", "TRESO", "CRM", "CAISSE"):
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


async def _trial(space: ApiSpace, content: bytes, force: list[str] | None = None) -> dict[str, Any]:
    answer = await space.client.put(
        _url(space, "/fichier/exemple"), files={"file": ("f.csv", content, "text/csv")}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = {"template": FLUX_TEMPLATE}
    if force is not None:
        body["force"] = force
    answer = await space.client.post(_url(space, "/fichier/essai"), json=body)
    assert answer.status_code == 200, answer.text
    report: dict[str, Any] = answer.json()
    return report


async def _import(space: ApiSpace, content: bytes, force: list[str] | None = None) -> Any:
    data: dict[str, Any] = {"mode": "merge"}
    if force is not None:
        data["force"] = force
    return await space.client.post(
        _url(space, "/fichier/import"),
        data=data,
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
    """Critère 1 : la cible de FLX-0101 passe de application/TRESO à application/CRM ;
    relation non utilisée. À l'essai, comptée « remplacée » (pas « modifiée ») ; à
    l'import, la relation a la nouvelle cible et garde sa clé, ses tags et son verrou.
    Condition d'arrêt du ticket : l'historique Git voit une modification du même fichier,
    pas une suppression suivie d'une création."""
    content = _csv("FLX-0101;Flux FLX-0101;application/PAIE;application/CRM")
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["modified"], trial["errors"]) == (1, 0, 0)
    [difference] = [d for d in trial["differences"] if d["kind"] != "kept"]
    assert (difference["key"], difference["kind"]) == ("FLX-0101", "replaced")
    assert difference["changes"] == [
        {"property": "cible", "before": "application/TRESO", "after": "application/CRM"}
    ]
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    assert (done.json()["replaced"], done.json()["modified"]) == (1, 0)
    relation = await _relation(space, "FLX-0101")
    assert (relation["key"], relation["source"], relation["target"]) == (
        "FLX-0101",
        "application/PAIE",
        "application/CRM",
    )
    assert "tags:\n- critique\n" in relation["yaml"]
    assert "locked: true" in relation["yaml"]
    assert await _draft_states(app, FLUX_DIR) == [(f"{FLUX_DIR}/flx-0101.yaml", "modified")]
    # Le journal de l'exécution compte la ligne remplacée.
    run = await space.client.get(_url(space, f"/fichier/executions/{done.json()['run_id']}"))
    assert run.json()["counts"]["replaced"] == 1


async def test_cible_changee_relation_dessinee_dans_un_modele(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 2 : FLX-0102 est dessinée dans le modèle Virements. La ligne est en
    erreur ; le message nomme le bout, l'ancienne et la nouvelle valeur, et le modèle ;
    la relation n'est pas modifiée, même avec la stratégie « tous les absents »."""
    strategy = await space.client.put(_url(space, "/fichier/suppression"), json={"deletion": "all"})
    assert strategy.status_code == 200, strategy.text
    content = _csv(
        "FLX-0102;Flux FLX-0102;PAIE;CRM",
        # Une ligne valide, pour que l'import (partiel) s'applique.
        "FLX-0101;Flux FLX-0101;PAIE;TRESO",
        "FLX-0103;Flux FLX-0103;PAIE;TRESO",
    )
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["errors"]) == (0, 1)
    [error] = trial["error_details"]
    assert (error["where"], error["code"], error["field"], error["key"]) == (
        "ligne 2",
        "import_relation_ends_in_use",
        "cible",
        "FLX-0102",
    )
    # Message du ticket 976a3dc3 : ce qui change, pourquoi l'import s'arrête, comment forcer.
    assert error["message"] == (
        "Le fichier déplace la cible de FLX-0102 de application/TRESO vers application/CRM. "
        "L'import ne la remplace pas : elle est dessinée dans le modèle Virements, dont le "
        "trait relie encore l'ancienne cible. Cochez « forcer » pour la remplacer quand "
        "même : les modèles garderont l'ancien trait, à corriger à la main."
    )
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    assert done.json()["deleted"] == 0
    relation = await _relation(space, "FLX-0102")
    assert (relation["source"], relation["target"]) == ("application/PAIE", "application/TRESO")
    assert all(path != f"{FLUX_DIR}/flx-0102.yaml" for path, _s in await _draft_states(app, ""))


async def test_source_changee_relation_utilisee(space: ApiSpace) -> None:
    """Critère 3 : seule la source change ; le message nomme la source. Une relation
    citée par une autre relation est retenue comme une relation dessinée."""
    trial = await _trial(
        space,
        _csv(
            "FLX-0102;Flux FLX-0102;application/CAISSE;application/TRESO",
            "FLX-0103;Flux FLX-0103;CAISSE;TRESO",
        ),
    )
    assert (trial["replaced"], trial["errors"]) == (0, 2)
    messages = {e["key"]: (e["field"], e["message"]) for e in trial["error_details"]}
    assert messages == {
        "FLX-0102": (
            "source",
            "Le fichier déplace la source de FLX-0102 de application/PAIE vers "
            "application/CAISSE. L'import ne la remplace pas : elle est dessinée dans le "
            "modèle Virements, dont le trait relie encore l'ancienne source. Cochez "
            "« forcer » pour la remplacer quand même : les modèles garderont l'ancien "
            "trait, à corriger à la main.",
        ),
        "FLX-0103": (
            "source",
            "Le fichier déplace la source de FLX-0103 de application/PAIE vers "
            "application/CAISSE. L'import ne la remplace pas : elle est citée par la "
            "relation association/ASSO-1. Cochez « forcer » pour la remplacer quand même : "
            "la citation vise sa clé et reste valide.",
        ),
    }


async def test_source_seule_changee_relation_non_utilisee_remplacee(space: ApiSpace) -> None:
    """Critère 3, relation non utilisée : seule la source change, la relation est
    remplacée (la source suit, la cible reste)."""
    content = _csv("FLX-0101;Flux FLX-0101;CAISSE;TRESO")
    trial = await _trial(space, content)
    assert (trial["replaced"], trial["errors"]) == (1, 0)
    assert trial["differences"][0]["changes"] == [
        {"property": "source", "before": "application/PAIE", "after": "application/CAISSE"}
    ]
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    relation = await _relation(space, "FLX-0101")
    assert (relation["source"], relation["target"]) == ("application/CAISSE", "application/TRESO")


async def test_memes_bouts_mise_a_jour_comme_avant(space: ApiSpace) -> None:
    """Critère 4 : mêmes bouts, nom changé : « modifiée », pas « remplacée », même pour une
    relation dessinée. Le fichier de FLX-0102 écrit ses bouts en clés seules, la ligne en
    `type/CLÉ` : comparés résolus, ils sont les mêmes."""
    content = _csv("FLX-0102;Nouveau nom;application/PAIE;application/TRESO")
    trial = await _trial(space, content)
    assert (trial["modified"], trial["replaced"], trial["errors"]) == (1, 0, 0)
    assert trial["differences"][0]["kind"] == "modified"
    done = await _import(space, content)
    assert done.status_code == 200, done.text
    relation = await _relation(space, "FLX-0102")
    assert (relation["name"], relation["target"]) == ("Nouveau nom", "application/TRESO")


async def test_nouvelle_cible_inexistante_refusee(space: ApiSpace) -> None:
    """Une relation remplacée passe les vérifications d'une création : une nouvelle cible
    qui n'existe pas est refusée comme pour une nouvelle relation."""
    trial = await _trial(space, _csv("FLX-0101;Flux FLX-0101;PAIE;application/ABSENTE"))
    assert (trial["replaced"], trial["errors"]) == (0, 1)
    [error] = trial["error_details"]
    assert (error["code"], error["field"]) == ("carto_object_invalid", "$.cible")
    assert "ABSENTE n'existe ni dans l'espace" in error["message"]


# --- Forcer ligne par ligne (ticket 976a3dc3) -------------------------------------------
#
# Gael, 14/12/2026 : « quand c'est un import il faut plutôt demander si on veut forcer la
# modification » ; « La relation change, les modèles gardent l'ancien trait et le
# signalent comme incohérent à l'ouverture, à corriger à la main. Les validations à la
# publication sont là pour corriger. »

MODEL_FILES = "cartographie/modeles/"
MODEL_FILE = "cartographie/modeles/virements.modele.yaml"
# FLX-0102 (dessinée dans Virements) et FLX-0103 (citée par ASSO-1) changent de cible ;
# FLX-0101, inchangée, garde l'import partiel possible quand les deux sont en erreur.
CONFLICTS = _csv(
    "FLX-0102;Flux FLX-0102;PAIE;CRM",
    "FLX-0103;Flux FLX-0103;PAIE;CRM",
    "FLX-0101;Flux FLX-0101;PAIE;TRESO",
)


def _forceable(report: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [(line["where"], line["key"], line["forced"]) for line in report["forceable_lines"]]


async def _hydrated(space: ApiSpace) -> dict[str, Any]:
    answer = await space.client.get(f"{space.base}/cartographie/modeles/virements/hydrate")
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


async def _validation(space: ApiSpace) -> list[dict[str, Any]]:
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    entries: list[dict[str, Any]] = log["entries"]
    return entries


async def test_sans_case_cochee_rien_n_est_force(space: ApiSpace) -> None:
    """Critère 1 : sans case cochée, les deux lignes restent en erreur, listées comme
    forçables, et l'import ne remplace rien."""
    trial = await _trial(space, CONFLICTS)
    assert (trial["replaced"], trial["errors"], trial["forced"]) == (0, 2, 0)
    assert _forceable(trial) == [("ligne 2", "FLX-0102", False), ("ligne 3", "FLX-0103", False)]
    done = await _import(space, CONFLICTS)
    assert done.status_code == 200, done.text
    for key in ("FLX-0102", "FLX-0103"):
        assert (await _relation(space, key))["target"] == "application/TRESO"


async def test_une_case_cochee_sur_deux(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : FLX-0102 forcée, FLX-0103 non. L'essai compte une remplacée et une
    erreur, et garde la ligne forcée dans la liste, cochée ; l'import remplace la ligne
    cochée et garde l'autre. Critère 4 : le fichier du modèle n'a pas changé, le modèle
    s'ouvre et nomme le trait incohérent, et la publication le signale (CRM n'est pas dans
    le modèle)."""
    trial = await _trial(space, CONFLICTS, force=["FLX-0102"])
    assert (trial["replaced"], trial["errors"], trial["forced"]) == (1, 1, 1)
    assert _forceable(trial) == [("ligne 2", "FLX-0102", True), ("ligne 3", "FLX-0103", False)]
    [replaced] = [d for d in trial["differences"] if d["kind"] == "replaced"]
    assert replaced["key"] == "FLX-0102"
    done = await _import(space, CONFLICTS, force=["FLX-0102"])
    assert done.status_code == 200, done.text
    assert (done.json()["replaced"], done.json()["errors"]) == (1, 1)
    # Le journal de l'exécution compte la relation forcée.
    run = await space.client.get(_url(space, f"/fichier/executions/{done.json()['run_id']}"))
    assert run.json()["counts"]["forced"] == 1
    assert (await _relation(space, "FLX-0102"))["target"] == "application/CRM"
    assert (await _relation(space, "FLX-0103"))["target"] == "application/TRESO"
    assert await _draft_states(app, MODEL_FILES) == []
    hydrated = await _hydrated(space)
    assert hydrated["disparus"] == [
        {
            "cle": "FLX-0102",
            "type": "flux",
            "relation": True,
            "cause": "bouts",
            "source": "application/PAIE",
            "cible": "application/CRM",
            "dessine": True,
        }
    ]
    # Le trait est transmis entre ses anciens nœuds : le composant l'accepte.
    [drawn] = [d["data"] for d in hydrated["documents"] if d["data"]["cle"] == "FLX-0102"]
    assert (drawn["source"], drawn["cible"]) == ("PAIE", "TRESO")
    hydrated.pop("disparus")
    errors = [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)]
    assert errors == []
    found = [(e["path"], e["level"]) for e in await _validation(space)
             if e["message_code"] == "model_relation_end_not_retained"]  # fmt: skip
    assert found == [(MODEL_FILE, "error")]


async def test_tout_forcer(space: ApiSpace) -> None:
    """Critère 3 : « Tout forcer » envoie les deux clés ; les deux lignes sont remplacées.
    Critère 5 : ASSO-1, qui cite FLX-0103 par sa clé, reste valide."""
    trial = await _trial(space, CONFLICTS, force=["FLX-0102", "FLX-0103"])
    assert (trial["replaced"], trial["errors"], trial["forced"]) == (2, 0, 2)
    done = await _import(space, CONFLICTS, force=["FLX-0102", "FLX-0103"])
    assert done.status_code == 200, done.text
    assert done.json()["replaced"] == 2
    for key in ("FLX-0102", "FLX-0103"):
        assert (await _relation(space, key))["target"] == "application/CRM"
    association = await space.client.get(f"{space.base}/cartographie/objets/association/ASSO-1")
    assert association.status_code == 200, association.text
    assert association.json()["target"] == "flux/FLX-0103"
    asso = "cartographie/objets/association/asso-1.yaml"
    assert [e for e in await _validation(space) if e["path"] == asso] == []


async def test_trait_entre_des_bouts_echanges(app: FastAPI, space: ApiSpace) -> None:
    """Critère 4, nouveaux bouts tous deux dans le modèle : la source et la cible de
    FLX-0102 sont échangées. Aucun bout n'échappe au modèle, mais le trait relie encore
    PAIE à TRESO : le modèle s'ouvre en le nommant, et la publication le signale."""
    done = await _import(space, _csv("FLX-0102;Flux FLX-0102;TRESO;PAIE"), force=["FLX-0102"])
    assert done.status_code == 200, done.text
    relation = await _relation(space, "FLX-0102")
    assert (relation["source"], relation["target"]) == ("application/TRESO", "application/PAIE")
    assert await _draft_states(app, MODEL_FILES) == []
    hydrated = await _hydrated(space)
    assert [(d["cle"], d["cause"]) for d in hydrated["disparus"]] == [("FLX-0102", "bouts")]
    found = [(e["path"], e["level"]) for e in await _validation(space)
             if e["message_code"] == "model_connection_relation_ends"]  # fmt: skip
    assert found == [(MODEL_FILE, "error")]


async def test_la_fiche_ne_force_rien(space: ApiSpace) -> None:
    """Critère 6 : la fiche ne reçoit ni bouts ni forçage ; une demande qui en porte est
    refusée et la relation ne bouge pas (l'agent : `test_mcp_document_writes.py`)."""
    answer = await space.client.put(
        f"{space.base}/cartographie/objets/flux/FLX-0102",
        json={"name": "Flux FLX-0102", "target": "application/CRM", "force": ["FLX-0102"]},
    )
    assert answer.status_code == 422, answer.text
    assert (await _relation(space, "FLX-0102"))["target"] == "application/TRESO"


async def test_enregistrer_le_modele_puis_retirer_le_trait_incoherent(space: ApiSpace) -> None:
    """Critère 4, la correction à la main : enregistré tel quel, le modèle est refusé et
    le refus nomme la relation aux bouts changés ; « Retirer les éléments disparus » la
    retire du modèle (pas de la cartographie), et le modèle s'enregistre."""
    done = await _import(space, _csv("FLX-0102;Flux FLX-0102;TRESO;PAIE"), force=["FLX-0102"])
    assert done.status_code == 200, done.text
    hydrated = await _hydrated(space)
    hydrated.pop("disparus")
    modele = {
        k: v for k, v in hydrated.items() if k not in ("types", "regles", "graphique", "documents")
    }
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    body = {"modele": modele, "graphique": hydrated["graphique"]["data"], "nouvellesRelations": []}
    url = f"{space.base}/cartographie/modeles/virements"
    refused = await space.client.put(url, json=body)
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_model_invalid")
    gone = refused.json()["error_args"]["disparus"]
    assert [(d["cle"], d["cause"]) for d in gone] == [("FLX-0102", "bouts")]
    saved = await space.client.put(url, json={**body, "retirer_disparus": True})
    assert saved.status_code == 200, saved.text
    again = await _hydrated(space)
    assert "disparus" not in again
    assert "FLX-0102" not in again.get("relationships", [])
    assert (await _relation(space, "FLX-0102"))["source"] == "application/TRESO"
