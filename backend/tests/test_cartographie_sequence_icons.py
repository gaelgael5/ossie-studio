"""Icônes des participants et écart entre participants d'une séquence (enabler 45ff9e2d, epic
35d47731) : catalogue (jeu de base d'Ossie + SVG de l'espace sous
`cartographie/sequences/icones/`), icône d'un type (`x-sequence-icon`), écart de l'espace
(`cartographie/personnalisation/sequence.yaml`) et d'une séquence (`participant_gap` de
l'annexe). Exemples inventés : une librairie, Acme."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoType, check_type, dump_type, parse_type, type_path
from ossie_studio.cartographie.sequence import annex_path
from ossie_studio.cartographie.sequence_icons import (
    DEFAULT_GAP,
    GAP_DEFAULT,
    GAP_SEQUENCE,
    GAP_SPACE,
    ICON_MAX_BYTES,
    ICONS_DIR,
    ORIGIN_OSSIE,
    ORIGIN_SPACE,
    SETTINGS_PATH,
    base_icons,
    check_svg,
    delete_icon,
    effective_gap,
    icon_path,
    read_icon_catalog,
    read_space_gap,
    save_icon,
    set_type_icon,
    type_icon,
    type_icons,
    write_space_gap,
)
from ossie_studio.cartographie.space import read_cartographie, save_type

APP = CartoType("application", "Application", "ApplicationComponent", trigram="APP")
STOCK = CartoType("stock", "Stock de livres", "DataObject", trigram="STK")

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor"><rect x="3" y="4" width="18" height="16" rx="2"/></svg>\n'
)


def _svg(body: str, attrs: str = 'viewBox="0 0 24 24"') -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" {attrs}>{body}</svg>'


def _code(svg: str | bytes) -> str:
    with pytest.raises(CartographieError) as refused:
        check_svg(svg)
    return refused.value.code


# --- Catalogue ------------------------------------------------------------------------------


def test_jeu_de_base_seul_dans_un_espace_sans_icone(tmp_path: Path) -> None:
    """Critère 1 : le catalogue rendu est exactement le jeu de base, d'origine `ossie`."""
    found = read_icon_catalog(tmp_path)
    assert set(found.icons) == set(base_icons())
    assert 8 <= len(found.icons) <= 12
    assert {icon.origin for icon in found.icons.values()} == {ORIGIN_OSSIE}
    assert not any(icon.overrides for icon in found.icons.values())
    assert found.problems == []


def test_jeu_de_base_conforme_et_noms_stables() -> None:
    """Les icônes d'Ossie passent les règles qu'on impose aux SVG de l'espace, et leurs noms
    ne bougent pas : une séquence qui les cite garde son icône d'une version à l'autre."""
    assert sorted(base_icons()) == [
        "application",
        "base-de-donnees",
        "fichier",
        "file-de-messages",
        "mobile",
        "navigateur",
        "personne",
        "serveur",
        "service",
        "systeme-externe",
    ]
    for svg in base_icons().values():
        assert check_svg(svg) == svg
        assert "currentColor" in svg


def test_ajout_d_une_icone_de_l_espace(tmp_path: Path) -> None:
    """Critère 2 : l'icône ajoutée est au catalogue, d'origine `espace`, écrite dans la copie
    de travail (le brouillon), sous le dossier des icônes."""
    saved = save_icon(tmp_path, "serveur-acme", SVG, create=True)
    assert (saved.origin, saved.overrides, saved.path) == (
        ORIGIN_SPACE,
        False,
        "cartographie/sequences/icones/serveur-acme.svg",
    )
    assert (tmp_path / icon_path("serveur-acme")).read_text(encoding="utf-8") == SVG
    icon = read_icon_catalog(tmp_path).icons["serveur-acme"]
    assert (icon.origin, icon.svg) == (ORIGIN_SPACE, SVG)
    with pytest.raises(CartographieError) as twice:
        save_icon(tmp_path, "serveur-acme", SVG, create=True)
    assert (twice.value.code, twice.value.status) == ("sequence_icon_exists", 409)


