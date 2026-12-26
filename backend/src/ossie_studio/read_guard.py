"""Lire chaque élément d'une liste sans qu'un seul fichier fasse tomber la liste entière
(cause commune n° 3 de la campagne du 24/12/2026, enabler 95c13cb5).

Un fichier poussé par Git sans passer par l'écran peut avoir une forme que son lecteur
n'attend pas. Une lecture de liste ne répond plus 500 pour tout l'espace à cause de lui :
l'élément est écarté, l'exception est écrite au journal avec sa pile, et les autres
éléments sont rendus. Le fichier n'est pas avalé : la passe de validation le nomme
(`drafts.validation.guarded_file`), et c'est là que la personne le voit. Même famille que
`doc_index.service.index_guarded` et `sources.raw_index._file_facts_guarded`."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ossie_studio.sources.collect_core import log_crash


def each_readable[T, R](
    items: Iterable[T], read: Callable[[T], R], *, event: str, **context: object
) -> list[R]:
    """`read` de chaque élément, sans ceux qui lèvent (journalisés sous `event`).
    `Exception` et non `BaseException` : une interruption ou une annulation n'est
    jamais rattrapée."""
    out: list[R] = []
    for item in items:
        try:
            out.append(read(item))
        except Exception as exc:
            log_crash(event, exc, item=str(item), **context)
    return out
