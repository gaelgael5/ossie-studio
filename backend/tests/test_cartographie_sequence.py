"""Format et rangement d'un diagramme de séquence (ticket docflow 587af259, epic
« Cartographie — diagrammes de séquence ») : Mermaid pur gardé tel quel, annexe
`.extend.yaml` pour ce qui est propre à Ossie, clé propre, contrôles à la lecture.
L'exemple Mermaid est celui du contrat du composant `urban-sequence`."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.format import FORMAT_PATH
from ossie_studio.cartographie.sequence import (
    annex_path,
    delete_sequence,
    diagram_references,
    has_legacy_links,
    is_sequence_diagram,
    item_references,
    list_sequences,
    new_annex,
    new_sequence_mermaid,
    parse_sequence,
    read_annex,
    read_sequence,
    referenced_objects,
    save_sequence,
    sequence_path,
    sequence_summary,
    sequences_citing,
    sequences_citing_described,
    sequences_detailing,
    with_detail,
    with_name,
    with_references,
)
from ossie_studio.cartographie.space import read_cartographie

# L'exemple du contrat d'urban-sequence (`formats.diagramme.exemple`).
CONTRACT = """sequenceDiagram
  autonumber
  participant C as Client
  participant A as API
  %% @m-7f3a
  C->>A: Créer la commande
  %% @b-2k9d
  alt stock disponible
    %% @m-91c2
    A-->>C: 201 Created
  else rupture
    %% @m-0b44
    A-->>C: 409 Conflict
  end
"""

ANNEX = """version: 1
nom: Passage de commande
detaille: interaction-applicative/INT-COMMANDE
items:
  C:
    # Le site, côté client
    description: |
      Le **site** de vente.
    reference:
      cle: APP-BOUTIQUE
      type: application
      nom: Boutique
  A:
    reference:
      cle: APP-ERP
      type: application
      nom: ERP
  m-7f3a:
    description: Premier appel.
    reference:
      cle: FLX-COMMANDE
      type: flux
      nom: Commande
"""

# La même annexe écrite avant le ticket 481c0dc1 : les anciennes clés `objet` et `flux`.
LEGACY_ANNEX = """version: 1
nom: Passage de commande
detaille: interaction-applicative/INT-COMMANDE
items:
  C:
    # Le site, côté client
    description: |
      Le **site** de vente.
    objet: application/APP-BOUTIQUE
  A:
    objet: application/APP-ERP
  m-7f3a:
    description: Premier appel.
    flux: flux/FLX-COMMANDE
"""

TYPES = {
    "interaction-applicative": (
        "title: Interaction applicative\nx-archimate: ApplicationInteraction\n"
        "x-details: sequence\ntype: object\n"
    ),
    "interaction-metier": "title: Échange\nx-archimate: BusinessInteraction\ntype: object\n",
    "application": "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
    "flux": "title: Flux\nx-archimate: Flow\ntype: object\n",
    "acces": "title: Accès\nx-archimate: Access\ntype: object\n",
}
OBJECTS = {
    "interaction-applicative/INT-COMMANDE": (
        "cle: INT-COMMANDE\ntype: interaction-applicative\nnom: Commande\n"
    ),
    "interaction-metier/INT-ACCUEIL": "cle: INT-ACCUEIL\ntype: interaction-metier\nnom: Accueil\n",
    "application/APP-BOUTIQUE": "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n",
    "application/APP-ERP": "cle: APP-ERP\ntype: application\nnom: ERP\n",
    "flux/FLX-COMMANDE": (
        "cle: FLX-COMMANDE\ntype: flux\nsource: application/APP-BOUTIQUE\n"
        "cible: application/APP-ERP\nnom: Commande\n"
    ),
    "acces/ACC-LECTURE": (
        "cle: ACC-LECTURE\ntype: acces\nsource: application/APP-BOUTIQUE\n"
        "cible: application/APP-ERP\nnom: Lit\n"
    ),
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    files = {f"cartographie/types/{slug}.schema.yaml": text for slug, text in TYPES.items()}
    for ref, text in OBJECTS.items():
        type_slug, key = ref.split("/")
        files[f"cartographie/objets/{type_slug}/{key.lower()}.yaml"] = text
    files[FORMAT_PATH] = "version: 2\n"
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def _put(root: Path, key: str, mermaid: str, annex: str | None) -> None:
    (root / sequence_path(key)).parent.mkdir(parents=True, exist_ok=True)
    (root / sequence_path(key)).write_text(mermaid, encoding="utf-8")
    if annex is not None:
        (root / annex_path(key)).write_text(annex, encoding="utf-8")


def _codes(root: Path, key: str) -> list[str]:
    return [p.code for p in read_sequence(root, key).problems]


def test_rangement_et_lecture_du_couple_de_fichiers(root: Path) -> None:
    """Le Mermaid du contrat et son annexe se lisent sans signalement ; Ossie n'en tire que
    ce que dit l'annexe (nom, rattachement, liens)."""
    assert sequence_path("SEQ-COMMANDE") == "cartographie/sequences/seq-commande.mmd"
    assert annex_path("SEQ-COMMANDE") == "cartographie/sequences/seq-commande.extend.yaml"
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    read = read_sequence(root, "SEQ-COMMANDE")
    assert read.problems == []
    assert read.sequence is not None
    assert read.sequence.name == "Passage de commande"
    assert read.sequence.detail_of == "interaction-applicative/INT-COMMANDE"
    assert (read.sequence.participants_linked, read.sequence.messages_linked) == (2, 1)
    assert read.sequence.mermaid == CONTRACT
    assert list_sequences(root) == ["SEQ-COMMANDE"]
    assert sequences_detailing(root, "interaction-applicative/INT-COMMANDE") == ["SEQ-COMMANDE"]
    names = {o["ref"]: o["nom"] for o in referenced_objects(read.sequence, read_cartographie(root))}
    assert names == {
        "interaction-applicative/INT-COMMANDE": "Commande",
        "application/APP-BOUTIQUE": "Boutique",
        "application/APP-ERP": "ERP",
        "flux/FLX-COMMANDE": "Commande",
    }


