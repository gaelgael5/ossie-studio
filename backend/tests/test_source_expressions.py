"""Ticket 4c75c5fa (critère 4) : là où le texte lu vient d'un dépôt collecté ou d'une saisie,
une expression rationnelle passe par `linear_re` (RE2, temps linéaire). Le module `re` de
Python revient en arrière : sur un texte piégé, un petit fichier occupe tout le serveur.

Ce test lit le code du périmètre (`parsers/`, `sources/`, `definitions/matching.py`) et relève
chaque motif donné à `re`. Un motif absent de `KEPT` le fait échouer : il passe par
`linear_re` ou, s'il ne le peut pas, il est inscrit ici avec sa raison.

Ce que le test vérifie lui-même :
- `BORNEE` et `SUITE_FINALE` sont relues sur le motif à chaque lancement ;
- `UN_DEPART` : le seul départ est vérifié (ancre, ou `match` / `fullmatch`), pas la forme
  des répétitions ;
- les autres raisons sont une relecture, appuyée par une mesure sur des textes piégés au
  moment de l'inscription. Elles ne sont pas revérifiées ici.

Ce que le test ne voit pas :
- un motif composé (chaîne formatée, addition) est reconnu par son texte dans le code : un
  changement de la valeur d'un nom qu'il cite passe ;
- le même motif repris ailleurs dans le même fichier passe ;
- un motif compilé hors du périmètre puis importé, et `re` atteint par un détour
  (`getattr`, module passé en argument) ;
- un calcul lent qui n'est pas une expression rationnelle ;
- une expression `linear_re` : chaque recherche y est linéaire, mais `sub`, `findall` et
  `finditer` en font une par correspondance. Les cas connus sont chronométrés dans
  `test_source_calculs_lents.py`.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from ossie_studio import linear_re

_SRC = Path(__file__).resolve().parents[1] / "src" / "ossie_studio"
# Le périmètre : les lecteurs de sources et le rapprochement du glossaire.
_PERIMETER = ("definitions/matching.py", "parsers", "sources")

# --- Les raisons ----------------------------------------------------------------------------

BORNEE = "aucune répétition sans borne : un départ lit un nombre de caractères fixé par le motif"
SUITE_FINALE = (
    "une seule répétition sans borne, d'un caractère ou d'une classe, qui finit le motif : "
    "rien n'est à reprendre après elle"
)
UN_DEPART = (
    "un seul départ (ancré au début du texte, ou appliqué par `match` / `fullmatch`), et des "
    "répétitions voisines qui ne lisent pas les mêmes caractères"
)
DISJOINTES = (
    "plusieurs départs, dont les lectures ne se recouvrent pas : ce qui ouvre un départ "
    "arrête la lecture du précédent"
)
PAR_LIGNE = "un départ par ligne, qui ne lit pas au-delà de sa ligne"

# --- Les motifs gardés, fichier par fichier ---------------------------------------------------

KEPT: dict[str, tuple[tuple[str, str, str], ...]] = {
    "definitions/matching.py": (
        (
            'code : f"[{_JS_SPACES}\'\\u2019\\u02bc\\\\-\\u2010\\u2011]+"',
            "",
            "une seule classe de caractères, répétée : le motif ne contient rien d'autre",
        ),
        (
            'code : f"{_WORD}[{_WORD}{_MARK}]*"',
            "",
            "un caractère puis une classe répétée, qui finit le motif (`SUITE_FINALE`, "
            "motif composé)",
        ),
        (
            r"^(?P<fence>[ ]{0,3}(?:`{3,}|~{3,}))|(?P<ticks>`+)|(?P<link>!?\[)|(?P<autolink>"
            r"<[a-zA-Z][a-zA-Z0-9+.-]*:)|(?P<url>\b(?:https?|ftp|mailto):)",
            "re.MULTILINE",
            DISJOINTES,
        ),
        ("`+", "", SUITE_FINALE),
        (r"\n[ \t]*\n", "", DISJOINTES),
        (r"[\]\n]", "", BORNEE),
        (r"[)\n]", "", BORNEE),
        (r"[>\s]", "", BORNEE),
        (r"[\s<>()]", "", BORNEE),
        (r"[ \t]*(?:#{1,6}(?:[ \t]|$)|[-*+][ \t]|\d+[.)][ \t]|>|\|)", "", UN_DEPART),
        (r"[ \t]*#{1,6}(?:[ \t]|$)", "", UN_DEPART),
        ("[*~]+", "", SUITE_FINALE),
    ),
    "parsers/apex.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (
            r"^[ \t]*(?:@\w+(?:[ \t]*\([^)\n]*\))?\s*){0,8}(?:(?:public|private|global|prote"
            r"cted|virtual|abstract|(?:with|without|inherited)\s+sharing)\s+){0,6}(?:class|i"
            r"nterface|enum)\s+\w",
            "re.IGNORECASE | re.MULTILINE",
            "un départ par ligne, au plus huit annotations et six mots-clés par départ : "
            "les lectures d'un départ sont bornées par ces deux nombres",
        ),
        (r"\s+", "", SUITE_FINALE),
        (r"'((?:[^'\\]|\\.)*)'", "re.DOTALL", UN_DEPART),
        (r"\\(.)", "", BORNEE),
    ),
    "parsers/application.py": (("[^a-zA-Z0-9]+", "", SUITE_FINALE),),
    "parsers/csharp.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (
            r"<(?:see|seealso|paramref|typeparamref)\s+(?:cref|name|langword|href)\s*=\s*\"("
            r"[^\"]*)\"\s*/>",
            "",
            DISJOINTES,
        ),
        (
            r"\s+([.,;:!?)])",
            "",
            "appliqué après la réduction de chaque suite d'espaces à une seule espace : "
            "la répétition lit un caractère",
        ),
        (r"\s+", "", SUITE_FINALE),
        ("[^0-9]", "", BORNEE),
        (r"^(?:global::)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)$", "", UN_DEPART),
        (r"\\(.)", "", BORNEE),
        (
            r"^\s*(?:global\s+)?using\s+(?!static\b)(?![\w.]+\s*=)(?:global::)?([\w.]+)\s*;",
            "",
            UN_DEPART,
        ),
    ),
    "parsers/csharp_entrypoints.py": (
        (r'^"((?:[^"\\]|\\.)*)"$', "re.DOTALL", UN_DEPART),
        ('^@"((?:[^"]|"")*)"$', "re.DOTALL", UN_DEPART),
        (r"\[(controller|action|area)\]", "re.IGNORECASE", BORNEE),
        (r"\\(.)", "", BORNEE),
        ("/{2,}", "", SUITE_FINALE),
        ("^I[A-Z]", "", BORNEE),
        (r"^(?:[\w.]*\.)?Status(\d{3})\w*$", "", UN_DEPART),
        (r"^\(\s*int\s*\)\s*", "", UN_DEPART),
        (r"\*{0,2}([A-Za-z_]\w*)", "", UN_DEPART),
    ),
    "parsers/demo.py": (("[^a-zA-Z0-9]+", "", SUITE_FINALE),),
    "parsers/diagrams.py": (
        (r"^(?P<block>[1-9][0-9]*)(?P<suffix>\.puml|\.mmd)$", "", UN_DEPART),
        ('"[^"]*"', "", DISJOINTES),
    ),
    "parsers/enum_members.py": (
        ("[-+]?[0-9][0-9_]*[uUlL]*", "", UN_DEPART),
        (r"[-+]?[0-9][0-9_]*\.[0-9_]+([eE][-+]?[0-9]+)?[fFdDmM]?", "", UN_DEPART),
        ("[-+]?0[0-9]+", "", SUITE_FINALE),
    ),
    "parsers/jvm_entrypoints.py": (
        (r'"((?:[^"\\]|\\.)*)"', "", UN_DEPART),
        (r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b", "", BORNEE),
    ),
    "parsers/jvm_http.py": (
        (r'^"((?:[^"\\]|\\.)*)"$', "", UN_DEPART),
        (r"[A-Za-z_][\w.]*", "", SUITE_FINALE),
        (r"\bApiResponse\s*\(", "", DISJOINTES),
        (r'responseCode\s*=\s*"([^"]*)"|responseCode\s*=\s*([\w.]+)', "", DISJOINTES),
        (r"implementation\s*=\s*([\w.]+?)(?:\.class|::class)", "", DISJOINTES),
        (
            "\\s*(?:(?P<str>'(?:[^'\\\\]|\\\\.)*'|\"(?:[^\"\\\\]|\\\\.)*\")|(?P<lp>\\()|(?P<rp>"
            "\\))|(?P<comma>,)\n    |(?P<op>&&|\\|\\||!(?!=)|\\band\\b|\\bor\\b|\\bnot\\b)|(?P<"
            "word>[^\\s()'\",&|!]+|[&|!]))",
            "re.VERBOSE",
            "lu jeton par jeton depuis une position (`match`) : la lecture s'arrête au "
            "premier jeton refusé, et les deux formes d'un caractère de chaîne ne "
            "commencent pas par le même caractère",
        ),
    ),
    "parsers/kotlin_java.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        ("[^0-9-]", "", BORNEE),
        (r"\s+", "", SUITE_FINALE),
        (r"-?\d+", "", SUITE_FINALE),
    ),
    "parsers/markdown.py": (
        (r"`([^`\n]+)`", "", DISJOINTES),
        ("[A-Za-z_][A-Za-z0-9_.]{2,}", "", SUITE_FINALE),
    ),
    "parsers/mermaid.py": (
        (
            r"code : rf'(?<![\w-])(?P<id>[A-Za-z0-9_][\w-]*)\s*(?:{_FLOW_SHAPE_OPEN})\s*(?P<"
            'label>"[^"]*"|[^\\]\\)\\}}|"]+)\'',
            "",
            DISJOINTES,
        ),
        (
            r"(?:<|x|o)?(?:-{2,}|={2,}|-\.+-?|~{3,})(?:>|x|o)?\s*(?:\|[^|]*\|)?\s*",
            "",
            DISJOINTES,
        ),
        (r"^[A-Za-z0-9_][\w-]*$", "", UN_DEPART),
        (r'^\s*state\s+(?:"(?P<label>[^"]*)"\s+as\s+)?(?P<name>[\w.-]+)', "", UN_DEPART),
        (r"^\s*(?P<a>[\w.-]+|\[\*\])\s*-->\s*(?P<b>[\w.-]+|\[\*\])", "", UN_DEPART),
        (
            r'^\s*(?P<a>[\w-]+|"[^"]+")\s*[|o}{]{1,2}(?:--|\.\.)[|o}{]{1,2}\s*(?P<b>[\w-]+|"'
            '[^"]+")',
            "",
            UN_DEPART,
        ),
        (r'^\s*\w+\(\s*(?P<alias>[\w.]+)\s*,\s*"(?P<label>[^"]*)"', "", UN_DEPART),
        (
            r"^(?P<indent>[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?)(?P<fence>`{3,}|~{3,})(?P<i"
            "nfo>.*)$",
            "",
            UN_DEPART,
        ),
        (r"^line (?P<line>\d+)\b", "", UN_DEPART),
        (r":::[\w-]+", "", SUITE_FINALE),
        (r"[\]\)\}]+", "", SUITE_FINALE),
    ),
    "parsers/openapi.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (r"[.\-]", "", BORNEE),
        ("[^0-9]", "", BORNEE),
        ("^[\"']?openapi[\"']?[ \\t]*:[ \\t]*[\"']?3\\.", "re.MULTILINE", PAR_LIGNE),
        ("^[\"']?swagger[\"']?[ \\t]*:", "re.MULTILINE", PAR_LIGNE),
        (r'"openapi"\s*:\s*"3\.', "", DISJOINTES),
    ),
    "parsers/plantuml.py": (
        (r"^\s*@start([a-z0-9]+)\b", "re.IGNORECASE", UN_DEPART),
        (r"^\s*@end([a-z0-9]+)\b", "re.IGNORECASE", UN_DEPART),
        (r"^\s*title\s*$", "re.IGNORECASE", UN_DEPART),
        (r"^\s*end\s*title\s*$", "re.IGNORECASE", UN_DEPART),
        (
            r'code : rf"^(?P<left>{_NAME})(?:\s+as\s+(?P<right>{_NAME}))?"',
            "re.IGNORECASE",
            UN_DEPART,
        ),
        (
            "^(Person|System|SystemDb|SystemQueue|Container|ContainerDb|ContainerQueue|Comp"
            "onent|ComponentDb|ComponentQueue|Rel|BiRel|Boundary|System_Boundary|Container_"
            "Boundary|Enterprise_Boundary|Deployment_Node|Node)(?:_Ext|_[UDLR]|_Up|_Down|_L"
            r"eft|_Right|_Back)?\s*\(",
            "",
            UN_DEPART,
        ),
        (r"^(participant|boundary|control|collections|queue)\s", "re.I", BORNEE),
        (r"^(activate|deactivate|autonumber|ref\s+over)\b", "re.I", UN_DEPART),
        (r"^(alt|opt|loop|par|critical)\b", "re.I", BORNEE),
        (r"^(start|stop|detach|kill|endif|endwhile)\s*$", "re.I", UN_DEPART),
        (r"^:[^:].*(;|\||<|>|/|\]|})\s*$", "", UN_DEPART),
        (
            r"^(if\s*\(.*\)\s*then|while\s*\(|repeat\s*$|fork\s*$|partition\s)",
            "re.I",
            UN_DEPART,
        ),
        (r"^\(\*\)", "", BORNEE),
        (r"^\[\*\]|^state\s", "re.I", BORNEE),
        (
            r"^(abstract\s+class|abstract|class|interface|enum|annotation|protocol|struct|ex"
            r"ception|metaclass|stereotype)\s+\S",
            "re.I",
            UN_DEPART,
        ),
        (r"^(usecase\s|\([^)*]+\)|:[^:]+:)", "re.I", UN_DEPART),
        (r"^(component\s|\[[^\]*]+\])", "re.I", UN_DEPART),
        (r"^(object|map)\s", "re.I", BORNEE),
        (r"^(robust|concise|clock|binary)\s", "re.I", BORNEE),
        (
            "^(node|artifact|cloud|frame|folder|rectangle|storage|card|stack|agent|hexagon|"
            r"package)\s",
            "re.I",
            BORNEE,
        ),
        (r"^nwdiag\b", "re.I", BORNEE),
        (r"^archimate\b", "re.I", BORNEE),
        (r"\[([^\]\[*]+)\]", "", DISJOINTES),
        (r"(?<![\w)])\(([^()*]+)\)", "", DISJOINTES),
        (r'^\w+\(\s*(?P<alias>[\w.]+)\s*,\s*"(?P<label>[^"]*)"', "", UN_DEPART),
        (r"(?<!:):([^:\s][^:]*):(?!:)", "", DISJOINTES),
        ("^[a-z][a-z0-9+.-]*://", "re.IGNORECASE", UN_DEPART),
        (r"^[a-z]:[\\/]", "re.IGNORECASE", BORNEE),
    ),
    "parsers/profiles.py": (("^[a-z0-9]+(-[a-z0-9]+)*$", "", UN_DEPART),),
    "parsers/py_entrypoints.py": (
        ("^(?:app|router|api|bp|blueprint|application)$|_router$|_bp$|_app$", "", BORNEE),
        ("^(?:app|celery|celery_app|worker)$|_celery$|_app$", "", BORNEE),
    ),
    "parsers/py_http.py": (
        (r"\{(\w+)", "", DISJOINTES),
        (r"(?:^|\.)HTTP_(\d{3})(?:_|$)", "", BORNEE),
        ("Response$", "", BORNEE),
    ),
    "parsers/python.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (r"\s+", "", SUITE_FINALE),
        (r"^(fastapi|flask)\b", "", BORNEE),
    ),
    "parsers/salesforce_format.py": (("__[a-z]+$", "", DISJOINTES),),
    "parsers/sqlserver_project.py": (
        (r"\.(Sql\w*?)DatabaseSchemaProvider", "re.IGNORECASE", DISJOINTES),
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (
            r"^(?:(?P<schema>[^.]+)\.)?(?P<table>[^.]+)\.(?P<col>[^.]+)\.schema\.json$",
            "re.IGNORECASE",
            UN_DEPART,
        ),
        (r"^\s*GO\s*(--.*)?$", "re.IGNORECASE", UN_DEPART),
        (r"\s*\[?(?P<base>\w+)\]?\s*(?:\((?P<args>[^)]*)\))?", "", UN_DEPART),
        (
            r'code : r"(?:\[\s*" + re.escape(col_name) + r"\s*\]|\b" + re.escape(col_name) +'
            r' r"\b)" r"\s+(\w+(?:\s*\([^)]*\))?)"',
            "re.IGNORECASE",
            "un nom échappé puis un type : une recherche par colonne, chacune en temps linéaire",
        ),
        (r"(\*\*/|\*\*|\*|\?)", "", BORNEE),
    ),
    "parsers/ts_entrypoints.py": (
        ("^(?:app|server|router|api|routes?|fastify)$|.Router$|.router$", "", BORNEE),
        ("^(['\"`])(.*)\\1$", "re.DOTALL", UN_DEPART),
        (
            "\\bpath\\s*:\\s*(['\"`])(.*?)\\1",
            "",
            "référence arrière, que RE2 ne lit pas : au plus une lecture longue par sorte "
            "de guillemet et par ligne",
        ),
    ),
    "parsers/tsql_routines.py": (
        (r"[A-Za-z_#][\w$#]*", "", SUITE_FINALE),
        (r"\d+(?:\.\d+)?", "", UN_DEPART),
        (r"@@?[\w$#]+", "", SUITE_FINALE),
    ),
    "parsers/typescript.py": (
        ("[^a-zA-Z0-9]+", "", SUITE_FINALE),
        (r"\s+", "", SUITE_FINALE),
        (
            r'code : rf"\b{re.escape(p)}\b"',
            "",
            "un nom échappé entre deux limites de mot : chaque recherche est linéaire",
        ),
    ),
    "parsers/wsdl.py": ((r"\n{3,}", "", SUITE_FINALE),),
    "sources/class_diagram.py": ((r"[^\w.\-]+", "", SUITE_FINALE),),
    "sources/code_contracts.py": (
        (r"\{([^{}]*)\}", "", DISJOINTES),
        ("[^A-Za-z0-9._-]+", "", SUITE_FINALE),
        ("[^A-Za-z0-9]+", "", SUITE_FINALE),
        ("/{2,}", "", SUITE_FINALE),
    ),
    "sources/contract_naming.py": (
        ("dossier:([1-9][0-9]{0,2})", "", BORNEE),
        (r"[-_.]v\d+(?:[._-]\d+)*$", "re.IGNORECASE", DISJOINTES),
        (r"\.(ya?ml|json)$", "re.IGNORECASE", BORNEE),
        (r"\.[^./]+$", "", DISJOINTES),
        (r"[^\W_]+", "", SUITE_FINALE),
        (r"\{([^{}]*)\}", "", DISJOINTES),
    ),
    "sources/dbt_extract.py": (("[^A-Za-z0-9._-]+", "", SUITE_FINALE),),
    "sources/explorer_detail.py": (("[^a-z0-9]+", "", SUITE_FINALE),),
    "sources/npm_modules.py": ((r"(\d+)", "", DISJOINTES),),
    "sources/paths.py": (("^[a-z0-9]+(?:-[a-z0-9]+)*$", "", UN_DEPART),),
    "sources/python_modules.py": (
        (r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", "", UN_DEPART),
        ("[-_.]+", "", SUITE_FINALE),
        ("\\bname\\s*=\\s*['\"]([^'\"]+)['\"]", "", DISJOINTES),
        ("['\"]([^'\"]+)['\"]", "", DISJOINTES),
        (r"\bscripts\s*=", "", DISJOINTES),
        ("python_requires\\s*=\\s*['\"]([^'\"]+)['\"]", "", DISJOINTES),
    ),
    "sources/salesforce_org.py": (
        ("^[A-Za-z0-9_]{1,255}$", "", UN_DEPART),
        ("^[A-Za-z0-9]{15,18}$", "", BORNEE),
        ("^(.+)__(c|mdt|e|b|x|kav)$", "", UN_DEPART),
    ),
    "sources/schema_bundle.py": (("[^A-Za-z0-9._-]+", "", SUITE_FINALE),),
    "sources/schema_resolve.py": (
        (r"<ProjectReference\s+Include\s*=\s*\"([^\"]+)\"", "re.IGNORECASE", DISJOINTES),
        (r"<Project\b", "re.IGNORECASE", BORNEE),
        (r"<PackageReference\s+Include\s*=\s*\"([^\"]+)\"", "re.IGNORECASE", DISJOINTES),
    ),
    "sources/sql_extract.py": (("[^a-zA-Z0-9]+", "", SUITE_FINALE),),
}


# --- La lecture du code ---------------------------------------------------------------------

# Les fonctions de `re` qui reçoivent un motif, et la place de leur argument `flags`.
_APPLIED = {
    "compile": 1,
    "search": 2,
    "match": 2,
    "fullmatch": 2,
    "findall": 2,
    "finditer": 2,
    "split": 3,
    "sub": 4,
    "subn": 4,
}
_SINGLE_START = {"match", "fullmatch"}
# Devant le texte, dans le code, d'un motif qui n'est pas écrit en clair.
_COMPOSED = "code : "
# Les autres moteurs qui reviennent en arrière. RE2, appelé par `linear_re` ou directement,
# est en temps linéaire : il n'est pas relevé.
_OTHER_ENGINES = {"regex", "sre_compile", "sre_parse", "sre_constants", "_sre"}


@dataclass(frozen=True)
class _Use:
    """Un motif donné à `re`."""

    line: int
    pattern: str  # le motif ; `code : ` puis son texte dans le code s'il n'est pas écrit en clair
    flags: str
    plain: bool  # le motif est écrit en clair
    single_start: bool  # appliqué par `match` ou `fullmatch` seulement

    @property
    def key(self) -> tuple[str, str]:
        return self.pattern, self.flags


def _segment(source: str, node: ast.AST) -> str:
    return " ".join((ast.get_source_segment(source, node) or ast.unparse(node)).split())


def _read(source: str) -> tuple[list[_Use], list[str]]:
    """Les motifs donnés à `re` dans `source`, et ce qui échapperait à ce relevé."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    modules: set[str] = set()  # noms sous lesquels `re` est importé
    functions: dict[str, str] = {}  # nom local → fonction de `re`
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if alias.name == "re":
                    modules.add(alias.asname or alias.name)
                elif root in _OTHER_ENGINES:
                    problems.append(f"ligne {node.lineno} : autre moteur, `{alias.name}`")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _OTHER_ENGINES:
                problems.append(f"ligne {node.lineno} : autre moteur, `{node.module}`")
            elif node.module == "re":
                for alias in node.names:
                    if alias.name == "*":
                        problems.append(f"ligne {node.lineno} : `from re import *`")
                    elif alias.name in _APPLIED:
                        functions[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else None
            if isinstance(node.func, ast.Name):
                called = node.func.id
            name = (
                node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None
            )
            if called in ("__import__", "import_module") and name in {"re", *_OTHER_ENGINES}:
                problems.append(f"ligne {node.lineno} : `{name}` importé par son nom")

    def applied(node: ast.AST) -> str | None:
        if isinstance(node, ast.Attribute) and node.attr in _APPLIED:
            if isinstance(node.value, ast.Name) and node.value.id in modules:
                return node.attr
        if isinstance(node, ast.Name) and node.id in functions:
            return functions[node.id]
        return None

    def only_single_start(name: str) -> bool:
        """Le motif compilé sous `name` n'est employé que par `name.match` / `name.fullmatch`."""
        loads = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)
        ]
        for load in loads:
            method = parents.get(load)
            call = parents.get(method) if method is not None else None
            if not (
                isinstance(method, ast.Attribute)
                and method.attr in _SINGLE_START
                and isinstance(call, ast.Call)
                and call.func is method
            ):
                return False
        return bool(loads)

    uses: list[_Use] = []
    for node in ast.walk(tree):
        function = applied(node)
        if function is None:
            continue
        call = parents.get(node)
        if not (isinstance(call, ast.Call) and call.func is node):
            if not isinstance(node.ctx, ast.Store):  # type: ignore[attr-defined]
                problems.append(f"ligne {node.lineno} : `re.{function}` employé sans être appelé")  # type: ignore[attr-defined]
            continue
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        pattern = call.args[0] if call.args else keywords.get("pattern")
        if pattern is None or any(isinstance(arg, ast.Starred) for arg in call.args):
            problems.append(f"ligne {call.lineno} : appel de `re.{function}` illisible")
            continue
        place = _APPLIED[function]
        flags = call.args[place] if len(call.args) > place else keywords.get("flags")
        try:
            value = ast.literal_eval(pattern)
        except (ValueError, SyntaxError):
            value = None
        if isinstance(value, bytes):
            value = value.decode("latin-1")
        single = function in _SINGLE_START
        target = parents.get(call)
        if function == "compile" and isinstance(target, ast.Assign) and len(target.targets) == 1:
            assigned = target.targets[0]
            single = isinstance(assigned, ast.Name) and only_single_start(assigned.id)
        uses.append(
            _Use(
                line=call.lineno,
                pattern=value if isinstance(value, str) else _COMPOSED + _segment(source, pattern),
                flags=_segment(source, flags) if flags is not None else "",
                plain=isinstance(value, str),
                single_start=single,
            )
        )
    return sorted(uses, key=lambda use: use.line), problems


