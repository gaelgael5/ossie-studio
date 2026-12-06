"""Parseur Apex (ticket a2f5afa8).

Jeu d'essai : `tests/fixtures/apex/classes/` — une classe avec propriétés et ApexDoc
(et deux classes internes), une interface, une énumération, une classe
`@RestResource`, un contrôleur (`@AuraEnabled`, `@InvocableMethod`), une classe de
test, un traitement différé, une classe qui en étend une autre, et un fichier qui ne
s'analyse pas (`Cassee.cls`). Les classes vivent dans le même dépôt que les objets
du parseur `sfdx` (`tests/salesforce_samples.py`) : c'est vers eux que pointent leurs
références. Schémas attendus (tests d'or) : `tests/fixtures/apex/golden/`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ossie_studio.models import GitSpace
from ossie_studio.parsers.apex import APEX_PARSER_ID, DUPLICATE, REST_ROOT, TEST_KEY, ApexParser
from ossie_studio.parsers.application import validate_functions
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    FileRow,
    ParserError,
    PluginContext,
    PluginError,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.registry import code_plugins, conflicting_glob, select_code_plugins
from ossie_studio.parsers.sfdx import SfdxParser
from ossie_studio.parsers.treesitter import grammar_version
from ossie_studio.sources.collect_core import checksum, parse_tech_manifest
from ossie_studio.sources.schema_resolve import RefContext, SchemaIndex, resolve_source_schemas
from tests.salesforce_samples import SFDX_REPO
from tests.test_collect_service import _base_branch, _collect, _make_bare_with, _push, _stored
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_sfdx_parser import Raw

CLASSES = Path(__file__).parent / "fixtures" / "apex" / "classes"
GOLDEN = Path(__file__).parent / "fixtures" / "apex" / "golden"
FOLDER = "force-app/main/default/classes"
INDEX = "manifest-apex.yaml"
CASSEE = f"{FOLDER}/Cassee.cls"
CONTROLLER = f"{FOLDER}/FactureController.cls"
SERVICE = f"{FOLDER}/FactureService.cls"


def _classes(*skip: str) -> dict[str, bytes]:
    return {
        f"{FOLDER}/{p.name}": p.read_bytes()
        for p in sorted(CLASSES.glob("*.cls"))
        if p.stem not in skip
    }


# Les classes d'exemple qui s'analysent, puis le dépôt entier : objets et classes.
APEX_CLASSES = _classes("Cassee")
REPO: dict[str, bytes] = {**SFDX_REPO, **APEX_CLASSES}


def collect(
    raw: Raw, repo: dict[str, bytes], *, force: bool = False, sfdx: bool = True
) -> PluginResult:
    """Une collecte d'une source Git, comme la mène le collecteur : chaque parseur
    reçoit les fichiers de ses motifs, puis le socle relie les références sur
    l'ensemble. Rend le compte rendu du parseur `apex`."""
    plugins = [SfdxParser(), ApexParser()] if sfdx else [ApexParser()]
    before = dict(raw.files)
    writes = []
    deletes: list[str] = []
    result = PluginResult()
    for plugin in plugins:
        contents = {p: d for p, d in repo.items() if matches_globs(plugin.globs(), p)}
        context = PluginContext(
            files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(contents.items())],
            contents=contents,
            raw=raw,
            params={},
            force=force,
            branch="main",
        )
        outcome = plugin.run(context)
        writes += outcome.writes
        deletes += outcome.deletes
        if plugin.id == APEX_PARSER_ID:
            result = outcome
    resolved, _count = resolve_source_schemas(before, writes, deletes, repo)
    for path in deletes:
        raw.files.pop(path, None)
    for action in resolved:
        raw.files[action.path] = action.content
    return result


def apex_outputs(raw: Raw) -> dict[str, str]:
    """Ce que le parseur `apex` a laissé dans raw : ses schémas et leurs fonctions."""
    manifest = parse_tech_manifest(raw.files[INDEX])
    names = {dest for entry in manifest.entries.values() for dest in entry.destinations}
    return {name: raw.files[name] for name in sorted(names)}


def written(result: PluginResult) -> list[str]:
    return sorted(a.path for a in result.writes if a.path != INDEX)


def parse(code: str, path: str = f"{FOLDER}/Essai.cls") -> dict[str, dict[str, Any]]:
    """Les schémas d'un fichier, tels que le parseur les rend (avant le socle)."""
    out: dict[str, dict[str, Any]] = {}
    for obj in ApexParser().parse({path: code.encode("utf-8")}):
        schema = load_schema(obj.schema)
        validate_schema(schema)
        out[obj.key] = schema
    return out


def functions(code: str, path: str = f"{FOLDER}/Essai.cls") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for obj in ApexParser().parse({path: code.encode("utf-8")}):
        if obj.extend is not None:
            document = load_schema(obj.extend)
            validate_functions(document)
            out[obj.key] = document
    return out


def read(raw: Raw, name: str) -> dict[str, Any]:
    data = load_schema(raw.files[name])
    assert isinstance(data, dict)
    return data


# --- Critère 1 : tests d'or, validateur ----------------------------------------------------


