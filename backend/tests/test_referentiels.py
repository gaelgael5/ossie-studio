"""Format d'un référentiel dans l'espace Git (epic « Référentiels », enabler
e9a87d3c) : modèle YAML avec clé composée et objets imbriqués, valeurs validées
à toute profondeur, sortie déterministe, imports en trois fichiers, écriture
dans le brouillon de la personne, jamais sur la branche racine."""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api.branches import space_credentials
from ossie_studio.drafts.validation import run_rules
from ossie_studio.imports.declaration import ImportDeclaration
from ossie_studio.referentiels.errors import Problem, ReferentielError
from ossie_studio.referentiels.indexed import file_facts as referentiel_file_facts
from ossie_studio.referentiels.model import (
    SEPARATOR,
    check_model,
    check_model_to_write,
    dump_model,
    load_model,
)
from ossie_studio.referentiels.repo import (
    MODEL_FILE,
    delete_referentiel,
    is_internal,
    list_referentiels,
    model_path,
    read_imports,
    read_referentiel,
    values_path,
    write_import,
    write_referentiel,
)
from ossie_studio.referentiels.service import ReferentielTarget
from tests.link_repo import linked_tree
from tests.space_fixture import ApiSpace, admin_workdir, forge_read, make_api_space

S = SEPARATOR

MODEL: dict[str, Any] = {
    "title": "Remises dégressives",
    "description": "Remise par pays et canal de vente,\nselon le montant de la commande.",
    "type": "object",
    "x-key": ["pays", "canal"],
    "required": ["pays", "canal", "libelle"],
    "properties": {
        "pays": {"type": "string", "description": "Code ISO du pays"},
        "canal": {"type": "string", "enum": ["web", "magasin"]},
        "libelle": {"type": "string"},
        "actif": {"type": "boolean"},
        "ouverture": {"type": "string", "format": "date"},
        "paliers": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["montant_min", "reduction_pct"],
                "properties": {
                    "montant_min": {"type": "number"},
                    "reduction_pct": {"type": "integer"},
                },
            },
        },
        "contact": {"type": "object", "properties": {"email": {"type": "string"}}},
    },
}

FR_WEB: dict[str, Any] = {
    "pays": "FR",
    "canal": "web",
    "libelle": "Retrait en magasin",
    "actif": True,
    "ouverture": "2026-01-15",
    "paliers": [
        {"montant_min": 1, "reduction_pct": 2},
        {"montant_min": 5, "reduction_pct": 3},
        {"montant_min": 30, "reduction_pct": 5},
    ],
}
BE_MAGASIN: dict[str, Any] = {
    "pays": "BE",
    "canal": "magasin",
    "libelle": "Vente en magasin",
    "contact": {"email": "be@example.org"},
}


def _codes(exc: ReferentielError) -> set[tuple[str, str]]:
    return {(p.path, p.code) for p in exc.problems}


# --- Formes YAML hors JSON (ticket docflow f19d34e8) -------------------------------------

NON_JSON_YAML = {
    "binary": "title: X\ntype: object\nx-logo: !!binary aGVsbG8=\n",
    "set": "title: X\ntype: object\nx-tags: !!set {a: null, b: null}\n",
    "timestamp": "title: X\ntype: object\nx-date: !!timestamp 2026-12-09\n",
    "alias_recursif": "title: X\ntype: object\nx-boucle: &a\n  soi: *a\n",
}


@pytest.mark.parametrize("text", NON_JSON_YAML.values(), ids=NON_JSON_YAML.keys())
def test_modele_aux_formes_yaml_hors_json_illisible(text: str) -> None:
    """Ticket f19d34e8 : `!!binary`, `!!set` ou un alias récursif donnaient des faits que
    l'enregistrement en base refusait (`json.dumps`), sans nommer le fichier. Le modèle
    est illisible, comme un YAML invalide ; ses faits se rangent."""
    facts = referentiel_file_facts(f"referentiels/degressifs/{MODEL_FILE}", text.encode())
    assert facts == {"referentiel_model": {"ok": False}}
    json.dumps(facts)
    with pytest.raises(ReferentielError) as exc:
        load_model(text)
    assert exc.value.code == "model_unreadable"