def _files() -> list[Path]:
    out: list[Path] = []
    for entry in _PERIMETER:
        path = _SRC / entry
        out += sorted(path.rglob("*.py")) if path.is_dir() else [path]
    return out


def _found() -> dict[str, list[_Use]]:
    found = {str(path.relative_to(_SRC)): _read(path.read_text())[0] for path in _files()}
    return {file: uses for file, uses in found.items() if uses}


# --- La forme d'un motif --------------------------------------------------------------------

# Une répétition comptée au-delà de cette borne vaut une répétition sans borne.
_LARGEST_COUNT = 64
# Les répétitions facultatives ou comptées se multiplient : `a?` compte pour deux lectures,
# `a{0,3}` pour quatre. Leur produit borne le travail fait depuis un départ.
_LARGEST_BUDGET = 4096


@dataclass(frozen=True)
class _Shape:
    unbounded: int  # répétitions sans borne
    final: bool  # la dernière répétition sans borne porte sur un caractère et finit le motif
    budget: int  # produit des répétitions facultatives ou comptées
    alternatives: bool  # une alternative au premier niveau


def _count(pattern: str, at: int) -> tuple[int, int | None, int] | None:
    """`{m}`, `{m,n}`, `{m,}` ou `{,n}` lu à `at` : (minimum, maximum, position suivante)."""
    close = pattern.find("}", at)
    body = pattern[at + 1 : close] if close > 0 else ""
    low, comma, high = body.partition(",")
    if (
        not body
        or body == ","
        or not (low.isdigit() or not low)
        or not (high.isdigit() or not high)
    ):
        return None
    least = int(low or 0)
    if not comma:
        return least, least, close + 1
    return least, (int(high) if high else None), close + 1


