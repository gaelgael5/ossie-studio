"""Diagrammes entité-relation des datasets : le texte Mermaid généré depuis les domaines, son
annexe « par référence » et le JSON Schema de chaque dataset (tickets docflow ca36a0b8,
5d908702, 947f7416 et 579e0064, epic dfd37035).

Le texte n'est jamais stocké : il est généré depuis le domaine lu par `domains/documents.py`.
Il ne porte pas les champs (décision de Gael du 5 décembre 2026 : boîtes par référence) :
l'annexe marque chaque entité `contenu: reference`, et le composant demande le contenu à
Ossie, qui rend le JSON Schema du dataset.

Les fichiers d'or (`tests/fixtures/urban_class/er/`) sont relus par le vrai parseur du
composant (`urban_class.parse`, ici et dans `test_urban_class_mount.py`) et par la
bibliothèque `mermaid` du frontend (`frontend/src/diagramTextMermaid.test.ts`).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import urban_class

from ossie_studio.diagram_text import (
    RELATION_ID,
    box_ids,
    box_label,
    layout_extend,
    layout_positions,
    quoted,
    relation_id,
)
from ossie_studio.domains.diagram import (
    MANY_TO_ONE,
    HandLink,
    chosen_diagram,
    dataset_diagram,
    dataset_key,
    dataset_schema,
    domain_diagram,
    neighbours,
    reference_ends,
    split_dataset_key,
)
from ossie_studio.domains.documents import (
    Dataset,
    Domain,
    DomainField,
    Reference,
    Relationship,
)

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
                "Article",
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
            Relationship("article_commande", "Article", "Commande", ["commande_id"], ["id"]),
            Relationship("article_tarif", "Article", "Tarif", ["pays", "mode"], ["pays", "mode"]),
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


def _classes() -> Domain:
    """Des datasets tirés de classes de code, reliés par des références (décision 8 de
    l'epic) : un champ, une liste, une référence d'un dataset à lui-même ; et une relation,
    pour voir les deux traits côte à côte."""
    return Domain(
        name="classes",
        datasets=[
            _dataset("Element A", [("id", "Integer"), ("nom", "String")], consultable=False),
            _dataset("Element B", [("id", "Integer"), ("parent", "")], consultable=False),
            _dataset("Element C", [("id", "Integer")], consultable=False),
            _dataset("Element D", [("id", "Integer"), ("a_id", "Integer")], consultable=False),
        ],
        relationships=[Relationship("d_vers_a", "Element D", "Element A", ["a_id"], ["id"])],
        references=[
            Reference("Element A_b", "Element A", "b", "Element B", "field", "n:1"),
            Reference("Element A_c", "Element A", "c", "Element C", "list", "1:n"),
            Reference("Element B_parent", "Element B", "parent", "Element B", "field", "n:1"),
        ],
    )


CASES: dict[str, Callable[[], Domain]] = {
    "classes": _classes,
    "expedition": _expedition,
    "noms_libres": _noms_libres,
    "vide": lambda: Domain(name="vide"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_texte_genere_egal_au_fichier_d_or(name: str) -> None:
    """Le fichier d'or est ce que le parseur du composant et Mermaid relisent."""
    assert domain_diagram(CASES[name]()).mermaid == (GOLDEN / f"{name}.mmd").read_text("utf-8")


@pytest.mark.parametrize("name", sorted(CASES))
def test_le_parseur_du_composant_retrouve_entites_et_relations(name: str) -> None:
    """Ce que `urban_class.parse` lit dans le texte est ce que l'écran reçoit à côté :
    mêmes identifiants d'entités, mêmes identifiants de relations, bon sens."""
    domain = CASES[name]()
    diagram = domain_diagram(domain)
    model = urban_class.parse(diagram.mermaid)
    assert model["genre"] == "er"
    assert [box["id"] for box in model["boxes"]] == [e.id for e in diagram.entities]
    assert [r["id"] for r in model["relations"]] == [r.id for r in diagram.relations]
    # Le texte ne porte aucun champ : le contenu vient de la référence.
    assert all(box["attributes"] == [] for box in model["boxes"])
    ids = {e.dataset: e.id for e in diagram.entities}
    drawn = [r for r in domain.relationships if r.name not in diagram.skipped]
    for relation, rel in zip(model["relations"], drawn, strict=False):
        assert (relation["from"], relation["to"]) == (ids[rel.from_dataset], ids[rel.to_dataset])
        assert relation["cardinality_er"] == {"from": "zero-or-more", "to": "exactly-one"}
        assert relation["identifying"] is True
    # Les références viennent après les relations, en trait pointillé (non identifiant).
    for relation in model["relations"][len(drawn) :]:
        assert relation["identifying"] is False


def test_trois_entites_deux_relations_dans_le_bon_sens() -> None:
    """Critère 1 : `from` (côté plusieurs) `}o--||` `to` (côté un), libellé = le nom."""
    diagram = domain_diagram(_expedition())
    assert [e.id for e in diagram.entities] == ["Article", "Commande", "Tarif"]
    assert [r.name for r in diagram.relations] == ["article_commande", "article_tarif"]
    assert {r.kind for r in diagram.relations} == {"relationship"}
    lines = diagram.mermaid.splitlines()
    assert lines[:4] == ["erDiagram", "  Article", "  Commande", "  Tarif"]
    assert f'  Article {MANY_TO_ONE} Commande : "article_commande"' in lines
    assert f'  Article {MANY_TO_ONE} Tarif : "article_tarif"' in lines
    # Chaque relation est précédée de son identifiant, celui que l'écran reçoit.
    for relation in diagram.relations:
        assert RELATION_ID.match(relation.id)
        at = lines.index(f"  %% @{relation.id}")
        assert f': "{relation.name}"' in lines[at + 1]


def test_annexe_chaque_entite_reference_son_dataset() -> None:
    """Boîtes par référence : `contenu: reference` et la clé du dataset, rien d'autre."""
    diagram = domain_diagram(_expedition())
    assert diagram.extend() == {
        "version": 1,
        "items": {
            name: {
                "contenu": "reference",
                "reference": {"cle": f"expedition/{name}", "type": "dataset", "nom": name},
            }
            for name in ("Article", "Commande", "Tarif")
        },
    }
    assert [e.key for e in diagram.entities] == [
        "expedition/Article",
        "expedition/Commande",
        "expedition/Tarif",
    ]
    # Un nom libre garde sa clé telle quelle : seule la boîte reçoit un nom Mermaid sûr.
    libres = domain_diagram(_noms_libres())
    assert libres.extend()["items"]["Client_web"]["reference"] == {
        "cle": "essai/Client web",
        "type": "dataset",
        "nom": "Client web",
    }
    payload = libres.payload()
    assert payload["extend"] == libres.extend()
    assert payload["entities"][2] == {
        "id": "end_",
        "domain": "essai",
        "dataset": "end",
        "consultable": False,
        "key": "essai/end",
        "found": True,
        # Ticket 2edcc93e : sa place se range sous le nom du dataset, pas sous `end_`.
        "place": "end",
    }


def test_cle_d_un_dataset() -> None:
    assert dataset_key("expedition", "Article") == "expedition/Article"
    assert split_dataset_key("expedition/Article") == ("expedition", "Article")
    # Le nom d'un dataset est libre : seul le premier `/` sépare le domaine.
    assert split_dataset_key("essai/a/b") == ("essai", "a/b")
    for wrong in ("", "expedition", "/Article", "expedition/"):
        assert split_dataset_key(wrong) is None


def test_schema_d_un_dataset_types_et_cles() -> None:
    """Ce que le délégué `schemaResolver` rend : une propriété par champ, dans l'ordre,
    `PK` pour la clé primaire déclarée, `FK` pour les `from_columns`."""
    domain = _expedition()
    article, commande, tarif = domain.datasets
    assert dataset_schema(domain, article) == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Article",
        "type": "object",
        "properties": {
            "id": {"type": "integer", "x-ossie-type": "Integer", "x-keys": ["PK"]},
            "commande_id": {"type": "integer", "x-ossie-type": "Integer", "x-keys": ["FK"]},
            "pays": {"type": "string", "x-ossie-type": "String", "x-keys": ["FK"]},
            "mode": {"type": "string", "x-ossie-type": "String", "x-keys": ["FK"]},
        },
    }
    assert list(dataset_schema(domain, article)["properties"]) == [
        "id",
        "commande_id",
        "pays",
        "mode",
    ]
    # La colonne visée (`to_columns`) n'est pas une clé étrangère ; clé composée : chaque
    # colonne porte sa marque.
    assert dataset_schema(domain, commande)["properties"]["client"] == {
        "type": "string",
        "x-ossie-type": "String",
    }
    properties = dataset_schema(domain, tarif)["properties"]
    assert properties["pays"]["x-keys"] == ["PK"] and properties["mode"]["x-keys"] == ["PK"]
    assert properties["prix"] == {"type": "number", "x-ossie-type": "Decimal"}


