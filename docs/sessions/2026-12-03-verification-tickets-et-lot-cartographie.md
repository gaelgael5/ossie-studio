# Session du 3 décembre 2026 — Vérification des tickets « En cours », lot de cinq features

Workspace docflow `ossie-studio`, bloc `backlog`. Note écrite pour reprendre sans perte
après un reset ; elle fait suite à `2026-12-02-sauvegarde-brouillon-et-diagrammes-de-sequence.md`,
dont les **règles de Gael restent valables** (fusion sur `dev` décidée par Gael, pas de PR
sans sa demande, jamais `--force` ni rebase, pas deux suites pytest en même temps…).

Branche de travail : `claude/eloquent-newton-m6qqf0` (fusionnée avec `origin/dev` à
`81cad66`, poussée).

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

| Ticket | Statut docflow | État |
|---|---|---|
| 12fd37ad Page « Liaisons » | en_dev | agent en cours, non commité |
| 2e089666 Diagrammes associables (`x-details` en liste) | en_dev | agent en cours, non commité |
| ee2949c2 Parseurs PlantUML et Mermaid | en_dev | agent en cours, non commité |
| 4ddec033 Import d'une séquence depuis raw | en_dev | pas démarré : attend la fusion d'ee2949c2 |
| 481c0dc1 Éditeur de séquence : tracé et lien | **nouveau** | **mis de côté** : Gael le traite dans le composant |

### 481c0dc1 — mis de côté
- urban-sequence **0.2.0** (déjà sur `dev`, 81cad66) livre le geste « tirer d'un
  participant à un autre » et la clé d'annexe réservée `link: { ref, label }` ; le ticket
  urban-sequence 92d63372 a été redéfini le 3 décembre (pas de délégué `attach`, le lien se
  choisit dans la grille de l'hôte).
- Une première intégration a été faite puis **annulée** à la demande de Gael : commit
  `0c953fe` (lisible dans l'historique), annulé par `47d21d4`. Elle calculait `link` à
  partir d'`objet`/`flux` à l'ouverture et le retirait à l'enregistrement. Vérifiée avec le
  vrai module (Vite + `page.route`, Playwright) : le geste crée le message, la grille
  d'Ossie l'affiche, le marqueur suit la grille sans recharger.

### Les trois agents (worktrees locaux, rien de poussé)
| Ticket | Worktree | Branche locale |
|---|---|---|
| 12fd37ad | `.claude/worktrees/agent-a8514af79ebfcdd53` | `worktree-agent-a8514af79ebfcdd53` |
| 2e089666 | `.claude/worktrees/agent-abf0e29c5c2143a87` | `worktree-agent-abf0e29c5c2143a87` |
| ee2949c2 | `.claude/worktrees/agent-a51c89bb505b0bf7b` | `worktree-agent-a51c89bb505b0bf7b` |

- **Leur base est `origin/main` (4670fce), 32 commits derrière la branche de travail.**
  Pour fusionner : fusionner leur branche dans `claude/eloquent-newton-m6qqf0`, résoudre
  les conflits (attendus dans `fr.ts`, `en.ts`, `apiClient.ts`, `App.tsx`, `Layout.tsx`,
  `styles.css`, `cartographie/sequence.py`), relancer tests et typage.
- Leur travail n'existe que dans ce conteneur tant qu'il n'est pas commité et fusionné :
  un conteneur recyclé le perd.
- Consignes données : lire le ticket dans docflow, `uv sync --frozen` dans le worktree,
  reprendre les motifs existants (« reprendre ce qu'on a fait »), FR + EN, tests par
  critère, commit local « `<résumé> (ticket xxxxxxxx)` », **ne changer aucun statut**,
  et sur un point « s'arrêter et demander » : ne pas deviner, le décrire dans le rapport.
- Points d'arrêt prévus :
  - ee2949c2 : **pas de rendu PlantUML** (l'étude 9b17aa42 n'est pas validée) ; la vue
    montre le texte source avec « rendu à venir ». Aucun serveur de rendu, jamais.
  - 2e089666 : s'arrêter si le format `x-details` en liste oblige à casser les espaces existants.
  - 12fd37ad : s'arrêter si les relations permises ne se calculent pas sans dupliquer les règles.
  - 4ddec033 : question du ticket, copie indépendante ou suivi du diagramme de raw.

## Questions ouvertes pour Gael
1. Créer un ticket pour la réserve de gouvernance de a512d8c3 ?
2. ee2949c2 : le passer en review sans le rendu PlantUML (qui attend l'étude), ou garder
   le rendu dans un ticket à part ?

## Pratique (environnement cloud)
- PostgreSQL local : `pg_ctlcluster 16 main start`, rôle `ossie` / `ossie` (superuser),
  utilisé par `tests/conftest.py` pour les bases jetables.
- `cd backend && uv sync --frozen` installe tout, dont `microsoft-copilot-sdk` (module
  `copilot`) qui manquait.
- Statut docflow : sonder avec `expected_version=999`, lire `error_detail.version`, renvoyer.
- Les worktrees d'agents sont exclus localement (`.git/info/exclude`), pas dans `.gitignore`.