def _shape(pattern: str) -> _Shape:
    """La forme de `pattern`, lue sans le compiler."""
    unbounded, final, budget, alternatives = 0, False, 1, False
    single = False  # ce qui précède est un seul caractère : lettre, échappement ou classe
    depth = 0
    at, end = 0, len(pattern)
    while at < end:
        char = pattern[at]
        counted = _count(pattern, at) if char == "{" else None
        if char == "\\":
            at += 2
            single = True
        elif char == "[":
            at += 2 if pattern.startswith("^", at + 1) else 1
            at += 1 if pattern.startswith("]", at) else 0
            while pattern[at] != "]":
                at += 2 if pattern[at] == "\\" else 1
            at += 1
            single = True
        elif char in "*+?" or counted is not None:
            least, most, after = counted or (
                0 if char != "+" else 1,
                1 if char == "?" else None,
                at + 1,
            )
            at = after + (1 if pattern.startswith(("?", "+"), after) else 0)
            if most is None or most > _LARGEST_COUNT:
                unbounded += 1
                final = single and at == end and depth == 0
            else:
                budget *= most - least + 1
            single = False
        elif char == "(":
            depth += 1
            at += 2 if pattern.startswith("?", at + 1) else 1
            single = False
        elif char == ")":
            depth -= 1
            at += 1
            single = False
        elif char == "|":
            alternatives = alternatives or depth == 0
            at += 1
            single = False
        elif char in "^$":
            at += 1
            single = False
        else:
            at += 1
            single = True
    return _Shape(unbounded, final, budget, alternatives)