def test_modele_aux_ancres_ordinaires_lu_comme_avant() -> None:
    text = "title: X\ntype: object\nx-a: &d {type: string}\nx-b: *d\nx-c: [*d, *d]\n"
    facts = referentiel_file_facts(f"referentiels/degressifs/{MODEL_FILE}", text.encode())
    assert facts is not None and facts["referentiel_model"]["ok"] is True
    assert facts["referentiel_model"]["model"]["x-c"] == [{"type": "string"}] * 2
    json.dumps(facts)


# --- Critère 1 : clé de deux propriétés et tableau d'objets : écrit, relu, identique ----------


def test_ecrit_relu_identique(tmp_path: Path) -> None:
    written = write_referentiel(tmp_path, "degressifs", MODEL, [FR_WEB, BE_MAGASIN], create=True)
    assert list_referentiels(tmp_path) == ["degressifs"]
    read = read_referentiel(tmp_path, "degressifs")
    assert read == written
    assert read.model == MODEL
    # Triées par clé (pays, canal) : BE+magasin avant FR+web ; tableaux dans leur ordre.
    assert read.values == [BE_MAGASIN, FR_WEB]
    assert [p["montant_min"] for p in read.values[1]["paliers"]] == [1, 5, 30]
    # Le modèle est du YAML, propriétés dans l'ordre de déclaration.
    text = (tmp_path / model_path("degressifs")).read_text(encoding="utf-8")
    assert text.startswith("title: Remises dégressives\n")
    assert text.index("pays:") < text.index("canal:") < text.index("paliers:")
    assert "x-key:\n- pays\n- canal\n" in text


# --- Critère 2 : clé composée en double ---------------------------------------------------------


def test_cle_composee_en_double_refusee(tmp_path: Path) -> None:
    twin = {**FR_WEB, "libelle": "Autre libellé"}
    with pytest.raises(ReferentielError) as caught:
        write_referentiel(tmp_path, "degressifs", MODEL, [FR_WEB, BE_MAGASIN, twin], create=True)
    assert caught.value.code == "values_invalid"
    # Désigne la troisième valeur (rang 2), la valeur entière (pas de champ).
    assert Problem("FR+web", "key_duplicate", "FR+web", 2, "") in caught.value.problems
    assert "FR+web" in str(caught.value)
    assert not (tmp_path / values_path("degressifs")).exists()


# --- Critère 3 : erreur dans un élément de tableau, avec son chemin complet ----------------------


def test_erreur_dans_un_element_de_tableau_avec_son_chemin(tmp_path: Path) -> None:
    broken = copy.deepcopy(FR_WEB)
    del broken["paliers"][2]["reduction_pct"]
    broken["paliers"][1]["montant_min"] = "cinq"
    with pytest.raises(ReferentielError) as caught:
        write_referentiel(tmp_path, "degressifs", MODEL, [broken], create=True)
    assert _codes(caught.value) == {
        (f"FR+web{S}paliers[2]{S}reduction_pct", "value_required"),
        (f"FR+web{S}paliers[1]{S}montant_min", "value_type"),
    }
    assert f"FR+web{S}paliers[2]{S}reduction_pct : value_required" in str(caught.value)


def test_autres_ecarts_des_valeurs(tmp_path: Path) -> None:
    odd = {
        **BE_MAGASIN,
        "canal": "fax",
        "ouverture": "15/01/2026",
        "couleur": "bleu",
        "contact": {"email": "x@example.org", "tel": "0102"},
    }
    no_key = {"libelle": "Sans clé"}
    with pytest.raises(ReferentielError) as caught:
        write_referentiel(tmp_path, "degressifs", MODEL, [odd, no_key], create=True)
    codes = _codes(caught.value)
    # Clé illisible (« fax » n'est pas permis mais la clé reste lisible).
    assert (f"BE+fax{S}canal", "value_enum") in codes
    assert (f"BE+fax{S}ouverture", "value_format") in codes
    assert (f"BE+fax{S}couleur", "value_unknown_property") in codes
    assert (f"BE+fax{S}contact{S}tel", "value_unknown_property") in codes
    # Valeur sans clé : désignée par son rang.
    assert (f"#2{S}pays", "value_required") in codes
    assert (f"#2{S}canal", "value_required") in codes


# --- Critère 4 : clé sur une propriété inexistante, facultative, objet ou tableau -----------------


