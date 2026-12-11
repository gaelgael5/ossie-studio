"""Tout ce qui change l'image d'un cliché redemande le recalcul (ticket 88dbc03a, principe
posé par Gael le 10 décembre 2026 : une image exposée ne doit jamais devenir fausse en
silence).

Trois trous comblés, sans réécrire la resynchronisation par empreinte :

1. le fichier de règles d'un modèle et les étiquettes d'un type de relation, publiés seuls,
   retrouvent les modèles exposés qui les dessinent ;
2. les attributs ArchiMate que le composant dessine (sens d'un accès, association
   dirigée, genre d'une jonction) comptent dans l'empreinte ; les autres non ;
3. le motif de trait d'un type DMN (`cartographie/personnalisation/dmn.yaml`) compte dans
   l'empreinte des décisions qui montrent un nœud de ce type ; sa couleur, figée dans le
   fichier de la décision, non.

Espace, objets et documents abstraits et inventés."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.snapshots.store import SnapshotStore
from ossie_studio.snapshots.sync import (
    STALE,
    candidates,
    classify,
    concerned,
    fingerprints,
    touched_documents,
    touched_objects,
    touched_settings,
)
from tests.test_snapshots_names_units import (
    DECISION_KEY,
    DECISIONS,
    MODEL,
    MODELS,
    OBJECTS,
    PROCESS_KEY,
    PROCESSES,
    _exposed,
    _object,
    _print,
    _space,
    _write,
)

RULES = "cartographie/regles/standard.rules.yaml"
LABELS = "cartographie/types/acces.extend.yaml"
DMN = "cartographie/personnalisation/dmn.yaml"
REL = "acces/rel-alpha-beta.yaml"


def _types(root: Path, **archimate: str) -> None:
    for slug, base in archimate.items():
        _write(
            root,
            f"cartographie/types/{slug}.schema.yaml",
            f"title: {slug}\nx-archimate: {base}\ntype: object\n",
        )


def _model(root: Path, slug: str, *extra: tuple[str, str, str, str]) -> None:
    """Un modèle `slug` qui montre APP-ALPHA, OBJ-BETA et, pour chaque `extra`
    (dossier/fichier, clé, source, cible), une relation de plus dessinée entre eux."""
    documents = "".join(f"- cartographie/objets/{rel}\n" for rel, *_rest in extra)
    keys = "".join(f", {key}" for _rel, key, *_rest in extra)
    lines = "".join(
        f"  - {{id: X{i}, relationship: {key}, de: N1, vers: N2}}\n"
        for i, (_rel, key, *_rest) in enumerate(extra)
    )
    text = (
        MODEL.replace("MOD-VUE", f"MOD-{slug.upper()}")
        .replace("vue.graphique", f"{slug}.graphique")
        .replace("relationships: [REL-ALPHA-BETA]", f"relationships: [REL-ALPHA-BETA{keys}]")
        .replace(
            "- cartographie/objets/acces/rel-alpha-beta.yaml\n",
            "- cartographie/objets/acces/rel-alpha-beta.yaml\n" + documents,
        )
    )
    text += lines
    _write(root, f"cartographie/modeles/{slug}.modele.yaml", text)
    _write(root, f"cartographie/modeles/{slug}.graphique.yaml", "vues: {}\n")


# --- Ce que le ticket ne change pas --------------------------------------------------------


def test_empreinte_inchangee_sans_attribut_dessine_ni_etiquette(tmp_path: Path) -> None:
    """Les documents exposés avant ce ticket qui ne dessinent ni attribut, ni étiquette, ni
    motif DMN gardent leur empreinte : leur publication suivante ne bloque pas pour rien.
    (Empreintes calculées avec le code d'avant ce ticket.)"""
    root = _space(tmp_path)
    assert _print(root, MODELS, "vue") == (
        "b7a7cf6160365a3e1ce8ecf8e5a96ac80a63026849fa4db45df8424fd6bc683e"
    )
    assert _print(root, PROCESSES, PROCESS_KEY) == (
        "69e55ac0cca16acc557976d7232a10debd87ec7fb200afe43f7695d78fc977d2"
    )
    assert _print(root, DECISIONS, DECISION_KEY) == (
        "86551ecc11692b5b7a545624350751d30a57bf9f6b546d22222ee68c8a6fa483"
    )


# --- 1. Le fichier de règles ---------------------------------------------------------------


def test_regles_la_valeur_affichee_compte_chemin_ou_texte_fixe(tmp_path: Path) -> None:
    """Critère 1 : la règle d'un type montré qui écrit autre chose change l'empreinte, un
    texte fixe compris ; une règle pour un type que le modèle ne montre pas, ou un champ de
    la règle que l'image ne dessine pas (`documentation`), ne la change pas."""
    root = _space(tmp_path)
    first = _print(root, MODELS, "vue")
    _write(root, RULES, "elements:\n- type: principe\n  name: $.cle\n")
    assert _print(root, MODELS, "vue") == first
    _write(root, RULES, "elements:\n- type: application\n  name: $.nom\n  documentation: $.cle\n")
    assert _print(root, MODELS, "vue") == first
    _write(root, RULES, "elements:\n- type: application\n  name: $.cle\n")
    by_key = _print(root, MODELS, "vue")
    assert by_key != first
    _write(root, RULES, "elements:\n- type: application\n  name: Texte A\n")
    fixed = _print(root, MODELS, "vue")
    assert fixed not in (first, by_key)
    _write(root, RULES, "elements:\n- type: application\n  name: Texte B\n")
    assert _print(root, MODELS, "vue") not in (first, by_key, fixed)


def test_regles_publiees_seules_retrouvent_les_modeles_qui_les_lisent(tmp_path: Path) -> None:
    """Critères 1 et 7 : une publication qui ne touche que le fichier de règles examine les
    modèles exposés de la branche (par l'index), et garde ceux qui lisent ce fichier ; un
    modèle dont l'image ne change pas n'est pas « à resynchroniser »."""
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    _model(root, "autre")
    other_rules = "cartographie/regles/autre.rules.yaml"
    (root / "cartographie/modeles/autre.modele.yaml").write_text(
        (root / "cartographie/modeles/autre.modele.yaml").read_text().replace(RULES, other_rules)
    )
    model = _exposed(MODELS, "vue", _print(root, MODELS, "vue"))
    other = _exposed(MODELS, "autre", _print(root, MODELS, "autre"))
    process = _exposed(PROCESSES, PROCESS_KEY, _print(root, PROCESSES, PROCESS_KEY))
    for snapshot in (model, other, process):
        store.save(snapshot, b"image")

    paths = [RULES]
    documents, objects = touched_documents(paths), touched_objects(paths)
    settings = touched_settings(paths)
    assert (documents, objects, settings) == (set(), frozenset(), frozenset({RULES}))
    found = candidates(store, "s", "b", documents, objects, frozenset(), settings)
    assert set(found) == {(MODELS, "vue"), (MODELS, "autre")}
    assert candidates(store, "s", "autre-branche", documents, objects, frozenset(), settings) == {}

    # Une règle pour un type que l'image ne montre pas : concerné, mais rien ne bloque.
    _write(root, RULES, "elements:\n- type: principe\n  name: $.cle\n")
    kept = concerned(root, found, documents, objects, frozenset(), settings)
    assert set(kept) == {(MODELS, "vue")}
    assert classify(store, kept, fingerprints(root, set(kept))) == []
    # Une règle qui change ce qu'écrit un nœud montré : à resynchroniser, lui seul.
    _write(root, RULES, "elements:\n- type: application\n  name: $.cle\n")
    items = classify(store, kept, fingerprints(root, set(kept)))
    assert [(i.snapshot.id, i.state) for i in items] == [(model.id, STALE)]


# --- 1 bis. Les étiquettes d'un type de relation -------------------------------------------


def test_etiquettes_tout_ce_qui_se_dessine_compte(tmp_path: Path) -> None:
    """Critère 2 : les étiquettes du type d'une relation montrée se dessinent sur le trait,
    à leur rang, avec leur texte fixe, leur couleur, leur fond, leurs marges et leur
    largeur : chacun de ces changements change l'empreinte."""
    root = _space(tmp_path)
    _write(root, LABELS, "etiquettes:\n- valeur: $.nom\n- valeur: $.cle\n")
    prints = {_print(root, MODELS, "vue")}
    for text in (
        "etiquettes:\n- valeur: $.cle\n",
        "etiquettes:\n- valeur: $.cle\n- valeur: Texte fixe\n",
        "etiquettes:\n- valeur: $.cle\n- valeur: Autre texte\n",
        "etiquettes:\n- valeur: $.cle\n  couleur: '#aa0000'\n- valeur: Autre texte\n",
        "etiquettes:\n- valeur: $.cle\n  couleur: '#aa0000'\n  fond: '#ffffff'\n"
        "  marge_haute: 4\n  largeur: 120\n- valeur: Autre texte\n",
    ):
        _write(root, LABELS, text)
        found = _print(root, MODELS, "vue")
        assert found not in prints, text
        prints.add(found)


def test_etiquettes_publiees_seules_retrouvent_les_modeles_du_type(tmp_path: Path) -> None:
    """Critère 2 : une publication qui ne touche que le fichier d'extension d'un type de
    relation concerne les modèles exposés qui dessinent une relation de ce type, pas ceux
    qui n'en dessinent pas ; le fichier d'un type d'élément (sans étiquette) n'en concerne
    aucun."""
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    model = _exposed(MODELS, "vue", _print(root, MODELS, "vue"))
    store.save(model, b"image")
    paths = [LABELS, "cartographie/types/application.extend.yaml"]
    settings = touched_settings(paths)
    assert settings == frozenset(paths)
    found = candidates(store, "s", "b", set(), frozenset(), frozenset(), settings)
    assert set(found) == {(MODELS, "vue")}
    element_only = frozenset({"cartographie/types/application.extend.yaml"})
    assert concerned(root, found, set(), frozenset(), frozenset(), element_only) == {}
    _write(root, LABELS, "etiquettes:\n- valeur: $.cle\n")
    kept = concerned(root, found, set(), frozenset(), frozenset(), frozenset({LABELS}))
    items = classify(store, kept, fingerprints(root, set(kept)))
    assert [(i.snapshot.id, i.state) for i in items] == [(model.id, STALE)]


# --- 2. Les attributs ArchiMate dessinés ---------------------------------------------------


def test_sens_d_un_acces_dessine(tmp_path: Path) -> None:
    """Critère 3 : le sens d'un accès change les flèches du trait ; une autre propriété de
    la relation, que l'image ne montre pas, ne change rien."""
    root = _space(tmp_path)
    _types(root, acces="Access")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Write\n  note: a\n")
    first = _print(root, MODELS, "vue")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Write\n  note: b\n")
    assert _print(root, MODELS, "vue") == first
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Read\n  note: b\n")
    read = _print(root, MODELS, "vue")
    assert read != first
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  note: b\n")
    assert _print(root, MODELS, "vue") not in (first, read)


def test_attribut_fixe_par_la_regle(tmp_path: Path) -> None:
    """La règle du type peut fixer l'attribut (texte fixe) : la propriété de l'objet ne
    compte plus, la valeur de la règle oui. Un bloc qui ne le donne pas : rien n'est
    dessiné, la propriété ne compte pas."""
    root = _space(tmp_path)
    _types(root, acces="Access")
    _write(root, RULES, "relationships:\n- type: acces\n  name: $.nom\n  accessType: Read\n")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Write\n")
    first = _print(root, MODELS, "vue")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: ReadWrite\n")
    assert _print(root, MODELS, "vue") == first
    _write(root, RULES, "relationships:\n- type: acces\n  name: $.nom\n  accessType: Write\n")
    assert _print(root, MODELS, "vue") != first
    _write(root, RULES, "relationships:\n- type: acces\n  name: $.nom\n")
    bare = _print(root, MODELS, "vue")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Read\n")
    assert _print(root, MODELS, "vue") == bare


def test_association_dirigee_et_jonction_dessinees_influence_non(tmp_path: Path) -> None:
    """Une association dirigée porte une flèche, une jonction « ou » est un disque vide :
    les changer change l'empreinte. La force d'une influence n'est pas dessinée par
    urban-archimate 0.9.0 : la changer ne change rien."""
    root = _space(tmp_path)
    _types(root, association="Association", influence="Influence", jonction="Junction")
    association = "association/rel-assoc.yaml"
    influence = "influence/rel-infl.yaml"
    head = "type: {kind}\nsource: APP-ALPHA\ncible: OBJ-BETA\nnom: Lien\n"
    _object(root, association, "cle: REL-ASSOC\n" + head.format(kind="association"))
    _object(root, influence, "cle: REL-INFL\n" + head.format(kind="influence"))
    _object(root, "jonction/jct-a.yaml", "cle: JCT-A\ntype: jonction\nnom: J\n")
    _model(
        root,
        "liens",
        (association, "REL-ASSOC", "APP-ALPHA", "OBJ-BETA"),
        (influence, "REL-INFL", "APP-ALPHA", "OBJ-BETA"),
    )
    text = (root / "cartographie/modeles/liens.modele.yaml").read_text()
    text = text.replace(
        "- cartographie/objets/acces/rel-alpha-beta.yaml\n",
        "- cartographie/objets/acces/rel-alpha-beta.yaml\n"
        "- cartographie/objets/jonction/jct-a.yaml\n",
    ).replace("elements: [APP-ALPHA, OBJ-BETA]", "elements: [APP-ALPHA, OBJ-BETA, JCT-A]")
    text = text.replace(
        "  - {id: N2, element: OBJ-BETA}\n",
        "  - {id: N2, element: OBJ-BETA}\n  - {id: N3, element: JCT-A}\n",
    )
    (root / "cartographie/modeles/liens.modele.yaml").write_text(text)

    first = _print(root, MODELS, "liens")
    _object(root, influence, "cle: REL-INFL\n" + head.format(kind="influence")
            + "proprietes:\n  modificateur: '++'\n")  # fmt: skip
    assert _print(root, MODELS, "liens") == first
    _object(root, association, "cle: REL-ASSOC\n" + head.format(kind="association")
            + "proprietes:\n  dirigee: true\n")  # fmt: skip
    directed = _print(root, MODELS, "liens")
    assert directed != first
    _object(root, "jonction/jct-a.yaml", "cle: JCT-A\ntype: jonction\nnom: J\nproprietes:\n"
            "  jonction: Or\n")  # fmt: skip
    assert _print(root, MODELS, "liens") not in (first, directed)


# --- 3. Le motif de trait d'un type DMN ----------------------------------------------------


def _dmn_types(root: Path) -> None:
    _types(root, principe="Principle", **{"document-metier": "BusinessObject"})


def test_motif_dmn_compte_couleur_non(tmp_path: Path) -> None:
    """Critères 4 et 5 : le motif de trait du type d'un nœud montré change l'empreinte de la
    décision ; celui d'un type qu'elle ne montre pas, et la couleur (figée dans le fichier
    de la décision à la pose), non."""
    root = _space(tmp_path)
    _dmn_types(root)
    first = _print(root, DECISIONS, DECISION_KEY)
    _write(root, DMN, "styles:\n  Principle: {fond: '#fff4cc', trait: '#c9a400'}\n")
    assert _print(root, DECISIONS, DECISION_KEY) == first
    _write(root, DMN, "styles:\n  ApplicationComponent: {motif: dashed}\n")
    assert _print(root, DECISIONS, DECISION_KEY) == first
    _write(root, DMN, "styles:\n  Principle: {fond: '#fff4cc', motif: dashed}\n")
    dashed = _print(root, DECISIONS, DECISION_KEY)
    assert dashed != first
    _write(root, DMN, "styles:\n  Principle: {fond: '#000000', motif: dashed}\n")
    assert _print(root, DECISIONS, DECISION_KEY) == dashed
    _write(root, DMN, "styles:\n  Principle: {fond: '#000000', motif: dotted}\n")
    assert _print(root, DECISIONS, DECISION_KEY) not in (first, dashed)


def test_motif_dmn_publie_seul_retrouve_les_decisions(tmp_path: Path) -> None:
    """Critères 4, 5 et 7 : une publication qui ne touche que la personnalisation DMN
    examine les décisions exposées de la branche, pas les modèles ; seules celles dont un
    nœud change de motif sont « à resynchroniser »."""
    root, store = _space(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    _dmn_types(root)
    decision = _exposed(DECISIONS, DECISION_KEY, _print(root, DECISIONS, DECISION_KEY))
    model = _exposed(MODELS, "vue", _print(root, MODELS, "vue"))
    for snapshot in (decision, model):
        store.save(snapshot, b"image")
    settings = touched_settings([DMN])
    assert settings == frozenset({DMN})
    found = candidates(store, "s", "b", set(), frozenset(), frozenset(), settings)
    assert set(found) == {(DECISIONS, DECISION_KEY)}
    kept = concerned(root, found, set(), frozenset(), frozenset(), settings)
    assert set(kept) == {(DECISIONS, DECISION_KEY)}
    _write(root, DMN, "styles:\n  Principle: {fond: '#123456'}\n")
    assert classify(store, kept, fingerprints(root, set(kept))) == []
    _write(root, DMN, "styles:\n  Principle: {fond: '#123456', motif: dotted}\n")
    items = classify(store, kept, fingerprints(root, set(kept)))
    assert [(i.snapshot.id, i.state) for i in items] == [(decision.id, STALE)]


def test_fichiers_de_reglage_touches() -> None:
    """Un fichier de règles qu'un modèle peut citer (un sous-dossier compris,
    `is_valid_rules_path`), le fichier d'extension d'un type, la personnalisation DMN ; pas
    le schéma d'un type, un objet, un fichier de modèle ni un chemin détourné."""
    nested = "cartographie/regles/sous/x.rules.yaml"
    paths = [
        RULES,
        LABELS,
        DMN,
        nested,
        "cartographie/types/acces.schema.yaml",
        "cartographie/types/sous/acces.extend.yaml",
        "cartographie/regles/../x.rules.yaml",
        "cartographie/objets/application/app-alpha.yaml",
        "cartographie/modeles/vue.graphique.yaml",
        "cartographie/modeles/vue.extend.yaml",
    ]
    assert touched_settings(paths) == frozenset({RULES, LABELS, DMN, nested})