def _anchored(use: _Use) -> bool:
    """Le motif ne part que du début du texte : `^` en tête, sans alternative au premier
    niveau, et sans le mode où `^` lit aussi chaque début de ligne."""
    multi_line = bool({"re.M", "re.MULTILINE"} & {flag.strip() for flag in use.flags.split("|")})
    return (
        use.plain
        and use.pattern.startswith(("^", r"\A"))
        and not multi_line
        and not _shape(use.pattern).alternatives
    )


def _holds(use: _Use, reason: str) -> bool:
    """La part de `reason` que ce test sait vérifier tient-elle pour `use` ?"""
    if reason in (BORNEE, SUITE_FINALE):
        if not use.plain or "re.VERBOSE" in use.flags or "re.X" in use.flags:
            return False
        shape = _shape(use.pattern)
        if shape.budget > _LARGEST_BUDGET:
            return False
        if reason == BORNEE:
            return shape.unbounded == 0
        return shape.unbounded == 1 and shape.final
    if reason == UN_DEPART:
        return use.single_start or _anchored(use)
    return True


# --- Les tests ------------------------------------------------------------------------------


def test_aucune_expression_re_nouvelle() -> None:
    """Un motif donné à `re` dans le périmètre est inscrit dans `KEPT`, avec sa raison."""
    new = [
        f"{file}:{use.line} : {use.pattern!r} [{use.flags}]"
        for file, uses in _found().items()
        for use in uses
        if use.key not in {(pattern, flags) for pattern, flags, _ in KEPT.get(file, ())}
    ]
    assert not new, (
        "Expression `re` non inscrite. Le texte lu ici vient d'un dépôt ou d'une saisie : "
        "passer par `linear_re`, ou inscrire le motif dans `KEPT` avec sa raison.\n"
        + "\n".join(new)
    )