def test_schema_types_ossie_cles_uniques_et_dataset_virtuel() -> None:
    dataset = Dataset(
        name="Mesure",
        source="",
        consultable=False,
        derived=False,
        fields=[
            DomainField(name=n, expression=n, datatype=t)
            for n, t in (
                ("jour", "Date"),
                ("heure", "Time"),
                ("instant", "DateTime"),
                ("instant_tz", "DateTimeTz"),
                ("ratio", "Float"),
                ("actif", "Boolean"),
                ("charge", "Opaque"),
                ("libre", ""),
                ("code", "String"),
            )
        ],
        primary_key=["code"],
        unique_keys=[["jour", "code"]],
    )
    schema = dataset_schema(Domain(name="essai", datasets=[dataset]), dataset)
    # Un dataset virtuel est marqué dans son libellé.
    assert schema["title"] == "Mesure (virtuel)"
    properties = schema["properties"]
    assert properties["jour"] == {
        "type": "string",
        "format": "date",
        "x-ossie-type": "Date",
        "x-keys": ["UK"],
    }
    assert properties["heure"] == {"type": "string", "format": "time", "x-ossie-type": "Time"}
    assert properties["instant"]["format"] == properties["instant_tz"]["format"] == "date-time"
    assert properties["ratio"] == {"type": "number", "format": "double", "x-ossie-type": "Float"}
    assert properties["actif"] == {"type": "boolean", "x-ossie-type": "Boolean"}
    assert properties["charge"] == {"type": "object", "x-ossie-type": "Opaque"}
    # Sans type Ossie : aucune déclaration, le composant choisit ce qu'il affiche.
    assert properties["libre"] == {}
    assert properties["code"]["x-keys"] == ["PK", "UK"]


