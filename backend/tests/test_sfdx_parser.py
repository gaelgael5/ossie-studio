"""Parseur de dépôt SFDX (ticket ebc1ff75).

Dépôt d'essai : `tests/salesforce_samples.py` (`SFDX_REPO`) — un objet personnalisé
complet, des objets standard étendus, des picklists sur jeux de valeurs globaux, des
record types, deux dossiers de paquets. Schémas attendus (tests d'or) :
`tests/fixtures/salesforce/sfdx/`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    FileRow,
    PluginContext,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.registry import code_plugins, conflicting_glob, select_code_plugins
from ossie_studio.parsers.salesforce_describe import object_from_describe
from ossie_studio.parsers.salesforce_format import build_schema, common_part
from ossie_studio.parsers.sfdx import (
    SFDX_PARSER_ID,
    Part,
    SfdxParser,
    classify,
)
from ossie_studio.sources.collect_core import checksum, parse_tech_manifest
from tests.salesforce_samples import (
    ACCOUNT_DESCRIBE,
    ACCOUNT_EXTRAS,
    FACTURE_DESCRIBE,
    FACTURE_EXTRAS,
    LOGISTICS,
    OBJECTS,
    SFDX_REPO,
)

GOLDEN = Path(__file__).parent / "fixtures" / "salesforce" / "sfdx"
INDEX = "manifest-sfdx.yaml"
FACTURE = f"{OBJECTS}/Facture__c"
MONTANT = f"{FACTURE}/fields/Montant__c.field-meta.xml"
SEGMENTS = "force-app/main/default/globalValueSets/Segments.globalValueSet-meta.xml"


class Raw:
    """`raw/` d'une source, en mémoire : ce que la collecte y a laissé."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def read_index(self, name: str) -> str | None:
        return self.files.get(name)

    def read_output(self, path: str) -> str | None:
        return self.files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self.files)

    def find_schema(self, name: str) -> str | None:
        return None


def collect(raw: Raw, repo: dict[str, bytes], *, force: bool = False) -> PluginResult:
    """Une collecte : le plugin reçoit les fichiers de ses motifs, ses actions sont
    appliquées à `raw`."""
    plugin = SfdxParser()
    contents = {p: d for p, d in repo.items() if matches_globs(plugin.globs(), p)}
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(contents.items())],
        contents=contents,
        raw=raw,
        params={},
        force=force,
        branch="main",
    )
    result = plugin.run(context)
    for action in result.writes:
        raw.files[action.path] = action.content
    for path in result.deletes:
        raw.files.pop(path, None)
    return result


def schemas(raw: Raw) -> dict[str, str]:
    return {p: c for p, c in raw.files.items() if p.endswith(".schema.yaml")}


def written(result: PluginResult) -> list[str]:
    return sorted(a.path for a in result.writes if a.path != INDEX)


# --- Critère 1 : tests d'or, validateur ----------------------------------------------------


def test_schemas_attendus_du_depot_d_exemple() -> None:
    raw = Raw()
    result = collect(raw, SFDX_REPO)
    assert result.errors == []
    assert result.notes == []
    assert (result.added, result.modified, result.deleted) == (4, 0, 0)
    expected = {p.name: p.read_text(encoding="utf-8") for p in sorted(GOLDEN.glob("*.yaml"))}
    assert sorted(expected) == [
        "Account.schema.yaml",
        "Contact.schema.yaml",
        "Facture__c.schema.yaml",
        "Livraison__c.schema.yaml",
    ]
    assert schemas(raw) == expected
    for text in expected.values():
        validate_schema(load_schema(text))


def test_ce_que_le_depot_d_exemple_couvre() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    read = {name: load_schema(text) for name, text in schemas(raw).items()}
    # Objet personnalisé complet : décrit en entier, avec ses record types.
    facture = read["Facture__c.schema.yaml"]
    assert "x-sf-partial" not in facture
    assert [r["name"] for r in facture["x-sf-record-types"]] == ["Avoir", "Standard"]
    # Objet standard étendu de deux champs : partiel, rien d'inventé.
    account = read["Account.schema.yaml"]
    assert account["x-sf-partial"] is True
    assert sorted(account["properties"]) == ["Code_client__c", "Segment__c"]
    # Picklist sur un jeu de valeurs global : les valeurs du jeu.
    assert account["properties"]["Segment__c"]["enum"] == ["PME", "ETI", "Grand compte"]
    # Second dossier de paquets : son objet, et son champ sur un autre objet standard.
    assert sorted(read["Livraison__c.schema.yaml"]["properties"]) == [
        "Date_prevue__c",
        "Facture__c",
        "Name",
        "Zone__c",
    ]
    assert sorted(read["Contact.schema.yaml"]["properties"]) == ["Livreur__c"]
    # Descriptions et textes d'aide repris tels qu'écrits.
    assert facture["description"] == "Facture émise à un client."
    livraison = read["Livraison__c.schema.yaml"]["properties"]
    assert livraison["Date_prevue__c"]["x-sf-help-text"] == "Date annoncée au client."


