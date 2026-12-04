# Session du 4 décembre 2026 — Epics « Documentation » puis « Thèmes », sans Gael

Suite de `2026-12-04-backlog-sans-gael.md` (demande de Gael : « faire les epics sur les
thèmes » ; l'epic Thèmes s'appuie sur l'epic Documentation, livré d'abord). Les **règles de
Gael restent valables** : fusion sur `dev` décidée par Gael, pas de PR sans sa demande, jamais
`--force` ni rebase, pas deux suites pytest en même temps, passage en Done décidé par Gael,
clôtures avec Gael uniquement.

Branche : `claude/eloquent-newton-m6qqf0` (poussée). `origin/dev` y a été fusionné au début
(`db12083`).

## Epic Documentation — 7609b4d5
Les six tickets sont faits, poussés et au statut **en_review** dans docflow ; chaque fiche a sa
section « Réalisation » (fait, écarts, questions). Le ticket 7 (clôture, 83e37395) attend Gael.

| # | Ticket | Commits | Ce qui existe |
|---|---|---|---|
| 1 | e51e0eab — format et rangement | `de6385b` | `documentation/<chemin>/<slug>.md` ; natures local, copie de raw, lien externe ; service commun, droits `documentation:read` / `documentation:write` |
| 2 | ecd59686 — espace Documentation | `bb4a035`, `5adca53`, `37747b3`, `5320b2b` | menu principal, arborescence, pictogrammes par nature, filtres, documents locaux (éditeur visuel), liens externes, répertoires |
| 3 | b390e4c0 — copier un document de raw | `b6a865a`, `4e76258`, `94259cb` | « Copier dans la documentation » depuis l'Explorateur, choix du répertoire ; copie en lecture seule ; indicateur « original modifié » et « Rafraîchir » ; « original disparu » |
| 4 | cdebc9cc — contrats en répertoires virtuels | `0263f07` | répertoire virtuel « Contrats », un sous-répertoire par contrat documenté ; rien n'est écrit sous `documentation/` ; lecture et rédaction du document du contrat sur place |
| 5 | 0a5b6031 — retour à l'origine | `2715fd5`, `8eaf18b` | paramètre d'URL `retour` (adresse complète de l'écran d'origine) ; briques `OriginLink`, `OriginBack`, `BackLink`, `useOrigin` ; branché sur la Documentation, la fiche d'un contrat et les cinq écrans de cartographie |
| 6 | e00feca5 — index, validation, MCP | `77d7d9c`, `50ab1c2`, `d5bb122` | documents dans l'index, règles de validation avant publication, primitives MCP, standard `documentation.md` |

Conventions écrites : `docs/conventions-documentation.md`, `docs/conventions-navigation.md`.

### Vérifications (epic Documentation)
- Tests ciblés à chaque ticket (backend et frontend), `tsc`, `eslint` (seul l'avertissement
  préexistant de `CurationPage.tsx`), ruff et mypy sur les fichiers touchés.
- Contrôle visuel dans le navigateur (serveur de développement + API simulée) pour les
  tickets 2 à 5.
- Suite backend complète de fin d'epic (tête `2715fd5`, dans un arbre de travail à part) :
  **3 139 passés**, aucun échec (37 min).
- Suite frontend complète de fin d'epic (tête `8eaf18b`) : **1 505 passés** (194 fichiers).

## Epic Thèmes — b0b790f8
Chaque ticket fait est poussé et au statut **en_review**, avec sa section « Réalisation ». Le
ticket 7 (clôture, 9218d1e5) attend Gael.

