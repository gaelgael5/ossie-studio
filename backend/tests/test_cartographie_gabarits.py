"""Gabarits des producteurs de contenu (epic bc81f597, ticket 47a22a91) : section
`gabarits` du fichier d'extension d'un type, et emplacement et en-tête des fiches
`cartographie/generated/<type>/<objet>.<gabarit>.gab.md`."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.gabarits import (
    DEFAULT_CAP,
    Case,
    Gabarit,
    Seen,
    fiche_header,
    fiche_of_path,
    fiche_path,
    fiche_path_of,
    parse_gabarits,
    split_fiche,
)
from ossie_studio.cartographie.space import read_cartographie, save_gabarits

EXTEND = "cartographie/types/application.extend.yaml"

FILES: dict[str, str] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\n"
        "x-archimate: ApplicationComponent\n"
        "properties:\n"
        "  criticite:\n"
        "    type: string\n"
        "  cout:\n"
        "    type: number\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\n",
    "cartographie/types/sert.schema.yaml": "title: Sert\nx-archimate: Serving\n",
    "cartographie/objets/application/portail-client.yaml": (
        "cle: PORTAIL-CLIENT\ntype: application\nnom: Portail client\n"
    ),
}

# Deux gabarits, des commentaires, un ordre des clés qui n'est pas celui de l'écriture
# d'un fichier neuf, une liste en style « flux » : relu puis réécrit, rien ne bouge.
TWO_GABARITS = """\
# Réglages du type application
definition: Une application du SI.
gabarits:
  # Fiche lue par le moteur de recherche
  - nom: indexation
    titres:
      - relation: flux
        sens: sortantes
        titre: Envoie des flux à
    proprietes_decochees:
      - cout
    relations_decochees:
      - relation: flux
        sens: entrantes  # on ne veut pas les flux reçus
  - nom: resume
    vus:
      proprietes: [criticite, cout]
      relations:
        - relation: flux
          sens: sortantes
        - relation: flux
          sens: entrantes
