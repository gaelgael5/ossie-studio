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

Ces commandes répartissent les tests sur **un lanceur par cœur** de la machine (voir
« En parallèle » plus bas). `--lanceurs N`, placé avant la commande, en change le nombre ;
`--lanceurs 1` lance tout dans un seul processus, sans parallèle :

```
backend/.venv/bin/python scripts/tests-serveur.py --lanceurs 2 bloc mcp
backend/.venv/bin/python scripts/tests-serveur.py --lanceurs 1 tout
```

Ce qui suit `--` est transmis à pytest (`... bloc mcp -- -x`). Un nom de bloc inconnu
affiche la liste des blocs et ne lance rien. Sur la machine de test, on peut aussi
appeler pytest directement depuis `backend/` : `pytest --bloc cartographie --bloc sans-base`
pour un bloc, `pytest` tout court pour la suite complète. Appelé ainsi, pytest reste
dans un seul processus ; ajouter `-n 4` (ou `-n auto`, un par cœur) pour le parallèle.

**Jamais deux suites complètes à la fois sur la même machine** : une suite en parallèle
occupe déjà tous les cœurs, une seconde ralentit les deux et fait dépasser les délais
d'attente de certains tests. Sur les machines de test partagées, lancer la suite sous
`flock /tmp/ossie-tests.lock ...`.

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

## Les deux passes : une base construite une fois, puis une base neuve pour les tests tombés

Toute commande ci-dessus (et `pytest` tout court, un bloc, un fichier ou un seul test
`pytest tests/test_x.py::test_y`) fait les deux passes ; il n'y a rien à ajouter.

**Première passe.** Les migrations sont jouées une seule fois, sur une **base modèle**
(`otest_tpl_<empreinte>`). L'empreinte couvre les fichiers de migration et le code qui
les joue : tant qu'ils ne changent pas, le modèle est gardé d'un lancement à l'autre
(un test seul ne rejoue donc pas les migrations). Le lancement copie le modèle une fois
dans une **base de travail**, et avant chaque test cette base est remise dans l'état
exact d'une base qui vient d'être migrée :

- les connexions laissées ouvertes par le test précédent sont coupées (transaction ou
  verrou compris) ;
- si le test précédent a touché au schéma (table supprimée, colonne ajoutée, transaction
  préparée...), la base est jetée et recopiée du modèle ;
- sinon toutes les tables sont vidées, les lignes posées par les migrations remises
  telles quelles et les compteurs d'identifiants remis à leur valeur de départ.

Aucune donnée ne passe d'un test à l'autre. L'application, elle, est toujours démarrée
pour chaque test : elle trouve la base déjà migrée et n'a rien à rejouer. Chaque test
garde ses propres dossiers (`tmp_path`). Un test qui n'utilise pas de base ne déclenche
ni construction ni vidage.

**Mise de côté.** Un test qui échoue à la première passe n'est pas compté comme un
échec : il est mis de côté (lettre `R`, « mis de côté » dans le décompte) et la passe
continue.

**Deuxième passe.** À la fin, les tests mis de côté sont rejoués un par un, chacun avec
une base toute neuve construite comme avant le changement (base vide, migrations jouées
par l'application au démarrage). Si aucun test n'est tombé, elle n'est pas lancée, et le
résultat le dit.

**Résultat.** En fin de sortie, sous « Deux passes : résultat » :

- le nombre de tests réussis à la première passe ;
- **Réussis seulement à la deuxième passe**, nommés un par un avec l'erreur de la première
  passe en une ligne. Ce ne sont pas des succès silencieux : un test qui revient souvent
  ici est instable, ou dépend de ce que laisse un autre test. Pour en chercher la cause,
  le relancer seul, puis avec `--base-neuve` ;
- **Échoués aux deux passes** : eux seuls font échouer le lancement. L'erreur affichée
  dans `FAILURES` est celle de la deuxième passe.

Les trois listes complètes, avec l'erreur entière de la première passe de chaque test
mis de côté, sont écrites dans `backend/.resultat-tests.txt` (ignoré par Git), réécrit à
chaque lancement.

Les tests qui ont besoin d'une base vide, non migrée (ceux qui jouent eux-mêmes des
migrations, comme `test_migrate.py`), portent la marque `@pytest.mark.base_vierge` : ils
reçoivent une base neuve aux deux passes.