def test_manifeste_technique_un_checksum_par_fichier() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    manifest = parse_tech_manifest(raw.files[INDEX])
    assert manifest.parsers == {SFDX_PARSER_ID: SfdxParser.version}
    tracked = {p for p in SFDX_REPO if p != "sfdx-project.json"}
    assert set(manifest.entries) == tracked
    for path, entry in manifest.entries.items():
        assert entry.checksum == checksum(SFDX_REPO[path])
        assert entry.parser == SFDX_PARSER_ID
    # Chaque fichier d'un objet a l'objet pour destination ; un jeu de valeurs, aucune.
    assert manifest.entries[MONTANT].destinations == ["Facture__c.schema.yaml"]
    assert manifest.entries[SEGMENTS].destinations == []
    contact = f"{LOGISTICS}/objects/Contact/fields/Livreur__c.field-meta.xml"
    assert manifest.entries[contact].destinations == ["Contact.schema.yaml"]


# --- Critère 2 : même forme que l'extracteur d'org pour la partie commune --------------------


@pytest.mark.parametrize(
    ("name", "describe", "extras"),
    [
        ("Facture__c", FACTURE_DESCRIBE, FACTURE_EXTRAS),
        ("Account", ACCOUNT_DESCRIBE, ACCOUNT_EXTRAS),
    ],
)
def test_partie_commune_identique_a_la_voie_org(name: str, describe: dict, extras: object) -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    from_repo = load_schema(raw.files[f"{name}.schema.yaml"])
    from_org = build_schema(object_from_describe(describe, extras))  # type: ignore[arg-type]
    assert common_part(from_repo) == common_part(from_org)


# --- Critère 3 : collecte incrémentale ---------------------------------------------------------


def test_collecte_repetee_sans_changement() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    before = dict(raw.files)
    result = collect(raw, SFDX_REPO)
    assert written(result) == []
    assert (result.read, result.added, result.modified, result.deleted) == (0, 0, 0, 0)
    assert result.unchanged == len(SFDX_REPO) - 1
    assert set(result.statuses.values()) == {STATUT_INCHANGE, STATUT_TRAITE}
    assert raw.files == before


def test_un_champ_modifie_retransforme_son_objet_seul() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = dict(SFDX_REPO)
    repo[MONTANT] = repo[MONTANT].replace(b"<label>Montant HT</label>", b"<label>Montant</label>")
    assert repo[MONTANT] != SFDX_REPO[MONTANT]
    result = collect(raw, repo)
    assert written(result) == ["Facture__c.schema.yaml"]
    assert (result.added, result.modified, result.deleted) == (0, 1, 0)
    # Tous les fichiers de l'objet sont relus, et eux seuls.
    relus = {p for p, s in result.statuses.items() if s == STATUT_TRAITE and "/objects/" in p}
    assert relus == {p for p in SFDX_REPO if p.startswith(f"{FACTURE}/")}
    schema = load_schema(raw.files["Facture__c.schema.yaml"])
    assert schema["properties"]["Montant__c"]["x-sf-label"] == "Montant"


def test_un_champ_ajoute_ou_retire_retransforme_son_objet() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = dict(SFDX_REPO)
    added = f"{FACTURE}/fields/Remise__c.field-meta.xml"
    repo[added] = (
        b'<CustomField xmlns="http://soap.sforce.com/2006/04/metadata">'
        b"<fullName>Remise__c</fullName><label>Remise</label><precision>5</precision>"
        b"<scale>2</scale><type>Percent</type></CustomField>"
    )
    result = collect(raw, repo)
    assert written(result) == ["Facture__c.schema.yaml"]
    assert "Remise__c" in load_schema(raw.files["Facture__c.schema.yaml"])["properties"]
    # Le fichier retiré : son champ part du schéma, sans qu'un autre fichier ait changé.
    del repo[added]
    result = collect(raw, repo)
    assert written(result) == ["Facture__c.schema.yaml"]
    assert result.modified == 1
    assert "Remise__c" not in load_schema(raw.files["Facture__c.schema.yaml"])["properties"]
    assert raw.files["Facture__c.schema.yaml"] == (GOLDEN / "Facture__c.schema.yaml").read_text(
        encoding="utf-8"
    )
    assert added not in parse_tech_manifest(raw.files[INDEX]).entries