"""


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write(tmp_path, FILES)
    return tmp_path


def _codes(root: Path) -> list[tuple[str, str]]:
    return [(p.code, p.detail) for p in read_cartographie(root).problems if p.path == EXTEND]


# --- Critère 1 : lecture, puis réécriture à l'identique ---------------------------------


def test_deux_gabarits_lus_puis_reecrits_a_l_identique(root: Path) -> None:
    _write(root, {EXTEND: TWO_GABARITS})
    space = read_cartographie(root)
    assert _codes(root) == []
    indexation, resume = space.gabarits["application"]
    assert indexation == Gabarit(
        "indexation",
        unchecked_properties=("cout",),
        unchecked_cases=(Case("flux", "entrantes"),),
        titles=((Case("flux", "sortantes"), "Envoie des flux à"),),
    )
    assert indexation.title_of(Case("flux", "sortantes")) == "Envoie des flux à"
    assert indexation.title_of(Case("flux", "entrantes")) is None
    assert not indexation.is_checked(Case("flux", "entrantes"))
    assert indexation.is_checked(Case("flux", "sortantes"))
    assert not indexation.is_checked_property("cout")
    assert indexation.is_checked_property("criticite")
    assert resume.seen == Seen(
        ("criticite", "cout"), (Case("flux", "sortantes"), Case("flux", "entrantes"))
    )
    save_gabarits(root, "application", space.gabarits["application"])
    assert (root / EXTEND).read_text(encoding="utf-8") == TWO_GABARITS


def test_un_fichier_neuf_suit_l_ordre_d_ecriture(root: Path) -> None:
    """Un gabarit écrit dans un fichier qui n'en avait pas : clés dans l'ordre nom,
    propriétés, relations, titres, vus ; une liste vide n'est pas écrite ; une liste vide
    de gabarits retire la section (et le fichier s'il n'a plus rien)."""
    gabarit = Gabarit(
        "indexation",
        unchecked_properties=("cout",),
        unchecked_cases=(Case("flux", "entrantes"),),
        titles=((Case("sert", "sortantes"), " Sert  à\n"),),
        seen=Seen(("criticite", "cout"), (Case("flux", "sortantes"),)),
    )
    save_gabarits(root, "application", [gabarit, Gabarit("resume")])
    data = yaml.safe_load((root / EXTEND).read_text(encoding="utf-8"))
    assert data == {
        "gabarits": [
            {
                "nom": "indexation",
                "proprietes_decochees": ["cout"],
                "relations_decochees": [{"relation": "flux", "sens": "entrantes"}],
                # Le titre est rogné, ses blancs intérieurs réduits à une espace.
                "titres": [{"relation": "sert", "sens": "sortantes", "titre": "Sert à"}],
                "vus": {
                    "proprietes": ["criticite", "cout"],
                    "relations": [{"relation": "flux", "sens": "sortantes"}],
                },
            },
            {"nom": "resume"},
        ]
    }
    assert list(data["gabarits"][0]) == [
        "nom",
        "proprietes_decochees",
        "relations_decochees",
        "titres",
        "vus",
    ]
    save_gabarits(root, "application", [])
    assert not (root / EXTEND).exists()


def test_les_autres_sections_ne_bougent_pas(root: Path) -> None:
    _write(root, {EXTEND: "definition: Une application.\nmasquees:\n- cout\n"})
    save_gabarits(root, "application", [Gabarit("indexation")])
    space = read_cartographie(root)
    assert space.definitions["application"] == "Une application."
    assert space.hidden["application"] == ["cout"]
    assert [g.name for g in space.gabarits["application"]] == ["indexation"]
    save_gabarits(root, "application", [])
    assert yaml.safe_load((root / EXTEND).read_text(encoding="utf-8")) == {
        "definition": "Une application.",
        "masquees": ["cout"],
    }


# --- Critère 2 : refus nommés ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("gabarits", "code", "detail"),
    [
        ([Gabarit("index.v2")], "gabarit_name_dot", {"rank": 1, "name": "index.v2"}),
        ([Gabarit("ok"), Gabarit("")], "gabarit_name_empty", {"rank": 2}),
        ([Gabarit("   ")], "gabarit_name_empty", {"rank": 1}),
        (
            [Gabarit("Index Recherche")],
            "gabarit_name_invalid",
            {"rank": 1, "name": "Index Recherche"},
        ),
        (
            [Gabarit("indexation"), Gabarit("resume"), Gabarit("indexation")],
            "gabarit_name_taken",
            {"rank": 3, "name": "indexation"},
        ),
        (
            [Gabarit("indexation", unchecked_cases=(Case("flux", "sortant"),))],
            "gabarit_direction_unknown",
            {"rank": 1, "name": "indexation", "relation": "flux", "direction": "sortant"},
        ),
        (
            [Gabarit("indexation", titles=((Case("flux", "aller"), "Aller"),))],
            "gabarit_direction_unknown",
            {"rank": 1, "name": "indexation", "relation": "flux", "direction": "aller"},
        ),
        (
            [Gabarit("indexation", titles=((Case("flux", "sortantes"), "x" * 81),))],
            "gabarit_title_too_long",
            {
                "rank": 1,
                "name": "indexation",
                "relation": "flux",
                "direction": "sortantes",
                "max": 80,
            },
        ),
    ],
)
def test_refus_nommes(
    root: Path, gabarits: list[Gabarit], code: str, detail: dict[str, object]
) -> None:
    with pytest.raises(CartographieError) as exc:
        save_gabarits(root, "application", gabarits)
    assert (exc.value.code, exc.value.status, exc.value.detail) == (code, 400, detail)
    assert not (root / EXTEND).exists()


def test_type_inconnu(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_gabarits(root, "inconnu", [Gabarit("indexation")])
    assert (exc.value.code, exc.value.status) == ("type_not_found", 404)


def test_nom_rogne_et_titre_vide_ignore(root: Path) -> None:
    """Le nom est rogné ; un titre vide n'est pas un titre modifié (le titre calculé reste) ;
    une même entrée donnée deux fois n'est écrite qu'une fois."""
    save_gabarits(
        root,
        "application",
        [
            Gabarit(
                " indexation ",
                unchecked_properties=("cout", "cout"),
                unchecked_cases=(Case("flux", "entrantes"), Case("flux", "entrantes")),
                titles=((Case("flux", "sortantes"), "  "),),
            )
        ],
    )
    [gabarit] = read_cartographie(root).gabarits["application"]
    assert gabarit == Gabarit(
        "indexation", unchecked_properties=("cout",), unchecked_cases=(Case("flux", "entrantes"),)
    )


# --- Critère 3 : une entrée qui ne désigne plus rien -------------------------------------


def test_une_entree_perimee_est_lue_puis_retiree_a_l_ecriture(root: Path) -> None:
    stale = """\
