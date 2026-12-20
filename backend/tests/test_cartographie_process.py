"""Format et rangement d'un processus BPMN (epic « Cartographie — processus BPMN »,
enabler 1d35290d) : lecture, rattachements par l'extension d'urban-bpmn, contrôles,
noms à jour, retouches ciblées qui gardent le fichier tel quel."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, CartoType
from ossie_studio.cartographie.process import (
    BPMN_NS,
    BPMNDI_NS,
    DC_NS,
    URBAN_NS,
    check_bpmn_schema,
    delete_process,
    list_processes,
    new_process_xml,
    parse_process,
    preview,
    process_path,
    processes_detailing,
    read_process,
    referenced_objects,
    renamed_process,
    save_process,
    with_definitions_id,
    with_detail,
    with_process_name,
)
from ossie_studio.cartographie.space import (
    delete_object,
    read_cartographie,
    save_object,
)
from tests.carto_helpers import create_type

KEY = "PRC-VENTE-DETAIL"
# Exemples réalistes (tests/fixtures/bpmn) :
# - exporté de bpmn.io puis rattaché par urban-bpmn : collaboration, deux piscines, un
#   couloir, un objet de données ; détail de PRC-PRISE-COMMANDE ;
# - style Camunda Modeler : préfixe `bpmn2`, extensions maison, commentaire ;
# - sans préfixe (espace de noms par défaut), processus en une balise, sans id.
FIXTURES = Path(__file__).parent / "fixtures" / "bpmn"
BPMN_IO = (FIXTURES / "bpmn-io-rattache.bpmn").read_text(encoding="utf-8")
CAMUNDA = (FIXTURES / "camunda.bpmn").read_text(encoding="utf-8")
DEFAULT_NS = (FIXTURES / "sans-prefixe.bpmn").read_text(encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for slug, title, archimate in (
        ("processus-metier", "Processus métier", "BusinessProcess"),
        ("collaboration", "Collaboration", "BusinessCollaboration"),
        ("acteur", "Acteur", "BusinessActor"),
        ("role", "Rôle", "BusinessRole"),
        ("objet-metier", "Objet métier", "BusinessObject"),
    ):
        create_type(tmp_path, CartoType(slug, title, archimate))
    for key, ctype, name in (
        ("PRC-PRISE-COMMANDE", "processus-metier", "Prise de commande"),
        ("COL-VENTE-EN-LIGNE", "collaboration", "Vente en ligne"),
        ("ACT-CLIENT", "acteur", "Client"),
        ("ROL-VENDEUR", "role", "Vendeur"),
        ("OBJ-COMMANDE", "objet-metier", "Commande"),
    ):
        save_object(tmp_path, CartoObject(key, ctype, name), create=True)
    return tmp_path


def _codes(root: Path, key: str = KEY) -> set[tuple[str, str, str]]:
    return {(p.code, p.detail, p.field) for p in read_process(root, key).problems}


# --- Lecture -----------------------------------------------------------------------------


def test_lire_un_processus_de_bpmn_io() -> None:
    process = parse_process(BPMN_IO)
    assert (process.id, process.name) == (KEY, "Prise de commande")
    assert (process.participants, process.lanes, process.elements, process.flows) == (2, 1, 2, 2)
    assert process.detail_of == "PRC-PRISE-COMMANDE"
    assert [r.key for r in process.collaborations] == ["COL-VENTE-EN-LIGNE"]
    assert [(r.kind, r.element, r.key, r.type) for r in process.attached()] == [
        ("participant", "Pool_Client", "ACT-CLIENT", "acteur"),
        ("lane", "Lane_Vendeur", "ROL-VENDEUR", "role"),
        ("data_object", "Data_1", "OBJ-COMMANDE", "objet-metier"),
    ]
    assert process.has_diagram and len(process.shapes) == 3
    assert process.shapes[2].kind == "task" and process.shapes[2].name == "Saisir la commande"
    assert process.edges[0].points == ((268.0, 300.0), (320.0, 300.0))


def test_fichiers_illisibles_ou_qui_ne_sont_pas_du_bpmn() -> None:
    with pytest.raises(CartographieError) as broken:
        parse_process("<bpmn:definitions")
    assert broken.value.code == "process_unreadable" and broken.value.detail["detail"]
    with pytest.raises(CartographieError) as other:
        parse_process("<svg xmlns='http://www.w3.org/2000/svg'/>")
    assert other.value.code == "process_not_bpmn"
    with pytest.raises(CartographieError) as bomb:  # entités : refusées (defusedxml)
        parse_process('<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    assert bomb.value.code == "process_unreadable"


# --- Critères 2 à 4 ------------------------------------------------------------------------


def test_les_rattachements_gardent_leur_cle(root: Path) -> None:
    """Critère 2 : couloir et collaboration gardent leur clé après écriture et relecture."""
    save_process(root, KEY, BPMN_IO, create=True)
    read = read_process(root, KEY)
    assert read.problems == [] and read.process is not None
    assert (root / process_path(KEY)).read_text(encoding="utf-8") == BPMN_IO  # tel quel
    lane = next(r for r in read.process.references if r.kind == "lane")
    assert lane.key == "ROL-VENDEUR"
    assert read.process.collaborations[0].key == "COL-VENTE-EN-LIGNE"
    assert list_processes(root) == [KEY]


def test_le_nom_a_jour_vient_de_l_objet(root: Path) -> None:
    """Critère 3 : renommer ROL-VENDEUR ; à l'ouverture, le composant reçoit le nouveau
    nom (il l'applique au couloir), même si le XML porte l'ancien."""
    save_process(root, KEY, BPMN_IO, create=True)
    save_object(root, CartoObject("ROL-VENDEUR", "role", "Vendeur conseil"), create=False)
    read = read_process(root, KEY)
    assert read.process is not None
    names = {o["cle"]: o for o in referenced_objects(read.process, read_cartographie(root))}
    assert names["ROL-VENDEUR"] == {"cle": "ROL-VENDEUR", "nom": "Vendeur conseil", "type": "role"}
    assert set(names) == {
        "PRC-PRISE-COMMANDE", "COL-VENTE-EN-LIGNE", "ACT-CLIENT", "ROL-VENDEUR", "OBJ-COMMANDE"
    }  # fmt: skip


def _ref(key: str, type_slug: str | None) -> str:
    kind = f' type="{type_slug}"' if type_slug else ""
    return (
        f'<bpmn:extensionElements><urban:reference xmlns:urban="{URBAN_NS}" cle="{key}"{kind}/>'
        "</bpmn:extensionElements>"
    )


def _two_types_xml(*stores: tuple[str, str, str | None]) -> str:
    """Un participant rattaché à `acteur/1001`, puis un stockage par `(id, clé, type)`."""
    data = "".join(
        f'<bpmn:dataStoreReference id="{sid}" name="Vieux nom">{_ref(key, kind)}'
        "</bpmn:dataStoreReference>"
        for sid, key, kind in stores
    )
    return (
        f'<bpmn:definitions xmlns:bpmn="{BPMN_NS}" xmlns:bpmndi="{BPMNDI_NS}" '
        f'xmlns:dc="{DC_NS}" id="PRC-X">'
        '<bpmn:collaboration id="C"><bpmn:participant id="Part_1" name="Vieux nom" '
        f'processRef="P">{_ref("1001", "acteur")}</bpmn:participant></bpmn:collaboration>'
        f'<bpmn:process id="P">{data}</bpmn:process>'
        "</bpmn:definitions>"
    )


def test_cle_rattachee_a_deux_types_un_nom_par_objet(root: Path) -> None:
    """Ticket 0ca0822e (critère 3), qui retire la voie (a) du ticket 0527421d côté
    processus : urban-bpmn 0.5.0 apparie un élément à l'objet de même type ET de même
    clé. `acteur/1001` et `objet-metier/1001`, rattachés dans le même processus,
    reçoivent chacun leur nom à jour ; un objet renommé voit son nouveau nom, même quand
    sa clé existe dans un autre type. Une référence sans type garde son nom à jour."""
    save_object(root, CartoObject("1001", "acteur", "Client"), create=True)
    save_object(root, CartoObject("1001", "objet-metier", "ERP"), create=True)
    process = parse_process(
        _two_types_xml(
            ("Store_1", "1001", "objet-metier"),
            ("Store_2", "OBJ-COMMANDE", None),
            ("Store_3", "1001", "objet-metier"),
        )
    )
    assert [(r.key, r.type) for r in process.references] == [
        ("1001", "acteur"), ("1001", "objet-metier"), ("OBJ-COMMANDE", ""),
        ("1001", "objet-metier"),
    ]  # fmt: skip
    names = referenced_objects(process, read_cartographie(root))
    assert names == [
        {"cle": "1001", "nom": "Client", "type": "acteur"},
        {"cle": "1001", "nom": "ERP", "type": "objet-metier"},
        {"cle": "OBJ-COMMANDE", "nom": "Commande", "type": "objet-metier"},
    ]
    save_object(root, CartoObject("1001", "objet-metier", "ERP central"), create=False)
    renamed = referenced_objects(process, read_cartographie(root))
    assert {"cle": "1001", "nom": "ERP central", "type": "objet-metier"} in renamed


def test_reference_sans_type_d_une_cle_ambigue_rien_n_est_devine(root: Path) -> None:
    """Ticket 0ca0822e (critère 6) : une référence sans type (fichier ancien) dont la clé
    existe dans deux types ne désigne aucun objet. urban-bpmn 0.5.0 complète une telle
    référence par l'objet de `references` de même clé quand il est seul : les deux
    objets de l'espace sont envoyés, pour qu'il ne devine pas celui qu'un autre élément
    rattache par son type (ici `acteur/1001`)."""
    save_object(root, CartoObject("1001", "acteur", "Client"), create=True)
    save_object(root, CartoObject("1001", "objet-metier", "ERP"), create=True)
    process = parse_process(_two_types_xml(("Store_1", "1001", None)))
    names = referenced_objects(process, read_cartographie(root))
    assert sorted((n["type"], n["cle"], n["nom"]) for n in names) == [
        ("acteur", "1001", "Client"), ("objet-metier", "1001", "ERP"),
    ]  # fmt: skip


def test_reference_vers_une_cle_supprimee(root: Path) -> None:
    """Critère 4."""
    save_process(root, KEY, BPMN_IO, create=True)
    delete_object(root, "objet-metier/OBJ-COMMANDE")
    assert _codes(root) == {("process_reference_unknown", "OBJ-COMMANDE", "Data_1")}


def test_controles_des_types_et_de_la_collaboration(root: Path) -> None:
    wrong = (
        BPMN_IO.replace('cle="PRC-PRISE-COMMANDE"', 'cle="ACT-CLIENT"')
        .replace('cle="COL-VENTE-EN-LIGNE"', 'cle="ROL-VENDEUR"')
        .replace(
            '<bpmn:participant id="Pool_Boutique"',
            '<bpmn:collaboration id="Collab_2"><bpmn:extensionElements>'
            '<urban:reference cle="COL-VENTE-EN-LIGNE" /></bpmn:extensionElements>'
            '</bpmn:collaboration><bpmn:participant id="Pool_Boutique"',
        )
    )
    path = root / process_path(KEY)
    path.parent.mkdir(parents=True)
    path.write_text(wrong.replace(f'id="{KEY}"', 'id="AUTRE"'), encoding="utf-8")
    assert _codes(root) == {
        ("process_detail_not_bpmn", "ACT-CLIENT", "Process_1"),
        ("process_collaboration_not_business_collaboration", "ROL-VENDEUR", "Collab_1"),
        ("process_collaboration_multiple", "COL-VENTE-EN-LIGNE", "Collab_2"),
        ("process_id_mismatch", "AUTRE", "definitions"),
    }


def test_ecrire_refuse_ce_qui_ne_passe_pas(root: Path) -> None:
    for text, code in (("pas du xml", "process_unreadable"), ("<a/>", "process_not_bpmn")):
        with pytest.raises(CartographieError) as refused:
            save_process(root, KEY, text, create=True)
        assert refused.value.code == code
    no_diagram = BPMN_IO.split("<bpmndi:BPMNDiagram")[0] + "</bpmn:definitions>\n"
    with pytest.raises(CartographieError) as missing:
        save_process(root, KEY, no_diagram, create=True)
    assert missing.value.code == "process_invalid"
    assert {p.code for p in missing.value.problems} == {"process_no_diagram"}
    with pytest.raises(CartographieError) as unknown:
        save_process(root, KEY, BPMN_IO.replace("ACT-CLIENT", "ACT-INCONNU"), create=True)
    assert {p.detail for p in unknown.value.problems} == {"ACT-INCONNU"}
    with pytest.raises(CartographieError) as bad_key:
        save_process(root, "pas une clé", BPMN_IO, create=True)
    assert bad_key.value.code == "process_key_invalid"
    assert not (root / process_path(KEY)).exists()  # rien n'est écrit
    save_process(root, KEY, BPMN_IO, create=True)
    with pytest.raises(CartographieError) as taken:
        save_process(root, KEY, BPMN_IO, create=True)
    assert taken.value.code == "process_exists" and taken.value.status == 409


# --- Retouches ciblées : le reste du fichier ne bouge pas ---------------------------------


def test_id_du_document_aligne_sur_la_cle() -> None:
    changed = with_definitions_id(CAMUNDA, "PRC-RETOUR")
    assert changed == CAMUNDA.replace("id='Definitions_9'", "id='PRC-RETOUR'")
    added = with_definitions_id(DEFAULT_NS, "PRC-VIDE")
    assert added == DEFAULT_NS.replace("<definitions ", '<definitions id="PRC-VIDE" ', 1)
    assert parse_process(added).id == "PRC-VIDE"


def test_rattacher_au_processus_metier() -> None:
    # Extensions déjà là (Camunda) : la référence s'y ajoute, le reste est gardé.
    attached = with_detail(CAMUNDA, "PRC-PRISE-COMMANDE", "processus-metier")
    assert parse_process(attached).detail_of == "PRC-PRISE-COMMANDE"
    assert '<camunda:property name="sla" value="2j" />' in attached
    assert (
        attached.replace(
            f'<urban:reference xmlns:urban="{URBAN_NS}" cle="PRC-PRISE-COMMANDE" '
            'type="processus-metier"/>',
            "",
        )
        == CAMUNDA
    )
    # Rattacher ailleurs remplace ; retirer rend le fichier d'origine.
    moved = with_detail(attached, "PRC-AUTRE")
    assert parse_process(moved).detail_of == "PRC-AUTRE" and moved.count("urban:reference") == 1
    assert with_detail(moved, None) == CAMUNDA
    # Sans extension, processus en une balise, sans préfixe.
    single = with_detail(DEFAULT_NS, "PRC-X")
    assert parse_process(single).detail_of == "PRC-X"
    assert '<process id="P1" name="Vide"><extensionElements>' in single
    # bpmn.io : la référence existante est remplacée, pas doublée.
    replaced = with_detail(BPMN_IO, "PRC-NOUVEAU")
    assert parse_process(replaced).detail_of == "PRC-NOUVEAU"
    assert replaced.count('cle="PRC-PRISE-COMMANDE"') == 0


def test_un_processus_neuf(root: Path) -> None:
    text = new_process_xml("PRC-NEUF", 'Prise de commande — "détail"', "PRC-PRISE-COMMANDE")
    process = parse_process(text)
    assert (process.id, process.name, process.detail_of) == (
        "PRC-NEUF",
        'Prise de commande — "détail"',
        "PRC-PRISE-COMMANDE",
    )
    assert process.elements == 1 and process.has_diagram
    save_process(root, "PRC-NEUF", text, create=True)
    assert read_process(root, "PRC-NEUF").problems == []
    assert processes_detailing(root, "PRC-PRISE-COMMANDE") == ["PRC-NEUF"]
    delete_process(root, "PRC-NEUF")
    assert list_processes(root) == [] and "role/ROL-VENDEUR" in read_cartographie(root).objects
    with pytest.raises(CartographieError) as gone:
        read_process(root, "PRC-NEUF")
    assert gone.value.code == "process_not_found"


def test_conformite_au_schema_bpmn_20(tmp_path: Path) -> None:
    """Décision de Gael (27 novembre) : un fichier non conforme au schéma BPMN 2.0 est
    refusé par le service, pour tout écrivain ; le motif nomme la ligne."""

    good = new_process_xml("PRC-A", "A")
    check_bpmn_schema(good)  # conforme
    bad = good.replace("</bpmn:process>", "<bpmn:inconnu/></bpmn:process>")
    with pytest.raises(CartographieError) as refused:
        save_process(tmp_path, "PRC-A", bad, create=True)
    assert refused.value.code == "process_schema_invalid"
    assert "inconnu" in str(refused.value.detail["detail"])
    assert isinstance(refused.value.detail["line"], int)
    assert not (tmp_path / "cartographie/processus/prc-a.bpmn").exists()


def test_rattacher_apres_la_documentation_du_processus() -> None:
    """Le conteneur `extensionElements` créé suit la `documentation` du processus (ordre
    du schéma BPMN 2.0, ticket c68594d6 qui partage ces retouches avec le DMN)."""
    text = new_process_xml("PRC-DOC", "Doc").replace(
        '<bpmn:startEvent id="StartEvent_1" />',
        "<bpmn:documentation>Pourquoi ce processus</bpmn:documentation>\n"
        '    <bpmn:startEvent id="StartEvent_1" />',
    )
    attached = with_detail(text, "PRC-VENTE", "processus")
    assert attached.index("</bpmn:documentation>") < attached.index("<bpmn:extensionElements>")
    check_bpmn_schema(attached)  # conforme au schéma
    assert with_detail(attached, None) == text


# --- « > » dans une valeur d'attribut (ticket ebc23784) ----------------------------------

_PROCESS_TAG = '<bpmn:process id="Process_1" name="Test" isExecutable="false">'


def _process_tag(text: str) -> str:
    start = text.index("<bpmn:process ")
    return text[start : text.index("isExecutable", start)]


def test_rattacher_un_processus_dont_le_nom_contient_un_chevron() -> None:
    text = new_process_xml("PRC-X", "Test").replace('name="Test"', 'name="Commande -> Livraison"')
    attached = with_detail(text, "PRC-1", "processus-metier")
    assert parse_process(attached).detail_of == "PRC-1"
    assert 'name="Commande -> Livraison" isExecutable="false"><bpmn:extensionElements>' in attached
    assert with_detail(attached, None) == text
    renamed = with_process_name(text, "Nouveau")
    assert renamed == text.replace('name="Commande -> Livraison"', 'name="Nouveau"')


def test_aligner_l_id_quand_un_attribut_precedent_contient_un_chevron() -> None:
    text = new_process_xml("PRC-X", "Test").replace(
        "xmlns:dc=", 'expressionLanguage="a>b" xmlns:dc='
    )
    aligned = with_definitions_id(text, "PRC-NEUF")
    assert parse_process(aligned).id == "PRC-NEUF"
    assert aligned == text.replace('id="PRC-X"', 'id="PRC-NEUF"')  # un seul `id`


# Ticket 04660086 (3) : ` id="…"` ou ` name="…"` écrit DANS la valeur d'un attribut
# précédent était pris pour l'attribut de l'élément.


def test_aligner_l_id_quand_une_valeur_d_attribut_contient_id() -> None:
    text = new_process_xml("PRC-X", "Test").replace(
        "xmlns:dc=", "exporterVersion=' id=\"faux\"' xmlns:dc="
    )
    aligned = with_definitions_id(text, "PRC-NEUF")
    assert aligned == text.replace('id="PRC-X"', 'id="PRC-NEUF"')
    assert parse_process(aligned).id == "PRC-NEUF"


def test_renommer_quand_une_valeur_d_attribut_contient_name() -> None:
    text = new_process_xml("PRC-X", "Test").replace(
        '<bpmn:process id="Process_1"', '<bpmn:process id="Process_1" note=\' name="faux"\''
    )
    renamed = with_process_name(text, "Nouveau")
    assert renamed == text.replace('name="Test"', 'name="Nouveau"')


@pytest.mark.parametrize(
    "attr", ["name='Dit \"oui\" > non'", "name=\"Dit 'oui' > non\"", 'name="a/>b"']
)
def test_balise_trouvee_en_entier_quels_que_soient_les_guillemets(attr: str) -> None:
    text = new_process_xml("PRC-X", "Test").replace('name="Test"', attr)
    assert parse_process(with_detail(text, "PRC-1", "processus-metier")).detail_of == "PRC-1"
    renamed = with_process_name(text, "Nouveau")
    assert parse_process(renamed).name == "Nouveau"
    # La valeur remplacée garde ses guillemets d'origine ; un seul attribut `name`.
    assert _process_tag(renamed).replace("'", '"') == '<bpmn:process id="Process_1" name="Nouveau" '


def test_balise_vide_commentaire_et_documentation_avec_chevron() -> None:
    base = new_process_xml("PRC-X", "Test")
    empty = base.replace(
        'name="Test" isExecutable="false">\n    <bpmn:startEvent id="StartEvent_1" />\n'
        "  </bpmn:process>",
        'name="a > b" isExecutable="false" />',
    )
    assert parse_process(with_detail(empty, "PRC-1", "processus-metier")).detail_of == "PRC-1"
    # Une balise du même nom dans un commentaire est ignorée, comme avant.
    comment = '<!-- <bpmn:process name="x > y"> -->\n  '
    commented = base.replace(_PROCESS_TAG, comment + _PROCESS_TAG)
    attached = with_detail(commented, "PRC-1", "processus-metier")
    assert attached.startswith(commented[: commented.index("-->") + 3])
    assert parse_process(attached).detail_of == "PRC-1"
    # L'extension suit une `documentation` dont un attribut contient `/>`.
    documented = base.replace(
        '<bpmn:startEvent id="StartEvent_1" />',
        '<bpmn:documentation textFormat="text/>plain">Pourquoi</bpmn:documentation>\n'
        '    <bpmn:startEvent id="StartEvent_1" />',
    )
    attached = with_detail(documented, "PRC-1", "processus-metier")
    assert parse_process(attached).detail_of == "PRC-1"
    assert attached.index("</bpmn:documentation>") < attached.index("<bpmn:extensionElements>")


@pytest.mark.parametrize("bad", ["NaN", "INF", "-INF", "1e999"])
def test_coordonnee_non_finie_lue_comme_zero(tmp_path: Path, bad: str) -> None:
    """Ticket 9fd73cf5 : le XSD admet `NaN` et `INF` ; un nombre non fini dans l'aperçu
    rendait la liste des processus impossible à écrire en JSON (500)."""
    text = (
        BPMN_IO.replace('x="232"', f'x="{bad}"')
        .replace('width="100"', f'width="{bad}"')
        .replace('<di:waypoint x="268"', f'<di:waypoint x="{bad}"')
    )
    process = parse_process(text)
    assert (process.shapes[1].x, process.shapes[2].width) == (0.0, 0.0)
    assert process.edges[0].points[0] == (0.0, 300.0)
    json.dumps(preview(process, read_cartographie(tmp_path)), allow_nan=False)


def test_coordonnee_non_numerique_lue_comme_zero_aperçu_sain_inchange(tmp_path: Path) -> None:
    sane = preview(parse_process(BPMN_IO), read_cartographie(tmp_path))
    assert sane["boxes"][1]["x"] == 232.0 and sane["links"][0]["points"][0] == [268.0, 300.0]
    assert parse_process(BPMN_IO.replace('x="232"', 'x="abc"')).shapes[1].x == 0.0


# --- Renommer (menu de la vignette, Gael, 20/12/2026) -----------------------------------

_POOL = """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" id="PRC-X">
  <bpmn:collaboration id="C">
    <bpmn:participant id="P" name="Vente d&apos;un livre" processRef="Proc" />
  </bpmn:collaboration>
  <bpmn:process id="Proc" name="Vente d&apos;un livre" isExecutable="false" />
</bpmn:definitions>
"""


def test_renommer_le_processus_et_sa_piscine_de_meme_nom() -> None:
    out = renamed_process(_POOL, "Vente en ligne")
    assert out.count('name="Vente en ligne"') == 2
    assert out.replace('name="Vente en ligne"', "") == _POOL.replace(
        'name="Vente d&apos;un livre"', ""
    )


def test_renommer_garde_une_piscine_au_nom_different() -> None:
    text = _POOL.replace('name="Vente d&apos;un livre" processRef', 'name="Librairie" processRef')
    out = renamed_process(text, "Vente en ligne")
    assert 'participant id="P" name="Librairie"' in out
    assert '<bpmn:process id="Proc" name="Vente en ligne"' in out
