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
Les six tickets sont faits, poussés et au statut **en_review** dans docflow ; chaque fiche a sa
section « Réalisation » (fait, écarts, questions). Le ticket 7 (clôture, 9218d1e5) attend Gael.

| # | Ticket | Commits | Ce qui existe |
|---|---|---|---|
| 1 | c652580c — format et rangement | `b762697` | `themes/<slug>/manifest.yaml` (label, description, références) ; documents locaux au thème ; service commun, droits `themes:read` / `themes:write` |
| 2 | eae7f3df — menu Thèmes | `210390d`, `ea849d5` (fusion `718e73d`), `b552864`, `1293c1a` | menu « Thèmes » après « Documentation » ; liste et création (label + slug) ; écran d'un thème en répertoires par type, pictogrammes ; fenêtre « Ajouter » (recherche multi-types, cases à cocher) ; « Retirer du thème » ; référence cassée marquée ; retour au thème depuis l'écran d'un élément |
| 3 | 628de858 — créer depuis un thème | `1446c23`, `fbe7022`, `163452d`, `d7b49ea` | bouton « Créer » (une entrée par catégorie) : l'élément est créé par la création habituelle de sa catégorie, à sa place, puis référencé ; document local au thème créé, lu et rédigé dans le thème |
| 4 | c3b4d25d — « Ajouter dans un thème » | `1419601`, `9e34777` (fusion `2271a10`) | entrée dans le menu « … » des modèles, séquences, processus et décisions, et dans la barre d'actions d'un objet et d'un document ; fenêtre des thèmes à cocher (plusieurs à la fois), décocher retire le lien ; créer un thème depuis la fenêtre ; une seule écriture à la validation |
| 5 | 5c0bd047 — répertoires thématiques | `6f6bdfb`, `6fcc213`, `b99eb21` (fusion `5ac2dbd`) | répertoire virtuel « Thèmes » dans l'arborescence Documentation : un répertoire par thème, un sous-répertoire par type, tous les éléments ; un document s'affiche sur place, un autre élément s'ouvre dans son écran et le retour ramène au même thème, même filtre, même dépliage ; référence cassée affichée comme telle |
| 6 | 12843b76 — index, validation, MCP | `e11d102`, `ccc3345`, `86958bc` (fusion `89db166`) | types `theme` et `theme_document` dans l'index ; référence cassée signalée à la validation (avertissement) ; primitives MCP communes ; `INDEXER_VERSION` 23 ; la page Publier mène à l'écran du thème |

Conventions écrites : `docs/conventions-themes.md`, et les sections ajoutées à
`docs/conventions-documentation.md` (répertoires thématiques) et `docs/conventions-navigation.md`.

Quatre tickets ont été confiés à des agents dans des arbres de travail à part (2, 4, 5 et 6),
puis fusionnés ici (`git merge`, conflits résolus en gardant les deux côtés). Le ticket 3 a été fait
directement sur la branche.

### Vérifications (epic Thèmes)
- Ticket 6 : 52 nouveaux tests backend ; après fusion, 119 tests backend ciblés et 13 tests
  frontend passent.
- Ticket 2 : après fusion, 150 tests backend ciblés ; tests frontend des thèmes verts.
- Ticket 3 : 20 tests backend ciblés, 98 tests frontend ciblés ; `tsc`, `eslint`, `ruff`,
  `mypy` propres ; contrôle visuel dans le navigateur (menu « Créer », fenêtres, éditeur du
  document local, écran de création d'un objet).
- Ticket 4 : après fusion, 86 tests backend ciblés et 915 tests frontend ciblés.
- Ticket 5 : après fusion, 103 tests backend ciblés.
- Contrôle visuel d'ensemble dans le navigateur (serveur de développement + API simulée) :
  Documentation › Thèmes › thème › objet › fiche réelle de l'objet › « Ajouter dans un thème »
  › retour. L'adresse de retour est identique à celle de départ (thème, filtre, dépliage,
  sélection) ; aucune erreur dans la console.
- Suite frontend complète de fin d'epic (tête `b207b4d`) : **1 597 passés** (200 fichiers).
  `tsc` et `eslint` propres.