gabarits:
  - nom: indexation
    proprietes_decochees:
      - cout
      - ancienne
    relations_decochees:
      - relation: flux
        sens: entrantes
      - relation: disparue
        sens: sortantes
    titres:
      - relation: disparue
        sens: entrantes
        titre: Plus là
    vus:
      proprietes: [criticite, ancienne]
      relations:
        - relation: disparue
          sens: sortantes
"""
    _write(root, {EXTEND: stale})
    space = read_cartographie(root)
    assert _codes(root) == []
    [gabarit] = space.gabarits["application"]
    assert "ancienne" in gabarit.unchecked_properties
    save_gabarits(root, "application", space.gabarits["application"])
    assert yaml.safe_load((root / EXTEND).read_text(encoding="utf-8")) == {
        "gabarits": [
            {
                "nom": "indexation",
                "proprietes_decochees": ["cout"],
                "relations_decochees": [{"relation": "flux", "sens": "entrantes"}],
                "vus": {"proprietes": ["criticite"], "relations": []},
            }
        ]
    }


def test_un_attribut_archimate_n_est_pas_perime(root: Path) -> None:
    """Les propriétés du type sont ses attributs ArchiMate et ses propriétés ajoutées ; un
    type de relation peut avoir ses gabarits (sa fiche porte sa source et sa cible)."""
    _write(root, {"cartographie/types/acces.schema.yaml": "title: Accès\nx-archimate: Access\n"})
    assert "acces" in read_cartographie(root).type_properties("acces")
    save_gabarits(root, "acces", [Gabarit("indexation", unchecked_properties=("acces",))])
    [gabarit] = read_cartographie(root).gabarits["acces"]
    assert gabarit.unchecked_properties == ("acces",)


# --- Lecture : signalements sans bloquer les autres sections ------------------------------


def test_un_fichier_ecrit_a_la_main_est_signale(root: Path) -> None:
    _write(
        root,
        {
            EXTEND: """\
definition: Une application.
gabarits:
  - nom: index.v2
  - nom: resume
  - nom: resume
  - nom: ''
  - nom: indexation
    relations_decochees:
      - relation: flux
        sens: sortant
"""
        },
    )
    space = read_cartographie(root)
    assert space.definitions["application"] == "Une application."
    assert sorted(_codes(root)) == [
        ("gabarit_direction_unknown", "indexation : flux/sortant"),
        ("gabarit_name_dot", "index.v2"),
        ("gabarit_name_empty", ""),
        ("gabarit_name_taken", "resume"),
    ]
    # Les gabarits restent lus (l'écran les montre, on peut les supprimer) ; une case au
    # sens inconnu ne désigne rien : elle n'est pas lue.
    names = [g.name for g in space.gabarits["application"]]
    assert names == ["index.v2", "resume", "resume", "", "indexation"]
    assert space.gabarits["application"][-1].unchecked_cases == ()


@pytest.mark.parametrize(
    "section",
    [
        "gabarits: indexation\n",
        "gabarits:\n- indexation\n",
        "gabarits:\n- nom: 3\n",
        "gabarits:\n- nom: a\n  proprietes_decochees: cout\n",
        "gabarits:\n- nom: a\n  relations_decochees: [flux]\n",
        "gabarits:\n- nom: a\n  titres:\n  - relation: flux\n    sens: sortantes\n",
        "gabarits:\n- nom: a\n  vus: [cout]\n",
    ],
)
def test_section_illisible(section: str) -> None:
    with pytest.raises(CartographieError) as exc:
        parse_gabarits(yaml.safe_load(section))
    assert exc.value.code == "type_extend_unreadable"


def test_section_illisible_signalee_sur_le_fichier(root: Path) -> None:
    _write(root, {EXTEND: "gabarits: indexation\n"})
    space = read_cartographie(root)
    assert "application" not in space.gabarits
    assert [c for c, _d in _codes(root)] == ["type_extend_unreadable"]


# --- Plafond de lignes par section (décision de Gael du 11/12/2026) -----------------------


def test_plafond_par_defaut_et_plafond_regle(root: Path) -> None:
    """Le plafond se règle dans chaque gabarit, à 200 lignes par section par défaut ; il ne
    s'écrit que s'il diffère du défaut, et se relit tel qu'écrit."""
    assert DEFAULT_CAP == 200
    assert Gabarit("indexation").cap == 200
    save_gabarits(root, "application", [Gabarit("indexation"), Gabarit("resume", cap=50)])
    written = yaml.safe_load((root / EXTEND).read_text(encoding="utf-8"))
    assert written["gabarits"] == [
        {"nom": "indexation"},
        {"nom": "resume", "plafond_par_section": 50},
    ]
    indexation, resume = read_cartographie(root).gabarits["application"]
    assert (indexation.cap, resume.cap) == (200, 50)
    assert _codes(root) == []