def test_noms_ramenes_a_des_identifiants_surs() -> None:
    domain = _noms_libres()
    diagram = domain_diagram(domain)
    assert {e.dataset: e.id for e in diagram.entities} == {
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
    # Le vrai nom reste le libellé affiché ; un dataset virtuel est marqué.
    assert '  Client_web["Client web"]\n' in text
    assert '  D_1er_essai["1er essai"]\n' in text
    assert '  end_["end (virtuel)"]\n' in text
    # Mermaid refuse `%` dans le libellé d'une entité : signe pleine chasse (U+FF05).
    assert '  Taux["Taux \uff05"]\n' in text
    # Un libellé de relation reste sur une ligne, sans guillemet double ni `%%`.
    assert "  Client_web }o--|| class_ : \"lien 'cité' % 100 %\"" in text
    # Relation d'un dataset vers lui-même.
    assert '  end_ }o--|| end_ : "boucle"' in text
    # Les champs gardent leur nom tel quel : ils ne passent pas par le texte.
    assert list(dataset_schema(domain, domain.datasets[1])["properties"]) == ["pk", "FK", "libre"]
    assert list(dataset_schema(domain, domain.datasets[0])["properties"]) == [
        "id",
        "date de création",
    ]


def test_domaine_vide() -> None:
    """Critère 5 : aucun dataset → l'en-tête seul, sans erreur."""
    diagram = domain_diagram(Domain(name="vide"))
    assert diagram.mermaid == "erDiagram\n"
    assert diagram.entities == () and diagram.relations == ()
    assert diagram.extend() == {"version": 1, "items": {}}


def test_relationship_sans_dataset_non_dessinee() -> None:
    domain = _expedition()
    domain.relationships.append(Relationship("perdue", "Article", "Absent", ["id"], ["id"]))
    diagram = domain_diagram(domain)
    assert diagram.skipped == ("perdue",)
    assert "perdue" not in diagram.mermaid and "Absent" not in diagram.mermaid
    # Sa colonne `from_columns` marque tout de même le champ : la relationship existe.
    assert dataset_schema(domain, domain.datasets[0])["properties"]["id"]["x-keys"] == ["PK", "FK"]


def test_identifiants_de_relation_stables_et_uniques() -> None:
    first, second = domain_diagram(_expedition()), domain_diagram(_expedition())
    assert first.relations == second.relations
    assert len({r.id for r in first.relations}) == 2
    # Retirer une relationship ne change pas l'identifiant de l'autre : la sélection du
    # composant survit au rechargement.
    domain = _expedition()
    del domain.relationships[0]
    assert domain_diagram(domain).relations == (first.relations[1],)
    taken: set[str] = set()
    one = relation_id("même clé", taken)
    other = relation_id("même clé", taken)
    assert one != other and RELATION_ID.match(one) and RELATION_ID.match(other)


def test_un_dataset_ajoute_ne_change_pas_les_identifiants_des_autres() -> None:
    """Critère 3 (côté texte) : ajouter un dataset garde les identifiants des autres."""
    before = domain_diagram(_expedition())
    domain = _expedition()
    domain.datasets.append(_dataset("Client", [("id", "Integer")]))
    after = domain_diagram(domain)
    assert after.entities[:3] == before.entities
    assert after.relations == before.relations


def _revision_after(change: Callable[[Domain], object]) -> str:
    domain = _expedition()
    change(domain)
    return domain_diagram(domain).revision


def test_l_empreinte_change_avec_ce_que_le_diagramme_montre() -> None:
    """`revision` : la même pour le même domaine ; autre dès qu'un champ, un type, une clé,
    un dataset ou une relationship change — y compris ce que le texte ne porte pas."""
    reference = domain_diagram(_expedition())
    assert reference.revision == domain_diagram(_expedition()).revision
    assert len(reference.revision) == 16
    changes: dict[str, Callable[[Domain], object]] = {
        "champ ajouté": lambda d: d.datasets[1].fields.append(
            DomainField(name="canal", expression="canal", datatype="String")
        ),
        "type changé": lambda d: setattr(d.datasets[1].fields[1], "datatype", "Integer"),
        "clé primaire changée": lambda d: setattr(d.datasets[1], "primary_key", ["client"]),
        "dataset ajouté": lambda d: d.datasets.append(_dataset("Client", [("id", "Integer")])),
        "relationship retirée": lambda d: d.relationships.pop(),
        "dataset devenu virtuel": lambda d: setattr(d.datasets[2], "consultable", False),
    }
    seen = {name: _revision_after(change) for name, change in changes.items()}
    assert reference.revision not in seen.values()
    assert len(set(seen.values())) == len(seen)
    # Un champ ajouté ne change pas le texte : seule l'empreinte le dit.
    domain = _expedition()
    domain.datasets[1].fields.append(DomainField(name="canal", expression="canal"))
    assert domain_diagram(domain).mermaid == reference.mermaid
    # Ce que le diagramme ne montre pas ne la change pas.
    domain = _expedition()
    domain.description = "Autre description"
    domain.datasets[0].description = "Autre"
    assert domain_diagram(domain).revision == reference.revision


def test_traduction_des_positions_entre_ossie_et_l_annexe() -> None:
    """Outils gardés pour le rangement de la mise en page (pas encore branché : la forme du
    rangement attend la décision de Gael, et le composant 0.1.0 ne fait pas déplacer une
    boîte) : positions rangées par nom ↔ `items.<id>.position` de l'annexe."""
    ids = {e.dataset: e.id for e in domain_diagram(_noms_libres()).entities}
    stored = {
        "Client web": {"x": 40, "y": 16},
        "class": {"x": 320.0, "y": 16.5},
        "Retiré du domaine": {"x": 1, "y": 1},
        "end": {"x": "12", "y": 4},  # illisible : ignorée, la boîte sera placée seule
        "Été": {"x": True, "y": 4},
        "ONE": {"x": float("nan"), "y": 4},
    }
    assert layout_extend(stored, ids) == {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 40, "y": 16}},
            "class_": {"position": {"x": 320, "y": 16.5}},
        },
    }
    extend = {
        "version": 1,
        "items": {
            "Client_web": {"position": {"x": 48, "y": 24}, "contenu": "reference"},
            "class_": {"position": {"x": -8, "y": 0}},
            "Disparue": {"position": {"x": 1, "y": 1}},
            "end_": {"contenu": "reference"},
        },
    }
    assert layout_positions(extend, ids) == {
        "Client web": {"x": 48, "y": 24},
        "class": {"x": -8, "y": 0},
    }
    for unreadable in (None, [], {"items": []}, {"items": {"Client_web": "non"}}):
        assert layout_positions(unreadable, ids) == {}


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


