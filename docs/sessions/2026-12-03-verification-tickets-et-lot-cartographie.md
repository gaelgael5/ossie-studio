# Session du 3 décembre 2026 — Vérification des tickets « En cours », lot de cinq features

Workspace docflow `ossie-studio`, bloc `backlog`. Note écrite pour reprendre sans perte
après un reset ; elle fait suite à `2026-12-02-sauvegarde-brouillon-et-diagrammes-de-sequence.md`,
dont les **règles de Gael restent valables** (fusion sur `dev` décidée par Gael, pas de PR
sans sa demande, jamais `--force` ni rebase, pas deux suites pytest en même temps…).

Branche de travail : `claude/eloquent-newton-m6qqf0` (partie de `origin/dev` à `81cad66`).
**État final** : PR gaelgael5/ossie-studio#43 vers `dev` fusionnée par Gael (36a381d, fusion
avec tous les commits) ; la branche est avancée sur `dev` (avance rapide, sans force) et
poussée. Tout le travail du jour est donc dans `dev`.

## Ce qui a été fait

### Connexion de forge GitLab
- « Jeton invalide ou expiré » à l'enregistrement : c'était l'URL (autre instance).
- Bug **5f349b17** (le dernier message d'erreur restait affiché après fermeture de la
  fenêtre) : créé, corrigé sur `dev` par une autre session (e60c359, `closePopup`).
- Feature **fd8223ac** créée : afficher les erreurs dans la fenêtre plutôt qu'en haut de page.

### Vérification des tickets « En cours » dans le code (à la demande de Gael)
- **29 bugs passés en Done** (code de correction vu) : 3a451428, 7cfa1921, c6a4ab74,
  d45bbc68, f578d601, 41550d7b, 49de2af3, 59039146, 62320c92, 76a4d061, 95ff4e41,
  9cf80cdb, af5b30cf, 77d48dad, 926b3dc1, f593b410, 6c2485bd, c152f66b, a512d8c3,
  5f349b17, b064d1cb, b5a86f55, c2639308, c4fe7e41, c5cf543c, c7610715, dbbb3d31,
  f1a6758d, f5f5bfa9.
- **Pas finis, laissés à leur statut** :
  - 6b5aa6d4 : après un rechargement, l'éditeur peut encore appeler l'ancien composant ;
  - 00e3c301 : le volet compagnon affiche encore « (unknown) » (`streamCompanionMessage`) ;
  - 206d434c : message « cause probable » faux depuis 74367161 (fr.ts ~4507, en.ts ~4501) ;
  - b81d7bf6 : `doc_index/extract.py` ne reconnaît pas `cartographie/sequences/*.mmd` ;
  - ce21a9e8 : contredit par 74367161 (supprimer une source efface maintenant ses
    assets). **Gael : « laisse comme ça, je dois revoir le concept d'asset »** — 206d434c
    et 74367161 sont liés à la même question.
- **Réserve sur a512d8c3 (Done)** : `mergeViewBeforeWrite` reçoit les chemins
  `/api/governance/…` avant leur conversion par `governancePath` (`apiClient.ts`) : les
  écritures des écrans de gouvernance ne repassent pas la vue en « Fusionnée ».
- Epics rouverts en « En cours » (ils avaient de nouveau des tickets) : 2dfc26aa,
  3c27d6a6, 9a173e1d.
- Page « Tickets restants » (hors review) : artifact claude.ai privé, état du 2 décembre.

## Lot du 3 décembre (« traite ces tickets, en dev puis en review quand c'est fini »)

Méthode : un agent par ticket dans un worktree (`.claude/worktrees/agent-…`, exclu par
`.git/info/exclude`), parti de `claude/eloquent-newton-m6qqf0` (`git reset --hard`, consignes
communes dans le scratchpad `brief-commun.md`) ; commit local de l'agent, puis **cherry-pick**
sur la branche de travail, conflits résolus, tests ciblés relancés, push, statut docflow.

