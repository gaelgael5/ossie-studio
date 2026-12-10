"""Resynchroniser les clichés à la publication, sans base (ticket 417b9411) : l'image
recalculée attend la fusion à côté de l'image exposée, et ce qu'un brouillon demande
(à resynchroniser, resynchronisé, lien qui va disparaître)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.snapshots.genres import GENRES, MODELS, fingerprint
from ossie_studio.snapshots.store import Snapshot, SnapshotStore
from ossie_studio.snapshots.sync import (
    REMOVED,
    STALE,
    SYNCED,
    abandoned,
    apply_merged,
    candidates,
    classify,
    fingerprints,
    touched_documents,
)
from tests.test_snapshots_units import _snapshot

FP1, FP2 = "1" * 64, "2" * 64
MODEL = "cartographie/modeles/vue.modele.yaml"
GRAPHIC = "cartographie/modeles/vue.graphique.yaml"
POINTERS = "cartographie/modeles/vue.extend.yaml"


def _with(snapshot: Snapshot, fp: str) -> Snapshot:
    return Snapshot.from_dict({**snapshot.as_dict(), "fingerprint": fp}) or snapshot


def test_image_en_attente_remplacee_a_la_fusion_seulement(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _with(_snapshot(), FP1)
    store.save(snapshot, b"ancienne")
    store.save_pending(snapshot, FP2, b"nouvelle")
    # Avant la fusion : le lien sert toujours l'ancienne image, l'index garde son empreinte.
    assert store.read_image(snapshot) == b"ancienne"
    assert store.get(snapshot.id) == snapshot
    assert store.has_pending(snapshot, FP2) and not store.has_pending(snapshot, FP1)
    assert store.read_pending(snapshot, FP2) == b"nouvelle"

    promoted = store.promote(snapshot, FP2)
    assert promoted is not None
    assert (promoted.id, promoted.frame, promoted.format) == (
        snapshot.id,
        snapshot.frame,
        snapshot.format,
    )
    assert promoted.fingerprint == FP2 and promoted.computed_at >= snapshot.computed_at
    assert store.read_image(snapshot) == b"nouvelle"
    assert not store.has_pending(snapshot, FP2)
    assert SnapshotStore(tmp_path).get(snapshot.id) == promoted
    assert store.promote(snapshot, FP2) is None


def test_empreinte_mal_formee_ne_designe_aucun_fichier(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _with(_snapshot(), FP1)
    store.save(snapshot, b"x")
    for bad in ("../../index/x", "", "f" * 63, "F" * 64):
        with pytest.raises(ValueError):
            store.save_pending(snapshot, bad, b"y")
        assert not store.has_pending(snapshot, bad)
        assert store.promote(snapshot, bad) is None
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == [
        f"{snapshot.id}.json",
        f"{snapshot.id}.png",
    ]


def test_suppression_emporte_les_images_en_attente(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _with(_snapshot(), FP1)
    store.save(snapshot, b"x")
    store.save_pending(snapshot, FP2, b"y")
    store.delete(snapshot.id)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_documents_touches_sans_le_fichier_de_pointeurs() -> None:
    assert touched_documents([POINTERS]) == set()
    assert touched_documents([GRAPHIC, MODEL, POINTERS, "README.md"]) == {(MODELS, "vue")}


def _space(root: Path, graphic: str = "vues: {}\n") -> str:
    (root / "cartographie" / "modeles").mkdir(parents=True, exist_ok=True)
    (root / MODEL).write_text("id: MOD-VUE\n")
    (root / GRAPHIC).write_text(graphic)
    found = fingerprint(root, GENRES[MODELS], "vue")
    assert found is not None
    return found


def test_ce_que_le_brouillon_demande(tmp_path: Path) -> None:
    root, store = tmp_path / "vue", SnapshotStore(tmp_path / "cliches")
    published = _space(root)
    first, second = _with(_snapshot(), published), _with(_snapshot(fmt="svg"), published)
    store.save(first, b"1")
    store.save(second, b"2")
    store.save(_with(_snapshot(key="autre"), published), b"3")
    documents = touched_documents([GRAPHIC])
    found = candidates(store, "s", "b", documents)
    assert [s.id for s in found[(MODELS, "vue")]] == [first.id, second.id]
    assert candidates(store, "s", "autre-branche", documents) == {}

    # Contenu inchangé (seul le fichier de pointeurs a bougé) : rien à faire.
    assert classify(store, found, fingerprints(root, set(found))) == []

    # Document modifié : ses deux clichés sont à resynchroniser.
    changed = _space(root, "vues: {VUE-1: {}}\n")
    prints = fingerprints(root, set(found))
    assert prints == {(MODELS, "vue"): changed}
    items = classify(store, found, prints)
    assert [(i.snapshot.id, i.state, i.fingerprint) for i in items] == [
        (first.id, STALE, changed),
        (second.id, STALE, changed),
    ]

    # Le premier resynchronisé : il attend la fusion, le second bloque encore.
    store.save_pending(first, changed, b"1-bis")
    assert [i.state for i in classify(store, found, prints)] == [SYNCED, STALE]

    # Document supprimé : les deux liens vont disparaître.
    (root / MODEL).unlink()
    gone = classify(store, found, fingerprints(root, set(found)))
    assert [(i.state, i.fingerprint) for i in gone] == [(REMOVED, None), (REMOVED, None)]


def test_a_la_fusion(tmp_path: Path) -> None:
    root, store = tmp_path / "vue", SnapshotStore(tmp_path / "cliches")
    published = _space(root)
    synced, stale = _with(_snapshot(), published), _with(_snapshot(fmt="svg"), published)
    other = _with(_snapshot(key="autre"), published)
    for snapshot in (synced, stale, other):
        store.save(snapshot, b"avant")
    merged = _space(root, "vues: {VUE-1: {}}\n")
    store.save_pending(synced, merged, b"apres")

    found = candidates(store, "s", "b", {(MODELS, "vue"), (MODELS, "autre")})
    promoted, deleted = apply_merged(store, found, fingerprints(root, set(found)))
    # Resynchronisé : remplacé ; arrivé sur la base sans resynchronisation (modifié hors
    # d'Ossie) : laissé tel quel ; document absent de la base : liens supprimés.
    assert (promoted, deleted) == ([synced.id], [other.id])
    assert store.read_image(synced) == b"apres"
    assert store.get(synced.id) is not None and store.get(synced.id).fingerprint == merged  # type: ignore[union-attr]
    assert store.get(stale.id) == stale and store.read_image(stale) == b"avant"
    assert store.get(other.id) is None and store.read_image(other) is None


# --- Une publication abandonnée (ticket b4fdd01b) ------------------------------------------


def test_abandon_retire_les_images_en_attente_jamais_l_image_exposee(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _with(_snapshot(), FP1)
    store.save(snapshot, b"exposee")
    assert not store.has_any_pending(snapshot.id)
    store.save_pending(snapshot, FP2, b"attente")
    assert store.has_any_pending(snapshot.id)
    assert store.discard_pending(snapshot.id) is True
    assert not store.has_any_pending(snapshot.id) and not store.has_pending(snapshot, FP2)
    assert store.get(snapshot.id) == snapshot and store.read_image(snapshot) == b"exposee"
    # Rejouable ; un GUID mal formé ne désigne rien.
    assert store.discard_pending(snapshot.id) is True
    assert store.discard_pending("../index") is True
    assert store.get(snapshot.id) == snapshot


def test_abandon_garde_ce_qu_une_autre_publication_concerne(tmp_path: Path) -> None:
    """Les clichés d'un document qu'une autre publication en cours touche aussi gardent
    leurs images en attente ; les autres les perdent."""
    root, store = tmp_path / "vue", SnapshotStore(tmp_path / "cliches")
    published = _space(root)
    mine, other = _with(_snapshot(), published), _with(_snapshot(key="autre"), published)
    for snapshot in (mine, other):
        store.save(snapshot, b"x")
        store.save_pending(snapshot, FP2, b"y")
    documents = touched_documents([GRAPHIC, "cartographie/modeles/autre.graphique.yaml"])
    found = candidates(store, "s", "b", documents)
    nothing: tuple[set[tuple[str, str]], frozenset[str]] = (set(), frozenset())
    assert abandoned(root, found, (documents, frozenset()), nothing) == [other, mine]
    still = (touched_documents([GRAPHIC]), frozenset[str]())
    assert abandoned(root, found, (documents, frozenset()), still) == [other]