def test_icone_de_l_espace_prime_puis_celle_d_ossie_revient(tmp_path: Path) -> None:
    """Critères 3 et 6 : même nom qu'une icône d'Ossie, l'icône de l'espace prime et le
    catalogue le signale ; la retirer fait revenir celle d'Ossie."""
    save_icon(tmp_path, "serveur", SVG, create=True)
    icon = read_icon_catalog(tmp_path).icons["serveur"]
    assert (icon.origin, icon.overrides, icon.svg) == (ORIGIN_SPACE, True, SVG)
    assert delete_icon(tmp_path, "serveur") is True
    back = read_icon_catalog(tmp_path).icons["serveur"]
    assert (back.origin, back.svg) == (ORIGIN_OSSIE, base_icons()["serveur"])
    # Une icône propre à l'espace retirée ne laisse rien revenir.
    save_icon(tmp_path, "rayon-librairie", SVG, create=True)
    assert delete_icon(tmp_path, "rayon-librairie") is False
    assert "rayon-librairie" not in read_icon_catalog(tmp_path).icons


def test_remplacer_et_retirer_une_icone_absente(tmp_path: Path) -> None:
    other = SVG.replace('rx="2"', 'rx="4"')
    save_icon(tmp_path, "caisse", SVG, create=True)
    save_icon(tmp_path, "caisse", other, create=False)
    assert read_icon_catalog(tmp_path).icons["caisse"].svg == other
    for gesture in (
        lambda: save_icon(tmp_path, "absente", SVG, create=False),
        lambda: delete_icon(tmp_path, "absente"),
        # Une icône d'Ossie ne se retire pas : seule une icône de l'espace le peut.
        lambda: delete_icon(tmp_path, "personne"),
    ):
        with pytest.raises(CartographieError) as refused:
            gesture()
        assert (refused.value.code, refused.value.status) == ("sequence_icon_not_found", 404)


@pytest.mark.parametrize(
    ("svg", "code"),
    [
        (_svg("<script>alert(1)</script>"), "sequence_icon_script"),
        (_svg("<rect/>", 'viewBox="0 0 24 24" onload="alert(1)"'), "sequence_icon_event_handler"),
        (_svg('<rect onclick="alert(1)"/>'), "sequence_icon_event_handler"),
        (_svg('<image href="https://example.com/x.png"/>'), "sequence_icon_image"),
        (_svg("<foreignObject><p>x</p></foreignObject>"), "sequence_icon_foreign_object"),
        (_svg('<a href="javascript:alert(1)"><rect/></a>'), "sequence_icon_external_link"),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'viewBox="0 0 1 1"><use xlink:href="https://example.com/s.svg#a"/></svg>',
            "sequence_icon_external_link",
        ),
        (_svg('<rect fill="url(https://example.com/p)"/>'), "sequence_icon_external_link"),
        (
            _svg("<style>@import 'https://example.com/a.css';</style>"),
            "sequence_icon_external_link",
        ),
        (
            _svg('<a href="#a"><set attributeName="href" to="javascript:alert(1)"/></a>'),
            "sequence_icon_external_link",
        ),
        (_svg("<rect/>", 'width="24"'), "sequence_icon_viewbox_missing"),
        ("<svg viewBox='0 0 1 1'><rect></svg>", "sequence_icon_unreadable"),
        ("pas du tout du XML", "sequence_icon_unreadable"),
        ('<html viewBox="0 0 1 1"/>', "sequence_icon_unreadable"),
        (
            '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY e "x">]>'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">&e;</svg>',
            "sequence_icon_unreadable",
        ),
        (b"\xff\xfe<svg/>", "sequence_icon_unreadable"),
        (_svg("<!--" + "x" * ICON_MAX_BYTES + "-->"), "sequence_icon_too_large"),
    ],
)
def test_svg_refuse_et_rien_n_est_ecrit(tmp_path: Path, svg: str | bytes, code: str) -> None:
    """Critère 4 : chaque SVG refusé l'est avec son code, et rien n'est écrit. C'est aussi la
    règle de sécurité : un SVG inséré dans la page des autres ne doit porter ni code ni
    ressource extérieure."""
    assert _code(svg) == code
    with pytest.raises(CartographieError) as refused:
        save_icon(tmp_path, "piege", svg, create=True)
    assert refused.value.code == code
    assert not (tmp_path / ICONS_DIR).exists()


