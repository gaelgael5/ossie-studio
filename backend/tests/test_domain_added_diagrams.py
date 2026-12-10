"""Fichiers des diagrammes ajoutés à un domaine (ticket docflow 579e0064) :
`domaines/<domaine>.<nom>.diagram.class.yaml`. Un tel fichier ne range que le nom du
diagramme, les datasets choisis (domaine et nom) avec leur position, et les liens propres
au diagramme ; jamais le texte du diagramme ni un lien du domaine. Règles de la porte
d'écriture des domaines (`domains/documents.py`) ; l'API, les droits et le brouillon sont
dans `tests/test_domain_class_diagrams_api.py`."""

from __future__ import annotations

from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.doc_index.extract import index_file
from ossie_studio.domains.derive import remove_dataset
from ossie_studio.domains.documents import (
    DIAGRAM_KIND,
    DIAGRAM_SCHEMA,
    AddedDiagram,
    DiagramLink,
    DiagramObject,
    Domain,
    DomainError,
    delete_added_diagram,
    delete_domain,
    diagram_file,
    domain_file_names,
    list_added_diagrams,
    list_domain_names,
    parse_file_name,
    read_added_diagram,
    read_domain,
    write_added_diagram,
    write_domain,
)
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from tests.test_domain_files import _bytes, _doc, _names, _put, _ventes

OTHER = ("autre", "Element D")


def _diagram(name: str = "Vue A", *, links: bool = True) -> AddedDiagram:
    objects = [
        DiagramObject("ventes", "Client web", {"x": 10, "y": 20}),
        DiagramObject("ventes", "Commande", None),
        DiagramObject(*OTHER, {"x": 300.5, "y": 20}),
    ]
    hand = [DiagramLink(("ventes", "Client web"), OTHER, "voir")] if links else []
    return AddedDiagram("", name, objects, hand)


def _written(root: Path) -> None:
    write_domain(root, _ventes())


def _domain(root: Path) -> Domain:
    found = read_domain(root, "ventes")
    assert found is not None
    return found


def test_nom_du_fichier_et_schema() -> None:
    assert diagram_file("ventes", "vue-a") == "ventes.vue-a.diagram.class.yaml"
    parsed = parse_file_name("ventes.vue-a.diagram.class.yaml")
    assert parsed is not None and (parsed.domain, parsed.kind, parsed.dataset) == (
        "ventes",
        DIAGRAM_KIND,
        "vue-a",
    )
    # Ni la mise en page d'un dataset, ni celle du domaine entier.
    assert parse_file_name("ventes.vue-a.class.yaml").kind != DIAGRAM_KIND  # type: ignore[union-attr]
    assert parse_file_name("ventes.Vue A.diagram.class.yaml") is None
    Draft202012Validator.check_schema(DIAGRAM_SCHEMA)


def test_ecrire_relire_lister(tmp_path: Path) -> None:
    """Critères 1, 2 et 4 : le fichier ne range que les datasets choisis, leurs positions et
    les liens propres ; aucun fichier du domaine ne change."""
    _written(tmp_path)
    before = _bytes(tmp_path)
    saved = write_added_diagram(tmp_path, _domain(tmp_path), _diagram())
    assert saved.slug == "vue-a"
    assert _names(tmp_path) == sorted([*before, "ventes.vue-a.diagram.class.yaml"])
    assert {k: v for k, v in _bytes(tmp_path).items() if k in before} == before
    assert _doc(tmp_path, "ventes.vue-a.diagram.class.yaml") == {
        "version": 1,
        "name": "Vue A",
        "objects": [
            {"domain": "ventes", "dataset": "Client web", "position": {"x": 10, "y": 20}},
            {"domain": "ventes", "dataset": "Commande"},
            {"domain": "autre", "dataset": "Element D", "position": {"x": 300.5, "y": 20}},
        ],
        "links": [
            {
                "from": {"domain": "ventes", "dataset": "Client web"},
                "to": {"domain": "autre", "dataset": "Element D"},
                "label": "voir",
            }
        ],
    }
    assert read_added_diagram(tmp_path, _domain(tmp_path), "vue-a") == saved
    assert list_added_diagrams(tmp_path, _domain(tmp_path)) == [("vue-a", saved)]
    # Un diagramme ajouté n'est ni un domaine ni un dataset, ni un fichier du modèle.
    assert list_domain_names(tmp_path) == ["ventes"]
    assert _domain(tmp_path).warnings == []
    assert "ventes.vue-a.diagram.class.yaml" not in domain_file_names(
        tmp_path, "ventes", layouts=False
    )
    path = "domaines/ventes.vue-a.diagram.class.yaml"
    found = index_file(path, (tmp_path / path).read_bytes())
    assert (found.documents, found.refs, found.facts) == ([], [], None)


