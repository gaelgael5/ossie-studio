"""Caches gardés par des modules pour la durée du processus.

Vidés après la restauration d'une sauvegarde (ticket 2f779193, piège 11) : la base et les
volumes ont changé sous eux, sans que le processus redémarre. Les caches dont la clé est
le contenu lui-même (une empreinte de blob, un texte de règle) restent justes et ne sont
pas listés ici.
"""

from __future__ import annotations

from ossie_studio.cartographie import value_history
from ossie_studio.contrats import raw as contrats_raw
from ossie_studio.doc_index import passes as doc_index_passes


def clear_process_caches() -> None:
    # Vues dont une passe complète a tourné : sans cela, une vue de l'instance restaurée
    # serait tenue pour validée sans avoir été relue (l'index est vide après restauration).
    doc_index_passes._FULL_PASS_DONE.clear()
    # Catalogues du raw par espace, gardés tant que l'empreinte du raw ne change pas.
    contrats_raw._CATALOGS.clear()
    value_history._cache.clear()