def test_schemas_attendus_du_jeu_d_exemple() -> None:
    raw = Raw()
    result = collect(raw, REPO)
    assert result.errors == []
    assert result.notes == []
    expected = {p.name: p.read_text(encoding="utf-8") for p in sorted(GOLDEN.glob("*.yaml"))}
    assert sorted(expected) == [
        "avoir.schema.yaml",
        "documentcomptable.extend.yaml",
        "documentcomptable.schema.yaml",
        "facturable.extend.yaml",
        "facturable.schema.yaml",
        "facturecontroller-demande.schema.yaml",
        "facturecontroller.extend.yaml",
        "facturecontroller.schema.yaml",
        "facturerest.extend.yaml",
        "facturerest.schema.yaml",
        "factureservice-factureexception.schema.yaml",
        "factureservice-ligne.schema.yaml",
        "factureservice.extend.yaml",
        "factureservice.schema.yaml",
        "factureservicetest-jeu.schema.yaml",
        "factureservicetest.schema.yaml",
        "relancebatch.extend.yaml",
        "relancebatch.schema.yaml",
        "statutfacture.schema.yaml",
    ]
    assert apex_outputs(raw) == expected
    assert (result.added, result.modified, result.deleted) == (13, 0, 0)
    for name, text in expected.items():
        if name.endswith(".schema.yaml"):
            validate_schema(load_schema(text))
        else:
            validate_functions(load_schema(text))


def test_ce_que_le_jeu_d_exemple_couvre() -> None:
    raw = Raw()
    collect(raw, REPO)
    # Classe avec propriétés et ApexDoc.
    service = read(raw, "factureservice.schema.yaml")
    assert (service["x-language"], service["x-kind"], service["title"]) == (
        "apex",
        "class",
        "FactureService",
    )
    assert service["description"] == (
        "Service de facturation : calcule et enregistre les factures d'un client."
    )
    assert service["properties"]["facture"]["description"] == "Facture en cours de calcul."
    # Interface, énumération.
    assert read(raw, "facturable.schema.yaml")["x-kind"] == "interface"
    statut = read(raw, "statutfacture.schema.yaml")
    assert (statut["x-kind"], statut["enum"]) == ("enum", ["BROUILLON", "EMISE", "PAYEE"])
    # Classe interne : son schéma à elle, rattaché à la classe qui l'englobe.
    ligne = read(raw, "factureservice-ligne.schema.yaml")
    assert (ligne["title"], ligne["x-namespace"]) == ("Ligne", "FactureService")
    assert service["properties"]["lignes"]["items"] == {"$ref": "factureservice-ligne.schema.yaml"}
    # Classe @RestResource : l'annotation est gardée, ses méthodes sont des points d'entrée.
    rest = read(raw, "facturerest.schema.yaml")
    assert rest["x-annotations"] == [
        {"nom": "RestResource", "arguments": ["urlMapping='/factures/*'"]}
    ]
    entries = {m["name"]: m["entryPoint"] for m in read(raw, "facturerest.extend.yaml")["methods"]}
    assert entries["lire"] == {"kind": "http", "verb": "GET", "route": f"{REST_ROOT}/factures/*"}
    assert (entries["creer"]["verb"], entries["supprimer"]["verb"]) == ("POST", "DELETE")
    # Classe de test : produite, et marquée.
    test = read(raw, "factureservicetest.schema.yaml")
    assert test[TEST_KEY] is True
    assert test["x-annotations"] == [{"nom": "IsTest", "arguments": []}]
    assert TEST_KEY not in service


def test_manifeste_technique() -> None:
    raw = Raw()
    collect(raw, REPO)
    manifest = parse_tech_manifest(raw.files[INDEX])
    assert manifest.parsers == {"apex": ApexParser().version}
    assert ApexParser().version == f"1.1-ts{grammar_version('apex')}"
    assert sorted(manifest.entries) == sorted(APEX_CLASSES)
    entry = manifest.entries[SERVICE]
    assert entry.checksum == checksum(APEX_CLASSES[SERVICE])
    # Un fichier, plusieurs types : la classe, ses fonctions, ses classes internes.
    assert entry.destinations == [
        "factureservice-factureexception.schema.yaml",
        "factureservice-ligne.schema.yaml",
        "factureservice.extend.yaml",
        "factureservice.schema.yaml",
    ]


# --- Critère 2 : références sans tenir compte de la casse ----------------------------------


def test_account_quelle_que_soit_sa_casse_pointe_vers_account() -> None:
    raw = Raw()
    collect(raw, REPO)
    account = {"$ref": "Account.schema.yaml"}
    assert "Account.schema.yaml" in raw.files  # écrit par le parseur `sfdx`
    service = read(raw, "factureservice.schema.yaml")["properties"]
    avoir = read(raw, "avoir.schema.yaml")
    # `account`, `ACCOUNT`, `Schema.Account` : le même objet.
    assert {k: v for k, v in service["Client"].items() if k == "$ref"} == account
    assert {k: v for k, v in avoir["properties"]["payeur"].items() if k == "$ref"} == account
    assert {k: v for k, v in avoir["properties"]["client"].items() if k == "$ref"} == account
    for schema in (service["Client"], avoir["properties"]["payeur"]):
        assert "x-unresolved-type" not in schema
    # Objet personnalisé, dans une collection, comme classe de base, type qualifié.
    assert avoir["properties"]["origine"]["$ref"] == "Facture__c.schema.yaml"
    assert service["contactsParId"]["additionalProperties"] == {"$ref": "Contact.schema.yaml"}
    assert avoir["allOf"] == [{"$ref": "documentcomptable.schema.yaml"}]
    assert avoir["properties"]["lignesParMotif"]["additionalProperties"]["items"] == {
        "$ref": "factureservice-ligne.schema.yaml"
    }
    # Les fonctions aussi : paramètres et retours.
    batch = {
        tuple(p["type"] for p in m.get("parameters", [])): m
        for m in read(raw, "relancebatch.extend.yaml")["methods"]
    }
    execute = batch[("Database.BatchableContext", "List<facture__c>")]
    assert execute["parameters"][1]["schema"]["items"] == {"$ref": "Facture__c.schema.yaml"}


