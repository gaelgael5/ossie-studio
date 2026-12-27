"""Le cliché d'une séquence suit les réglages de l'espace qu'elle dessine (ticket E5, epic
0dcc66bc) : le dessin des icônes de l'espace que son annexe cite, et l'écart de l'espace quand
elle n'a pas le sien. Ils n'entrent dans l'empreinte que s'ils dessinent quelque chose :
l'empreinte d'une séquence sans icône de l'espace ni écart de l'espace est celle d'avant, et
un cliché pris avec le calcul d'avant (version 2) est comparé avec lui. Sans base : les
fichiers d'une vue temporaire.

Une librairie : un client qui commande à la boutique."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.sequence_icons import (
    SETTINGS_PATH,
    delete_icon,
    icon_path,
    save_icon,
    write_space_gap,
)
from ossie_studio.snapshots.genres import GENRES, fingerprint
from ossie_studio.snapshots.store import SnapshotStore
from ossie_studio.snapshots.sync import (
    STALE,
    candidates,
    classify,
    concerned,
    fingerprints,
    touched,
    touched_settings,
)
from tests.test_snapshots_names_units import _exposed

SEQUENCES = "sequences"
KEY = "SEQ-COMMANDE"
MERMAID = "sequenceDiagram\n    participant C\n    participant B\n    C->>B: commander\n"
ANNEX = "version: 1\nnom: Commande\nitems:\n  C:\n    icon: client-libraire\n"
PLAIN_ANNEX = "version: 1\nnom: Commande\nitems: {}\n"
_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">{}</svg>'
SQUARE = _SVG.format('<rect width="16" height="16"/>')
ROUND = _SVG.format('<circle cx="8" cy="8" r="8"/>')


def _sequence(root: Path, annex: str = ANNEX) -> Path:
    folder = root / "cartographie" / "sequences"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "seq-commande.mmd").write_text(MERMAID, encoding="utf-8")
    (folder / "seq-commande.extend.yaml").write_text(annex, encoding="utf-8")
    return root


def _print(root: Path, version: int | None = None) -> str:
    genre = GENRES[SEQUENCES]
    found = (
        fingerprint(root, genre, KEY) if version is None else fingerprint(root, genre, KEY, version)
    )
    assert found is not None
    return found


# --- L'empreinte -------------------------------------------------------------------------


def test_le_dessin_d_une_icone_citee_change_l_empreinte(tmp_path: Path) -> None:
    """Critère 1 (icône) : remplacer le dessin d'une icône de l'espace que la séquence cite."""
    root = _sequence(tmp_path)
    save_icon(root, "client-libraire", SQUARE, create=True)
    before = _print(root)
    save_icon(root, "client-libraire", ROUND, create=False)
    assert _print(root) != before


def test_l_ecart_de_l_espace_change_l_empreinte(tmp_path: Path) -> None:
    """Critère 1 (écart) : la séquence n'a pas d'écart propre ; l'espace règle le sien."""
    root = _sequence(tmp_path)
    before = _print(root)
    write_space_gap(root, 200)
    after = _print(root)
    assert after != before
    write_space_gap(root, 120)
    assert _print(root) not in (before, after)
    write_space_gap(root, None)
    assert _print(root) == before


def test_sequence_ordinaire_meme_empreinte_qu_avant(tmp_path: Path) -> None:
    """Critère 2 : sans icône de l'espace ni écart de l'espace, l'empreinte du calcul
    courant est celle du calcul d'avant (version 2) ; un écart de l'espace égal à celui du
    composant (42) ne dessine rien de plus."""
    root = _sequence(tmp_path, PLAIN_ANNEX)
    assert _print(root) == _print(root, version=2)
    write_space_gap(root, 42)
    assert _print(root) == _print(root, version=2)
    # Une icône citée que l'espace n'a pas (livrée avec Ossie ou absente) : rien de plus.
    cited = _sequence(tmp_path / "citee")
    assert _print(cited) == _print(cited, version=2)


def test_l_ecart_propre_de_la_sequence_prime(tmp_path: Path) -> None:
    """Critère 3 : une séquence qui a son propre écart ; celui de l'espace ne compte pas."""
    root = _sequence(tmp_path, PLAIN_ANNEX + "participant_gap: 80\n")
    before = _print(root)
    write_space_gap(root, 200)
    assert _print(root) == before


def test_une_icone_non_citee_ne_compte_pas(tmp_path: Path) -> None:
    """Critère 4 : publier une icône que la séquence ne cite pas."""
    root = _sequence(tmp_path)
    before = _print(root)
    save_icon(root, "entrepot", SQUARE, create=True)
    save_icon(root, "entrepot", ROUND, create=False)
    assert _print(root) == before