def test_un_dossier_d_objet_supprime_retire_son_schema() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = {p: d for p, d in SFDX_REPO.items() if "/objects/Livraison__c/" not in p}
    result = collect(raw, repo)
    assert result.deletes == ["Livraison__c.schema.yaml"]
    assert (result.added, result.modified, result.deleted) == (0, 0, 1)
    assert written(result) == []
    assert sorted(schemas(raw)) == [
        "Account.schema.yaml",
        "Contact.schema.yaml",
        "Facture__c.schema.yaml",
    ]


def test_un_jeu_de_valeurs_modifie_retransforme_les_objets_qui_le_nomment() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = dict(SFDX_REPO)
    repo[SEGMENTS] = repo[SEGMENTS].replace(
        b"<fullName>ETI</fullName>", b"<fullName>Intermediaire</fullName>"
    )
    result = collect(raw, repo)
    # Seul `Account` nomme ce jeu : lui seul est réécrit.
    assert written(result) == ["Account.schema.yaml"]
    assert result.modified == 1
    account = load_schema(raw.files["Account.schema.yaml"])
    assert account["properties"]["Segment__c"]["enum"] == ["PME", "Intermediaire", "Grand compte"]


def test_forcer_relit_tout() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    result = collect(raw, SFDX_REPO, force=True)
    assert result.read == len(SFDX_REPO) - 1
    assert (result.added, result.modified) == (0, 0)
    assert len(written(result)) == 4


# --- Critère 4 : un fichier en cause est signalé, les autres continuent -------------------------


def test_xml_mal_forme_signale_avec_le_fichier_en_cause() -> None:
    repo = dict(SFDX_REPO)
    repo[MONTANT] = b"<CustomField><label>Montant</CustomField>"
    raw = Raw()
    result = collect(raw, repo)
    # Une seule ligne pour l'objet, sur le fichier fautif ; les autres objets sont produits.
    assert [(e.source, e.cause) for e in result.errors] == [(MONTANT, "xml_invalid")]
    assert "line 1" in result.errors[0].detail
    assert sorted(schemas(raw)) == [
        "Account.schema.yaml",
        "Contact.schema.yaml",
        "Livraison__c.schema.yaml",
    ]
    assert result.statuses[MONTANT] == STATUT_ERREUR
    assert result.statuses[f"{FACTURE}/Facture__c.object-meta.xml"] == STATUT_ERREUR
    # Tant que le fichier n'est pas corrigé, chaque collecte le redit.
    again = collect(raw, repo)
    assert [(e.source, e.cause) for e in again.errors] == [(MONTANT, "xml_invalid")]
    assert written(again) == []
    # Corrigé : l'objet est produit.
    fixed = collect(raw, SFDX_REPO)
    assert fixed.errors == []
    assert written(fixed) == ["Facture__c.schema.yaml"]


def test_xml_mal_forme_garde_le_dernier_schema_valable() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    before = raw.files["Facture__c.schema.yaml"]
    repo = dict(SFDX_REPO)
    repo[MONTANT] = b"pas du xml"
    result = collect(raw, repo)
    assert [(e.source, e.cause) for e in result.errors] == [(MONTANT, "xml_invalid")]
    assert raw.files["Facture__c.schema.yaml"] == before


def test_jeu_de_valeurs_absent_signale_sur_le_champ_qui_le_nomme() -> None:
    repo = {p: d for p, d in SFDX_REPO.items() if p != SEGMENTS}
    raw = Raw()
    result = collect(raw, repo)
    champ = f"{OBJECTS}/Account/fields/Segment__c.field-meta.xml"
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        (champ, "global_value_set_missing", "Segments")
    ]
    assert "Account.schema.yaml" not in schemas(raw)
    assert len(schemas(raw)) == 3


def test_jeu_de_valeurs_retire_ensuite_signale_aussi() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = {p: d for p, d in SFDX_REPO.items() if p != SEGMENTS}
    result = collect(raw, repo)
    assert [e.cause for e in result.errors] == ["global_value_set_missing"]
    # Le jeu revient : l'objet est relu sans qu'aucun de ses fichiers ait changé.
    back = collect(raw, SFDX_REPO)
    assert back.errors == []
    assert written(back) == ["Account.schema.yaml"]


