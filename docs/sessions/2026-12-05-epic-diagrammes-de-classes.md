# Session du 5 décembre 2026 — Epic « Diagrammes de classes et de datasets (intégration de urban-class) »

Suite de `2026-12-04-epic-salesforce.md`. Gael a demandé le développement de l'epic
`dfd37035` : tickets 1 à 5, dans l'ordre. Le ticket `27b4eb50` (« Conserver la mise en page
d'un diagramme de classes raw ») est à décider avec lui et le ticket `cdfe01cc` (clôture) se
fait avec lui : aucun des deux n'a été touché. Le travail a été confié à un agent seul, qui ne
pouvait pas poser de question : ce que Gael doit décider est noté ici et dans les fiches.

Les **règles de Gael restent valables** : fusion sur `dev` décidée par Gael, pas de PR sans sa
demande, jamais `--force` ni rebase, pas deux suites en même temps, passage en Done décidé par
Gael, clôtures avec Gael uniquement.

**Le fait qui commande toute la session : le composant `urban-class` n'est pas publié sur
PyPI.** L'adresse `https://pypi.org/pypi/urban-class/json` a répondu 404 à chaque
interrogation, de 08:26 à 11:59 UTC (à la main, puis toutes les 5 minutes pendant les deux
suites, puis pendant l'attente de 30 minutes prévue une fois le reste fini). **Aucun ticket
n'est donc livré** : la règle de la session était qu'un ticket n'est livré que si ses critères
sont vérifiés avec le vrai paquet publié. Aucun paquet de remplacement, aucune copie du code
du composant, aucune installation depuis Git.

Ce qui a été fait est la part qui ne dépend pas du composant : le texte des diagrammes généré
côté serveur, la reconnaissance du genre des diagrammes collectés, les variables de style.
**Ce code est inerte : rien de nouveau n'est visible à l'écran.**

Branche : `claude/eloquent-newton-m6qqf0` (poussée ; dernier commit de code `8ec764d`, cette
note est le commit suivant). **Rien de l'epic n'est fusionné sur `dev`, aucune PR n'a été
ouverte par cette session.** La PR #50 (`d56ed89`), faite hors de cette session, a porté sur
`dev` le zoom du treemap, le correctif des migrations ci-dessous et la montée des composants
`urban-*` ; les commits de l'epic sont arrivés sur la branche après elle. `dev` a encore avancé
ensuite (`e1c6e82`) : la branche n'a pas repris ces commits, les règles de la session
n'autorisant que la fusion de la branche elle-même.

## Correctif hors epic : `dev` ne démarrait plus

Au départ de la session, `dev` (`66d2721`, PR #49) portait **deux migrations numérotées
0079** : `0079_user_welcome.sql` (arrivée sur `dev` le 4/12 au soir) et
`0079_salesforce_connections.sql` (arrivée par la PR #49 le 5/12 au matin). L'application
refusait de démarrer (`Numéro de migration en double : 0079`) et tout test qui la démarre
échouait. Correctif : la migration Salesforce est renommée
`0080_salesforce_connections.sql` (commit `f42d74f`, repris sur la branche par `f3d8e56`, puis
sur `dev` par la PR #50). `0079_user_welcome.sql` garde son numéro : elle était la première
sur `dev`, et un test la désigne par son nom. Depuis, `dev` a renuméroté en 0081 la migration
des configurations d'inscription (`e1c6e82`, hors de cette session) : les numéros ne se
recouvrent pas entre `dev` et la branche.

**À savoir** : une base qui aurait déjà joué la migration Salesforce sous le numéro 0079
(déploiement de la branche Salesforce avant sa fusion) ne correspond plus aux fichiers ; à
vérifier avant de déployer sur une telle base.

## État des tickets

| # | Ticket | Commits | État |
|---|---|---|---|
| 1 | d06d6ace — Raccorder le composant urban-class (enabler) | `bfc5db5` | **en_cours** — attend la publication du paquet |
| 2 | ca36a0b8 — Diagramme d'un domaine : vue entité-relation | `d36178b`, `d419f09` | **en_dev** — attend le paquet et deux décisions de Gael |
| 3 | 9493835b — Créer, modifier et retirer une relation depuis le diagramme | — | **nouveau** — non commencé |
| 4 | 3e4c5040 — Explorateur raw : diagramme de classes | `f06ba76`, `d419f09` | **en_dev** — attend le paquet |
| 5 | 9cd9eff0 — Diagrammes collectés : genre reconnu et affichage | `5fe60c3` | **en_dev** — attend le paquet |
| — | 5d908702 — Datasets par référence dans les diagrammes | — | **nouveau** — créé par Gael pendant la session (11:03 UTC), non confié, non traité |
| — | 27b4eb50 — Conserver la mise en page d'un diagramme de classes raw | — | à décider avec Gael, non traité |
| — | cdfe01cc — Clôture de l'epic | — | avec Gael, non traité |

Chaque fiche des tickets 1 à 5 a reçu sa section « Réalisation » (fait, attentes, décisions,
questions, vérifications, non vérifié) ; celle du ticket 3, non commencé, une section « État
au 5 décembre ». Aucun ticket n'est passé en `en_review`.

## Ce qui a changé pendant la session, côté composant

Lu dans le backlog `urban-class` (lecture seule), état du 5/12 à 11:33 UTC :
- « Done » : squelette, parseurs `classDiagram` et `erDiagram`, rendus SVG des deux genres,
  vue source, parseur Python `urban_class.parse`, tracer une relation
  (`urban-class-connect`), `insertRelation` par clef d'objet, boîtes par référence
  (`schemaResolver`).
- « En dev » : sélection et propriétés, ajout et suppression de boîtes.
- « Nouveau » : **publier le paquet 0.1.0 sur PyPI**, déplacer une boîte, mode
  `structure="host"`, zoom / annuler / lecture seule, réorganisation automatique, import
  PlantUML, exports.

Deux évolutions du contrat ont été décidées par Gael le 5 décembre, après l'écriture du code
de cette session :
- **`insertRelation` par clef d'objet** : `from` et `to` peuvent être `{ cle: "…" }`, résolus
  par `items.<id>.reference.cle` de l'annexe. La fiche du ticket 3 a été complétée en ce sens
  (version 2, 11:03 UTC).
- **Boîtes par référence** : une boîte marquée `contenu: reference` dans l'annexe ne porte
  plus ses membres dans le texte Mermaid ; le composant les demande à l'hôte
  (`schemaResolver`, qui rend un JSON Schema) et les convertit lui-même. Le ticket `5d908702`
  de cet epic en est le pendant côté Ossie.

Conséquence pour le code écrit ici : le texte généré écrit aujourd'hui les attributs de
chaque entité et de chaque classe, comme les fiches `ca36a0b8` et `3e4c5040` le demandent. Si
les boîtes passent par référence, il ne déclarerait plus que les boîtes et les relations, et
l'annexe devrait porter `reference` (`cle`, `type`, `nom`) et `contenu: reference` — celle que
sait écrire `diagram_text.layout_extend` ne porte que les positions. Rien de cela n'est
codé : c'est la première question pour Gael.

## Ce qui existe

### Diagramme d'un domaine (ca36a0b8)
- `backend/src/ossie_studio/domains/diagram.py` : `domain_diagram(domain)` écrit l'`erDiagram`
  Mermaid d'un domaine — une entité par dataset, ses champs typés avec `PK` et `FK`, une
  relation par relationship (`FROM }o--|| TO : "nom"`, le côté `from` étant le côté
  « plusieurs »), chacune précédée de son identifiant `%% @r-…`. Jamais stocké.
- `GET /api/spaces/{space}/branches/{branch}/domains/{name}/diagram` (droit
  `curation:read`) : le texte, et la correspondance entre les identifiants du dessin et les
  datasets et relationships du domaine.
- `backend/src/ossie_studio/diagram_text.py` : ce que partagent les deux diagrammes générés
  (noms Mermaid sûrs, libellés, identifiants de relation, traduction entre positions rangées
  par nom et annexe du composant).
- **La mise en page n'est ni stockée ni servie** : la fiche demande la validation de Gael
  avant de coder son rangement.

### Diagramme de classes de l'Explorateur raw (3e4c5040)
- `backend/src/ossie_studio/sources/class_diagram.py` : le graphe des références de la vue
  graphe écrit en `classDiagram` — une classe par objet avec ses propriétés typées, une
  association par référence avec sa cardinalité, l'héritage dessiné comme tel (l'index le
  distingue), un type externe en classe vide `<<external>>`.
- `GET /api/spaces/{space}/branches/{branch}/raw-explorer/{slug}/class-diagram` (droit
  `sources:read`, mêmes contrôles et même plafond de 40 que `/graph`).

### Diagrammes collectés (9cd9eff0)
- Les genres `class` et `er` étaient déjà reconnus par les parseurs `mermaid` et `plantuml`,
  par des chaînes en dur ; ils sont maintenant nommés (`KIND_CLASS`, `KIND_ER` dans
  `parsers/diagrams.py`). Les versions des parseurs ne changent pas.
- `backend/tests/test_diagrams_class_er.py` fixe la reconnaissance du genre, les noms des
  classes et des entités, la recherche par nom de classe et l'erreur `syntax`.

### Raccord du composant (d06d6ace)
- `frontend/src/styles.css` : le bloc des variables `--urban-class-*`, sans effet tant
  qu'aucun élément `<urban-class>` n'est affiché. Rien d'autre : ni dépendance, ni montage
  `/api/class`, ni chargeur.

### Frontend
- `frontend/src/apiClient.ts` : `getDomainDiagram` et `getRawClassDiagram`, que rien n'appelle
  encore.
- `frontend/src/diagramTextMermaid.test.ts` : les fichiers d'or du backend
  (`backend/tests/fixtures/urban_class/`) sont relus par la bibliothèque Mermaid 11.17.2 du
  frontend, qui dit ce qu'elle en comprend (entités, clés, sens des relations, attributs,
  cardinalités, héritage). Le texte généré est donc du Mermaid que Mermaid sait lire ; **que
  le composant le lise n'est pas vérifié**.

## Méthode
Un agent seul, dans un arbre de travail à part (branche locale
`worktree-agent-a691fbc9814705993`), poussé sur `claude/eloquent-newton-m6qqf0` après fusion
de ce que la branche avait reçu entre-temps (zoom du treemap, montée des composants
`urban-*`). Les suites complètes ont tourné sous le verrou partagé `/tmp/ossie-tests.lock`.

Faits sur Mermaid vérifiés par essai contre Mermaid 11.17.2 (mots que les grammaires
`erDiagram` et `classDiagram` refusent comme noms, `%` refusé dans un libellé d'entité,
`classDiagram` seul refusé) et dans sa documentation servie par Context7 (libellés entre
crochets, clés `PK`/`FK`/`UK`, génériques en `~`), pas de mémoire.

## Vérifications

**Suite complète sur le commit `d419f09`** (même arbre que `8ec764d`, le commit poussé), sous
le verrou, après `uv sync --frozen` (montée des composants `urban-*`) :
- backend, `python -m pytest -q -p no:cacheprovider` : **`4271 passed in 2661.41s (0:44:21)`** ;
- `ruff check .` : `All checks passed!` ;
- `mypy src` : `Found 15 errors in 4 files (checked 507 source files)` — les 15 erreurs déjà
  connues, aucune dans les fichiers de l'epic ;
- frontend, `npm run typecheck` : code 0 ; `npm run lint` : `1 problem (0 errors, 1 warning)`,
  l'avertissement ancien de `CurationPage.tsx` ; `npm test` : **`Test Files 225 passed
  (225)`, `Tests 1836 passed (1836)`**.

**Une première suite, sur le commit `1b786b1`** (avant la montée des composants), n'était pas
verte : backend `4269 passed, 1 error in 2486.02s (0:41:26)`, frontend `1 failed | 1835
passed (1836)`. Les deux tests sont hors de l'epic et passent seuls :
- `tests/test_signup_domain_rules.py::test_regle_enregistree_normalisee_avec_les_acces_de_l_equipe`
  (dépassement du délai de 5 s au démarrage de l'application de test) : relancé seul,
  `1 passed in 47.98s` ; son module entier, `14 passed` ;
- `src/cartographie/CartoObjects.test.tsx > Cartographie — fiche d'un objet (ticket 6f71bcba)
  > créer APP-BOUTIQUE de type Application (critère 1)` : fichier relancé seul, 56 tests
  passés.
Ni l'un ni l'autre n'a échoué dans la seconde suite. Un rendu Chromium (les captures
ci-dessous) tournait au début de la première : la charge est l'explication probable, non
démontrée.

**Tests de l'epic**, compris dans la suite : `tests/test_domain_diagram.py` et
`tests/test_domain_diagram_api.py` (17), `tests/test_raw_class_diagram.py` (14),
`tests/test_diagrams_class_er.py` (10), `src/diagramTextMermaid.test.ts` (13). Les quatre
modules du backend relancés seuls sur `8ec764d` en fin de session : `41 passed in 69.91s`.

## Non vérifié
- **Rien n'est vérifié avec le composant `urban-class`** : aucun critère d'acceptation d'aucun
  ticket ne l'est donc au sens de la session.
- Aucun écran n'a été vu dans un navigateur : rien de nouveau n'est affiché. Les seules
  captures sont celles des fichiers d'or dessinés par la bibliothèque Mermaid (pas par le
  composant), dans le dossier temporaire de la session, qui peut être vidé :
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-er-expedition.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-er-noms_libres.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-er-vide.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-class-commande.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-class-noms_et_types.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-class-seule.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-class-tables.png`
  - `/tmp/claude-0/-home-user-ossie-studio/a827557f-f98a-5615-a424-2d2d84e6fb85/scratchpad/captures/mermaid-class-tronque.png`
- Le contrat du composant lu pendant la session est un brouillon (v1), qui a bougé dans la
  journée. Les identifiants `%% @r-…`, la forme de l'annexe (`items.<id>.position`) et les
  noms des variables `--urban-class-*` en viennent : à revérifier contre le paquet publié.
- Le français des messages à venir (aucun écran n'en porte encore).

## Questions pour Gael

Par ordre d'importance.

1. **Attributs écrits dans le texte, ou boîtes par référence ?** (tickets `ca36a0b8`,
   `3e4c5040`, `5d908702`). Les fiches des tickets 2 et 4 demandent les champs et les
   propriétés comme attributs du texte généré ; la décision du 5 décembre les fait venir du
   composant par `schemaResolver`. Faut-il livrer les tickets 2 et 4 avec les attributs dans
   le texte puis les retirer avec `5d908702`, ou passer directement aux références ? La
   réponse dit quelle part du code de cette session reste.
2. **Rangement de la mise en page du diagramme d'un domaine** (`ca36a0b8`, validation
   demandée par la fiche) : la clé `diagramme: { positions: { <dataset>: { x, y } } }` dans
   `domaines/<nom>.extend.yaml` est-elle validée ? Le schéma de ce fichier refuse aujourd'hui
   toute clé inconnue à sa racine ; rien n'est codé.
3. **Critère 1 du ticket `9cd9eff0`** : il parle d'un `.md` contenant deux blocs, or les
   blocs Mermaid d'un fichier Markdown ne sont pas collectés comme diagrammes (seuls les
   `.mmd` et `.mermaid` le sont). Collecter ces blocs (mécanisme nouveau), les dessiner dans
   la vue du document, ou lire « `.mmd` » ?
4. **PlantUML de genre `er`** : le contrat ne convertit que les diagrammes de classes
   PlantUML ; garder pour eux le rendu actuel ? Et faut-il afficher aussi les séquences
   collectées par `<urban-sequence>` (elles ne le sont pas aujourd'hui) ?
5. Diagramme d'un domaine : marque des datasets virtuels (libellé ou icône) ; dessiner ou non
   les `references` du domaine et les clés uniques.
6. Diagramme de classes raw : visibilités, `<<external>>`, format préféré au type JSON ; pour
   une table, type JSON Schema ou type de la base (`x-db-type`).

## Pour reprendre

1. Vérifier PyPI. Quand `urban-class` est publié : le télécharger dans un dossier vide, le
   lire, et comparer au contrat ce que le code d'ici suppose — `urban_class.mount`,
   `urban_class.parse`, noms des fichiers servis, variables `--urban-class-*`, forme de
   l'annexe, identifiants de relation `%% @r-…`.
2. Ticket 1 (`d06d6ace`), sur le modèle de `urban-sequence` : dépendance et `uv lock` (hors de
   toute suite), `urban_class.mount(app, "/api/class")`, entrée dans
   `backend/tests/test_editor_assets.py`, chargeur du frontend, test « servi et élément
   défini ».
3. Faire lire chaque fichier d'or de `backend/tests/fixtures/urban_class/` par le vrai
   `urban_class.parse` : c'est la vérification qui manque à tout le texte généré.
4. Tickets 2, 4 et 5 : les écrans, selon les réponses aux questions 1 à 3 ; puis le ticket 3,
   puis `5d908702`.
5. Pour `27b4eb50` (mise en page d'un diagramme de classes raw) : l'identifiant d'une classe
   dépend du voisinage affiché (rang `_2` d'un homonyme) ; la réponse de l'API donne pour
   chaque classe sa source et son fichier (`slug`, `file`), qui sont stables. L'ensemble des
   boîtes change avec l'objet ouvert et la profondeur : ranger la mise en page par objet
   ouvert ou une fois pour toute la source est à décider.
