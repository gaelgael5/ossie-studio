"""Identifiants de dédoublonnage d'un import de la cartographie (ticket 468a71e0).

Gael : « quand ca match avec un item de dédoublonage, on identifie que c est le meme
item. il ne peut pas y avoir d'item en double. » Décisions : réglage par import,
comparaison exacte, clé calculée différente de celle de l'objet trouvé = erreur.
Les numéros de critère sont ceux du ticket."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space

FLUX_TEMPLATE = (
    '{"cle": $.cle, "nom": $.nom, "source": $.source, "cible": $.cible,'
    ' "proprietes": {"code": $.code}}'
)
SOURCE_CIBLE = {"name": "source-cible", "fields": ["source", "cible"]}
MODEL = """\
id: MOD-PAIEMENTS
nom: Paiements
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/paiements.graphique.yaml
documents:
- cartographie/objets/application/sage.yaml
- cartographie/objets/application/crm.yaml
- cartographie/objets/flux/cr2-3751.yaml
elements: [SAGE, CRM]
relationships: [CR2-3751]
vues:
- id: VUE-1
  nom: Vue
  noeuds:
  - {id: N1, element: SAGE}
  - {id: N2, element: CRM}
  connexions:
  - {id: C1, relationship: CR2-3751, de: N1, vers: N2}
"""
GRAPHIC = """\
vues:
  VUE-1:
    noeuds:
      N1: {x: 40, y: 60, l: 200, h: 80}
      N2: {relatif: N1, dx: 300, dy: 0}
