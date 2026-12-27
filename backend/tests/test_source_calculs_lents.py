"""Ticket 4c75c5fa (B1 à B6, epic 0dcc66bc) : un petit fichier poussé dans un dépôt suivi,
ou un texte saisi, occupait tout le serveur pendant des secondes ou des minutes. Six calculs
étaient restés hors de `linear_re` (suite des tickets e4b892f0 et 046c2bf1) ; chacun est
maintenant fait en un temps proportionnel à la taille de l'entrée, avec le même résultat
qu'avant sur une entrée ordinaire.

Trois familles de tests :
- les entrées du ticket, lues en moins d'une seconde. Chacune est gardée petite : sans la
  correction, le cas dure quelques secondes et échoue sur sa limite de temps, il ne fige pas
  la suite ;
- les cas limites : entrée vide, entrée ordinaire, lettres accentuées et espace insécable
  (RE2 ne les lit pas comme `re` sans `text_classes`) ;
- le même résultat qu'avant : les anciens motifs sont gardés ici comme référence, et
  comparés aux nouveaux sur des textes tirés au sort (les mêmes à chaque lancement).
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Sequence
from typing import Any

import pytest
import sqlglot
from sqlglot import exp

from ossie_studio.definitions import matching
from ossie_studio.definitions.matching import markdown_texts
from ossie_studio.parsers import (
    csharp_entrypoints,
    plantuml,
    py_entrypoints,
    sqlserver_project,
    ts_entrypoints,
)
from ossie_studio.parsers import markdown as markdown_parser
from ossie_studio.parsers.base import PluginResult
from ossie_studio.parsers.csharp import _constants_index
from ossie_studio.parsers.csharp_entrypoints import MAX_VALUE_LENGTH, ConstantTable
from ossie_studio.parsers.diagrams import KIND_ER
from ossie_studio.parsers.markdown import analyze_markdown
from ossie_studio.parsers.plantuml import read_plantuml
from ossie_studio.parsers.sqlserver_project import (
    _handle_table,
    _is_constraint_toggle,
    _raw_type,
    _reference_target,
    sqlproj_includes,
)
from ossie_studio.parsers.tsql_routines import is_routine
from ossie_studio.sources import contract_links, jvm_modules, python_modules
from ossie_studio.sources.contract_links import route_key
from ossie_studio.sources.jvm_modules import read_jvm_projects
from ossie_studio.sources.python_modules import read_python_projects
from tests.test_collecte_fichiers_pieges import _fast
from tests.test_sqlserver_project import _PROJ, _run, _schemas

# =============================================================================================
# Les entrées du ticket, en moins d'une seconde
# =============================================================================================


def _comments(count: int) -> str:
    return "".join(
        f"/* 2019-01-{i:02d}  Acme  changement {i:<3}            */\n" for i in range(1, count + 1)
    )


def test_b1_lot_sql_precede_de_commentaires() -> None:
    batch = _comments(22) + "CREATE TABLE dbo.Client (Id INT NOT NULL);\n"
    assert len(batch) < 1200
    assert _fast(lambda: is_routine(batch)) is False


def _sqlproj(*includes: str) -> str:
    items = "".join(f'<Build Include="{include}" />' for include in includes)
    return f"<Project><ItemGroup>{items}</ItemGroup></Project>"


def test_b2_include_a_dossiers_repetes() -> None:
    project = _sqlproj("**\\" * 10 + "x.sql")
    deep = "d/" * 24 + "T.sql"
    assert _fast(lambda: sqlproj_includes(project, "", {deep})) == set()


def test_b3_long_mot_dans_un_bloc_de_code() -> None:
    text = "# Doc\n\n```\nA" + "a" * 20_000 + "_\n```\n"
    entry = _fast(lambda: analyze_markdown("docs/a.md", text, "0"))
    assert (entry.title, entry.mentions) == ("Doc", [])


def test_b4_lignes_vides_d_un_settings_gradle() -> None:
    settings = "\n" * 40_000 + "rootProject.name = 'boutique'\n"
    files = {"settings.gradle": settings.encode(), "build.gradle": b""}
    assert list(_fast(lambda: read_jvm_projects(files))) == ["build.gradle"]


@pytest.mark.parametrize(
    ("settings", "build"),
    [
        ("project(':a').projectDir=" + " " * 20_000 + "!\n", ""),
        ("project(':a').projectDir = new File(" * 12_000, ""),
        ("", "id" + " " * 20_000 + "\n"),
    ],
    ids=["dossier-espaces", "dossier-sans-virgule", "plugin-espaces"],
)
def test_b4_autres_motifs_des_scripts_gradle(settings: str, build: str) -> None:
    """Critère 2 : les autres motifs de `jvm_modules` passent le même examen."""
    files = {"settings.gradle": settings.encode(), "build.gradle": build.encode()}
    _fast(lambda: read_jvm_projects(files))


def _constant_chain(levels: int, width: int) -> str:
    """Chaque constante cite `width` fois la précédente : sa valeur est `width` fois plus
    longue à chaque niveau."""
    lines = ["namespace Acme;", "public static class K {", '    public const string A0 = "x";']
    for level in range(1, levels + 1):
        cited = " + ".join([f"A{level - 1}"] * width)
        lines.append(f"    public const string A{level} = {cited};")
    lines += [
        "}",
        "[ApiController]",
        f"[Route(K.A{levels})]",
        "public class BooksController : ControllerBase {",
        "    [HttpGet] public IActionResult Get() => Ok();",
        "}",
    ]
    return "\n".join(lines)


def test_b5_constantes_qui_se_citent_dix_fois() -> None:
    code = _constant_chain(7, 10)
    assert len(code.encode()) < 800
    run = _fast(lambda: _constants_index(None, {"K.cs": code.encode()}, {"K.cs": "1"}, False))
    table = ConstantTable(run.constants)
    # Mille caractères se lisent encore ; dix mille dépassent le plafond : non résolue.
    assert table.value("Acme.K.A3") == "x" * 1000
    assert [table.value(f"Acme.K.A{level}") for level in (4, 5, 6, 7)] == [None] * 4


def test_b6_longue_suite_d_accents_graves() -> None:
    text = "x " + "`" * 4_000 + " " + "a " * 20_000
    assert len(_fast(lambda: markdown_texts(text))) == 1


# --- Autres motifs du même défaut, trouvés par l'examen du critère 4 ------------------------

_FOREIGN_KEY = (
    "CREATE TABLE dbo.Commande (Id INT NOT NULL, ClientId INT, "
    "CONSTRAINT FK_c FOREIGN KEY (ClientId) REFERENCES [" + "(" * 40_000 + "]);"
)
_PYPROJECT = '[project]\nname = "boutique"\nrequires-python = ">=' + "1" * 60_000 + '"\n'

_OTHER_SLOW: dict[str, Callable[[], Any]] = {
    "plantuml-entite": lambda: read_plantuml(
        "docs/a.puml", "@startuml\nentity" + " " * 80_000 + "x\n@enduml\n"
    ),
    "route-typescript": lambda: ts_entrypoints.normalize(":a(" * 50_000),
    "route-flask": lambda: py_entrypoints.normalize("<a(" * 15_000),
    "convertisseurs-flask": lambda: py_entrypoints.converters("<a(" * 15_000),
    "parametres-route-csharp": lambda: csharp_entrypoints.route_parameters("{a" * 50_000),
    "parametres-facultatifs-csharp": lambda: csharp_entrypoints.optional_route_parameters(
        "{" * 30_000
    ),
    "contrainte-sql": lambda: _is_constraint_toggle(
        exp.Command(this="ALTER", expression="TABLE t CHECK CONSTRAINT a" + " " * 30_000 + "x")
    ),
    "cle-etrangere-sql": lambda: _reference_target(
        sqlglot.parse_one(_FOREIGN_KEY, dialect="tsql").find(exp.Reference)
    ),
    "version-python": lambda: read_python_projects({"pyproject.toml": _PYPROJECT.encode()}),
    "route-de-contrat": lambda: route_key("{" * 100_000),
}


@pytest.mark.parametrize("case", sorted(_OTHER_SLOW))
def test_autres_motifs_lents_du_perimetre(case: str) -> None:
    _fast(_OTHER_SLOW[case])


# =============================================================================================
# Cas limites : vide, ordinaire, lettres accentuées
# =============================================================================================


@pytest.mark.parametrize(
    ("batch", "expected"),
    [
        ("", False),
        ("CREATE PROCEDURE dbo.Facturer AS SELECT 1;", True),
        ("create or alter function dbo.Total() returns int as begin return 1 end", True),
        ("-- en-tête\n/* auteur : é */\n  CREATE PROC dbo.p AS SELECT 1", True),
        ("CREATE PROC", True),
        ("CREATE TABLE dbo.Client (Id INT NOT NULL);", False),
        ("/* CREATE PROCEDURE */ SELECT 1", False),
        ("CREATE FUNCTIONS", False),
        # Espace insécable entre les mots-clés : une espace pour `re`, pas pour RE2 seul.
        ("CREATE\u00a0PROCEDURE dbo.p AS SELECT 1", True),
        # Lettre accentuée collée au mot-clé : le mot continue, ce n'est pas `PROC`.
        ("CREATE PROCÉDURE dbo.p", False),
    ],
)
def test_b1_cas_limites(batch: str, expected: bool) -> None:
    assert is_routine(batch) is expected


_SQL_FILES = {
    "db/Tables/Client.sql",
    "db/Tables/Archive/Vieux.sql",
    "db/Vues/V.sql",
    "db/Données/2024/élèves.sql",
    "autre/X.sql",
}


@pytest.mark.parametrize(
    ("includes", "expected"),
    [
        ((), []),
        (("",), []),
        (("Tables\\*.sql",), ["db/Tables/Client.sql"]),
        (("Tables\\**",), ["db/Tables/Archive/Vieux.sql", "db/Tables/Client.sql"]),
        (("TABLES\\client.SQL",), ["db/Tables/Client.sql"]),
        (("Vues\\V.sql;Tables\\Cl*.sql",), ["db/Tables/Client.sql", "db/Vues/V.sql"]),
        (("**\\**\\V.sql",), ["db/Vues/V.sql"]),
        (("Tables\\[a].sql",), []),
        # Sans casse, lettres accentuées comprises.
        (("données\\**\\Élève?.sql",), ["db/Données/2024/élèves.sql"]),
        (
            ("**\\*.sql",),
            [
                "db/Données/2024/élèves.sql",
                "db/Tables/Archive/Vieux.sql",
                "db/Tables/Client.sql",
                "db/Vues/V.sql",
            ],
        ),
    ],
)
def test_b2_cas_limites(includes: tuple[str, ...], expected: list[str]) -> None:
    assert sorted(sqlproj_includes(_sqlproj(*includes), "db", _SQL_FILES)) == expected


def test_b2_nom_de_fichier_hors_utf8() -> None:
    """Un nom de fichier que le disque ne donne pas en UTF-8 ne fait pas échouer la lecture
    du projet, et se compare à lui-même."""
    odd = "db/Tables/Caf\udce9.sql"
    files = {odd, "db/Tables/Client.sql"}
    assert sqlproj_includes(_sqlproj("Tables\\*.sql"), "db", files) == files
    assert sqlproj_includes(_sqlproj("Tables\\Caf?.sql"), "db", files) == {odd}
    assert sqlserver_project._match_include("db/Tables/Caf\udce9.*", files) == {odd}


_MARKDOWN_DOC = """# Facturation