def test_jeu_de_valeurs_mal_forme() -> None:
    repo = dict(SFDX_REPO)
    repo[SEGMENTS] = b"<GlobalValueSet>"
    raw = Raw()
    result = collect(raw, repo)
    champ = f"{OBJECTS}/Account/fields/Segment__c.field-meta.xml"
    # Le jeu est signalé pour lui-même ; l'objet l'est sur le champ qui en dépend.
    assert sorted((e.source, e.cause, e.detail.split(":")[0]) for e in result.errors) == [
        (SEGMENTS, "xml_invalid", "no element found"),
        (champ, "global_value_set_unreadable", SEGMENTS),
    ]
    assert len(schemas(raw)) == 3


def test_composant_en_double_dans_deux_dossiers_de_paquets() -> None:
    repo = dict(SFDX_REPO)
    doublon = f"{LOGISTICS}/objects/Account/fields/Segment__c.field-meta.xml"
    repo[doublon] = repo[f"{OBJECTS}/Account/fields/Segment__c.field-meta.xml"]
    raw = Raw()
    result = collect(raw, repo)
    assert [(e.source, e.cause) for e in result.errors] == [(doublon, "sfdx_duplicate")]
    assert "Account.schema.yaml" not in schemas(raw)


def test_entite_xml_refusee() -> None:
    repo = dict(SFDX_REPO)
    repo[MONTANT] = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
        b"<CustomField><label>&e;</label><type>Text</type></CustomField>"
    )
    result = collect(Raw(), repo)
    assert [(e.source, e.cause) for e in result.errors] == [(MONTANT, "xml_invalid")]


# --- Dossiers de paquets -----------------------------------------------------------------------


def test_un_objet_reparti_sur_deux_dossiers_de_paquets_donne_un_schema() -> None:
    repo = dict(SFDX_REPO)
    repo[f"{LOGISTICS}/objects/Facture__c/fields/Livree__c.field-meta.xml"] = (
        b'<CustomField xmlns="http://soap.sforce.com/2006/04/metadata">'
        b"<fullName>Livree__c</fullName><defaultValue>false</defaultValue>"
        b"<label>Livr\xc3\xa9e</label><type>Checkbox</type></CustomField>"
    )
    raw = Raw()
    result = collect(raw, repo)
    assert result.errors == []
    facture = load_schema(raw.files["Facture__c.schema.yaml"])
    assert facture["properties"]["Livree__c"]["x-sf-label"] == "Livrée"
    assert "Montant__c" in facture["properties"]
    # L'objet reste entier : son fichier d'objet est dans l'autre dossier de paquets.
    assert "x-sf-partial" not in facture


def test_hors_des_dossiers_de_paquets_rien_n_est_lu() -> None:
    repo = dict(SFDX_REPO)
    ailleurs = "sauvegarde/objects/Ancien__c/Ancien__c.object-meta.xml"
    repo[ailleurs] = repo[f"{FACTURE}/Facture__c.object-meta.xml"]
    raw = Raw()
    result = collect(raw, repo)
    assert "Ancien__c.schema.yaml" not in schemas(raw)
    assert ailleurs not in result.statuses
    assert ailleurs not in parse_tech_manifest(raw.files[INDEX]).entries


def test_sans_fichier_de_projet_tout_dossier_objects_est_lu() -> None:
    repo = {p: d for p, d in SFDX_REPO.items() if p != "sfdx-project.json"}
    repo["sauvegarde/objects/Ancien__c/Ancien__c.object-meta.xml"] = repo[
        f"{FACTURE}/Facture__c.object-meta.xml"
    ]
    raw = Raw()
    result = collect(raw, repo)
    assert result.errors == []
    assert len(schemas(raw)) == 5
    assert "Ancien__c.schema.yaml" in schemas(raw)


def test_dossier_de_paquets_retire_du_projet() -> None:
    raw = Raw()
    collect(raw, SFDX_REPO)
    repo = dict(SFDX_REPO)
    repo["sfdx-project.json"] = b'{"packageDirectories": [{"path": "force-app"}]}'
    result = collect(raw, repo)
    # Ce que le second dossier apportait part de raw.
    assert sorted(result.deletes) == ["Contact.schema.yaml", "Livraison__c.schema.yaml"]
    assert sorted(schemas(raw)) == ["Account.schema.yaml", "Facture__c.schema.yaml"]


