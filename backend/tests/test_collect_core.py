from __future__ import annotations

import pytest

from ossie_studio.parsers.apex import ApexParser
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    ParserError,
)
from ossie_studio.parsers.conventions import ConventionError, load_schema
from ossie_studio.parsers.csharp import CSharpParser
from ossie_studio.parsers.demo import DemoJsonSchemaParser
from ossie_studio.parsers.graphql import GraphQLParser
from ossie_studio.parsers.kotlin_java import KotlinJavaParser
from ossie_studio.parsers.python import PythonParser
from ossie_studio.parsers.typescript import TypeScriptParser
from ossie_studio.sources.collect_core import (
    CRASH_DETAIL_MAX,
    KEY_COLLISION,
    PARSER_CRASHED,
    TechManifest,
    parse_tech_manifest,
    run_collection,
)

PARSERS = (DemoJsonSchemaParser(),)


def _schema(name: str) -> bytes:
    return f'{{"title": "{name}", "type": "object"}}'.encode()


def _apply(plan, disk: dict[str, str]) -> dict[str, str]:
    """Simule l'écriture d'un plan sur le disque (raw/)."""
    disk = dict(disk)
    for dest, content in plan.writes.items():
        disk[dest] = content
    for dest in plan.deletes:
        disk.pop(dest, None)
    return disk


