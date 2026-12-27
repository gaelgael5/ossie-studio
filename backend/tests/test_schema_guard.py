"""Faille H5 : un JSON Schema écrit par une personne (modèle d'un référentiel, propriétés
ajoutées d'un type de la cartographie, modèle des définitions) ne fait jamais sortir le
serveur, et s'évalue en temps borné.

Un compte qui peut écrire un modèle y mettait :

- un `$ref` vers une adresse (`http://…`) ou un fichier (`file:///…`) : jsonschema le suivait
  depuis le serveur, sans garde ni délai — requête vers un service interne, lecture d'un
  fichier JSON du serveur dont le contenu se devine par `enum` (une valeur refusée ou
  acceptée selon ce que dit le fichier), attente sans fin sur une adresse qui ne répond pas ;
- un `pattern` comme `^(a+)+$` : le moteur `re`, à retour arrière, met un temps exponentiel
  à refuser `aaaa…a!` ;
- tout autre mot-clé, que rien ne contrôlait : `not`, ou `patternProperties`, lui aussi
  évalué par `re`.

Chaque vecteur est essayé sur les trois familles de modèles : refusé à l'enregistrement du
modèle, et sans effet à la validation d'un modèle déjà écrit (poussé dans Git, ou enregistré
avant la règle), qui se lit et se valide sans planter. Un tel modèle laisse écrire ses
valeurs et publier le brouillon, qui le signale : seule sa réécriture est refusée.

Exemples inventés : une librairie en ligne.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.api.referentiel_imports import _add_property as ajouter_au_modele
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoObject,
    CartoType,
    check_object,
    check_type,
    dump_type,
    type_keyword_problems,
    type_path,
)
from ossie_studio.cartographie.space import read_cartographie, save_object, save_type
from ossie_studio.definitions.format import (
    Definition,
    DefinitionError,
    read_definitions,
    save_definition,
)
from ossie_studio.definitions.model import (
    PROPERTY_INVALID,
    ModelError,
    keyword_problems,
    save_model,
    shape_problems,
)
from ossie_studio.definitions.rules import DefinitionRule
from ossie_studio.definitions.values import MODEL_PATH, value_problems
from ossie_studio.doc_index.rules import ERROR, CartoRule, ReferentielRule
from ossie_studio.drafts.validation import Finding
from ossie_studio.referentiels.constraints import validate_model_targets
from ossie_studio.referentiels.errors import Problem, ReferentielError
from ossie_studio.referentiels.model import check_model, check_model_to_write
from ossie_studio.referentiels.model_change import preview
from ossie_studio.referentiels.repo import model_path, read_referentiel, write_referentiel
from ossie_studio.referentiels.values import check_values
from tests.carto_helpers import create_type

# Délai laissé à une validation : large pour une machine chargée, court devant le temps
# d'un motif exponentiel évalué par `re`.
DELAI = 2.0
# Une chaîne où `^(a+)+$` essaie toutes les façons de couper les « a » avant de dire non :
# avec `re`, le temps double à chaque « a » (près de 1 s pour 24, plusieurs secondes pour
# 27). Pas plus long : `re` garde le verrou global de Python pendant toute la recherche, le
# test ne pourrait pas s'arrêter avant elle.
PIEGE = "a" * 27 + "!"
EXPONENTIEL = "^(a+)+$"


def en_temps_borne(calcul: Callable[[], Any]) -> Any:
    """Le résultat de `calcul()` s'il vient en moins de `DELAI` secondes ; sinon le test
    échoue. Le calcul tourne dans un fil : une attente sur le réseau, qui ne finirait
    jamais, est abandonnée (le fil s'arrête avec le processus) ; une recherche de `re`,
    qui garde le verrou global, est mesurée quand elle finit."""
    sortie: list[Any] = []
    erreur: list[BaseException] = []

    def lancer() -> None:
        try:
            sortie.append(calcul())
        except BaseException as exc:
            erreur.append(exc)

    fil = threading.Thread(target=lancer, daemon=True)
    debut = time.monotonic()
    fil.start()
    fil.join(DELAI)
    duree = time.monotonic() - debut
    assert not fil.is_alive(), f"validation toujours en cours après {DELAI} s"
    assert duree < DELAI, f"validation en {duree:.1f} s (au plus {DELAI} s)"
    if erreur:
        raise erreur[0]
    return sortie[0]


@pytest.fixture
def service_interne() -> Iterator[tuple[str, list[str]]]:
    """Un service que le serveur ne doit jamais appeler (comme l'adresse des métadonnées
    d'un hébergeur) : il note chaque requête et répond un schéma qui n'admet qu'une valeur,
    pour qu'un validateur qui l'aurait suivi se trahisse."""
    requetes: list[str] = []

    class Service(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requetes.append(self.path)
            corps = json.dumps({"enum": ["seule-valeur-admise"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(corps)

        def log_message(self, *args: object) -> None:
            pass

    serveur = HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{serveur.server_address[1]}", requetes
    finally:
        serveur.shutdown()
        serveur.server_close()


@pytest.fixture
def fichier_du_serveur(tmp_path: Path) -> str:
    """Un fichier JSON du serveur, hors de tout espace : son contenu ne doit jamais se
    deviner par la validation d'une valeur."""
    secret = tmp_path / "hors-espace" / "reglages.json"
    secret.parent.mkdir()
    secret.write_text(json.dumps({"enum": ["valeur-du-fichier"]}), encoding="utf-8")
    return secret.as_uri()


# --- Les trois familles : la même propriété « champ », enregistrée puis validée -----------


@dataclass(frozen=True)
class Famille:
    nom: str
    # Les codes des problèmes à l'enregistrement du modèle dont la propriété « champ » a
    # ce schéma.
    refus: Callable[[dict[str, Any]], list[str]]
    # Les codes des problèmes d'une valeur de « champ » validée contre ce modèle.
    problemes: Callable[[dict[str, Any], object], list[str]]
    # Le code d'une valeur refusée par le schéma de « champ ».
    valeur_refusee: str


def _referentiel(champ: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": "Collections",
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "champ": champ},
    }


def _referentiel_refus(champ: dict[str, Any]) -> list[str]:
    return [p.code for p in check_model_to_write(_referentiel(champ))]


def _referentiel_problemes(champ: dict[str, Any], valeur: object) -> list[str]:
    return [p.code for p in check_values(_referentiel(champ), [{"code": "POCHE", "champ": valeur}])]


def _type(champ: dict[str, Any]) -> CartoType:
    return CartoType("collection", "Collection", "ApplicationComponent", {"champ": champ})


def _type_refus(champ: dict[str, Any]) -> list[str]:
    ctype = _type(champ)
    return [p.code for p in check_type(ctype, catalog()) + type_keyword_problems(ctype)]


def _type_problemes(champ: dict[str, Any], valeur: object) -> list[str]:
    objet = CartoObject("COL-1", "collection", "Poches", properties={"champ": valeur})
    chemin = "cartographie/objets/collection/col-1.yaml"
    return [p.code for p in check_object(objet, chemin, _type(champ), catalog())]


def _definitions(champ: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": {"champ": champ}}


def _definitions_refus(champ: dict[str, Any]) -> list[str]:
    modele = _definitions(champ)
    return [
        str(args["detail"]) if code == PROPERTY_INVALID else code
        for code, args in shape_problems(modele) + keyword_problems(modele)
    ]


def _definitions_problemes(champ: dict[str, Any], valeur: object) -> list[str]:
    return [p.code for p in value_problems(_definitions(champ), {"champ": valeur})]


FAMILLES = [
    Famille("referentiel", _referentiel_refus, _referentiel_problemes, "value_pattern"),
    Famille("type-cartographie", _type_refus, _type_problemes, "property_invalid"),
    Famille(
        "definitions", _definitions_refus, _definitions_problemes, "definition_property_invalid"
    ),
]


@pytest.fixture(params=FAMILLES, ids=[f.nom for f in FAMILLES])
def famille(request: pytest.FixtureRequest) -> Famille:
    famille: Famille = request.param
    return famille


# --- `$ref` : jamais suivi ---------------------------------------------------------------------


def test_ref_http_vers_un_service_interne_jamais_suivi(
    famille: Famille, service_interne: tuple[str, list[str]]
) -> None:
    """Un `$ref` vers une adresse interne : aucune requête ne part du serveur, la valeur
    n'est jugée par rien de ce qu'aurait répondu le service ; l'enregistrement le refuse."""
    adresse, requetes = service_interne
    champ = {"type": "string", "$ref": f"{adresse}/interne/reglages"}
    assert en_temps_borne(lambda: famille.problemes(champ, "abc")) == []
    assert requetes == []
    assert famille.refus(champ) == ["property_ref_external"]
    assert requetes == []


def test_ref_file_ne_lit_aucun_fichier_du_serveur(
    famille: Famille, fichier_du_serveur: str
) -> None:
    """Un `$ref` vers un fichier du serveur : son contenu ne se devine pas (la valeur qu'il
    admet et une autre ont le même sort) ; l'enregistrement le refuse."""
    champ = {"type": "string", "$ref": fichier_du_serveur}
    assert famille.problemes(champ, "abc") == []
    assert famille.problemes(champ, "valeur-du-fichier") == []
    assert famille.refus(champ) == ["property_ref_external"]


def test_ref_sans_reponse_ne_bloque_pas(famille: Famille) -> None:
    """Une adresse qui accepte la connexion et ne répond jamais : la validation ne l'attend
    pas, puisqu'elle n'y va pas."""
    piege = socket.socket()
    piege.bind(("127.0.0.1", 0))
    piege.listen(5)
    try:
        champ = {"type": "string", "$ref": f"http://127.0.0.1:{piege.getsockname()[1]}/"}
        assert en_temps_borne(lambda: famille.problemes(champ, "abc")) == []
    finally:
        piege.close()


def test_ref_locale_reste_refusee_avec_son_message(famille: Famille) -> None:
    """Une référence locale (`#/$defs/…`) garde son refus d'avant, qui dit de décrire
    l'objet directement ; seule une référence vers l'extérieur a le nouveau message."""
    champ = {"type": "string", "$ref": "#/$defs/Collection"}
    assert famille.refus(champ) == ["property_ref_unsupported"]
    assert famille.refus({"$ref": "https://schemas.example.com/collection.json"}) == [
        "property_ref_external"
    ]


# --- `pattern` : évalué en temps linéaire --------------------------------------------------------


def test_pattern_exponentiel_evalue_en_temps_lineaire(famille: Famille) -> None:
    """`^(a+)+$` reste admis (RE2 l'évalue en temps linéaire) : `aaaa…a!` est refusé en
    quelques millisecondes, même très long, au lieu de bloquer le serveur."""
    champ = {"type": "string", "pattern": EXPONENTIEL}
    assert famille.refus(champ) == []
    assert en_temps_borne(lambda: famille.problemes(champ, PIEGE)) == [famille.valeur_refusee]
    long = "a" * 200_000 + "!"
    assert en_temps_borne(lambda: famille.problemes(champ, long)) == [famille.valeur_refusee]
    assert famille.problemes(champ, "aaaa") == []
    # Une demi-paire de substitution (`"\ud800"` en JSON) ne s'écrit pas en UTF-8, que lit
    # RE2 : la valeur est refusée, sans erreur.
    assert famille.problemes(champ, "aa\ud800") == [famille.valeur_refusee]
    # Le motif cherche dans le texte, comme le veut JSON Schema (`^`/`$` pour tout le texte).
    assert famille.problemes({"type": "string", "pattern": "[0-9]{4}"}, "ISBN 2024") == []


@pytest.mark.parametrize(
    "motif",
    ["^(a)\\1$", "^(?=poche)", 12],
    ids=["reference-arriere", "lookahead", "pas-un-texte"],
)
def test_motif_hors_re2_refuse_et_sans_effet_a_la_validation(
    famille: Famille, motif: object
) -> None:
    """Un motif que RE2 ne sait pas évaluer en temps linéaire (référence arrière,
    lookahead) ou qui n'est pas un texte : refusé à l'enregistrement ; dans un modèle déjà
    écrit, il est ignoré à la validation, sans erreur."""
    champ = {"type": "string", "pattern": motif}
    assert famille.refus(champ) == ["property_pattern_invalid"]
    assert en_temps_borne(lambda: famille.problemes(champ, "broche")) == []


# --- Mots-clés hors de la liste blanche ----------------------------------------------------------


def test_mot_cle_hors_liste_refuse_et_sans_effet(famille: Famille) -> None:
    """`not` n'est écrit par aucun écran : refusé à l'enregistrement, ignoré à la
    validation d'un modèle déjà écrit."""
    champ = {"type": "string", "not": {"enum": ["interdit"]}}
    assert famille.problemes(champ, "interdit") == []
    assert famille.refus(champ) == ["property_keyword_unsupported"]


def test_pattern_properties_exponentiel_neutralise(famille: Famille) -> None:
    """`patternProperties` (que l'éditeur visuel sait écrire) applique ses motifs aux noms
    des champs avec `re` : refusé à l'enregistrement, et sans effet à la validation, même
    avec un nom de champ piège."""
    champ = {
        "type": "object",
        "properties": {"nom": {"type": "string"}},
        "patternProperties": {EXPONENTIEL: {"type": "integer"}},
    }
    en_temps_borne(lambda: famille.problemes(champ, {"nom": "Poches", PIEGE: 1}))
    assert famille.refus(champ) == ["property_keyword_unsupported"]


def test_mots_cles_ecrits_par_les_ecrans_admis(famille: Famille) -> None:
    """La liste blanche : ce qu'écrivent l'éditeur visuel et l'Inspecteur, et les
    extensions `x-…` du produit ; aucun refus, et chacun garde son effet."""
    champ = {
        "type": "object",
        "title": "Détail",
        "description": "Le détail d'une collection.",
        "additionalProperties": False,
        "required": ["code", "taux"],
        "properties": {
            "code": {
                "type": "string",
                "minLength": 2,
                "maxLength": 8,
                "pattern": "^[A-Z]+$",
                "default": "POCHE",
                "x-multiline": False,
            },
            "parution": {"type": "string", "format": "date"},
            "format": {"type": "string", "enum": ["poche", "broche"]},
            "taux": {
                "type": "number",
                "minimum": 0,
                "maximum": 100,
                "exclusiveMinimum": -1,
                "exclusiveMaximum": 101,
                "multipleOf": 0.5,
            },
            "stock": {"type": "integer", "enum": [0, 1, 2]},
            "actif": {"type": "boolean", "default": True},
            "etiquettes": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 3,
                "uniqueItems": True,
            },
        },
    }
    assert famille.refus(champ) == []
    assert famille.problemes(champ, {"code": "POCHE", "taux": 10.5}) == []
    refuses = famille.problemes(champ, {"code": "p", "taux": 10.3, "etiquettes": []})
    # Trop court, hors du motif, pas un multiple de 0,5, liste vide.
    assert len(refuses) == 4, refuses


# Admis pour tout type : des annotations, que la validation ignore, et `const`, une valeur à
# égaler ; aucun ne porte de sous-schéma ni de motif. Un modèle écrit à la main les porte
# souvent.
SANS_DANGER = {
    "examples": ["exemple"],
    "$comment": "Note de la personne qui a écrit le modèle.",
    "deprecated": False,
    "readOnly": False,
    "writeOnly": False,
}


@pytest.mark.parametrize(
    ("champ", "admise", "refusee"),
    [
        ({"type": "string", "const": "POCHE"}, "POCHE", "BROCHE"),
        ({"type": "integer", "const": 3}, 3, 4),
        ({"type": "number", "const": 2.5}, 2.5, 3),
        ({"type": "boolean", "const": True}, True, False),
        ({"type": "array", "items": {"type": "string"}, "const": ["a"]}, ["a"], ["b"]),
        (
            {"type": "object", "properties": {"nom": {"type": "string"}}, "const": {"nom": "a"}},
            {"nom": "a"},
            {"nom": "b"},
        ),
    ],
    ids=["texte", "entier", "nombre", "booleen", "liste", "objet"],
)
def test_annotations_et_const_admis_pour_tout_type(
    famille: Famille, champ: dict[str, Any], admise: object, refusee: object
) -> None:
    """`examples`, `$comment`, `deprecated`, `readOnly`, `writeOnly` et `const` : sans
    danger, admis à l'enregistrement pour tout type ; `const` garde son effet."""
    champ = {**champ, **SANS_DANGER}
    assert famille.refus(champ) == []
    assert famille.problemes(champ, admise) == []
    assert len(famille.problemes(champ, refusee)) == 1


@pytest.mark.parametrize(
    ("champ", "valeur", "mot_cle"),
    [
        ({"type": "integer", "minimum": "5"}, 3, "minimum"),
        ({"type": "number", "multipleOf": 0}, 3, "multipleOf"),
        ({"type": "string", "minLength": "3"}, "ab", "minLength"),
        ({"type": "integer", "enum": "123"}, 3, "enum"),
        ({"type": "array", "items": {"type": "string"}, "maxItems": "3"}, ["a"], "maxItems"),
        ({"type": "string", "examples": "Poches"}, "Poches", "examples"),
    ],
    ids=["borne-en-texte", "multiple-de-zero", "longueur-en-texte", "enum-en-texte",
         "taille-en-texte", "exemples-hors-liste"],
)  # fmt: skip
def test_valeur_mal_formee_d_un_mot_cle_admis(
    famille: Famille, champ: dict[str, Any], valeur: object, mot_cle: str
) -> None:
    """Un mot-clé admis dont la valeur ne suit pas le méta-schéma 2020-12 (`minimum: "5"`,
    `multipleOf: 0`…) faisait planter la validation des valeurs (erreur 500) : refusé à
    l'enregistrement, en nommant le mot-clé ; dans un modèle déjà écrit, ignoré à la
    validation, sans erreur."""
    assert famille.refus(champ) == ["property_keyword_invalid"]
    assert en_temps_borne(lambda: famille.problemes(champ, valeur)) == []


def test_format_mal_forme_refuse_sans_erreur(famille: Famille) -> None:
    """`format: [date]` (une liste) faisait planter le contrôle du modèle comme la
    validation des valeurs : refusé à l'enregistrement, ignoré à la validation."""
    champ = {"type": "string", "format": ["date"]}
    assert famille.refus(champ) == ["property_format_unsupported"]
    assert famille.problemes(champ, "2026-12-17") == []


# --- La racine d'un modèle de référentiel ------------------------------------------------------


def test_racine_du_modele_de_referentiel(service_interne: tuple[str, list[str]]) -> None:
    """La racine d'un modèle de référentiel est elle-même un schéma : un `$ref` ou un
    mot-clé hors liste y est refusé, et sans effet à la validation."""
    adresse, requetes = service_interne
    modele = {
        **_referentiel({"type": "string"}),
        "$ref": f"{adresse}/racine",
        "allOf": [{"$ref": f"{adresse}/allof"}],
        "$defs": {"Collection": {"type": "object"}},
    }
    assert check_values(modele, [{"code": "POCHE"}]) == []
    assert requetes == []
    assert check_model(modele) == []
    assert [(p.path, p.code, p.detail) for p in check_model_to_write(modele)] == [
        ("", "property_ref_external", f"{adresse}/racine"),
        ("", "property_keyword_unsupported", "allOf"),
        ("", "property_keyword_unsupported", "$defs"),
    ]


def test_le_refus_dit_ou_et_quoi() -> None:
    """Le problème désigne la propriété, à toute profondeur, et nomme le mot-clé, la
    référence ou le motif en cause."""
    modele = _referentiel(
        {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "isbn": {"type": "string", "pattern": "^(?=97)"},
                    "rayon": {"type": "string", "not": {"const": "jeunesse"}},
                    "stock": {"type": "integer", "minimum": "5"},
                },
            },
        }
    )
    assert check_model_to_write(modele) == [
        Problem("champ[] \u203a isbn", "property_pattern_invalid", "^(?=97)"),
        Problem("champ[] \u203a rayon", "property_keyword_unsupported", "not"),
        Problem("champ[] \u203a stock", "property_keyword_invalid", "minimum"),
    ]