| Ticket | Statut docflow | Commit sur la branche |
|---|---|---|
| 12fd37ad Page « Liaisons » | en_review | 5bdd3bb |
| 2e089666 Diagrammes associables (`x-details` en liste) | en_review | 466b5af |
| a4aa2865 Format Avro | en_review | a749de2 |
| ee2949c2 Parseurs PlantUML et Mermaid (sans rendu PlantUML : étude 9b17aa42) | en_review | 60be2a7 |
| 7b164d3f Contrats d'import (`contrats-imports/`, validé par Gael) | en_review | c3ab40d, 5df4cbf |
| 4ddec033 Import d'une séquence depuis raw (copie, clé `origine`) | en_review | 7f8a7aa |
| ccb505f1 Surveillance des branches distantes | en_review | 4182fac |
| d5c307a2 Objets liés au diagramme (`diagram.references`) — créé ce jour | en_review | ed433be |
| cca4fc61 Format d'import « API REST » (urban-http 0.1.1) | en_review | d46732d, cabe591 |
| 28032759 Format d'import « GraphQL » | en_review | c8a20dc |
| 481c0dc1 Tracé d'un message et `reference` sur les items (réécrit pour 1.0.0) | en_review | b140165 |
| 1d19915c Pagination des imports par API (REST et GraphQL) — créé ce jour | en_review | c781122, 0ab32fe (chemin des enregistrements) |
| 9f2bbf44 Secrets « clé d'API » et « OAuth2 client credentials » — créé ce jour | nouveau | attend urban-http |

- **urban-sequence 0.2.0 → 1.0.0** (6adde21) : la clé réservée `link {ref,label}` devient
  `reference {cle,type,nom}`, et l'annexe gagne `diagram.references` + `updateDiagram()`.
  Vérifié avec le vrai module (ouverture, tracé, enregistrement).
- **Décisions de Gael du 3 décembre** :
  - `detaille` reste (un seul objet, rôle explicite) ; une séquence peut **en plus** être liée
    à plusieurs objets (`diagram.references`, ticket d5c307a2) ;
  - 481c0dc1 : le lien d'un participant ou d'un message est **stocké** dans `reference`
    (format du composant, comme BPMN et DMN) ; `objet` et `flux` lus pour compatibilité,
    convertis à l'enregistrement ;
  - imports par API : pagination dès la première version ; secrets limités à Bearer, Basic,
    clé d'API et OAuth2 client credentials ; « Réglages » ou « Cartographie : modifier »
    suffit pour gérer les contrats d'import.
  - imports par API : le **chemin des éléments** désigne aussi les enregistrements, avec ou
    sans pagination, pour REST et GraphQL. Raison : le moteur d'import compte un objet JSON
    pour un seul enregistrement, donc `{"items": [...]}` ou `pays.nodes` ne donnaient qu'un
    enregistrement. Sans chemin, rien ne change. Ticket 1d19915c mis à jour (version 2).
    Conséquence : avec un chemin, le template ne reçoit que les éléments (plus `meta`,
    `pageInfo` ni `total`), comme pour un fichier JSON dont la racine est un tableau ;
  - 481c0dc1 : l'info-bulle du marqueur affiche « nom (type) », par exemple
    « Boutique (application) » ; un lien déjà cassé n'empêche pas d'enregistrer, mais un
    **nouveau** lien vers un objet absent est refusé.
- **Garde-fou des API de forge** : la suite complète a pris pour un appel un exemple
  `/api/v3` d'une docstring de `imports/rest.py` ; remplacé par `/api/v1` (cabe591).
- **Suites complètes après fusion du lot** (avant la correction de 1d19915c) : frontend
  1 275 tests passés (173 fichiers) ; backend 2 793 passés, plus le garde-fou ci-dessus corrigé.
- **Tickets écrits dans d'autres backlogs** (Gael les traite dans les dépôts concernés) :
  - `urban-http` (backlog créé ce jour, modèle « Projet agile ») : epic « Authentifications
    supplémentaires » (67f4b60f), clé d'API (ab42104e), OAuth2 client credentials (8e4b2e05),
    clôture (28d033e7) ;
  - `urban-sequence` : barres d'activation colorables (66c47235). À la montée de version,
    Ossie posera `--urban-sequence-activation-background: var(--chip-bg)` et
    `--urban-sequence-activation-border: var(--primary)` dans `styles.css`.