**L'ancien comportement** : `--base-neuve` donne une base neuve à chaque test du
lancement, une seule passe (plus lent, mais sans aucune base réutilisée) :

```
backend/.venv/bin/python scripts/tests-serveur.py bloc mcp -- --base-neuve
pytest tests/test_x.py::test_y --base-neuve
```

Avec `-x` ou `--maxfail`, seuls les échecs de la deuxième passe comptent : la première
passe va toujours au bout.

### Bases laissées derrière un lancement interrompu

Les bases d'un lancement s'appellent `otest_<machine>_<processus>_...`. Au lancement
suivant, celles d'un processus mort de la même machine sont supprimées d'elles-mêmes
(Ctrl-C, arrêt brutal). Ne sont jamais supprimées d'elles-mêmes : les modèles
`otest_tpl_...` d'anciennes migrations, les bases d'une autre machine ou d'un autre
conteneur, et celles de l'ancien nommage (`test_<hasard>`, avant décembre 2026). Pour les
supprimer à la main, **quand aucun lancement de tests ne tourne sur ce PostgreSQL** (les
bancs des agents partagent le même) :

```sql
-- liste
SELECT datname FROM pg_database WHERE datname LIKE 'otest\_%' OR datname ~ '^test_[0-9a-f]{32}$';
-- suppression d'une base
DROP DATABASE "<nom>" WITH (FORCE);
```

Supprimer un modèle `otest_tpl_...` est sans risque hors lancement : le suivant le
reconstruit (quelques secondes).

## En parallèle : un lanceur par cœur

Les commandes de `scripts/tests-serveur.py` répartissent la première passe sur plusieurs
**lanceurs** (des processus pytest, outil `pytest-xdist`) qui tournent en même temps,
un par cœur par défaut. Un lanceur qui a fini sa part reprend des tests à un autre
(`--dist worksteal`) : aucun cœur ne reste inoccupé à la fin.

- **Une base par lanceur.** Chaque lanceur copie le modèle dans sa propre base de
  travail, et la vide entre deux de ses tests comme décrit plus haut. Deux lanceurs
  n'écrivent jamais dans la même base. Le modèle est commun, en lecture seule. Le
  résultat donne une ligne par lanceur, avec le nom de sa base.
- **La deuxième passe ne change pas.** Le processus de départ (le « chef d'orchestre »)
  reçoit les rapports des lanceurs. Quand ils ont fini, il rejoue lui-même, un par un,
  les tests mis de côté, chacun avec une base neuve, puis écrit les trois listes. Un
  lanceur qui meurt en plein test (le test fait tomber son processus) est remplacé, et
  ce test est mis de côté comme un autre.
- **Rien d'autre de partagé.** Chaque test a ses dossiers (`tmp_path`, distincts d'un
  lanceur à l'autre), les ports ouverts par les tests sont tirés au hasard par le
  système (port 0), les dépôts Git des tests sont dans leur `tmp_path`.
- **Avec un seul lanceur** (`--lanceurs 1`, ou pytest sans `-n`), tout se passe dans un
  seul processus, exactement comme avant le parallèle.

Un test qui ne supporterait pas le parallèle se signale par sa présence répétée dans
« Réussis seulement à la deuxième passe » (la deuxième passe est toujours faite par un
seul processus) : le relancer avec `--lanceurs 1` pour vérifier.

### Lancement interrompu

Ctrl-C arrête le chef d'orchestre et les lanceurs ; chaque lanceur supprime sa base de
travail en partant. Après un arrêt brutal (`kill -9`, conteneur arrêté), les bases des
lanceurs morts sont supprimées au lancement suivant (voir plus bas). S'il reste des
lanceurs vivants (cas d'un chef d'orchestre tué seul), ils s'arrêtent d'eux-mêmes ; pour
vérifier : `pgrep -af "pytest|execnet"`, et les arrêter par `pkill -f execnet` si besoin.