# --- Un modèle déjà écrit (poussé dans Git, ou d'avant la règle) ---------------------------


def _modele_piege(adresse: str) -> dict[str, Any]:
    """Une propriété qui réunit les trois vecteurs."""
    return {
        "type": "object",
        "$ref": f"{adresse}/piege",
        "properties": {"nom": {"type": "string", "pattern": "^(?=x)"}},
        "patternProperties": {EXPONENTIEL: {"type": "integer"}},
    }


def test_referentiel_deja_ecrit_se_lit_et_se_valide(
    tmp_path: Path, service_interne: tuple[str, list[str]]
) -> None:
    """Le modèle poussé tel quel dans Git : lu et validé sans requête ni blocage ; ses
    valeurs s'écrivent ; l'enregistrement du modèle le refuse."""
    adresse, requetes = service_interne
    write_referentiel(tmp_path, "collections", _referentiel({"type": "string"}), [], create=True)
    piege = _referentiel(_modele_piege(adresse))
    (tmp_path / model_path("collections")).write_text(json.dumps(piege), encoding="utf-8")
    ref = read_referentiel(tmp_path, "collections")
    valeurs = [{"code": "POCHE", "champ": {"nom": "Poches"}}]
    assert en_temps_borne(lambda: check_values(ref.model, valeurs)) == []
    en_temps_borne(lambda: check_values(ref.model, [{"code": "B", "champ": {PIEGE: 1}}]))
    en_temps_borne(
        lambda: write_referentiel(tmp_path, "collections", ref.model, valeurs, create=False)
    )
    with pytest.raises(ReferentielError) as refus:
        validate_model_targets(tmp_path, "collections", ref.model, internal=True)
    assert refus.value.code == "model_invalid"
    assert requetes == []