## Second lot du 3 décembre (après-midi)

`dev` fusionné deux fois dans la branche (9015c5a : 7 commits de Gael, conflits
`contrats/format.py` et `styles.css` ; 23e79d0 : a1a25b99). Pas de PR (demande de Gael).

| Ticket | Statut docflow | Commit sur la branche |
|---|---|---|
| Epic « Définitions d'entreprise » b4ec4298 : 2b3be079, 8b25f7c6, 68678a0d, 0a62d480, 39a9960d | en_review (clôture 7f8b44a8 avec Gael) | 5 commits, cherry-pick de 5476be1…a9e6769 |
| b81d7bf6 Séquences dans l'index des documents | en_review | c9d9347 |
| 00e3c301 « (unknown) » du volet compagnon (bug) | en_cours, Gael clôt | 7b375d8 |
| 6b5aa6d4 Ancien composant appelé après rechargement (bug) | en_cours, Gael clôt | a035f1f |
| 9b17aa42 Étude du lecteur PlantUML | en_review | 338a8d0 (`docs/etudes/…`) |

- **Étude PlantUML validée par Gael** (« ok par contre ma priorité n'est pas de produire ce
  package… ») : workspace docflow `urban-plantuml` créé (backlog + documentation), epic
  2e49b8e4 avec 6 tickets et sa clôture ; ticket Ossie fb2f7db1 (affichage dans
  l'explorateur) qui attend la publication du paquet.
- **Suite backend complète** (avec a1a25b99) : 2 860 passés, 14 échecs dans
  `test_index_search_referentiels.py::test_meme_liste_sans_lire_les_fichiers`. Les mêmes
  14 échecs existent sur `origin/dev` à f51640c (a1a25b99), et le test passe à 645f82a :
  la garde `x-interne` de la surface MCP lit `modele.schema.yaml` pendant une liste par
  l'index.

## Troisième lot du 3 décembre (soir) et PR vers `dev`

`dev` fusionné (1dab9d8 : téléchargement des contrats depuis les raws). Gael a demandé une
PR vers `dev` à la fin de ce lot.

| Ticket | Statut docflow | Commit sur la branche |
|---|---|---|
| a1a25b99 (correction) : la garde `x-interne` de la surface MCP lit le modèle dans l'index (`IndexedReferentiels.internal`) | en_review (statut de Gael) | 894a474 |
| 39a9960d v2 : termes repérés aussi dans les titres du Markdown | en_review | cf098fa |
| c56a976a (créé ce jour) : repérage à l'enregistrement des documents Markdown des contrats et des descriptions d'objets, section « Employé dans » | en_review | 9b9dc83 |

- **Décisions de Gael** :
  - « enchaine sur le repérage des titres de lexique (non sensitive à la case) » ;
  - puis « je voulais dire à chaque enregistrement de document text markdown et description » (et non Mermaid, ce que j'avais lu d'abord).
- **Choix retenus, à confirmer à la clôture 7f8b44a8** (questions recopiées dans la clôture) :
  - rien n'est écrit dans les textes ;
  - le texte utile est extrait dans l'index (fait `glossary_text`) et la correspondance se calcule à la lecture, sans relire `contrats/` ni `cartographie/` ;
  - la même règle s'applique en TypeScript et en Python : jeu de cas commun `frontend/src/definitions/glossaryMatch.cases.json`.
- **Changements liés** :
  - `INDEXER_VERSION` passe à 20 ;
  - `read_definitions` est accéléré, de 30 s à 0,01 s avec 1 000 termes, pour les mêmes conflits ;
  - un document de contrat s'ouvre par `?document=<clé>`.
- **Redémarrage du conteneur** pendant le travail de l'agent. Le travail non commité a été sauvé par un commit provisoire, puis repris par un second agent. PostgreSQL est à relancer après un redémarrage (`pg_ctlcluster 16 main start`).
- **Suites après le lot** :
  - backend complet : 2 911 passés, aucun échec ;
  - frontend : tsc et eslint propres, 97 tests ciblés passés (définitions, contrats, traductions).

- **PR** gaelgael5/ossie-studio#43 (37 commits, 22 tickets), ouverte à la demande de Gael
  (« quand tu as finis tu récupère la branche de dev tu merges et tu pousses une PR »),
  **fusionnée par Gael** dans `dev` (36a381d). Les statuts docflow restent en_review (bugs
  en_cours) : le passage en Done est décidé par Gael.

## Questions ouvertes pour Gael
1. 4ddec033 : « Depuis raw » demande aussi `sources:read` ; « Cartographie : modifier » doit-il
   suffire (route propre à la cartographie) ?
2. 4ddec033 : un Mermaid avec en-tête YAML (`---` / `title:`) est refusé par le parseur
   d'urban-sequence ; le retirer à l'import (avec avertissement) ou le faire accepter par le composant ?
3. ccb505f1 : le bouton « Mettre à jour depuis la forge » d'un espace est-il la mise à jour attendue ?
4. ccb505f1 : plusieurs instances d'Ossie (pas de verrou entre les passes) ?
5. ccb505f1 : enregistrer la surveillance repasse la vue en « Fusionnée » ; l'exclure de la règle ?
6. a512d8c3 : créer un ticket pour la réserve de gouvernance (`mergeViewBeforeWrite`) ?
7. Passer en Done les tickets fusionnés par la PR #43 (tous en_review ; bugs 00e3c301 et
   6b5aa6d4 en_cours) ? Un seul passage en lot, sauf la clôture 7f8b44a8.
