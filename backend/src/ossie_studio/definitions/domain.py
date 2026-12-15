"""Le domaine d'une définition : un domaine de la cartographie (ticket docflow 16148981, epic
« Définitions d'entreprise » b4ec4298).

Gael, 15/12/2026 : « Dans les définitions le domaine est un champs libre. c est normal ? »
Puis, entre une liste propre au glossaire, la liste des domaines de la cartographie et le
champ libre, il choisit **la liste de la cartographie** (`cartographie/domaines/`). Le
glossaire la lit, il ne la modifie jamais.

Le fichier d'une définition range le **slug** du domaine (`domaine: ventes`) : il ne change
jamais, alors que le libellé peut être renommé. Une valeur écrite avant ce ticket (le
libellé saisi à la main, « Ventes ») est lue avec souplesse :

1. un slug de domaine existant : ce domaine ;
2. sinon, le libellé d'un seul domaine, sans casse ni accents : ce domaine ;
3. sinon, une valeur **inconnue** : gardée telle quelle, montrée avec la mention « absent
   de la cartographie », signalée par un avertissement avant publication.

Enregistrer écrit le slug quand la valeur se résout : les anciennes valeurs se corrigent à
la prochaine modification. Une valeur inconnue est refusée, sauf celle que le fichier porte
déjà.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ossie_studio.definitions.folding import fold

DOMAIN_UNKNOWN = "definition_domain_unknown"


def resolve_domain(value: str, labels: Mapping[str, str]) -> str | None:
    """Le slug du domaine de la cartographie que `value` désigne, ou None (vide, ou valeur
    inconnue). `labels` : le libellé de chaque domaine, par slug."""
    value = value.strip()
    if not value:
        return None
    if value in labels:
        return value
    folded = fold(value)
    matches = [slug for slug, label in labels.items() if fold(label) == folded]
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class DomainNames:
    """Les domaines de la cartographie vus par une personne. `labels` sert toujours à
    résoudre ; il n'est montré qu'à qui lit la cartographie (`visible`), comme les noms des
    objets cités (ticket 8b25f7c6) : sinon, le slug tient lieu de libellé."""

    labels: Mapping[str, str]
    visible: bool = True

    def label(self, slug: str) -> str:
        return self.labels[slug] if self.visible else slug

    def payload(self, value: str) -> dict[str, object]:
        """Ce que l'API montre du domaine d'une définition : la valeur du fichier
        (`domain`), le slug du domaine désigné (`domain_slug`, None si inconnu ou vide) et
        le libellé à afficher (`domain_label` : celui du domaine, sinon la valeur)."""
        slug = resolve_domain(value, self.labels)
        label = self.label(slug) if slug is not None else value
        return {"domain": value, "domain_slug": slug, "domain_label": label}

    def options(self) -> list[dict[str, str]]:
        """Les domaines proposés au choix, triés par libellé affiché."""
        shown = [{"slug": slug, "label": self.label(slug)} for slug in self.labels]
        return sorted(shown, key=lambda d: (fold(d["label"]), d["slug"]))


def domain_to_write(asked: str, stored: str, labels: Mapping[str, str]) -> str | None:
    """Ce qu'il faut écrire pour le domaine demandé : le slug s'il se résout, rien s'il est
    vide, la valeur déjà rangée si elle n'a pas changé ; None : à refuser."""
    asked = asked.strip()
    if not asked:
        return ""
    slug = resolve_domain(asked, labels)
    if slug is not None:
        return slug
    return asked if asked == stored.strip() else None