def test_type_deja_ecrit_se_lit_et_ses_objets_se_valident(
    tmp_path: Path, service_interne: tuple[str, list[str]]
) -> None:
    """Le type poussé tel quel dans Git : la cartographie se lit, ses objets se valident
    sans requête ni blocage ; l'enregistrement d'un objet ne suit rien non plus, celui du
    type est refusé."""
    adresse, requetes = service_interne
    ctype = create_type(tmp_path, _type({"type": "string"}))
    piege = replace(ctype, properties={"champ": _modele_piege(adresse)})
    (tmp_path / type_path("collection")).write_text(dump_type(piege), encoding="utf-8")
    objet = CartoObject("COL-1", "collection", "Poches", properties={"champ": {PIEGE: 1}})
    with contextlib.suppress(CartographieError):
        en_temps_borne(lambda: save_object(tmp_path, objet, create=True))
    lue = en_temps_borne(lambda: read_cartographie(tmp_path))
    with pytest.raises(CartographieError) as refus:
        save_type(tmp_path, lue.types["collection"], create=False)
    assert "property_ref_external" in {p.code for p in refus.value.problems}
    assert requetes == []


def test_modele_des_definitions_deja_ecrit_se_lit(
    tmp_path: Path, service_interne: tuple[str, list[str]]
) -> None:
    """Le modèle des définitions poussé tel quel dans Git : le glossaire se lit et une
    définition se contrôle sans requête ni blocage ; son prochain enregistrement est
    refusé."""
    adresse, requetes = service_interne
    modele = _definitions(_modele_piege(adresse))
    cible = tmp_path / MODEL_PATH
    cible.parent.mkdir(parents=True)
    cible.write_text(json.dumps(modele), encoding="utf-8")
    poche = Definition(
        "livre-de-poche",
        "Livre de poche",
        "Ouvrage au format réduit.\n",
        properties={"champ": {"nom": "Poches"}},
    )
    en_temps_borne(lambda: save_definition(tmp_path, poche, create=True))
    piege = replace(poche, key="livre-piege", properties={"champ": {PIEGE: 1}})
    with contextlib.suppress(DefinitionError):
        en_temps_borne(lambda: save_definition(tmp_path, piege, create=True))
    assert en_temps_borne(lambda: read_definitions(tmp_path)).definitions
    with pytest.raises(ModelError) as refus:
        save_model(tmp_path, modele)
    # Le premier problème, dans l'ordre du modèle : la référence du champ, avant ses
    # propriétés.
    assert (refus.value.code, refus.value.args_dict) == (
        PROPERTY_INVALID,
        {"property": "champ", "detail": "property_ref_external"},
    )
    assert requetes == []