@pytest.mark.parametrize("written_as", ["account", "ACCOUNT", "Account", "aCCount"])
def test_reference_normalisee_vers_le_nom_du_schema(written_as: str) -> None:
    raw = Raw()
    repo = {**SFDX_REPO, f"{FOLDER}/Essai.cls": f"public class Essai {{ public {written_as} a; }}"}
    collect(raw, {k: v if isinstance(v, bytes) else v.encode() for k, v in repo.items()})
    assert read(raw, "essai.schema.yaml")["properties"]["a"] == {
        "$ref": "Account.schema.yaml",
        "x-visibility": "public",
    }


def test_objet_absent_de_la_source_le_nom_reste_tel_qu_ecrit() -> None:
    raw = Raw()
    collect(raw, APEX_CLASSES, sfdx=False)
    # Sans les objets du dépôt (`Account` n'est pas dans la source) : rien n'est inventé.
    assert read(raw, "factureservice.schema.yaml")["properties"]["Client"] == {
        "description": "Client facturé.",
        "x-unresolved-type": "account",
        "x-visibility": "public",
    }
    # Les types Apex de la source, eux, se relient entre fichiers.
    assert read(raw, "avoir.schema.yaml")["allOf"] == [{"$ref": "documentcomptable.schema.yaml"}]
    # Un objet ajouté plus tard résout la référence en attente.
    collect(raw, REPO)
    assert read(raw, "factureservice.schema.yaml")["properties"]["Client"]["$ref"] == (
        "Account.schema.yaml"
    )


def _schema(title: str, *, language: str = "", namespace: str = "", ref: str = "") -> str:
    lines = [f"$id: {title.lower()}{'-' + namespace.lower() if namespace else ''}.schema.yaml"]
    lines.append(f"title: {title}")
    if language:
        lines += [f"x-language: {language}", "x-visibility: public"]
    if namespace:
        lines.append(f"x-namespace: {namespace}")
    if ref:
        lines += ["properties:", "  a:", f"    x-unresolved-type: {ref}"]
    return "\n".join(lines) + "\n"


def test_socle_la_casse_ne_compte_que_pour_apex() -> None:
    schemas = {
        "Account.schema.yaml": _schema("Account"),
        "apex.schema.yaml": _schema("Apex", language="apex", ref="ACCOUNT"),
        "cs.schema.yaml": _schema("Cs", language="csharp", ref="ACCOUNT"),
    }
    index = SchemaIndex(schemas)
    assert index.contexts["apex.schema.yaml"].ignore_case is True
    assert index.contexts["cs.schema.yaml"].ignore_case is False
    assert index.resolve_in("ACCOUNT", index.contexts["apex.schema.yaml"]) == "Account.schema.yaml"
    # Un autre langage garde sa règle : le nom exact.
    assert index.resolve_in("ACCOUNT", index.contexts["cs.schema.yaml"]) is None
    assert index.resolve_in("Account", index.contexts["cs.schema.yaml"]) == "Account.schema.yaml"


def test_socle_nom_simple_et_classe_interne() -> None:
    schemas = {
        "Task.schema.yaml": _schema("Task"),
        "planning-task.schema.yaml": _schema("Task", language="apex", namespace="Planning"),
        "suivi-etape.schema.yaml": _schema("Etape", language="apex", namespace="Suivi"),
    }
    index = SchemaIndex(schemas)
    apex = RefContext(ignore_case=True)
    # Un nom simple vise l'objet de premier niveau, jamais la classe interne d'un autre.
    assert index.resolve_in("task", apex) == "Task.schema.yaml"
    assert index.resolve_in("etape", apex) is None
    # Qualifié, il vise la classe interne.
    assert index.resolve_in("PLANNING.task", apex) == "planning-task.schema.yaml"
    assert index.resolve_in("suivi.Etape", apex) == "suivi-etape.schema.yaml"
    assert index.resolve_in("Autre.Etape", apex) is None
    # Une fin de nom ne suffit pas : `vi.Etape` n'est pas `Suivi.Etape`.
    assert index.resolve_in("vi.Etape", apex) is None


def test_socle_deux_cibles_pour_un_nom_rien_n_est_devine() -> None:
    schemas = {
        "Account.schema.yaml": _schema("Account"),
        "account.schema.yaml": _schema("account", language="apex"),
    }
    assert SchemaIndex(schemas).resolve_in("ACCOUNT", RefContext(ignore_case=True)) is None


# --- Critère 3 : collecte incrémentale -----------------------------------------------------


def test_collecte_repetee_sans_changement() -> None:
    raw = Raw()
    collect(raw, REPO)
    before = dict(raw.files)
    result = collect(raw, REPO)
    assert written(result) == []
    assert result.deletes == []
    assert (result.added, result.modified, result.deleted) == (0, 0, 0)
    assert set(result.statuses.values()) == {STATUT_INCHANGE}
    assert (result.read, result.unchanged) == (0, len(APEX_CLASSES))
    assert raw.files == before


def test_un_fichier_modifie_seuls_ses_types_sont_retransformes() -> None:
    raw = Raw()
    collect(raw, REPO)
    before = dict(raw.files)
    changed = APEX_CLASSES[CONTROLLER].replace(b"public String numero", b"public String reference")
    assert changed != APEX_CLASSES[CONTROLLER]
    result = collect(raw, {**REPO, CONTROLLER: changed})
    assert written(result) == [
        "facturecontroller-demande.schema.yaml",
        "facturecontroller.extend.yaml",
        "facturecontroller.schema.yaml",
    ]
    assert result.statuses[CONTROLLER] == STATUT_TRAITE
    assert {s for p, s in result.statuses.items() if p != CONTROLLER} == {STATUT_INCHANGE}
    assert (result.read, result.added, result.modified, result.deleted) == (1, 0, 1, 0)
    demande = read(raw, "facturecontroller-demande.schema.yaml")
    assert "reference" in demande["properties"] and "numero" not in demande["properties"]
    # Rien d'autre n'a bougé dans raw.
    same = {p for p in before if before[p] == raw.files.get(p)}
    assert set(before) - same == {"facturecontroller-demande.schema.yaml", INDEX}


