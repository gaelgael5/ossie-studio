# Session du 29 novembre au 1er décembre 2026 — Gouvernance, DMN, Contrats, mise en forme des relations, Property grid

Workspace docflow `ossie-studio`, bloc `backlog`. Note écrite pour reprendre sans perte ;
elle fait suite à `2026-11-29-publication-branche-pr-et-suite.md`.

> **Règles de Gael, toujours valables**
> - C'est **toujours Gael** qui décide quand fusionner sur `dev`. Pas de PR sans sa
>   demande ; on ne surveille pas les PR.
> - On pousse uniquement sur sa branche, jamais `--force`, jamais de rebase : on
>   fusionne `origin/dev`. Ne plus lui parler de branche.
> - « À chaque fin d'epic tu récupères la branche de dev et tu enchaînes jusqu'à la
>   fin. » À la fin du lot, mettre sa branche à jour avec `dev`.
> - On ne clôture rien sans Gael. L'agent ne publie jamais. Les tickets « Vérification
>   d'intention » sont à Gael.
> - Les API sur les référentiels sont en lecture seule.
> - Pas de secret en clair ni dans les journaux. Ne pas contourner un refus de
>   permission.
> - Vérifier le dernier numéro de migration sur `origin/dev` avant d'en ajouter un
>   (dernier : **0065**).
> - Ne pas `ruff format` un fichier qui ne l'était pas avant
>   (`git show HEAD:backend/<fichier> | ruff format --check -`, lancé depuis
>   `backend/`) ; ne jamais formater un dossier entier.
> - Ne pas lancer deux suites pytest en même temps.
> - Ne pas modifier l'éditeur de Miles (`jsonjoy-builder`), pris tel quel.

## Déroulé d'un ticket

1. Statut au début : feature `en_dev` ; enabler, epic et bug `en_cours`.
2. Commit et push sur sa branche ; `origin/dev` fusionné à chaque fin d'epic.
3. Section « Réalisation (agent, date) » dans le corps du ticket (`update_document`,
   version du document attendue, contenu complet renvoyé).
4. Statut `en_review` (`set_property_value`, `prop_slug` « statut » ; la version
   attendue est celle de la **valeur**, d'ordinaire 1 puis 2 ; en cas de conflit,
   `error_detail.version` donne la bonne). Un bug n'a pas d'`en_review`.

## Tickets livrés (tous en revue, sauf mention)

**Domaines, publication, gouvernance (29–30/11)**

| Ticket | Sujet | Commit |
|---|---|---|
| f4cf2f77 | Le dataset dérivé suit son asset | db5d161, 652afd0 |
| 8b97e443 | Contrôles de cohérence des modèles et processus à la publication | b0c3e7b |
| 108a4a81 | Contrôles des imports, de la gouvernance, des assets et des domaines | 1e88eba, 8cafe34 |
| 68acadff, 82701310 | Métriques de modèle (écran, MCP, index) | cd6b2ac, 0eca2b3 |
| 4cbb5f50 (+e6fc0715) | Vérifier les valeurs déclarées des propriétés liées à un référentiel | 0e20a35 |
| db130ab5 | Tags gouvernés : usages sur les assets, suppression refusée si utilisé | 2641753 |
| bee7bfb1 | Certification d'un asset | f4d5280 |
| 71b8151e | Classifications : « utilisé par », renommage d'un niveau | 161de19 |

**DMN et Contrats (30/11–01/12)**

| Ticket | Sujet | Commit |
|---|---|---|
| 2b16e67b | `x-details`, standard de détail d'un type, migration explicite | a36433f |
| c68594d6, c5a78542, 970e183d | Décisions DMN : format, onglet, rattachements, MCP et index | 37a0ba0, 058c5d6, d4296e0 |
| 370d1409 | Décision DMN dans l'éditeur urban-dmn | bbc6ca1, f0fb233 |
| 9bdd5298, 4087580f, 1112c0c0 | Décision : lecture seule, sélecteur Schéma/Table, rattacher après coup | 2d5f3c9, 4e20100, 140a56e |
| e98c93a1 | Parseurs GraphQL et WSDL | 79666b7 |
| c6725ef9, 872a2cd7, 68127c0e | Espace Contrats : format, liste, fiche, versions | be9d98d, 32bde26 |
| 072448de, 38b57b11 | Contrat « exposé », relation Flux → contrats | 0f7198b, a7e48a6 |
| e3ea0336, 118300dc, 050b96ea | Dépôt des contrats déplacé dans l'espace Contrats, MCP et index | a5e67b0, 3894fe8, c0c6c32 |

**Mise en forme des relations (01/12)**