"""


def _flux(key: str, source: str, target: str, name: str, code: str | None = None) -> str:
    text = f"cle: {key}\ntype: flux\nnom: {name}\nsource: application/{source}\n"
    text += f"cible: application/{target}\n"
    return text + (f"proprietes:\n  code: {code}\n" if code else "")


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {
        "cartographie/types/application.schema.yaml": (
            "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        ),
        "cartographie/types/flux.schema.yaml": (
            "title: Flux\nx-archimate: Flow\ntype: object\nproperties:\n  code:\n    type: string\n"
        ),
        "cartographie/objets/flux/cr2-3751.yaml": _flux(
            "CR2-3751", "SAGE", "CRM", "Paiements", "PARCEL21"
        ),
        # Deux flux existants déjà en double (critère 5).
        "cartographie/objets/flux/cr2-5000.yaml": _flux("CR2-5000", "PAIE", "PARCEL21", "A"),
        "cartographie/objets/flux/cr2-5001.yaml": _flux("CR2-5001", "PAIE", "PARCEL21", "B"),
        # Un flux sans code (critère 8).
        "cartographie/objets/flux/cr2-4000.yaml": _flux("CR2-4000", "CRM", "PAIE", "Batch"),
        "cartographie/regles/standard.rules.yaml": "lang: fr\n",
        "cartographie/modeles/paiements.modele.yaml": MODEL,
        "cartographie/modeles/paiements.graphique.yaml": GRAPHIC,
    }
    for key in ("SAGE", "CRM", "PARCEL21", "PAIE"):
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {key}\n"
        )
    forge_edit(space, files)
    created = await space.client.post(
        _url(space), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        _url(space, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    saved = await space.client.put(
        _url(space, "/fichier/template"), json={"template": FLUX_TEMPLATE}
    )
    assert saved.json()["template_problems"] == []
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/types/flux/imports{rest}"


def _csv(*rows: str) -> bytes:
    return ("cle;nom;source;cible;code\n" + "\n".join(rows) + "\n").encode()


async def _set(space: ApiSpace, *identifiers: dict[str, Any]) -> Any:
    return await space.client.put(
        _url(space, "/fichier/dedoublonnage"), json={"identifiers": list(identifiers)}
    )


async def _example(space: ApiSpace, content: bytes) -> None:
    answer = await space.client.put(
        _url(space, "/fichier/exemple"), files={"file": ("f.csv", content, "text/csv")}
    )
    assert answer.status_code == 200, answer.text


async def _trial(space: ApiSpace, content: bytes, **extra: Any) -> dict[str, Any]:
    await _example(space, content)
    answer = await space.client.post(
        _url(space, "/fichier/essai"), json={"template": FLUX_TEMPLATE, **extra}
    )
    assert answer.status_code == 200, answer.text
    report: dict[str, Any] = answer.json()
    return report


async def _declaration(app: FastAPI, space: ApiSpace) -> str:
    workdir = await admin_workdir(app, space)
    text: str = await workdir.read_branch(
        uuid.UUID(space.space_id),
        "work/principale",
        space.url,
        "x",
        None,
        lambda root: (root / "cartographie/imports/flux/fichier.yaml").read_text(),
    )
    return text


# --- Critère 1 : le réglage, enregistré avec l'import -----------------------------------------


async def test_identifiant_enregistre_avec_l_import(app: FastAPI, space: ApiSpace) -> None:
    empty = (await space.client.get(_url(space, "/fichier/dedoublonnage"))).json()
    assert empty["identifiers"] == []
    # nom, source, cible et les propriétés du type ; ni la clé ni la documentation.
    assert empty["fields"] == ["nom", "source", "cible", "code"]
    saved = await _set(space, SOURCE_CIBLE)
    assert saved.status_code == 200, saved.text
    again = (await space.client.get(_url(space, "/fichier/dedoublonnage"))).json()
    assert again["identifiers"] == [SOURCE_CIBLE]
    assert "dedup:\n- name: source-cible\n  fields:\n  - source\n  - cible\n" in await _declaration(
        app, space
    )
    # Un autre réglage de l'import ne l'efface pas.
    await space.client.put(_url(space, "/fichier/suppression"), json={"deletion": "all"})
    kept = (await space.client.get(_url(space, "/fichier/dedoublonnage"))).json()
    assert kept["identifiers"] == [SOURCE_CIBLE]


async def test_reglage_refuse_s_il_est_incomplet(space: ApiSpace) -> None:
    cases = [
        ({"name": " ", "fields": ["nom"]}, "import_dedup_name_required"),
        ({"name": "vide", "fields": []}, "import_dedup_fields_required"),
        ({"name": "doc", "fields": ["documentation"]}, "import_dedup_field_unknown"),
        ({"name": "cle", "fields": ["cle"]}, "import_dedup_field_unknown"),
    ]
    for identifier, code in cases:
        refused = await _set(space, identifier)
        assert (refused.status_code, refused.json()["error"]) == (422, code), identifier
    twice = await _set(space, SOURCE_CIBLE, {"name": "source-cible", "fields": ["nom"]})
    assert twice.json()["error"] == "import_dedup_name_duplicate"
    assert twice.json()["error_args"]["identifier"] == "source-cible"
    after = (await space.client.get(_url(space, "/fichier/dedoublonnage"))).json()
    assert after["identifiers"] == []  # rien n'a été écrit


def test_les_referentiels_n_ont_pas_de_dedoublonnage() -> None:
    """Hors du ticket : la cible des référentiels n'a ni réglage ni règle."""
    from ossie_studio.api.referentiel_imports import ADAPTER

    assert ADAPTER.dedup_fields is None


# --- Critères 2, 3 : clé calculée différente, ou même objet ------------------------------------


async def test_cle_differente_d_un_flux_trouve_par_identifiant(space: ApiSpace) -> None:
    """Critère 2 (décision 3) : la ligne n'est pas importée ; l'erreur nomme CR2-3751 et
    l'identifiant, et liste l'objet pour le bouton « Supprimer »."""
    await _set(space, SOURCE_CIBLE)
    report = await _trial(space, _csv("CR2-9999;Nouveau;SAGE;CRM;"))
    assert (report["new"], report["errors"]) == (0, 1)
    [error] = report["error_details"]
    assert (error["code"], error["field"], error["key"]) == (
        "import_dedup_key_differs",
        "source-cible",
        "CR2-9999",
    )
    assert "CR2-3751" in error["message"] and "« source-cible »" in error["message"]
    [found] = error["objects"]
    assert found == {
        "key": "CR2-3751",
        "ref": "flux/CR2-3751",
        "type": "flux",
        "type_title": "Flux",
        "name": "Paiements",
        "by": ["source-cible"],
        "by_key": False,
    }
    [group] = report["error_groups"]
    assert (group["code"], group["field"], group["lines"]) == (
        "import_dedup_key_differs",
        "source-cible",
        1,
    )