def test_svg_admis_avec_ancres_locales() -> None:
    """Un lien vers un fragment du même SVG (`#…`), dans `href` ou dans `url(#…)`, est permis."""
    svg = _svg(
        '<defs><linearGradient id="g"><stop offset="0"/></linearGradient>'
        '<path id="p" d="M0 0h1"/></defs><use href="#p"/><rect fill="url(#g)"/>'
    )
    assert check_svg(svg) == svg


_ONE = 'xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"'
_XHTML = 'xmlns:h="http://www.w3.org/1999/xhtml"'


@pytest.mark.parametrize(
    ("svg", "code"),
    [
        # Ticket e57d2d63 : les sept SVG que l'ancien contrôle acceptait.
        (
            f'<svg {_ONE}><style><g/>@import "https://example.com/a.css";</style></svg>',
            "sequence_icon_external_link",
        ),
        (
            f'<svg {_ONE}><style>@\\69mport "https://example.com/a.css";</style></svg>',
            "sequence_icon_external_link",
        ),
        (
            f"<svg {_ONE}><style>rect{{fill:u\\72l(https://example.com/a.svg#x)}}</style></svg>",
            "sequence_icon_external_link",
        ),
        (
            f'<svg {_ONE}><h:img {_XHTML} src="https://example.com/p.png"/></svg>',
            "sequence_icon_element_forbidden",
        ),
        (
            f"<svg {_ONE}><h:iframe {_XHTML} "
            'srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;"/></svg>',
            "sequence_icon_element_forbidden",
        ),
        (
            f"<svg {_ONE}><h:iframe {_XHTML} "
            'src="data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;"/></svg>',
            "sequence_icon_element_forbidden",
        ),
        (
            f"<svg {_ONE}><rect "
            'style="background:image-set(&quot;https://example.com/a.png&quot; 1x)"/></svg>',
            "sequence_icon_external_link",
        ),
        # Variantes : casse, échappements, préfixe, commentaire au milieu.
        (_svg('<rect style="fill:U\\52L(https://example.com/a)"/>'), "sequence_icon_external_link"),
        (_svg('<rect fill="URL(https://example.com/a)"/>'), "sequence_icon_external_link"),
        (
            _svg("<style>@IMPORT 'https://example.com/a.css';</style>"),
            "sequence_icon_external_link",
        ),
        (
            _svg("<style>@im/**/port 'https://example.com/a.css';</style>"),
            "sequence_icon_external_link",
        ),
        (
            _svg("<rect style=\"background:-webkit-image-set('https://example.com/a.png' 1x)\"/>"),
            "sequence_icon_external_link",
        ),
        (
            _svg("<style>rect{fill:url(#g)}<g/>rect{fill:url(x.svg)}</style>"),
            "sequence_icon_external_link",
        ),
        # Un attribut qui charge une ressource, sur n'importe quel élément.
        (_svg('<rect src="https://example.com/a.png"/>'), "sequence_icon_external_link"),
        # Un élément du SVG hors de la liste permise.
        (_svg("<handler>alert(1)</handler>"), "sequence_icon_element_forbidden"),
        (_svg("<discard/>"), "sequence_icon_element_forbidden"),
        (
            '<svg viewBox="0 0 1 1"><iframe src="https://example.com"/></svg>',
            "sequence_icon_element_forbidden",
        ),
        (
            f'<svg {_ONE}><m:math xmlns:m="http://www.w3.org/1998/Math/MathML"/></svg>',
            "sequence_icon_element_forbidden",
        ),
    ],
)
def test_svg_qui_charge_ou_embarque_du_html_refuse(tmp_path: Path, svg: str, code: str) -> None:
    """Ticket e57d2d63 : le contrôle est une liste de ce qui est permis (éléments de dessin
    SVG, CSS lu après décodage, aucun attribut qui charge) ; rien n'est écrit."""
    assert _code(svg) == code
    with pytest.raises(CartographieError) as refused:
        save_icon(tmp_path, "serveur-acme", svg, create=True)
    assert refused.value.code == code
    assert not (tmp_path / ICONS_DIR).exists()


