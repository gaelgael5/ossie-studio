"""Les clichés pris avant le ticket 88dbc03a gardent leur empreinte : pas de faux « à
resynchroniser » (décision de Gael du 11 décembre 2026).

Le ticket 88dbc03a a fait compter dans l'empreinte d'un modèle ou d'une décision ce que
l'ancien calcul ne voyait pas (étiquettes d'un type de relation, attribut ArchiMate dessiné,
motif de trait DMN). Un cliché pris avant lui a une empreinte faite avec l'ancien calcul :
comparée au nouveau, elle diffère même quand l'image n'a pas changé. L'empreinte est donc
versionnée : un cliché pris avec l'ancien calcul est comparé avec l'ancien calcul, et la
nouvelle empreinte s'écrit au prochain enregistrement normal de son entrée (image
recalculée promue à la fusion, recadrage). Rien n'est écrit dans Git : l'index des clichés
vit sur leur volume.

Espace, objets et documents abstraits et inventés."""

from __future__ import annotations

import json
from pathlib import Path

from ossie_studio.snapshots.frame import Frame
from ossie_studio.snapshots.genres import FINGERPRINT_VERSION, GENRES, fingerprint
from ossie_studio.snapshots.store import Snapshot, SnapshotStore
from ossie_studio.snapshots.sync import (
    STALE,
    SYNCED,
    apply_merged,
    classify,
    concerned,
    fingerprints,
    older_prints,
    touched_objects,
)
from tests.test_snapshots_affichage_units import DMN, LABELS, REL, _types
from tests.test_snapshots_names_units import (
    DECISION_KEY,
    DECISIONS,
    MODELS,
    OBJECTS,
    _exposed,
    _object,
    _renamed,
    _space,
    _write,
)

# Empreintes calculées par le code d'avant 88dbc03a (`genres.py` du commit 6da3439^) sur le
# décor de `_decor` : le calcul de la version 1 ne doit jamais en changer, sinon tous les
# clichés pris avant lui deviendraient « à resynchroniser ».
LEGACY_MODEL = "eb41a74484980b8022127493390517e507f7fa2ca5212419d4be120251df3c35"
LEGACY_DECISION = "86551ecc11692b5b7a545624350751d30a57bf9f6b546d22222ee68c8a6fa483"
ALPHA = "application/app-alpha.yaml"
PRINCIPLE = "principe/pri-regle.yaml"


def _decor(root: Path) -> Path:
    """Un modèle et une décision qui dessinent ce que l'ancien calcul ne comptait pas : les
    étiquettes du type de la relation (couleur, texte fixe), le sens de l'accès, le motif
    de trait DMN d'un type montré."""
    _space(root)
    _types(root, acces="Access", principe="Principle", **{"document-metier": "BusinessObject"})
    _write(root, LABELS, "etiquettes:\n- valeur: $.cle\n  couleur: '#aa0000'\n- valeur: Texte\n")
    _object(root, REL, OBJECTS[REL] + "proprietes:\n  acces: Write\n")
    _write(root, DMN, "styles:\n  Principle: {fond: '#fff4cc', motif: dashed}\n")
    return root


def _legacy(store: SnapshotStore, genre: str, key: str, fp: str) -> Snapshot:
    """Un cliché pris avant 88dbc03a : son entrée d'index, telle que l'écrivait l'ancien
    code, ne dit pas avec quel calcul son empreinte a été faite."""
    snapshot = _exposed(genre, key, fp)
    store.save(snapshot, b"image")
    entry = store.root / "index" / f"{snapshot.id}.json"
    data = json.loads(entry.read_text(encoding="utf-8"))
    data.pop("fingerprint_version", None)
    entry.write_text(json.dumps(data), encoding="utf-8")
    found = store.get(snapshot.id)
    assert found is not None
    return found


def _sync(root: Path, store: SnapshotStore, paths: list[str]) -> list[tuple[str, str]]:
    """Ce que la publication qui touche ces objets demande pour les clichés du store."""
    found: dict[tuple[str, str], list[Snapshot]] = {}
    for snapshot in store.entries():
        found.setdefault((snapshot.genre, snapshot.key), []).append(snapshot)
    kept = concerned(root, found, set(), touched_objects(paths))
    items = classify(store, kept, fingerprints(root, set(kept)), None, older_prints(root, kept))
    return sorted((i.snapshot.id, i.state) for i in items)


