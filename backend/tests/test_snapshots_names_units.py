"""Les noms des objets que l'image montre comptent dans l'empreinte (ticket 540dbded,
décision de Gael du 10 décembre 2026 : « oui »).

Un modèle ArchiMate, un processus BPMN et le graphe d'une décision DMN dessinent les noms
à jour des objets de la cartographie, lus dans leurs fichiers à eux : renommer un objet
change l'image sans toucher au document. L'empreinte suit donc ces noms (et seulement
eux), et la publication qui touche un objet retrouve les documents exposés qui le
montrent. Espace, objets et documents abstraits et inventés."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.snapshots.genres import GENRES, fingerprint
from ossie_studio.snapshots.store import Snapshot, SnapshotStore
from ossie_studio.snapshots.sync import (
    STALE,
    candidates,
    classify,
    concerned,
    fingerprints,
    touched_documents,
    touched_objects,
)
from tests.test_snapshots_units import _snapshot

FIXTURES = Path(__file__).parent / "fixtures"
BPMN_IO = (FIXTURES / "bpmn" / "bpmn-io-rattache.bpmn").read_text(encoding="utf-8")
DMN_SAVED = (FIXTURES / "dmn" / "urban-dmn-enregistre.dmn").read_text(encoding="utf-8")

MODELS, PROCESSES, DECISIONS, SEQUENCES = "modeles", "processus", "decisions", "sequences"
MODEL = """\
id: MOD-VUE
nom: Vue de test
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/vue.graphique.yaml
documents:
- cartographie/objets/application/app-alpha.yaml
- cartographie/objets/document-metier/obj-beta.yaml
- cartographie/objets/acces/rel-alpha-beta.yaml
elements: [APP-ALPHA, OBJ-BETA]
relationships: [REL-ALPHA-BETA]
vues:
- id: VUE-1
  noeuds:
  - {id: N1, element: APP-ALPHA}
  - {id: N2, element: OBJ-BETA}
  connexions:
  - {id: C1, relationship: REL-ALPHA-BETA, de: N1, vers: N2}