def test_aucune_inscription_perimee() -> None:
    """La liste dit ce qui est dans le code : un motif retiré du code en est retiré aussi."""
    found = {file: {use.key for use in uses} for file, uses in _found().items()}
    stale = [
        f"{file} : {pattern!r} [{flags}]"
        for file, entries in KEPT.items()
        for pattern, flags, _ in entries
        if (pattern, flags) not in found.get(file, set())
    ]
    assert not stale, "Motifs inscrits qui ne sont plus dans le code :\n" + "\n".join(stale)
    twice = [
        f"{file} : {pattern!r}"
        for file, entries in KEPT.items()
        for pattern, flags, _ in entries
        if sum(1 for other in entries if other[:2] == (pattern, flags)) > 1
    ]
    assert not twice, "Motifs inscrits deux fois :\n" + "\n".join(twice)


def test_chaque_inscription_a_sa_raison() -> None:
    assert all(reason.strip() for entries in KEPT.values() for _, _, reason in entries)


def test_les_raisons_verifiables_tiennent() -> None:
    """`BORNEE`, `SUITE_FINALE` et le seul départ de `UN_DEPART` sont relus sur le code."""
    reasons = {
        (file, pattern, flags): reason
        for file, entries in KEPT.items()
        for pattern, flags, reason in entries
    }
    wrong = [
        f"{file}:{use.line} : {use.pattern!r} n'est pas « {reasons[file, *use.key]} »"
        for file, uses in _found().items()
        for use in uses
        if (file, *use.key) in reasons and not _holds(use, reasons[file, *use.key])
    ]
    assert not wrong, "\n".join(wrong)


