"""Le réglage « Identifiant généré » d'un type de la cartographie (epic d7de066e, ticket
7734ac1c).

Gael veut des clés calculées pour certains types seulement : « activable à la demande parce
qu'on ne pas le faire pour tout les objets ». Le réglage est rangé comme les gabarits des
producteurs de contenu, dans le fichier d'extension du type
(`cartographie/types/<slug>.extend.yaml`), section `identifiant` :

    identifiant:
      actif: true
      formule: concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])

- `actif` : la règle s'applique-t-elle à la création des objets du type (ticket 3) ;
- `formule` : la règle, une expression JSLT évaluée par `key_rules`. **Une règle désactivée
  garde sa formule** : la réactiver retrouve celle qui avait été saisie.

Rien de réglé (inactive, sans formule) : la section part du fichier.

Lecture : une forme illisible (pas un objet, une clé inconnue, `actif` qui n'est pas oui ou
non, `formule` qui n'est pas un texte) rend le fichier d'extension illisible, comme pour les
autres sections. Une formule écrite à la main qui ne s'analyse pas est signalée sur le
fichier (`problems`) sans bloquer le reste. Écriture (`check`) : une formule qui ne
s'analyse pas, ou une règle active sans formule, est refusée avec la raison ; rien n'est
écrit.

Changer ou désactiver la règle ne touche à aucune clé existante : une clé d'objet est figée.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.key_rules import FORMULA_REQUIRED, rule_problem

KEY_RULE_KEY = "identifiant"
ACTIVE_KEY = "actif"
FORMULA_KEY = "formule"


@dataclass(frozen=True)
class KeyRule:
    active: bool = False
    formula: str = ""

    def payload(self) -> dict[str, object]:
        return {ACTIVE_KEY: self.active, FORMULA_KEY: self.formula}

    def section(self) -> dict[str, object] | None:
        """Ce qui s'écrit dans le fichier ; rien de réglé : la section part."""
        if not self.active and not self.formula:
            return None
        out: dict[str, object] = {ACTIVE_KEY: self.active}
        if self.formula:
            out[FORMULA_KEY] = self.formula
        return out


def _unreadable() -> CartographieError:
    return CartographieError(
        "type_extend_unreadable",
        detail=f"{KEY_RULE_KEY} : {ACTIVE_KEY} (oui ou non), {FORMULA_KEY} (un texte)",
    )


def parse_key_rule(data: Mapping[str, Any]) -> KeyRule:
    """La section `identifiant` (déjà lue) ; absente : aucune règle."""
    raw = data.get(KEY_RULE_KEY)
    if raw is None:
        return KeyRule()
    if not isinstance(raw, dict) or any(k not in (ACTIVE_KEY, FORMULA_KEY) for k in raw):
        raise _unreadable()
    active = raw.get(ACTIVE_KEY, False)
    formula = raw.get(FORMULA_KEY)
    if not isinstance(active, bool) or not isinstance(formula, str | None):
        raise _unreadable()
    return KeyRule(active=active, formula=(formula or "").strip())


def normalized(rule: KeyRule) -> KeyRule:
    """La règle telle qu'elle s'écrit : la formule sans blancs autour."""
    return KeyRule(active=rule.active, formula=rule.formula.strip())


def rule_problems(path: str, rule: KeyRule) -> list[Problem]:
    """Ce qui empêche d'enregistrer la règle : une règle active sans formule, une formule
    trop longue, qui ne s'analyse pas ou qui appelle une fonction inconnue. Le problème
    porte sur la formule (`field`)."""
    if not rule.formula:
        return [Problem(path, FORMULA_REQUIRED, field=FORMULA_KEY)] if rule.active else []
    problem = rule_problem(rule.formula)
    if problem is None:
        return []
    return [Problem(path, problem.code, problem.detail, field=FORMULA_KEY)]


def check(path: str, rule: KeyRule) -> None:
    """Refus nommé (`type_invalid`, avec les problèmes) d'une règle qui ne s'enregistre
    pas ; rien n'est écrit."""
    problems = rule_problems(path, rule)
    if problems:
        raise CartographieError("type_invalid", problems=problems)