@pytest.mark.parametrize("cap", [0, -3])
def test_plafond_refuse_s_il_n_est_pas_positif(root: Path, cap: int) -> None:
    with pytest.raises(CartographieError) as exc:
        save_gabarits(root, "application", [Gabarit("indexation"), Gabarit("resume", cap=cap)])
    assert (exc.value.code, exc.value.status, exc.value.detail) == (
        "gabarit_cap_invalid",
        400,
        {"rank": 2, "name": "resume", "min": 1},
    )
    assert not (root / EXTEND).exists()


@pytest.mark.parametrize("value", ["0", "-1", "beaucoup", "true", "12.5"])
def test_plafond_ecrit_a_la_main_invalide_est_signale(root: Path, value: str) -> None:
    """Un plafond écrit à la main qui n'est pas un entier positif est signalé sur le
    fichier ; le gabarit reste lu, avec le plafond par défaut."""
    _write(root, {EXTEND: f"gabarits:\n  - nom: indexation\n    plafond_par_section: {value}\n"})
    space = read_cartographie(root)
    assert _codes(root) == [("gabarit_cap_invalid", f"indexation : {value}")]
    assert [g.cap for g in space.gabarits["application"]] == [200]


# --- Critère 4 : l'emplacement d'une fiche, et son en-tête --------------------------------


def test_chemin_d_une_fiche() -> None:
    expected = "cartographie/generated/application/portail-client.indexation.gab.md"
    assert fiche_path("application", "portail-client", "indexation") == expected
    assert fiche_path_of("cartographie/objets/application/portail-client.yaml", "indexation") == (
        expected
    )
    assert fiche_of_path(expected) == ("application", "portail-client", "indexation")


@pytest.mark.parametrize(
    "path",
    [
        "cartographie/generated/application/portail-client.gab.md",
        "cartographie/generated/application/portail-client.indexation.md",
        "cartographie/generated/portail-client.indexation.gab.md",
        "cartographie/generated/application/sous/portail-client.indexation.gab.md",
        "cartographie/objets/application/portail-client.indexation.gab.md",
        "cartographie/generated/application/.indexation.gab.md",
        "cartographie/generated/application/portail-client..gab.md",
    ],
)
def test_ce_qui_n_est_pas_une_fiche(path: str) -> None:
    assert fiche_of_path(path) is None


def test_fiche_path_of_refuse_un_chemin_qui_n_est_pas_un_objet() -> None:
    with pytest.raises(ValueError):
        fiche_path_of("cartographie/types/application.schema.yaml", "indexation")


def test_en_tete_d_une_fiche() -> None:
    header = fiche_header("application", "PORTAIL-CLIENT", "indexation")
    assert header == "---\ntype: application\ncle: PORTAIL-CLIENT\ngabarit: indexation\n---\n"
    assert split_fiche(header + "# Portail client\n") == (
        {"type": "application", "cle": "PORTAIL-CLIENT", "gabarit": "indexation"},
        "# Portail client\n",
    )
    # Une clé qui se lirait autrement qu'en texte (« NO » : faux en YAML 1.1) reste un texte.
    odd = fiche_header("null", "NO", "true")
    assert split_fiche(odd)[0] == {"type": "null", "cle": "NO", "gabarit": "true"}
    # Sans en-tête lisible : le texte entier est le corps.
    assert split_fiche("# Titre\n") == (None, "# Titre\n")
    assert split_fiche("---\n: [ouvert\n---\nx\n") == (None, "---\n: [ouvert\n---\nx\n")
    assert split_fiche("---\n- liste\n---\nx\n") == (None, "---\n- liste\n---\nx\n")