# --- Références (décision 8 de l'epic) --------------------------------------------------


def test_references_dessinees_en_pointille_distinctes_des_relations() -> None:
    """Une référence se distingue à l'œil d'une relation : trait pointillé (`..`), libellé =
    son nom ; une relation garde le trait plein (`--`)."""
    diagram = domain_diagram(_classes())
    lines = diagram.mermaid.splitlines()
    assert '  Element_D }o--|| Element_A : "d_vers_a"' in lines
    assert '  Element_A }o..|| Element_B : "Element A_b"' in lines
    assert '  Element_A ||..o{ Element_C : "Element A_c"' in lines
    # Une référence d'un dataset à lui-même : une boîte, une liaison sur elle-même.
    assert '  Element_B }o..|| Element_B : "Element B_parent"' in lines
    assert [(r.kind, r.name) for r in diagram.relations] == [
        ("relationship", "d_vers_a"),
        ("reference", "Element A_b"),
        ("reference", "Element A_c"),
        ("reference", "Element B_parent"),
    ]
    assert diagram.relations[1].source == "classes/Element A"
    assert diagram.relations[1].target == "classes/Element B"
    payload = diagram.payload()
    assert payload["relations"][1] == {
        "id": diagram.relations[1].id,
        "kind": "reference",
        "name": "Element A_b",
        "domain": "classes",
        "from": "classes/Element A",
        "to": "classes/Element B",
    }


