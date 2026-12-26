"""Défaut D7 (campagne du 24/12/2026) : un fichier de séquence, de processus, de
décision ou de modèle au nom qui ne donne pas de clé valide faisait répondre 500 à toute
la liste de son genre, et parfois à la fiche de chaque objet (`Commande.mmd`). Il est
désormais écarté des lectures, et la validation le nomme (`file_name_invalid`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import cartographie_decisions as dec_api
from ossie_studio.api import cartographie_models as model_api
from ossie_studio.api import cartographie_processes as proc_api
from ossie_studio.api import cartographie_sequences as seq_api
from ossie_studio.cartographie.decision import decisions_detailing_described
from ossie_studio.cartographie.diagram import read_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.process import processes_detailing_described
from ossie_studio.cartographie.sequence import (
    read_sequence,
    sequences_citing_described,
    sequences_detailing_described,
)
from ossie_studio.doc_index.rules import CartoRule
from ossie_studio.drafts.validation import run_rules
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

MMD = "sequenceDiagram\n    participant A\n    participant B\n    A->>B: salut\n"
BPMN = '<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"/>'
DMN = '<?xml version="1.0"?><definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/"/>'
MODEL = "id: x\n"

SEQ = "cartographie/sequences"
PROC = "cartographie/processus"
DEC = "cartographie/decisions"
MOD = "cartographie/modeles"


def _put(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)


def _misnamed(root: Path) -> set[str]:
    return {f.path for f in run_rules(root, [CartoRule()]) if f.message_code == "file_name_invalid"}


@pytest.mark.parametrize(
    "name", ["flux_paiement.mmd", "Commande.mmd", "commande.v2.mmd", ".mmd", "a b.mmd", "été.mmd"]
)
def test_sequence_mal_nommee_liste_et_fiche_lues(tmp_path: Path, name: str) -> None:
    _put(tmp_path, f"{SEQ}/seq-ok.mmd", MMD)
    _put(tmp_path, f"{SEQ}/{name}", MMD)
    assert [item["key"] for item in seq_api._read_all(tmp_path)] == ["SEQ-OK"]
    sequences_citing_described(tmp_path, "app/A")
    sequences_detailing_described(tmp_path, "app/A")
    assert _misnamed(tmp_path) == {f"{SEQ}/{name}"}


def test_deux_sequences_qui_ne_different_que_par_la_casse_une_seule_ligne(tmp_path: Path) -> None:
    _put(tmp_path, f"{SEQ}/commande.mmd", MMD)
    _put(tmp_path, f"{SEQ}/Commande.mmd", MMD)
    assert [item["key"] for item in seq_api._read_all(tmp_path)] == ["COMMANDE"]
    assert _misnamed(tmp_path) == {f"{SEQ}/Commande.mmd"}


@pytest.mark.parametrize("name", ["Commande.bpmn", "flux_paiement.bpmn"])
def test_processus_mal_nomme(tmp_path: Path, name: str) -> None:
    _put(tmp_path, f"{PROC}/proc-ok.bpmn", BPMN)
    _put(tmp_path, f"{PROC}/{name}", BPMN)
    assert [item["key"] for item in proc_api._read_all(tmp_path)] == ["PROC-OK"]
    processes_detailing_described(tmp_path, "processus/P")
    assert _misnamed(tmp_path) == {f"{PROC}/{name}"}


@pytest.mark.parametrize("name", ["Tarif.dmn", "tarif_v2.dmn"])
def test_decision_mal_nommee(tmp_path: Path, name: str) -> None:
    _put(tmp_path, f"{DEC}/dec-ok.dmn", DMN)
    _put(tmp_path, f"{DEC}/{name}", DMN)
    assert [item["key"] for item in dec_api._read_all(tmp_path)] == ["DEC-OK"]
    decisions_detailing_described(tmp_path, "processus/P")
    assert _misnamed(tmp_path) == {f"{DEC}/{name}"}


@pytest.mark.parametrize("name", ["Mon_Modele.modele.yaml", "vue.v2.modele.yaml"])
def test_modele_mal_nomme(tmp_path: Path, name: str) -> None:
    _put(tmp_path, f"{MOD}/vue-ok.modele.yaml", MODEL)
    _put(tmp_path, f"{MOD}/{name}", MODEL)
    assert [m["slug"] for m in model_api._read_models(tmp_path)["models"]] == ["vue-ok"]
    assert _misnamed(tmp_path) == {f"{MOD}/{name}"}


def test_ouvrir_un_diagramme_a_cle_invalide_reste_un_refus_404(tmp_path: Path) -> None:
    _put(tmp_path, f"{SEQ}/flux_paiement.mmd", MMD)
    with pytest.raises(CartographieError) as refused:
        read_sequence(tmp_path, "FLUX_PAIEMENT")
    assert refused.value.code == "sequence_not_found"
    with pytest.raises(CartographieError) as refused:
        read_diagram(tmp_path, "Mon_Modele")
    assert refused.value.code == "model_not_found"


def test_espace_sans_fichier_mal_nomme_aucun_constat(tmp_path: Path) -> None:
    _put(tmp_path, f"{SEQ}/seq-ok.mmd", MMD)
    assert _misnamed(tmp_path) == set()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/objets/application/app-boutique.yaml": (
                "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
            f"{SEQ}/seq-ok.mmd": MMD,
            f"{SEQ}/Commande.mmd": MMD,
            f"{PROC}/Commande.bpmn": BPMN,
            f"{DEC}/Tarif.dmn": DMN,
        },
    )
    return space


async def test_liste_et_fiche_repondent_200(space: ApiSpace) -> None:
    listing = await space.client.get(f"{space.base}/cartographie/sequences")
    assert listing.status_code == 200, listing.text
    assert [s["key"] for s in listing.json()["sequences"]] == ["SEQ-OK"]
    for genre in ("processus", "decisions"):
        other = await space.client.get(f"{space.base}/cartographie/{genre}")
        assert other.status_code == 200, other.text
    card = await space.client.get(f"{space.base}/cartographie/objets/application/APP-BOUTIQUE")
    assert card.status_code == 200, card.text