| # | Ticket | Commits | Ce qui existe |
|---|---|---|---|
| 1 | c652580c — format et rangement | `b762697` | `themes/<slug>/manifest.yaml` (label, description, références) ; documents locaux au thème ; service commun, droits `themes:read` / `themes:write` |
| 2 | eae7f3df — menu Thèmes | `210390d`, `ea849d5` (fusion `718e73d`), `b552864`, `1293c1a` | menu « Thèmes » après « Documentation » ; liste et création (label + slug) ; écran d'un thème en répertoires par type, pictogrammes ; fenêtre « Ajouter » (recherche multi-types, cases à cocher) ; « Retirer du thème » ; référence cassée marquée ; retour au thème depuis l'écran d'un élément |
| 3 | 628de858 — créer depuis un thème | `1446c23`, `fbe7022`, `163452d`, `d7b49ea` | bouton « Créer » (une entrée par catégorie) : l'élément est créé par la création habituelle de sa catégorie, à sa place, puis référencé ; document local au thème créé, lu et rédigé dans le thème |
| 4 | c3b4d25d — « Ajouter dans un thème » | `1419601`, `9e34777` (fusion `2271a10`) | entrée dans le menu « … » des modèles, séquences, processus et décisions, et dans la barre d'actions d'un objet et d'un document ; fenêtre des thèmes à cocher (plusieurs à la fois), décocher retire le lien ; créer un thème depuis la fenêtre ; une seule écriture à la validation |
| 6 | 12843b76 — index, validation, MCP | `e11d102`, `ccc3345`, `86958bc` (fusion `89db166`) | types `theme` et `theme_document` dans l'index ; référence cassée signalée à la validation (avertissement) ; primitives MCP communes ; `INDEXER_VERSION` 23 ; la page Publier mène à l'écran du thème |

**Ticket 5 : À COMPLÉTER**

Convention écrite : `docs/conventions-themes.md`.

### Vérifications (epic Thèmes)
- Ticket 6 : 52 nouveaux tests backend ; après fusion, 119 tests backend ciblés et 13 tests
  frontend passent.