def test_bouts_d_une_reference() -> None:
    def ref(kind: str, cardinality: str) -> Reference:
        return Reference("r", "A", "f", "B", kind, cardinality)

    assert reference_ends(ref("field", "n:1")) == "}o..||"
    assert reference_ends(ref("list", "1:n")) == "||..o{"
    assert reference_ends(ref("field", "1:1")) == "||..||"
    assert reference_ends(ref("map", "n:n")) == "}o..o{"
    assert reference_ends(ref("field", "* : 1")) == "}o..||"
    # Cardinalité absente ou illisible : d'après la nature du champ.
    assert reference_ends(ref("field", "")) == "}o..||"
    assert reference_ends(ref("list", "")) == "||..o{"
    assert reference_ends(ref("map", "plusieurs")) == "||..o{"


def test_reference_sans_dataset_non_dessinee() -> None:
    domain = _classes()
    domain.references.append(Reference("perdue", "Element A", "x", "Absent", "field"))
    diagram = domain_diagram(domain)
    assert diagram.skipped == ("perdue",)
    assert "perdue" not in diagram.mermaid


def test_identifiant_d_une_reference_distinct_d_une_relation_de_meme_nom() -> None:
    domain = _classes()
    domain.references.append(Reference("d_vers_a", "Element D", "a", "Element A", "field"))
    ids = [r.id for r in domain_diagram(domain).relations]
    assert len(set(ids)) == len(ids)
    # L'identifiant d'une relation ne change pas avec les références.
    alone = Domain(name="classes", datasets=domain.datasets, relationships=domain.relationships)
    assert domain_diagram(alone).relations[0].id == ids[0]


# --- Diagramme consultable depuis un dataset (ticket 947f7416) ------------------------