| Ticket | Sujet | Commit |
|---|---|---|
| 99ea4fc6 | Titre du bloc d'une présentation | 680660e |
| af5d4f3e, d687d59d | Format « Tableau », tri et filtre | f8ae54c, 7853dac |
| 1b8195c5, 1fb8fac3 | Format « Arbre », étiquettes de 2ᵉ et 3ᵉ relation | 9c42cd1, 2e016b1 |
| 92014f4f | Carte de capacités | 7f60865 |
| 91a0bb9c, 9c0553e1 | Couleur des étiquettes selon une propriété, dégradé ordonné | 48e0551, 89729ae, 6de7137 |
| faf9d73f | Format Treemap | af77583, f84f60a |
| 9dcdab3d | Bloc « Vues des relations » | 6db51ca |
| a6024b5f, 1581831e, eebf3bda | Vue « Matrice » : Couverture, Échanges, présence seule | ce339ec, be88e36, 21ecf90 |
| f92a7f94, 9e530c39 | Vue « Sankey », regroupement « Autres (n) » | af0823d, 68c7b1e |
| f0ac44f6, 6ed7b6f2, 3c8cc298 | Vue « Voisinage », simulation d'indisponibilité, sens de propagation | c229a5d, 89ade0d, aa1cf1b |

**Property grid, pour toute l'application (01/12)** — PR
[gaelgael5/ossie-studio#36](https://github.com/gaelgael5/ossie-studio/pull/36) ouverte
vers `dev` à la demande de Gael (non surveillée).

| Epic | Tickets | Commits |
|---|---|---|
| Socle des affichages de propriété | 675c2a5a, 5b64404c, 2795a926, 95fec2d9 | c3693b8, 229ae99, 2d9ac79, f3ffca7 |
| Jauge à traits | 2cdb871a, 3d47f578 | c66065b, 83d5129 |
| Badges colorés par valeur | 1341837e, 6baab99c, 4af73d7e, 586cb202, 29918d9c | 844df2d, 10a0adb, 6173417, 4c5745d, 1b73cfa |
| Liens cliquables | 06e46d8b, 39c5e8f0, 04b3b489 | 31a2283, b74b082, 77d5f8d |
| Unités, culture et dates relatives | 27392178, 8c442f92, e16e6698 | 356f8f3, 01231df, 9622f68 |
| Aide sur une propriété | 77e13556 | c700fa1 |
| Affichage conditionnel | 10b654fa, b808461a | d25e180, 1131f17 |
| Historique des valeurs (Git) | 173425d1, 81d9e8be, be3eddbc | 0383ec4, 668d3ee, c6fc431 |

Dernière fusion de `origin/dev` : 4108005 (dev à a1fa536). Arbre propre, tout poussé.

## Décisions de la session (à valider par Gael, détaillées dans les Réalisations)

**Socle et affichages**
- Réglages d'affichage dans `proprietes.<propriété>.*` du fichier d'extension du schéma
  (`categorie`, `controle`, `affichage`, `unite`, `condition`), édités en mémoire et
  enregistrés avec le type ou le modèle. Refus nommés `property_*` avant toute écriture ;
  seul ce que l'enregistrement change est revérifié.
- L'ancienne section `affichage` des types de carto reste lue ; une propriété passe sous
  `proprietes.<p>.affichage` à l'enregistrement de ses réglages (migration au fil de
  l'eau, sans perte).
- Gabarits de lien et conditions lisent l'objet **vu par la grille** : propriétés à la
  racine (`$.statut`), et pour la carto `$.cle`, `$.nom`, `$.documentation`. Les champs
  calculés, eux, lisent `$.proprietes.x`. Aperçu d'un gabarit avec des valeurs
  d'exemple.
- Culture (fr-FR, fr-BE, fr-CH, fr-CA, en-GB, en-US) à la place de la langue, gardée dans
  la colonne `language` sans migration ; formats fr-CH selon l'ICU du navigateur ; le
  sélecteur de date natif ne suit pas la culture. Dates relatives par `Intl`
  (« avant-hier », « le mois dernier »).

**Aide, conditions, historique**
- Aide = `description` standard du schéma, 300 caractères au plus ; affichée par une
  icône ⓘ (plus au survol du nom).
- Condition : `true` affichée ; `false`, `null` ou absent cachée ; toute autre valeur
  est une erreur (propriété affichée, avec avertissement). Interdite sur une propriété
  obligatoire. Les conditions qui citent une propriété absente (renommée ou retirée)
  sont signalées dans l'Inspecteur, pas réécrites.
- Les propriétés cachées par condition arrivent dans un champ `conditions` (fiche d'un
  objet, liste des valeurs d'un référentiel), pas dans une marque de schéma ; en
  édition, route `POST /api/jslt-conditions` après 300 ms sans frappe ; « Tester sur »
  par `POST /api/jslt-condition`.
- Historique : `GET …/cartographie/objets/{type}/{clé}/historique?propriete=&curseur=`,
  `git log --follow` (changement de clé suivi, `cle` comparée), entrée « non commitée »
  = brouillon de la personne face à la branche. Le filtre `propriete` ne renvoie que ses
  changements. Mesuré : ~0,05 s par page de 50 sur 200 commits.
- Tab passe par l'horloge de l'historique entre deux valeurs de la fiche.

## En attente

- **PR #36** : fusion décidée par Gael.
- Tickets « Vérification d'intention » de chaque epic Property grid et Mise en forme des
  relations : à Gael.
- **c35f924c** (zoom du Treemap) : à confirmer par Gael avant de le traiter.
- Clôtures d'epics, toujours avec Gael (Property grid, Mise en forme des relations, DMN,
  Contrats, et celles listées dans la note du 29/11).
