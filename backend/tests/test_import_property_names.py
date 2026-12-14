"""Le nom de propriété d'une colonne d'import (`imports.columns.property_name`) et la
correspondance par nom, alignés sur la règle unique des slugs (bug e5f34151).

Gael, 6 décembre 2026. Question posée : « J'aligne la fonction de l'import sur la règle
unique ? Je recommande oui, avant toute PR : elle chercherait d'abord `main_d_oeuvre`,
puis `main_d_uvre` si rien ne correspond, pour que les propriétés déjà créées à
l'ancienne restent reconnues. » Réponse : « 1.oui ».

La liste des cas est partagée avec l'écran (`frontend/src/propertyNameCases.json`, lue
aussi par `frontend/src/cartographie/propertySettings.test.ts`) :
- `sameName` : libellé, nom — `property_name` (ici) et `technicalName` (écran) rendent
  le même nom ;
- `formatDiffers` : libellé, nom ici, nom à l'écran — les cas où les deux divergent
  parce que chacune garde son format (libellé sans caractère exploitable, premier
  caractère qui n'est pas une lettre).
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

from ossie_studio.imports.columns import (
    auto_property,
    compare,
    effective_mapping,
    follow_renames,
    legacy_property_name,
    minimal_mapping,
    property_name,
    resolve_template,
)

_FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
_CASES = json.loads((_FRONT / "propertyNameCases.json").read_text(encoding="utf-8"))
_SLUG_CASES: list[list[str]] = json.loads((_FRONT / "slugCases.json").read_text(encoding="utf-8"))
# Le nom d'une propriété d'un type de cartographie (`_PROPERTY_NAME`).
_VALID = re.compile(r"^[a-z][a-z0-9_]*$")

STRAIGHT = "Main d'œuvre"
CURLY = "Main d\u2019œuvre"  # apostrophe typographique


def test_la_liste_partagee_couvre_les_cas_demandes() -> None:
    same = dict(map(tuple, _CASES["sameName"]))
    assert same[STRAIGHT] == same[CURLY] == "main_d_oeuvre"
    assert same["Cœur de métier"] == "coeur_de_metier"
    assert same["Straße"] == "strasse"
    differ = {label: (server, screen) for label, server, screen in _CASES["formatDiffers"]}
    assert differ[""] == differ["???"] == differ["\u2019\u2019"] == ("colonne", "")
    assert differ["123"] == ("c_123", "")


@pytest.mark.parametrize(("label", "name"), _CASES["sameName"])
def test_meme_nom_que_cote_ecran(label: str, name: str) -> None:
    assert property_name(label) == name
    assert _VALID.fullmatch(name)


@pytest.mark.parametrize(("label", "server", "screen"), _CASES["formatDiffers"])
def test_format_propre_au_serveur(label: str, server: str, screen: str) -> None:
    """Rien d'exploitable : `colonne` ici, un nom vide à l'écran. Premier caractère qui
    n'est pas une lettre : préfixe `c_` ici, chiffres de tête retirés à l'écran."""
    assert property_name(label) == server
    assert _VALID.fullmatch(server)
    assert server != screen


@pytest.mark.parametrize(("label", "slug"), [c for c in _SLUG_CASES if c[1][:1].isalpha()])
def test_memes_caracteres_qu_un_slug(label: str, slug: str) -> None:
    """Une seule source côté serveur (`slugs.slug_letters`) : le nom a les caractères du
    slug, avec des tirets bas à la place des tirets, et sans la coupe à 64 caractères."""
    assert property_name(label)[: len(slug)] == slug.replace("-", "_")


def test_aucune_coupe() -> None:
    assert property_name("a" * 200) == "a" * 200


def test_l_ancienne_regle_reste_celle_d_avant() -> None:
    """`legacy_property_name` : gardée pour le seul repli de la correspondance."""
    assert legacy_property_name(STRAIGHT) == legacy_property_name(CURLY) == "main_d_uvre"
    assert legacy_property_name("Cœur de métier") == "c_ur_de_metier"
    assert legacy_property_name("Straße") == "stra_e"
    # Sans œ, æ ni ß, les deux règles donnent le même nom.
    for label in ("Réduction (pct)", "2e adresse", "Pays", "date_de_debut", "", "???"):
        assert legacy_property_name(label) == property_name(label)


def test_rapprochement_le_nouveau_nom_d_abord_l_ancien_en_repli() -> None:
    for column in (STRAIGHT, CURLY):
        assert auto_property(column, ["main_d_oeuvre"]) == "main_d_oeuvre"
        # Une propriété créée avant l'alignement reste reconnue.
        assert auto_property(column, ["main_d_uvre"]) == "main_d_uvre"
        # Les deux présentes : le nouveau nom gagne, quel que soit l'ordre du modèle.
        assert auto_property(column, ["main_d_uvre", "main_d_oeuvre"]) == "main_d_oeuvre"
        assert auto_property(column, ["main_d_oeuvre", "main_d_uvre"]) == "main_d_oeuvre"
        assert auto_property(column, ["pays", "canal"]) is None
    assert effective_mapping(
        ["Cœur de métier", "Straße", "Ex æquo"], ["c_ur_de_metier", "strasse", "ex_quo", "ex_aequo"]
    ) == {"Cœur de métier": "c_ur_de_metier", "Straße": "strasse", "Ex æquo": "ex_aequo"}


def test_une_colonne_garde_la_propriete_qu_elle_trouvait_si_elle_porte_le_nouveau_nom() -> None:
    """Le modèle d'un référentiel accepte des noms libres : `coeur` et « Cœur » portent
    tous deux le nom `coeur` selon la règle unique. Chaque colonne garde la sienne."""
    props = ["coeur", "Cœur"]
    assert auto_property("Coeur", props) == auto_property("Coeur", props[::-1]) == "coeur"
    assert auto_property("Cœur", props) == auto_property("Cœur", props[::-1]) == "Cœur"
    # Une propriété « Cœur » restait trouvée par une colonne « C ur » : toujours.
    assert auto_property("C ur", ["Cœur"]) == "Cœur"
    # Deux propriétés de même nom normalisé : la dernière du modèle, comme avant.
    assert auto_property("Pays", ["Pays", "pays"]) == "pays"
    assert auto_property("Pays", ["pays", "Pays"]) == "Pays"


def test_le_rapprochement_ne_change_que_pour_une_propriete_au_nouveau_nom() -> None:
    """Sur toutes les listes d'une à trois propriétés tirées de ces noms : le résultat
    est celui de l'ancienne règle, sauf quand une propriété porte le nom de la colonne
    selon la règle unique et que celle de l'ancienne règle ne le porte pas."""
    names = [STRAIGHT, "main_d_oeuvre", "main_d_uvre", "Cœur", "coeur", "c_ur", "Coeur", "Pays", ""]
    changed = 0
    for size in (1, 2, 3):
        for props in itertools.permutations(names, size):
            former = {legacy_property_name(p): p for p in props}
            for column in names:
                old, new = former.get(legacy_property_name(column)), auto_property(column, [*props])
                if new == old:
                    continue
                changed += 1
                wanted = property_name(column)
                assert new is not None and property_name(new) == wanted, (column, props)
                assert old is None or property_name(old) != wanted, (column, props)
    assert changed > 0