def _voisinage() -> Domain:
    """Element A relié à B et C par des relations, à D par une référence ; B et C reliés
    entre eux ; E relié à B seulement (voisin de second rang de A) ; F isolé ; G se
    référence lui-même."""
    names = ["Element A", "Element B", "Element C", "Element D", "Element E", "Element F"]
    datasets = [_dataset(n, [("id", "Integer"), ("x_id", "Integer")]) for n in names]
    datasets.append(_dataset("Element G", [("id", "Integer")], consultable=False))
    return Domain(
        name="voisins",
        datasets=datasets,
        relationships=[
            Relationship("a_b", "Element A", "Element B", ["x_id"], ["id"]),
            Relationship("c_a", "Element C", "Element A", ["x_id"], ["id"]),
            Relationship("b_c", "Element B", "Element C", ["x_id"], ["id"]),
            Relationship("e_b", "Element E", "Element B", ["x_id"], ["id"]),
        ],
        references=[
            Reference("a_d", "Element A", "d", "Element D", "field", "n:1"),
            Reference("g_g", "Element G", "parent", "Element G", "field", "n:1"),
        ],
    )


def test_dataset_et_ses_voisins_directs() -> None:
    """Critères 1, 2 et 8 : le dataset, ses voisins par relation (dans les deux sens) et par
    référence, et le lien entre deux voisins ; pas le voisin de second rang."""
    domain = _voisinage()
    assert neighbours(domain, "Element A") == ["Element B", "Element C", "Element D"]
    diagram = dataset_diagram(domain, domain.datasets[0])
    assert [e.dataset for e in diagram.entities] == [
        "Element A",
        "Element B",
        "Element C",
        "Element D",
    ]
    assert [(r.kind, r.name) for r in diagram.relations] == [
        ("relationship", "a_b"),
        ("relationship", "c_a"),
        ("relationship", "b_c"),
        ("reference", "a_d"),
    ]
    assert '  Element_A }o--|| Element_B : "a_b"' in diagram.mermaid
    assert '  Element_C }o--|| Element_A : "c_a"' in diagram.mermaid
    assert '  Element_A }o..|| Element_D : "a_d"' in diagram.mermaid
    assert "Element_E" not in diagram.mermaid
    # Les liens hors du diagramme ne sont pas dits « non dessinés ».
    assert diagram.skipped == ()
    # Mêmes identifiants de relation que dans le diagramme du domaine entier.
    whole = {r.name: r.id for r in domain_diagram(domain).relations}
    assert all(whole[r.name] == r.id for r in diagram.relations)


def test_dataset_sans_lien_une_seule_boite() -> None:
    """Critère 3."""
    domain = _voisinage()
    diagram = dataset_diagram(domain, domain.datasets[5])
    assert [e.dataset for e in diagram.entities] == ["Element F"]
    assert diagram.relations == ()
    assert diagram.mermaid == 'erDiagram\n  Element_F["Element F"]\n'


def test_dataset_qui_se_reference_lui_meme() -> None:
    """Critère 4 : une boîte et une liaison sur elle-même, pas de boîte en double ; un
    dataset virtuel s'ouvre aussi (critère 9)."""
    domain = _voisinage()
    diagram = dataset_diagram(domain, domain.datasets[6])
    assert [e.dataset for e in diagram.entities] == ["Element G"]
    assert [r.name for r in diagram.relations] == ["g_g"]
    assert '  Element_G }o..|| Element_G : "g_g"' in diagram.mermaid
    assert diagram.entities[0].consultable is False


def test_positions_d_un_diagramme_de_dataset_par_nom() -> None:
    """La mise en page d'un diagramme de dataset se range par nom de dataset ; une position
    d'un dataset qui n'est pas dans ce diagramme n'est pas donnée au composant (critère 6 :
    le nouveau voisin est placé par le composant, les autres gardent leur place)."""
    domain = _voisinage()
    diagram = dataset_diagram(domain, domain.datasets[0])
    stored = {"Element A": {"x": 16, "y": 16}, "Element E": {"x": 400, "y": 16}}
    extend = diagram.extend(stored)
    assert extend["items"]["Element_A"]["position"] == {"x": 16, "y": 16}
    assert "position" not in extend["items"]["Element_B"]
    assert "Element_E" not in extend["items"]
    assert diagram.positions(extend) == {"Element A": {"x": 16, "y": 16}}


# --- Diagramme ajouté à un domaine (ticket 579e0064) ----------------------------------


