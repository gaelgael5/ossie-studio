"""Diagramme entité-relation d'un domaine : le texte Mermaid généré depuis le domaine et la
traduction de la mise en page (ticket docflow ca36a0b8, epic dfd37035).

Le texte n'est jamais stocké : il est généré depuis le domaine lu par `domains/documents.py`.
Les fichiers d'or (`tests/fixtures/urban_class/er/`) sont relus par la bibliothèque `mermaid`
du frontend (`frontend/src/diagramTextMermaid.test.ts`) : ce que le serveur écrit est du
Mermaid que Mermaid 11 sait lire. Le composant `<urban-class>` n'est pas encore publié : ces
tests ne le chargent pas.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.diagram_text import (
    RELATION_ID,
    box_ids,
    box_label,
    layout_extend,
    quoted,
    relation_id,
)
from ossie_studio.domains.diagram import MANY_TO_ONE, domain_diagram
from ossie_studio.domains.documents import Dataset, Domain, DomainField, Relationship

GOLDEN = Path(__file__).parent / "fixtures" / "urban_class" / "er"


def _dataset(
    name: str,
    fields: list[tuple[str, str]],
    *,
    consultable: bool = True,
    primary_key: list[str] | None = None,
) -> Dataset:
    return Dataset(
        name=name,
        source=f"logistique.public.{name.lower()}" if consultable else f"manuel:essai/{name}",
        consultable=consultable,
        derived=False,
        fields=[DomainField(name=n, expression=n, datatype=t) for n, t in fields],
        primary_key=primary_key or [],
    )


def _expedition() -> Domain:
    """Trois datasets, deux relationships (critère 1 de la fiche), dont une clé composée."""
    return Domain(
        name="expedition",
        datasets=[
            _dataset(
                "Colis",
                [
                    ("id", "Integer"),
                    ("commande_id", "Integer"),
                    ("pays", "String"),
                    ("mode", "String"),
                ],
                primary_key=["id"],
            ),
            _dataset("Commande", [("id", "Integer"), ("client", "String")], primary_key=["id"]),
            _dataset(
                "Tarif",
                [("pays", "String"), ("mode", "String"), ("prix", "Decimal")],
                primary_key=["pays", "mode"],
            ),
        ],
        relationships=[
            Relationship("colis_commande", "Colis", "Commande", ["commande_id"], ["id"]),
            Relationship("colis_tarif", "Colis", "Tarif", ["pays", "mode"], ["pays", "mode"]),
        ],
    )


def _noms_libres() -> Domain:
    """Des noms que Mermaid ne lirait pas tels quels : espaces, accents, chiffre en tête,
    mots réservés de la grammaire, champ nommé comme une clé, champ sans type."""
    return Domain(
        name="essai",
        datasets=[
            _dataset("Client web", [("id", "Integer"), ("date de création", "Date")]),
            _dataset("class", [("pk", "Integer"), ("FK", "String"), ("libre", "")]),
            _dataset("end", [("id", "Integer")], consultable=False),
            _dataset("1er essai", []),
            _dataset("Été", [("n°", "Integer")]),
            _dataset("Client-web", [("id", "Integer")]),
            _dataset("ONE", [("to", "String")]),
            _dataset("Taux %", [("id", "Integer")]),
        ],
        relationships=[
            Relationship('lien "cité" %% 100 %', "Client web", "class", ["id"], ["pk"]),
            Relationship("boucle", "end", "end", ["id"], ["id"]),
        ],
    )


CASES = {
    "expedition": _expedition,
    "noms_libres": _noms_libres,
    "vide": lambda: Domain(name="vide"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_texte_genere_egal_au_fichier_d_or(name: str) -> None:
    """Le fichier d'or est ce que la bibliothèque Mermaid relit côté frontend."""
    assert domain_diagram(CASES[name]()).mermaid == (GOLDEN / f"{name}.mmd").read_text("utf-8")