async def test_l_objet_designe_n_est_pas_supprime_par_le_meme_import(space: ApiSpace) -> None:
    """Une ligne en erreur garde ce qu'elle visait (ticket e55c6b19) : avec « tous les
    absents », CR2-3751, absent du fichier mais désigné par la ligne, reste."""
    await _set(space, SOURCE_CIBLE)
    await space.client.put(_url(space, "/fichier/suppression"), json={"deletion": "all"})
    report = await _trial(space, _csv("CR2-9999;Nouveau;SAGE;CRM;", "CR2-6000;Autre;CRM;SAGE;"))
    kept = {d["key"]: d.get("reason") for d in report["differences"] if d["kind"] == "kept"}
    deleted = {d["key"] for d in report["differences"] if d["kind"] == "deleted"}
    assert kept.get("CR2-3751") == "line_in_error"
    assert "CR2-3751" not in deleted
    assert "CR2-4000" in deleted  # les autres absents suivent la stratégie


async def test_meme_cle_et_memes_bouts_mis_a_jour(space: ApiSpace) -> None:
    """Critère 3 : comme aujourd'hui."""
    await _set(space, SOURCE_CIBLE)
    report = await _trial(space, _csv("CR2-3751;Paiements v2;SAGE;CRM;PARCEL21"))
    assert (report["modified"], report["errors"]) == (1, 0)
    done = await space.client.post(_url(space, "/fichier/import"))
    assert done.status_code == 200, done.text
    detail = (await space.client.get(f"{space.base}/cartographie/objets/flux/CR2-3751")).json()
    assert detail["name"] == "Paiements v2"


# --- Critères 4, 5 : doublons dans le fichier, plusieurs objets --------------------------------


async def test_deux_lignes_memes_bouts_en_erreur_toutes_deux(space: ApiSpace) -> None:
    """Critère 4."""
    await _set(space, SOURCE_CIBLE)
    report = await _trial(space, _csv("CR2-7001;Un;PARCEL21;CRM;", "CR2-7002;Deux;PARCEL21;CRM;"))
    assert (report["new"], report["errors"]) == (0, 2)
    by_key = {e["key"]: e for e in report["error_details"]}
    assert set(by_key) == {"CR2-7001", "CR2-7002"}
    assert {e["code"] for e in by_key.values()} == {"import_dedup_duplicate"}
    assert "CR2-7002" in by_key["CR2-7001"]["message"]
    assert "CR2-7001" in by_key["CR2-7002"]["message"]


async def test_ligne_qui_retrouve_deux_flux_puis_supprimer_l_un(space: ApiSpace) -> None:
    """Critère 5 : sa clé retrouve CR2-5000, l'identifiant aussi CR2-5001 ; l'erreur les
    liste tous deux. Supprimer CR2-5001 (la suppression de la fiche), relancer : passe."""
    await _set(space, SOURCE_CIBLE)
    content = _csv("CR2-5000;A;PAIE;PARCEL21;")
    report = await _trial(space, content)
    [error] = report["error_details"]
    assert error["code"] == "import_dedup_several"
    refs = {o["ref"]: (o["by_key"], o["by"]) for o in error["objects"]}
    assert refs == {
        "flux/CR2-5000": (True, ["source-cible"]),
        "flux/CR2-5001": (False, ["source-cible"]),
    }
    gone = await space.client.delete(f"{space.base}/cartographie/objets/flux/CR2-5001")
    assert gone.status_code == 200, gone.text
    again = await _trial(space, content)
    assert (again["errors"], again["unchanged"]) == (0, 1)