def test_colonne_vide_ou_sans_caractere_exploitable() -> None:
    for column in ("", "???", "\u2019\u2019"):
        assert property_name(column) == "colonne"
        assert auto_property(column, ["pays", "canal"]) is None
    rows = compare(["", "Pays"], ["pays"])
    assert [(r["property"], r["proposed"]) for r in rows] == [(None, "colonne"), ("pays", "pays")]


def test_colonne_qui_ne_commence_pas_par_une_lettre() -> None:
    assert property_name("123") == "c_123"
    assert property_name("2e étage") == "c_2e_etage"
    assert auto_property("123", ["c_123"]) == "c_123"
    assert auto_property("123", ["pays"]) is None


def test_deux_colonnes_qui_donnent_le_meme_nom() -> None:
    cols = [STRAIGHT, CURLY]
    assert [r["proposed"] for r in compare(cols, [])] == ["main_d_oeuvre", "main_d_oeuvre"]
    assert effective_mapping(cols, ["main_d_oeuvre"]) == dict.fromkeys(cols, "main_d_oeuvre")
    assert effective_mapping(cols, ["main_d_uvre"]) == dict.fromkeys(cols, "main_d_uvre")
    # « Résoudre le template » relie la propriété à la première des deux colonnes.
    resolved = resolve_template(
        [("main_d_oeuvre", "string")], None, {STRAIGHT: ["a"], CURLY: ["b"]}
    )
    assert resolved == '{\n  "main_d_oeuvre": $["Main d\'œuvre"]\n}\n'
    # Un choix les départage : la propriété prise n'est plus attribuée par le nom.
    assert effective_mapping(cols, ["main_d_oeuvre"], {CURLY: "main_d_oeuvre"}) == {
        STRAIGHT: None,
        CURLY: "main_d_oeuvre",
    }
    # « Cœur » et « Coeur » donnent maintenant le même nom (avant : `c_ur` et `coeur`).
    assert effective_mapping(["Coeur", "Cœur"], ["coeur"]) == {"Coeur": "coeur", "Cœur": "coeur"}


def test_colonne_deja_rapprochee_d_une_propriete_nommee_a_l_ancienne() -> None:
    cols, props = ["Pays", STRAIGHT], ["pays", "main_d_uvre"]
    # Par le nom seul : le repli la retrouve ; rien n'est renommé, le nom proposé pour
    # une nouvelle propriété est celui de la règle unique.
    rows = compare(cols, props)
    assert [(r["property"], r["chosen"], r["proposed"]) for r in rows] == [
        ("pays", False, "pays"),
        ("main_d_uvre", False, "main_d_oeuvre"),
    ]
    resolved = resolve_template(
        [("pays", "string"), ("main_d_uvre", "string")], None, {"Pays": ["FR"], STRAIGHT: ["x"]}
    )
    assert resolved == '{\n  "pays": $.Pays,\n  "main_d_uvre": $["Main d\'œuvre"]\n}\n'
    # Un choix égal à la correspondance par nom n'est toujours pas gardé.
    assert minimal_mapping(cols, props, {STRAIGHT: "main_d_uvre"}) == {}
    # Par un choix enregistré : il l'emporte, même quand le nouveau nom arrive dans le
    # modèle, et la déclaration le garde.
    both = [*props, "main_d_oeuvre"]
    chosen = {STRAIGHT: "main_d_uvre"}
    assert effective_mapping(cols, both, chosen)[STRAIGHT] == "main_d_uvre"
    assert minimal_mapping(cols, both, chosen) == chosen
    # Sans choix, les deux présentes : le nouveau nom gagne.
    assert effective_mapping(cols, both)[STRAIGHT] == "main_d_oeuvre"
    # La propriété renommée à la main vers le nouveau nom : la colonne la suit.
    renamed = follow_renames(
        cols, props, ["pays", "main_d_oeuvre"], {}, {"main_d_uvre": "main_d_oeuvre"}
    )
    assert renamed == {}
    assert effective_mapping(cols, ["pays", "main_d_oeuvre"], renamed)[STRAIGHT] == "main_d_oeuvre"