def test_fichier_de_projet_illisible_signale_et_tout_est_lu() -> None:
    repo = dict(SFDX_REPO)
    repo["sfdx-project.json"] = b"{pas du json"
    raw = Raw()
    result = collect(raw, repo)
    assert [(e.source, e.cause) for e in result.errors] == [
        ("sfdx-project.json", "sfdx_project_invalid")
    ]
    assert result.statuses["sfdx-project.json"] == STATUT_ERREUR
    assert len(schemas(raw)) == 4


def test_projet_dans_un_sous_dossier() -> None:
    repo = {f"salesforce/{p}": d for p, d in SFDX_REPO.items()}
    raw = Raw()
    result = collect(raw, repo)
    assert result.errors == []
    assert len(schemas(raw)) == 4
    assert result.statuses["salesforce/sfdx-project.json"] == STATUT_TRAITE


# --- Critère 5 : format métadonnées historique -------------------------------------------------


def test_format_metadonnees_historique_signale_sans_erreur() -> None:
    repo = {
        "src/package.xml": b"<Package><version>58.0</version></Package>",
        "src/objects/Facture__c.object": b"<CustomObject><label>Facture</label></CustomObject>",
        "src/objects/Account.object": b"<CustomObject/>",
    }
    raw = Raw()
    result = collect(raw, repo)
    assert result.errors == []
    assert [(n.source, n.cause) for n in result.notes] == [
        ("src/objects/Account.object", "sfdx_metadata_format")
    ]
    assert "2" in result.notes[0].detail
    assert schemas(raw) == {}
    assert STATUT_ERREUR not in result.statuses.values()


def test_depot_mixte_le_format_source_est_lu_l_historique_signale() -> None:
    repo = dict(SFDX_REPO)
    repo["mdapi/objects/Old__c.object"] = b"<CustomObject/>"
    raw = Raw()
    result = collect(raw, repo)
    assert len(schemas(raw)) == 4
    assert [n.cause for n in result.notes] == ["sfdx_metadata_format"]


# --- Reconnaissance des fichiers, choix dans le manifeste ----------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("force-app/main/default/objects/A__c/A__c.object-meta.xml", Part("object", "A__c")),
        ("objects/A__c/fields/B__c.field-meta.xml", Part("field", "A__c", "B__c")),
        ("x/objects/A__c/recordTypes/R.recordType-meta.xml", Part("record_type", "A__c", "R")),
        ("x/globalValueSets/G.globalValueSet-meta.xml", Part("value_set", "G")),
        ("src/objects/A__c.object", Part("legacy", "A__c")),
        # Pas à leur place dans l'arbre SFDX : pas des métadonnées d'objet.
        ("x/fields/B__c.field-meta.xml", None),
        ("x/objects/B__c.field-meta.xml", None),
        ("x/A__c.object-meta.xml", None),
        ("x/G.globalValueSet-meta.xml", None),
        ("x/classes/A.cls-meta.xml", None),
        ("x/objects/A__c/listViews/All.listView-meta.xml", None),
        ("x/objects/A__c/validationRules/R.validationRule-meta.xml", None),
    ],
)
def test_reconnaissance_des_fichiers(path: str, expected: Part | None) -> None:
    assert classify(path) == expected


def test_parseur_choisi_comme_les_autres() -> None:
    assert SFDX_PARSER_ID in {p.id for p in code_plugins()}
    assert [p.id for p in select_code_plugins(["sfdx"])] == ["sfdx"]
    # Aucun de ses motifs n'est disputé avec un autre parseur de code.
    others = [p for p in code_plugins() if p.id != SFDX_PARSER_ID]
    assert not set(SfdxParser().globs()) & {g for p in others for g in p.globs()}
    assert all(conflicting_glob([SFDX_PARSER_ID, p.id]) is None for p in others)


def test_contrat_parser_sur_un_depot_entier() -> None:
    objects = SfdxParser().parse(SFDX_REPO)
    assert [o.key for o in objects] == ["Account", "Contact", "Facture__c", "Livraison__c"]
    facture = next(o for o in objects if o.key == "Facture__c")
    assert facture.sources == sorted(p for p in SFDX_REPO if p.startswith(f"{FACTURE}/"))
    assert SfdxParser().handles(MONTANT)
    assert not SfdxParser().handles("src/objects/A__c.object")
    assert not SfdxParser().handles("README.md")