async def test_supprimer_un_flux_dessine_dans_un_modele_est_refuse(space: ApiSpace) -> None:
    """Critère 6 : « Supprimer » passe par la suppression de la fiche, qui refuse un objet
    retenu par un modèle et dit lequel."""
    await _set(space, SOURCE_CIBLE)
    report = await _trial(space, _csv("CR2-9999;Nouveau;SAGE;CRM;"))
    [found] = report["error_details"][0]["objects"]
    refused = await space.client.delete(f"{space.base}/cartographie/objets/{found['ref']}")
    assert (refused.status_code, refused.json()["error"]) == (409, "carto_object_in_model")
    assert refused.json()["error_args"]["models"] == "Paiements"


# --- Critères 7, 8, 9 : exactitude, champ vide, sans identifiant -------------------------------


async def test_comparaison_exacte(space: ApiSpace) -> None:
    """Critère 7 : `Parcel21` ne retrouve pas le `PARCEL21` de CR2-3751 ; `PARCEL21`, si."""
    await _set(space, {"name": "code", "fields": ["code"]})
    report = await _trial(
        space, _csv("CR2-8000;Casse;PAIE;SAGE;Parcel21", "CR2-8001;Exact;PAIE;CRM;PARCEL21")
    )
    assert (report["new"], report["errors"]) == (1, 1)
    [error] = report["error_details"]
    assert (error["key"], error["code"]) == ("CR2-8001", "import_dedup_key_differs")


async def test_identifiant_dont_un_champ_est_vide_ne_s_applique_pas(space: ApiSpace) -> None:
    """Critère 8 : CR2-4000 (« Batch ») n'a pas de code ; une ligne « Batch » sans code
    n'est pas le même objet (deux vides ne prouvent rien). Avec le code, si."""
    await _set(space, {"name": "nom-code", "fields": ["nom", "code"]})
    report = await _trial(space, _csv("CR2-8100;Batch;SAGE;PAIE;"))
    assert (report["new"], report["errors"]) == (1, 0)
    await _set(space, {"name": "nom", "fields": ["nom"]})
    control = await _trial(space, _csv("CR2-8100;Batch;SAGE;PAIE;"))
    assert control["errors"] == 1  # le même nom seul suffit, la ligne le prouve


async def test_sans_identifiant_resultat_inchange(app: FastAPI, space: ApiSpace) -> None:
    """Critère 9 : sans identifiant, compte rendu et déclaration à l'octet près."""
    content = _csv("CR2-9999;Nouveau;SAGE;CRM;", "CR2-7001;Un;PARCEL21;CRM;")
    before = await _trial(space, content)
    before_text = await _declaration(app, space)
    assert (before["new"], before["errors"]) == (2, 0)
    await _set(space, SOURCE_CIBLE)
    assert (await _trial(space, content))["errors"] == 1
    await _set(space)
    after = await _trial(space, content)
    assert after == before
    assert await _declaration(app, space) == before_text
    assert "dedup" not in before_text


# --- Contenu affiché non enregistré (ticket c8cdafe4) -----------------------------------------


async def test_essai_et_import_avec_les_identifiants_affiches(space: ApiSpace) -> None:
    """L'essai et l'import appliquent les identifiants affichés sans les enregistrer,
    contrôlés comme à l'enregistrement."""
    content = _csv("CR2-9999;Nouveau;SAGE;CRM;")
    shown = await _trial(space, content, dedup=[SOURCE_CIBLE])
    assert shown["errors"] == 1
    assert (await _trial(space, content))["errors"] == 0  # rien d'enregistré
    bad = await space.client.post(
        _url(space, "/fichier/essai"),
        json={"template": FLUX_TEMPLATE, "dedup": [{"name": "x", "fields": ["inconnu"]}]},
    )
    assert bad.json()["error"] == "import_dedup_field_unknown"
    refused = await space.client.post(
        _url(space, "/fichier/import"),
        data={"dedup": '[{"name": "sc", "fields": ["source", "cible"]}]'},
    )
    assert refused.status_code == 422, refused.text  # la seule ligne est en erreur
    report = refused.json()["error_args"]["report"]
    assert report["error_details"][0]["code"] == "import_dedup_key_differs"


