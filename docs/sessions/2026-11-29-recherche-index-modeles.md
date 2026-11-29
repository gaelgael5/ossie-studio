# Recherche par l'index (6/6) : modèles, graphiques, règles, processus — ticket 3ad04bfc

## Ce qui change

`list_documents` lit l'index, sans parcourir le dépôt, pour `carto_modele`,
`carto_graphique`, `carto_regles` et `processus`. Les six familles « Recherche par
l'index » sont faites.

## Comment

- L'index garde le texte des modèles, graphiques et règles, et le résumé de chaque BPMN.
- Les problèmes d'un modèle se recalculent à la lecture, contre la cartographie de
  l'index : les contrôles lisent la cartographie par un protocole commun (`MapView`).
- Un accès commun aux fichiers (`repo_files.py`) sert la gouvernance et la cartographie.

## Correction de sécurité

Un modèle pouvait faire ouvrir un fichier hors du dépôt
(`regles: cartographie/regles/../../../x.rules.yaml`). Un chemin de règles ou de
graphique non valide n'est plus ouvert : il reste signalé et compte comme absent.

## Tests

`tests/test_index_search_models.py` : même réponse qu'avec les fichiers (12 cas, filtres
`contains` et `detail_of` compris, lectures de fichiers comptées), problèmes des modèles,
fichiers illisibles, fins de ligne CRLF, règles enregistrées dans le brouillon, processus
ajouté par un commit extérieur, modèle qui cite des règles hors du dépôt.