8. Clôture de l'epic « Définitions d'entreprise » (7f8b44a8), **avec Gael** : ses 3 questions,
   dont « la section « Employé dans » est-elle ce qui était attendu de « à chaque
   enregistrement de document text markdown et description » ? ».
9. Étendre le repérage du glossaire aux autres descriptions (types, modèles, référentiels,
   éléments de séquence) maintenant, ou décider à la clôture ?
10. b81d7bf6 : pas de contrôle de l'index sur les liens des séquences (pour ne pas signaler deux
    fois un même lien cassé, ni rendre bloquante une simple alerte) ; ça convient ?
11. 00e3c301 : créer les 3 tickets issus des constats de l'agent ?
12. 9b17aa42 (étude PlantUML) : passer en Done ?
13. urban-plantuml (questions recopiées dans les tickets) : autres bibliothèques que C4 et
    ArchiMate ; poids de 1,65 Mo compressé chargé à la demande ; copier dans raw les `.iuml`
    inclus ?

## Reste à faire
- Clôture 7f8b44a8 avec Gael (prérequis livrés : tickets 1 à 5 et 5 bis de l'epic).
- urban-plantuml (epic 2e49b8e4) : rien ne démarre sans le feu vert de Gael ; le ticket 1
  attend la création du dépôt `gaelgael5/urban-plantuml`. Ticket Ossie fb2f7db1 : attend la
  publication du paquet.
- 9f2bbf44 : attend la version d'urban-http qui porte la clé d'API et OAuth2 (Gael).
- À la sortie d'urban-sequence avec 66c47235 : monter la version et poser les deux variables
  des barres d'activation dans `styles.css`.

## Pratique (environnement cloud)
- PostgreSQL local : `pg_ctlcluster 16 main start`, rôle `ossie` / `ossie` (superuser),
  utilisé par `tests/conftest.py` pour les bases jetables.
- `cd backend && uv sync --frozen` installe tout, dont `microsoft-copilot-sdk` (module
  `copilot`) qui manquait.
- Statut docflow : sonder avec `expected_version=999`, lire `error_detail.version`, renvoyer.
- Les worktrees d'agents sont exclus localement (`.git/info/exclude`), pas dans `.gitignore`.
- Après un redémarrage du conteneur : relancer PostgreSQL ; un worktree d'agent reste
  verrouillé par le processus disparu (`git worktree unlock` avant `git worktree remove`) ; le
  travail non commité d'un agent se sauve par un commit provisoire sur la branche du worktree.
- PR : `gh api repos/gaelgael5/ossie-studio/pulls -X POST -f base=dev -f head=… -F body=@fichier`
  (`gh pr` ne marche pas ici : GraphQL refusé).