def test_sans_annexe_et_non_rattachee(root: Path) -> None:
    """L'annexe est facultative : une séquence importée telle quelle n'est pas rattachée."""
    _put(root, "SEQ-BRUTE", CONTRACT, None)
    read = read_sequence(root, "SEQ-BRUTE")
    assert read.problems == []
    assert read.sequence is not None and read.sequence.detail_of is None
    assert sequence_summary(CONTRACT, None) == {
        "readable": True,
        "name": "",
        "description": "",
        "tags": [],
        "detail_of": None,
        "participants_linked": 0,
        "messages_linked": 0,
        "participants_count": 2,
        "messages_count": 3,
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (CONTRACT, True),
        ("%%{init: {'theme': 'dark'}}%%\n\nsequenceDiagram\n  A->>B: x\n", True),
        # Le parseur du composant n'admet que des blancs et des commentaires avant l'en-tête.
        ("---\ntitle: Commande\n---\nsequenceDiagram\n  A->>B: x\n", False),
        ("sequenceDiagram\n  end\n", False),
        ("flowchart LR\n  A --> B\n", False),
        ("", False),
        ("sequenceDiagrams\n", False),
    ],
)
def test_le_mermaid_est_lu_par_le_parseur_du_composant(text: str, expected: bool) -> None:
    assert is_sequence_diagram(text) is expected


def test_controles_a_la_lecture(root: Path) -> None:
    """Chaque référence de l'annexe est contrôlée contre la cartographie ; les types des
    participants ne sont pas restreints (Gael, 2 décembre 2026)."""
    _put(root, "SEQ-X", "flowchart LR\n  A --> B\n", None)
    assert _codes(root, "SEQ-X") == ["sequence_not_mermaid"]
    _put(root, "SEQ-X", CONTRACT, "items: [1, 2]\n")
    read = read_sequence(root, "SEQ-X")
    assert [(p.code, p.path) for p in read.problems] == [
        ("sequence_annex_unreadable", annex_path("SEQ-X"))
    ]
    bad = """version: 2
detaille: interaction-metier/INT-ACCUEIL
items:
  C:
    objet: application/APP-INCONNUE
  A:
    objet: interaction-metier/INT-ACCUEIL
  m-7f3a:
    flux: acces/ACC-LECTURE
  m-91c2:
    flux: flux/FLX-INCONNU
  m-0b44:
    objet: application/APP-ERP
  b-2k9d:
    flux: flux/FLX-COMMANDE
"""
    _put(root, "SEQ-X", CONTRACT, bad)
    problems = {(p.code, p.field) for p in read_sequence(root, "SEQ-X").problems}
    assert problems == {
        ("sequence_annex_version_unknown", "version"),
        # INT-ACCUEIL repose sur une interaction métier sans `x-details: sequence`.
        ("sequence_detail_not_sequence", "detaille"),
        ("sequence_object_unknown", "C"),
        ("sequence_flow_not_flow", "m-7f3a"),
        ("sequence_flow_unknown", "m-91c2"),
        ("sequence_object_not_on_participant", "m-0b44"),
        ("sequence_flow_not_on_message", "b-2k9d"),
    }
    # Un participant peut représenter un objet de n'importe quel type (ici une interaction).
    assert ("sequence_object_unknown", "A") not in problems
    _put(root, "SEQ-X", CONTRACT, "detaille: interaction-applicative/INT-ABSENTE\n")
    assert _codes(root, "SEQ-X") == ["sequence_detail_unknown"]


