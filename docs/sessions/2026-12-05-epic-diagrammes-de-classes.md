# Session du 5 décembre 2026 — Epic « Diagrammes de classes et de datasets (intégration de urban-class) »

Suite de `2026-12-04-epic-salesforce.md`. Gael a demandé le développement de l'epic
`dfd37035` : tickets 1 à 5, dans l'ordre. Le ticket `27b4eb50` (« Conserver la mise en page
d'un diagramme de classes raw ») est à décider avec lui et le ticket `cdfe01cc` (clôture) se
fait avec lui : aucun des deux n'a été touché. Le travail a été confié à un agent seul, qui ne
pouvait pas poser de question : ce que Gael doit décider est noté ici et dans les fiches.

**Mise à jour du même jour** : le paquet `urban-class` a été publié dans l'après-midi (0.1.0,
puis 0.2.0). Le raccord (d06d6ace) est alors livré ; les diagrammes collectés (9cd9eff0) le
sont pour trois critères sur quatre ; le reste attend des corrections du composant.
La section « Suite du 5 décembre », en fin de note, dit l'état à jour ; quand elle contredit
ce qui suit, c'est elle qui vaut.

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

## Suite du 5 décembre : avec `urban-class` publié (0.1.0, puis 0.2.0)

Le paquet `urban-class` 0.1.0 est arrivé sur PyPI à 13:08 UTC, puis 0.2.0 à 15:38 UTC. Tout ce
qui précède dans cette note décrit l'état d'avant ; cette section dit ce qui a changé ensuite.
Les fiches docflow des six tickets portent le détail.

### État des tickets

| Ticket | État | Où |
|---|---|---|
| d06d6ace — raccord du composant | livré avec 0.2.0, `en_review` | poussé |
| 9cd9eff0 — diagrammes collectés | critères 1, 3 et 4 livrés ; critère 2 (PlantUML) bloqué ; `en_dev` | poussé |
| ca36a0b8 — diagramme d'un domaine | écran prêt, vu dans un navigateur avec 0.1.0, **non poussé** ; `en_dev` | branche locale |
| 5d908702 — datasets par référence | prêt avec l'écran ci-dessus, **non poussé** ; `nouveau` | branche locale |
| 3e4c5040 — diagramme de classes raw | écran non commencé ; `en_dev` | — |
| 9493835b — tracer une relation | non commencé, bloqué ; `nouveau` | — |

### Ce que livre le paquet, et ce qu'il ne livre pas (constaté dans le paquet)

Livré dès 0.1.0 : `urban_class.mount`, `urban_class.parse`, le rendu des genres `class` et `er`,
le placement automatique, la lecture seule, la sélection (`urban-class-select`), le tracé d'un
lien (`urban-class-connect`), les boîtes par référence (`schemaResolver`,
`REFERENCE_UNRESOLVED`), `exportSvg()`.