def test_un_type_retire_du_fichier_perd_son_schema() -> None:
    raw = Raw()
    collect(raw, REPO)
    start = APEX_CLASSES[SERVICE].index(b"    /** Erreur de facturation. */")
    without = APEX_CLASSES[SERVICE][:start] + b"}\n"
    result = collect(raw, {**REPO, SERVICE: without})
    assert result.errors == []
    assert result.deletes == ["factureservice-factureexception.schema.yaml"]
    assert "factureservice-factureexception.schema.yaml" not in raw.files
    assert "factureservice-ligne.schema.yaml" in raw.files


def test_un_fichier_supprime_retire_ses_schemas_et_ses_fonctions() -> None:
    raw = Raw()
    collect(raw, REPO)
    repo = {p: d for p, d in REPO.items() if p != CONTROLLER}
    result = collect(raw, repo)
    assert sorted(result.deletes) == [
        "facturecontroller-demande.schema.yaml",
        "facturecontroller.extend.yaml",
        "facturecontroller.schema.yaml",
    ]
    assert result.deleted == 2
    assert not [name for name in raw.files if name.startswith("facturecontroller")]


def test_forcer_relit_tout() -> None:
    raw = Raw()
    collect(raw, REPO)
    before = dict(raw.files)
    result = collect(raw, REPO, force=True)
    assert set(result.statuses.values()) == {STATUT_TRAITE}
    assert result.read == len(APEX_CLASSES)
    assert (result.added, result.deleted, result.deletes) == (0, 0, [])
    # Tout est relu, et raw se retrouve à l'identique (références reliées comprises).
    assert raw.files == before


# --- Critère 4 : fichier qui ne s'analyse pas ----------------------------------------------


def test_fichier_qui_ne_s_analyse_pas_signale_les_autres_continuent() -> None:
    raw = Raw()
    result = collect(raw, {**REPO, **_classes()})
    assert result.errors == [
        PluginError(source=CASSEE, cause="syntax", detail="ligne 2 : « ; » attendu")
    ]
    assert result.statuses[CASSEE] == STATUT_ERREUR
    assert {s for p, s in result.statuses.items() if p != CASSEE} == {STATUT_TRAITE}
    # Les autres classes sont là, rien n'est écrit pour le fichier en cause.
    expected = {p.name for p in GOLDEN.glob("*.yaml")}
    assert set(apex_outputs(raw)) == expected
    assert not [name for name in raw.files if name.startswith("cassee")]


def test_fichier_corrige_ensuite() -> None:
    raw = Raw()
    collect(raw, {**REPO, **_classes()})
    fixed = b"public class Cassee {\n    public String nom;\n}\n"
    result = collect(raw, {**REPO, CASSEE: fixed})
    assert result.errors == []
    assert result.statuses[CASSEE] == STATUT_TRAITE
    assert written(result) == ["cassee.schema.yaml"]


def test_fichier_qui_se_casse_garde_son_dernier_schema() -> None:
    raw = Raw()
    collect(raw, REPO)
    before = raw.files["statutfacture.schema.yaml"]
    path = f"{FOLDER}/StatutFacture.cls"
    result = collect(raw, {**REPO, path: b"public enum StatutFacture { BROUILLON, "})
    assert [(e.source, e.cause) for e in result.errors] == [(path, "syntax")]
    assert raw.files["statutfacture.schema.yaml"] == before
    # Réparé : relu.
    result = collect(raw, REPO)
    assert result.statuses[path] == STATUT_TRAITE and result.errors == []


@pytest.mark.parametrize(
    ("code", "detail"),
    [
        ("public class A {\n    public String nom\n}", "ligne 2 : « ; » attendu"),
        ("public class A {\n\n    public void f( {\n    }\n}", "ligne 3 : « ) » attendu"),
        ("ceci n'est pas de l'Apex ((", "ligne 1 : syntaxe non reconnue"),
        ("public class A {\n    public String s;\n", "ligne 2 : « } » attendu"),
    ],
)
def test_erreur_de_syntaxe_dans_les_declarations(code: str, detail: str) -> None:
    with pytest.raises(ParserError) as caught:
        ApexParser().parse({"a.cls": code.encode()})
    assert (caught.value.code, caught.value.detail) == ("syntax", detail)


def test_erreur_enfermee_dans_un_corps_de_methode_n_empeche_rien() -> None:
    # Le corps des méthodes n'est pas lu : la classe et sa méthode sont écrites.
    code = "public class A { public String s; public void f() { if (x { } } public Integer n; }"
    assert sorted(parse(code)["a"]["properties"]) == ["n", "s"]
    assert [m["name"] for m in functions(code)["a"]["methods"]] == ["f"]


def test_virgule_entre_les_reglages_d_une_annotation() -> None:
    # La grammaire n'attend pas de virgule entre les réglages ; le code en met parfois.
    code = (
        "public class A { @InvocableMethod(label='A', description='B')"
        " public static void f(List<Id> ids) {} }"
    )
    assert functions(code)["a"]["methods"][0]["annotations"] == ["InvocableMethod"]


def test_fichier_vide_ou_sans_type() -> None:
    assert ApexParser().parse({"a.cls": b""}) == []
    assert ApexParser().parse({"a.cls": b"// rien\n/* ni ici */\n"}) == []