def test_premiere_collecte() -> None:
    files = {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    plan = run_collection(files, PARSERS, TechManifest(), {})
    assert plan.added == 2
    assert plan.unchanged == 0
    assert set(plan.writes) == {"a.schema.yaml", "b.schema.yaml"}
    assert len(plan.manifest.entries) == 2


def test_deuxieme_collecte_sans_changement() -> None:
    files = {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    second = run_collection(files, PARSERS, first.manifest, disk)
    assert second.writes == {}
    assert second.deletes == []
    assert second.unchanged == 2
    assert second.added == 0 and second.modified == 0


def test_fichier_modifie_seul_retransforme() -> None:
    files = {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    files["b.schema.json"] = b'{"title": "B2", "type": "object"}'
    second = run_collection(files, PARSERS, first.manifest, disk)
    assert set(second.writes) == {"b.schema.yaml"}
    assert second.modified == 1
    assert second.unchanged == 1


def test_fichier_supprime() -> None:
    files = {"a.schema.json": _schema("A"), "b.schema.json": _schema("B")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    del files["b.schema.json"]
    second = run_collection(files, PARSERS, first.manifest, disk)
    assert "b.schema.yaml" in second.deletes
    assert second.deleted == 1
    assert "b.schema.json" not in second.manifest.entries


def test_version_parseur_change_retransforme_tout() -> None:
    files = {"a.schema.json": _schema("A")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    stale = first.manifest
    stale.parsers = {"jsonschema-demo": "0.9"}  # ancienne version
    second = run_collection(files, PARSERS, stale, disk)
    assert set(second.writes) == {"a.schema.yaml"}  # retransformé malgré checksum identique


def test_collecte_forcee() -> None:
    files = {"a.schema.json": _schema("A")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    forced = run_collection(files, PARSERS, first.manifest, disk, force=True)
    assert set(forced.writes) == {"a.schema.yaml"}


def test_fichier_illisible_signale_et_continue() -> None:
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": b"{ pas du json"}
    plan = run_collection(files, PARSERS, TechManifest(), {})
    assert "bon.schema.yaml" in plan.writes
    assert [e.source for e in plan.errors] == ["casse.schema.json"]
    # Le fichier en erreur n'est pas enregistré (pas de checksum) → retenté ensuite.
    assert "casse.schema.json" not in plan.manifest.entries


def test_determinisme_octet_pour_octet() -> None:
    files = {"a.schema.json": _schema("A")}
    one = run_collection(files, PARSERS, TechManifest(), {})
    two = run_collection(files, PARSERS, TechManifest(), {})
    assert one.writes == two.writes


def test_manifeste_technique_roundtrip() -> None:
    files = {"a.schema.json": _schema("A")}
    plan = run_collection(files, PARSERS, TechManifest(), {}, branch="work/ventes")
    from ossie_studio.sources.collect_core import dump_tech_manifest

    reloaded = parse_tech_manifest(dump_tech_manifest(plan.manifest))
    assert reloaded.parsers == {"jsonschema-demo": "1.0"}
    assert reloaded.entries["a.schema.json"].branch == "work/ventes"
    assert reloaded.entries["a.schema.json"].destinations == ["a.schema.yaml"]


def test_manifeste_technique_ecrit_en_anglais() -> None:
    files = {"a.schema.json": _schema("A")}
    plan = run_collection(files, PARSERS, TechManifest(), {}, branch="main")
    from ossie_studio.sources.collect_core import dump_tech_manifest

    text = dump_tech_manifest(plan.manifest)
    assert text.startswith("version: 2\n")
    for key in ("parsers:", "entries:", "branch: main", "parser: jsonschema-demo"):
        assert key in text
    for french in ("parseurs:", "entrees:", "branche:", "parseur:"):
        assert french not in text


def test_manifeste_technique_version_1_relu() -> None:
    # Un `raw/` collecté avant le passage aux clés anglaises reste lisible.
    legacy = (
        "version: 1\nparseurs:\n  jsonschema-demo: '1.0'\nentrees:\n"
        "- source: a.schema.json\n  checksum: abc\n  destination: [a.schema.yaml]\n"
        "  branche: work/ventes\n  parseur: jsonschema-demo\n"
    )
    manifest = parse_tech_manifest(legacy)
    assert manifest.parsers == {"jsonschema-demo": "1.0"}
    entry = manifest.entries["a.schema.json"]
    assert (entry.checksum, entry.destinations) == ("abc", ["a.schema.yaml"])
    assert (entry.branch, entry.parser) == ("work/ventes", "jsonschema-demo")


def test_regle_d_exclusion() -> None:
    from ossie_studio.sources.collect import is_excluded

    # Nom de dossier : exclu où qu'il soit ; jamais un nom de fichier.
    assert is_excluded("src/tests/a.cs", ["tests"])
    assert not is_excluded("src/tests.cs", ["tests"])
    # Chemin depuis la racine : ce répertoire seulement, avec son contenu.
    assert is_excluded("src/App.Tests/a.cs", ["/src/App.Tests/"])
    assert not is_excluded("other/src/App.Tests/a.cs", ["src/App.Tests"])
    assert not is_excluded("src/App.TestsHelpers/a.cs", ["src/App.Tests"])
    # Motif.
    assert is_excluded("a/test/b.cs", ["**/test/**"])
    # Défauts toujours appliqués, même avec une exclusion saisie.
    assert is_excluded("node_modules/x/a.md", ["tests"])
    assert is_excluded(".git/config", None)
    assert not is_excluded("src/a.cs", ["", "  "])
    # Ticket ae2183f4 : le motif d'une exclusion reste sensible à la casse, lui.
    assert not is_excluded("a/Test/b.cs", ["**/test/**"])


# --- Ticket ae2183f4 : extension en majuscules (`Program.CS`, `x.PY`) ---------------------
#
# Les motifs des parseurs sont en minuscules et la comparaison était sensible à la casse :
# le fichier n'était remis à aucun parseur, sans avis.


def test_motif_de_parseur_compare_sans_casse() -> None:
    from ossie_studio.parsers.base import matches_globs

    assert matches_globs(["**/*.cs"], "src/Program.CS")
    assert matches_globs(["**/*.yaml"], "API.YAML")
    assert not matches_globs(["**/test/**"], "a/Test/b.cs", case_sensitive=True)
    from ossie_studio.parsers.apex import ApexParser
    from ossie_studio.parsers.graphql import GraphQLParser as Gql
    from ossie_studio.parsers.openapi import OpenApiParser

    assert ApexParser().handles("force-app/main/default/classes/Service.CLS")
    assert OpenApiParser().handles("api/API.YAML") and Gql().handles("g/Schema.GraphQL")
    assert not TypeScriptParser().handles("web/Types.D.TS")


def test_extension_en_majuscules_lue_chemin_garde_sa_casse() -> None:
    files = {
        "src/Program.CS": b"namespace N { public class Prog { public int A { get; set; } } }",
        "scripts/outil.PY": b"from dataclasses import dataclass\n\n@dataclass\nclass Outil:\n"
        b"    a: int\n",
        "web/X.Ts": b"export interface X { a: number }\n",
        "web/Types.D.TS": b"export interface Hidden { a: number }\n",
        "jvm/Y.JAVA": b"public class Y { public int a; }",
        "jvm/Z.KT": b"package p\n\ndata class Z(val a: Int)\n",
    }
    parsers = (CSharpParser(), PythonParser(), TypeScriptParser(), KotlinJavaParser())
    handled = {p: d for p, d in files.items() if any(matches_any(x, p) for x in parsers)}
    plan = run_collection(handled, parsers, TechManifest(), {})
    assert plan.errors == []
    assert plan.statuses == {p: "traité" for p in files if p != "web/Types.D.TS"}
    # Le chemin garde sa casse dans le manifeste ; l'extension ne s'invite pas dans la
    # clé de l'objet (module `scripts.outil`, `web.X`, comme en minuscules).
    assert set(plan.manifest.entries) == {p for p in files if p != "web/Types.D.TS"}
    assert {"scripts-outil-outil.schema.yaml", "web-x-x.schema.yaml"} <= set(plan.writes)
    assert {"n-prog.schema.yaml", "p-z.schema.yaml", "jvm-y.schema.yaml"} <= set(plan.writes)
    assert not any("hidden" in path for path in plan.writes)


def matches_any(parser, path: str) -> bool:  # type: ignore[no-untyped-def]
    """Le filtre de la collecte (`collect.py`) : les motifs du parseur."""
    from ossie_studio.parsers.base import matches_globs

    return matches_globs(parser.globs(), path)


# --- Bug 58995a14 : un des fichiers d'un objet réparti sur plusieurs fichiers disparaît -----
#
# Les fichiers restants qui produisaient le même objet sont relus et l'objet réécrit sans
# la part du fichier disparu ; un objet qui n'avait que ce fichier est supprimé.

CSHARP = (CSharpParser(),)
FOO = "app-foo.schema.yaml"
FOO_METHODS = "app-foo.extend.yaml"


def _partial(*members: str, extra: str = "") -> bytes:
    return f"namespace App; public partial class Foo {{ {' '.join(members)} }} {extra}".encode()


def _prop(name: str) -> str:
    return f"public int {name} {{ get; set; }}"


def _properties(disk: dict[str, str], name: str = FOO) -> set[str]:
    return set(load_schema(disk[name])["properties"])


def _twice(parsers, files: dict[str, bytes], removed: set[str]):  # type: ignore[no-untyped-def]
    """Collecte, retire `removed` des fichiers, recollecte : (2e plan, état de raw/)."""
    first = run_collection(files, parsers, TechManifest(), {})
    disk = _apply(first, {})
    rest = {path: data for path, data in files.items() if path not in removed}
    second = run_collection(rest, parsers, first.manifest, disk)
    return second, _apply(second, disk)


def test_classe_partielle_un_fichier_supprime_reecrit_l_objet() -> None:
    """Critère 1 : le cas du ticket."""
    files = {"foo1.cs": _partial(_prop("A")), "foo2.cs": _partial(_prop("B"))}
    plan, disk = _twice(CSHARP, files, {"foo2.cs"})
    assert _properties(disk) == {"A"}
    assert set(plan.writes) == {FOO} and plan.deletes == []
    assert plan.read == 1 and plan.modified == 1 and plan.deleted == 0
    assert sorted(plan.manifest.entries) == ["foo1.cs"]  # le manifeste ne cite plus foo2.cs
    assert plan.manifest.entries["foo1.cs"].destinations == [FOO]


def test_classe_partielle_dernier_fichier_supprime_supprime_le_schema() -> None:
    """Critère 2 : comportement d'avant, gardé."""
    files = {"foo1.cs": _partial(_prop("A")), "foo2.cs": _partial(_prop("B"))}
    plan, disk = _twice(CSHARP, files, {"foo1.cs", "foo2.cs"})
    assert plan.deletes == [FOO] and plan.deleted == 1
    assert FOO not in disk and plan.manifest.entries == {}


def test_classe_partielle_trois_fichiers_un_supprime() -> None:
    """Critère 3."""
    files = {
        "foo1.cs": _partial(_prop("A")),
        "foo2.cs": _partial(_prop("B")),
        "foo3.cs": _partial(_prop("C")),
    }
    plan, disk = _twice(CSHARP, files, {"foo2.cs"})
    assert _properties(disk) == {"A", "C"}
    assert plan.read == 2
    assert sorted(plan.manifest.entries) == ["foo1.cs", "foo3.cs"]


def test_fichier_supprime_objet_partage_reecrit_objet_propre_supprime() -> None:
    """Critère 4 : le fichier disparu produisait Foo (partagé) et Bar (à lui seul)."""
    files = {
        "foo1.cs": _partial(_prop("A")),
        "foo2.cs": _partial(_prop("B"), extra=f"public class Bar {{ {_prop('X')} }}"),
    }
    first = run_collection(files, CSHARP, TechManifest(), {})
    assert {FOO, "app-bar.schema.yaml"} <= set(first.writes)
    plan, disk = _twice(CSHARP, files, {"foo2.cs"})
    assert _properties(disk) == {"A"}
    assert plan.deletes == ["app-bar.schema.yaml"] and "app-bar.schema.yaml" not in disk


def test_collecte_repetee_apres_la_suppression_ne_relit_rien() -> None:
    """Critère 6 : l'incrémental est gardé une fois l'objet réécrit."""
    files = {"foo1.cs": _partial(_prop("A")), "foo2.cs": _partial(_prop("B"))}
    first = run_collection(files, CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    rest = {"foo1.cs": files["foo1.cs"]}
    second = run_collection(rest, CSHARP, first.manifest, disk)
    third = run_collection(rest, CSHARP, second.manifest, _apply(second, disk))
    assert third.writes == {} and third.deletes == []
    assert third.read == 0 and third.unchanged == 1


def test_fichier_supprime_sans_partenaire_ne_fait_rien_relire() -> None:
    """Une suppression ordinaire ne relit pas plus qu'avant : les autres fichiers ne
    partagent aucun objet avec le fichier disparu."""
    files = {
        "a.cs": b"namespace App; public class A { public int X { get; set; } }",
        "b.cs": b"namespace App; public class B { public int Y { get; set; } }",
    }
    plan, disk = _twice(CSHARP, files, {"b.cs"})
    assert plan.read == 0 and plan.writes == {}
    assert plan.deletes == ["app-b.schema.yaml"] and "app-a.schema.yaml" in disk


def test_fichier_d_extension_suit_la_meme_regle() -> None:
    """Critère 8 : les méthodes (`.extend.yaml`) sont réécrites sans la part disparue, et
    supprimées quand il n'en reste aucune."""
    files = {
        "foo1.cs": _partial(_prop("A"), "public void M1() {}"),
        "foo2.cs": _partial(_prop("B"), "public void M2() {}"),
    }
    plan, disk = _twice(CSHARP, files, {"foo2.cs"})
    assert FOO_METHODS in plan.writes
    assert [m["name"] for m in load_schema(disk[FOO_METHODS])["methods"]] == ["M1"]
    only_foo2 = {"foo1.cs": _partial(_prop("A")), "foo2.cs": _partial("public void M2() {}")}
    plan, disk = _twice(CSHARP, only_foo2, {"foo2.cs"})
    assert plan.deletes == [FOO_METHODS] and FOO_METHODS not in disk
    assert _properties(disk) == {"A"}


@pytest.mark.parametrize(
    ("parser", "files", "removed", "schema", "expected"),
    [
        # Même module : `pkg.py` et `pkg/__init__.py`.
        (
            PythonParser(),
            {"pkg.py": b"class Foo:\n    a: int\n", "pkg/__init__.py": b"class Foo:\n    b: str\n"},
            "pkg.py",
            "pkg-foo.schema.yaml",
            {"b"},
        ),
        # Même module : `foo.ts` et `foo/index.ts` (les `.d.ts` ne sont pas lus).
        (
            TypeScriptParser(),
            {
                "foo.ts": b"export interface Foo { a: number }\n",
                "foo/index.ts": b"export interface Foo { b: string }\n",
            },
            "foo.ts",
            "foo-foo.schema.yaml",
            {"b"},
        ),
        # Même paquet, deux répertoires (deux jeux de sources).
        (
            KotlinJavaParser(),
            {
                "a/Foo.kt": b"package app\nclass Foo(val a: Int)\n",
                "b/Foo.kt": b"package app\nclass Foo(val b: String)\n",
            },
            "a/Foo.kt",
            "app-foo.schema.yaml",
            {"b"},
        ),
    ],
    ids=["python", "typescript", "kotlin"],
)
def test_meme_objet_dans_deux_fichiers_autres_langages(
    parser, files: dict[str, bytes], removed: str, schema: str, expected: set[str]
) -> None:  # type: ignore[no-untyped-def]
    """Critère 7. Ces parseurs gardent la première déclaration d'un objet déclaré dans
    deux fichiers : supprimer ce fichier-là donne l'objet de l'autre fichier."""
    first = run_collection(files, (parser,), TechManifest(), {})
    assert set(load_schema(first.writes[schema])["properties"]) != expected
    plan, disk = _twice((parser,), files, {removed})
    assert _properties(disk, schema) == expected
    assert plan.read == 1


# --- Bug d9de1dd8 : une erreur inattendue d'un parseur ne touche que son groupe de fichiers ---
#
# Une exception qui n'est pas un `ParserError` (AttributeError sur un fichier tiers mal
# formé, RecursionError…) met en erreur les fichiers lus ensemble, comme un `ParserError` ;
# les autres fichiers du même parseur sont traités.

TRAP = b"PIEGE"


class _Fragile:
    """Lit comme le parseur enveloppé, sauf un lot de fichiers qui porte `PIEGE` : il
    lève alors l'exception donnée (le défaut d'un parseur sur un fichier tiers)."""

    def __init__(self, inner, exc: Exception, parser_id: str = "") -> None:  # type: ignore[no-untyped-def]
        self._inner, self._exc = inner, exc
        self.id, self.version = parser_id or inner.id, inner.version

    def handles(self, path: str) -> bool:
        return bool(self._inner.handles(path))

    def parse(self, files: dict[str, bytes]):  # type: ignore[no-untyped-def]
        if any(TRAP in data for data in files.values()):
            raise self._exc
        return self._inner.parse(files)


def _fragile_demo(exc: Exception | None = None) -> tuple[_Fragile, ...]:
    crash = exc or AttributeError("'str' object has no attribute 'get'")
    return (_Fragile(DemoJsonSchemaParser(), crash),)


def test_erreur_inattendue_du_parseur_met_en_erreur_son_seul_fichier() -> None:
    """Critère 4, première collecte : le fichier fautif est nouveau, l'exception est donc
    levée aussi par la lecture qui cherche ses destinations."""
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": TRAP}
    plan = run_collection(files, _fragile_demo(), TechManifest(), {})
    assert [(e.source, e.cause, e.detail) for e in plan.errors] == [
        ("casse.schema.json", PARSER_CRASHED, "AttributeError: 'str' object has no attribute 'get'")
    ]
    assert plan.statuses == {"bon.schema.json": STATUT_TRAITE, "casse.schema.json": STATUT_ERREUR}
    assert set(plan.writes) == {"bon.schema.yaml"} and plan.added == 1
    # Comme pour un `ParserError` : pas d'entrée, le fichier sera relu à la collecte suivante.
    assert sorted(plan.manifest.entries) == ["bon.schema.json"]


def test_erreur_inattendue_sur_un_fichier_deja_collecte_garde_son_schema() -> None:
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": _schema("Avant")}
    first = run_collection(files, _fragile_demo(), TechManifest(), {})
    disk = _apply(first, {})
    files["casse.schema.json"] = TRAP
    second = run_collection(files, _fragile_demo(), first.manifest, disk)
    assert [e.source for e in second.errors] == ["casse.schema.json"]
    assert second.writes == {} and second.deletes == [] and second.deleted == 0
    assert _apply(second, disk) == disk  # le schéma de la collecte précédente reste
    assert second.unchanged == 1 and second.statuses["bon.schema.json"] == STATUT_INCHANGE


def test_erreur_inattendue_met_en_erreur_tout_le_groupe_lu_ensemble() -> None:
    """Deux fichiers d'une même classe partielle sont lus ensemble : l'exception les met
    tous deux en erreur ; le fichier d'une autre classe, changé lui aussi, est traité.
    Sous son propre identifiant : la garde couvre les parseurs de code (ticket 5a768c0b)."""
    crash = TypeError("unhashable type: 'list'")
    parsers = (_Fragile(CSharpParser(), crash),)
    files = {
        "foo1.cs": _partial(_prop("A")),
        "foo2.cs": _partial(_prop("B")),
        "bar.cs": b"namespace App; public class Bar { public int X { get; set; } }",
    }
    first = run_collection(files, parsers, TechManifest(), {})
    disk = _apply(first, {})
    files["foo2.cs"] = _partial(_prop("B")) + b" // " + TRAP
    files["bar.cs"] = b"namespace App; public class Bar { public int Y { get; set; } }"
    second = run_collection(files, parsers, first.manifest, disk)
    assert sorted(e.source for e in second.errors) == ["foo1.cs", "foo2.cs"]
    assert {e.cause for e in second.errors} == {PARSER_CRASHED}
    assert set(second.writes) == {"app-bar.schema.yaml"} and second.deletes == []
    assert _properties(_apply(second, disk)) == {"A", "B"}  # Foo garde son dernier schéma


# Décision de Gael (ticket 5a768c0b) : les parseurs de code sont sous la garde commune.
# Les vrais parseurs, chacun avec un fichier sain et un fichier dont la lecture lève.
_CODE_PARSERS = [
    (TypeScriptParser(), "good.ts", b"export interface Good { a: number }\n", "bad.ts"),
    (KotlinJavaParser(), "Good.kt", b"package app\nclass Good(val a: Int)\n", "Bad.kt"),
    (KotlinJavaParser(), "Good.java", b"package app;\npublic class Good { public int a; }\n",
     "Bad.java"),
    (CSharpParser(), "Good.cs", b"namespace App; public class Good { public int A {get;set;} }",
     "Bad.cs"),
    (PythonParser(), "good.py", b"class Good:\n    a: int\n", "bad.py"),
    (ApexParser(), "Good.cls", b"public class Good { public Integer a; }\n", "Bad.cls"),
]
_CODE_IDS = ["typescript", "kotlin", "java", "csharp", "python", "apex"]


def _code_files(good: str, data: bytes, bad: str) -> dict[str, bytes]:
    return {good: data, bad: data.replace(b"Good", b"Bad")}


@pytest.mark.parametrize(("parser", "good", "data", "bad"), _CODE_PARSERS, ids=_CODE_IDS)
@pytest.mark.parametrize("already_collected", [False, True], ids=["nouveau", "deja-collecte"])
def test_parseur_de_code_erreur_inattendue_met_le_fichier_en_erreur_le_reste_est_collecte(
    parser, good: str, data: bytes, bad: str, already_collected: bool
) -> None:  # type: ignore[no-untyped-def]
    """Que l'exception soit levée à la recherche des destinations (fichier nouveau) ou à
    la lecture du groupe (fichier déjà collecté) : le fichier est en `parser_crashed`, le
    fichier sain est traité, rien ne remonte. Avant, toute la collecte échouait."""
    parsers = (_Fragile(parser, TypeError("unhashable type: 'list'")),)
    files = _code_files(good, data, bad)
    previous, disk = TechManifest(), {}
    if already_collected:
        first = run_collection(files, parsers, previous, disk)
        assert first.errors == []
        previous, disk = first.manifest, _apply(first, disk)
        files[good] = data + b"\n"  # relu lui aussi
    files[bad] += b"\n// " + TRAP
    plan = run_collection(files, parsers, previous, disk)
    assert [(e.source, e.cause) for e in plan.errors] == [(bad, PARSER_CRASHED)]
    assert plan.errors[0].detail == "TypeError: unhashable type: 'list'"
    assert plan.statuses == {good: STATUT_TRAITE, bad: STATUT_ERREUR}
    assert plan.writes and all("bad" not in dest for dest in plan.writes)
    if already_collected:  # l'objet du fichier en erreur garde son dernier schéma
        assert plan.deletes == [] and plan.manifest.entries[bad].checksum == ""


@pytest.mark.parametrize(("parser", "good", "data", "bad"), _CODE_PARSERS, ids=_CODE_IDS)
def test_parseur_de_code_convention_error_levee_par_parse_met_le_fichier_en_erreur(
    parser, good: str, data: bytes, bad: str
) -> None:  # type: ignore[no-untyped-def]
    """Critère 4 du ticket 5a768c0b : une `ConventionError` levée par `parse` (fonctions
    sans nom, par exemple) est dite comme à la validation, `convention:<règle>`."""
    parsers = (_Fragile(parser, ConventionError("functions_invalid", "methods/0/name")),)
    files = _code_files(good, data, bad)
    files[bad] += b"\n// " + TRAP
    plan = run_collection(files, parsers, TechManifest(), {})
    assert [(e.source, e.cause, e.detail) for e in plan.errors] == [
        (bad, "convention:functions_invalid", "methods/0/name")
    ]
    assert plan.statuses[good] == STATUT_TRAITE and plan.writes


def test_parseur_de_code_erreur_inattendue_pile_au_journal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La ligne d'erreur ne masque pas le défaut du parseur : sa pile est au journal."""
    from ossie_studio.sources import collect_core

    events: list[tuple[str, dict[str, object]]] = []

    class _Spy:
        def error(self, event: str, **kw: object) -> None:
            events.append((event, kw))

    monkeypatch.setattr(collect_core, "log", _Spy())
    parser, good, data, bad = _CODE_PARSERS[0]
    files = _code_files(good, data, bad)
    files[bad] += b"\n// " + TRAP
    run_collection(files, (_Fragile(parser, KeyError("x")),), TechManifest(), {})
    assert [name for name, _ in events] == ["parser_crashed"]
    crash = events[0][1]
    assert (crash["parser"], crash["files"], crash["error_type"]) == (
        "typescript",
        [bad],
        "KeyError",
    )
    assert str(crash["traceback"]).startswith("Traceback")


def test_erreur_inattendue_du_validateur_met_le_fichier_en_erreur(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le validateur des conventions peut lever lui aussi (ticket 65d21f93) : même forme."""
    from ossie_studio.sources import collect_core

    def validate(schema: dict[str, object]) -> None:
        if schema.get("title") == "Casse":
            raise AttributeError("'list' object has no attribute 'values'")

    monkeypatch.setattr(collect_core, "validate_schema", validate)
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": _schema("Casse")}
    plan = run_collection(files, PARSERS, TechManifest(), {})
    assert [(e.source, e.cause) for e in plan.errors] == [("casse.schema.json", PARSER_CRASHED)]
    assert set(plan.writes) == {"bon.schema.yaml"}


def test_convention_error_levee_par_le_parseur_est_dite_comme_a_la_validation() -> None:
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": TRAP}
    parsers = _fragile_demo(ConventionError("missing_id", "Order"))
    plan = run_collection(files, parsers, TechManifest(), {})
    assert [(e.source, e.cause, e.detail) for e in plan.errors] == [
        ("casse.schema.json", "convention:missing_id", "Order")
    ]
    assert set(plan.writes) == {"bon.schema.yaml"}


class _ErrorSpy:
    """Espion de journal, indépendant de la configuration structlog (comme test_teams)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def error(self, event: str, **kw: object) -> None:
        self.events.append((event, kw))


def test_erreur_inattendue_est_journalisee_avec_le_parseur_les_fichiers_et_la_pile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 3 : la ligne d'erreur du compte rendu ne remplace pas la trace du défaut."""
    spy = _ErrorSpy()
    monkeypatch.setattr("ossie_studio.sources.collect_core.log", spy)
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": TRAP}
    parsers = _fragile_demo(RecursionError("maximum recursion depth"))
    run_collection(files, parsers, TechManifest(), {})
    # Une fois par groupe : la lecture qui cherche les destinations ne journalise pas.
    assert [name for name, _ in spy.events] == ["parser_crashed"]
    crash = spy.events[0][1]
    assert crash["parser"] == "jsonschema-demo" and crash["files"] == ["casse.schema.json"]
    assert crash["error_type"] == "RecursionError"
    assert crash["error"] == "maximum recursion depth"
    trace = str(crash["traceback"])
    assert trace.startswith("Traceback") and "in parse" in trace


def test_detail_d_une_erreur_inattendue_est_borne() -> None:
    """Le message d'une exception peut recopier un fichier entier : le compte rendu et la
    table de travail n'en gardent que le début, le journal garde tout."""
    files = {"casse.schema.json": TRAP}
    plan = run_collection(files, _fragile_demo(KeyError("x" * 5000)), TechManifest(), {})
    detail = plan.errors[0].detail
    assert detail.startswith("KeyError: 'xxx") and detail.endswith("…")
    assert len(detail) == CRASH_DETAIL_MAX


# --- Bug dc828bc7 : un fichier porte des parts de plusieurs classes partielles ---------------
#
# Chaque classe est reconstruite à partir de TOUS ses fichiers, quels que soient l'ordre
# des fichiers et ceux qui ont changé : les fichiers reliés de proche en proche par une
# classe commune sont lus ensemble, pas seulement ceux à un saut du fichier modifié.


def _part(namespace: str, name: str, *members: str) -> str:
    return f"public partial class {name} {{ {' '.join(members)} }}"


def _cs(namespace: str, *classes: str) -> bytes:
    return f"namespace {namespace}; {' '.join(classes)}".encode()


def _shop() -> dict[str, bytes]:
    """Cas A du ticket : un fichier généré déclare trois classes, complétées ailleurs."""
    return {
        "Model/Entities.Generated.cs": _cs(
            "Shop",
            _part("Shop", "Customer", _prop("Id")),
            _part("Shop", "Order", _prop("Id")),
            _part("Shop", "Product", _prop("Id")),
        ),
        "Model/Customer.cs": _cs("Shop", _part("Shop", "Customer", _prop("DisplayName"))),
        "Model/Order.cs": _cs("Shop", _part("Shop", "Order", _prop("Total"))),
        "Model/Product.cs": _cs("Shop", _part("Shop", "Product", _prop("Label"))),
    }


def _chain(a: str = "FromA", b1: str = "FromB1", b2: str = "FromB2", c: str = "FromC"):  # type: ignore[no-untyped-def]
    """Cas B du ticket : A — Customer — B — Order — C."""
    return {
        "A.cs": _cs("N", _part("N", "Customer", _prop(a))),
        "B.cs": _cs("N", _part("N", "Customer", _prop(b1)), _part("N", "Order", _prop(b2))),
        "C.cs": _cs("N", _part("N", "Order", _prop(c))),
    }


def _shop_properties(disk: dict[str, str]) -> dict[str, set[str]]:
    return {name: _properties(disk, name) for name in sorted(disk) if name.endswith(".schema.yaml")}


SHOP_COMPLETE = {
    "shop-customer.schema.yaml": {"Id", "DisplayName"},
    "shop-order.schema.yaml": {"Id", "Total"},
    "shop-product.schema.yaml": {"Id", "Label"},
}


def test_fichier_commun_a_plusieurs_classes_partielles_premiere_collecte_et_forcee() -> None:
    """Critère 1."""
    files = _shop()
    first = run_collection(files, CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    assert _shop_properties(disk) == SHOP_COMPLETE
    assert first.errors == [] and first.added == 3
    forced = run_collection(files, CSHARP, first.manifest, disk, force=True)
    assert _apply(forced, disk) == disk  # octet pour octet
    assert forced.modified == 0 and forced.deletes == []


def test_classes_partielles_en_chaine_un_seul_fichier_modifie() -> None:
    """Critère 2 : modifier A.cs seul ne fait rien perdre à la classe de B.cs et C.cs."""
    first = run_collection(_chain(), CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    assert _properties(disk, "n-customer.schema.yaml") == {"FromA", "FromB1"}
    second = run_collection(_chain(a="FromA2"), CSHARP, first.manifest, disk)
    disk = _apply(second, disk)
    assert _properties(disk, "n-order.schema.yaml") == {"FromB2", "FromC"}
    assert _properties(disk, "n-customer.schema.yaml") == {"FromA2", "FromB1"}


@pytest.mark.parametrize(
    "changed",
    [{"a": "X"}, {"b1": "X"}, {"b2": "X"}, {"c": "X"}],
    ids=["A.cs", "B.cs-customer", "B.cs-order", "C.cs"],
)
def test_classes_partielles_meme_resultat_quel_que_soit_le_fichier_modifie(
    changed: dict[str, str],
) -> None:
    """Critère 3 : la collecte incrémentale, la collecte forcée et une collecte neuve des
    mêmes fichiers donnent le même raw, octet pour octet."""
    first = run_collection(_chain(), CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    files = _chain(**changed)
    fresh = _apply(run_collection(files, CSHARP, TechManifest(), {}), {})
    incremental = run_collection(files, CSHARP, first.manifest, disk)
    assert _apply(incremental, disk) == fresh
    forced = run_collection(files, CSHARP, first.manifest, disk, force=True)
    assert _apply(forced, disk) == fresh


def test_classes_partielles_suppression_d_une_part_ne_touche_pas_les_autres_classes() -> None:
    """Critère 4, première moitié : `Model/Order.cs` supprimé."""
    files = _shop()
    plan, disk = _twice(CSHARP, files, {"Model/Order.cs"})
    before = _apply(run_collection(files, CSHARP, TechManifest(), {}), {})
    assert _properties(disk, "shop-order.schema.yaml") == {"Id"}
    for untouched in ("shop-customer.schema.yaml", "shop-product.schema.yaml"):
        assert disk[untouched] == before[untouched]
    assert plan.deletes == [] and plan.modified == 1


def test_classes_partielles_suppression_du_fichier_commun() -> None:
    """Critère 4, seconde moitié : sans le fichier généré, chaque classe garde sa seule
    propriété propre."""
    _plan, disk = _twice(CSHARP, _shop(), {"Model/Entities.Generated.cs"})
    assert _shop_properties(disk) == {
        "shop-customer.schema.yaml": {"DisplayName"},
        "shop-order.schema.yaml": {"Total"},
        "shop-product.schema.yaml": {"Label"},
    }


def test_classes_partielles_en_chaine_fichier_supprime_au_bout() -> None:
    """Le calcul des fichiers disparus suit la même règle. A.cs supprimé, B.cs est relu
    avec C.cs (classe Order) ; C.cs porte aussi une part d'Invoice, dont l'autre part est
    dans D.cs, à deux sauts de B.cs : Invoice ne doit pas perdre la part de D.cs."""
    files = _chain()
    files["C.cs"] = _cs(
        "N", _part("N", "Order", _prop("FromC")), _part("N", "Invoice", _prop("FromC2"))
    )
    files["D.cs"] = _cs("N", _part("N", "Invoice", _prop("FromD")))
    _plan, disk = _twice(CSHARP, files, {"A.cs"})
    assert _properties(disk, "n-customer.schema.yaml") == {"FromB1"}
    assert _properties(disk, "n-order.schema.yaml") == {"FromB2", "FromC"}
    assert _properties(disk, "n-invoice.schema.yaml") == {"FromC2", "FromD"}


def test_classes_partielles_les_methodes_suivent_la_meme_regle() -> None:
    """Critère 5 : les `.extend.yaml` portent les méthodes de toutes les parts."""
    files = {
        "Gen.cs": _cs(
            "Shop",
            _part("Shop", "Customer", "public void G1() {}"),
            _part("Shop", "Order", "public void G2() {}"),
        ),
        "Customer.cs": _cs("Shop", _part("Shop", "Customer", "public void C1() {}")),
        "Order.cs": _cs("Shop", _part("Shop", "Order", "public void O1() {}")),
    }
    disk = _apply(run_collection(files, CSHARP, TechManifest(), {}), {})

    def methods(name: str) -> set[str]:
        return {m["name"] for m in load_schema(disk[name])["methods"]}

    assert methods("shop-customer.extend.yaml") == {"G1", "C1"}
    assert methods("shop-order.extend.yaml") == {"G2", "O1"}


def test_classes_partielles_fichier_illisible_garde_tous_les_schemas() -> None:
    """Critère 6 : les fichiers lus ensemble sont en erreur, aucun schéma n'est effacé."""
    files = _shop()
    parsers = (_Fragile(CSharpParser(), ParserError("syntax", "ligne 1")),)
    first = run_collection(files, parsers, TechManifest(), {})
    disk = _apply(first, {})
    files["Model/Customer.cs"] += b" // " + TRAP
    second = run_collection(files, parsers, first.manifest, disk)
    assert sorted(e.source for e in second.errors) == sorted(files)
    assert {(e.cause, e.detail) for e in second.errors} == {("syntax", "ligne 1")}
    assert second.writes == {} and second.deletes == []
    assert _shop_properties(_apply(second, disk)) == SHOP_COMPLETE


def test_classes_partielles_recollecte_sans_changement_ne_relit_rien() -> None:
    """Les groupes ne rendent pas « à relire » des fichiers inchangés."""
    files = _shop()
    first = run_collection(files, CSHARP, TechManifest(), {})
    again = run_collection(files, CSHARP, first.manifest, _apply(first, {}))
    assert again.read == 0 and again.unchanged == 4
    assert again.writes == {} and again.deletes == []


def test_classes_sans_part_commune_restent_lues_separement() -> None:
    """Le regroupement ne s'étend qu'aux fichiers reliés par une classe : modifier un
    fichier ne fait pas relire ceux d'une classe sans rapport (collecte incrémentale)."""
    files = {**_shop(), "Other.cs": _cs("Shop", f"public class Other {{ {_prop('Z')} }}")}
    first = run_collection(files, CSHARP, TechManifest(), {})
    files["Other.cs"] = _cs("Shop", f"public class Other {{ {_prop('Y')} }}")
    second = run_collection(files, CSHARP, first.manifest, _apply(first, {}))
    assert second.read == 1 and set(second.writes) == {"shop-other.schema.yaml"}


# --- Tickets 9b0ebec0 et 37a9e957 : deux objets distincts pour une même clé ------------------
#
# Deux noms qui donnent la même clé (« URL » et « Url », `Foo_Bar` et `Foo.Bar`) visaient le
# même fichier raw : le dernier écrasait l'autre, sans rien dire. La collecte les met en
# erreur tous les deux, nomme les deux objets et n'écrit rien pour leurs fichiers.

FOO_BAR = "app-foo-bar.schema.yaml"
# `App.Foo_Bar` et `App.Foo.Bar` : deux classes, une seule clé `app-foo-bar`.
_UNDERSCORE = b"namespace App; public class Foo_Bar { public int A { get; set; } }"
_OTHER = b"namespace App.Foo; public class Other { public int X { get; set; } }"
_NESTED = _OTHER + b" public class Bar { public int B { get; set; } }"


def _errors(plan) -> dict[str, tuple[str, str]]:  # type: ignore[no-untyped-def]
    return {e.source: (e.cause, e.detail) for e in plan.errors}


def test_deux_objets_de_meme_cle_sont_en_erreur_et_aucun_n_est_ecrit() -> None:
    """Deux fichiers lus à la même collecte, un objet chacun, même clé (`url`) : les deux
    en erreur, le détail cite les deux objets ; le troisième fichier est écrit."""
    files = {
        "URL.schema.json": _schema("URL"),
        "Url.schema.json": _schema("Url"),
        "ok.schema.json": _schema("Ok"),
    }
    plan = run_collection(files, PARSERS, TechManifest(), {})
    assert set(plan.writes) == {"ok.schema.yaml"}
    detail = "url.schema.yaml: URL (URL.schema.json), Url (Url.schema.json)"
    assert _errors(plan) == {
        "URL.schema.json": (KEY_COLLISION, detail),
        "Url.schema.json": (KEY_COLLISION, detail),
    }
    assert plan.statuses == {
        "URL.schema.json": STATUT_ERREUR,
        "Url.schema.json": STATUT_ERREUR,
        "ok.schema.json": STATUT_TRAITE,
    }
    # Hors du manifeste, comme tout fichier en erreur : relus à la collecte suivante.
    assert sorted(plan.manifest.entries) == ["ok.schema.json"]
    assert (plan.added, plan.modified, plan.deleted) == (1, 0, 0)


def test_collision_toujours_signalee_tant_qu_elle_dure() -> None:
    files = {"URL.schema.json": _schema("URL"), "Url.schema.json": _schema("Url")}
    first = run_collection(files, PARSERS, TechManifest(), {})
    second = run_collection(files, PARSERS, first.manifest, _apply(first, {}))
    assert set(_errors(second)) == {"URL.schema.json", "Url.schema.json"}
    assert second.writes == {}


def test_collision_entre_un_fichier_modifie_et_un_fichier_inchange() -> None:
    """Le fichier modifié produit maintenant un objet de la clé d'un objet d'un fichier
    inchangé : les deux fichiers sont relus ensemble et mis en erreur ; l'objet déjà
    écrit n'est pas écrasé."""
    files = {"a.cs": _UNDERSCORE, "b.cs": _OTHER}
    first = run_collection(files, CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    assert first.errors == [] and _properties(disk, FOO_BAR) == {"A"}

    second = run_collection({**files, "b.cs": _NESTED}, CSHARP, first.manifest, disk)
    errors = _errors(second)
    assert set(errors) == {"a.cs", "b.cs"}
    assert {cause for cause, _detail in errors.values()} == {KEY_COLLISION}
    assert errors["a.cs"][1] == f"{FOO_BAR}: Bar (b.cs), Foo_Bar (a.cs)"
    assert second.writes == {} and second.deletes == []
    assert _properties(_apply(second, disk), FOO_BAR) == {"A"}


def test_collision_levee_les_objets_sont_de_nouveau_ecrits() -> None:
    files = {"a.cs": _UNDERSCORE, "b.cs": _NESTED}
    first = run_collection(files, CSHARP, TechManifest(), {})
    assert set(_errors(first)) == {"a.cs", "b.cs"} and first.writes == {}
    second = run_collection({**files, "b.cs": _OTHER}, CSHARP, first.manifest, {})
    assert second.errors == []
    assert set(second.writes) == {FOO_BAR, "app-foo-other.schema.yaml"}
    assert sorted(second.manifest.entries) == ["a.cs", "b.cs"]


def test_parts_d_un_meme_objet_ne_sont_pas_une_collision() -> None:
    """Une classe partielle sur deux fichiers est un seul objet, de même nom qualifié :
    pas d'erreur. Et une part ajoutée dans un fichier déjà connu rejoint l'objet, au
    lieu de le remplacer (les fichiers qui visent le même objet sont relus ensemble)."""
    other = f"public class Other {{ {_prop('X')} }}"
    files = {"foo1.cs": _partial(_prop("A")), "other.cs": f"namespace App; {other}".encode()}
    first = run_collection(files, CSHARP, TechManifest(), {})
    disk = _apply(first, {})
    assert first.errors == [] and _properties(disk) == {"A"}
    grown = {**files, "other.cs": _partial(_prop("B"), extra=other)}
    second = run_collection(grown, CSHARP, first.manifest, disk)
    assert second.errors == []
    assert _properties(_apply(second, disk)) == {"A", "B"}
    assert second.manifest.entries["foo1.cs"].destinations == [FOO]
    assert FOO in second.manifest.entries["other.cs"].destinations


def test_collision_java_classe_imbriquee_et_classe_d_un_paquet() -> None:
    """Le cas Java du ticket 9b0ebec0 : la classe `Item` du paquet `com.acme.order` et la
    classe imbriquée `Item` de `com.acme.Order` ont la même clé `com-acme-order-item`.
    Les deux fichiers sont en erreur, nommés par le détail ; `Order` lui-même, produit
    par un fichier en erreur, n'est pas écrit non plus (rien d'un groupe en erreur)."""
    files = {
        "src/com/acme/order/Item.java": (
            b"package com.acme.order;\npublic class Item { public int a; }\n"
        ),
        "src/com/acme/Order.java": (
            b"package com.acme;\n"
            b"public class Order { public int x; public static class Item { public int b; } }\n"
        ),
    }
    plan = run_collection(files, (KotlinJavaParser(),), TechManifest(), {})
    detail = (
        "com-acme-order-item.schema.yaml: Item (src/com/acme/Order.java), "
        "Item (src/com/acme/order/Item.java)"
    )
    assert _errors(plan) == {path: (KEY_COLLISION, detail) for path in files}
    assert plan.writes == {}


# --- Contrats OpenAPI mal formés (bugs 4bda1580 et 65d21f93) ---------------------------
#
# Un contrat écrit à la main peut porter une forme que les lecteurs du raw ne savent pas
# lire : le fichier est en erreur `convention:shape_invalid` (le mot-clé en détail), rien
# n'en est écrit, et l'autre contrat de la source est collecté.

_GOOD_CONTRACT = (
    b"openapi: 3.0.0\ninfo: {title: B, version: '1'}\npaths: {}\n"
    b"components:\n  schemas:\n    Ok:\n      type: object\n"
    b"      properties:\n        a: {type: string}\n"
)


def _contract(schema: str) -> bytes:
    head = "openapi: 3.0.0\ninfo: {title: T, version: '1'}\npaths: {}\ncomponents:\n"
    return f"{head}  schemas:\n    Order:\n{schema}".encode()


def _collect_contracts(bad: bytes):  # type: ignore[no-untyped-def]
    from ossie_studio.parsers.openapi import OpenApiParser

    files = {"api/openapi.yaml": bad, "api/autre.yaml": _GOOD_CONTRACT}
    return run_collection(files, (OpenApiParser(),), TechManifest(), {})


@pytest.mark.parametrize(
    "required", ["true", "3", "[{a: 1}]", "id"], ids=["bool", "nombre", "dicts", "texte"]
)
def test_contrat_required_racine_mal_forme_en_erreur_l_autre_collecte(required: str) -> None:
    schema = f"      type: object\n      required: {required}\n"
    plan = _collect_contracts(_contract(schema + "      properties:\n        id: {type: string}\n"))
    assert _errors(plan) == {"api/openapi.yaml": ("convention:shape_invalid", "required")}
    assert [k for k in plan.writes if k.endswith(".schema.yaml")] == ["api-autre-1-ok.schema.yaml"]


def test_contrat_min_items_non_numerique_en_erreur_l_autre_collecte() -> None:
    lines = "        lignes:\n          type: array\n          minItems: plusieurs\n"
    items = "          items: {$ref: '#/components/schemas/Ok'}\n"
    head = "      type: object\n      properties:\n"
    plan = _collect_contracts(_contract(head + lines + items) + b"    Ok: {type: object}\n")
    assert _errors(plan) == {"api/openapi.yaml": ("convention:shape_invalid", "minItems")}
    assert [k for k in plan.writes if k.endswith(".schema.yaml")] == ["api-autre-1-ok.schema.yaml"]


@pytest.mark.parametrize(
    ("schema", "key"),
    [
        ("      type: object\n      properties: [id, name]\n", "properties"),
        ("      type: object\n      properties: id\n", "properties"),
        ("      allOf: {a: {type: string}}\n", "allOf"),
        ("      oneOf: x\n", "oneOf"),
    ],
    ids=["properties-liste", "properties-texte", "allof-dict", "oneof-texte"],
)
def test_contrat_cle_de_schema_mal_formee_en_erreur_l_autre_collecte(schema: str, key: str) -> None:
    """Bug 65d21f93 : la cause nomme la forme fautive (et non `parser_crashed`, défaut
    du parseur), l'autre contrat de la source est collecté."""
    plan = _collect_contracts(_contract(schema))
    assert _errors(plan) == {"api/openapi.yaml": ("convention:shape_invalid", key)}
    assert [k for k in plan.writes if k.endswith(".schema.yaml")] == ["api-autre-1-ok.schema.yaml"]


@pytest.mark.parametrize("parser_id", ["apex", "csharp", "kotlin-java", "python", "typescript"])
def test_parseur_de_code_schema_mal_forme_est_une_erreur_de_fichier(parser_id: str) -> None:
    """Une forme refusée par le validateur est une `ConventionError` de validation,
    rattrapée pour tous les parseurs. Avant, l'`AttributeError` du validateur arrêtait
    la collecte."""
    parsers = (_Fragile(DemoJsonSchemaParser(), AssertionError(), parser_id=parser_id),)
    files = {"bon.schema.json": _schema("Bon"), "casse.schema.json": b'{"properties": ["a"]}'}
    plan = run_collection(files, parsers, TechManifest(), {})
    assert _errors(plan) == {"casse.schema.json": ("convention:shape_invalid", "properties")}
    assert set(plan.writes) == {"bon.schema.yaml"}


# Ticket 5b034905 : un fichier en erreur perdait son entrée de manifeste ; ses objets,
# gardés dans raw, n'étaient plus jamais retirés (fichier supprimé ou objet ôté ensuite).
_GQL = "api/schema.graphql"
_GQL_GOOD = b"type User { id: ID! name: String }\ntype Order { id: ID! }"
_GQL_BAD = b"type User { id: ID! name: String \ntype Order { id: ID! }"
_USER = "api-schema-graphql-user.schema.yaml"
_ORDER = "api-schema-graphql-order.schema.yaml"


def _gql_in_error():  # type: ignore[no-untyped-def]
    parsers = (GraphQLParser(),)
    first = run_collection({_GQL: _GQL_GOOD}, parsers, TechManifest(), {})
    disk = _apply(first, {})
    second = run_collection({_GQL: _GQL_BAD}, parsers, first.manifest, disk)
    return parsers, second, _apply(second, disk)


def test_fichier_en_erreur_garde_son_entree_et_ses_objets() -> None:
    _, second, disk = _gql_in_error()
    assert _errors(second) == {_GQL: ("syntax", _errors(second)[_GQL][1])}
    assert {_USER, _ORDER} <= set(disk) and second.deletes == []
    assert second.manifest.entries[_GQL].destinations == [_ORDER, _USER]


def test_fichier_en_erreur_puis_supprime_objets_retires() -> None:
    parsers, second, disk = _gql_in_error()
    third = run_collection({}, parsers, second.manifest, disk)
    assert sorted(third.deletes) == [_ORDER, _USER]
    assert third.deleted == 2


def test_fichier_en_erreur_puis_corrige_objet_ote_retire() -> None:
    parsers, second, disk = _gql_in_error()
    fixed = {_GQL: b"type User { id: ID! name: String }"}
    third = run_collection(fixed, parsers, second.manifest, disk)
    assert third.deletes == [_ORDER]
    assert _USER in third.writes


def test_fichier_toujours_en_erreur_relu_et_signale() -> None:
    parsers, second, disk = _gql_in_error()
    third = run_collection({_GQL: _GQL_BAD}, parsers, second.manifest, disk)
    assert _GQL in _errors(third) and third.statuses[_GQL] == "erreur"
    assert third.deletes == [] and third.manifest.entries[_GQL].destinations == [_ORDER, _USER]


def test_fichier_refuse_par_le_validateur_garde_son_entree() -> None:
    first = run_collection({"a.schema.json": _schema("A")}, PARSERS, TechManifest(), {})
    disk = _apply(first, {})
    refused = {"a.schema.json": b'{"properties": ["a"]}'}
    second = run_collection(refused, PARSERS, first.manifest, disk)
    assert _errors(second)["a.schema.json"][0] == "convention:shape_invalid"
    assert second.manifest.entries["a.schema.json"].destinations == ["a.schema.yaml"]
    third = run_collection({}, PARSERS, second.manifest, _apply(second, disk))
    assert third.deletes == ["a.schema.yaml"]