"""
OBJECTS = {
    "application/app-alpha.yaml": "cle: APP-ALPHA\ntype: application\nnom: Alpha\n",
    "document-metier/obj-beta.yaml": "cle: OBJ-BETA\ntype: document-metier\nnom: Beta\n",
    "document-metier/obj-gamma.yaml": "cle: OBJ-GAMMA\ntype: document-metier\nnom: Gamma\n",
    "acces/rel-alpha-beta.yaml": (
        "cle: REL-ALPHA-BETA\ntype: acces\nsource: APP-ALPHA\ncible: OBJ-BETA\nnom: Lit\n"
    ),
    # Les objets que désignent les fichiers BPMN et DMN des exemples.
    "processus-metier/prc-prise-commande.yaml": (
        "cle: PRC-PRISE-COMMANDE\ntype: processus-metier\nnom: Prise de commande\n"
    ),
    "collaboration/col-vente-en-ligne.yaml": (
        "cle: COL-VENTE-EN-LIGNE\ntype: collaboration\nnom: Vente en ligne\n"
    ),
    "acteur/act-client.yaml": "cle: ACT-CLIENT\ntype: acteur\nnom: Client\n",
    "role/rol-vendeur.yaml": "cle: ROL-VENDEUR\ntype: role\nnom: Vendeur\n",
    "objet-metier/obj-commande.yaml": "cle: OBJ-COMMANDE\ntype: objet-metier\nnom: Commande\n",
    "decision/dec-remise.yaml": "cle: DEC-REMISE\ntype: decision\nnom: Remise\n",
    "document-metier/obj-client.yaml": "cle: OBJ-CLIENT\ntype: document-metier\nnom: Client\n",
    "principe/pri-regle.yaml": "cle: PRI-REGLE\ntype: principe\nnom: Règle\n",
}
PROCESS_KEY, DECISION_KEY = "PRC-VENTE-DETAIL", "DMN-REMISE"


def _object(root: Path, rel: str, text: str | None) -> None:
    path = root / "cartographie" / "objets" / rel
    if text is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _space(root: Path) -> Path:
    for rel, text in OBJECTS.items():
        _object(root, rel, text)
    for rel, text in (
        ("cartographie/modeles/vue.modele.yaml", MODEL),
        ("cartographie/modeles/vue.graphique.yaml", "vues: {}\n"),
        ("cartographie/processus/prc-vente-detail.bpmn", BPMN_IO),
        ("cartographie/decisions/dmn-remise.dmn", DMN_SAVED),
    ):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _print(root: Path, genre: str, key: str) -> str:
    found = fingerprint(root, GENRES[genre], key)
    assert found is not None
    return found


def _renamed(rel: str, name: str) -> str:
    before = OBJECTS[rel]
    old = next(line for line in before.splitlines() if line.startswith("nom: "))
    return before.replace(old, f"nom: {name}")


# --- L'empreinte ---------------------------------------------------------------------------


def test_modele_renommer_un_objet_dessine_change_l_empreinte(tmp_path: Path) -> None:
    root = _space(tmp_path)
    first = _print(root, MODELS, "vue")
    _object(root, "application/app-alpha.yaml", _renamed("application/app-alpha.yaml", "Alpha 2"))
    renamed = _print(root, MODELS, "vue")
    assert renamed != first
    # Une relation aussi : son nom est écrit sur le trait.
    _object(root, "acces/rel-alpha-beta.yaml", _renamed("acces/rel-alpha-beta.yaml", "Écrit"))
    assert _print(root, MODELS, "vue") not in (first, renamed)


def test_modele_ce_que_l_image_ne_montre_pas_ne_compte_pas(tmp_path: Path) -> None:
    """Un objet que le modèle ne dessine pas, ou une propriété qui n'est pas le nom."""
    root = _space(tmp_path)
    first = _print(root, MODELS, "vue")
    _object(root, "document-metier/obj-gamma.yaml", _renamed("document-metier/obj-gamma.yaml", "G"))
    _object(
        root,
        "application/app-alpha.yaml",
        OBJECTS["application/app-alpha.yaml"] + "documentation: Une note qui n'est pas dessinée\n",
    )
    assert _print(root, MODELS, "vue") == first


def test_modele_objet_supprime_change_l_empreinte_sans_erreur(tmp_path: Path) -> None:
    root = _space(tmp_path)
    first = _print(root, MODELS, "vue")
    _object(root, "document-metier/obj-beta.yaml", None)
    assert _print(root, MODELS, "vue") != first


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def test_modele_le_nom_ecrit_est_celui_de_la_regle(tmp_path: Path) -> None:
    """Le fichier de règles du modèle dit quelle valeur de l'objet s'écrit sur le nœud : le
    bloc de son type, sinon de son type ArchiMate, sinon `defaut`. Le `nom` ne compte plus
    quand la règle écrit autre chose ; la valeur désignée compte."""
    root = _space(tmp_path)
    _write(
        root,
        "cartographie/regles/standard.rules.yaml",
        "defaut:\n  name: $.cle\nelements:\n- type: application\n  name: $.proprietes.libelle\n",
    )
    alpha = "application/app-alpha.yaml"
    _object(root, alpha, OBJECTS[alpha] + "proprietes:\n  libelle: Libellé A\n")
    first = _print(root, MODELS, "vue")
    _object(root, alpha, _renamed(alpha, "Alpha 2") + "proprietes:\n  libelle: Libellé A\n")
    beta = "document-metier/obj-beta.yaml"
    _object(root, beta, _renamed(beta, "Beta 2"))
    assert _print(root, MODELS, "vue") == first
    _object(root, alpha, OBJECTS[alpha] + "proprietes:\n  libelle: Libellé B\n")
    assert _print(root, MODELS, "vue") != first


