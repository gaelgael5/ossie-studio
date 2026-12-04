"""Les ancres choisies des liens entre modules, hors de raw (epic « Raw hors du dépôt de
travail », ticket 1e5b3664).

La vue « Application » de l'Explorateur dessine un lien par dépendance d'un module
vers un autre module de la même source. Deux choses distinctes, rangées à deux endroits :

- les **liens** d'un module se calculent à la lecture, depuis son objet module en base
  (`parsers.application.module_links`, gardés s'ils visent un module présent dans la
  source) : ils suivent la dernière collecte, rien ne les écrit ;
- les **ancres choisies** à l'écran (un lien dont une ancre n'est pas `auto`, voir
  `custom_links`) sont du travail humain : elles vivent dans Git, dans
  `sources/<source>/views/<clé du module>.view.yaml` (même format, `validate_view`),
  écrites dans le brouillon de la personne (`put_module_link`). Un lien sans fichier
  ou sans entrée prend l'ancre par défaut (`view_links`).

La collecte ne produit donc plus de `.view.yaml` (avant, elle en tenait un par module sous
`raw/`, qu'elle synchronisait avec les liens). Un `.view.yaml` resté sous `raw/` dans un
dépôt d'avant l'epic n'est lu par personne.
"""

from __future__ import annotations

from ossie_studio.parsers.application import view_file
from ossie_studio.sources.paths import VIEWS_DIR, source_rel_dir


def module_view_path(source: str, key: str) -> str:
    """Le fichier des ancres choisies d'un module, relatif au dépôt de travail. Lève
    ValueError si le slug de la source est invalide (`source_rel_dir`)."""
    return f"{source_rel_dir(source)}/{VIEWS_DIR}/{view_file(key)}"