@pytest.mark.parametrize(
    "svg",
    [
        _svg("<style></style><rect/>"),
        _svg("<style>.trait{stroke:currentColor;fill:url(#g)}</style><rect class='trait'/>"),
        _svg("<style>.a{fill:url( '#g' )}</style><rect class='a'/>"),
        _svg('<rect style="fill:u\\72l(#g)"/>'),
        _svg(
            '<a href="#p"><animate attributeName="opacity" values="0;1" dur="1s"/></a>'
            '<g><use href="#p"/><title>Serveur</title><desc>Une icône</desc></g>'
        ),
        # Les métadonnées d'un outil de dessin (autre espace de noms) : ni dessinées ni
        # exécutées, gardées.
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:e="https://example.org/editeur" '
        'viewBox="0 0 1 1" e:version="1"><e:namedview e:zoom="2"/><rect/></svg>',
        # Sans espace de noms : le SVG tel que l'écrit une personne à la main.
        "<svg viewBox='0 0 1 1'><rect/></svg>",
    ],
)
def test_svg_admis_sans_ressource_exterieure(svg: str) -> None:
    """Critère 3 : `<style>` vide ou de classes locales, `url(#…)` même échappé, liens et
    animations locales, métadonnées d'outil : acceptés tels quels."""
    assert check_svg(svg) == svg


def test_icones_livrees_passent_la_regle() -> None:
    """Critère 2 : chaque icône du jeu de base d'Ossie passe le contrôle."""
    for name, svg in base_icons().items():
        assert check_svg(svg) == svg, name


def test_icone_rangee_refusee_par_la_nouvelle_regle_signalee_et_gardee(tmp_path: Path) -> None:
    """Critère 4 : un fichier déjà rangé et refusé par la nouvelle règle est signalé à la
    lecture avec son code, laissé en place, sans entrer au catalogue."""
    folder = tmp_path / ICONS_DIR
    folder.mkdir(parents=True)
    file = folder / "serveur-acme.svg"
    file.write_text(f'<svg {_ONE}><h:img {_XHTML} src="https://example.com/p.png"/></svg>')
    found = read_icon_catalog(tmp_path)
    assert "serveur-acme" not in found.icons
    assert [(p.path.rsplit("/", 1)[-1], p.code) for p in found.problems] == [
        ("serveur-acme.svg", "sequence_icon_element_forbidden")
    ]
    assert file.exists()


@pytest.mark.parametrize("name", ["Serveur", "mon serveur", "../serveur", "", "a" * 65, "-x"])
def test_nom_invalide_refuse(tmp_path: Path, name: str) -> None:
    """Critère 5 : majuscules, espace, `../`, chaîne vide, trop long ; rien n'est écrit."""
    with pytest.raises(CartographieError) as refused:
        save_icon(tmp_path, name, SVG, create=True)
    assert refused.value.code == "sequence_icon_name_invalid"
    assert not (tmp_path / ICONS_DIR).exists()