def test_modele_regle_du_type_archimate(tmp_path: Path) -> None:
    """Un bloc rangé sous le type ArchiMate du type de l'espace (`x-archimate`)."""
    root = _space(tmp_path)
    _write(
        root,
        "cartographie/types/application.schema.yaml",
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
    )
    _write(
        root,
        "cartographie/regles/standard.rules.yaml",
        "elements:\n- type: ApplicationComponent\n  name: $.proprietes.libelle\n",
    )
    alpha = "application/app-alpha.yaml"
    first = _print(root, MODELS, "vue")
    _object(root, alpha, _renamed(alpha, "Alpha 2"))
    assert _print(root, MODELS, "vue") == first
    _object(root, alpha, OBJECTS[alpha] + "proprietes:\n  libelle: Libellé\n")
    assert _print(root, MODELS, "vue") != first


def test_modele_etiquettes_du_type_de_relation(tmp_path: Path) -> None:
    """Les étiquettes d'un type de relation (`etiquettes` de son fichier d'extension,
    ticket 159bdc09) s'écrivent sur le trait : la valeur qu'elles désignent compte ; une
    étiquette en texte fixe ne dépend pas de l'objet."""
    root = _space(tmp_path)
    _write(
        root,
        "cartographie/types/acces.extend.yaml",
        "etiquettes:\n- valeur: $.proprietes.debit\n- valeur: Texte fixe\n",
    )
    rel = "acces/rel-alpha-beta.yaml"
    _object(root, rel, OBJECTS[rel] + "proprietes:\n  debit: faible\n  note: a\n")
    first = _print(root, MODELS, "vue")
    _object(root, rel, OBJECTS[rel] + "proprietes:\n  debit: faible\n  note: b\n")
    assert _print(root, MODELS, "vue") == first
    _object(root, rel, OBJECTS[rel] + "proprietes:\n  debit: fort\n  note: b\n")
    assert _print(root, MODELS, "vue") != first


def test_processus_noms_des_elements_rattaches(tmp_path: Path) -> None:
    """Un couloir, une piscine, un objet de données montrent le nom de leur objet ; le
    processus métier détaillé et la collaboration ne sont pas dessinés (bpmn-js ne trace ni
    le processus ni la collaboration) : les renommer ne change pas l'image."""
    root = _space(tmp_path)
    first = _print(root, PROCESSES, PROCESS_KEY)
    for rel in (
        "processus-metier/prc-prise-commande.yaml",
        "collaboration/col-vente-en-ligne.yaml",
    ):
        _object(root, rel, _renamed(rel, "Autre nom"))
    assert _print(root, PROCESSES, PROCESS_KEY) == first
    _object(root, "role/rol-vendeur.yaml", _renamed("role/rol-vendeur.yaml", "Vendeur conseil"))
    assert _print(root, PROCESSES, PROCESS_KEY) != first


def test_decision_noms_du_graphe(tmp_path: Path) -> None:
    """Une donnée d'entrée et une source de connaissance montrent le nom de leur objet ;
    l'objet détaillé (porté par `definitions`) n'est pas dessiné dans le graphe."""
    root = _space(tmp_path)
    first = _print(root, DECISIONS, DECISION_KEY)
    _object(root, "decision/dec-remise.yaml", _renamed("decision/dec-remise.yaml", "Autre"))
    assert _print(root, DECISIONS, DECISION_KEY) == first
    _object(root, "principe/pri-regle.yaml", _renamed("principe/pri-regle.yaml", "Règle 2"))
    second = _print(root, DECISIONS, DECISION_KEY)
    assert second != first
    _object(root, "document-metier/obj-client.yaml", None)
    assert _print(root, DECISIONS, DECISION_KEY) not in (first, second)


def test_reference_par_cle_seule_et_cle_ambigue(tmp_path: Path) -> None:
    """Une référence sans type se lit par sa clé seule si un seul type la porte, comme à
    l'ouverture (`resolve_reference`) ; ambiguë, elle ne désigne plus rien."""
    root = _space(tmp_path)
    bare = BPMN_IO.replace('cle="ROL-VENDEUR" type="role"', 'cle="ROL-VENDEUR"')
    assert bare != BPMN_IO
    (root / "cartographie/processus/prc-vente-detail.bpmn").write_text(bare, encoding="utf-8")
    first = _print(root, PROCESSES, PROCESS_KEY)
    _object(root, "role/rol-vendeur.yaml", _renamed("role/rol-vendeur.yaml", "Vendeur 2"))
    renamed = _print(root, PROCESSES, PROCESS_KEY)
    assert renamed != first
    _object(root, "acteur/rol-vendeur.yaml", "cle: ROL-VENDEUR\ntype: acteur\nnom: Homonyme\n")
    assert _print(root, PROCESSES, PROCESS_KEY) not in (first, renamed)


