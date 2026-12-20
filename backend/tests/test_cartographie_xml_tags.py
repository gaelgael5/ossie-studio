"""Tags gouvernés d'un processus BPMN et d'une décision DMN (epic 6f1f8d13, ticket 7658c23f) :
rangés dans les `extensionElements` urban (`<urban:tags><urban:tag>…</urban:tag></urban:tags>`),
conformes au schéma BPMN 2.0, posés depuis le vocabulaire de la Gouvernance, gardés par toute
écriture qui ne les donne pas (éditeur, rattachement), écrits par l'agent qui les donne. Un
fichier sans tag n'est jamais réécrit. Sans base : les fichiers d'une vue temporaire.

Une boutique en ligne : la vente d'un panier, le choix d'un plat du jour."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.api.cartographie import api_error
from ossie_studio.cartographie import decision as carto_decision
from ossie_studio.cartographie import process as carto_process
from ossie_studio.cartographie.diagram_tags import (
    file_decision_tags,
    file_process_tags,
    file_save_decision_tags,
    file_save_process_tags,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import DecisionStore, ProcessStore
from tests.test_cartographie_decision import LOAN_12
from tests.test_cartographie_decision import root as decision_root  # noqa: F401
from tests.test_cartographie_process import BPMN_IO, CAMUNDA
from tests.test_cartographie_process import root as process_root  # noqa: F401

PROCESS = "PRC-VENTE-DETAIL"
DECISION = "DMN-PLAT"
# Un processus neuf rattaché : son `bpmn:process` porte déjà un `extensionElements`.
ATTACHED = carto_process.new_process_xml(
    PROCESS, "Vente d'un panier", "PRC-PRISE-COMMANDE", "processus-metier"
)
_VOCABULARY = {
    "governance/tags/finance.yaml": "id: finance\n",
    "governance/tags/catalogue.yaml": "id: catalogue\n",
}


def _vocabulary(root: Path, files: dict[str, str] = _VOCABULARY) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def _process_text(root: Path) -> str:
    return (root / carto_process.process_path(PROCESS)).read_text(encoding="utf-8")


def _decision_text(root: Path) -> str:
    return (root / carto_decision.decision_path(DECISION)).read_text(encoding="utf-8")


def _new_process(root: Path, text: str = BPMN_IO) -> str:
    carto_process.save_process(root, PROCESS, text, create=True)
    return _process_text(root)


def _new_decision(root: Path) -> str:
    text = carto_decision.new_decision_xml(DECISION, "Plat du jour", "DEC-PLAT", "decision")
    carto_decision.save_decision(root, DECISION, text, create=True)
    return _decision_text(root)


# --- Forme dans le XML -------------------------------------------------------------------------


@pytest.mark.parametrize("text", [BPMN_IO, CAMUNDA], ids=["bpmn-io", "camunda"])
def test_les_tags_du_processus_sont_dans_ses_extensions_urban(text: str) -> None:
    tagged = carto_process.with_tags(text, ("finance", "catalogue"))
    process = carto_process.parse_process(tagged)
    assert process.tags == ("finance", "catalogue")
    # À côté de la référence au processus métier et des extensions d'un autre outil, gardées.
    assert carto_process.parse_process(text).detail_of == process.detail_of
    if "camunda" in text:
        assert '<camunda:property name="sla" value="2j" />' in tagged
    carto_process.check_bpmn_schema(tagged)  # conforme au schéma BPMN 2.0
    # Retirer tous les tags rend le fichier à l'octet près : aucun élément vide ne reste.
    assert carto_process.with_tags(tagged, ()) == text


def test_un_processus_sans_extension_recoit_un_conteneur_retire_avec_ses_tags() -> None:
    text = carto_process.new_process_xml(PROCESS, "Vente d'un panier")
    tagged = carto_process.with_tags(text, ("finance",))
    assert "<bpmn:extensionElements><urban:tags " in tagged
    carto_process.check_bpmn_schema(tagged)
    assert carto_process.with_tags(tagged, ()) == text
    # Le rattachement posé ensuite garde les tags, et inversement.
    attached = carto_process.with_detail(tagged, "PRC-PRISE-COMMANDE", "processus-metier")
    assert carto_process.parse_process(attached).tags == ("finance",)
    assert carto_process.parse_process(carto_process.with_detail(attached, None)).tags == (
        "finance",
    )


def test_les_tags_de_la_decision_sont_dans_les_extensions_de_definitions() -> None:
    # KIE écrit un `extensionElements` vide en une balise : il reçoit les tags.
    tagged = carto_decision.with_tags(LOAN_12, ("finance",))
    assert carto_decision.parse_decision(tagged).tags == ("finance",)
    assert carto_decision.parse_decision(LOAN_12).tags is None
    new = carto_decision.new_decision_xml(DECISION, "Plat du jour", "DEC-PLAT", "decision")
    tagged = carto_decision.with_tags(new, ("finance", "catalogue"))
    decision = carto_decision.parse_decision(tagged)
    assert (decision.tags, decision.detail_of) == (("finance", "catalogue"), "DEC-PLAT")
    assert carto_decision.with_tags(tagged, ()) == new


def test_un_conteneur_vide_dit_aucun_tag_et_son_absence_ne_dit_rien() -> None:
    empty = ATTACHED.replace(
        "</bpmn:extensionElements>",
        f'<urban:tags xmlns:urban="{carto_process.URBAN_NS}"/></bpmn:extensionElements>',
        1,
    )
    assert carto_process.parse_process(empty).tags == ()
    assert carto_process.parse_process(ATTACHED).tags is None


def test_la_synthese_gardee_par_l_index_porte_description_et_tags() -> None:
    text = carto_process.with_description(
        carto_process.with_tags(BPMN_IO, ("finance",)), "Encaisser le panier du client."
    )
    summary = carto_process.process_summary(text)
    assert (summary["description"], summary["tags"]) == (
        "Encaisser le panier du client.",
        ["finance"],
    )
    assert carto_process.process_summary(BPMN_IO)["tags"] == []
    decision = carto_decision.decision_summary(carto_decision.with_tags(LOAN_12, ("finance",)))
    assert decision["tags"] == ["finance"]


# --- Écritures qui ne donnent pas les tags --------------------------------------------------------


def test_enregistrer_sans_tags_garde_ceux_du_fichier(process_root: Path) -> None:  # noqa: F811
    root = process_root
    _new_process(root)
    _vocabulary(root)
    file_save_process_tags(root, PROCESS, ["finance"])
    # Le dessin rendu par urban-bpmn, qui ne connaît pas `urban:tags` : il ne l'a plus.
    carto_process.save_process(root, PROCESS, BPMN_IO, create=False)
    assert carto_process.parse_process(_process_text(root)).tags == ("finance",)
    # Le rattachement réécrit le fichier : les tags restent.
    text = carto_process.with_detail(_process_text(root), "PRC-PRISE-COMMANDE", "processus-metier")
    carto_process.save_process(root, PROCESS, text, create=False)
    assert carto_process.parse_process(_process_text(root)).tags == ("finance",)
    # Les tags donnés explicitement (l'éditeur reçoit ceux du fichier, l'agent les siens).
    carto_process.save_process(root, PROCESS, BPMN_IO, create=False, tags=())
    assert carto_process.parse_process(_process_text(root)).tags is None


def test_un_fichier_sans_tag_s_enregistre_sans_changement(process_root: Path) -> None:  # noqa: F811
    root = process_root
    written = _new_process(root, CAMUNDA.replace("Definitions_9", PROCESS))
    carto_process.save_process(root, PROCESS, written, create=False)
    assert _process_text(root) == written
    assert carto_process.stored_tags(root, PROCESS) == ()


def test_l_editeur_dmn_ne_remet_pas_un_tag_retire(decision_root: Path) -> None:  # noqa: F811
    """urban-dmn garde les extensions telles qu'à l'ouverture : la route de l'éditeur passe
    les tags du fichier (`stored_tags`), jamais ceux du XML rendu."""
    root = decision_root
    _vocabulary(root)
    opened = _new_decision(root)
    file_save_decision_tags(root, DECISION, ["finance"])
    stale = carto_decision.with_tags(opened, ("catalogue",))  # ouvert avec un autre état
    stored = carto_decision.stored_tags(root, DECISION)
    carto_decision.save_decision(root, DECISION, stale, create=False, tags=stored)
    assert carto_decision.parse_decision(_decision_text(root)).tags == ("finance",)
    # Sans tags donnés et sans conteneur : ceux du fichier restent.
    carto_decision.save_decision(root, DECISION, opened, create=False)
    assert carto_decision.parse_decision(_decision_text(root)).tags == ("finance",)


# --- Route des tags -------------------------------------------------------------------------------


def test_poser_et_retirer_les_tags_du_processus(process_root: Path) -> None:  # noqa: F811
    root = process_root
    _vocabulary(root)
    before = _new_process(root)
    assert file_process_tags(root, PROCESS) == {"tags": [], "vocabulary": ["catalogue", "finance"]}
    saved = file_save_process_tags(root, PROCESS, [" Finance ", "finance", "catalogue"])
    assert saved["tags"] == [{"tag": "finance", "known": True}, {"tag": "catalogue", "known": True}]
    carto_process.check_bpmn_schema(_process_text(root))
    assert file_save_process_tags(root, PROCESS, [])["tags"] == []
    assert _process_text(root) == before


def test_un_tag_inconnu_est_refuse_et_rien_n_est_ecrit(process_root: Path) -> None:  # noqa: F811
    root = process_root
    _vocabulary(root)
    _new_process(root)
    file_save_process_tags(root, PROCESS, ["finance"])
    written = _process_text(root)
    for wanted, code in ((["inconnu"], "diagram_tag_unknown"), (["a b"], "diagram_tag_invalid")):
        with pytest.raises(CartographieError) as refused:
            file_save_process_tags(root, PROCESS, wanted)
        assert refused.value.code == code
        assert api_error(refused.value).code == f"carto_{code}"
    assert _process_text(root) == written


def test_un_tag_sorti_du_vocabulaire_reste_affiche_et_n_empeche_pas_d_en_retirer(
    decision_root: Path,  # noqa: F811
) -> None:
    root = decision_root
    _vocabulary(root)
    _new_decision(root)
    file_save_decision_tags(root, DECISION, ["finance", "catalogue"])
    (root / "governance/tags/catalogue.yaml").unlink()
    assert file_decision_tags(root, DECISION)["tags"] == [
        {"tag": "finance", "known": True},
        {"tag": "catalogue", "known": False},
    ]
    # Retirer « finance » renvoie la liste avec « catalogue », toujours accepté.
    assert file_save_decision_tags(root, DECISION, ["catalogue"])["tags"] == [
        {"tag": "catalogue", "known": False}
    ]
    # Mais un tag retiré ne peut plus être reposé.
    file_save_decision_tags(root, DECISION, [])
    with pytest.raises(CartographieError) as refused:
        file_save_decision_tags(root, DECISION, ["catalogue"])
    assert refused.value.code == "diagram_tag_unknown"


def test_un_diagramme_absent_est_refuse(process_root: Path) -> None:  # noqa: F811
    with pytest.raises(CartographieError) as missing:
        file_process_tags(process_root, "PRC-ABSENT")
    assert (missing.value.code, missing.value.status) == ("process_not_found", 404)
    with pytest.raises(CartographieError) as invalid:
        file_save_decision_tags(process_root, "../x", [])
    assert invalid.value.code == "decision_not_found"


# --- Agent MCP ------------------------------------------------------------------------------------


def _with_container(text: str, inner: str) -> str:
    container = f'<urban:tags xmlns:urban="{carto_process.URBAN_NS}">{inner}</urban:tags>'
    return text.replace("</bpmn:extensionElements>", container + "</bpmn:extensionElements>", 1)


def test_l_agent_lit_et_ecrit_les_tags_du_processus(process_root: Path) -> None:  # noqa: F811
    root = process_root
    _vocabulary(root)
    _new_process(root, ATTACHED)
    store, location = (
        ProcessStore(),
        Location("processus", {"key": PROCESS}, carto_process.process_path(PROCESS)),
    )
    store.write(
        root, location, _with_container(ATTACHED, "<urban:tag>Finance</urban:tag>"), create=False
    )
    document = store.read(root, location)
    assert document is not None and "<urban:tag>finance</urban:tag>" in str(document.content)
    # Sans conteneur : ceux du fichier restent.
    store.write(root, location, ATTACHED, create=False)
    assert carto_process.stored_tags(root, PROCESS) == ("finance",)
    # Un tag inconnu : refus nommé, rien n'est écrit.
    with pytest.raises(CartographieError) as refused:
        store.write(
            root, location, _with_container(ATTACHED, "<urban:tag>x</urban:tag>"), create=False
        )
    assert refused.value.code == "diagram_tag_unknown"
    # Un conteneur vide les retire tous, sans laisser d'élément vide.
    store.write(root, location, _with_container(ATTACHED, ""), create=False)
    assert carto_process.parse_process(_process_text(root)).tags is None


def test_l_agent_ecrit_les_tags_de_la_decision(decision_root: Path) -> None:  # noqa: F811
    root = decision_root
    _vocabulary(root)
    opened = _new_decision(root)
    store = DecisionStore()
    location = Location("decision", {"key": DECISION}, carto_decision.decision_path(DECISION))
    store.write(root, location, carto_decision.with_tags(opened, ("catalogue",)), create=False)
    assert carto_decision.stored_tags(root, DECISION) == ("catalogue",)
    store.write(root, location, opened, create=False)
    assert carto_decision.stored_tags(root, DECISION) == ("catalogue",)
    with pytest.raises(CartographieError) as refused:
        store.write(root, location, carto_decision.with_tags(opened, ("inconnu",)), create=False)
    assert refused.value.code == "diagram_tag_unknown"
