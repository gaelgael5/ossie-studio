# Session du 4 décembre 2026 — Epic « Compagnons — lot 2 : rôles, skills et MCP personnels »

Suite de `2026-12-04-epics-documentation-et-themes.md`. Gael a collé le bloc de l'epic
`1e84af34` avec ses six tickets ; je l'ai compris comme « on fait cet epic », avec la même
méthode que pour les epics Documentation et Thèmes, et je l'ai dit avant de commencer. Les
**règles de Gael restent valables** : fusion sur `dev` décidée par Gael, pas de PR sans sa
demande, jamais `--force` ni rebase, pas deux suites pytest en même temps, passage en Done
décidé par Gael, clôtures avec Gael uniquement.

Branche : `claude/eloquent-newton-m6qqf0` (poussée). Au départ, la branche était à égalité avec
`dev` (`c3be5ac`, après la PR #46).

## État des tickets

| # | Ticket | Commits | État |
|---|---|---|---|
| 1 | 8b109524 — Secrets : propriétaire et partage (enabler) | `604ff52`, `2a3678c` (fusion `19d69a2`) | en_review |
| 2 | 35bdf5ea — Catalogue des rôles d'agent | `a39a8a0`, `779013f` | en_review |
| 3 | 89ec7140 — Page de personnalisation du compagnon | `6e406a4`, `d62fae9` (fusion `2dbc8e9`) | en_review |
| 4 | e79a0079 — Skills : catalogue, choix, propositions | `97ff156`, `a8b78c3`, `43078cf` (fusion `cda5a7c`) | en_review |
| 5 | e1c4c9ae — MCP supplémentaires | *en cours* | en_dev |
| 6 | 4a13a2f4 — Clôture de l'epic | — | **avec Gael, non traité** |

Chaque fiche docflow livrée a sa section « Réalisation » (fait, décisions, écarts, questions,
vérifications, non vérifié).

## Ce qui existe

### 1. Secrets : propriétaire et partage (8b109524)
- Migration `0075_secret_owner_shared.sql` : `secrets.owner_id` (nul = secret de
  l'administrateur ; le compte supprimé emporte ses secrets) et `secrets.shared`. Aucune ligne
  existante modifiée ; le slug reste unique pour toute la table.
- **Une seule règle, un seul endroit** : `secretstore/access.py` (qui peut choisir, qui peut
  utiliser). Toutes les routes qui reçoivent un slug de secret y passent. Un secret qu'on ne
  peut pas choisir répond comme un secret inconnu.
- Deux familles d'usages : les **objets de l'application** (connexions, OIDC, mail, compagnons,
  flux) n'acceptent qu'un secret sans propriétaire ; les **usages au nom d'une personne**
  (imports par API, MCP personnels) acceptent aussi ses secrets et revérifient à chaque appel.
- Écran « Mes secrets » (`/mes-secrets`) ; case « Partagé avec tous » chez l'administrateur ;
  listes de choix par `/api/me/secrets/choices`.

### 2. Catalogue des rôles d'agent (35bdf5ea)
- Migration `0076_companion_roles.sql` : `companion_roles` et `companion_personalizations`
  (une ligne par utilisateur).
- `/api/admin/companion-roles` (`companions:read` / `companions:write`) ; section « Rôles
  d'agent » dans le back-office des compagnons.

### 3. Page de personnalisation du compagnon (89ec7140)
- Page `/companion-personalization` (menu de l'utilisateur, après « Mes connexions agents ») :
  choix du rôle, consignes du rôle en lecture seule, consignes personnelles (5 000 caractères).
- `GET` / `PATCH /api/me/companion-personalization` : toujours la personne connectée.
- **Branchement sur la session** : à l'ouverture, le compagnon reçoit les consignes de base,
  puis celles du rôle, puis celles de la personne (`companions/instructions.py`). Lu une fois,
  à l'ouverture. Les garde-fous restent tenus par le code, pas par ce texte.
- La page est construite par sections : skills et MCP y ajoutent la leur.

### 4. Skills : catalogue, choix, propositions (e79a0079)
- Migration `0077_companion_skills.sql` : `companion_skills` (état `public`, `pending`,
  `refused` ; deux skills publiques jamais du même nom) et `companion_skill_choices` (les
  skills cochées ; retirer une skill la décoche chez tous).
- Administrateur : section « Skills » du back-office des compagnons
  (`/api/admin/companion-skills`) — créer, modifier, retirer, valider ou refuser une
  proposition avec un motif.
- Utilisateur : section « Skills » de la page de personnalisation — cases à cocher sur le
  catalogue public, et ses propositions (`/api/me/companion-skill-proposals`) avec leur état.
- **Branchement sur la session** : les skills cochées et encore publiques sont écrites dans
  un répertoire temporaire propre à la session, donné au moteur, supprimé à la fermeture
  (`companions/copilot_skills.py`). Sans skill cochée, les options du moteur ne changent pas.
- Une skill n'est que du texte : le `SKILL.md` est écrit champ par champ (nom et
  description seulement), le nom du répertoire est contraint, `permission_handler` n'est
  pas modifié.

### Hors tickets
- `frontend/src/companion/ValidationBadge.tsx` (commit `e926319`) : la vignette « En attente de
  validation », commune aux propositions de skills et de MCP. Posée une fois, avant les deux
  tickets, pour qu'ils partagent la même signalétique.

## Décision de Gael pendant la session
- **OAuth des MCP** : « Le serveur de test actuel n'est pas capable de faire du oauth
  actuellement. Tu implémentes ce qu'il faut, on fera les tests quand je serai sur une machine
  plus propre. » Le ticket 5 livre donc les deux accès (jeton et OAuth) ; OAuth est testé
  contre un faux serveur, et reste **à vérifier contre un vrai serveur** par Gael.

## Méthode
Les cinq tickets ont été confiés à des agents dans des arbres de travail à part, puis relus
et fusionnés ici (`git merge`, conflits résolus en gardant les deux côtés). Tickets 1 et 2 en
parallèle, puis 3, puis 4 et 5 en parallèle. Piège rencontré : l'arbre de travail d'un agent
est créé sur un vieux commit ; chaque consigne demande désormais de l'avancer d'abord
(`git merge --ff-only <tête>`).

## Vérifications
- Tickets 1 et 2 fusionnés : backend 252 tests ciblés verts ; frontend 272 verts (26 fichiers).
- Ticket 3 fusionné : backend 146 tests ciblés verts ; frontend 143 verts (13 fichiers) ; page
  vue dans un vrai navigateur par l'agent (base jetable, tout arrêté ensuite).
- Ticket 4 fusionné : backend 271 tests ciblés verts ; frontend 113 verts (10 fichiers). Le
  contenu envoyé au moteur est vérifié avec le vrai client du SDK et une connexion simulée.
- `tsc` et `eslint` propres à chaque fusion.
- Suites complètes de fin d'epic : *à venir*.

## Non vérifié (à faire par Gael)
- **Le vrai moteur Copilot** : pas de jeton GitHub Copilot ici. La preuve s'arrête au moteur
  simulé et au contenu exact donné au SDK. À constater avec un vrai compte : une consigne
  vérifiable dans un rôle (« réponds toujours en commençant par OK »).
- **Les skills avec le vrai moteur** : qu'il charge le répertoire, que le modèle s'en serve,
  et que son outil `skill` ne demande pas une permission que notre gestionnaire refuse. Test
  pas à pas dans la fiche e79a0079 (skill `reponse-ok`, marqueur `OK-SKILL-42`).
- L'écran « Mes secrets », la case « Partagé » et les écrans des skills n'ont pas été vus
  dans un navigateur.
- La migration 0075 n'a pas été jouée sur une copie de données réelles.
- Le français des écrans reste à valider.

## Questions pour Gael

### Secrets (8b109524)
1. **Imports par API existants** : ils citent des secrets de l'administrateur et sont lancés
   par des personnes qui ne le sont pas. En attendant, une tolérance les laisse fonctionner
   (un secret d'avant la migration sert encore les imports qui le citaient déjà, sans être
   visible ni choisissable). Choix : (a) garder la tolérance ; (b) la retirer, et cocher
   « Partagé » sur les secrets voulus ; (c) partager d'office les secrets d'API existants.
   Avis : (a) maintenant, puis (b).
2. Un secret personnel doit-il pouvoir servir à un objet commun (une connexion de forge) ?
   Aujourd'hui non.
3. Retirer le partage doit-il aussi arrêter les connexions et connecteurs déjà réglés avec ce
   secret ? Aujourd'hui non : seuls les imports signalent l'erreur.

### Rôles (35bdf5ea)
4. La personnalisation est **par utilisateur**, et non par couple (utilisateur, compagnon) :
   d'accord ?
5. Les bornes (libellé 80, description 300, consignes 20 000 caractères) conviennent-elles ?
6. Faut-il rendre les consignes obligatoires pour créer un rôle ? Aujourd'hui non.
7. La zone de texte simple pour les consignes convient-elle (plutôt que l'éditeur Markdown
   visuel, qui réécrit le texte) ?

### Page de personnalisation (89ec7140)
8. 5 000 caractères pour les consignes personnelles : la bonne limite ?
9. Si les consignes personnelles contredisent celles du rôle, qui l'emporte ?
10. Peut-on revenir à « aucun rôle » ? Aujourd'hui oui.
11. Faut-il donner le nom du rôle au compagnon ? Aujourd'hui non.
12. Veut-on un bouton « appliquer maintenant » (qui efface la conversation en cours) ?
13. Sans compagnon accepté, la page reste accessible par son adresse : faut-il la fermer ?
14. Tout utilisateur connecté lit les consignes de tous les rôles : voulu ?

### Skills (e79a0079)
15. Une skill doit-elle pouvoir embarquer d'autres fichiers que `SKILL.md` (scripts,
    modèles) ? Aujourd'hui non (point « s'arrêter et demander » du ticket).
16. L'utilisateur doit-il pouvoir lire les instructions d'une skill publique avant de la
    cocher ? Aujourd'hui : nom et description.
17. Faut-il prévenir l'auteur d'une validation ou d'un refus ? Aujourd'hui il le voit sur
    sa page.
18. Une proposition refusée disparaît de la vue de l'administrateur : faut-il un historique ?
19. Deux écarts au ticket : les instructions sont obligatoires, et le nom est contraint au
    format Agent Skills (minuscules, chiffres, tirets). D'accord ?
20. Le SDK sait recevoir des skills fournies par un serveur MCP : un MCP supplémentaire
    pourrait en proposer à une session qui a déjà des skills. Faut-il l'interdire ?
