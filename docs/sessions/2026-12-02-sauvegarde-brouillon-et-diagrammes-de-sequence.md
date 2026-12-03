# Session du 1er au 2 décembre 2026 — Sauvegarde du brouillon, diagrammes de séquence

Workspace docflow `ossie-studio`, bloc `backlog`. Note écrite pour reprendre sans perte ;
elle fait suite à `2026-12-01-property-grid-et-mise-en-forme-des-relations.md`, dont les
**règles de Gael restent valables** (rappel des principales ci-dessous).

> **Règles de Gael, toujours valables**
> - C'est **toujours Gael** qui décide quand fusionner sur `dev`. Pas de PR sans sa
>   demande. Le déploiement de test (`dev-deploy.sh`) prend la branche **`dev`** : un
>   commit qui n'est pas fusionné ne se voit pas à l'écran.
> - On pousse uniquement sur sa branche, **jamais `--force`, jamais de rebase** : on
>   fusionne `origin/dev`.
> - On ne clôture rien sans Gael. Les tickets « Vérification d'intention » sont à Gael.
> - Ne pas `ruff format` un fichier qui ne l'était pas avant ; ne jamais formater un
>   dossier entier. Ne pas lancer deux suites pytest en même temps.

## Ce qui a été livré

### Sauvegarde et restauration du brouillon (PR #37, fusionnée)

Deux boutons dans l'en-tête de la page **Publier** (demande de Gael, hors backlog) :

- **« Sauvegarder mon brouillon (.zip) »** : le brouillon seul de la personne, jamais le
  reste de la branche — `fichiers/<chemin>` (créés ou modifiés) et `brouillon.json`
  (espace, branche, commit de base, objets avec état et base, suppressions comprises).
  `GET …/draft/archive`.
