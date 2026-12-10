"""Socle des clichés exposés sur un site tiers, sans base (ticket 713ea657) : le contrôle de
l'image reçue du navigateur (PNG au double du cadre, SVG sans rien d'actif ni de référence
extérieure), l'index du volume (survit à un redémarrage, GUID mal formé sans effet), les
pointeurs du `<document>.extend.yaml`, le droit à part et le masque des journaux."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.logging import redact_public_links
from ossie_studio.snapshots.frame import IMAGE_SCALE, Frame, FrameError, settings_payload
from ossie_studio.snapshots.genres import GENRES, MODELS, document_of, fingerprint
from ossie_studio.snapshots.image import ImageRefused, ImageTooLarge, check_png, check_svg
from ossie_studio.snapshots.pointers import (
    add_pointer,
    is_snapshot_id,
    read_pointers,
    remove_pointer,
)
from ossie_studio.snapshots.store import Snapshot, SnapshotStore, new_snapshot_id, now_iso


def png(width: int, height: int, *, tail: bytes = b"", fill: int = 0) -> bytes:
    """Un PNG valide de cette taille, transparent ; `fill` donne un autre contenu."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    rows = b"".join(b"\0" + bytes([fill]) * (width * 4) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
        + tail
    )


def svg(inner: str, width: int = 200, height: int = 100, extra: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
        f' version="1.1" width="{width}" height="{height}" viewBox="80 80 100 50"{extra}>'
        f"{inner}</svg>"
    ).encode()


# --- Le cadre : valeurs faciles à changer --------------------------------------------------


def test_cadre_double_et_tailles_proposees() -> None:
    """Gael (10/12/2026) : l'image fait deux fois le cadre ; 800x600, 1200x800, 1600x900."""
    assert IMAGE_SCALE == 2
    frame = Frame(cx=10.5, cy=-3, zoom=1.25, width=600, height=400)
    assert frame.image_size == (1200, 800)
    assert [(p["width"], p["height"]) for p in settings_payload()["presets"]] == [
        (800, 600),
        (1200, 800),
        (1600, 900),
    ]
    assert Frame.from_dict(frame.as_dict()) == frame


@pytest.mark.parametrize(
    "value",
    [
        None,
        {"cx": 0, "cy": 0, "zoom": 1, "width": 50, "height": 300},
        {"cx": 0, "cy": 0, "zoom": 1, "width": 300, "height": 99999},
        {"cx": 0, "cy": 0, "zoom": 0, "width": 300, "height": 300},
        {"cx": "nan", "cy": 0, "zoom": 1, "width": 300, "height": 300},
        {"cx": 0, "cy": 0, "zoom": 1, "width": 300.5, "height": 300},
        {"cx": 0, "cy": 0, "zoom": 1, "width": True, "height": 300},
        {"cx": 0, "zoom": 1, "width": 300, "height": 300},
    ],
)
def test_cadre_hors_bornes_refuse(value: object) -> None:
    with pytest.raises(FrameError):
        Frame.from_dict(value)


# --- L'image reçue : PNG ---------------------------------------------------------------


def test_png_au_double_du_cadre_accepte() -> None:
    check_png(png(200, 120), (200, 120))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (png(201, 120), "size"),
        (b"GIF89a" + png(200, 120)[6:], "png_signature"),
        (png(200, 120, tail=b"<script>alert(1)</script>"), "png_structure"),
        (png(200, 120)[:-6], "png_structure"),
        (png(200, 120)[:40] + b"\xff" + png(200, 120)[41:], "png_structure"),
    ],
)
def test_png_refuse(data: bytes, reason: str) -> None:
    with pytest.raises(ImageRefused) as refused:
        check_png(data, (200, 120))
    assert refused.value.reason == reason


def test_png_trop_lourd() -> None:
    with pytest.raises(ImageTooLarge):
        check_png(b"\x89PNG\r\n\x1a\n" + b"\0" * (16 * 1024 * 1024), (200, 120))


# --- L'image reçue : SVG ---------------------------------------------------------------


def test_svg_d_un_composant_accepte() -> None:
    """La forme des exports des composants urban-* (relevée dans un vrai navigateur) :
    déclaration XML, fond, groupes, marqueurs référencés par `url(#…)`, style intégré."""
    check_svg(
        svg(
            '<defs><marker id="m"><path d="M 0 0 L 10 5"/></marker>'
            "<style>.t { font: 13px sans-serif; fill: #13232e }</style></defs>"
            '<rect x="80" y="80" width="100" height="50" fill="#ffffff"/>'
            '<g transform="matrix(1 0 0 1 100 100)"><path d="M0 0" marker-end="url(#m)"/>'
            '<use xlink:href="#m"/><image href="data:image/png;base64,iVBORw0KGgo="/>'
            '<text class="t" style="fill: url(#m)">Alpha &lt;script&gt;</text></g>'
        ),
        (200, 100),
    )