Ajouté par 0.2.0, hors lecture seule : déplacer une boîte à la souris ou aux flèches (position
écrite dans l'annexe), une boîte à outils (Entité ou Classe, Note, Relation), la touche Suppr,
le renommage d'une boîte, un bouton « Réorganiser » (affiché inactif en lecture seule). Côté
Python, rien ne change : `parse.py` est identique octet pour octet, comme la feuille ; le
module lit les neuf mêmes variables `--urban-class-*`.

Toujours absent en 0.2.0 : le mode `structure="host"` (la propriété existe, rien ne la lit ;
`urban-class-request` n'est jamais émis), l'import PlantUML, l'export PNG, le standard d'export
des composants urban-* (`export-capabilities.json`, `getExportCapabilities()`,
`exportDiagram()`). Le composant n'est donc pas ajouté au test
`test_composants_de_diagramme_au_standard_d_export`.

Défauts mesurés sur une page autonome (Chromium 153), signalés au coordinateur pour le backlog
`urban-class` :
- `dbd2a7cc` — les boîtes par référence sont placées avant d'avoir leur contenu, comme des
  boîtes vides, et gardent ces places : elles se chevauchent une fois le contenu chargé.
  **Non corrigé en 0.2.0**, mêmes mesures.
- `fdad3b99` — `autoLayout()` place d'après le texte, sans le contenu résolu. **Non corrigé.**
- `58071a9e` — en lecture seule, un double-clic sur un titre sélectionne son texte.
  **Non corrigé.**
- nouveau en 0.2.0 — hors lecture seule, un clic sur une boîte ne la sélectionne plus : le
  composant capture le pointeur à l'appui, et le clic arrive sur la zone du dessin. Il la
  sélectionnait en 0.1.0 ; en lecture seule, la sélection marche.

Un seul glisser, en 0.2.0, écrit dans l'annexe la position de la boîte déplacée et la place
calculée de toutes les autres : c'est ce que prévoit le contrat du composant. Avec des boîtes
par référence, ce sont les places qui se chevauchent qui sont écrites.

### Décisions de Gael du 5 décembre (rapportées par le coordinateur)

- Le défaut de placement se corrige dans le composant : pas de contournement dans Ossie
  (les attributs ne sont pas écrits dans le texte pour forcer les tailles). Les écrans des
  tickets ca36a0b8, 5d908702 et 3e4c5040 ne sont pas poussés d'ici là.
- Ticket 9493835b : on attend le mode « host » du composant ; aucun garde-fou dans Ossie.
- Ticket 9cd9eff0, critère 1 : validé avec deux fichiers `.mmd`. Les blocs Mermaid d'un
  Markdown ont leur ticket (945275bd).
- Fichiers d'un domaine : nouvelle norme de nommage (ticket 8962ed8d) ; les positions des
  boîtes iront dans des fichiers `<domaine>.class.yaml` (ticket 05744921), et non dans
  `extend.yaml`. Un diagramme consultable depuis un dataset a son ticket (947f7416).
- Les références d'un domaine se dessinent aussi dans les diagrammes (à faire quand le
  ticket ca36a0b8 reprend).
- « un nouveau package urban-class est relivré. réintègre le. » : passage à 0.2.0.

### Ce qui est poussé

Sur `claude/eloquent-newton-m6qqf0` : `7cc5377` (raccord, 0.1.0), `0161640` (diagrammes
collectés), `4d72494` (commentaire du bloc de variables), `522071c` (passage à 0.2.0).

- **Raccord** (d06d6ace) : dépendance `urban-class==0.2.0` (verrouillée depuis PyPI),
  `urban_class.mount(app, "/api/class")`, fichiers servis sans cache comme les autres
  éditeurs, chargeur `frontend/src/urbanClass.ts`. Chaque fichier d'or
  (`backend/tests/fixtures/urban_class/`) est lu par le vrai `urban_class.parse`
  (`backend/tests/test_urban_class_mount.py`).
- **Diagrammes collectés** (9cd9eff0) : `parsers/mermaid.py` lit les classes et les entités
  par `urban_class.parse` (version du parseur 1.0 → 1.1) ; `RawDiagramPage.tsx` dessine un
  diagramme Mermaid de genre `class` ou `er` par `<urban-class>` en lecture seule, à travers
  `components/ClassDiagram.tsx`, le seul endroit où Ossie crée l'élément. Un diagramme mal
  formé garde sa cause et le rendu d'avant ; un diagramme de classes PlantUML garde « rendu à
  venir ».

### Ce qui reste en local

La branche locale `worktree-agent-a691fbc9814705993-ticket2` (commit `83c6ab0`) porte l'écran
du diagramme d'un domaine (ca36a0b8) et les datasets par référence (5d908702) : génération par
référence, schéma d'un dataset, empreinte `revision`, onglet « Diagramme », panneau
« Propriétés », bandeau « Le modèle a changé » et « Recharger ». Elle n'est sur aucun dépôt
distant et date d'avant le passage à 0.2.0 et les dernières fusions de `dev`.

### Vérifications

Suites complètes sous le verrou `/tmp/ossie-tests.lock`, après `uv sync --frozen`. Les 15
erreurs de `mypy src` (`Found 15 errors in 4 files (checked 509 source files)`) sont celles
déjà connues, dans quatre fichiers hors epic ; l'avertissement de `npm run lint`
(`1 problem (0 errors, 1 warning)`) est l'ancien, dans `CurationPage.tsx`. Ces deux résultats,
`ruff check .` (`All checks passed!`) et `npm run typecheck` (code 0) sont les mêmes partout
où ils ont tourné : `ruff` et `mypy` sur `a088c99`, `0b4e274` et `522071c` ; typecheck et lint
sur les quatre commits.

| Commit | Ce qu'il porte | Backend | `npm test` |
|---|---|---|---|
| `a088c99` | 0.1.0, avant les fusions de `dev` | `4330 passed in 2805.54s (0:46:45)` | `Test Files 229 passed (229)`, `Tests 1894 passed (1894)` |
| `0b4e274` | 0.1.0, `dev` à `6becabc` | `4333 passed in 2796.63s (0:46:36)` | deux échecs puis `Test Files 230 passed (230)`, `Tests 1908 passed (1908)` |
| `08f7b64` | 0.1.0, `dev` à `6049e15` | non relancé : aucun fichier du backend ne diffère de `0b4e274` | `Test Files 231 passed (231)`, `Tests 1916 passed (1916)` |
| `522071c` | 0.2.0 | `4331 passed, 2 errors in 2951.95s (0:49:11)` | `Test Files 1 failed, 230 passed (231)`, `Tests 1 failed, 1915 passed (1916)` |

Écarts, tous hors de l'epic :
- **Test instable du frontend**, tombé sur `0b4e274` deux fois de suite (`Test Files 1 failed,
  229 passed (230)`, `Tests 1 failed, 1907 passed (1908)`), puis sur `522071c` :
  `src/cartographie/CartoObjects.test.tsx > Cartographie — fiche d'un objet (ticket 6f71bcba) >
  créer APP-BOUTIQUE de type Application (critère 1)` (attente du POST, délai d'une seconde).
  Relancé seul après chacune de ces deux suites : `56 passed (56)`. Il a son ticket (`d1833e5e`, cité par le
  coordinateur).
- **Deux erreurs de mise en place sur `522071c`** (`ERROR at setup`,
  `asyncio.exceptions.CancelledError` puis `TimeoutError`) :
  `tests/test_api_keys.py::test_avec_la_cle_le_client_voit_exactement_le_profil` et
  `tests/test_api_keys.py::test_emission_changement_revocation_journalises_sans_le_secret`.
  Relancé seul : `tests/test_api_keys.py`, `16 passed in 89.32s`. Pendant cette suite, la
  machine portait aussi l'application lancée pour les essais dans le navigateur et le travail
  d'un autre agent.

`522071c` a été poussé sans seconde suite complète, sur décision du coordinateur : « Un échec
hors de ton changement, de type délai ou instable connu, et qui passe relancé seul, ne bloque
pas la poussée : il se documente. » Avant la poussée, les tests qui portent sur ce que 0.2.0
touche ont été relancés seuls, avec `urban-class` 0.2.0 installé :
`tests/test_urban_class_mount.py` 12 passés (dont les huit fichiers d'or lus par
`urban_class.parse`), `tests/test_editor_assets.py` 2, `tests/test_diagrams_class_er.py` 13,
`tests/test_diagrams_plantuml_mermaid.py` 19, `tests/test_domain_diagram.py` 13,
`tests/test_domain_diagram_api.py` 4, `tests/test_raw_class_diagram.py` 14 ; frontend :
`ClassDiagram.test.tsx` 7, `RawDiagramPage.test.tsx` 9, `assetBuild.test.tsx` 5,
`diagramTextMermaid.test.ts` 13 (`Test Files 4 passed (4)`, `Tests 34 passed (34)`).

Vu dans Chromium (`fr-FR`), application lancée sur une base jetable, source collectée posée
comme dans les tests (`forge_collect`), avec 0.1.0 puis de nouveau avec 0.2.0 : le diagramme de
classes et le diagramme entité-relation de deux fichiers `.mmd` dessinés par `<urban-class>` en
lecture seule (boîtes, attributs, relations, note) ; la recherche « lignecommande » trouve le
diagramme de classes, « entrepot » le diagramme d'entités ; un diagramme de classes mal formé
garde « Diagramme mal formé » et l'erreur de Mermaid, sans le composant ; un PlantUML de classes
garde « Rendu à venir » ; une séquence garde le rendu Mermaid ; la lectrice voit les mêmes
diagrammes ; aucune erreur dans la console. Avec 0.2.0, la barre du composant montre en plus un
bouton « Réorganiser », inactif en lecture seule.

Non vérifié : l'écran du domaine (branche locale) n'a pas été revu dans un navigateur avec
0.2.0. Les trois défauts du composant et le nouveau défaut de 0.2.0 sont mesurés sur une page
qui ne charge que les fichiers du paquet, pas dans l'application.

### Pour reprendre

1. Quand `urban-class` corrige `dbd2a7cc` : monter la version, revoir l'écran du domaine
   dans un navigateur (plus de chevauchement), fusionner la branche locale (conflits attendus
   dans `components/ClassDiagram.tsx`, `locales/*.ts` et `styles.css` : garder la version
   poussée de `ClassDiagram.tsx` et la réunion des clés), dessiner les références du domaine,
   lancer les suites, pousser ; puis écrire l'écran du ticket 3e4c5040 (générateur par
   référence, route du schéma d'un objet raw, vue dans `RawExplorer.tsx`).
2. Quand le composant a le mode « host » et sélectionne de nouveau au clic hors lecture
   seule, et que les tickets 8962ed8d puis 05744921 sont traités : déplacement et rangement de
   la mise en page (critères 2 et 3 de ca36a0b8), puis ticket 9493835b.
3. Quand le composant importe le PlantUML : critère 2 de 9cd9eff0.