- Suite backend complète de fin d'epic (tête `5ac2dbd`, dans un arbre de travail à part) :
  **3 232 passés**, aucun échec (37 min). Les commits suivants ne touchent que l'écran et la
  documentation.
- Un test fragile corrigé (`b207b4d`) : la création d'un objet depuis un thème passait seule
  et échouait quand toute la suite tournait en parallèle. Il attend maintenant que « Créer »
  soit actif avant de cliquer.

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

Thèmes 5 — répertoires thématiques (5c0bd047) :
35. Avec un filtre de nature actif (Locaux, Copies, Liens), les éléments de thème qui ne
    sont pas des documents disparaissent. Est-ce voulu, ou doivent-ils rester ?
36. Clic sur un objet, un modèle… : sélection puis bouton « Ouvrir » (fait), ou ouverture
    directe de son écran au clic ?
37. Les thèmes vides doivent-ils apparaître dans l'arborescence ?
38. Un document référencé, ouvert depuis un thème, garde Modifier, Déplacer et Supprimer
    (c'est le vrai document) ; le déplacer casse la référence du thème. Masquer ces actions
    à cet endroit, ou avertir ?
39. Le compteur « N documents » n'inclut pas les références des thèmes. Est-ce le bon compte ?
40. La description du thème, son état « nouveau » et les thèmes au manifeste illisible ne
    sont pas montrés dans la Documentation. À montrer ?
41. Chercher le label d'un thème retient toutes ses lignes. Souhaité ?
42. Un document local au thème se lit dans la Documentation et se rédige dans l'écran du
    thème. Faut-il pouvoir le rédiger aussi depuis la Documentation ?

Modèles de messages — aperçu (demande du 4 décembre, voir plus bas) :
43. Les onglets s'appellent « Aperçu » et « Technique ». Est-ce bon ?
44. Les valeurs d'exemple sont « Camille Exemple », des liens en `ossie.example` et 60
    minutes, les mêmes en français et en anglais. Préfères-tu la vraie durée réglée et la
    vraie adresse de l'application ?
45. « Compte déjà existant » a deux formes (compte avec mot de passe, compte d'un
    fournisseur d'identité). L'aperçu ne montre que la première. Veux-tu voir les deux ?
46. « Technique » montre le nom dans Listmonk, le sujet et la source HTML avec ses
    variables. Faut-il autre chose (liste des variables, bouton copier) ?
47. La liste montre les dix modèles d'Ossie, y compris ceux pas encore poussés, marqués
    « (à synchroniser) ». Ou seulement ceux déjà dans Listmonk ?
48. L'écran montre le modèle tel qu'Ossie le pousse, pas relu depuis Listmonk : une retouche
    faite directement dans Listmonk ne se voit pas. Suffisant ?
49. À l'ouverture, rien n'est choisi. Préfères-tu un modèle déjà affiché ?
50. Le compteur « N modèle(s) synchronisé(s) sur M » ne compte plus un modèle modifié depuis
    sa dernière synchronisation (avant, il comptait tout modèle déjà poussé). D'accord ?
51. Les noms en clair : « Mail de test », « Confirmation d'inscription », « Compte déjà
    existant », « Réinitialisation du mot de passe », « Connexion par un fournisseur
    d'identité ». À corriger ?
52. La liste fermée n'affiche que la culture (« Français ») : le message est rappelé dans un
    titre juste dessous. Pour l'avoir dans la liste fermée elle-même, il faut un composant
    de liste sur mesure. En veux-tu un ?

### Les questions à trancher en premier
Trois d'entre elles changent le comportement ou touchent un point que le ticket demandait de
ne pas décider seul :
- **27** — créer un objet de la cartographie depuis un thème ouvre l'écran de création et
  revient au thème (repli nommé par le ticket). À valider.
- **18** — une référence cassée avertit sans bloquer la publication.
- **15** — déplacer un document de la Documentation casse les références des thèmes
  (signalées, pas réparées). Identité stable ou réparation automatique ?

## Hors epics — modèles de messages : aperçu
Demande de Gael en fin de session : « Dans les réglages sur les modèles de message, je
voudrais la possibilité de voir les templates que je synchronise […] sélectionner le template
dans une liste déroulante […] voir en décalé, un peu comme sur un arbre, les cultures prises
en charge […] je vois le template final, et avec un onglet je vois le template en mode
technique. » Confiée à un sous-agent, relue puis fusionnée (`b405150`, `337c68d`, fusion
`31c9cd9`). **Ticket docflow b50ae69a**, créé après coup à la demande de Gael, rangé dans
l'epic « Inscription » (a8c820ce) comme évolution du ticket 2 (97b00ec2, page « Serveur de
mail »), statut « En review ». Il porte la demande, les critères, la réalisation et les
questions 43 à 52. Il est ajouté aux prédécesseurs du ticket 6 de l'epic (7c96c2c9,
vérification d'intention), à la demande de Gael. Le ticket « Adresse publique de
l'application » (8d42cd94), ajouté à l'epic le 1er décembre, y est ajouté aussi.

- **Écran** (Réglages › Serveur de mail › Modèles de messages) : une liste déroulante rangée
  par message, ses cultures en retrait ; l'onglet « Aperçu » montre le mail tel que le
  destinataire le verra, rempli avec des valeurs d'exemple ; l'onglet « Technique » montre
  le nom dans Listmonk, le sujet et la source. Lecture seule, droit de lecture des réglages.
- **État de chaque modèle** d'après l'empreinte rangée à la synchronisation : synchronisé,
  modifié depuis, jamais poussé.
- **Serveur** : `GET /api/mail/templates` et `GET /api/mail/templates/{message}/{langue}` ;
  le rendu d'exemple vit à un seul endroit (`mail/preview.py`).
- **Isolement** : l'aperçu est dans un cadre sans aucune permission. Vérifié dans Chromium
  avec un mail volontairement hostile : aucun script exécuté, aucun formulaire envoyé,
  aucune fenêtre ouverte.
- **Limites dites par l'agent** : le rendu est un remplacement simple des variables, pas le
  moteur de Listmonk ; aucun essai contre un vrai Listmonk ; contrôle dans Chromium seulement.
- Vérifications après fusion : 50 tests backend ciblés, 44 tests frontend ciblés, `tsc`,
  `eslint`, `ruff`, `mypy` propres. Les suites complètes de fin d'epic avaient tourné
  **avant** cette fusion ; elles ont été relancées ensuite (voir « Fusion de `dev` en fin de
  session ») et couvrent maintenant cet aperçu.

## Fusion de `dev` en fin de session
À la demande de Gael, `origin/dev` (`5e2cb43`) est fusionnée dans la branche (`8495ecd`),
sans rebase. `dev` apportait deux commits, tous deux dans le frontend : les réglages qui
s'ouvrent en place sous leur tuile, et le bloc « À propos » du menu de l'utilisateur.

- Un conflit, dans `frontend/src/styles.css` : les deux côtés ajoutaient des règles au même
  endroit. Les deux blocs sont gardés.
- Vérifié après fusion : `tsc` et `eslint` propres, **suite frontend complète : 1 606 tests
  dans 200 fichiers**. Elle couvre aussi l'aperçu des modèles de messages, qui n'avait eu
  que des tests ciblés.
- **Suite backend complète relancée** à la demande de Gael, sur `773eedc` (la branche avec
  `dev` fusionnée) : **3 248 tests passés** en 35 min 53 s, aucun échec. Elle couvre l'aperçu
  des modèles de messages, qui n'avait eu que 50 tests ciblés.
- La branche est à jour par rapport à `dev` : 0 commit de retard.

## Pour la suite
1. **Relecture par Gael** des douze tickets en review (six par epic), puis passage en Done —
   décidé par Gael.
2. **Clôtures** : ticket 7 de chaque epic (83e37395 pour Documentation, 9218d1e5 pour
   Thèmes), avec Gael uniquement.
3. **Fusion sur `dev`** : décidée par Gael. La branche `claude/eloquent-newton-m6qqf0`
   contient les deux epics ; aucune PR n'a été ouverte.
4. Réponses aux questions ci-dessus : chacune est aussi dans la fiche docflow de son ticket.
5. À vérifier sur un poste réel : l'aperçu Mermaid dans l'éditeur (question 6).

Aucune migration de base pour ces deux epics. `INDEXER_VERSION` vaut maintenant 23 : l'index
des documents se reconstruit au démarrage.