def test_reference_mal_formee_ou_lien_ne_lit_rien_hors_de_la_cartographie(
    tmp_path: Path,
) -> None:
    """Un type ou une clé qui sortiraient du dossier des objets ne désignent aucun fichier ;
    un objet qui est un lien symbolique n'est pas suivi (il viserait un fichier du serveur)."""
    root = _space(tmp_path / "vue")
    _object(root, "role/rol-vendeur.yaml", None)
    # `cartographie/objets/../../../rol-vendeur.yaml` sous la racine : hors de la vue.
    secret = tmp_path / "rol-vendeur.yaml"
    secret.write_text("cle: ROL-VENDEUR\ntype: role\nnom: Secret\n", encoding="utf-8")
    escaped = BPMN_IO.replace('type="role"', 'type="../../.."')
    assert escaped != BPMN_IO
    (root / "cartographie/processus/prc-vente-detail.bpmn").write_text(escaped, encoding="utf-8")
    before = _print(root, PROCESSES, PROCESS_KEY)
    secret.write_text("cle: ROL-VENDEUR\ntype: role\nnom: Autre secret\n", encoding="utf-8")
    assert _print(root, PROCESSES, PROCESS_KEY) == before
    # Lu par sa clé seule, l'objet serait trouvé dans le dossier `role` : c'est un lien.
    (root / "cartographie/objets/role/rol-vendeur.yaml").symlink_to(secret)
    assert _print(root, PROCESSES, PROCESS_KEY) == before
    secret.write_text("cle: ROL-VENDEUR\ntype: role\nnom: Encore un autre\n", encoding="utf-8")
    assert _print(root, PROCESSES, PROCESS_KEY) == before


def test_document_illisible_garde_une_empreinte(tmp_path: Path) -> None:
    root = _space(tmp_path)
    (root / "cartographie/processus/prc-vente-detail.bpmn").write_text("<pas du xml")
    (root / "cartographie/modeles/vue.modele.yaml").write_text("vues: [\n")
    assert fingerprint(root, GENRES[PROCESSES], PROCESS_KEY) is not None
    assert fingerprint(root, GENRES[MODELS], "vue") is not None


def test_sequence_ne_change_pas(tmp_path: Path) -> None:
    """L'image d'une séquence ne dessine que son Mermaid et son annexe : aucun nom d'objet
    de la cartographie n'y entre (les noms affichés sont ceux du texte Mermaid)."""
    root = _space(tmp_path)
    folder = root / "cartographie" / "sequences"
    folder.mkdir(parents=True)
    (folder / "seq-test.mmd").write_text("sequenceDiagram\n  A->>B: appel\n")
    (folder / "seq-test.extend.yaml").write_text(
        "version: 1\nitems:\n  A:\n    reference: {cle: ACT-CLIENT, type: acteur}\n"
    )
    first = _print(root, SEQUENCES, "SEQ-TEST")
    _object(root, "acteur/act-client.yaml", _renamed("acteur/act-client.yaml", "Client 2"))
    assert _print(root, SEQUENCES, "SEQ-TEST") == first
    assert GENRES[SEQUENCES].shows is None


# --- Retrouver les documents exposés qui montrent un objet touché --------------------------


def _exposed(genre: str, key: str, fp: str) -> Snapshot:
    snapshot = Snapshot.from_dict(
        {
            **_snapshot().as_dict(),
            "genre": genre,
            "key": key,
            "fingerprint": fp,
            "view": "VUE-1" if genre == MODELS else None,
        }
    )
    assert snapshot is not None
    return snapshot