@pytest.mark.parametrize(
    ("key", "code"),
    [
        (["pays", "fantome"], "key_property_unknown"),
        (["pays", "actif"], "key_property_optional"),
        (["contact"], "key_property_not_simple"),
        (["paliers"], "key_property_not_simple"),
        ([], "key_invalid"),
        (["pays", "pays"], "key_invalid"),
    ],
)
def test_cle_invalide_modele_refuse(tmp_path: Path, key: list[str], code: str) -> None:
    model = {**MODEL, "x-key": key}
    with pytest.raises(ReferentielError) as caught:
        write_referentiel(tmp_path, "degressifs", model, [], create=True)
    assert caught.value.code == "model_invalid"
    assert code in {p.code for p in caught.value.problems}
    assert not (tmp_path / model_path("degressifs")).exists()


def test_types_et_structure_du_modele() -> None:
    model = copy.deepcopy(MODEL)
    model["properties"]["poids"] = {"type": "null"}
    model["properties"]["horaire"] = {"type": "string", "format": "time"}
    model["properties"]["paliers"]["items"]["properties"]["unite"] = {
        "type": "string",
        "enum": [],
    }
    model["properties"]["sites"] = {"type": "array"}
    model["required"] = [*model["required"], "absente"]
    assert set((p.path, p.code) for p in check_model(model)) == {
        ("poids", "property_type_unsupported"),
        ("horaire", "property_format_unsupported"),
        (f"paliers[]{S}unite", "property_enum_invalid"),
        ("sites", "property_items_missing"),
        ("absente", "required_unknown"),
    }
    assert check_model({"type": "array"}) == [Problem("", "model_not_object")]
    assert check_model(MODEL) == []


def test_reference_vers_une_definition_dit_quoi() -> None:
    """Ticket c7407566 : une liste d'éléments `$ref` (écrite par l'éditeur visuel) a son
    propre code, avec la référence en détail, pour que le message dise quoi corriger."""
    model = copy.deepcopy(MODEL)
    model["$defs"] = {"Contrat": {"type": "object", "properties": {"n": {"type": "string"}}}}
    model["properties"]["contrats"] = {"type": "array", "items": {"$ref": "#/$defs/Contrat"}}
    model["properties"]["vide"] = {}
    assert check_model(model) == [
        Problem("contrats[]", "property_ref_unsupported", "#/$defs/Contrat"),
        Problem("vide", "property_type_unsupported", ""),
    ]
    # Les définitions elles-mêmes (`$defs`) sont hors de la liste blanche de la racine
    # (faille H5) : refusées à l'enregistrement du modèle, à part.
    assert check_model_to_write(model)[2:] == [Problem("", "property_keyword_unsupported", "$defs")]


# --- Critère 5 : mêmes octets ---------------------------------------------------------------------


def test_deux_ecritures_memes_octets(tmp_path: Path) -> None:
    write_referentiel(tmp_path, "degressifs", MODEL, [FR_WEB, BE_MAGASIN], create=True)
    first = (
        (tmp_path / model_path("degressifs")).read_bytes(),
        (tmp_path / values_path("degressifs")).read_bytes(),
    )
    # Même contenu, autre ordre des valeurs et des clés dans chaque objet.
    shuffled = [dict(reversed(list(v.items()))) for v in (BE_MAGASIN, FR_WEB)]
    write_referentiel(tmp_path, "degressifs", copy.deepcopy(MODEL), shuffled, create=False)
    second = (
        (tmp_path / model_path("degressifs")).read_bytes(),
        (tmp_path / values_path("degressifs")).read_bytes(),
    )
    assert first == second
    assert first[0] == dump_model(MODEL).encode()
    # Clés JSON triées dans chaque objet.
    values = json.loads(first[1])
    assert list(values[0]) == sorted(values[0])


def test_creer_un_nom_pris_ou_modifier_un_absent(tmp_path: Path) -> None:
    write_referentiel(tmp_path, "degressifs", MODEL, [], create=True)
    with pytest.raises(ReferentielError) as taken:
        write_referentiel(tmp_path, "degressifs", MODEL, [], create=True)
    assert taken.value.code == "referentiel_name_taken"
    with pytest.raises(ReferentielError) as missing:
        write_referentiel(tmp_path, "absent", MODEL, [], create=False)
    assert missing.value.code == "referentiel_not_found"
    with pytest.raises(ReferentielError) as bad_name:
        write_referentiel(tmp_path, "Dégressifs/../x", MODEL, [], create=True)
    assert bad_name.value.code == "referentiel_name_invalid"


