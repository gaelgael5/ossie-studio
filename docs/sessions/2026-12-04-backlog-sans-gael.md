# Session du 4 décembre 2026 — Backlog : ce qui se traite sans Gael

Workspace docflow `ossie-studio`, bloc `backlog`. Suite de
`2026-12-03-raw-hors-du-depot.md`, dont les **règles de Gael restent valables** (fusion sur
`dev` décidée par Gael, pas de PR sans sa demande, jamais `--force` ni rebase, pas deux suites
pytest en même temps, passage en Done décidé par Gael, clôtures avec Gael uniquement).

Branche : `claude/eloquent-newton-m6qqf0` (poussée).

## Tri du backlog
| Ticket | Sujet | Décision |
|---|---|---|
| 9f2bbf44 | Imports par API : secrets « clé d'API » et « OAuth2 client credentials » | **Fait**, en revue |
| 25deec5e | Synthèse des mesures de lecture (`read_timing`) sur une machine de test | **Fait**, en revue (essai sur test1 à faire par Gael) |
| c35f924c | Treemap : zoom sur un bloc | Reporté par Gael (01/12) |
| fb2f7db1 | Explorateur : PlantUML avec urban-plantuml | Attend la publication du paquet, et une question à Gael avant de commencer |
| 00e3c301, 206d434c | Bugs (suppression d'une grosse source, assets absents en Curation) | Déjà faits, attendent la revue de Gael |
| Clôtures / vérifications d'intention | 19 fiches | Avec Gael uniquement |
| aac1e897 | Participants d'une séquence | « À décider plus tard » |
| ce21a9e8 | Bug assets | Gael : « laisse comme ça » |
| Epics Inscription (a8c820ce), Définitions (b4ec4298) | — | Tous leurs tickets sont en revue ; reste la clôture |

## Ce qui a été fait (commits, dans l'ordre)
| Commit | Contenu |
|---|---|
| `92a8f24` | Fusion de `dev` dans la branche (5 commits, dont `read_timing` `7ca0d3f`). Conflits : `drafts/workdir.py` (`review_inputs` garde la forme de l'epic raw, reçoit la mesure) et `mcp_surface/server.py` (imports). |
| `6e14ecf` | Ticket 25deec5e : `scripts/read_timing_report.py` (Python, bibliothèque standard, lecture seule par SSH : `docker inspect` + `docker logs`), tests `backend/tests/test_read_timing_report.py`, section du `README.md`. |
| `9a0f08a`, `a5abcee` | Ticket 9f2bbf44 : catégories `api_key` et `api_oauth2_client`, réglages non secrets dans la déclaration (`auth`), refus du jeton traduits, masquage étendu (jeton compris), écran REST et GraphQL, `docs/conventions-imports.md`. |
| `9c87e3a` | Bug existant (ticket 1d19915c, pagination) : une page suivante injoignable faisait planter `import_api_page_failed` (`cause` passé deux fois → erreur 500). Le code de l'erreur de la page passe dans `page_error`. La fiche 1d19915c n'a pas été modifiée : le correctif est noté dans la fiche 9f2bbf44 et dans le commit. |

Gael a fusionné tout cela sur `dev` (PR #45, `1c4a54c`). Ensuite :

| Commit | Contenu |
|---|---|
| `5ac2dc3` | Ticket **558ea09f** (créé à la demande de Gael : les lectures du raw en base n'étaient pas chronométrées depuis la bascule raw). Étape `raw_db` dans `read_timing` ; décorateur `raw_db_read` posé sur les lectures de `raw_store.py`, `raw_index.py`, `raw_reads.py`, `contrats/raw.py` et `raw_text(s)` de l'Explorateur (une lecture hors de toute mesure ouvre la sienne, au nom de la fonction) ; une étape imbriquée dans elle-même n'est comptée qu'une fois ; mesures englobantes `explorer_index`, `raw_snapshot`, `raw_object`, `curation_review`. Les écritures du raw ne sont pas chronométrées. Script de synthèse et README : `raw_db` (« raw en base »). Tests : `backend/tests/test_read_timing_raw.py`. |
| `5d21175` | La mesure de l'index de l'Explorateur s'appelle `explorer_index` (le nom `raw_explorer_index` faisait échouer `test_aucun_code_ne_lit_l_ancienne_table`). |

Le critère 4 de 558ea09f (« une collecte n'émet aucun `read_timing` ») était faux dès le
départ : la collecte en émettait déjà par `read_branch`. Remplacé dans la fiche par « les
écritures du raw ne sont pas chronométrées ; une lecture faite pendant une écriture émet comme
toute lecture ». Statut docflow : en_review.

## Vérifications
- Tests ciblés : `read_timing` et revue de curation après fusion (96), script de synthèse (24),
  imports et secrets (181), frontend des imports et des secrets (191).
- Frontend complet : 1 435 passés ; eslint : l'avertissement préexistant de `CurationPage.tsx`.
- Suite backend complète après intégration (fusion de `dev`, deux tickets, correctif) :
  **3 029 passés**.
- Ticket 558ea09f : suite backend complète **3 035 passés, 1 échec**
  (`test_aucun_code_ne_lit_l_ancienne_table`, nom de mesure interdit) ; corrigé par `5d21175`,
  tests concernés relancés (11 passés).

## Questions ouvertes pour Gael
Script de synthèse (25deec5e) :
1. `test1` : SSH sans mot de passe, avec un compte qui lance `docker` sans `sudo` ?
2. Conteneur backend de test1 : `ossie-studio-backend-1` ? (sinon `--container`)
3. Lectures sans `has_draft` : groupe « inconnu » plutôt que « sans brouillon » ?

Secrets clé d'API / OAuth2 (9f2bbf44) :
4. Écarts du paquet urban-http à ses tickets (réponse de jeton sans `token_type` acceptée ;
   empreinte du secret dans la clé du cache ; motif `invalid_response` en français même en
   anglais) : acceptables, ou ticket urban-http ?
5. Refuser l'enregistrement d'une déclaration sans nom de clé ou sans adresse du jeton
   (aujourd'hui : refus à l'appel) ?
6. Clé d'API dans un en-tête nommé « Authorization » : acceptée aujourd'hui. L'interdire ?
7. Texte d'aide de `api_basic` sur la page des secrets : mentionne encore Listmonk. À corriger ?

Mesures de lecture (558ea09f) :
8. La lecture du cliché de l'index (`search.snapshot`, après la vue indexée) tombe dans
   « hors étapes mesurées ». Lui donner sa propre étape `index_db` ?

## Pour la suite
- État de la branche à la fin de la session : tête `5d21175`, poussée. Elle a 2 commits
  d'avance sur `dev` (`5ac2dc3`, `5d21175`, ticket 558ea09f). `dev` a avancé depuis
  (`fc2c19b`, page `/reglages`) : **pas encore fusionné dans la branche**.
- Mesure « avant / après » de la bascule raw : déployer la branche sur test1, puis
  `python3 scripts/read_timing_report.py --host test1 --since 30m --json > apres.json`.
  La campagne « avant » se prend sur `dev` **avant** de redéployer (le journal du conteneur
  disparaît avec lui).

## Reprise après la remise à zéro : epics « Documentation » puis « Thèmes »
Demande de Gael (4 décembre, fin de session) : **faire les epics sur les thèmes**. L'epic
Thèmes dit lui-même qu'il « s'appuie sur l'epic Documentation, à livrer avant » : on fait donc
**Documentation d'abord, puis Thèmes**. Les deux sont « Cadrés » par Gael (3 et 4 décembre) ;
tous leurs tickets sont au statut « Nouveau », personne n'a commencé. La dépendance « raw en
base » du ticket « Copier un document de raw » est satisfaite (sur `dev`).

### Epic Documentation — 7609b4d5-3b8d-4979-9165-a23bdd1e7d46
| # | Ticket | Id |
|---|---|---|
| 1 | Enabler : format et rangement (`documentation/<chemin>/<slug>.md` ; natures local, copie de raw, lien externe) | e51e0eab-4890-4ad8-a28d-5384fe3f2d49 |
| 2 | Espace Documentation : menu, arborescence, documents locaux, liens externes, pictogrammes, filtres | ecd59686-87d1-40ed-bfbc-be06d8d8b2f0 |
| 3 | Copier un document de raw, indicateur + « Rafraîchir » quand l'original change | b390e4c0-f0bf-4f76-a433-b55201a01a89 |
| 4 | Contrats documentés en répertoires virtuels | cdebc9cc-7047-46bd-8c09-9e2b43228526 |
| 5 | Retour arrière qui ramène à l'endroit d'origine et restaure la vue | 0a5b6031-b0c9-41f9-bd57-c76cc7506c21 |
| 6 | Index, validation avant publication, primitives MCP | e00feca5-85d5-412e-939a-bdc6610ec92e |
| 7 | Clôture — **avec Gael uniquement** | 83e37395-77d3-4239-95bf-2e9c3e6b5800 |

### Epic Thèmes — b0b790f8-1b27-4a07-a5c2-8e3e6bcd3ff1
| # | Ticket | Id |
|---|---|---|
| 1 | Enabler : format et rangement (`themes/<slug>/manifest.yaml`, références, documents locaux) | c652580c-64f7-4239-af6b-7905b4783b18 |
| 2 | Menu Thèmes : créer un thème, écran du thème, ajouter par recherche multi-types, retirer | eae7f3df-9d7a-4e96-a15c-537a8bb72471 |
| 3 | Créer un élément depuis un thème (rangé à sa place, référencé) et documents locaux au thème | 628de858-fdca-4702-843e-64d7956bbe18 |
| 4 | « Ajouter dans un thème » depuis le menu « … » (plusieurs thèmes à la fois) | c3b4d25d-2bec-41ad-8cf5-ef160f6470b9 |
| 5 | Thèmes en répertoires thématiques dans l'arborescence Documentation | 5c0bd047-ac42-4cca-be48-6fccfd7b6fd1 |
| 6 | Index, validation avant publication (références cassées), primitives MCP | 12843b76-893d-46fa-b8c9-b39242e8aa59 |
| 7 | Clôture — **avec Gael uniquement** | 9218d1e5-9fd5-48b0-a402-d909377edda8 |

### Méthode (celle de l'epic raw)
1. Fusionner `origin/dev` dans la branche (`git merge`, jamais de rebase), tests ciblés des
   zones en conflit s'il y en a.
2. Lire chaque ticket en entier dans docflow (sections « Latitude » et « S'arrêter et
   demander » : sur un tel point, ne pas trancher, noter la question pour Gael).
3. Tickets dans l'ordre, enabler d'abord (les autres en dépendent). Les tickets 1 à 6
   s'enchaînent sans pause. Agents possibles en worktree (`isolation: worktree`), avec les
   consignes communes : commits locaux en français citant le ticket, tests ciblés seulement,
   ruff/mypy sur leurs fichiers, i18n fr et en, pas de modification d'une migration existante.
4. Après chaque ticket : section « Réalisation » dans la fiche (fait, écarts, questions), statut
   `en_review`, commit(s), push de la branche.
5. Une suite backend complète à la fin de chaque epic (en arrière-plan, ≈ 30 min, jamais deux à
   la fois) et la suite frontend complète.
6. Note de session à la fin.

### Rappels techniques
- Statut docflow : `set_property_value` sur `statut` avec `expected_version=999`, lire
  `error_detail.version`, renvoyer avec cette version.
- PostgreSQL local arrêté : `pg_ctlcluster 16 main start`. Pas de pytest-xdist (pas de `-n`).
- `ruff format` uniquement sur les fichiers touchés (sur tout `tests/`, il reformate des
  fichiers sans rapport).
- Une mesure `read_timing` ne doit pas porter un nom contenant l'ancienne table de l'index de
  l'Explorateur (`test_aucun_code_ne_lit_l_ancienne_table`).