def test_types_emboites_sans_fin_signales_sans_arreter_la_collecte() -> None:
    # Un fichier hostile ou généré : il est signalé comme les autres erreurs de syntaxe.
    deep = "public class D { public " + "List<" * 3000 + "String" + ">" * 3000 + " x; }"
    with pytest.raises(ParserError) as caught:
        ApexParser().parse({"d.cls": deep.encode()})
    assert caught.value.code == "syntax"
    # Un emboîtement ordinaire reste lu.
    nested = parse("public class D { public List<List<Map<Id, List<String>>>> x; }")
    items = nested["d"]["properties"]["x"]["items"]["items"]
    assert items["additionalProperties"] == {"type": "array", "items": {"type": "string"}}


def test_meme_type_dans_deux_fichiers() -> None:
    raw = Raw()
    other = "packages/logistique/main/default/classes/Avoir.cls"
    result = collect(raw, {**REPO, other: b"public class AVOIR {}"})
    first = f"{FOLDER}/Avoir.cls"
    assert sorted((e.source, e.cause, e.detail) for e in result.errors) == [
        (first, DUPLICATE, f"{first} et {other}"),
        (other, DUPLICATE, f"{first} et {other}"),
    ]
    assert "avoir.schema.yaml" not in raw.files
    assert "factureservice.schema.yaml" in raw.files


# --- Types, visibilité, membres ------------------------------------------------------------


@pytest.mark.parametrize(
    ("written_as", "expected"),
    [
        ("String", {"type": "string"}),
        ("STRING", {"type": "string"}),
        ("Id", {"type": "string"}),
        ("ID", {"type": "string"}),
        ("Boolean", {"type": "boolean"}),
        ("Integer", {"type": "integer", "format": "int32"}),
        ("Long", {"type": "integer", "format": "int64"}),
        ("Double", {"type": "number", "format": "double"}),
        ("Decimal", {"type": "number"}),
        ("Date", {"type": "string", "format": "date"}),
        ("Datetime", {"type": "string", "format": "date-time"}),
        ("DateTime", {"type": "string", "format": "date-time"}),
        ("Time", {"type": "string", "format": "time"}),
        ("Blob", {"type": "string", "format": "byte"}),
        ("Object", {}),
        ("SObject", {"type": "object"}),
        ("System.String", {"type": "string"}),
        ("List<String>", {"type": "array", "items": {"type": "string"}}),
        ("list<integer>", {"type": "array", "items": {"type": "integer", "format": "int32"}}),
        ("Set<Id>", {"type": "array", "items": {"type": "string"}}),
        ("String[]", {"type": "array", "items": {"type": "string"}}),
        (
            "List<List<String>>",
            {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        ),
        ("Map<String, Decimal>", {"type": "object", "additionalProperties": {"type": "number"}}),
        (
            "MAP<Id, List<Contact>>",
            {
                "type": "object",
                "additionalProperties": {
                    "type": "array",
                    "items": {"x-unresolved-type": "Contact"},
                },
            },
        ),
        ("Account", {"x-unresolved-type": "Account"}),
        ("Schema.Account", {"x-unresolved-type": "Account"}),
        ("Facture__c", {"x-unresolved-type": "Facture__c"}),
        ("System.Type", {"x-unresolved-type": "System.Type"}),
        ("Database.SaveResult", {"x-unresolved-type": "Database.SaveResult"}),
        ("Autre.Interne", {"x-unresolved-type": "Autre.Interne"}),
    ],
)
def test_correspondance_des_types(written_as: str, expected: dict[str, Any]) -> None:
    schema = parse(f"public class Essai {{ public {written_as} champ; }}")["essai"]
    assert schema["properties"]["champ"] == {**expected, "x-visibility": "public"}
    # Toute variable Apex peut valoir null : rien n'est obligatoire.
    assert "required" not in schema


def test_types_du_fichier_sans_tenir_compte_de_la_casse() -> None:
    schemas = parse(
        "public class Commande {"
        " public LIGNE premiere; public commande.ligne seconde; public COMMANDE parente;"
        " public List<ligne> lignes;"
        " public class Ligne { public Commande commande; public Ligne suivante; }"
        "}"
    )
    properties = schemas["commande"]["properties"]
    ligne = {"$ref": "commande-ligne.schema.yaml", "x-visibility": "public"}
    assert properties["premiere"] == ligne
    assert properties["seconde"] == ligne
    assert properties["parente"] == {"$ref": "commande.schema.yaml", "x-visibility": "public"}
    assert properties["lignes"]["items"] == {"$ref": "commande-ligne.schema.yaml"}
    inner = schemas["commande-ligne"]["properties"]
    assert inner["commande"]["$ref"] == "commande.schema.yaml"
    assert inner["suivante"]["$ref"] == "commande-ligne.schema.yaml"


@pytest.mark.parametrize(
    ("declaration", "visibility", "source"),
    [
        ("public class A {}", "public", None),
        ("global class A {}", "public", "global"),
        ("GLOBAL WITH SHARING CLASS A {}", "public", "global"),
        ("public without sharing class A {}", "public", None),
        ("public inherited sharing class A {}", "public", None),
        ("public virtual class A {}", "public", None),
        ("public abstract class A {}", "public", None),
        ("@IsTest private class A {}", "private", None),
        ("public interface A {}", "public", None),
        ("global enum A { X }", "public", "global"),
    ],
)
def test_visibilite_d_un_type(declaration: str, visibility: str, source: str | None) -> None:
    schema = parse(declaration)["a"]
    assert schema["x-visibility"] == visibility
    assert schema.get("x-visibility-source") == source


def test_visibilite_des_classes_internes() -> None:
    schemas = parse(
        "public class A {"
        " class Defaut {} private class Privee {} public class Publique {}"
        " global class Globale {} protected class Protegee {}"
        "}"
    )
    assert {key: schema["x-visibility"] for key, schema in schemas.items()} == {
        "a": "public",
        "a-defaut": "private",
        "a-privee": "private",
        "a-publique": "public",
        "a-globale": "public",
        "a-protegee": "protected",
    }
    assert schemas["a-globale"]["x-visibility-source"] == "global"


def test_membres_lus() -> None:
    schema = parse(
        "public class A {"
        " public String a; global String b { get; set; } public String c { get; private set; }"
        " public transient String d; public String e = 'x', f;"
        " private String p; protected String q; String r; @TestVisible private String s;"
        " public static String t; public static final Integer MAX = 3;"
        "}"
    )["a"]
    assert sorted(schema["properties"]) == ["a", "b", "c", "d", "e", "f"]
    assert schema["properties"]["b"] == {
        "type": "string",
        "x-visibility": "public",
        "x-visibility-source": "global",
    }
    assert {p["x-visibility"] for p in schema["properties"].values()} == {"public"}


def test_enumeration_et_interface() -> None:
    schemas = parse("public enum Couleur { ROUGE, Vert, bleu }", f"{FOLDER}/Couleur.cls")
    assert schemas["couleur"] == {
        "$id": "couleur.schema.yaml",
        "title": "Couleur",
        "enum": ["ROUGE", "Vert", "bleu"],
        "x-enum-members": [{"name": "ROUGE"}, {"name": "Vert"}, {"name": "bleu"}],
        "x-kind": "enum",
        "x-language": "apex",
        "x-visibility": "public",
    }
    code = "global interface Rappel extends Base, Autre { void appeler(Account a); String nom(); }"
    schema = parse(code)["rappel"]
    assert schema["allOf"] == [{"x-unresolved-type": "Base"}, {"x-unresolved-type": "Autre"}]
    methods = functions(code)["rappel"]["methods"]
    # Une méthode d'interface a la visibilité de son interface.
    assert [(m["name"], m["visibility"], m["visibilitySource"]) for m in methods] == [
        ("appeler", "public", "global"),
        ("nom", "public", "global"),
    ]


def test_heritage_et_interfaces() -> None:
    schema = parse(
        "public class A extends Base implements Database.Batchable<SObject>, Comparable {}"
    )["a"]
    assert schema["allOf"] == [
        {"x-unresolved-type": "Base"},
        {"x-unresolved-type": "Database.Batchable"},
        {"x-unresolved-type": "Comparable"},
    ]


# --- Documentation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        ("/** Une phrase. */", "Une phrase."),
        ("/**\n * Sur deux\n * lignes.\n */", "Sur deux lignes."),
        ("/**\n * Le texte.\n * @author Moi\n * @date 2026\n */", "Le texte."),
        ("/**\n * @description La description.\n * @group Compta\n */", "La description."),
        (
            "/**\n * @description Sur deux\n *   lignes.\n * @param a un paramètre\n */",
            "Sur deux lignes.",
        ),
        ("/**\n * @Description Sans la casse.\n */", "Sans la casse."),
        ("/* Commentaire ordinaire. */", None),
        ("// Commentaire de ligne.", None),
        ("", None),
    ],
)
def test_description_reprise_de_l_apexdoc(comment: str, expected: str | None) -> None:
    schema = parse(f"{comment}\npublic class A {{\n{comment}\npublic String s;\n}}")["a"]
    assert schema.get("description") == expected
    assert schema["properties"]["s"].get("description") == expected