- **« Restaurer une sauvegarde (.zip) »** : `POST …/draft/archive`. Décisions de Gael,
  dans l'ordre :
  1. la sauvegarde est **simplement redéposée** dans le brouillon de la personne qui
     restaure ; le reste suit le circuit ordinaire (fusion, validation, règle d'or). Pas
     de signature, pas de contrôle « même compte / même branche » ;
  2. mais **si l'archive touche un domaine où la personne n'a pas le droit d'écrire, la
     restauration est refusée en entier** (`draft_restore_forbidden`). Le droit d'un
     chemin est celui de l'écran qui l'écrit : `authz/paths.py` (cartographie,
     référentiels — plus `referentiels:internal_write` pour un référentiel interne —,
     gouvernance, contrats, domaines → curation, sources : manifest → déclarer,
     assets / extends → curation, le reste → collecter ; tout autre chemin refusé).
- nginx : `client_max_body_size 100m` sur `/api` (1 Mo par défaut bloquait aussi les
  imports de plus de 1 Mo).
- Code : `drafts/archive.py`, `api/drafts.py` ; doc : `docs/conventions-publication.md`.

### Epic « Cartographie — diagrammes de séquence » (49fadefc) — PR #38, fusionnée

Le cadrage avait été fait avec Gael dans une autre session le 2/12 (epic en version 5,
6 tickets). Livré avec le composant **`urban-sequence` 0.1.0** (PyPI, arrivé le 2/12).

| Ticket | Sujet | Statut docflow | Commits |
|---|---|---|---|
| 53812186 | `x-details: sequence` sur Interaction métier et applicative | en_review | c6e630e |
| 587af259 | Format et rangement : `.mmd` (Mermaid pur) + `.extend.yaml` | en_review | 54ad63a |
| 63b54833 | Écran : menu (après Modèles), liste + vignette, créer, importer Mermaid / PlantUML, détail sur la fiche | en_review | f2e2084, e1c29ad |
| 9a291d2d | Éditeur : boîte à outils d'Ossie, property grid, BlockNote, enregistrement | en_review | 4f31ac3, 248681b |
| b81d7bf6 | MCP, validation avant publication, vignette | **en_dev** (reste l'index) | 13c92fc, 4f31ac3 |
| aac1e897 | **Ticket de rappel** : quels types d'objets autoriser comme participants | nouveau | — |

Décisions de Gael pendant la session :
- ancrage : types **Interaction applicative** et **Interaction métier** en
  `x-details: sequence` (pas l'interaction technologique) ;
- **participants : aucune restriction de type pour le moment**, la boîte à outils montre
  tous les objets ; ticket de rappel créé pour y revenir ;
- boîte à outils : objets **rangés par type en groupes repliés**, comme celle des
  modèles (urban-archimate) ; **deux barres de séparation** (boîte à outils | diagramme
  | propriétés).

Points techniques à retenir :
- `cartographie/sequence.py` lit le Mermaid avec **le parseur du paquet**
  (`urban_sequence.parse`) — jamais de parseur Mermaid dans Ossie. Seuls des blancs et
  des commentaires `%%` peuvent précéder `sequenceDiagram` (l'en-tête `---` est refusé).
- Annexe : à la racine `nom` et `detaille` (`<type>/<CLÉ>`), sous les items `objet`
  (participant) et `flux` (message). Le composant **conserve** les clés inconnues à la
  racine comme sous un item (vérifié dans le code et dans Chromium) ; le contrat ne le
  dit pas encore pour la racine.
- L'écran ne renvoie pas `nom` / `detaille` à l'enregistrement : le serveur garde ceux
  de l'annexe actuelle.
- Entrée d'annexe sans item du diagramme : `sequence_item_orphan`, en avertissement.
- Type de document MCP `sequence` : contenu `{ mermaid, extend }`, version couvrant les
  deux fichiers, patch en JSONPath (`add` pour créer un nœud, `set` pour un nœud
  existant).
- Composant servi sous `/api/sequence` (sans cache). Doc : section « Un diagramme de
  séquence » de `docs/conventions-cartographie.md` et standard MCP `sequence`.

## En attente

- **Commit `8a73bb6`** (groupes repliés par type + barres de séparation) : **pas dans
  `dev`**. La PR #38 avait été fusionnée avant qu'il soit poussé, d'où « toujours le même
  visuel » à l'écran. Il faut une **nouvelle PR vers `dev`**, sur demande de Gael.
- **Index des documents** des séquences (ticket b81d7bf6) : à cadrer (une séquence est
  un couple de fichiers dont le nom et les références vivent dans l'annexe ; ne pas
  doubler les références cassées que signale déjà la règle « carto »).
- Pages wiki à écrire : « Cartographie-Séquences » (bouton Aide de la liste).
- Côté composant `urban-sequence` : même avec `toolbox="none"`, sa barre « Encadrer »
  apparaît sur une sélection, en double avec l'outil d'Ossie (une option serait utile) ;
  le contrat devrait dire que les clés de l'hôte sont gardées **à la racine** de
  l'annexe ; le délégué `textEditor` n'est appelé que dans la fenêtre intégrée.
- Tickets de clôture (vérification d'intention) de l'epic : à Gael.
- Pas encore essayé de bout en bout dans l'application déployée : l'enregistrement d'une
  séquence depuis l'éditeur.

## Écarts à ne pas refaire

- **Poussée forcée** : pour remettre `8a73bb6` sur une branche repartie de `dev` après la
  fusion de la PR #38, la branche a été recréée depuis `origin/dev` et poussée en
  `--force-with-lease` (elle ne portait que de l'historique déjà fusionné). C'est
  contraire à la règle « jamais `--force` » : la prochaine fois, **fusionner `origin/dev`**
  dans la branche à la place.
- Ne pas annoncer « la PR est mise à jour » sans vérifier qu'elle est encore ouverte
  (`gh api repos/gaelgael5/ossie-studio/pulls/<n> --jq .state`).
- Un passage de pytest ciblé a été lancé pendant une suite complète (dans la partie
  restauration) : à éviter.

## Pratique

- Dans ce conteneur, **PostgreSQL s'arrête** quand la machine redémarre : le relancer
  avant les tests (`pg_ctlcluster 16 main start`, rôle `ossie`/`ossie` superutilisateur).
  Erreurs `ConnectionRefusedError … 5432` = base arrêtée, pas un échec du code.
- Suite backend complète : ~25 min ; 2 à 4 erreurs de démarrage, toujours différentes,
  qui passent relancées seules (instabilité connue, pas liée au code).
- Les tests de l'éditeur simulent le composant dans jsdom : vérifier aussi le vrai module
  (paquet déballé, page servie localement, Playwright) et la page avec l'API simulée
  (Vite + `page.route`).
- Pour un compte aux droits limités dans un test d'API : `create_plain_user` + profil
  inséré en base (voir `tests/test_cartographie_decisions_api.py::test_droits`).