La classe `Facture` et `LigneDeCommande`.

```csharp
var f = new Facture(client, API, ligne2);
LigneDeCommande l; Élément e; FactureÉmise x; Ma_Classe y; X1y z;
```
"""


@pytest.mark.parametrize(
    ("text", "title", "mentions"),
    [
        ("", "a.md", []),
        ("# Titre\n", "Titre", []),
        ("```\n```\n", "a.md", []),
        # `Élément` et `FactureÉmise` ne sont pas des noms en PascalCase, `Ma_Classe` non plus.
        (_MARKDOWN_DOC, "Facturation", ["Facture", "LigneDeCommande", "X1y"]),
    ],
)
def test_b3_cas_limites(text: str, title: str, mentions: list[str]) -> None:
    entry = analyze_markdown("docs/a.md", text, "0")
    assert (entry.title, entry.mentions) == (title, mentions)


def _projects(files: dict[str, str]) -> dict[str, tuple[str, str, str, list[str], list[str]]]:
    read = read_jvm_projects({path: text.encode() for path, text in files.items()})
    return {
        path: (p.name, p.nature, p.language, p.targets, sorted(p.references))
        for path, p in read.items()
    }


def test_b4_script_vide() -> None:
    assert _projects({"settings.gradle": "", "build.gradle": ""}) == {
        "build.gradle": ("root", "library", "java", [], [])
    }


def test_b4_projet_ordinaire() -> None:
    files = {
        "settings.gradle": (
            "rootProject.name = 'boutique'\n"
            "include ':app', ':lib'\n"
            "include(':outils')\n"
            "includeBuild 'ailleurs'\n"
            "project(':outils').projectDir = new File(rootDir, 'commun/outils')\n"
        ),
        "build.gradle": "",
        "app/build.gradle": (
            "plugins { id 'org.springframework.boot' version '3.2.0' }\n"
            "dependencies { implementation project(':lib')\n"
            " implementation 'org.springframework.boot:spring-boot-starter-web' }\n"
            "java { toolchain { languageVersion = JavaLanguageVersion.of(17) } }\n"
        ),
        "lib/build.gradle.kts": 'plugins { kotlin("jvm") }\nkotlin { jvmToolchain(21) }\n',
        "commun/outils/build.gradle": "// rien\n",
    }
    assert _projects(files) == {
        "app/build.gradle": ("app", "web", "java", ["java17"], ["lib/build.gradle.kts"]),
        "lib/build.gradle.kts": ("lib", "library", "kotlin", ["java21"], []),
        "commun/outils/build.gradle": ("outils", "library", "java", [], []),
    }


def test_b4_lettres_accentuees_et_espace_insecable() -> None:
    """`includé` n'est pas `include` (la lettre accentuée continue le mot) ; une espace
    insécable après `include` en est une ; `٣` est un chiffre."""
    files = {
        "settings.gradle": (
            "rootProject.name = 'librairie'\n"
            "include ':app', ':données'\n"
            "includé ':faux'\n"
            "include\u00a0':espace'\n"
        ),
        "build.gradle": "",
        "app/build.gradle": (
            "dependencies { implementation project(':données')\n"
            " implementation project(':faux')\n implementation project(':espace') }\n"
            "sourceCompatibility = '1٣'\n"
        ),
        "données/build.gradle": "// café\n",
        "faux/build.gradle": "",
        "espace/build.gradle": "",
    }
    assert _projects(files)["app/build.gradle"] == (
        "app",
        "library",
        "java",
        ["java1٣"],
        ["données/build.gradle", "espace/build.gradle"],
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", []),
        ("Le client paie sa **commande**.", ["Le client paie sa commande."]),
        (
            "# Élèves\n\nUn élève `inscrit` suit un [cours](https://example.org/cours) ; voir "
            "<https://example.org> ou http://example.com/a(b).\n\n```sql\nSELECT 1\n```\n\n"
            "- la facture\u00a0émise ``a ` b`` reste\n",
            [
                "# Élèves",
                "Un élève",
                "suit un",
                "; voir",
                "ou",
                "(b).",
                "- la facture\u00a0émise",
                "reste",
            ],
        ),
        ("~~~\ncode jamais refermé\ntexte", []),
        # Une lettre accentuée avant `http` continue le mot : ce n'est pas une adresse.
        ("éhttp://example.org/a b", ["éhttp://example.org/a b"]),
    ],
)
def test_b6_cas_limites(text: str, expected: list[str]) -> None:
    assert markdown_texts(text) == expected


# =============================================================================================
# B5 : chaque constante calculée une fois, longueur plafonnée, cycle non résolu
# =============================================================================================


class _CountedPart(dict[str, str]):
    """Un morceau de texte qui compte ses lectures."""

    reads = 0

    def __getitem__(self, key: str) -> str:
        type(self).reads += 1
        return super().__getitem__(key)


def test_b5_chaque_constante_est_calculee_une_fois() -> None:
    _CountedPart.reads = 0
    constants: dict[str, list[dict[str, str]]] = {"Acme.K.A0": [_CountedPart(lit="x")]}
    for level in range(1, 4):
        constants[f"Acme.K.A{level}"] = [{"ref": f"A{level - 1}"}] * 10
    table = ConstantTable(constants)
    assert table.value("Acme.K.A3") == "x" * 1000
    assert table.evaluate([{"ref": "K.A3"}, {"ref": "K.A2"}], "Acme") == "x" * 1100
    assert table.value("Acme.K.A1") == "x" * 10
    # La valeur écrite de `A0` n'a été lue qu'une fois, quel que soit le nombre de citations.
    assert _CountedPart.reads == 1


def test_b5_valeur_trop_longue_non_resolue() -> None:
    table = ConstantTable(
        {
            "Acme.K.Juste": [{"lit": "x" * MAX_VALUE_LENGTH}],
            "Acme.K.Trop": [{"lit": "x" * (MAX_VALUE_LENGTH + 1)}],
            "Acme.K.Double": [{"ref": "Juste"}, {"ref": "Juste"}],
            "Acme.K.Suite": [{"ref": "Trop"}, {"lit": "/"}],
            "Acme.K.Courte": [{"lit": "ok"}],
        }
    )
    assert table.value("Acme.K.Juste") == "x" * MAX_VALUE_LENGTH
    assert table.value("Acme.K.Trop") is None
    assert table.value("Acme.K.Double") is None
    assert table.value("Acme.K.Suite") is None
    assert table.value("Acme.K.Courte") == "ok"
    assert table.evaluate([{"ref": "K.Juste"}], "Acme") == "x" * MAX_VALUE_LENGTH
    assert table.evaluate([{"ref": "K.Juste"}, {"lit": "!"}], "Acme") is None
    assert table.resolve("K.Trop", "Acme") is None


def test_b5_cycle_non_resolu() -> None:
    table = ConstantTable(
        {
            "Acme.K.A": [{"ref": "B"}],
            "Acme.K.B": [{"lit": "/"}, {"ref": "A"}, {"ref": "A"}],
            "Acme.K.Seule": [{"ref": "Seule"}, {"ref": "Seule"}],
            "Acme.K.Suite": [{"ref": "A"}, {"lit": "!"}],
            "Acme.K.Autre": [{"lit": "ok"}],
        }
    )
    values = _fast(lambda: {name: table.value(name) for name in sorted(table.names())})
    assert values == {
        "Acme.K.A": None,
        "Acme.K.B": None,
        "Acme.K.Seule": None,
        "Acme.K.Suite": None,
        "Acme.K.Autre": "ok",
    }
    assert table.evaluate([{"ref": "K.A"}], "Acme") is None


@pytest.mark.parametrize(("hops", "resolved"), [(1, True), (16, True), (17, False), (40, False)])
def test_b5_profondeur_inchangee(hops: int, resolved: bool) -> None:
    """Une valeur se lit à travers seize constantes, pas dix-sept : comme avant."""
    constants: dict[str, list[dict[str, str]]] = {"Acme.K.A0": [{"lit": "x"}]}
    for level in range(1, hops + 1):
        constants[f"Acme.K.A{level}"] = [{"ref": f"A{level - 1}"}, {"lit": "/"}]
    table = ConstantTable(constants)
    expected = "x" + "/" * hops if resolved else None
    assert table.value(f"Acme.K.A{hops}") == expected
    assert table.evaluate([{"ref": f"K.A{hops}"}], "Acme") == expected
    assert table.value("Acme.K.A16") == ("x" + "/" * 16 if hops >= 16 else None)


def test_b5_resolution_ordinaire_inchangee() -> None:
    constants = {
        "Acme.Web.Roles.Admin": [{"lit": "admin"}],
        "Acme.Web.Roles.Lecteur": [{"lit": "lecteur"}],
        "Acme.Web.Roles.Tous": [{"ref": "Admin"}, {"lit": ","}, {"ref": "Roles.Lecteur"}],
        "Acme.Web.Routes.Version": [{"lit": "v1"}],
        "Acme.Web.Routes.Base": [{"lit": "api/"}, {"ref": "Version"}],
        "Globex.Routes.Version": [{"lit": "v2"}],
        "Acme.Api.Livres": [{"ref": "Routes.Base"}, {"lit": "/livres"}],
        "Initech.K.Version": [{"ref": "Routes.Version"}],
        "Initech.K.Inconnue": [{"ref": "Absente"}, {"lit": "x"}],
        "Initech.K.Vide": [],
    }
    table = ConstantTable(constants)
    assert {name: table.value(name) for name in constants} == {
        "Acme.Web.Roles.Admin": "admin",
        "Acme.Web.Roles.Lecteur": "lecteur",
        "Acme.Web.Roles.Tous": "admin,lecteur",
        "Acme.Web.Routes.Version": "v1",
        "Acme.Web.Routes.Base": "api/v1",
        "Globex.Routes.Version": "v2",
        "Acme.Api.Livres": "api/v1/livres",
        # Deux constantes de même fin de nom et de valeurs différentes : on ne devine pas.
        "Initech.K.Version": None,
        "Initech.K.Inconnue": None,
        "Initech.K.Vide": "",
    }
    assert table.evaluate([{"ref": "Roles.Tous"}], "Acme.Web.Livres") == "admin,lecteur"
    assert table.evaluate([{"lit": "/"}, {"ref": "Base"}], "Acme.Web.Routes") == "/api/v1"
    assert table.evaluate([{"ref": "Routes.Version"}], "Globex.Api") == "v2"
    assert table.evaluate([{"ref": "Routes.Version"}], "Initech") is None
    assert table.evaluate([{"ref": "Admin"}], "") is None
    assert table.evaluate(None, "Acme") is None
    assert table.evaluate([], "Acme") == ""
    assert table.value("Acme.Absente") is None


def test_b5_resultat_independant_de_l_ordre() -> None:
    constants = {
        "Acme.K.C": [{"ref": "B"}, {"lit": "c"}],
        "Acme.K.B": [{"ref": "A"}, {"lit": "b"}],
        "Acme.K.A": [{"lit": "a"}],
        "Globex.K.A": [{"ref": "Acme.K.C"}],
    }
    forward = ConstantTable(constants)
    backward = ConstantTable(dict(reversed(list(constants.items()))))
    assert {name: forward.value(name) for name in constants} == {
        "Acme.K.C": "abc",
        "Acme.K.B": "ab",
        "Acme.K.A": "a",
        "Globex.K.A": "abc",
    }
    assert all(forward.value(name) == backward.value(name) for name in constants)


# =============================================================================================
# Le même résultat qu'avant : les anciens motifs, gardés ici comme référence
# =============================================================================================

# Caractères que RE2 seul ne lit pas comme `re` : lettres accentuées, espaces et chiffres hors
# ASCII, séparateurs de ligne.
_ODD = ["é", "É", "\u00a0", "\u2028", "٣", "²", "_", "ß", "\x1c", "\v", "\r", "中"]


def _texts(alphabet: Sequence[str], count: int = 1500, longest: int = 14) -> list[str]:
    """Des textes tirés au sort dans un alphabet : les mêmes à chaque lancement."""
    rng = random.Random(len(alphabet))  # noqa: S311 — tirage rejouable, pas un secret
    words = [*alphabet, *_ODD]
    return [
        "".join(rng.choice(words) for _ in range(rng.randint(0, longest))) for _ in range(count)
    ]


def _same(old: Callable[[str], Any], new: Callable[[str], Any], texts: Sequence[str]) -> None:
    different = [text for text in texts if old(text) != new(text)]
    assert not different, f"{len(different)} écarts, dont {different[0]!r}"


_OLD_START = re.compile(
    r"\s*(?:(?:--[^\n]*\n|/\*.*?\*/)\s*)*CREATE\s+(?:OR\s+ALTER\s+)?(?:PROC|PROCEDURE|FUNCTION)\b",
    re.IGNORECASE | re.DOTALL,
)
_SQL_WORDS = [
    "/*",
    "*/",
    "--",
    "\n",
    " ",
    "\t",
    "CREATE",
    "create",
    "OR",
    "ALTER",
    "PROC",
    "PROCEDURE",
    "FUNCTION",
    "function",
    "TABLE",
    "x",
    "1",
    "(",
]


def test_b1_meme_resultat_qu_avant() -> None:
    _same(lambda text: _OLD_START.match(text) is not None, is_routine, _texts(_SQL_WORDS))


def _old_match_include(pattern: str, all_sql: set[str]) -> set[str]:
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    tokens = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
    compiled = re.compile("".join(parts.get(t, re.escape(t)) for t in tokens), re.IGNORECASE)
    return {p for p in all_sql if compiled.fullmatch(p)}


def test_b2_meme_resultat_qu_avant() -> None:
    globs = ["**/", "**", "*", "?", "/", "a", "b", "A", ".sql", ".", " ", "[", "(", "+", "$"]
    names = ["a", "b", "A", "/", ".sql", "x.sql", " ", "[", "(", "+", "$", "ss", "\udce9", "\n"]
    paths = _texts(names, count=40, longest=8)
    for pattern in _texts([*globs, "\udce9"], count=600, longest=8):
        if any(token in pattern for token in "*?"):
            files = set(paths)
            assert sqlserver_project._match_include(pattern, files) == _old_match_include(
                pattern, files
            ), pattern


_OLD_PASCAL = re.compile(r"\b([A-Z][a-zA-Z0-9]*[a-z][a-zA-Z0-9]*)\b")
_CODE_WORDS = ["Facture", "LigneDeCommande2", "API", "A", "a", "Ab", "aB", " ", "\n", ".", "1"]
_CODE_WORDS += ["Élément", "Ma_Classe", "X1y", "(", "Aé", "éA", "B2", "`"]


def test_b3_meme_resultat_qu_avant() -> None:
    def new(block: str) -> set[str]:
        words = markdown_parser._WORD.findall(block)
        return {word for word in words if markdown_parser._is_pascal(word)}

    _same(lambda block: set(_OLD_PASCAL.findall(block)), new, _texts(_CODE_WORDS))


_GRADLE_WORDS = [
    "include",
    "includeBuild",
    "include ",
    "':a'",
    '":b:c"',
    ",",
    " ",
    "  ",
    "\n",
    "\t",
    "//",
    "project(",
    ")",
    ".projectDir",
    "=",
    "new File(",
    "file(",
    "rootDir",
    "projects.",
    "a.b",
    "id",
    "id(",
    "'org.springframework.boot'",
    '"kotlin-jvm"',
    "kotlin(",
    "apply plugin:",
    "'spring-boot'",
    "plugins.spring-boot",
    "plugins.kotlin",
    "org.jetbrains.kotlin",
    "spring-boot-starter-web",
    "spring-boot-starter-webflux",
    "x",
    "1",
    "path:",
    "(",
    "sourceCompatibility = ",
    "JavaVersion.VERSION_1_8",
    "'17'",
    "1.8",
    "jvmToolchain(21)",
    "JavaLanguageVersion.of(",
    "17",
    "jvmTarget = ",
    "JvmTarget.JVM_17",
    ":",
    ".",
    "ID",
    "Kotlin(",
]
# Les motifs de `jvm_modules` tels qu'ils étaient, et la lecture qu'en fait le module.
_OLD_GRADLE: dict[str, tuple[re.Pattern[str], Callable[[Any, str], Any]]] = {
    "_QUOTED": (re.compile(r"""["']([^"']+)["']"""), lambda p, t: p.findall(t)),
    "_INCLUDE": (
        re.compile(r"^\s*include\b(.*)$", re.MULTILINE),
        lambda p, t: [m.group(1) for m in p.finditer(t)],
    ),
    "_PROJECT_DIR": (
        re.compile(
            r"""project\(\s*["'](:[^"']*)["']\s*\)\s*\.projectDir\s*=\s*"""
            r"""(?:new\s+File\([^,]+,\s*)?(?:file\()?\s*["']([^"']+)["']"""
        ),
        lambda p, t: [(m.group(1), m.group(2)) for m in p.finditer(t)],
    ),
    "_PROJECT_DEP": (
        re.compile(r"""project\(\s*(?:path\s*[:=]\s*)?["'](:[^"']*)["']"""),
        lambda p, t: p.findall(t),
    ),
    "_ACCESSOR": (re.compile(r"\bprojects\.([A-Za-z0-9_.]+)"), lambda p, t: p.findall(t)),
    "_BOOT_PLUGIN": (
        re.compile(
            r"""(?:id\s*\(?\s*["']org\.springframework\.boot["']|apply\s+plugin\s*:\s*["']"""
            r"""(?:org\.springframework\.boot|spring-boot)["']|plugins\.spring[._-]?boot)""",
            re.IGNORECASE,
        ),
        lambda p, t: p.search(t) is not None,
    ),
    "_KOTLIN_PLUGIN": (
        re.compile(
            r"""(?:\bkotlin\s*\(\s*["']|org\.jetbrains\.kotlin|id\s*\(?\s*["']kotlin-"""
            r"""|plugins\.kotlin)""",
            re.IGNORECASE,
        ),
        lambda p, t: p.search(t) is not None,
    ),
    "_WEB": (
        re.compile(r"spring-boot-starter-web(?:flux)?\b"),
        lambda p, t: p.search(t) is not None,
    ),
    "_LINE_COMMENT": (re.compile(r"(?m)(^|\s)//.*$"), lambda p, t: p.sub(r"\1", t)),
    "_PATH_SEPARATOR": (re.compile(r"[:.]"), lambda p, t: p.split(t)),
    "_NOT_KEY_CHAR": (re.compile(r"[^a-z0-9]"), lambda p, t: p.sub("", t)),
}
_OLD_GRADLE_TARGETS = (
    r"JavaLanguageVersion\.of\(\s*(\d+)\s*\)",
    r"jvmToolchain\(\s*(\d+)\s*\)",
    r"(?:source|target)Compatibility\s*=\s*JavaVersion\.VERSION_(?:1_)?(\d+)",
    r"""(?:source|target)Compatibility\s*=\s*["']?(?:1\.)?(\d+)["']?""",
    r"JvmTarget\.JVM_(?:1_)?(\d+)",
    r"""jvmTarget\s*(?:=|\.set\()\s*["'](?:1\.)?(\d+)["']""",
)


@pytest.mark.parametrize("name", sorted(_OLD_GRADLE))
def test_b4_meme_resultat_qu_avant(name: str) -> None:
    old, read = _OLD_GRADLE[name]
    new = getattr(jvm_modules, name)
    _same(lambda text: read(old, text), lambda text: read(new, text), _texts(_GRADLE_WORDS))


def test_b4_versions_cibles_comme_avant() -> None:
    assert len(jvm_modules._GRADLE_TARGETS) == len(_OLD_GRADLE_TARGETS)
    for pattern, new in zip(_OLD_GRADLE_TARGETS, jvm_modules._GRADLE_TARGETS, strict=True):
        old = re.compile(pattern)
        _same(old.findall, new.findall, _texts(_GRADLE_WORDS))


def test_b4_artefact_web_comme_avant() -> None:
    """Un `pom.xml` nomme l'artefact entier : la comparaison exacte remplace `fullmatch`."""
    old = re.compile(r"spring-boot-starter-web(?:flux)?\b")
    names = ["spring-boot-starter-web", "spring-boot-starter-webflux", "flux", "-", "x", " "]
    _same(
        lambda text: old.fullmatch(text) is not None,
        lambda text: text in jvm_modules._WEB_ARTIFACTS,
        _texts(names, longest=3),
    )


_OLD_SKIPPED = re.compile(
    r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^[ ]{0,3}(?P=fence)[`~]*[ \t]*$"
    r"|^[ ]{0,3}(?:`{3,}|~{3,}).*\Z"
    r"|(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)"
    r"|!?\[[^\]\n]*\]\([^)\n]*\)"
    r"|<[a-zA-Z][a-zA-Z0-9+.-]*:[^>\s]*>"
    r"|\b(?:https?|ftp|mailto):[^\s<>()]+",
    re.MULTILINE | re.DOTALL,
)
_MARKDOWN_WORDS: tuple[list[str], ...] = (
    ["`", "``", "```", "````", "~~~", "~~~~", "\n", "\n", " ", "  ", "    ", "\t", "a", "x y"],
    ["`", "`", "``", "```", "\n", "\n\n", " \n", "\n \t\n", " ", "a", "b", "~"],
    ["[", "]", "(", ")", "!", "![", "](", "\n", " ", "a", "`", "<", ">"],
    ["<", ">", "a:", "http:", "https://", "ftp:", "mailto:", "x", ".", "/", " ", "\n", "(", ")"],
    ["`", "```", "~~~", "\n", " ", "[", "]", "(", ")", "!", "<", ">", "http://a", "a:", "\n\n"],
)
_MARKDOWN_EXAMPLES = [
    "",
    "texte simple",
    "```\ncode\n```\naprès",
    "`````\ncode\n```\nfermé par moins d'accents graves",
    "~~~\ncode\n~~~~~ \nsuite",
    "```\njamais refermé",
    "    ```\npas un bloc : quatre espaces\n```",
    "un `extrait`, un ``extrait ` double``, un ``reste ` seul",
    "`sur\ndeux lignes` mais `pas\n\naprès une ligne vide`",
    "[lien](https://example.org) ![image](a.png) [sans](fin",
    "<https://example.org> <mailto:a@example.org> <pas une adresse>",
    "voir http://example.com/a(b) et éhttp://example.com",
    "x `a\n```\nb` y",
]


def _old_skipped(text: str) -> list[tuple[int, int]]:
    return [found.span() for found in _OLD_SKIPPED.finditer(text)]


@pytest.mark.parametrize(
    "words", _MARKDOWN_WORDS, ids=["blocs", "extraits", "liens", "adresses", "tout"]
)
def test_b6_memes_morceaux_qu_avant(words: list[str]) -> None:
    texts = [*_MARKDOWN_EXAMPLES, *_texts(words, count=4000, longest=26)]
    _same(_old_skipped, lambda text: matching._Skipped(text).spans(), texts)


# --- Les autres motifs récrits ---------------------------------------------------------------

_ROUTE_WORDS = ["{", "}", "*", "**", "id", "_a", "1", ":", "guid", "?", "=", "/", "api", " ", "\n"]
_ROUTE_WORDS += ["{id}", "{id?}", "{*chemin}", "{a=1}", "(", ")", "<", ">", "<int:id>", ":id", "\\"]
_OLD_ROUTE_PARAM = re.compile(r"\{\*{0,2}([A-Za-z_]\w*)[^}]*\}")
_OLD_ROUTE_TOKEN = re.compile(r"\{([^}]*)\}")
_OLD_TS_PARAM = re.compile(r":(\w+)(?:\([^)]*\))?\??")
_OLD_FLASK_PARAM = re.compile(r"<(?:([\w]+)(?:\([^)>]*\))?:)?(\w+)>")
_OLD_CONTRACT_PARAM = re.compile(r"\{[^}]*\}")
_OLD_PYTHON = re.compile(r"(\d+\.\d+)")
_OLD_COLUMN_LIST = re.compile(r"\(([^)]*)\)")
_OLD_ENTITY = re.compile(r"^entity\s+.*\{\s*$", re.I)
_OLD_SQL_NAME = r"""(?:\[[^\]]*\]|"[^"]*"|[\w@#$]+)"""
_OLD_CONSTRAINT_TOGGLE = re.compile(
    rf"^\s*TABLE\s+{_OLD_SQL_NAME}(?:\s*\.\s*{_OLD_SQL_NAME})*\s+(?:WITH\s+(?:NO)?CHECK\s+)?"
    rf"(?:NO)?CHECK\s+CONSTRAINT\s+(?:ALL|{_OLD_SQL_NAME}(?:\s*,\s*{_OLD_SQL_NAME})*)\s*;?\s*$",
    re.IGNORECASE,
)


def _old_optional_route_parameters(route: str) -> set[str]:
    out: set[str] = set()
    for token in _OLD_ROUTE_TOKEN.findall(route):
        match = re.match(r"\*{0,2}([A-Za-z_]\w*)", token)
        if match and (token.endswith("?") or "=" in token):
            out.add(match.group(1))
    return out


def _group(found: Any) -> str | None:
    return found.group(1) if found else None


_TOGGLE_WORDS = ["TABLE", "table", " ", "\t", "\n", "t", "[a b]", '"c"', ".", ",", "WITH", ";"]
_TOGGLE_WORDS += ["NOCHECK", "CHECK", "check", "CONSTRAINT", "ALL", "all", "x", "@#$"]
_VERSION_WORDS = ["3", ".", "11", ">=", "<", ",", " ", "x", "3.12", "\n"]
_ENTITY_WORDS = ["entity", "Entity", "ENTITY", " ", "  ", "\t", "{", "}", "Client", "as", "x"]

_REWRITTEN: dict[str, tuple[list[str], Callable[[str], Any], Callable[[str], Any]]] = {
    "parametres-route-csharp": (
        _ROUTE_WORDS,
        lambda text: set(_OLD_ROUTE_PARAM.findall(text)),
        csharp_entrypoints.route_parameters,
    ),
    "parametres-facultatifs-csharp": (
        _ROUTE_WORDS,
        _old_optional_route_parameters,
        csharp_entrypoints.optional_route_parameters,
    ),
    "route-typescript": (
        _ROUTE_WORDS,
        lambda text: _OLD_TS_PARAM.sub(r"{\1}", text),
        ts_entrypoints.normalize,
    ),
    "route-flask": (
        _ROUTE_WORDS,
        lambda text: _OLD_FLASK_PARAM.sub(r"{\2}", text),
        py_entrypoints.normalize,
    ),
    "convertisseurs-flask": (
        _ROUTE_WORDS,
        lambda text: {m.group(2): m.group(1) or "string" for m in _OLD_FLASK_PARAM.finditer(text)},
        py_entrypoints.converters,
    ),
    "route-de-contrat": (
        _ROUTE_WORDS,
        lambda text: (
            _OLD_CONTRACT_PARAM.sub("{}", text),
            _OLD_CONTRACT_PARAM.search(text) is not None,
        ),
        lambda text: (
            contract_links._PARAM.sub("{}", text),
            contract_links._PARAM.search(text) is not None,
        ),
    ),
    "version-python": (
        _VERSION_WORDS,
        lambda text: _group(_OLD_PYTHON.search(text)),
        lambda text: _group(python_modules._PYTHON.search(text)),
    ),
    "colonnes-sql": (
        _ROUTE_WORDS,
        lambda text: _group(_OLD_COLUMN_LIST.search(text)),
        lambda text: _group(sqlserver_project._COLUMN_LIST.search(text)),
    ),
    "contrainte-sql": (
        _TOGGLE_WORDS,
        lambda text: _OLD_CONSTRAINT_TOGGLE.match(text) is not None,
        lambda text: _is_constraint_toggle(exp.Command(this="ALTER", expression=text)),
    ),
    "plantuml-entite": (
        _ENTITY_WORDS,
        lambda text: _OLD_ENTITY.match(text) is not None,
        lambda text: (
            next(p for p, kind in plantuml._UML_RULES if kind == KIND_ER).match(text) is not None
        ),
    ),
}


@pytest.mark.parametrize("case", sorted(_REWRITTEN))
def test_autres_motifs_meme_resultat_qu_avant(case: str) -> None:
    words, old, new = _REWRITTEN[case]
    _same(old, new, _texts(words))


def test_contrainte_sql_reconnue_comme_avant() -> None:
    """Des ordres bien formés, que le tirage au sort ne produit presque jamais."""
    orders = [
        "TABLE dbo.Commande CHECK CONSTRAINT ALL",
        "table [dbo] . [Ligne de commande] with nocheck check constraint FK_a , [FK b];\n",
        'TABLE "Élève" NOCHECK CONSTRAINT FK_é\u00a0;',
        "TABLE dbo.Commande CHECK CONSTRAINT ALL x",
        "TABLE dbo.Commande ADD CONSTRAINT FK_a FOREIGN KEY (a) REFERENCES b (c)",
    ]
    old = [_OLD_CONSTRAINT_TOGGLE.match(order) is not None for order in orders]
    new = [_is_constraint_toggle(exp.Command(this="ALTER", expression=o)) for o in orders]
    assert new == old == [True, True, True, False, False]


# =============================================================================================
# Ticket 7161fe54 (B1-bis) : les types tels qu'écrits d'un lot SQL, lus en une fois
# =============================================================================================
# `_raw_type` cherchait le nom de chaque colonne dans tout le lot, depuis le début : le temps
# croissait comme le carré du nombre de colonnes du lot. Le type est maintenant lu juste
# après le nom, à la position donnée par sqlglot (ticket 286b7d33, corrigé ensemble).


def _wide_table(columns: int) -> str:
    body = ",\n".join(f"  [Colonne{i}] decimal(10, 2) NOT NULL" for i in range(columns))
    return f"CREATE TABLE dbo.Grande (\n{body}\n);\n"


def _tables_in_one_batch(tables: int, columns: int) -> str:
    return "".join(
        f"CREATE TABLE dbo.Table{t} (\n"
        + ",\n".join(f"  [T{t}Colonne{i}] nvarchar(max) NULL" for i in range(columns))
        + "\n);\n"
        for t in range(tables)
    )


def _read(sql: str) -> PluginResult:
    return _run({"db/db.sqlproj": _PROJ, "db/Lot.sql": sql})


def _column_types(result: PluginResult) -> dict[str, str]:
    """Le type écrit de chaque colonne, rendu par le parseur complet (`x-db-type`)."""
    return {
        name: prop.get("x-db-type", "")
        for path, schema in _schemas(result).items()
        if not path.startswith("module-")
        for name, prop in schema["properties"].items()
    }


def test_b1bis_table_de_2000_colonnes() -> None:
    sql = _wide_table(2_000)
    assert len(sql) > 80_000
    types = _column_types(_fast(lambda: _read(sql)))
    assert len(types) == 2_000 and set(types.values()) == {"decimal(10, 2)"}


def test_b1bis_25_tables_de_80_colonnes_dans_un_lot() -> None:
    sql = _tables_in_one_batch(25, 80)
    assert len(sql) > 70_000 and "GO" not in sql
    types = _column_types(_fast(lambda: _read(sql)))
    assert len(types) == 2_000 and set(types.values()) == {"nvarchar(max)"}


def test_b1bis_40_tables_de_100_colonnes_dans_un_lot() -> None:
    """L'entrée du ticket : le résultat, sans limite de temps (la lecture complète par
    sqlglot y prend déjà une demi-seconde sur une machine chargée)."""
    types = _column_types(_read(_tables_in_one_batch(40, 100)))
    assert len(types) == 4_000 and set(types.values()) == {"nvarchar(max)"}


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("CREATE TABLE dbo.Une ([Seule] bit);", {"Seule": "bit"}),
        (
            "CREATE TABLE dbo.Livre ([ Titre du livre ] nvarchar(max), auteur NVARCHAR(80), "
            "[ISBN] char(13), [Prix (HT)] decimal(10, 2));",
            {
                " Titre du livre ": "nvarchar(max)",
                "auteur": "NVARCHAR(80)",
                "ISBN": "char(13)",
                "Prix (HT)": "decimal(10, 2)",
            },
        ),
    ],
)
def test_b1bis_cas_limites(sql: str, expected: dict[str, str]) -> None:
    assert _column_types(_read(sql)) == expected


def test_b1bis_lot_sans_table() -> None:
    sql = "SELECT 1;\nCREATE VIEW dbo.V AS SELECT 1 AS [Un];\n"
    assert _column_types(_read(sql)) == {"Un": ""}


# --- Le même résultat qu'avant, hors des écarts du ticket 286b7d33 ----------------------------


def _old_raw_type(batch: str, col_name: str) -> str:
    """L'ancien `_raw_type`, gardé comme référence."""
    pattern = re.compile(
        r"(?:\[\s*" + re.escape(col_name) + r"\s*\]|\b" + re.escape(col_name) + r"\b)"
        r"\s+(\w+(?:\s*\([^)]*\))?)",
        re.IGNORECASE,
    )
    match = pattern.search(batch)
    return match.group(1).strip() if match else ""


def _old_match_start(batch: str, col_name: str) -> int | None:
    pattern = re.compile(
        r"(?:\[\s*" + re.escape(col_name) + r"\s*\]|\b" + re.escape(col_name) + r"\b)\s+\w",
        re.IGNORECASE,
    )
    match = pattern.search(batch)
    return match.start() if match else None


_COLUMN_NAMES = ["Id", "Date", "date", "Nom", "Prix (HT)", " Titre ", "Texte", "Int", "CreeLe"]
_COLUMN_TYPES = [
    "INT",
    "DATE",
    "decimal(10, 2)",
    "nvarchar(max)",
    "NVARCHAR(200)",
    "real",
    "ntext",
    "bit",
    "datetime2(7)",
    "char ( 3 )",
]
_COLUMN_TAILS = ["", " NOT NULL", " NULL", " DEFAULT 'Date inconnue'", " DEFAULT 0 NOT NULL"]
_COMMENTS = ["", "-- Nom du client, Date de création\n  ", "/* Prix du livre */ "]


def _random_batch(rng: random.Random) -> str:
    tables = []
    for t in range(rng.randint(1, 3)):
        names = rng.sample(_COLUMN_NAMES, rng.randint(1, 6))
        if len({n.strip().lower() for n in names}) < len(names):
            names = names[:1]
        columns = []
        for name in names:
            if name.strip().isidentifier() and name == name.strip() and rng.random() < 0.4:
                written = rng.choice([name, f'"{name}"'])
            else:
                written = f"[{name}]"
            columns.append(
                rng.choice(_COMMENTS)
                + written
                + " "
                + rng.choice(_COLUMN_TYPES)
                + rng.choice(_COLUMN_TAILS)
            )
        tables.append(f"CREATE TABLE dbo.T{t} (\n  " + ",\n  ".join(columns) + "\n);")
    return "\n".join(tables)


def test_b1bis_meme_resultat_qu_avant() -> None:
    """Sur des tables tirées au sort (les mêmes à chaque lancement), le nouveau type est
    l'ancien, sauf quand l'ancienne recherche trouvait le nom ailleurs que dans la définition
    de la colonne (ticket 286b7d33) : c'est alors le type écrit dans la définition."""
    rng = random.Random(7161)  # noqa: S311 — tirage rejouable, pas un secret
    compared = moved = 0
    for _ in range(400):
        batch = _random_batch(rng)
        for create in sqlglot.parse(batch, dialect="tsql"):
            assert isinstance(create, exp.Create)
            for cd in create.find_all(exp.ColumnDef):
                new = _raw_type(batch, cd)
                assert new, (batch, cd.name)  # chaque définition a ici un type d'un mot
                old = _old_raw_type(batch, cd.name)
                compared += 1
                if old == new:
                    continue
                # Seul écart permis : l'ancienne recherche s'arrêtait avant la définition.
                assert _old_match_start(batch, cd.name) != cd.this.meta["start"], (batch, cd.name)
                moved += 1
    assert compared > 1_500 and 0 < moved < compared // 2


def test_b1bis_repli_sur_le_type_de_sqlglot() -> None:
    """Sans type d'un seul mot juste après le nom, le type lu par sqlglot sert."""
    batch = "CREATE TABLE dbo.R ([A] /* commentaire */ int, [B] [nvarchar](20), [C] dbo.Tel);"
    create = sqlglot.parse_one(batch, dialect="tsql")
    assert [_raw_type(batch, cd) for cd in create.find_all(exp.ColumnDef)] == ["", "", ""]
    objs: dict[tuple[str, str], Any] = {}
    _handle_table(create, batch, "db/R.sql", 1, objs)
    columns = objs[("dbo", "r")].columns
    assert columns["A"]["x-db-type"] == "integer"
    assert columns["B"]["x-db-type"] == "nvarchar(20)"
    assert columns["C"]["x-db-type"].lower() != "dbo"