TRAPS = {
    "script": "<script>alert(document.cookie)</script>",
    "gestionnaire": '<rect width="10" height="10" onload="alert(1)"/>',
    "gestionnaire_majuscules": '<rect width="10" height="10" ONCLICK="alert(1)"/>',
    "foreign_object": '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject>',
    "html_hors_svg": '<h:script xmlns:h="http://www.w3.org/1999/xhtml">alert(1)</h:script>',
    "animation": '<a href="#x"><set attributeName="href" to="javascript:alert(1)"/></a>',
    "lien_externe": '<image href="https://ailleurs.example/x.png"/>',
    "lien_xlink_externe": '<use xlink:href="http://ailleurs.example/s.svg#a"/>',
    "javascript": '<a href="javascript:alert(1)"><text>x</text></a>',
    "svg_embarque": '<image href="data:image/svg+xml;base64,PHN2Zz4="/>',
    "import": "<style>@import url(https://ailleurs.example/x.css);</style>",
    "import_echappe": "<style>@\\69mport 'https://ailleurs.example/x.css';</style>",
    "url_externe_style": "<style>rect { fill: url(https://ailleurs.example/p.svg#a) }</style>",
    "url_externe_attribut": '<rect fill="url(//ailleurs.example/p.svg#a)"/>',
    "url_style_attribut": '<rect style="background:url(http://ailleurs.example/t.png)"/>',
    "iframe": '<iframe src="https://ailleurs.example"/>',
    "base": '<g xml:base="https://ailleurs.example/"><use href="#a"/></g>',
}


@pytest.mark.parametrize("name", sorted(TRAPS))
def test_svg_piege_refuse(name: str) -> None:
    with pytest.raises(ImageRefused):
        check_svg(svg(TRAPS[name]), (200, 100))


@pytest.mark.parametrize(
    "data",
    [
        b'<?xml version="1.0"?><?xml-stylesheet href="https://ailleurs.example/x.css"?>'
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"/>',
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x "y">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">&x;</svg>',
        b'<html xmlns="http://www.w3.org/1999/xhtml" width="200" height="100"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">',
        svg("", width=400, height=100),
        "<svg xmlns='http://www.w3.org/2000/svg' width='200' height='100'/>".encode("utf-16"),
    ],
)
def test_svg_mal_forme_refuse(data: bytes) -> None:
    with pytest.raises(ImageRefused):
        check_svg(data, (200, 100))


# --- Empreinte et genres ---------------------------------------------------------------


def test_empreinte_suit_le_contenu_jamais_les_pointeurs(tmp_path: Path) -> None:
    models = tmp_path / "cartographie" / "modeles"
    models.mkdir(parents=True)
    genre = GENRES[MODELS]
    assert fingerprint(tmp_path, genre, "vue") is None
    (models / "vue.modele.yaml").write_text("id: MOD-VUE\n")
    first = fingerprint(tmp_path, genre, "vue")
    assert first is not None
    add_pointer(tmp_path, genre.pointers("vue"), new_snapshot_id())
    assert fingerprint(tmp_path, genre, "vue") == first
    (models / "vue.graphique.yaml").write_text("vues: {}\n")
    assert fingerprint(tmp_path, genre, "vue") not in (None, first)
    assert document_of("cartographie/modeles/vue.graphique.yaml") == (genre, "vue")
    assert document_of("cartographie/modeles/vue.extend.yaml") is None
    assert document_of("cartographie/objets/vue.modele.yaml") is None


# --- Pointeurs -------------------------------------------------------------------------


def test_pointeurs_gardent_les_autres_cles(tmp_path: Path) -> None:
    rel = "cartographie/modeles/vue.extend.yaml"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text("# note gardée\nautre: valeur\n")
    first, second = new_snapshot_id(), new_snapshot_id()
    add_pointer(tmp_path, rel, first)
    add_pointer(tmp_path, rel, second)
    add_pointer(tmp_path, rel, first)
    assert read_pointers(tmp_path, rel) == [first, second]
    text = (tmp_path / rel).read_text()
    assert "# note gardée" in text and "autre: valeur" in text
    remove_pointer(tmp_path, rel, first)
    remove_pointer(tmp_path, rel, second)
    assert read_pointers(tmp_path, rel) == []
    assert "cliches" not in (tmp_path / rel).read_text()