def test_ecrire_creer_importer_refus(root: Path) -> None:
    """Création : un Mermaid vide et son annexe ; un refus n'écrit rien."""
    save_sequence(
        root,
        "SEQ-NEUVE",
        new_sequence_mermaid(),
        new_annex("Nouvelle", "interaction-applicative/INT-COMMANDE"),
        create=True,
    )
    assert (root / sequence_path("SEQ-NEUVE")).read_text(encoding="utf-8") == "sequenceDiagram\n"
    assert read_annex(root, "SEQ-NEUVE") == {
        "version": 1,
        "nom": "Nouvelle",
        "detaille": "interaction-applicative/INT-COMMANDE",
    }
    with pytest.raises(CartographieError) as exists:
        save_sequence(root, "SEQ-NEUVE", CONTRACT, None, create=True)
    assert (exists.value.code, exists.value.status) == ("sequence_exists", 409)
    with pytest.raises(CartographieError) as missing:
        save_sequence(root, "SEQ-ABSENTE", CONTRACT, None, create=False)
    assert missing.value.code == "sequence_not_found"
    with pytest.raises(CartographieError) as key:
        save_sequence(root, "seq minuscule", CONTRACT, None, create=True)
    assert key.value.code == "sequence_key_invalid"
    with pytest.raises(CartographieError) as not_mermaid:
        save_sequence(root, "SEQ-AUTRE", "flowchart LR\n", None, create=True)
    assert not_mermaid.value.code == "sequence_not_mermaid"
    with pytest.raises(CartographieError) as invalid:
        save_sequence(
            root,
            "SEQ-AUTRE",
            CONTRACT,
            new_annex("Autre", "application/APP-ERP"),
            create=True,
        )
    assert invalid.value.code == "sequence_invalid"
    assert [p.code for p in invalid.value.problems] == ["sequence_detail_not_sequence"]
    assert not (root / sequence_path("SEQ-AUTRE")).exists()


def test_l_annexe_est_reecrite_sur_son_texte(root: Path) -> None:
    """Rattacher, renommer : seules les lignes qui changent bougent ; les descriptions,
    les clés inconnues et les commentaires de l'annexe sont gardés. Le Mermaid est écrit
    tel quel."""
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    annex = with_name(with_detail(read_annex(root, "SEQ-COMMANDE"), None), "Commande client")
    save_sequence(root, "SEQ-COMMANDE", CONTRACT, annex, create=False)
    text = (root / annex_path("SEQ-COMMANDE")).read_text(encoding="utf-8")
    assert text == ANNEX.replace("nom: Passage de commande", "nom: Commande client").replace(
        "detaille: interaction-applicative/INT-COMMANDE\n", ""
    )
    # Annexe absente de l'appel : gardée telle quelle.
    edited = CONTRACT.replace("Créer la commande", "Passer la commande")
    save_sequence(root, "SEQ-COMMANDE", edited, None, create=False)
    assert (root / sequence_path("SEQ-COMMANDE")).read_text(encoding="utf-8") == edited
    assert (root / annex_path("SEQ-COMMANDE")).read_text(encoding="utf-8") == text


def test_supprimer_retire_les_deux_fichiers(root: Path) -> None:
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    delete_sequence(root, "SEQ-COMMANDE")
    assert not (root / sequence_path("SEQ-COMMANDE")).exists()
    assert not (root / annex_path("SEQ-COMMANDE")).exists()
    assert (root / "cartographie/objets/application/app-erp.yaml").exists()
    with pytest.raises(CartographieError) as gone:
        delete_sequence(root, "SEQ-COMMANDE")
    assert gone.value.code == "sequence_not_found"


def test_entree_d_annexe_orpheline_signalee_sans_bloquer(root: Path) -> None:
    """Une entrée d'annexe dont l'item n'est pas dans le diagramme (lu par le parseur du
    composant) est signalée en avertissement : l'écriture passe, l'entrée est gardée."""
    annex = "items:\n  Z:\n    objet: application/APP-INCONNUE\n"
    _put(root, "SEQ-ORPHELINE", CONTRACT, annex)
    assert [(p.code, p.field) for p in read_sequence(root, "SEQ-ORPHELINE").problems] == [
        ("sequence_item_orphan", "Z")
    ]
    save_sequence(root, "SEQ-ORPHELINE", CONTRACT, None, create=False)
    assert (root / annex_path("SEQ-ORPHELINE")).read_text(encoding="utf-8") == annex


def test_lecture_par_le_parseur_et_apercu() -> None:
    """Le modèle vient du parseur du paquet urban-sequence : participants, messages (même
    dans un bloc) et l'aperçu de la liste."""
    sequence = parse_sequence(CONTRACT, ANNEX)
    assert sequence.participant_ids == {"C", "A"}
    assert sequence.item_ids("message") == {"m-7f3a", "m-91c2", "m-0b44"}
    assert (sequence.participants_count, sequence.messages_count) == (2, 3)
    preview = sequence.preview()
    assert [p["label"] for p in preview["participants"]] == ["Client", "API"]
    assert preview["messages"][0] == {"from": "C", "to": "A", "arrow": "solid-arrow"}
    assert preview["more"] is False
    with pytest.raises(CartographieError) as unreadable:
        parse_sequence("sequenceDiagram\n  alt x\n  A->>B: y\n", None)
    assert unreadable.value.code == "sequence_unreadable"
    assert "ligne 2" in str(unreadable.value.detail["detail"])


