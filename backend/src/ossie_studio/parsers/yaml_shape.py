"""Forme d'un document YAML lu dans un fichier qu'Ossie ne maîtrise pas (ticket 6b54d76f
pour les contrats OpenAPI, faille H6 du ticket e4b892f0 pour tout fichier collecté).

Le chargement YAML partage le nœud d'une ancre entre toutes ses citations ; une clé de
fusion `<<: [*a, *a, …]` le recopie dès la construction, et les parcours qui suivent le
déplient. Huit citations par ancre sur douze niveaux : moins de 800 octets, des milliards
de nœuds, des heures de calcul ou toute la mémoire. Sans ancres, un document a au plus un
nœud par octet ; les ancres peuvent en ajouter `ALIAS_ALLOWANCE` (une réponse d'erreur de
vingt nœuds citée par cinquante opérations en ajoute mille) : le coût de lecture suit
alors la taille du fichier, quelle que soit la façon dont il se cite.

Le contrôle porte sur le graphe des nœuds, **avant** la construction des valeurs.
Écarté : refuser les ancres (des fichiers réels s'en servent) ; se contenter d'un fil
d'exécution (il resterait occupé des heures, et garderait le verrou global de Python).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

import yaml

ALIAS_ALLOWANCE = 100_000
# Profondeur d'imbrication : les parcours sont récursifs, et libyaml lit sans broncher
# des milliers de niveaux. Un vrai document en compte quelques dizaines.
MAX_NESTING = 200


class YamlShapeError(ValueError):
    """Document refusé pour sa forme : `yaml_alias_recursive`, `yaml_alias_expansion`,
    `yaml_too_deep`. `detail` est la précision affichable. Pas une `yaml.YAMLError` : un
    appelant qui relit le texte avec un autre chargeur après une erreur de syntaxe ne doit
    pas recommencer ce travail."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


_END = object()


def _add(total: list[int], count: int, budget: int) -> None:
    total[0] += count
    if total[0] > budget:
        raise YamlShapeError(
            "yaml_alias_expansion", f"ancres YAML : plus de {budget} nœuds une fois dépliées"
        )


def check_shape(root: Any, size: int) -> None:
    """Refuse (YamlShapeError) un document YAML (le graphe de ses nœuds, avant
    construction) dont la forme dépliée est hors de proportion avec sa taille (`size`),
    qui se cite lui-même par une ancre, ou trop imbriqué. Chaque nœud distinct est visité
    une fois (sa taille dépliée est retenue par identité) : le contrôle coûte la taille du
    fichier, pas celle de sa forme dépliée."""
    budget = size + ALIAS_ALLOWANCE
    unfolded: dict[int, int] = {}
    # Pile explicite, jamais d'appel récursif : c'est la profondeur qu'on contrôle.
    # Une entrée : le nœud, ses enfants restant à voir, sa taille dépliée cumulée.
    stack: list[tuple[Any, Iterator[Any], list[int]]] = []
    on_path: set[int] = set()

    def enter(node: Any) -> None:
        if len(stack) >= MAX_NESTING:
            raise YamlShapeError("yaml_too_deep", f"plus de {MAX_NESTING} niveaux")
        # Une paire de dictionnaire compte sa clé et sa valeur ; une clé de fusion compte
        # le dictionnaire fusionné (ou la liste de ceux-ci) : c'est ce que la
        # construction recopie.
        if isinstance(node, yaml.MappingNode):
            children: Iterable[Any] = (part for pair in node.value for part in pair)
        else:
            children = node.value
        stack.append((node, iter(children), [1]))
        on_path.add(id(node))

    if isinstance(root, yaml.CollectionNode):
        enter(root)
    while stack:
        node, items, total = stack[-1]
        child = next(items, _END)
        if child is _END:
            stack.pop()
            on_path.discard(id(node))
            unfolded[id(node)] = total[0]
            if stack:
                _add(stack[-1][2], total[0], budget)
            continue
        if not isinstance(child, yaml.CollectionNode):
            _add(total, 1, budget)
        elif id(child) in on_path:
            raise YamlShapeError("yaml_alias_recursive", "une ancre YAML se cite elle-même")
        elif id(child) in unfolded:
            _add(total, unfolded[id(child)], budget)
        else:
            enter(child)


def checked_loader(base: type) -> type:
    """Le chargeur `base`, qui contrôle la forme de chaque document (`check_shape`)
    avant d'en construire les valeurs. La taille de référence est celle du texte lu."""

    class Checked(base):  # type: ignore[misc]
        def __init__(self, stream: Any) -> None:
            super().__init__(stream)
            self.shape_size = len(stream) if isinstance(stream, str | bytes) else 0

        def construct_document(self, node: Any) -> Any:
            check_shape(node, self.shape_size)
            return super().construct_document(node)

    Checked.__name__ = f"Checked{base.__name__}"
    return Checked


# Lecteur YAML en C (libyaml) quand l'image l'a ; mêmes valeurs que le lecteur Python.
_BASE: type = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_PURE_SAFE = checked_loader(yaml.SafeLoader)
_SAFE = _PURE_SAFE if _BASE is yaml.SafeLoader else checked_loader(_BASE)


def safe_load(text: str | bytes) -> Any:
    """`yaml.safe_load`, forme contrôlée. Lève yaml.YAMLError (texte illisible) ou
    YamlShapeError (forme refusée). Comme ailleurs, un texte que libyaml refuse est relu
    par le lecteur Python (paires de substitution échappées)."""
    try:
        return yaml.load(text, Loader=_SAFE)  # noqa: S506 — chargeur sûr (Safe)
    except yaml.YAMLError:
        if _SAFE is _PURE_SAFE:
            raise
        return yaml.load(text, Loader=_PURE_SAFE)  # noqa: S506 — chargeur sûr