def test_description_des_methodes() -> None:
    code = (
        "public class A {\n"
        "  /**\n   * Calcule.\n   * @param n un nombre\n   * @return le double\n   */\n"
        "  public Integer doubler(Integer n) { return n * 2; }\n"
        "}"
    )
    method = functions(code)["a"]["methods"][0]
    assert method["description"] == "Calcule."
    assert method["source"] == {"file": f"{FOLDER}/Essai.cls", "line": 7}


# --- Annotations, méthodes, points d'entrée ------------------------------------------------


@pytest.mark.parametrize(
    ("written_as", "name", "arguments"),
    [
        ("@IsTest", "IsTest", []),
        ("@isTest", "IsTest", []),
        ("@ISTEST", "IsTest", []),
        ("@isTest(SeeAllData=true)", "IsTest", ["SeeAllData=true"]),
        ("@RestResource(urlMapping='/x/*')", "RestResource", ["urlMapping='/x/*'"]),
        ("@restresource(urlMapping = '/x/*')", "RestResource", ["urlMapping = '/x/*'"]),
        ("@SuppressWarnings('PMD.Regle')", "SuppressWarnings", ["'PMD.Regle'"]),
        ("@NamespaceAccessible", "NamespaceAccessible", []),
        ("@JsonAccess(serializable='always' deserializable='never')", "JsonAccess",
         ["serializable='always'", "deserializable='never'"]),
        ("@Inconnue", "Inconnue", []),
    ],
)  # fmt: skip
def test_annotations_gardees_sous_leur_ecriture_de_reference(
    written_as: str, name: str, arguments: list[str]
) -> None:
    schema = parse(f"{written_as} global class A {{}}")["a"]
    assert schema["x-annotations"] == [{"nom": name, "arguments": arguments}]