def test_la_validation_avant_publication_voit_les_sequences(root: Path) -> None:
    """La règle « carto » de la publication remonte les signalements des séquences :
    une référence cassée bloque, une séquence correcte ne dit rien."""
    from ossie_studio.doc_index.rules import CartoRule

    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    assert [f for f in CartoRule().check(root) if "sequences/" in f.path] == []
    _put(root, "SEQ-CASSEE", CONTRACT, "items:\n  m-7f3a:\n    flux: flux/FLX-ABSENT\n")
    found = [(f.level, f.message_code) for f in CartoRule().check(root) if "sequences/" in f.path]
    assert found == [("error", "sequence_flow_unknown")]


_REFERENCE = "    reference:\n      cle: {key}\n      type: application\n"
_PARTICIPANT_ABSENT = "items:\n  C:\n" + _REFERENCE.format(key="APP-ABSENTE")
_MESSAGE_NOT_FLOW = "items:\n  m-7f3a:\n" + _REFERENCE.format(key="APP-ERP")


@pytest.mark.parametrize(
    ("mermaid", "annex", "expected"),
    [
        # Le Mermaid se lit sans erreur (parseur du paquet urban-sequence).
        ("sequenceDiagram\n  alt x\n  A->>B: y\n", None, ("error", "sequence_unreadable")),
        # Chaque participant lié pointe vers un objet existant.
        (CONTRACT, _PARTICIPANT_ABSENT, ("error", "sequence_object_unknown")),
        # Chaque message lié pointe vers une relation Flux existante.
        (CONTRACT, _MESSAGE_NOT_FLOW, ("error", "sequence_flow_not_flow")),
        # Une entrée d'annexe sans item du diagramme : signalée, sans bloquer.
        (CONTRACT, "items:\n  Z:\n    description: x\n", ("warning", "sequence_item_orphan")),
    ],
)
def test_la_validation_propre_aux_sequences(
    root: Path, mermaid: str, annex: str | None, expected: tuple[str, str]
) -> None:
    """Ticket b81d7bf6 (« Écarts ») : ce que la règle « carto » de la publication contrôle
    d'une séquence, une seule fois par problème."""
    from ossie_studio.doc_index.rules import CartoRule

    _put(root, "SEQ-A", mermaid, annex)
    found = [(f.level, f.message_code) for f in CartoRule().check(root) if "sequences/" in f.path]
    assert found == [expected]


def test_origine_d_une_sequence_importee_depuis_raw() -> None:
    """Ticket 4ddec033 : l'origine (source, chemin de la copie sous `raw/diagrams/`) est
    une clé d'Ossie à la racine de l'annexe ; incomplète ou mal formée, elle est ignorée."""
    annex = new_annex("Commande", None, ("app", "docs/commande.mmd/1.mmd"))
    assert annex["origine"] == {"source": "app", "chemin": "docs/commande.mmd/1.mmd"}
    sequence = parse_sequence(CONTRACT, "origine:\n  source: app\n  chemin: docs/a.mmd/1.mmd\n")
    assert sequence.origin == {"source": "app", "path": "docs/a.mmd/1.mmd"}
    assert parse_sequence(CONTRACT, None).origin is None
    assert parse_sequence(CONTRACT, "origine: app\n").origin is None
    assert parse_sequence(CONTRACT, "origine:\n  source: app\n").origin is None
    assert "origine" not in new_annex("Commande")


# --- Objets liés au diagramme entier (ticket d5c307a2, urban-sequence 1.0.0) ---------------

LINKED = """version: 1
nom: Passage de commande
detaille: interaction-applicative/INT-COMMANDE
diagram:
  references:
    - cle: APP-ERP
      type: application
      nom: Ancien nom de l'ERP
    - cle: INT-COMMANDE
      type: interaction-applicative
      nom: Commande
items: {}
"""