def test_aucun_detour_dans_le_perimetre() -> None:
    """Ni autre moteur d'expressions, ni fonction de `re` employée hors de la vue de ce
    test."""
    problems = [
        f"{path.relative_to(_SRC)}, {problem}"
        for path in _files()
        for problem in _read(path.read_text())[1]
    ]
    assert not problems, "\n".join(problems)


def test_le_perimetre_est_lu() -> None:
    files = {str(path.relative_to(_SRC)) for path in _files()}
    assert "definitions/matching.py" in files
    assert {"parsers/markdown.py", "sources/jvm_modules.py"} <= files
    assert len(files) > 40


# --- Le relevé lui-même ---------------------------------------------------------------------

_SAMPLE = """
import re
import re as expressions
from re import compile as build, sub

A = re.compile(r"a+b+")
B = expressions.compile("x", re.I)
C = build(f"{A.pattern}c")
D = re.compile(r"\\s*d")


def read(text):
    D.match(text)
    D.fullmatch(text, 2)
    sub("e*", "", text, flags=re.M)
    re.split(pattern="f", string=text)
    return re.search(r"g" r"h", text), A.findall(text)
"""


def test_le_releve_voit_chaque_forme_d_appel() -> None:
    uses, problems = _read(_SAMPLE)
    assert not problems
    assert [(use.pattern, use.flags, use.plain, use.single_start) for use in uses] == [
        ("a+b+", "", True, False),
        ("x", "re.I", True, False),
        ('code : f"{A.pattern}c"', "", False, False),
        (r"\s*d", "", True, True),
        ("e*", "re.M", True, False),
        ("f", "", True, False),
        ("gh", "", True, False),
    ]


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("import regex\n", "autre moteur"),
        ("from regex import compile\n", "autre moteur"),
        ("from re import *\n", "from re import *"),
        ("import re\nbuild = re.compile\n", "sans être appelé"),
        ("import re\nlist(map(re.compile, ['a']))\n", "sans être appelé"),
        ("from re import search\nfind = search\n", "sans être appelé"),
        ("import re\nre.compile(*['a'])\n", "illisible"),
        ("import importlib\nimportlib.import_module('re')\n", "importé par son nom"),
        ("__import__('regex')\n", "importé par son nom"),
    ],
)
def test_le_releve_signale_les_detours(source: str, problem: str) -> None:
    assert [found for found in _read(source)[1] if problem in found]