def test_relire_puis_reecrire_garde_les_octets(tmp_path: Path) -> None:
    """Critère 9 : une icône et le réglage de l'espace relus puis réécrits sans changement
    redonnent les mêmes octets (fins de ligne et mise en forme comprises)."""
    crlf = SVG.replace("\n", "\r\n").replace("><", ">\r\n  <")
    file = tmp_path / icon_path("etagere")
    file.parent.mkdir(parents=True)
    file.write_bytes(crlf.encode("utf-8"))
    before = file.read_bytes()
    save_icon(tmp_path, "etagere", read_icon_catalog(tmp_path).icons["etagere"].svg, create=False)
    assert file.read_bytes() == before
    settings = tmp_path / SETTINGS_PATH
    settings.parent.mkdir(parents=True)
    settings.write_text("# réglé pour la librairie\nparticipant_gap:   80\n", encoding="utf-8")
    written = settings.read_bytes()
    write_space_gap(tmp_path, read_space_gap(tmp_path)[0])
    assert settings.read_bytes() == written


def test_fichier_inconnu_signale_jamais_supprime(tmp_path: Path) -> None:
    """Critère 10 : ce que rien ne reconnaît dans le dossier des icônes est signalé à la
    lecture et laissé en place ; un SVG déposé à la main qui ne passe pas les règles aussi,
    sans entrer au catalogue."""
    folder = tmp_path / ICONS_DIR
    (folder / "sous-dossier").mkdir(parents=True)
    (folder / "notes.txt").write_text("à trier", encoding="utf-8")
    (folder / "Logo.svg").write_text(SVG, encoding="utf-8")
    (folder / "piege.svg").write_text(_svg("<script>alert(1)</script>"), encoding="utf-8")
    (folder / "ok.svg").write_text(SVG, encoding="utf-8")
    (folder / "lien.svg").symlink_to(folder / "ok.svg")
    found = read_icon_catalog(tmp_path)
    assert "ok" in found.icons
    assert {"Logo", "piege", "lien"}.isdisjoint(found.icons)
    assert sorted((p.path.rsplit("/", 1)[-1], p.code) for p in found.problems) == [
        ("Logo.svg", "sequence_icon_file_unknown"),
        ("lien.svg", "sequence_icon_file_unknown"),
        ("notes.txt", "sequence_icon_file_unknown"),
        ("piege.svg", "sequence_icon_script"),
        ("sous-dossier", "sequence_icon_file_unknown"),
    ]
    for name in ("notes.txt", "Logo.svg", "piege.svg", "sous-dossier", "lien.svg"):
        assert (folder / name).exists() or (folder / name).is_symlink()


# --- Icône d'un type ------------------------------------------------------------------------


def test_cle_du_type_ecrite_relue_et_absente_sans_icone() -> None:
    assert "x-sequence-icon" not in dump_type(APP)
    text = dump_type(replace(APP, sequence_icon="serveur-acme"))
    assert "x-sequence-icon: serveur-acme\n" in text
    assert parse_type("application", text).sequence_icon == "serveur-acme"
    assert check_type(replace(APP, sequence_icon="serveur-acme"), catalog()) == []
    bad = check_type(replace(APP, sequence_icon="Pas Un Nom"), catalog())
    assert [(p.code, p.field) for p in bad] == [("type_sequence_icon_invalid", "x-sequence-icon")]


def test_icone_d_un_type(tmp_path: Path) -> None:
    """Critère 7 : un type qui porte une icône rend son nom ; sans icône, rien. L'écriture
    passe par le type, et refuse une icône hors du catalogue."""
    save_type(tmp_path, APP, create=True)
    save_type(tmp_path, STOCK, create=True)
    save_icon(tmp_path, "serveur-acme", SVG, create=True)
    set_type_icon(tmp_path, "application", "serveur-acme")
    types = read_cartographie(tmp_path).types
    assert type_icon(types["application"]) == "serveur-acme"
    assert type_icon(types["stock"]) is None
    assert type_icons(types) == {"application": "serveur-acme"}
    assert "x-sequence-icon: serveur-acme" in (tmp_path / type_path("application")).read_text()
    for name, code in (
        ("inconnue", "sequence_icon_unknown"),
        ("../x", "sequence_icon_name_invalid"),
    ):
        with pytest.raises(CartographieError) as refused:
            set_type_icon(tmp_path, "application", name)
        assert refused.value.code == code
    with pytest.raises(CartographieError) as missing:
        set_type_icon(tmp_path, "absent", "personne")
    assert missing.value.code == "type_not_found"
    set_type_icon(tmp_path, "application", None)
    assert type_icon(read_cartographie(tmp_path).types["application"]) is None
    assert "x-sequence-icon" not in (tmp_path / type_path("application")).read_text()


