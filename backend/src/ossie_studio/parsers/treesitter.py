"""Moteur d'analyse syntaxique commun aux parseurs de code, fondé sur
**tree-sitter**.

Un seul moteur, embarqué, sans compilateur ni environnement d'exécution par
langage (pas de .NET, de JVM ni de Node dans l'image), tolérant aux fichiers
incomplets. C'est une analyse **syntaxique** : pas de résolution de types entre
fichiers — un type venu d'une bibliothèque devient `x-unresolved-type`.

Les grammaires sont **épinglées** par version ; cette version entre dans la
version du parseur (changer de grammaire force la retransformation).
"""

from __future__ import annotations

import importlib
import importlib.util
from functools import cache
from importlib.metadata import version as _pkg_version

from tree_sitter import Language, Node, Parser, Point, Range, Tree

# Grammaires installées : identifiant de langage → module Python de la grammaire.
GRAMMARS: dict[str, str] = {
    "csharp": "tree_sitter_c_sharp",
    "python": "tree_sitter_python",
    "java": "tree_sitter_java",
    "kotlin": "tree_sitter_kotlin",
    "typescript": "tree_sitter_typescript",
    "tsx": "tree_sitter_typescript",
    "apex": "tree_sitter_apex",
}

# Module pris quand celui de `GRAMMARS` n'est pas installé.
#
# Apex n'a pas de paquet de grammaire à lui sur PyPI : la grammaire communautaire
# (tree-sitter-sfapex, licence MIT) a pour source celle du paquet
# `tree-sitter-language-pack`, épinglé sur la dernière version qui embarque les
# grammaires compilées (ticket a2f5afa8). Dans l'image du serveur, elle seule en est
# compilée, à la construction (`backend/grammars/apex`, ticket d1b32028) ; sur un poste
# de développement et en intégration continue, elle est prise dans le paquet entier
# (groupe `dev`). Même source, même version : le parseur lit pareil.
_FALLBACKS: dict[str, str] = {
    "apex": "tree_sitter_language_pack.bindings.apex",
}

# Paquet installé qui fournit un module de grammaire, quand son nom ne se déduit pas
# du module.
_DISTRIBUTIONS: dict[str, str] = {
    "tree_sitter_apex": "ossie-tree-sitter-apex",
    "tree_sitter_language_pack.bindings.apex": "tree-sitter-language-pack",
}

# Nom de la fonction d'entrée de la grammaire, quand ce n'est pas `language`
# (le paquet TypeScript expose deux grammaires dans un même module).
_LANGUAGE_FUNCS: dict[str, str] = {
    "typescript": "language_typescript",
    "tsx": "language_tsx",
}


class GrammarUnavailable(Exception):
    """Aucune grammaire tree-sitter pour ce langage."""

    def __init__(self, language: str) -> None:
        super().__init__(language)
        self.language = language


def _installed(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except ModuleNotFoundError:  # paquet parent absent
        return False


@cache
def grammar_module(language: str) -> str:
    """Module Python qui fournit la grammaire : celui de `GRAMMARS`, sinon son repli.
    Aucun des deux installé : `GrammarUnavailable`."""
    candidates = [GRAMMARS.get(language), _FALLBACKS.get(language)]
    for module_name in candidates:
        if module_name and _installed(module_name):
            return module_name
    raise GrammarUnavailable(language)


@cache
def _language(language: str) -> Language:
    module = importlib.import_module(grammar_module(language))
    func = getattr(module, _LANGUAGE_FUNCS.get(language, "language"))
    return Language(func())


def grammar_version(language: str) -> str:
    """Version épinglée de la grammaire (pour la version du parseur)."""
    module_name = grammar_module(language)
    return _pkg_version(_DISTRIBUTIONS.get(module_name) or module_name.replace("_", "-"))


def parse(language: str, source: bytes) -> Tree:
    """Analyse syntaxique d'un fichier source. Ne lève jamais sur du code
    incomplet : tree-sitter produit un arbre, avec des nœuds d'erreur isolés."""
    return Parser(_language(language)).parse(source)


def _point(source: bytes, byte: int) -> Point:
    return Point(source.count(b"\n", 0, byte), byte - (source.rfind(b"\n", 0, byte) + 1))


def parse_range(language: str, source: bytes, start_byte: int, end_byte: int) -> Tree:
    """Analyse du seul passage `[start_byte, end_byte[` de `source`, comme s'il
    était tout le fichier.

    Le texte n'est ni copié ni retouché : les nœuds rendus gardent leurs positions
    (octets, lignes) dans le fichier entier. C'est ce qui permet de relire à part
    un passage que la grammaire lit mal dans son contexte (ticket dfcc5745) sans
    fausser les numéros de ligne — ce qu'une copie retouchée du texte ferait."""
    parser = Parser(_language(language))
    parser.included_ranges = [
        Range(_point(source, start_byte), _point(source, end_byte), start_byte, end_byte)
    ]
    return parser.parse(source)


def node_text(source: bytes, node: Node) -> str:
    """Texte d'un nœud, décodé en UTF-8 (caractères illisibles remplacés)."""
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")