- Ticket 2 : après fusion, 150 tests backend ciblés ; tests frontend des thèmes verts.
- Ticket 3 : 20 tests backend ciblés, 98 tests frontend ciblés ; `tsc`, `eslint`, `ruff`,
  `mypy` propres ; contrôle visuel dans le navigateur (menu « Créer », fenêtres, éditeur du
  document local, écran de création d'un objet).
- Ticket 4 : après fusion, 86 tests backend ciblés et 915 tests frontend ciblés.
- **Suites complètes de fin d'epic : À COMPLÉTER**

## Questions ouvertes pour Gael
Toutes sont aussi écrites dans la fiche docflow du ticket concerné.

Documentation 1 — format (e51e0eab) :
1. Un répertoire a un slug (son nom dans le dépôt) et un nom affiché : est-ce bien ce que tu
   veux, ou le nom du répertoire suffit-il ?
2. Le titre d'un document local est son premier titre de niveau 1. D'accord ?
3. Un lien externe n'accepte que `http` et `https`. D'accord ?
4. Un fichier que rien ne reconnaît sous `documentation/` est signalé, jamais supprimé. D'accord ?

Documentation 2 — écran (ecd59686) :
5. Une copie de raw garde « Déplacer » et « Supprimer » (seul son contenu est en lecture
   seule). Est-ce voulu ?
6. L'aperçu Mermaid ne s'affiche pas dans le conteneur de travail (la version installée de
   l'éditeur n'a pas la fonction d'aperçu) : à vérifier sur un poste réel.

Documentation 3 — copie de raw (b390e4c0) :
7. Droits : copier demande `documentation:write` **et** `sources:read` ; rafraîchir ne demande
   que `documentation:write`. D'accord ?

Documentation 4 — contrats virtuels (cdebc9cc) :
8. Un document de contrat marqué « raw » porte le pictogramme « copie de raw ». D'accord ?
9. Le répertoire « Contrats » est rangé après les répertoires réels, avant les documents de la
   racine. D'accord ?

Documentation 5 — retour (0a5b6031) :
10. « Position dans la liste » : la ligne sélectionnée est ramenée à l'écran, sans mémoriser
    le défilement au pixel. Suffisant ?

Documentation 6 — index, validation, MCP (e00feca5) :
11. Un agent peut-il supprimer une copie de raw ?
12. Faut-il exposer les répertoires aux agents (créer, renommer) ?
13. La recherche ne porte pas sur le texte Markdown des documents (titre, chemin et nature
    seulement). Suffisant ?
14. Un original modifié depuis la copie n'est pas signalé à la validation avant publication
    (il l'est à l'écran). Faut-il un avertissement ?

Thèmes 1 — format (c652580c) :
15. L'identité d'un document de la Documentation est son chemin : le déplacer casse les
    références des thèmes (elles sont signalées, pas réparées). Faut-il une identité stable,
    ou une réparation automatique au déplacement ?
16. Un document « local au thème » a-t-il besoin d'une nature à part, ou le pictogramme suffit ?
17. Les clés d'API d'espace (`credentials/service.py`, `_SPACE_READS`) ne donnent pas
    `themes:read`, `documentation:read` ni `definitions:read`. À ajouter ?

Thèmes 6 — index, validation, MCP (12843b76) :
18. Une référence cassée **avertit sans bloquer** la publication, comme pour Flux → contrats.
    On garde, ou elle doit bloquer ?
19. Un thème sans label bloque la publication ; un répertoire sans manifeste ou un fichier
    inconnu sous `themes/` est seulement signalé. D'accord ?
20. Un agent peut aussi supprimer un thème, le renommer, modifier ou supprimer un document
    local (comme pour les autres genres). On garde, ou on limite aux gestes du ticket ?

Thèmes 2 — menu et écran (eae7f3df) :
21. Un élément que la personne n'a pas le droit de lire est montré par son identité seule,
    marqué « non visible ». D'accord ?
22. « Ajouter » ne propose que les types que la personne peut lire. D'accord ?
23. Thème vide : « Ajouter » n'apparaît qu'une fois, dans l'état vide. D'accord ?
24. Un répertoire de type sans élément n'est pas affiché. D'accord ?
25. Un thème dont le manifeste est illisible ne peut être que supprimé. D'accord ?
26. La copie de travail laisse un répertoire vide après la suppression d'un thème ; il est
    ignoré (ni thème ni problème). Faut-il plutôt le nettoyer à la racine
    (`spaces/workdir.py`) ?

Thèmes 3 — créer depuis un thème (628de858) :
27. **Point « s'arrêter et demander »** : l'objet de la cartographie ne se crée pas sans
    quitter le thème (sa création est un écran entier). J'ai appliqué le repli nommé par le
    ticket : l'écran de création s'ouvre, ajoute l'objet au thème et y revient. À valider,
    ou préfères-tu une fenêtre réduite (type, clé, nom) dans le thème ?
28. Créer puis référencer sont deux écritures. Si la seconde échoue, l'élément existe sans
    être dans le thème (c'est dit, avec « Ajouter au thème »). Suffisant, ou faut-il une
    écriture unique côté serveur ?
29. Un document local au thème se lit et se modifie dans l'écran du thème (il n'a pas
    d'autre écran). D'accord ?

Thèmes 4 — « Ajouter dans un thème » (c3b4d25d) :
30. Les objets et les documents n'ont pas de menu « … » : l'entrée y est un bouton de la
    barre d'actions. Cela convient-il, ou faut-il leur créer un menu « … » ?
31. Un thème créé depuis la fenêtre reçoit l'élément tout de suite, sans attendre
    « valider ». Est-ce voulu ?
32. Décocher retire l'élément à la validation, sans confirmation de plus (le bouton annonce
    « Ajouter à N thème(s), retirer de M thème(s) »). Suffisant ?
33. L'entrée couvre les relations et tous les documents (local, copie de raw, lien), mais
    pas les documents des répertoires virtuels (contrats). Est-ce le bon périmètre ?
34. La description d'un thème n'apparaît qu'en infobulle dans la liste. Faut-il l'afficher ?

## Pour la suite
**À COMPLÉTER**