# --- Un modèle d'avant la règle : il ne bloque que sa propre réécriture ------------------------


def _champ_d_avant() -> dict[str, Any]:
    """Une propriété écrite avant la faille H5 (ou à la main, dans Git) : des mots-clés que
    la règle refuse désormais, aucun dangereux à la validation, qui les ignore."""
    return {
        "type": "object",
        "properties": {
            "nom": {"type": "string", "pattern": "^(?=P)", "not": {"enum": ["interdit"]}},
            "stock": {"type": "integer", "minimum": "5"},
        },
        "patternProperties": {"^x-": {"type": "string"}},
        "examples": [{"nom": "Poches", "stock": 3}],
    }


# Ce que la réécriture du modèle refuse dans `_champ_d_avant`, et que la publication signale
# sans bloquer.
REFUS_D_AVANT = {
    ("champ", "property_keyword_unsupported", "patternProperties"),
    ("champ \u203a nom", "property_pattern_invalid", "^(?=P)"),
    ("champ \u203a nom", "property_keyword_unsupported", "not"),
    ("champ \u203a stock", "property_keyword_invalid", "minimum"),
}
VALEUR_D_AVANT = {"nom": "Poches", "stock": 3}


def _sans_erreur(constats: list[Finding], chemin: str) -> set[str]:
    """Les codes des constats sur `chemin`, après avoir vérifié qu'aucun n'est une
    erreur (une erreur bloque la publication du brouillon)."""
    sur_le_fichier = [c for c in constats if c.path == chemin]
    assert [c for c in sur_le_fichier if c.level == ERROR] == []
    return {c.message_code for c in sur_le_fichier}