def test_trois_entites_deux_relations_dans_le_bon_sens() -> None:
    """Critère 1 : `from` (côté plusieurs) `}o--||` `to` (côté un), libellé = le nom."""
    diagram = domain_diagram(_expedition())
    assert [e.id for e in diagram.entities] == ["Colis", "Commande", "Tarif"]
    assert [r.relationship for r in diagram.relations] == ["colis_commande", "colis_tarif"]
    lines = diagram.mermaid.splitlines()
    assert lines[0] == "erDiagram"
    assert f'  Colis {MANY_TO_ONE} Commande : "colis_commande"' in lines
    assert f'  Colis {MANY_TO_ONE} Tarif : "colis_tarif"' in lines
    # Chaque relation est précédée de son identifiant, celui que l'écran reçoit.
    for relation in diagram.relations:
        assert RELATION_ID.match(relation.id)
        at = lines.index(f"  %% @{relation.id}")
        assert f': "{relation.relationship}"' in lines[at + 1]


def test_attributs_types_et_cles() -> None:
    """Type Ossie, PK pour la clé primaire déclarée, FK pour les `from_columns`."""
    lines = domain_diagram(_expedition()).mermaid.splitlines()
    assert "    Integer id PK" in lines
    assert "    Integer commande_id FK" in lines
    # Clé composée : chaque colonne porte sa marque ; `pays` est PK chez Tarif, FK chez Colis.
    assert lines.count("    String pays FK") == 1 and lines.count("    String pays PK") == 1
    assert "    Decimal prix" in lines
    # La colonne visée (`to_columns`) n'est pas une clé étrangère.
    assert "    String client" in lines


def test_noms_ramenes_a_des_identifiants_surs() -> None:
    diagram = domain_diagram(_noms_libres())
    assert diagram.ids() == {
        "Client web": "Client_web",
        "class": "class_",
        "end": "end_",
        "1er essai": "D_1er_essai",
        "Été": "Ete",
        "Client-web": "Client_web_2",
        "ONE": "ONE_",
        "Taux %": "Taux",
    }
    text = diagram.mermaid
    # Le vrai nom reste le libellé affiché ; un nom déjà sûr n'a pas de libellé.
    assert '  Client_web["Client web"] {' in text
    assert '  D_1er_essai["1er essai"]\n' in text
    # Un champ nommé comme une clé Mermaid, ou hors des caractères sûrs : nom réduit, vrai
    # nom en commentaire.
    assert '    Integer pk_ "pk"' in text
    assert '    String FK_ "FK"' in text
    assert '    Date date_de_creation "date de création"' in text
    assert '    Integer n "n°"' in text
    # Mermaid refuse `%` dans le libellé d'une entité : signe pleine chasse (U+FF05).
    assert '  Taux["Taux \uff05"] {' in text
    # Sans type Ossie : le repère neutre.
    assert "    _ libre" in text
    # Un libellé de relation reste sur une ligne, sans guillemet double ni `%%`.
    assert "  Client_web }o--|| class_ : \"lien 'cité' % 100 %\"" in text
    # Relation d'un dataset vers lui-même.
    assert '  end_ }o--|| end_ : "boucle"' in text
    assert [(e.dataset, e.consultable) for e in diagram.entities][2] == ("end", False)


def test_domaine_vide() -> None:
    """Critère 5 : aucun dataset → l'en-tête seul, sans erreur."""
    diagram = domain_diagram(Domain(name="vide"))
    assert diagram.mermaid == "erDiagram\n"
    assert diagram.entities == () and diagram.relations == ()
    assert diagram.extend({"Fantome": {"x": 1, "y": 2}}) == {"version": 1, "items": {}}


def test_relationship_sans_dataset_non_dessinee() -> None:
    domain = _expedition()
    domain.relationships.append(Relationship("perdue", "Colis", "Absent", ["id"], ["id"]))
    diagram = domain_diagram(domain)
    assert diagram.skipped == ("perdue",)
    assert "perdue" not in diagram.mermaid and "Absent" not in diagram.mermaid
    # Sa colonne `from_columns` marque tout de même le champ : la relationship existe.
    assert "    Integer id PK, FK" in diagram.mermaid