# --- Critère 6 : un import, ses trois fichiers ; slug déjà pris ----------------------------------


def test_import_trois_fichiers_slug_pris(tmp_path: Path) -> None:
    write_referentiel(tmp_path, "degressifs", MODEL, [], create=True)
    decl = ImportDeclaration("fournisseur", "Fichier du fournisseur", "csv", ";", "latin-1")
    template = '{"pays": .Pays, "canal": .Canal}\n'
    example = "Pays;Canal\nFR;web\n".encode("latin-1")
    write_import(tmp_path, "degressifs", decl, template, example, create=True)

    folder = tmp_path / "referentiels" / "degressifs" / "imports"
    assert sorted(p.name for p in folder.iterdir()) == [
        "fournisseur.exemple.csv",
        "fournisseur.jslt",
        "fournisseur.yaml",
    ]
    [read] = read_imports(tmp_path, "degressifs")
    assert (read.declaration, read.template, read.example) == (decl, template, example)
    assert read_referentiel(tmp_path, "degressifs").imports == [read]

    with pytest.raises(ReferentielError) as taken:
        write_import(tmp_path, "degressifs", decl, template, example, create=True)
    assert taken.value.code == "import_slug_taken"

    # Passé en JSON : l'ancien exemple CSV disparaît.
    as_json = ImportDeclaration("fournisseur", "Fichier du fournisseur", "json")
    write_import(tmp_path, "degressifs", as_json, template, b"[]", create=False)
    assert sorted(p.name for p in folder.iterdir()) == [
        "fournisseur.exemple.json",
        "fournisseur.jslt",
        "fournisseur.yaml",
    ]
    assert read_imports(tmp_path, "degressifs")[0].declaration == as_json


def test_import_invalide(tmp_path: Path) -> None:
    write_referentiel(tmp_path, "degressifs", MODEL, [], create=True)
    bad = ImportDeclaration("x", " ", "csv", ";;", "klingon")
    with pytest.raises(ReferentielError) as caught:
        write_import(tmp_path, "degressifs", bad, "", b"", create=True)
    assert {p.code for p in caught.value.problems} == {
        "import_label_required",
        "import_separator_invalid",
        "import_encoding_unknown",
    }
    with pytest.raises(ReferentielError) as orphan:
        write_import(tmp_path, "absent", bad, "", b"", create=True)
    assert orphan.value.code == "referentiel_not_found"


# --- Le validateur des conventions ne s'applique pas à referentiels/ ---


def test_les_regles_de_validation_ignorent_les_referentiels(tmp_path: Path) -> None:
    write_referentiel(tmp_path, "degressifs", MODEL, [FR_WEB], create=True)
    write_import(
        tmp_path,
        "degressifs",
        ImportDeclaration("t", "T", "json"),
        "{}",
        b"not json at all",
        create=True,
    )
    assert run_rules(tmp_path) == []


# --- Critère 7 et écriture : brouillon de la personne, jamais la branche racine ---


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
async def target(app: FastAPI, space: ApiSpace) -> ReferentielTarget:
    async with app.state.pool.acquire() as conn:
        git_space, username, token = await space_credentials(
            conn, app.state.crypto, uuid.UUID(space.space_id)
        )
    workdir = await admin_workdir(app, space)
    return ReferentielTarget(workdir, git_space, "work/principale", username, token, "admin@x.org")


async def test_ecriture_dans_le_brouillon_jamais_publiee(
    space: ApiSpace, target: ReferentielTarget
) -> None:
    written, revision = await target.write(
        "degressifs",
        lambda root: write_referentiel(root, "degressifs", MODEL, [FR_WEB], create=True),
    )
    assert revision is not None and revision.startswith("draft:")
    assert written.values == [FR_WEB]
    assert await target.read(lambda root: read_referentiel(root, "degressifs")) == written
    # Rien n'est publié : la branche sur la forge n'a pas le référentiel.
    assert forge_read(space, model_path("degressifs")) is None
    # Un refus de validation n'écrit rien.
    with pytest.raises(ReferentielError):
        await target.write(
            "degressifs",
            lambda root: write_referentiel(
                root, "degressifs", MODEL, [{"pays": "FR"}], create=False
            ),
        )
    assert await target.read(lambda root: read_referentiel(root, "degressifs").values) == [FR_WEB]