def test_le_calcul_de_la_version_1_est_celui_d_avant(tmp_path: Path) -> None:
    """La version 1 du calcul rend, au caractère près, l'empreinte que calculait le code
    d'avant 88dbc03a ; la version courante en diffère sur ce décor (c'est elle qui faisait
    croire à un changement)."""
    root = _decor(tmp_path)
    model, decision = GENRES[MODELS], GENRES[DECISIONS]
    assert fingerprint(root, model, "vue", version=1) == LEGACY_MODEL
    assert fingerprint(root, decision, DECISION_KEY, version=1) == LEGACY_DECISION
    assert fingerprint(root, model, "vue") not in (None, LEGACY_MODEL)
    assert fingerprint(root, decision, DECISION_KEY) not in (None, LEGACY_DECISION)
    # Ticket E5 : la version 3 ne change que l'empreinte d'une séquence qui cite une icône de
    # l'espace ou prend son écart ; celle d'un modèle et d'une décision est celle de la 2.
    assert FINGERPRINT_VERSION == 3
    assert fingerprint(root, model, "vue", version=2) == fingerprint(root, model, "vue")
    assert fingerprint(root, decision, DECISION_KEY, version=2) == fingerprint(
        root, decision, DECISION_KEY
    )


def test_entree_d_avant_lue_en_version_1_nouvelle_ecrite_en_version_courante(
    tmp_path: Path,
) -> None:
    """Une entrée d'index sans version a été faite avec l'ancien calcul ; une entrée
    nouvelle porte la version courante, et un recadrage l'y fait passer."""
    store = SnapshotStore(tmp_path / "cliches")
    old = _legacy(store, MODELS, "vue", LEGACY_MODEL)
    assert old.fingerprint_version == 1
    fresh = _exposed(MODELS, "vue", "a" * 64)
    assert fresh.as_dict()["fingerprint_version"] == FINGERPRINT_VERSION
    reframed = old.recomputed(Frame(0, 0, 1, 320, 200), "b" * 64, "VUE-1")
    assert reframed.fingerprint_version == FINGERPRINT_VERSION
    broken = {**fresh.as_dict(), "fingerprint_version": "deux"}
    assert Snapshot.from_dict(broken) is None


