# Un seul index : l'Explorateur raw lit l'index des documents — ticket ae14a99b

## Ce qui change

L'Explorateur raw (écran, vue « Modifications », recherche, graphe, détail) et ce que la
surface MCP en tire (`get_reference_graph`, niveaux de classification des sources,
curation, domaines) lisent l'index des documents. La table `raw_explorer_index` et son
code disparaissent (migration `0059`).

## Comment

- Les sources se reconstruisent depuis l'index (règles du ticket 1/6), puis relations
  virtuelles, tags et classifications se calculent sur toutes les sources, comme avant,
  avec la gouvernance lue dans le même index (ticket 5/6).
- Badges « nouveau » / « modifié » : écart avec la vue publiée de l'index.
- Le résultat est gardé en mémoire tant que l'empreinte des fichiers de `sources/` et
  `governance/` ne change pas.
- L'index garde maintenant aussi le texte des retraits de tags et de classifications.

## Tests

- Les tests existants de l'Explorateur passent. Deux tests portaient sur le mécanisme
  retiré et ont été adaptés sans changer ce qu'ils vérifient : réutilisation de l'index
  (on compte les reconstructions au lieu de lire `built_at` dans la table) et espace de
  noms gardé dans l'index (relu depuis l'index des documents). Le test de la
  sérialisation des entrées (aller-retour JSON pour la table) est retiré avec elle.
- `tests/test_explorer_index.py` : table absente, plus aucun code ne la cite, brouillon
  visible aussitôt avec ses badges, règle de tag du brouillon prise en compte.