def test_le_releve_laisse_passer_re2() -> None:
    assert _read("import re2\nfrom ossie_studio import linear_re\nre2.compile('a+b+')\n") == (
        [],
        [],
    )


def test_un_motif_nouveau_fait_echouer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le contrôle échoue bien quand un fichier du périmètre reçoit un motif `re` de plus."""
    path = _SRC / "parsers" / "markdown.py"
    added = path.read_text() + '\n_NEW = re.compile(r"(a+)+$")\n'
    real = Path.read_text
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, *args, **kw: added if self == path else real(self, *args, **kw),
    )
    with pytest.raises(AssertionError, match=r"parsers/markdown\.py:\d+ : '\(a\+\)\+\$'"):
        test_aucune_expression_re_nouvelle()


@pytest.mark.parametrize(
    ("pattern", "unbounded", "final", "budget", "alternatives"),
    [
        (r"[:.]", 0, False, 1, False),
        (r"\d{3}-\d{1,4}", 0, False, 4, False),
        (r"a?b??c{2}", 0, False, 4, False),
        (r"[^a-z0-9]+", 1, True, 1, False),
        (r"\[\]x]*", 1, True, 1, False),
        (r"`{3,}", 1, True, 1, False),
        (r"a{2,500}", 1, True, 1, False),
        (r"(\w+)", 1, False, 1, False),
        (r"\s*x", 1, False, 1, False),
        (r"a+b*", 2, True, 1, False),
        (r"(?:ab)+", 1, False, 1, False),
        (r"^(a|b)c", 0, False, 1, False),
        (r"^a|b", 0, False, 1, True),
        (r"x{y}", 0, False, 1, False),
        (r"(?P<n>a)(?!b)[|(]", 0, False, 1, False),
        (r"a*?", 1, True, 1, False),
    ],
)
def test_la_forme_d_un_motif(
    pattern: str, unbounded: int, final: bool, budget: int, alternatives: bool
) -> None:
    assert _shape(pattern) == _Shape(unbounded, final, budget, alternatives)


@pytest.mark.parametrize(
    ("use", "reason", "holds"),
    [
        (_Use(1, r"a?b", "", True, False), BORNEE, True),
        (_Use(1, r"a*b", "", True, False), BORNEE, False),
        (_Use(1, "a?" * 13, "", True, False), BORNEE, False),
        (_Use(1, "code : f'{a}'", "", False, False), BORNEE, False),
        (_Use(1, r"ab+", "", True, False), SUITE_FINALE, True),
        (_Use(1, r"a+b+", "", True, False), SUITE_FINALE, False),
        (_Use(1, r"(ab+)", "", True, False), SUITE_FINALE, False),
        (_Use(1, r"\s*a\s*b", "", True, True), UN_DEPART, True),
        (_Use(1, r"\s*a\s*b", "", True, False), UN_DEPART, False),
        (_Use(1, r"^\s*a\s*b", "re.I", True, False), UN_DEPART, True),
        (_Use(1, r"^\s*a\s*b", "re.I | re.MULTILINE", True, False), UN_DEPART, False),
        (_Use(1, r"^\s*a|\s*b", "", True, False), UN_DEPART, False),
        (_Use(1, r"a+b+", "", True, False), DISJOINTES, True),
    ],
)
def test_ce_que_le_controle_verifie(use: _Use, reason: str, holds: bool) -> None:
    assert _holds(use, reason) is holds


# --- `linear_re` : les classes de texte -----------------------------------------------------

# Tous les caractères, sauf ceux qui ne s'écrivent pas en UTF-8.
_EVERY_CHAR = "".join(chr(code) for code in range(0x110000) if not 0xD800 <= code < 0xE000)


@pytest.mark.parametrize("letter", ["s", "w", "d", "S", "W", "D"])
def test_les_classes_de_texte_lisent_comme_re(letter: str) -> None:
    """Avec `text_classes`, `\\s`, `\\w` et `\\d` lisent les mêmes caractères que dans `re`."""
    pattern = rf"\{letter}+"
    ours = linear_re.compile(pattern, text_classes=True)
    assert ours.findall(_EVERY_CHAR) == re.findall(pattern, _EVERY_CHAR)


def test_les_classes_de_texte_entre_crochets() -> None:
    ours = linear_re.compile(r"[\w.-]+|[^\s\d]", text_classes=True)
    theirs = re.compile(r"[\w.-]+|[^\s\d]")
    text = "café-crème été.2٣\u00a0x ]é[ \u2028²"
    assert ours.findall(text) == theirs.findall(text)
    assert linear_re.compile(r"[]\w]+", text_classes=True).findall("a]é b") == ["a]é", "b"]
    assert linear_re.compile(r"\\w\w", text_classes=True).findall(r"\wé") == [r"\wé"]


def test_sans_text_classes_les_classes_restent_ascii() -> None:
    assert linear_re.compile(r"\w+").findall("été") == ["t"]
    assert linear_re.compile(r"\w+", text_classes=True).findall("été") == ["été"]


@pytest.mark.parametrize("pattern", [r"\bmot", r"mot\B", r"[\W]", r"[^\S]"])
def test_les_classes_de_texte_refusent_ce_qui_ne_s_ecrit_pas(pattern: str) -> None:
    with pytest.raises(ValueError, match="RE2"):
        linear_re.compile(pattern, text_classes=True)


@pytest.mark.parametrize("text", ["", "a.b*c", "[x](y)", "é\u00a0^$|?+{}\\", "\n\t", "中-文"])
def test_escape_lit_le_texte_tel_quel(text: str) -> None:
    found = linear_re.compile(linear_re.escape(text)).fullmatch(text)
    assert found is not None
    assert linear_re.compile(linear_re.escape(text) + "x").fullmatch(text) is None