def test_objets_touches() -> None:
    paths = [
        "cartographie/objets/application/app-alpha.yaml",
        "cartographie/objets/application/sous/app-x.yaml",
        "cartographie/types/application.schema.yaml",
        "cartographie/modeles/vue.graphique.yaml",
    ]
    assert touched_objects(paths) == frozenset({"cartographie/objets/application/app-alpha.yaml"})
    assert touched_documents(paths) == {(MODELS, "vue")}


def test_renommer_un_objet_montre_par_plusieurs_documents(tmp_path: Path) -> None:
    """Chaque cliché qui montre l'objet est « à resynchroniser » ; un document exposé qui
    ne le montre pas n'est pas concerné, même si son contenu a changé hors d'Ossie (il garde
    son image jusqu'à une publication qui le touche, décision du 10 décembre)."""
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    (root / "cartographie/modeles/autre.modele.yaml").write_text(
        MODEL.replace("MOD-VUE", "MOD-AUTRE").replace("vue.graphique", "autre.graphique")
    )
    (root / "cartographie/modeles/autre.graphique.yaml").write_text("vues: {}\n")
    model = _exposed(MODELS, "vue", _print(root, MODELS, "vue"))
    other = _exposed(MODELS, "autre", _print(root, MODELS, "autre"))
    process = _exposed(PROCESSES, PROCESS_KEY, _print(root, PROCESSES, PROCESS_KEY))
    # Modifié hors d'Ossie depuis le cliché : son empreinte ne correspond déjà plus.
    decision = _exposed(DECISIONS, DECISION_KEY, "0" * 64)
    for snapshot in (model, other, process, decision):
        store.save(snapshot, b"image")

    paths = ["cartographie/objets/application/app-alpha.yaml"]
    documents, objects = touched_documents(paths), touched_objects(paths)
    assert documents == set()
    found = candidates(store, "s", "b", documents, objects)
    assert set(found) == {
        (MODELS, "vue"),
        (MODELS, "autre"),
        (PROCESSES, PROCESS_KEY),
        (DECISIONS, DECISION_KEY),
    }
    assert candidates(store, "s", "autre-branche", documents, objects) == {}
    # Sans objet touché, rien d'autre que les documents touchés.
    assert candidates(store, "s", "b", documents) == {}

    _object(root, "application/app-alpha.yaml", _renamed("application/app-alpha.yaml", "A2"))
    kept = concerned(root, found, documents, objects)
    assert set(kept) == {(MODELS, "vue"), (MODELS, "autre")}
    items = classify(store, kept, fingerprints(root, set(kept)))
    assert sorted((i.snapshot.id, i.state) for i in items) == sorted(
        [(model.id, STALE), (other.id, STALE)]
    )


def test_objet_qu_aucun_cliche_ne_montre(tmp_path: Path) -> None:
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    store.save(_exposed(MODELS, "vue", _print(root, MODELS, "vue")), b"image")
    paths = ["cartographie/objets/document-metier/obj-gamma.yaml"]
    _object(root, "document-metier/obj-gamma.yaml", _renamed("document-metier/obj-gamma.yaml", "G"))
    found = candidates(store, "s", "b", touched_documents(paths), touched_objects(paths))
    assert concerned(root, found, set(), touched_objects(paths)) == {}


def test_objet_supprime_ou_ajoute_concerne_les_documents_qui_le_designent(
    tmp_path: Path,
) -> None:
    """Supprimé : la référence ne se résout plus, mais sa clé le désigne encore. Ajouté sous
    une clé qu'une référence sans type porte déjà : la référence change d'objet."""
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    process = _exposed(PROCESSES, PROCESS_KEY, _print(root, PROCESSES, PROCESS_KEY))
    store.save(process, b"image")
    gone = ["cartographie/objets/objet-metier/obj-commande.yaml"]
    _object(root, "objet-metier/obj-commande.yaml", None)
    found = candidates(store, "s", "b", set(), touched_objects(gone))
    kept = concerned(root, found, set(), touched_objects(gone))
    items = classify(store, kept, fingerprints(root, set(kept)))
    assert [(i.snapshot.id, i.state) for i in items] == [(process.id, STALE)]