def test_annotations_des_champs_et_des_methodes() -> None:
    code = (
        "public class A {"
        " @AuraEnabled public String a { get; set; }"
        " @InvocableVariable(label='Compte' required=true) public Id b;"
        " @invocablevariable(required=false) public Id c;"
        " @AuraEnabled(cacheable=true) public static List<Account> lire() { return null; }"
        " @InvocableMethod(label='Émettre' description='Émet.')"
        " public static void emettre(List<Id> ids) {}"
        " @future(callout=true) public static void plusTard(Set<Id> ids) {}"
        " @RemoteAction global static String distant() { return null; }"
        "}"
    )
    schema = parse(code)["a"]
    assert schema["properties"]["a"]["x-annotations"] == [{"nom": "AuraEnabled", "arguments": []}]
    assert schema["properties"]["b"]["x-annotations"] == [
        {"nom": "InvocableVariable", "arguments": ["label='Compte'", "required=true"]}
    ]
    # `required=true` d'une variable d'action : le champ est obligatoire.
    assert schema["required"] == ["b"]
    methods = {m["name"]: m for m in functions(code)["a"]["methods"]}
    assert methods["lire"]["annotations"] == ["AuraEnabled"]
    assert methods["emettre"]["annotations"] == ["InvocableMethod"]
    assert (methods["plusTard"]["annotations"], methods["plusTard"]["async"]) == (["Future"], True)
    assert methods["distant"]["annotations"] == ["RemoteAction"]
    assert "async" not in methods["lire"]


def test_methodes_ecrites() -> None:
    code = (
        "public class A {"
        " public A() {}"
        " public String a(Integer n, List<Account> comptes) { return null; }"
        " global static void b() {}"
        " protected virtual void c() {}"
        " private void d() {}"
        " void e() {}"
        " webservice static String f(String s) { return s; }"
        " public override String toString() { return ''; }"
        "}"
    )
    methods = {m["name"]: m for m in functions(code)["a"]["methods"]}
    # Ni constructeur, ni méthode privée (sans mot-clef : privée).
    assert sorted(methods) == ["a", "b", "c", "f", "toString"]
    assert methods["a"]["parameters"] == [
        {"name": "n", "type": "Integer", "schema": {"type": "integer", "format": "int32"}},
        {
            "name": "comptes",
            "type": "List<Account>",
            "schema": {"type": "array", "items": {"x-unresolved-type": "Account"}},
        },
    ]
    assert methods["a"]["returns"] == {"type": "String", "schema": {"type": "string"}}
    assert (methods["b"]["visibility"], methods["b"]["visibilitySource"]) == ("public", "global")
    assert methods["b"]["static"] is True and "returns" not in methods["b"]
    assert methods["c"]["visibility"] == "protected"
    assert (methods["f"]["visibility"], methods["f"]["visibilitySource"]) == (
        "public",
        "webservice",
    )


def test_classe_sans_methode_ecrite_pas_de_fichier_de_fonctions() -> None:
    assert functions("public class A { public String s; private void f() {} }") == {}


@pytest.mark.parametrize(
    ("annotation", "route"),
    [
        ("@RestResource(urlMapping='/factures/*')", f"{REST_ROOT}/factures/*"),
        ("@RESTRESOURCE(URLMAPPING='/Factures')", f"{REST_ROOT}/Factures"),
        ("@RestResource(urlMapping='sans-barre')", f"{REST_ROOT}/sans-barre"),
        ("@RestResource(urlMapping=CHEMIN)", None),
        ("@RestResource", None),
    ],
)
def test_points_d_entree_rest(annotation: str, route: str | None) -> None:
    code = (
        f"{annotation} global class A {{"
        " @HttpGet global static String lire() { return null; }"
        " @httppost global static void creer() {}"
        " @HttpPut global static void remplacer() {}"
        " @HttpPatch global static void modifier() {}"
        " @HttpDelete global static void supprimer() {}"
        " global static void autre() {}"
        "}"
    )
    methods = {m["name"]: m.get("entryPoint") for m in functions(code)["a"]["methods"]}
    assert methods == {
        "lire": {"kind": "http", "verb": "GET", "route": route},
        "creer": {"kind": "http", "verb": "POST", "route": route},
        "remplacer": {"kind": "http", "verb": "PUT", "route": route},
        "modifier": {"kind": "http", "verb": "PATCH", "route": route},
        "supprimer": {"kind": "http", "verb": "DELETE", "route": route},
        "autre": None,
    }


def test_sans_restresource_pas_de_point_d_entree_http() -> None:
    code = "global class A { @HttpGet global static String lire() { return null; } }"
    assert "entryPoint" not in functions(code)["a"]["methods"][0]


@pytest.mark.parametrize(
    "base",
    ["Schedulable", "Queueable", "Database.Batchable<SObject>", "SCHEDULABLE", "System.Queueable"],
)
def test_traitement_differe_point_d_entree_tache(base: str) -> None:
    document = functions(f"public class A implements {base} {{}}")["a"]
    assert document == {"entryPoint": {"kind": "task"}}


def test_classe_de_test_et_ses_classes_internes() -> None:
    schemas = parse(
        "@isTest private class ATest {"
        " @TestSetup static void preparer() {}"
        " @IsTest static void essai() {}"
        " static testMethod void ancien() {}"
        " public class Jeu { public String s; }"
        "}"
    )
    assert schemas["atest"][TEST_KEY] is True
    assert schemas["atest-jeu"][TEST_KEY] is True
    assert TEST_KEY not in parse("public class A { @TestVisible private String s; }")["a"]


def test_mots_clefs_dans_n_importe_quelle_casse() -> None:
    schemas = parse(
        "PUBLIC WITH SHARING CLASS Essai IMPLEMENTS Rappel {"
        " PUBLIC STRING nom; Public List<ACCOUNT> comptes; PUBLIC STATIC INTEGER n;"
        " PUBLIC ENUM Etat { OUVERT }"
        "}"
    )
    assert schemas["essai"]["properties"] == {
        "nom": {"type": "string", "x-visibility": "public"},
        "comptes": {
            "type": "array",
            "items": {"x-unresolved-type": "ACCOUNT"},
            "x-visibility": "public",
        },
    }
    assert schemas["essai-etat"]["enum"] == ["OUVERT"]


