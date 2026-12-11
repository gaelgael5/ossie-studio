"""Les référentiels, première cible du module commun d'import (enabler 4f32c8c6).

Ce qui reste propre aux référentiels : le dossier des imports
(`referentiels/<nom>/imports/`), la clé d'une valeur (`x-key`) et son libellé, et le
type d'objet du journal. Tout le reste (lecture, JSLT, essai, compte rendu, tout
ou rien, journal) vit dans `ossie_studio/imports/`.

**Validation** (epic « Primitives MCP — écriture commune par type de document », ticket
1612cce4) : la cible est le type de document `referentiel_valeur` du registre. Chaque valeur
produite est validée par la méthode du validateur de ce type de document — celle de
`write_documents` —, et ses refus portent le même code et le même message que par
MCP. Aucune validation n'est propre à l'import.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.imports.target import ItemProblem
from ossie_studio.mcp_surface.document_type_imports import check_import
from ossie_studio.referentiels.constraints import TargetIndex, split_absent, targets_of
from ossie_studio.referentiels.model import model_key
from ossie_studio.referentiels.values import key_label, key_of

JOURNAL_TYPE = "referentiel_import"
DOCUMENT_TYPE = "referentiel_valeur"


@dataclass(frozen=True)
class ReferentielImportTarget:
    """Un référentiel vu par le module d'import : son nom et son modèle. `index` : les
    référentiels visés par ses champs contraints (ticket f3363062), lus tout de suite
    dans la vue (`of`) ; `current` : ses valeurs actuelles."""

    name: str
    model: dict[str, Any]
    index: TargetIndex | None = None
    current: list[Any] = field(default_factory=list)

    @classmethod
    def of(
        cls, root: Path, name: str, model: dict[str, Any], values: list[Any]
    ) -> ReferentielImportTarget:
        """La cible, avec les référentiels visés lus **tout de suite** : l'essai et
        l'import tournent ensuite hors de la vue (même règle que `cartographie.target_of`)."""
        targets = [t for t in targets_of(model) if t != name]
        index = TargetIndex(root).preload(targets) if targets_of(model) else None
        return cls(name, model, index, list(values))

    def tags(self, produced: list[Any]) -> dict[int, list[dict[str, Any]]]:
        """Les lignes dont un champ contraint donne une valeur absente du référentiel visé
        (ticket f3363062, « taguée à l'import des valeurs ») : elles ne sont pas refusées,
        la personne décide. Même forme d'étiquette que la cartographie (`property`,
        `properties`, `referentiel`, `title`, `value`) : le compte rendu et « Ajouter au
        référentiel » s'en servent tels quels. Toutes les valeurs absentes sont taguées,
        même celles déjà dans le fichier : c'est la ligne importée que la personne juge."""
        if self.index is None:
            return {}
        # Un référentiel qui se vise lui-même : les clés du fichier et des lignes comptent.
        index = self.index.with_own((self.name, self.model, [*self.current, *produced]))
        new, _kept = split_absent(self.model, produced, [], index)
        found: dict[int, list[dict[str, Any]]] = {}
        for o in new:
            found.setdefault(o.index, []).append(
                {
                    "code": "property_referentiel_unknown",
                    "property": o.field,
                    "properties": [o.field],
                    "referentiel": o.target,
                    "title": index.get(o.target).title or o.target,
                    "value": str(o.value),
                }
            )
        return found

    def _identity(self, item: Any) -> dict[str, Any]:
        """L'identité d'une valeur produite, tirée de sa clé (`x-key`) ; clé absente :
        None (c'est alors la valeur qui dit ce qui manque)."""
        fields = model_key(self.model)
        parts = [item.get(f) for f in fields] if isinstance(item, Mapping) else []
        if not parts or any(p is None for p in parts):
            key: Any = None
        elif len(fields) == 1:
            key = parts[0]
        else:
            key = dict(zip(fields, parts, strict=True))
        return {"referentiel": self.name, "key": key}

    def check(self, produced: list[Any]) -> list[ItemProblem]:
        entries = [(self._identity(item), item) for item in produced]
        return [
            ItemProblem(r.index, r.code, r.message, r.path, self.label(produced[r.index], r.index))
            for r in check_import(DOCUMENT_TYPE, self.model, entries)
        ]

    def key(self, item: Any) -> Hashable | None:
        found: Hashable | None = key_of(item, model_key(self.model))
        return found

    def label(self, item: Any, index: int) -> str:
        return str(key_label(item, model_key(self.model), index))