def test_fichier_de_pointeurs_seul_disparait_vide(tmp_path: Path) -> None:
    rel = "cartographie/modeles/vue.extend.yaml"
    only = new_snapshot_id()
    add_pointer(tmp_path, rel, only)
    assert (tmp_path / rel).read_text() == f"cliches:\n- {only}\n"
    remove_pointer(tmp_path, rel, only)
    assert not (tmp_path / rel).exists()


def test_guid_de_cliche() -> None:
    assert is_snapshot_id(new_snapshot_id())
    for value in ("", "../index/x", "AAAAAAAA-0000-4000-8000-000000000000", 3, None):
        assert not is_snapshot_id(value)


# --- Index du volume -------------------------------------------------------------------


def _snapshot(key: str = "vue", fmt: str = "png") -> Snapshot:
    stamp = now_iso()
    return Snapshot(
        id=new_snapshot_id(),
        space_id="s",
        branch_id="b",
        genre=MODELS,
        key=key,
        document=f"cartographie/modeles/{key}.modele.yaml",
        view="VUE-1",
        format=fmt,
        frame=Frame(0, 0, 1, 120, 100),
        fingerprint="f",
        created_at=stamp,
        created_by="u",
        computed_at=stamp,
    )


def test_index_survit_au_redemarrage(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path / "cliches")
    first, second = _snapshot(), _snapshot(fmt="svg")
    store.save(first, b"un")
    store.save(second, b"deux")
    store.save(_snapshot(key="autre"), b"trois")
    assert (tmp_path / "cliches" / f"{first.id}.png").read_bytes() == b"un"
    assert (tmp_path / "cliches" / f"{second.id}.svg").read_bytes() == b"deux"
    assert store.last_loaded(first.id) is None
    store.touch_loaded(first.id, "2026-12-10T08:00:00+00:00")

    again = SnapshotStore(tmp_path / "cliches")
    assert again.get(first.id) == first
    assert [s.id for s in again.for_document("s", "b", MODELS, "vue")] == [first.id, second.id]
    assert again.last_loaded(first.id) == "2026-12-10T08:00:00+00:00"
    assert again.read_image(second) == b"deux"


def test_index_supprime_et_guid_mal_forme(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _snapshot()
    store.save(snapshot, b"x")
    store.touch_loaded(snapshot.id)
    store.delete(snapshot.id)
    assert store.get(snapshot.id) is None
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == []
    # Un chargement après coup ne fait pas revivre une entrée.
    store.touch_loaded(snapshot.id)
    assert store.last_loaded(snapshot.id) is None
    for bad in ("../../etc/passwd", "index/x", ""):
        assert store.get(bad) is None
        store.touch_loaded(bad)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_supprimer_sans_entree_retire_ce_qui_reste(tmp_path: Path) -> None:
    """Ticket 9ad67d49 : un pointeur dont l'entrée est perdue se supprime ; l'image restée
    sur le volume (et sa date de chargement) part avec lui."""
    store = SnapshotStore(tmp_path)
    snapshot, other = _snapshot(), _snapshot(fmt="svg")
    store.save(snapshot, b"x")
    store.save(other, b"y")
    store.touch_loaded(snapshot.id)
    (tmp_path / "index" / f"{snapshot.id}.json").unlink()
    store.delete(snapshot.id)
    left = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert left == sorted([f"index/{other.id}.json", f"{other.id}.svg"])


def test_recadrer_garde_guid_et_creation(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _snapshot()
    store.save(snapshot, b"x")
    reframed = snapshot.recomputed(Frame(5, 6, 2, 300, 200), "g", "VUE-2")
    store.save(reframed, b"z")
    again = store.get(snapshot.id)
    assert again is not None
    assert (again.id, again.created_at, again.frame, again.view) == (
        snapshot.id,
        snapshot.created_at,
        Frame(5, 6, 2, 300, 200),
        "VUE-2",
    )
    assert store.read_image(again) == b"z"


def test_entree_illisible_ignoree(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snapshot = _snapshot()
    store.save(snapshot, b"x")
    (tmp_path / "index" / f"{snapshot.id}.json").write_text("{ pas du json")
    assert store.get(snapshot.id) is None
    assert list(store.entries()) == []


# --- Droit à part et journaux ----------------------------------------------------------


def test_droit_exposer_au_catalogue() -> None:
    """« Diagrammes : exposer », déclinable par espace comme « Contrats : diffuser »."""
    assert "diagrammes:expose" in ALL_CAPABILITIES
    assert "diagrammes:expose" in SPACE_SCOPED


def test_lien_masque_dans_les_journaux() -> None:
    guid = new_snapshot_id()
    line = f'"GET /public/cliches/{guid}.png HTTP/1.1" 200'
    assert redact_public_links(line) == '"GET /public/cliches/*** HTTP/1.1" 200'