def test_referentiel_d_avant_ses_valeurs_s_ecrivent_et_il_se_publie(tmp_path: Path) -> None:
    """Un modèle de référentiel enregistré avant la règle (`$defs` à la racine, `not`,
    `patternProperties`, motif hors RE2, borne en texte) : ses valeurs s'écrivent, la
    publication le signale sans la bloquer ; l'aperçu et l'enregistrement du modèle le
    refusent, en nommant chaque mot-clé."""
    write_referentiel(tmp_path, "collections", _referentiel({"type": "string"}), [], create=True)
    avant = {**_referentiel(_champ_d_avant()), "$defs": {"Collection": {"type": "object"}}}
    (tmp_path / model_path("collections")).write_text(json.dumps(avant), encoding="utf-8")
    ref = read_referentiel(tmp_path, "collections")
    valeurs = [{"code": "POCHE", "champ": VALEUR_D_AVANT}]
    write_referentiel(tmp_path, "collections", ref.model, valeurs, create=False)
    assert read_referentiel(tmp_path, "collections").values == valeurs
    codes = _sans_erreur(ReferentielRule().check(tmp_path), model_path("collections"))
    assert codes == {code for _chemin, code, _detail in REFUS_D_AVANT}
    with pytest.raises(ReferentielError) as refus:
        validate_model_targets(tmp_path, "collections", ref.model, internal=True)
    attendu = {*REFUS_D_AVANT, ("", "property_keyword_unsupported", "$defs")}
    assert {(p.path, p.code, p.detail) for p in refus.value.problems} == attendu
    apercu = preview(ref.model, valeurs, ref.model)
    assert {(p.path, p.code, p.detail) for p in apercu.model_problems} == attendu