def test_objets_lies_lus_avec_leur_nom_a_jour(root: Path) -> None:
    """Critères 1, 2 et 4 : `diagram.references` au format du composant `{ cle, type, nom }`,
    lu sans signalement ; l'objet détaillé peut aussi y figurer, `detaille` ne change pas ;
    le nom rendu à l'éditeur est celui de l'objet, pas celui de l'annexe."""
    _put(root, "SEQ-COMMANDE", CONTRACT, LINKED)
    read = read_sequence(root, "SEQ-COMMANDE")
    assert read.problems == []
    assert read.sequence is not None
    assert read.sequence.detail_of == "interaction-applicative/INT-COMMANDE"
    assert read.sequence.references_count == 2
    space = read_cartographie(root)
    assert diagram_references(read.sequence, space) == [
        {"cle": "APP-ERP", "type": "application", "nom": "ERP", "ref": "application/APP-ERP"},
        {
            "cle": "INT-COMMANDE",
            "type": "interaction-applicative",
            "nom": "Commande",
            "ref": "interaction-applicative/INT-COMMANDE",
        },
    ]
    # Les objets cités, noms à jour, comprennent les objets liés.
    assert {o["ref"] for o in referenced_objects(read.sequence, space)} == {
        "interaction-applicative/INT-COMMANDE",
        "application/APP-ERP",
    }
    # Renommer l'objet dans la cartographie : le nouveau nom est rendu.
    erp = root / "cartographie/objets/application/app-erp.yaml"
    erp.write_text("cle: APP-ERP\ntype: application\nnom: ERP central\n", encoding="utf-8")
    sequence = parse_sequence(CONTRACT, LINKED)
    assert diagram_references(sequence, read_cartographie(root))[0]["nom"] == "ERP central"


def test_objet_lie_retrouve_par_sa_cle_seule(root: Path) -> None:
    """Comme les rattachements BPMN : un type que l'objet n'a pas (annexe venue d'un autre
    espace) se rattrape par la clé seule si elle n'existe que dans un type."""
    annex = "diagram:\n  references:\n    - {cle: APP-BOUTIQUE, type: logiciel}\n"
    _put(root, "SEQ-AILLEURS", CONTRACT, annex)
    read = read_sequence(root, "SEQ-AILLEURS")
    assert read.problems == []
    assert read.sequence is not None
    refs = diagram_references(read.sequence, read_cartographie(root))
    assert refs == [
        {
            "cle": "APP-BOUTIQUE",
            "type": "logiciel",
            "nom": "Boutique",
            "ref": "application/APP-BOUTIQUE",
        }
    ]


def test_objets_lies_signales_a_la_lecture(root: Path) -> None:
    """Critères 6 et 9 : un objet introuvable et une référence sans `type` ou sans `cle`
    sont signalés à la lecture (place dans la liste), sans empêcher l'ouverture."""
    annex = """diagram:
  references:
    - {cle: APP-ERP, type: application, nom: ERP}
    - {cle: APP-ABSENTE, type: application, nom: Partie}
    - {cle: APP-BOUTIQUE}
    - {type: application, nom: Sans clé}
    - texte libre
"""
    _put(root, "SEQ-X", CONTRACT, annex)
    read = read_sequence(root, "SEQ-X")
    assert read.sequence is not None
    assert [(p.code, p.detail, p.field) for p in read.problems] == [
        ("sequence_reference_invalid", "3", "diagram"),
        ("sequence_reference_invalid", "4", "diagram"),
        ("sequence_reference_invalid", "5", "diagram"),
        ("sequence_reference_unknown", "application/APP-ABSENTE", "diagram"),
    ]
    # Seules les références complètes comptent comme objets liés.
    assert read.sequence.references_count == 2
    refs = diagram_references(read.sequence, read_cartographie(root))
    assert refs[1] == {"cle": "APP-ABSENTE", "type": "application", "nom": "Partie", "ref": None}
    # Une entrée du diagramme ou une liste qui n'a pas la bonne forme : signalée, l'écriture
    # passe.
    for broken in ("diagram: texte\n", "diagram:\n  references: texte\n"):
        _put(root, "SEQ-X", CONTRACT, broken)
        assert [(p.code, p.field) for p in read_sequence(root, "SEQ-X").problems] == [
            ("sequence_diagram_invalid", "diagram")
        ]
        save_sequence(root, "SEQ-X", CONTRACT, None, create=False)
    # Une entrée du diagramme sans références, ou avec d'autres clés de l'hôte : rien à dire.
    _put(root, "SEQ-X", CONTRACT, "diagram:\n  autre: valeur\n")
    assert _codes(root, "SEQ-X") == []


def test_objets_lies_ecrits_puis_retires(root: Path) -> None:
    """Critères 1, 3 et 6 : les objets liés partent avec l'annexe ; un objet introuvable
    n'empêche pas l'écriture ; une annexe sans entrée `diagram` la retire du fichier, le
    reste (nom, rattachement, items) ne bouge pas."""
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    annex = read_annex(root, "SEQ-COMMANDE")
    references = [
        {"cle": "APP-ERP", "type": "application", "nom": "ERP"},
        {"cle": "APP-SUPPRIMEE", "type": "application", "nom": "Supprimée"},
    ]
    save_sequence(
        root,
        "SEQ-COMMANDE",
        CONTRACT,
        {**annex, "diagram": {"references": references}},
        create=False,
    )
    written = read_annex(root, "SEQ-COMMANDE")
    assert written["diagram"] == {"references": references}
    assert {k: v for k, v in written.items() if k != "diagram"} == annex
    assert [p.code for p in read_sequence(root, "SEQ-COMMANDE").problems] == [
        "sequence_reference_unknown"
    ]
    # Le dernier objet retiré : le composant n'a plus d'entrée `diagram`.
    save_sequence(root, "SEQ-COMMANDE", CONTRACT, annex, create=False)
    assert (root / annex_path("SEQ-COMMANDE")).read_text(encoding="utf-8") == ANNEX