async def test_branche_racine_ecrit_dans_le_brouillon(target: ReferentielTarget) -> None:
    # Bug e7deb2b9 : la racine n'est plus refusée, l'écriture va dans le brouillon.
    on_root = ReferentielTarget(
        target.workdir, target.space, "main", target.username, target.token, target.author
    )
    await on_root.write(
        "degressifs",
        lambda root: write_referentiel(root, "degressifs", MODEL, [], create=True),
    )
    assert await on_root.read(lambda root: read_referentiel(root, "degressifs").values) == []


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------


def _degressifs_files(tmp_path: Path) -> dict[str, str]:
    """Le modèle et les valeurs d'un référentiel, tels que l'application les écrit."""
    staging = tmp_path / "gabarit"
    write_referentiel(staging, "degressifs", MODEL, [FR_WEB], create=True)
    return {
        rel: (staging / rel).read_text(encoding="utf-8")
        for rel in (model_path("degressifs"), values_path("degressifs"))
    }


def test_referentiel_derriere_un_lien_jamais_lu_ni_ecrit(tmp_path: Path) -> None:
    files = _degressifs_files(tmp_path)
    outside = {
        "modele.schema.yaml": files[model_path("degressifs")],
        "valeurs.json": files[values_path("degressifs")],
    }
    tree = linked_tree(
        tmp_path,
        {**files, model_path("valeurs-liees"): files[model_path("degressifs")]},
        {
            model_path("modele-lie"): "{outside}/modele.schema.yaml",
            "referentiels/dossier-lie": "{outside}",
            model_path("casse"): "nulle-part.yaml",
            values_path("valeurs-liees"): "{outside}/valeurs.json",
        },
        outside_files=outside,
    )
    root = tree.root
    assert (root / model_path("dossier-lie")).is_file()  # sans garde : lu
    assert list_referentiels(root) == ["degressifs", "valeurs-liees"]
    for name in ("modele-lie", "dossier-lie", "casse"):
        assert is_internal(root, name) is False
        with pytest.raises(ReferentielError) as exc:
            read_referentiel(root, name)
        assert exc.value.code == "referentiel_not_found"
        with pytest.raises(ReferentielError) as exc:
            write_referentiel(root, name, MODEL, [FR_WEB], create=True)
        assert exc.value.code == "draft_path_invalid"
        with pytest.raises(ReferentielError) as exc:
            delete_referentiel(root, name)
        assert exc.value.code == "referentiel_not_found"
    # Des valeurs liées ne sont pas lues (le référentiel se lit sans valeur), ni écrites.
    assert read_referentiel(root, "valeurs-liees").values == []
    with pytest.raises(ReferentielError) as exc:
        write_referentiel(root, "valeurs-liees", MODEL, [FR_WEB], create=False)
    assert exc.value.code == "draft_path_invalid"
    assert read_referentiel(root, "degressifs").values == [FR_WEB]
    assert tree.intact()


def test_dossier_referentiels_derriere_un_lien_vide_et_jamais_ecrit(tmp_path: Path) -> None:
    files = _degressifs_files(tmp_path)
    tree = linked_tree(tmp_path, {"README.txt": "x\n"}, {"referentiels": "{outside}"})
    (tree.outside / "degressifs").mkdir()
    (tree.outside / "degressifs" / "modele.schema.yaml").write_text(files[model_path("degressifs")])
    root = tree.root
    assert (root / model_path("degressifs")).is_file()  # sans garde : lu
    assert list_referentiels(root) == []
    with pytest.raises(ReferentielError) as exc:
        read_referentiel(root, "degressifs")
    assert exc.value.code == "referentiel_not_found"
    with pytest.raises(ReferentielError) as exc:
        write_referentiel(root, "neuf", MODEL, [], create=True)
    assert exc.value.code == "draft_path_invalid"
    assert not (tree.outside / "neuf").exists()