def test_identifiants_de_relation_stables_et_uniques() -> None:
    first, second = domain_diagram(_expedition()), domain_diagram(_expedition())
    assert first.relations == second.relations
    assert len({r.id for r in first.relations}) == 2
    # Retirer une relationship ne change pas l'identifiant de l'autre : la sélection et
    # l'annexe du composant survivent au rechargement.
    domain = _expedition()
    del domain.relationships[0]
    assert domain_diagram(domain).relations == (first.relations[1],)
    taken: set[str] = set()
    one = relation_id("même clé", taken)
    other = relation_id("même clé", taken)
    assert one != other and RELATION_ID.match(one) and RELATION_ID.match(other)


def test_mise_en_page_vers_l_annexe_du_composant() -> None:
    """Les positions rangées par dataset deviennent `items.<id>.position` (contrat)."""
    diagram = domain_diagram(_noms_libres())
    stored = {
        "Client web": {"x": 40, "y": 16},
        "class": {"x": 320.0, "y": 16.5},
        "Retiré du domaine": {"x": 1, "y": 1},
        "end": {"x": "12", "y": 4},  # illisible : ignorée, la boîte sera placée seule
        "Été": {"x": True, "y": 4},
        "ONE": {"x": float("nan"), "y": 4},
    }
    assert diagram.extend(stored) == {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 40, "y": 16}},
            "class_": {"position": {"x": 320, "y": 16.5}},
        },
    }


def test_annexe_du_composant_vers_la_mise_en_page() -> None:
    """Seules les positions des datasets du domaine sont gardées : le diagramme ne possède
    en propre que sa mise en page."""
    diagram = domain_diagram(_noms_libres())
    extend = {
        "version": 1,
        "diagram": {"references": [{"cle": "x", "type": "y"}]},
        "items": {
            "Client_web": {"position": {"x": 48, "y": 24}, "description": "ignorée"},
            "class_": {"position": {"x": -8, "y": 0}},
            "Disparue": {"position": {"x": 1, "y": 1}},
            "end_": {"description": "sans position"},
            "r-abcd": {"reference": {"cle": "x", "type": "y"}},
        },
    }
    assert diagram.positions(extend) == {
        "Client web": {"x": 48, "y": 24},
        "class": {"x": -8, "y": 0},
    }
    for unreadable in (None, [], {"items": []}, {"items": {"Client_web": "non"}}):
        assert diagram.positions(unreadable) == {}
    # Aller-retour : ce que l'on range redonne la même annexe.
    assert diagram.extend(diagram.positions(extend)) == {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 48, "y": 24}},
            "class_": {"position": {"x": -8, "y": 0}},
        },
    }


def test_un_dataset_ajoute_ne_change_pas_les_identifiants_des_autres() -> None:
    """Critère 3 (côté texte) : ajouter un dataset garde les identifiants, donc les
    positions, des autres."""
    before = domain_diagram(_expedition())
    domain = _expedition()
    domain.datasets.append(_dataset("Client", [("id", "Integer")]))
    after = domain_diagram(domain)
    assert {k: v for k, v in after.ids().items() if k != "Client"} == before.ids()
    positions = {"Colis": {"x": 0, "y": 0}, "Tarif": {"x": 200, "y": 0}}
    assert after.extend(positions) == before.extend(positions)


def test_outils_du_texte() -> None:
    assert box_ids(["a", "A", "a b", "a-b", ""], frozenset(), "X") == {
        "a": "a",
        "A": "A_2",
        "a b": "a_b",
        "a-b": "a_b_2",
        "": "X",
    }
    assert quoted('deux\nlignes "et" \\ %%%') == "\"deux lignes 'et' / %\""
    assert box_label("Client", "Client") == "Client"
    assert box_label("a_b", 'a "b" 50 %') == "a_b[\"a 'b' 50 \uff05\"]"
    assert layout_extend({}, {"a": "a"}) == {"version": 1, "items": {}}