def test_la_fiche_d_un_objet_connait_les_sequences_qui_le_citent(root: Path) -> None:
    """Critère 7 : les séquences dont le diagramme cite l'objet, distinctes de celles qui
    le détaillent sans le citer."""
    _put(root, "SEQ-COMMANDE", CONTRACT, LINKED)
    _put(
        root,
        "SEQ-DETAIL",
        CONTRACT,
        "nom: Détail\ndetaille: interaction-applicative/INT-COMMANDE\n",
    )
    _put(
        root,
        "SEQ-ERP",
        CONTRACT,
        "diagram:\n  references:\n    - {cle: APP-ERP, type: application}\n",
    )
    assert sequences_citing(root, "application/APP-ERP") == [
        ("SEQ-COMMANDE", "Passage de commande"),
        ("SEQ-ERP", "SEQ-ERP"),
    ]
    assert sequences_citing(root, "interaction-applicative/INT-COMMANDE") == [
        ("SEQ-COMMANDE", "Passage de commande")
    ]
    assert sequences_detailing(root, "interaction-applicative/INT-COMMANDE") == [
        "SEQ-COMMANDE",
        "SEQ-DETAIL",
    ]
    assert sequences_citing(root, "application/APP-BOUTIQUE") == []


def test_sequences_citant_avec_description(root: Path) -> None:
    """Ticket 10c96fa1 : la description de la séquence entière (`diagram.description`)
    accompagne le nom ; vide si absente, et une annexe illisible ne fait rien échouer."""
    _put(
        root,
        "SEQ-A",
        CONTRACT,
        "diagram:\n  description: Le parcours d'achat.\n  references:\n"
        "    - {cle: APP-ERP, type: application}\n",
    )
    _put(
        root,
        "SEQ-B",
        CONTRACT,
        "diagram:\n  references:\n    - {cle: APP-ERP, type: application}\n",
    )
    _put(root, "SEQ-C", CONTRACT, "diagram: [\n")
    assert sequences_citing_described(root, "application/APP-ERP") == [
        ("SEQ-A", "SEQ-A", "Le parcours d'achat."),
        ("SEQ-B", "SEQ-B", ""),
    ]
    assert sequences_citing(root, "application/APP-ERP") == [("SEQ-A", "SEQ-A"), ("SEQ-B", "SEQ-B")]


# --- Lien d'un participant ou d'un message : `reference` (ticket 481c0dc1) ---------------


def _problems(root: Path, key: str) -> set[tuple[str, str, str]]:
    return {(p.code, p.detail, p.field) for p in read_sequence(root, key).problems}


def test_les_controles_s_appliquent_a_reference(root: Path) -> None:
    """Critères 6 et 7 : les contrôles d'`objet` et de `flux` s'appliquent à `reference`,
    avec leurs codes ; la sorte du lien suit celle de l'item. Une référence incomplète est
    signalée sans faire planter l'ouverture."""
    bad = """items:
  C:
    reference: {cle: APP-INCONNUE, type: application}
  A:
    reference: {cle: INT-ACCUEIL, type: interaction-metier, nom: Accueil}
  m-7f3a:
    reference: {cle: ACC-LECTURE, type: acces, nom: Lit}
  m-91c2:
    reference: {cle: FLX-INCONNU, type: flux}
  m-0b44:
    reference: {cle: APP-ERP}
  b-2k9d:
    reference: {cle: FLX-COMMANDE, type: flux}
"""
    _put(root, "SEQ-X", CONTRACT, bad)
    read = read_sequence(root, "SEQ-X")
    assert read.sequence is not None
    assert {(p.code, p.detail, p.field) for p in read.problems} == {
        ("sequence_object_unknown", "application/APP-INCONNUE", "C"),
        # Un message lié à un objet qui n'est pas une relation Flux.
        ("sequence_flow_not_flow", "acces/ACC-LECTURE", "m-7f3a"),
        ("sequence_flow_unknown", "flux/FLX-INCONNU", "m-91c2"),
        ("sequence_item_reference_invalid", "m-0b44", "m-0b44"),
        # Une relation Flux sur un bloc : seul un message en porte une.
        ("sequence_flow_not_on_message", "flux/FLX-COMMANDE", "b-2k9d"),
    }
    # Un participant représente un objet de n'importe quel type (ici une interaction).
    assert (read.sequence.participants_linked, read.sequence.messages_linked) == (2, 3)
    # Un objet sur une note : seul un participant représente un objet.
    note = "sequenceDiagram\n  participant C as Client\n  %% @n-1a2b\n  Note over C: x\n"
    _put(
        root, "SEQ-N", note, "items:\n  n-1a2b:\n    reference: {cle: APP-ERP, type: application}\n"
    )
    assert _problems(root, "SEQ-N") == {
        ("sequence_object_not_on_participant", "application/APP-ERP", "n-1a2b")
    }