async def test_une_propriete_renommee_suit_dans_les_identifiants(space: ApiSpace) -> None:
    """Comme les correspondances et le template (ticket 859579bb) : sinon le champ resté à
    l'ancien nom serait vide sur chaque ligne et l'identifiant ne s'appliquerait plus."""
    await _set(space, {"name": "code", "fields": ["nom", "code"]})
    url = f"{space.base}/cartographie/types/flux"
    schema = (await space.client.get(url)).json()["document"]
    schema["properties"] = {"reference": schema["properties"]["code"]}
    saved = await space.client.put(url, json={"schema": schema})
    assert saved.status_code == 200, saved.text
    after = (await space.client.get(_url(space, "/fichier/dedoublonnage"))).json()
    assert after["identifiers"] == [{"name": "code", "fields": ["nom", "reference"]}]
    assert after["fields"] == ["nom", "source", "cible", "reference"]


# --- La règle, au plus près de la cible --------------------------------------------------------


def test_regle_d_identite_sur_la_cible(tmp_path: Path) -> None:
    """Valeurs typées (1 n'est pas « 1 »), plusieurs identifiants (un seul suffit), et
    rangs relatifs à la liste vérifiée (le moteur rappelle `check` sur un sous-ensemble)."""
    from ossie_studio.cartographie.import_target import target_of
    from ossie_studio.cartographie.space import read_cartographie
    from ossie_studio.imports.declaration import DedupIdentifier

    files = {
        "cartographie/types/application.schema.yaml": (
            "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            "properties:\n  rang:\n    type: integer\n  code:\n    type: string\n"
        ),
        "cartographie/objets/application/app-1.yaml": (
            "cle: APP-1\ntype: application\nnom: Un\nproprietes:\n  rang: 1\n  code: X\n"
        ),
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    target = target_of(read_cartographie(tmp_path), "application").with_dedup(
        (DedupIdentifier("rang", ("rang",)), DedupIdentifier("code", ("code",)))
    )
    lines = [
        {"cle": "APP-2", "nom": "Deux", "proprietes": {"rang": "1"}},  # « 1 » n'est pas 1
        {"cle": "APP-3", "nom": "Trois", "proprietes": {"code": "X"}},  # le 2e identifiant
    ]
    problems = [p for p in target.check(lines) if p.code.startswith("import_dedup_")]
    assert [(p.index, p.code, p.field) for p in problems] == [
        (1, "import_dedup_key_differs", "code")
    ]
    assert [o["key"] for o in problems[0].objects] == ["APP-1"]
    # Sans identifiant : aucune erreur de dédoublonnage.
    plain = target_of(read_cartographie(tmp_path), "application")
    assert not [p for p in plain.check(lines) if p.code.startswith("import_dedup_")]


def test_declaration_sans_identifiant_a_l_octet_pres() -> None:
    """La clé `dedup` n'est écrite que s'il y a des identifiants ; relue telle quelle,
    une entrée mal formée écrite à la main est ignorée."""
    from ossie_studio.imports.declaration import (
        DedupIdentifier,
        ImportDeclaration,
        dump_declaration,
        parse_declaration,
    )

    plain = ImportDeclaration("f", "Fichier", "csv")
    assert dump_declaration(plain) == (
        "label: Fichier\nformat: csv\nseparator: ','\nencoding: utf-8\nheader: true\n"
    )
    with_dedup = ImportDeclaration(
        "f", "Fichier", "csv", dedup=(DedupIdentifier("source-cible", ("source", "cible")),)
    )
    text = dump_declaration(with_dedup)
    assert parse_declaration("f", text).dedup == with_dedup.dedup
    messy = (
        "label: F\nformat: csv\ndedup:\n- name: ok\n  fields: [nom, nom]\n"
        "- {name: '', fields: [nom]}\n- nimporte\n- {name: sans, fields: []}\n"
    )
    assert parse_declaration("f", messy).dedup == (DedupIdentifier("ok", ("nom",)),)
