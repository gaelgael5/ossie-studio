from __future__ import annotations

import pytest

from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.csharp import CSharpParser
from ossie_studio.parsers.demo import DemoJsonSchemaParser
from ossie_studio.parsers.kotlin_java import KotlinJavaParser
from ossie_studio.parsers.python import PythonParser
from ossie_studio.parsers.typescript import TypeScriptParser
from ossie_studio.sources.collect_core import (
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