def test_reference_retrouvee_par_sa_cle_seule(root: Path) -> None:
    """Comme les objets liés au diagramme : une référence écrite avec un type que l'objet
    n'a pas se résout par sa clé seule ; noms à jour pour l'éditeur et la fiche."""
    annex = """items:
  C:
    reference: {cle: APP-BOUTIQUE, type: logiciel, nom: Ancien nom}
  m-7f3a:
    reference: {cle: FLX-COMMANDE, type: flux, nom: Commande}
  A:
    reference: {cle: APP-SUPPRIMEE, type: application, nom: Supprimée}
"""
    _put(root, "SEQ-C", CONTRACT, annex)
    read = read_sequence(root, "SEQ-C")
    assert read.sequence is not None
    assert [(p.code, p.field) for p in read.problems] == [("sequence_object_unknown", "A")]
    space = read_cartographie(root)
    assert item_references(read.sequence, space) == [
        {
            "item": "C",
            "cle": "APP-BOUTIQUE",
            "type": "logiciel",
            "nom": "Boutique",
            "ref": "application/APP-BOUTIQUE",
        },
        {
            "item": "m-7f3a",
            "cle": "FLX-COMMANDE",
            "type": "flux",
            "nom": "Commande",
            "ref": "flux/FLX-COMMANDE",
        },
        # Introuvable : le nom de l'annexe, pas d'objet.
        {
            "item": "A",
            "cle": "APP-SUPPRIMEE",
            "type": "application",
            "nom": "Supprimée",
            "ref": None,
        },
    ]
    names = {o["ref"] for o in referenced_objects(read.sequence, space)}
    assert names == {"application/APP-BOUTIQUE", "flux/FLX-COMMANDE"}
    # La fiche d'un objet connaît les séquences dont un participant ou un message le cite.
    assert sequences_citing(root, "application/APP-BOUTIQUE") == [("SEQ-C", "SEQ-C")]
    assert sequences_citing(root, "FLX-COMMANDE") == [("SEQ-C", "SEQ-C")]
    assert sequences_citing(root, "application/APP-ERP") == []


def test_annexe_ancienne_lue_comme_la_reference_equivalente(root: Path) -> None:
    """Critère 5 : une annexe avec `objet` et `flux` se lit comme si elle portait la
    référence équivalente (nombres, contrôles, fiche) ; la lire ne réécrit rien."""
    _put(root, "SEQ-COMMANDE", CONTRACT, LEGACY_ANNEX)
    read = read_sequence(root, "SEQ-COMMANDE")
    assert read.problems == []
    assert read.sequence is not None
    assert (read.sequence.participants_linked, read.sequence.messages_linked) == (2, 1)
    citing = sequences_citing(root, "flux/FLX-COMMANDE")
    assert citing == [("SEQ-COMMANDE", "Passage de commande")]
    space = read_cartographie(root)
    assert has_legacy_links(read.sequence.annex)
    converted = with_references(read.sequence.annex, read.sequence, space)
    assert converted["items"] == {
        "C": {
            "description": "Le **site** de vente.\n",
            "reference": {"cle": "APP-BOUTIQUE", "type": "application", "nom": "Boutique"},
        },
        "A": {"reference": {"cle": "APP-ERP", "type": "application", "nom": "ERP"}},
        "m-7f3a": {
            "description": "Premier appel.",
            "reference": {"cle": "FLX-COMMANDE", "type": "flux", "nom": "Commande"},
        },
    }
    assert {k: v for k, v in converted.items() if k != "items"} == {
        "version": 1,
        "nom": "Passage de commande",
        "detaille": "interaction-applicative/INT-COMMANDE",
    }
    # Une annexe sans ancienne clé est rendue telle quelle (même objet).
    current = parse_sequence(CONTRACT, ANNEX)
    assert not has_legacy_links(current.annex)
    assert with_references(current.annex, current, space) is current.annex
    assert (root / annex_path("SEQ-COMMANDE")).read_text(encoding="utf-8") == LEGACY_ANNEX


