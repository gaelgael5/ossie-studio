"""Le nom exact à la place d'un nom deviné (Gael, 08/12/2026, après une introspection du
compagnon : « tu as eu des appels de primitive qui se sont soldés par des erreurs […]
comment on aurait pu éviter que tu te prennes un mur ? »). L'agent avait écrit `modele`
pour `carto_modele` et `target` pour le filtre `cible` : un refus qui propose le nom exact
lui évite un second essai à l'aveugle.

Les suggestions viennent du nom reçu : contenu dans un nom possible (`modele` →
`carto_modele`), proche à l'écriture (difflib), ou synonyme anglais d'un nom français de
l'application (`target` → `cible`).
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable

# Noms anglais qu'un agent devine, vers les noms français d'Ossie (filtres, champs).
SYNONYMS: dict[str, tuple[str, ...]] = {
    "target": ("cible",),
    "destination": ("cible",),
    "to": ("cible",),
    "from": ("source",),
    "origin": ("source",),
    "kind": ("nature", "kind"),
    "type": ("nature", "type"),
    "model": ("carto_modele", "modele"),
    "models": ("carto_modele",),
    "object": ("carto_objet",),
    "objects": ("carto_objet",),
    "process": ("processus",),
    "contract": ("contrat",),
    "rule": ("regle_tag", "regle_classification", "carto_regles"),
}


def suggestions(received: str, possible: Iterable[str], limit: int = 3) -> list[str]:
    names = list(dict.fromkeys(possible))
    wanted = received.strip().casefold()
    if not wanted:
        return []
    found: list[str] = []
    for synonym in SYNONYMS.get(wanted, ()):
        if synonym in names:
            found.append(synonym)
    found += [n for n in names if wanted in n.casefold() and n not in found]
    folded = {n.casefold(): n for n in names}
    for close in difflib.get_close_matches(wanted, list(folded), n=limit, cutoff=0.6):
        if folded[close] not in found:
            found.append(folded[close])
    return found[:limit]


def did_you_mean(received: str, possible: Iterable[str]) -> tuple[str, list[str]]:
    """La phrase à ajouter au message de refus, et les suggestions (vides : rien)."""
    found = suggestions(received, possible)
    if not found:
        return "", []
    return f" Vouliez-vous dire : {', '.join(found)} ?", found