def test_ancien_cliche_image_inchangee_pas_a_resynchroniser(tmp_path: Path) -> None:
    """Décision de Gael : un ancien cliché dont l'image n'a pas changé n'est jamais « à
    resynchroniser ». La publication touche un objet montré (sa documentation, que l'image
    n'écrit pas) : selon l'ancien calcul, rien n'a changé ; rien ne bloque, et la fusion ne
    touche ni l'image ni l'entrée."""
    root, store = _decor(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    model = _legacy(store, MODELS, "vue", LEGACY_MODEL)
    decision = _legacy(store, DECISIONS, DECISION_KEY, LEGACY_DECISION)
    _object(root, ALPHA, OBJECTS[ALPHA] + "documentation: Une note.\n")
    _object(root, PRINCIPLE, OBJECTS[PRINCIPLE] + "documentation: Une note.\n")
    paths = ["cartographie/objets/" + ALPHA, "cartographie/objets/" + PRINCIPLE]
    assert _sync(root, store, paths) == []

    found = {(MODELS, "vue"): [model], (DECISIONS, DECISION_KEY): [decision]}
    promoted, deleted = apply_merged(
        store, found, fingerprints(root, set(found)), None, older_prints(root, found)
    )
    assert (promoted, deleted) == ([], [])
    assert store.get(model.id) == model
    assert store.read_image(model) == b"image"


def test_ancien_cliche_image_changee_a_resynchroniser(tmp_path: Path) -> None:
    """Un ancien cliché dont l'image a vraiment changé selon l'ancien calcul (un objet
    montré est renommé) est « à resynchroniser », vers l'empreinte du nouveau calcul. Son
    image recalculée le resynchronise ; à la fusion, son entrée prend la nouvelle empreinte
    et la version courante, et un changement que seul le nouveau calcul voit le rend alors
    « à resynchroniser »."""
    root, store = _decor(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    model = _legacy(store, MODELS, "vue", LEGACY_MODEL)
    paths = ["cartographie/objets/" + ALPHA]
    _object(root, ALPHA, _renamed(ALPHA, "Alpha renommée"))
    assert _sync(root, store, paths) == [(model.id, STALE)]

    found = {(MODELS, "vue"): [model]}
    current = fingerprints(root, set(found))[(MODELS, "vue")]
    assert current == fingerprint(root, GENRES[MODELS], "vue")
    item = classify(store, found, {(MODELS, "vue"): current}, None, older_prints(root, found))
    assert [(i.state, i.fingerprint) for i in item] == [(STALE, current)]
    assert current is not None
    store.save_pending(model, current, b"recalculee")
    assert _sync(root, store, paths) == [(model.id, SYNCED)]

    promoted, _deleted = apply_merged(
        store, found, fingerprints(root, set(found)), None, older_prints(root, found)
    )
    assert promoted == [model.id]
    merged = store.get(model.id)
    assert merged is not None
    assert (merged.fingerprint, merged.fingerprint_version) == (current, FINGERPRINT_VERSION)
    assert store.read_image(merged) == b"recalculee"

    # Désormais comparé avec le nouveau calcul : la couleur d'une étiquette compte.
    _write(root, LABELS, "etiquettes:\n- valeur: $.cle\n  couleur: '#00aa00'\n- valeur: Texte\n")
    found = {(MODELS, "vue"): [merged]}
    items = classify(store, found, fingerprints(root, set(found)), None, older_prints(root, found))
    assert [(i.snapshot.id, i.state) for i in items] == [(model.id, STALE)]


def test_ancien_cliche_compare_avec_l_ancien_calcul_jusqu_a_son_prochain_enregistrement(
    tmp_path: Path,
) -> None:
    """Ce que la décision accepte : tant que son entrée n'a pas été réenregistrée, un ancien
    cliché est comparé comme avant 88dbc03a ; un changement que seul le nouveau calcul voit
    (couleur d'une étiquette, motif DMN) ne le rend pas « à resynchroniser »."""
    root, store = _decor(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    model = _legacy(store, MODELS, "vue", LEGACY_MODEL)
    decision = _legacy(store, DECISIONS, DECISION_KEY, LEGACY_DECISION)
    _write(root, LABELS, "etiquettes:\n- valeur: $.cle\n  couleur: '#00aa00'\n- valeur: Texte\n")
    _write(root, DMN, "styles:\n  Principle: {fond: '#fff4cc', motif: dotted}\n")
    found = {(MODELS, "vue"): [model], (DECISIONS, DECISION_KEY): [decision]}
    assert (
        classify(store, found, fingerprints(root, set(found)), None, older_prints(root, found))
        == []
    )


def test_image_recalculee_avant_la_mise_a_jour_reste_resynchronisee(tmp_path: Path) -> None:
    """Une image recalculée par l'ancien serveur pour une publication encore en cours est
    rangée sous l'empreinte de l'ancien calcul : la publication n'a pas à la refaire, et la
    fusion la promeut en gardant la version 1."""
    root, store = _decor(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    model = _legacy(store, MODELS, "vue", LEGACY_MODEL)
    _object(root, ALPHA, _renamed(ALPHA, "Alpha renommée"))
    old_calc = fingerprint(root, GENRES[MODELS], "vue", version=1)
    assert old_calc is not None and old_calc != LEGACY_MODEL
    store.save_pending(model, old_calc, b"recalculee")
    note = store.root / "pending" / model.id / f"{old_calc}.json"
    data = json.loads(note.read_text(encoding="utf-8"))
    data.pop("fingerprint_version", None)
    note.write_text(json.dumps(data), encoding="utf-8")

    assert _sync(root, store, ["cartographie/objets/" + ALPHA]) == [(model.id, SYNCED)]
    found = {(MODELS, "vue"): [model]}
    promoted, _deleted = apply_merged(
        store, found, fingerprints(root, set(found)), None, older_prints(root, found)
    )
    assert promoted == [model.id]
    merged = store.get(model.id)
    assert merged is not None
    assert (merged.fingerprint, merged.fingerprint_version) == (old_calc, 1)


def test_cliche_courant_inchange(tmp_path: Path) -> None:
    """Un cliché pris avec le calcul courant se compare comme avant : rien ne change pour
    lui, et l'ancien calcul n'est jamais fait pour lui."""
    root, store = _decor(tmp_path / "vue"), SnapshotStore(tmp_path / "cliches")
    current = fingerprint(root, GENRES[MODELS], "vue")
    assert current is not None
    snapshot = _exposed(MODELS, "vue", current)
    store.save(snapshot, b"image")
    found = {(MODELS, "vue"): [snapshot]}
    assert older_prints(root, found) == {}
    assert classify(store, found, fingerprints(root, set(found)), None, {}) == []
    _object(root, ALPHA, _renamed(ALPHA, "Alpha renommée"))
    items = classify(store, found, fingerprints(root, set(found)), None, {})
    assert [i.state for i in items] == [STALE]