# --- Reconnaissance des fichiers, registre -------------------------------------------------


@pytest.mark.parametrize(
    ("path", "content", "expected"),
    [
        (f"{FOLDER}/A.cls", b"public class A {}", True),
        ("src/classes/A.cls", b"n'importe quoi", True),
        ("classes/A.cls", b"", True),
        ("autre/A.cls", b"public with sharing class A {}", True),
        ("autre/A.cls", b"// en-t\xc3\xaate\n@IsTest\nprivate class A {}", True),
        ("autre/A.cls", b"  GLOBAL   INTERFACE A {}", True),
        ("autre/A.cls", b"public enum A { X }", True),
        ("tex/rapport.cls", b"\\NeedsTeXFormat{LaTeX2e}\n\\ProvidesClass{rapport}\n", False),
        ("vb/Module.cls", b'VERSION 1.0 CLASS\nAttribute VB_Name = "M"\nPublic Sub Run()\n', False),
        ("autre/vide.cls", b"", False),
    ],
)  # fmt: skip
def test_reconnaissance_des_fichiers(path: str, content: bytes, expected: bool) -> None:
    parser = ApexParser()
    assert parser.handles(path) is True
    assert parser.claims(path, content) is expected


def test_une_classe_latex_n_est_pas_prise() -> None:
    raw = Raw()
    latex = b"\\NeedsTeXFormat{LaTeX2e}\n\\ProvidesClass{rapport}\n"
    result = collect(raw, {**REPO, "doc/rapport.cls": latex})
    assert result.errors == []
    assert "doc/rapport.cls" not in result.statuses


def test_parseur_choisi_comme_les_autres() -> None:
    assert "apex" in [p.id for p in code_plugins()]
    assert [p.id for p in select_code_plugins(["apex"])] == ["apex"]
    # Son motif n'est disputé avec aucun autre parseur de code.
    others = [p for p in code_plugins() if p.id != APEX_PARSER_ID]
    assert not set(ApexParser().globs()) & {g for p in others for g in p.globs()}
    assert all(conflicting_glob([APEX_PARSER_ID, p.id]) is None for p in others)
    parser = ApexParser()
    assert (parser.id, parser.label, parser.globs()) == ("apex", "Apex", ["**/*.cls"])
    assert parser.handles("force-app/main/default/classes/A.cls")
    assert not parser.handles("force-app/main/default/triggers/A.trigger")
    assert not parser.handles("force-app/main/default/classes/A.cls-meta.xml")


def test_contrat_parser_sur_le_jeu_entier() -> None:
    # Appelé d'un coup sur tous les fichiers ou fichier par fichier : mêmes objets.
    parser = ApexParser()
    together = parser.parse(APEX_CLASSES)
    apart = [
        obj for path, data in sorted(APEX_CLASSES.items()) for obj in parser.parse({path: data})
    ]
    assert sorted(together, key=lambda o: o.key) == sorted(apart, key=lambda o: o.key)
    assert len({obj.key for obj in together}) == len(together) == 13


# --- Par le collecteur : dépôt Git, base, socle --------------------------------------------


async def test_collecteur_depot_salesforce_objets_et_classes(
    setup: tuple[Any, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {path: data.decode("utf-8") for path, data in {**REPO, **_classes()}.items()}
    src, work = _make_bare_with(tmp_path, "sf", files)
    report = await _collect(collector, space, src)
    stored = await _stored(collector, space)
    # Les objets du dépôt et les classes, dans la même source.
    assert "Account.schema.yaml" in stored
    service = load_schema(stored["factureservice.schema.yaml"])
    assert service["properties"]["Client"]["$ref"] == "Account.schema.yaml"
    avoir = load_schema(stored["avoir.schema.yaml"])
    assert avoir["properties"]["payeur"]["$ref"] == "Account.schema.yaml"
    expected = {p.name: p.read_text(encoding="utf-8") for p in sorted(GOLDEN.glob("*.yaml"))}
    assert {name: stored[name] for name in expected} == expected
    # Le fichier qui ne s'analyse pas est au compte rendu, avec sa ligne.
    by_path = {f.path: f for f in report.files}
    assert by_path[CASSEE].statut == STATUT_ERREUR
    assert by_path[CASSEE].message == "syntax\nligne 2 : « ; » attendu"
    assert by_path[SERVICE].statut == STATUT_TRAITE
    # Rien ne change : rien n'est retransformé.
    second = await _collect(collector, space, src)
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)
    assert await _stored(collector, space) == stored
    # Une classe modifiée : seuls ses types.
    target = work / CONTROLLER
    target.write_text(
        target.read_text(encoding="utf-8").replace(
            "public String numero", "public String reference"
        ),
        encoding="utf-8",
    )
    _push(work)
    third = await _collect(collector, space, src)
    assert (third.added, third.modified, third.deleted) == (0, 1, 0)
    after = await _stored(collector, space)
    changed = sorted(name for name in after if after[name] != stored.get(name))
    assert changed == ["facturecontroller-demande.schema.yaml", INDEX]


def test_enum_membre_documente_sans_valeur() -> None:
    # Ticket a972e813 : Apex n'admet pas de valeur, le nom et l'ApexDoc sont collectés.
    code = "public enum Etat { /** Facture ouverte */ OUVERT, FERME }"
    schema = parse(code, f"{FOLDER}/Etat.cls")["etat"]
    assert schema["enum"] == ["OUVERT", "FERME"]
    assert schema["x-enum-members"] == [
        {"name": "OUVERT", "description": "Facture ouverte"},
        {"name": "FERME"},
    ]