# --- Écart entre participants ---------------------------------------------------------------


def _annex(root: Path, key: str, text: str) -> None:
    file = root / annex_path(key)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def test_ecart_par_niveau(tmp_path: Path) -> None:
    """Critère 8 : sans réglage 42 ; espace à 80 : 80 ; séquence à 120 : 120, quel que soit
    l'espace."""
    _annex(tmp_path, "SEQ-COMMANDE", "version: 1\nnom: Commande d'un livre\n")
    _annex(tmp_path, "SEQ-RETOUR", "version: 1\nnom: Retour\nparticipant_gap: 120\n")
    assert effective_gap(tmp_path, "SEQ-COMMANDE").value == DEFAULT_GAP == 42
    assert effective_gap(tmp_path, "SEQ-COMMANDE").source == GAP_DEFAULT
    assert effective_gap(tmp_path, "SEQ-ABSENTE").value == 42
    write_space_gap(tmp_path, 80)
    assert (tmp_path / SETTINGS_PATH).read_text() == "participant_gap: 80\n"
    assert (
        effective_gap(tmp_path, "SEQ-COMMANDE").value,
        effective_gap(tmp_path, "SEQ-COMMANDE").source,
    ) == (80, GAP_SPACE)
    assert (
        effective_gap(tmp_path, "SEQ-RETOUR").value,
        effective_gap(tmp_path, "SEQ-RETOUR").source,
    ) == (120, GAP_SEQUENCE)
    write_space_gap(tmp_path, None)
    assert not (tmp_path / SETTINGS_PATH).exists()
    assert effective_gap(tmp_path, "SEQ-RETOUR").value == 120


@pytest.mark.parametrize("value", ["-5", "large", "''", "", "true", "401", "12.5"])
def test_ecart_invalide_signale_et_niveau_au_dessus(tmp_path: Path, value: str) -> None:
    """Critère 8 : une valeur invalide (négative, texte, vide…) est signalée à la lecture, et
    l'écart retombe sur le niveau au-dessus."""
    (tmp_path / SETTINGS_PATH).parent.mkdir(parents=True)
    (tmp_path / SETTINGS_PATH).write_text("participant_gap: 80\n", encoding="utf-8")
    _annex(tmp_path, "SEQ-COMMANDE", f"version: 1\nparticipant_gap: {value}\n")
    gap = effective_gap(tmp_path, "SEQ-COMMANDE")
    assert (gap.value, gap.source) == (80, GAP_SPACE)
    assert [(p.code, p.field) for p in gap.problems] == [
        ("sequence_gap_invalid", "participant_gap")
    ]
    (tmp_path / SETTINGS_PATH).write_text(f"participant_gap: {value}\n", encoding="utf-8")
    _annex(tmp_path, "SEQ-COMMANDE", "version: 1\n")
    gap = effective_gap(tmp_path, "SEQ-COMMANDE")
    assert (gap.value, gap.source) == (42, GAP_DEFAULT)
    assert [p.code for p in gap.problems] == ["sequence_gap_invalid"]


def test_ecart_de_l_espace_refuse_a_l_ecriture(tmp_path: Path) -> None:
    for value in (-1, 401, True, "80"):
        with pytest.raises(CartographieError) as refused:
            write_space_gap(tmp_path, value)  # type: ignore[arg-type]
        assert refused.value.code == "sequence_gap_invalid"
    assert not (tmp_path / SETTINGS_PATH).exists()
    write_space_gap(tmp_path, 0)
    assert read_space_gap(tmp_path) == (0, [])