def test_cas_limites(tmp_path: Path) -> None:
    """Critère 5 : icône citée absente puis ajoutée, puis supprimée ; réglage d'écart
    illisible ou invalide (l'empreinte suit l'écart effectif, 42) ; lien symbolique."""
    root = _sequence(tmp_path)
    absent = _print(root)
    save_icon(root, "client-libraire", SQUARE, create=True)
    added = _print(root)
    assert added != absent
    delete_icon(root, "client-libraire")
    assert _print(root) == absent
    # Réglage illisible, puis écart invalide : l'écart effectif est celui du composant.
    settings = root / SETTINGS_PATH
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("participant_gap: [oups\n", encoding="utf-8")
    assert _print(root) == absent
    settings.write_text("participant_gap: 9999\n", encoding="utf-8")
    assert _print(root) == absent
    settings.unlink()
    # Une icône de l'espace qui est un lien n'est jamais suivie : elle compte comme absente.
    outside = tmp_path / "ailleurs.svg"
    outside.write_text(SQUARE, encoding="utf-8")
    link = root / icon_path("client-libraire")
    link.symlink_to(outside)
    assert _print(root) == absent
    outside.write_text(ROUND, encoding="utf-8")
    assert _print(root) == absent


def test_un_cliche_du_calcul_d_avant_garde_son_calcul(tmp_path: Path) -> None:
    """Le calcul de la version 2 ne compte pas les réglages : un cliché pris avec lui n'est
    jamais « à resynchroniser » parce que le calcul a changé."""
    root = _sequence(tmp_path)
    save_icon(root, "client-libraire", SQUARE, create=True)
    write_space_gap(root, 200)
    old = _print(root, version=2)
    save_icon(root, "client-libraire", ROUND, create=False)
    write_space_gap(root, 120)
    assert _print(root, version=2) == old


def test_les_autres_genres_gardent_leur_empreinte() -> None:
    """Interdit du ticket : seuls les clichés de séquence suivent ces réglages."""
    for slug, genre in GENRES.items():
        if slug != SEQUENCES:
            assert genre.drawn_settings is None
            assert genre.watches is None or not genre.watches(icon_path("client-libraire"))
            assert genre.watches is None or not genre.watches(SETTINGS_PATH)


# --- La publication qui ne touche que les réglages -------------------------------------------


def test_publier_une_icone_ou_l_ecart_fait_relire_la_sequence(tmp_path: Path) -> None:
    """Le scénario : un cliché de la séquence ; une publication qui ne touche que l'icône
    citée, ou que le réglage d'écart, la retrouve et la dit « à resynchroniser »."""
    for name, path in (("icone", icon_path("client-libraire")), ("ecart", SETTINGS_PATH)):
        root = _sequence(tmp_path / name / "vue")
        store = SnapshotStore(tmp_path / name / "cliches")
        save_icon(root, "client-libraire", SQUARE, create=True)
        snapshot = _exposed(SEQUENCES, KEY, _print(root))
        store.save(snapshot, b"image")
        documents, objects, domains, settings = touched([path])
        assert (documents, objects, settings) == (set(), frozenset(), frozenset({path}))
        found = candidates(store, "s", "b", documents, objects, domains, settings)
        assert set(found) == {(SEQUENCES, KEY)}
        kept = concerned(root, found, documents, objects, domains, settings)
        assert set(kept) == {(SEQUENCES, KEY)}
        assert classify(store, kept, fingerprints(root, set(kept))) == []  # rien n'a changé
        if path == SETTINGS_PATH:
            write_space_gap(root, 200)
        else:
            save_icon(root, "client-libraire", ROUND, create=False)
        items = classify(store, kept, fingerprints(root, set(kept)))
        assert [(i.snapshot.id, i.state) for i in items] == [(snapshot.id, STALE)]


def test_une_icone_non_citee_ou_un_ecart_ignore_ne_concerne_pas_la_sequence(
    tmp_path: Path,
) -> None:
    """Une icône que la séquence ne cite pas, ou le réglage d'écart d'une séquence qui a le
    sien : la publication ne la concerne pas."""
    root = _sequence(tmp_path / "vue", ANNEX + "participant_gap: 80\n")
    store = SnapshotStore(tmp_path / "cliches")
    store.save(_exposed(SEQUENCES, KEY, _print(root)), b"image")
    for path in (icon_path("entrepot"), SETTINGS_PATH):
        settings = touched_settings([path])
        found = candidates(store, "s", "b", set(), frozenset(), frozenset(), settings)
        assert concerned(root, found, set(), frozenset(), frozenset(), settings) == {}
    # Un fichier du dossier des icônes qui n'est pas une icône n'est pas suivi.
    assert touched_settings(["cartographie/sequences/icones/lisez-moi.txt"]) == frozenset()
