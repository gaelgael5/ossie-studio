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

## Vérifications
- Tests ciblés : `read_timing` et revue de curation après fusion (96), script de synthèse (24),
  imports et secrets (181), frontend des imports et des secrets (191).
- Frontend complet : 1 435 passés ; eslint : l'avertissement préexistant de `CurationPage.tsx`.
- Suite backend complète après intégration (fusion de `dev`, deux tickets, correctif) :
  **3 029 passés**.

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

## Pour la suite
- La branche contient `dev` à jour au 4 décembre au matin : la fusion sur `dev` (décision de
  Gael) n'aura pas de conflit tant que `dev` ne bouge pas.
- Mesure « avant / après » de la bascule raw : déployer la branche sur test1, puis
  `python3 scripts/read_timing_report.py --host test1 --since 30m --json > apres.json`.
  La campagne « avant » se prend sur `dev` **avant** de redéployer (le journal du conteneur
  disparaît avec lui).