def test_enregistrer_une_annexe_ancienne_ecrit_la_reference(root: Path) -> None:
    """Critère 5 : au premier enregistrement, la référence est écrite et l'ancienne clé
    retirée ; le reste de l'annexe ne bouge pas (descriptions, commentaire, `nom`,
    `detaille`, `origine`, `diagram`)."""
    legacy = LEGACY_ANNEX.replace(
        "items:\n",
        "origine:\n  source: app\n  chemin: docs/commande.mmd/1.mmd\n"
        "diagram:\n  references:\n  - cle: APP-ERP\n    type: application\n    nom: ERP\n"
        "items:\n",
    )
    _put(root, "SEQ-COMMANDE", CONTRACT, legacy)
    save_sequence(root, "SEQ-COMMANDE", CONTRACT, read_annex(root, "SEQ-COMMANDE"), create=False)
    text = (root / annex_path("SEQ-COMMANDE")).read_text(encoding="utf-8")
    expected = (
        legacy.replace(
            "    objet: application/APP-BOUTIQUE\n",
            "    reference:\n      cle: APP-BOUTIQUE\n      type: application\n"
            "      nom: Boutique\n",
        )
        .replace(
            "    objet: application/APP-ERP\n",
            "    reference:\n      cle: APP-ERP\n      type: application\n      nom: ERP\n",
        )
        .replace(
            "    flux: flux/FLX-COMMANDE\n",
            "    reference:\n      cle: FLX-COMMANDE\n      type: flux\n      nom: Commande\n",
        )
    )
    assert text == expected
    assert "objet:" not in text and "flux:" not in text
    assert read_sequence(root, "SEQ-COMMANDE").problems == []
    # Une entrée qui porte déjà `reference` perd l'ancienne clé : une seule représentation.
    both = {
        "version": 1,
        "items": {
            "C": {
                "reference": {"cle": "APP-ERP", "type": "application", "nom": "ERP"},
                "objet": "application/APP-BOUTIQUE",
            }
        },
    }
    save_sequence(root, "SEQ-COMMANDE", CONTRACT, both, create=False)
    assert read_annex(root, "SEQ-COMMANDE")["items"] == {
        "C": {"reference": {"cle": "APP-ERP", "type": "application", "nom": "ERP"}}
    }


def test_un_lien_casse_deja_ecrit_n_empeche_pas_l_enregistrement(root: Path) -> None:
    """Critère 6 : une référence vers un objet ou une relation qui n'existe plus est
    signalée, et l'enregistrement reste possible ; une nouvelle référence cassée (ou
    incomplète) est refusée, rien n'est écrit."""
    annex = """items:
  C:
    reference: {cle: APP-SUPPRIMEE, type: application, nom: Supprimée}
  m-7f3a:
    flux: flux/FLX-SUPPRIME
  A:
    reference: {cle: APP-ERP}
"""
    _put(root, "SEQ-C", CONTRACT, annex)
    assert _problems(root, "SEQ-C") == {
        ("sequence_object_unknown", "application/APP-SUPPRIMEE", "C"),
        ("sequence_flow_unknown", "flux/FLX-SUPPRIME", "m-7f3a"),
        ("sequence_item_reference_invalid", "A", "A"),
    }
    edited = CONTRACT.replace("Créer la commande", "Passer la commande")
    save_sequence(root, "SEQ-C", edited, read_annex(root, "SEQ-C"), create=False)
    assert (root / sequence_path("SEQ-C")).read_text(encoding="utf-8") == edited
    # L'ancienne clé introuvable devient la référence écrite (clé et type).
    assert read_annex(root, "SEQ-C")["items"]["m-7f3a"] == {
        "reference": {"cle": "FLX-SUPPRIME", "type": "flux"}
    }
    for item, entry in (
        ("m-91c2", {"reference": {"cle": "FLX-ABSENT", "type": "flux"}}),
        ("m-91c2", {"flux": "flux/FLX-ABSENT"}),
        ("m-0b44", {"reference": {"type": "flux"}}),
    ):
        broken = read_annex(root, "SEQ-C")
        broken["items"][item] = entry
        with pytest.raises(CartographieError) as refused:
            save_sequence(root, "SEQ-C", CONTRACT, broken, create=False)
        assert refused.value.code == "sequence_invalid"
        assert [p.field for p in refused.value.problems] == [item]
    assert (root / sequence_path("SEQ-C")).read_text(encoding="utf-8") == edited


def test_message_lie_a_un_objet_qui_n_est_pas_un_flux_refuse(root: Path) -> None:
    """Critère 7 : un message lié à un objet qui n'est pas une relation Flux est refusé à
    l'écriture (`sequence_flow_not_flow`)."""
    _put(root, "SEQ-C", CONTRACT, None)
    reference = {"cle": "APP-ERP", "type": "application"}
    annex = {"version": 1, "items": {"m-7f3a": {"reference": reference}}}
    with pytest.raises(CartographieError) as refused:
        save_sequence(root, "SEQ-C", CONTRACT, annex, create=False)
    assert [(p.code, p.field) for p in refused.value.problems] == [
        ("sequence_flow_not_flow", "m-7f3a")
    ]
