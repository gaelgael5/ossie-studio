# Tests du serveur : quoi lancer, et quand

La suite complète du serveur (`backend/tests`, plus de 4 500 tests) met trois quarts
d'heure. On ne la rejoue donc pas à chaque changement : les tests sont rangés en
**blocs**, un par grand sujet de l'application, et on lance ceux que le changement touche.

## La règle

| Moment | Quoi lancer | Commande |
| --- | --- | --- |
| Pendant le travail, et avant une demande de fusion vers `dev` | les blocs touchés par le changement, plus les tests sans base | `scripts/tests-serveur.py changement` |
| Avant une demande de fusion vers `main` | tous les tests | `scripts/tests-serveur.py tout` |

Le détail de ce que la commande « changement » décide, à partir des fichiers modifiés
par rapport à `dev` (commits, travail en cours et fichiers neufs) :

- un fichier de code dans un dossier rattaché à un bloc : ce bloc, et les tests sans base ;
- un fichier de test modifié seul : son bloc ;
- un fichier partagé par toute l'application (`app.py`, `db/` et les migrations,
  `slugs.py`, `models.py`, `errors.py`, `backend/tests/conftest.py`, les aides de
  tests, `backend/pyproject.toml`...) ou un fichier qui n'est rattaché à aucun bloc :
  tous les tests. Dans le doute, on lance plus, jamais moins ;
- seulement des fichiers de l'écran (`frontend/`) ou de la documentation : aucun test
  du serveur (la commande le dit) ;
- aucun fichier modifié : rien à lancer (la commande le dit).

Les tests de l'écran ne sont pas concernés (`npm test` dans `frontend/`).

## Les commandes

Elles se lancent avec l'interpréteur du venv du serveur (celui qui a pytest) :

```
backend/.venv/bin/python scripts/tests-serveur.py liste                 # les blocs
backend/.venv/bin/python scripts/tests-serveur.py bloc cartographie     # un bloc
backend/.venv/bin/python scripts/tests-serveur.py bloc mcp sans-base    # plusieurs
backend/.venv/bin/python scripts/tests-serveur.py changement            # selon le changement
backend/.venv/bin/python scripts/tests-serveur.py changement --dry-run  # dit quoi lancer, sans lancer
backend/.venv/bin/python scripts/tests-serveur.py tout                  # la suite complète
```

Ce qui suit `--` est transmis à pytest (`... bloc mcp -- -x`). Un nom de bloc inconnu
affiche la liste des blocs et ne lance rien. Sur la machine de test, on peut aussi
appeler pytest directement depuis `backend/` : `pytest --bloc cartographie --bloc sans-base`
pour un bloc, `pytest` tout court pour la suite complète.

## Les blocs

Un fichier de test appartient à un seul bloc. Les tests qui n'utilisent aucune base
PostgreSQL forment la famille **sans-base**, tous fichiers confondus : un fichier qui
mêle les deux a ses tests avec base dans son bloc, et ses tests sans base dans
`sans-base`. La somme des blocs et de `sans-base` est la suite complète.

La liste, les motifs de fichiers et la correspondance « dossier de code, bloc » sont
écrits à **un seul endroit** : `backend/tests/blocks.py` (`scripts/tests-serveur.py liste`
l'affiche). Les blocs : cartographie, domaines, referentiels, contrats, imports,
collecte-parseurs, raw-classification, index-gouvernance, mcp, compagnons,
comptes-droits, publication-brouillon, socle.

## Ajouter un test

- Un nouveau fichier `test_*.py` doit entrer dans le motif d'un bloc (sinon la
  collecte échoue, avec le nom du fichier : un test ne peut pas être oublié). Ajouter son
  nom, ou un motif, dans le bloc de son sujet, dans `backend/tests/blocks.py`.
- Un test est « sans base » tant que ses fixtures n'utilisent pas `test_database`.
  Si un test crée lui-même sa base sans cette fixture, déclarer son fichier dans
  `DB_WITHOUT_FIXTURE`. Contrôle : `bloc sans-base` lancé sur une machine sans
  PostgreSQL doit passer en entier.
- Un nouveau dossier de code qui doit lancer un bloc précis s'ajoute dans
  `CODE_BLOCKS` ; tant qu'il n'y est pas, un changement dedans lance tous les tests.