def test_retirer_un_objet_retire_ses_liens(tmp_path: Path) -> None:
    """Critère 5 : un lien dont un bout n'est plus choisi n'est pas gardé ; les doublons
    non plus."""
    _written(tmp_path)
    diagram = _diagram()
    diagram.objects = [diagram.objects[0], diagram.objects[0], diagram.objects[1]]
    saved = write_added_diagram(tmp_path, _domain(tmp_path), diagram)
    assert [o.dataset for o in saved.objects] == ["Client web", "Commande"]
    assert saved.links == []


def test_renommer_le_diagramme_et_refus(tmp_path: Path) -> None:
    _written(tmp_path)
    domain = _domain(tmp_path)
    write_added_diagram(tmp_path, domain, _diagram())
    write_added_diagram(tmp_path, domain, _diagram("Vue B"))
    with pytest.raises(DomainError) as taken:
        write_added_diagram(tmp_path, domain, _diagram("vue b"), previous="vue-a")
    assert (taken.value.code, taken.value.detail) == ("class_diagram_name_taken", "vue-b")
    with pytest.raises(DomainError) as empty:
        write_added_diagram(tmp_path, domain, _diagram("!!!"))
    assert empty.value.code == "class_diagram_name_invalid"
    bad = _diagram()
    bad.objects = [DiagramObject("Pas un domaine", "X", None)]
    with pytest.raises(DomainError) as invalid:
        write_added_diagram(tmp_path, domain, bad, previous="vue-a")
    assert invalid.value.code == "class_diagram_object_invalid"
    bad.objects = [DiagramObject("ventes", "Commande", {"x": "a", "y": 1})]  # type: ignore[dict-item]
    with pytest.raises(DomainError) as position:
        write_added_diagram(tmp_path, domain, bad, previous="vue-a")
    assert position.value.code == "diagram_position_invalid"

    renamed = write_added_diagram(tmp_path, domain, _diagram("Vue C"), previous="vue-a")
    assert renamed.slug == "vue-c"
    assert [n for n in _names(tmp_path) if n.endswith(".diagram.class.yaml")] == [
        "ventes.vue-b.diagram.class.yaml",
        "ventes.vue-c.diagram.class.yaml",
    ]
    assert delete_added_diagram(tmp_path, domain, "vue-b")
    assert not delete_added_diagram(tmp_path, domain, "vue-b")
    assert read_added_diagram(tmp_path, domain, "vue-b") is None


def test_un_dataset_renomme_est_suivi_un_dataset_retire_reste(tmp_path: Path) -> None:
    """Critère 7 et « À obtenir » : renommer un dataset du domaine le renomme dans ses
    diagrammes ajoutés (objets et liens) ; un dataset retiré y reste (« introuvable » à
    l'ouverture). Un dataset d'un autre domaine n'est pas touché."""
    _written(tmp_path)
    domain = _domain(tmp_path)
    write_added_diagram(tmp_path, domain, _diagram())
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    followed = read_added_diagram(tmp_path, _domain(tmp_path), "vue-a")
    assert followed is not None
    assert [(o.domain, o.dataset) for o in followed.objects] == [
        ("ventes", "Client"),
        ("ventes", "Commande"),
        OTHER,
    ]
    assert followed.links == [DiagramLink(("ventes", "Client"), OTHER, "voir")]
    domain = _domain(tmp_path)
    remove_dataset(domain, "Commande")
    write_domain(tmp_path, domain)
    kept = read_added_diagram(tmp_path, _domain(tmp_path), "vue-a")
    assert kept is not None and kept.objects == followed.objects


def test_fichier_ecrit_a_la_main_invalide(tmp_path: Path) -> None:
    """Un fichier invalide est signalé dans la liste, sans casser les autres ni le domaine,
    et un renommage de dataset ne le réécrit pas."""
    _written(tmp_path)
    _put(tmp_path, "ventes.casse.diagram.class.yaml", {"version": 1, "objects": "x"})
    write_added_diagram(tmp_path, _domain(tmp_path), _diagram())
    listed = list_added_diagrams(tmp_path, _domain(tmp_path))
    assert [slug for slug, _found in listed] == ["casse", "vue-a"]
    broken = listed[0][1]
    assert isinstance(broken, DomainError) and broken.code == "class_diagram_invalid"
    with pytest.raises(DomainError):
        read_added_diagram(tmp_path, _domain(tmp_path), "casse")
    before = (tmp_path / "domaines" / "ventes.casse.diagram.class.yaml").read_bytes()
    domain = _domain(tmp_path)
    save_manual_dataset(
        domain,
        DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")]),
        "Client web",
    )
    write_domain(tmp_path, domain)
    assert (tmp_path / "domaines" / "ventes.casse.diagram.class.yaml").read_bytes() == before


def test_supprimer_le_domaine_emporte_ses_diagrammes(tmp_path: Path) -> None:
    _written(tmp_path)
    write_added_diagram(tmp_path, _domain(tmp_path), _diagram())
    assert delete_domain(tmp_path, "ventes")
    assert _names(tmp_path) == []