def _autre() -> Domain:
    return Domain(
        name="autre",
        datasets=[_dataset("Element A", [("id", "Integer")]), _dataset("Dataset B", [])],
        references=[Reference("b_a", "Dataset B", "a", "Element A", "field", "n:1")],
    )


def test_diagramme_ajoute_objets_de_plusieurs_domaines() -> None:
    """Critères 2 et 3 : des datasets choisis dans le domaine et dans un autre ; les liens
    Ossie entre eux sont reconstruits, et deux datasets de même nom dans deux domaines ont
    deux boîtes."""
    domains = {"voisins": _voisinage(), "autre": _autre()}
    objects = [
        ("voisins", "Element A"),
        ("voisins", "Element D"),
        ("autre", "Element A"),
        ("autre", "Dataset B"),
    ]
    diagram = chosen_diagram(objects, domains)
    assert [(e.domain, e.dataset, e.id) for e in diagram.entities] == [
        ("voisins", "Element A", "Element_A"),
        ("voisins", "Element D", "Element_D"),
        ("autre", "Element A", "Element_A_2"),
        ("autre", "Dataset B", "Dataset_B"),
    ]
    # Seuls les liens dont les deux bouts sont choisis, et jamais d'un domaine à l'autre.
    assert [(r.kind, r.domain, r.name) for r in diagram.relations] == [
        ("reference", "voisins", "a_d"),
        ("reference", "autre", "b_a"),
    ]
    assert '  Dataset_B }o..|| Element_A_2 : "b_a"' in diagram.mermaid
    # Les positions se rangent par clé de dataset.
    assert diagram.ids() == {
        "voisins/Element A": "Element_A",
        "voisins/Element D": "Element_D",
        "autre/Element A": "Element_A_2",
        "autre/Dataset B": "Dataset_B",
    }
    extend = diagram.extend({"autre/Element A": {"x": 40, "y": 60}})
    assert extend["items"]["Element_A_2"] == {
        "contenu": "reference",
        "reference": {"cle": "autre/Element A", "type": "dataset", "nom": "Element A"},
        "position": {"x": 40, "y": 60},
    }


def test_diagramme_ajoute_liens_propres() -> None:
    """Critère 4 : un lien ajouté à la main, même entre deux domaines, est dessiné avec son
    libellé ; un lien dont un bout n'est plus dans le diagramme ne l'est pas (critère 5)."""
    domains = {"voisins": _voisinage(), "autre": _autre()}
    objects = [("voisins", "Element F"), ("autre", "Dataset B")]
    links = [
        HandLink("voisins/Element F", "autre/Dataset B", "voir aussi"),
        HandLink("voisins/Element F", "voisins/Element A", "retiré"),
    ]
    diagram = chosen_diagram(objects, domains, links)
    assert [(r.kind, r.name, r.source, r.target) for r in diagram.relations] == [
        ("link", "voir aussi", "voisins/Element F", "autre/Dataset B")
    ]
    assert '  Element_F ||..|| Dataset_B : "voir aussi"' in diagram.mermaid
    model = urban_class.parse(diagram.mermaid)
    assert [r["id"] for r in model["relations"]] == [diagram.relations[0].id]


def test_diagramme_ajoute_dataset_introuvable() -> None:
    """Critère 7 : un dataset retiré de son domaine, ou un domaine disparu, donne une boîte
    « (introuvable) » sans contenu par référence ; le reste est dessiné."""
    domains = {"voisins": _voisinage(), "parti": None}
    objects = [("voisins", "Element A"), ("voisins", "Retiré"), ("parti", "Dataset B")]
    diagram = chosen_diagram(objects, domains)
    assert [(e.dataset, e.found) for e in diagram.entities] == [
        ("Element A", True),
        ("Retiré", False),
        ("Dataset B", False),
    ]
    assert '  Retire["Retiré (introuvable)"]' in diagram.mermaid
    assert diagram.extend()["items"]["Retire"] == {}
    assert diagram.payload()["entities"][1]["found"] is False
    urban_class.parse(diagram.mermaid)


def test_diagramme_ajoute_vide() -> None:
    diagram = chosen_diagram([], {})
    assert diagram.mermaid == "erDiagram\n"
    assert diagram.extend() == {"version": 1, "items": {}}
