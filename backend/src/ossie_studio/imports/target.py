"""La cible d'un import (enabler 4f32c8c6) : ce que chaque domaine fournit au
module commun. Le module ne connaît ni référentiel ni cartographie ; il demande
à la cible de valider ce que le template produit, et de dire la clé et le
libellé d'un élément pour comparer, fusionner et rendre compte."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ItemProblem:
    """Un élément produit refusé par la cible : son rang dans la liste produite,
    le code, le détail, le champ en cause, et sa clé lisible si on la connaît."""

    index: int
    code: str
    detail: str = ""
    field: str = ""
    key: str = ""
    # Facultatif (ticket 468a71e0) : les éléments **existants** que la ligne désigne
    # sans porter leur clé (identifiant de dédoublonnage de la cartographie). Chacun
    # porte `key`, la clé au sens de `ImportTarget.key`, et ce que l'écran en montre
    # (fiche, nom…). Vide pour les référentiels : leur compte rendu ne change pas.
    objects: tuple[dict[str, Any], ...] = ()
    # Facultatif (ticket b9423b1a) : la clé de l'élément n'a pas pu être établie (la
    # formule qui la calcule a échoué) ; on ne sait donc pas quel élément actuel la ligne
    # visait, et la stratégie de suppression n'en supprime aucun (`Transformed.unkeyed`).
    unkeyed: bool = False


class ImportTarget(Protocol):
    def check(self, produced: list[Any]) -> list[ItemProblem]:
        """Valide les éléments produits (schéma, clé unique parmi eux, règles du
        domaine) ; liste vide : tous valides."""
        ...

    def key(self, item: Any) -> Hashable | None:
        """La clé qui identifie un élément (comparer, fusionner) ; None sans clé."""
        ...

    def label(self, item: Any, index: int) -> str:
        """La clé lisible d'un élément, pour le compte rendu."""
        ...

    # Facultatif (ticket b2dbad17) : `registry` (les fonctions que le template peut appeler
    # en plus du catalogue des imports) et `evaluator(source)`, qui rend de quoi évaluer
    # un lot de lignes à sa façon (`engine.LineEvaluator`), ou None pour l'évaluation
    # commune. La cartographie s'en sert pour `sequence`, `object` et `type`.
    #
    # Facultatif (ticket b9423b1a) : `settle(produced) -> (produced, [ItemProblem])` rend
    # chaque élément sous sa clé définitive (une clé calculée par le domaine), avant toute
    # validation, comparaison et plan de suppression ; ses problèmes sont des erreurs de ligne.
    #
    # Facultatif (ticket 43478978) : `tags(produced) -> {rang: [tag, …]}` tague des
    # éléments valides sans les refuser (une valeur absente du référentiel lié) ; la
    # personne peut refuser ces lignes avant d'importer. Un tag : `code`, et ce que
    # la cible veut montrer (propriété, valeur…).
