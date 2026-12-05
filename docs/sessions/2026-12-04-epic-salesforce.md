# Session du 4 décembre 2026 — Epic « Salesforce — collecter la structure d'une org et d'un dépôt SFDX dans raw »

Suite de `2026-12-04-epic-compagnons-lot-2.md` ; session terminée dans la nuit du 4 au
5 décembre. Gael a demandé le développement de l'epic
`a67c8c62` : tickets 1 à 5, dans l'ordre ; le ticket 6 (clôture) se fait avec lui. Le travail
a été confié à un agent seul, qui ne pouvait pas poser de question : ce que Gael doit décider
est noté ici et dans les fiches, et l'agent a continué avec le choix le plus propre.

Les **règles de Gael restent valables** : fusion sur `dev` décidée par Gael, pas de PR sans sa
demande, jamais `--force` ni rebase, pas deux suites pytest en même temps, passage en Done
décidé par Gael, clôtures avec Gael uniquement.

Branche : `claude/eloquent-newton-m6qqf0` (poussée). Au départ, la branche était un commit
devant `dev` (`08f2244`, PR #48) : la note de session `3bc337e`. `dev` n'a pas bougé pendant la
session. **Rien n'est fusionné sur `dev`, aucune PR n'est ouverte.**

**Limite de toute la session : aucune org Salesforce, aucun identifiant, aucun dépôt SFDX ou
Apex réel.** Tout est testé contre une org simulée et des dépôts d'essai écrits d'après la
documentation. Rien n'a été essayé pour de vrai.

## État des tickets

| # | Ticket | Commit | État |
|---|---|---|---|
| 1 | f8d52291 — Format raw commun des objets Salesforce (enabler) | `ef0f536` | en_review |
| 2 | 8f6ce237 — Connexion Salesforce : compte technique et connexion utilisateur | `db4f36d` | en_review |
| 3 | 8ee7db0e — Extracteur d'org Salesforce | `2d3b828` | en_review |
| 4 | ebc1ff75 — Parseur de dépôt SFDX | `d342d76` | en_review |
| 5 | a2f5afa8 — Parseur Apex | `2484df4` | en_review |
| 6 | e38ea918 — Clôture de l'epic | — | **avec Gael, non traité** |

Ordre réel : 1, 2, 4, 3, 5. Le parseur SFDX (4) est passé avant l'extracteur d'org (3) : le
critère 3 de l'extracteur se vérifie contre les schémas d'or du parseur SFDX. Chaque fiche
docflow livrée a sa section « Réalisation » (fait, décisions, écarts, questions,
vérifications, non vérifié).

## Ce qui existe

### 1. Format raw commun (f8d52291)
- `docs/conventions-schemas-salesforce.md` : l'extension des conventions des schémas générés
  pour un objet Salesforce — table des types pour les deux vocabulaires (API et fichiers
  SFDX), règle de famille (`x-sf-family` : `custom`, `standard`, `technical`), relations,
  picklists, record types, schéma partiel (`x-sf-partial`). Ses deux exemples sont ceux que le
  code écrit (un test compare la page et la sortie).
- **Un seul assembleur** (`backend/src/ossie_studio/parsers/salesforce_format.py`) : les deux
  voies traduisent vers la même représentation, et `build_schema` est le seul endroit qui
  écrit le schéma. Même fichier : le validateur (branché dans `validate_schema`, pour les
  schémas `x-engine: salesforce`), la « partie commune » des deux voies, la version du format.
- Deux traducteurs sans appel réseau : `salesforce_describe.py` (réponse *describe* de l'API)
  et `salesforce_metadata.py` (XML du format source SFDX).

### 2. Connexion Salesforce (8f6ce237)
- Un moteur `salesforce` parmi les connexions aux bases (`db_connections`) : même page, même
  contrat, mêmes droits. Deux modes : **compte technique** (OAuth *client credentials*) et
  **connexion utilisateur** (OAuth web avec PKCE). Popup `SalesforcePopup.tsx`.
- Migration `0079_salesforce_connections.sql` : colonnes de la connexion et table des
  parcours OAuth en cours (`salesforce_oauth_flows`).
- Le jeton de rafraîchissement est chiffré dans la table des secrets (catégorie
  `salesforce-token`) ; le jeton d'accès n'est jamais stocké. Aucun secret ni jeton dans une
  réponse, un journal, une page ou un message (vérifié par les tests).
- Portées `api` et `refresh_token` seulement. Version d'API `v68.0` par défaut. Adresse de
  l'org : My Domain en https seulement. Rien n'est écrit dans l'org.

### 3. Extracteur d'org (8ee7db0e)
- Source de type `salesforce` (« Org Salesforce » dans le menu d'ajout d'une source),
  collectée par le bouton habituel. Réglages : `quota_reserve_percent` (10 par défaut),
  `record_type_values` (vrai par défaut).
- Lecture (`backend/src/ossie_studio/sources/salesforce_org.py`) : liste des objets,
  descriptions groupées par 25, descriptions et valeurs par record type par la Tooling API.
  **Aucun enregistrement lu, aucun objet filtré** (liste blanche d'appels vérifiée dans les
  tests). Transformation dans `sources/salesforce_extract.py`, par l'assembleur commun.
- Quota : arrêt propre quand la réserve est atteinte ; les objets non lus gardent leur
  dernier schéma ; la collecte suivante commence par les objets jamais collectés. Le compte
  rendu dit les appels consommés et le quota restant.
- Jeton échu : redemandé une fois ; refusé, rien n'est écrit et l'écran demande de
  reconnecter la connexion.

### 4. Parseur de dépôt SFDX (ebc1ff75)
- Parseur `sfdx` (`backend/src/ossie_studio/parsers/sfdx.py`), choisi dans le manifeste d'une
  source Git. Il lit les objets, champs, record types et jeux de valeurs globaux du format
  source SFDX, dans les dossiers de paquets de `sfdx-project.json`. Aucun outil Salesforce
  exécuté, aucune org appelée.
- Un objet = plusieurs fichiers : un fichier modifié, ajouté ou retiré retransforme l'objet
  entier, et lui seul.
- Un objet standard présent par ses seuls ajouts est marqué `x-sf-partial: true`.

### 5. Parseur Apex (a2f5afa8)
- Parseur `apex` (`backend/src/ossie_studio/parsers/apex.py`), choisi dans le manifeste d'une
  source Git : un schéma par classe, interface, énumération et classe interne des fichiers
  `.cls`, sur le modèle du parseur C#. Méthodes dans `<clé>.extend.yaml`, annotations
  gardées, points d'entrée REST (`@RestResource`) et de traitement différé. Classes de test
  marquées `x-test: true`. Le code n'est ni compilé ni exécuté.
- Grammaire tree-sitter communautaire (`tree-sitter-sfapex`, MIT), prise dans le paquet
  `tree-sitter-language-pack` **épinglé à 0.13.0** (nouvelle dépendance du backend, 184 Mo
  une fois installée).
- Insensible à la casse : `account` et `ACCOUNT` pointent vers `Account.schema.yaml`, écrit
  par le parseur `sfdx` dans la même source.

### Ajouts au socle de collecte
- `collect_core.schema_plugin_run(…, stale=…, keep=…)` : `stale` fait relire des fichiers
  inchangés dont une dépendance a changé (SFDX) ; `keep` garde le dernier schéma d'un objet
  qui n'a pas pu être relu (extracteur d'org). Les autres parseurs ne s'en servent pas.
- `sources/schema_resolve.py` : les références d'un schéma Apex se relient sans tenir compte
  de la casse. Les autres langages gardent le nom exact.

## Méthode
Un agent seul, sur la branche. La suite backend complète (45 minutes environ) tourne dans un
arbre de travail détaché, sur le commit à vérifier, pendant que le ticket suivant s'écrit —
sans jamais lancer un second pytest.

**Piège rencontré** : pendant la suite du ticket 3, une résolution de dépendances (`uv`)
lancée à côté a chargé la machine, et quatre tests sans rapport ont dépassé leur délai de
démarrage (voir « Vérifications »). La dernière suite a tourné sans rien d'autre à côté :
c'est elle qui fait foi pour les tickets 3 et 5.

Faits Salesforce vérifiés dans la copie de la documentation Salesforce servie par Context7,
pas de mémoire. `developer.salesforce.com` n'était pas joignable depuis la session, et aucun
accès n'a été demandé.

## Vérifications

Suites backend complètes (`python -m pytest -q -p no:cacheprovider` dans `backend/`) :

| Commit | Tickets couverts | Résultat |
|---|---|---|
| `ef0f536` | 1 | 3813 passed in 2678.84s (0:44:38) |
| `d342d76` | 1, 2, 4 | 3931 passed in 2845.67s (0:47:25) |
| `2d3b828` | 1 à 4 | 3985 passed, **4 errors** in 2742.78s (0:45:42) |
| `2484df4` | 1 à 5 | **4113 passed** in 2779.80s (0:46:19) |

Les quatre erreurs de la troisième suite sont dans `tests/test_companion_skills.py` (epic
précédent, non touché) : le démarrage de l'application de test a dépassé son délai de
5 secondes, à l'instant où une résolution de dépendances tournait à côté. Ce module relancé
seul sur le même commit : 80 passed.

Par ticket, les modules écrits pour l'epic :
- `tests/test_salesforce_format.py` : 31 fonctions de test (81 cas) ;
- `tests/test_salesforce_connections.py` : 38 fonctions (78 cas) ;
- `tests/test_sfdx_parser.py` : 28 fonctions ;
- `tests/test_salesforce_extractor.py` : 47 fonctions (58 cas) ;
- `tests/test_apex_parser.py` : 46 fonctions (124 cas).

Frontend, sur l'état final : `npm run typecheck` sans erreur ; `npm run lint` 0 erreur, un
avertissement ancien (`CurationPage.tsx`, non touché) ; `npm test` **1 784 tests verts**
(217 fichiers). **Un test frontend a échoué une fois**, au premier de cinq passages ; les
quatre suivants sont verts, dont un sous charge. Son nom n'a pas été gardé (sortie tronquée).
Le ticket 5 ne touche aucun fichier du frontend.

`ruff` propre sur le backend. `mypy` : 15 erreurs dans 4 fichiers que l'epic ne touche pas
(`property_controls.py`, `api/referentiels.py`, `api/classifications.py`,
`api/cartographie_referentiels.py`) ; aucune dans les fichiers de l'epic.

## Non vérifié (à faire par Gael, avec une org et un dépôt réels)
- **Connexion** : les codes d'erreur OAuth réels, le comportement d'une *External Client App*
  (les deux flux, l'adresse de retour, PKCE), le refus quand « API Enabled » manque, la
  rotation du jeton de rafraîchissement. Aucune *External Client App* n'a été créée.
- **Extracteur d'org** : la ressource *composite* accepte-t-elle 25 descriptions par appel,
  et pour combien d'appels de quota ; la forme des réponses de la Tooling API (record types,
  descriptions) ; la présence de l'usage du quota dans ces réponses ; le temps d'un groupe de
  25 descriptions ; les codes d'erreur d'un objet non descriptible.
- **Parseur SFDX** : aucun dépôt SFDX réel lu ; types de champ rares sans exemple réel.
- **Parseur Apex** : aucun dépôt Apex réel lu. La grammaire est communautaire : une écriture
  valide qu'elle ne connaîtrait pas serait signalée à tort comme une erreur de syntaxe. Sa
  maintenance n'a pas été évaluée (dépôt de la grammaire non consultable depuis la session).
- **Format** : la paire API / XML du type `address`.
- L'image du backend n'a pas été reconstruite avec la nouvelle dépendance. La migration 0079
  n'a pas été jouée sur une copie de données réelles.
- Aucun écran n'a été vu dans un navigateur ; le français des écrans reste à valider.

## Questions pour Gael

### Format raw commun (f8d52291)
1. **Le plan n'a pas été validé avant l'écriture** (la fiche le demandait ; l'agent ne
   pouvait pas poser de question). Les décisions de la fiche sont à relire après coup.
2. La règle de famille par le nom d'API seul convient-elle ? Elle classe `custom` un objet
   d'un paquet installé, et `standard` des objets techniques sans suffixe reconnaissable.
3. `x-kind: sobject`, distinct de `table` : d'accord ?

### Connexion (8f6ce237)
4. Renommer le menu « + Ajouter une base ▾ », qui propose maintenant une org Salesforce ?
5. À la suppression d'une connexion utilisateur, révoquer aussi le jeton chez Salesforce ?
   Aujourd'hui non (interdit d'écrire dans l'org).
6. Accepter d'autres adresses que My Domain (domaine personnalisé) ?

### Extracteur d'org (8ee7db0e)
7. **Valeurs de picklist par record type** : la fiche demandait de s'arrêter si elles
   coûtent un appel par record type. Elles coûtent bien une lecture par record type ; elles
   sont groupées par 25 dans un appel, activées par défaut, et un réglage par source permet
   de s'en passer. Les garder activées ? Le compte rendu de la première collecte réelle dira
   ce qu'elles coûtent.
8. Les règles de tags de gouvernance ne savent pas viser une source de type `salesforce`
   (non touché). Faut-il un ticket ?
9. Après un arrêt sur quota, une relation dont l'objet parent n'a pas été lu n'a pas son nom
   de relation avant la collecte qui lit le parent. Acceptable ?

### Parseur SFDX (ebc1ff75)
10. Défaut du socle qui existait déjà, vu en passant : pour les autres parseurs dont un objet
    vient de plusieurs fichiers (classes partielles C#), retirer un des fichiers ne
    retransforme pas l'objet. Corrigé pour `sfdx` seulement. Faut-il un ticket ?

### Parseur Apex (a2f5afa8)
11. **Poids de la dépendance** : 184 Mo dans l'image du backend, pour une seule
    grammaire utilisée sur 172. Acceptable ? Sinon : compiler la seule grammaire Apex au
    build de l'image.
12. Relier les classes Apex aux objets d'une org collectée **dans une autre source** : la
    liaison ne se fait aujourd'hui qu'à l'intérieur d'une source. Faut-il un ticket ?
13. Un objet standard absent du dépôt garde le nom tel qu'écrit dans le code (`ACCOUNT`).
    Le ramener à l'écriture de Salesforce par une liste d'objets standard ?
14. La marque `x-test: true` convient-elle ? La curation doit-elle écarter les classes de
    test par défaut ?

## Pour reprendre

Rien n'est en cours de développement. Ce qui attend Gael :

1. **Les essais en vrai** — avec une org (une Developer Edition suffit) et un dépôt SFDX.
   Par où commencer : créer une *External Client App*, ajouter une connexion en compte
   technique puis en connexion utilisateur (fiche 8f6ce237) ; déclarer une source « Org
   Salesforce » et lancer une collecte : le compte rendu donne les appels consommés et le
   quota restant, ce qui répond à la question 7 (fiche 8ee7db0e) ; puis une source Git sur
   un dépôt SFDX avec ses classes Apex (fiches ebc1ff75 et a2f5afa8).
2. **Les 14 questions** ci-dessus. Celles qui pèsent le plus : 7 (clause « s'arrêter et
   demander » de l'extracteur), 11 (poids de la dépendance Apex), 1 (plan du format non
   validé avant l'écriture), 12 (liaison entre sources), 10 (défaut du socle).
3. **Le ticket de clôture** (e38ea918), le passage en Done, la PR et la fusion sur `dev` :
   avec Gael.

Restes des sessions précédentes, toujours sans réponse : voir la fin de
`2026-12-04-epic-compagnons-lot-2.md`.