def test_type_d_avant_ses_objets_s_ecrivent_et_il_se_publie(tmp_path: Path) -> None:
    """Le même cas pour un type de la cartographie : ses objets s'écrivent, la publication
    le signale sans la bloquer ; l'enregistrement du type le refuse."""
    ctype = create_type(tmp_path, _type({"type": "string"}))
    avant = replace(ctype, properties={"champ": _champ_d_avant()})
    (tmp_path / type_path("collection")).write_text(dump_type(avant), encoding="utf-8")
    objet = CartoObject("COL-1", "collection", "Poches", properties={"champ": VALEUR_D_AVANT})
    save_object(tmp_path, objet, create=True)
    codes = _sans_erreur(CartoRule().check(tmp_path), type_path("collection"))
    assert codes == {code for _chemin, code, _detail in REFUS_D_AVANT}
    with pytest.raises(CartographieError) as refus:
        save_type(tmp_path, read_cartographie(tmp_path).types["collection"], create=False)
    assert {(p.field, p.code, p.detail) for p in refus.value.problems} == REFUS_D_AVANT


def test_modele_des_definitions_d_avant_ses_definitions_s_ecrivent_et_il_se_publie(
    tmp_path: Path,
) -> None:
    """Le même cas pour le modèle des définitions : une définition s'écrit, la publication
    le signale sans la bloquer ; l'enregistrement du modèle le refuse."""
    modele = _definitions(_champ_d_avant())
    cible = tmp_path / MODEL_PATH
    cible.parent.mkdir(parents=True)
    cible.write_text(json.dumps(modele), encoding="utf-8")
    poche = Definition(
        "livre-de-poche",
        "Livre de poche",
        "Ouvrage au format réduit.\n",
        properties={"champ": VALEUR_D_AVANT},
    )
    save_definition(tmp_path, poche, create=True)
    codes = _sans_erreur(DefinitionRule().check(tmp_path), MODEL_PATH)
    assert codes == {PROPERTY_INVALID}
    with pytest.raises(ModelError) as refus:
        save_model(tmp_path, modele)
    assert refus.value.code == PROPERTY_INVALID


def test_ajout_d_une_propriete_par_un_import_reecrit_le_modele(tmp_path: Path) -> None:
    """« Ajouter au modèle » depuis un import réécrit le modèle du référentiel : refusé
    comme son enregistrement, comme pour un type de la cartographie (`save_type`)."""
    write_referentiel(tmp_path, "collections", _referentiel({"type": "string"}), [], create=True)
    avant = _referentiel(_champ_d_avant())
    (tmp_path / model_path("collections")).write_text(json.dumps(avant), encoding="utf-8")
    with pytest.raises(ReferentielError) as refus:
        ajouter_au_modele(tmp_path, "collections", "rayon", "string")
    assert {(p.path, p.code, p.detail) for p in refus.value.problems} == REFUS_D_AVANT
    assert "rayon" not in read_referentiel(tmp_path, "collections").model["properties"]
