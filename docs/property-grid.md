# Property grid — fiches tirées d'un schéma (epic « Property grid »)

Gael : « des composants permettant d'afficher des objets en mode propertygrid, un peu
sexy » ; « les objets sont conditionnés à un schéma JSON qui définit les types » ;
« le mode lecture d'abord est bien ». Décision du 29 novembre 2026 : **JSON Forms**
(`@jsonforms/core`, `@jsonforms/react`), sans aucun jeu de rendus prêt à l'emploi.
Écartés : Leva (pas de JSON Schema, pas de validation), RJSF, Uniforms, Formily,
SurveyJS, Form.io.

## Le socle (`frontend/src/propertyGrid/`)

- `controls.ts` — **le contrôle se déduit du schéma**, jamais d'un réglage d'écran :
  énumération de 4 valeurs ou moins → sélecteur segmenté, au-delà → liste ; entier
  borné couvrant 10 valeurs ou moins → échelle, sinon champ numérique ; booléen →
  interrupteur ; tableau de valeurs simples → pastilles ; tableau d'objets → liste
  repliée ; `format: date` → date ; format couleur (`color`, `hex-color`) → pastille +
  code ; texte long (`format: textarea`/`markdown`, `x-multiline`, `maxLength` > 200)
  → zone de texte ; sinon champ texte. Les inspecteurs affichent ce contrôle en lecture.
- `uischema.ts` — la mise en page (UI schema de JSON Forms) est **générée** : les
  attributs propres au type ArchiMate (`x-archimate`) ouvrent la fiche dans leur section
  « Attributs ArchiMate » ; puis une section par catégorie du type (fichier d'extension),
  « Sans catégorie » en dernier ; un type sans catégorie n'a pas de section. Jamais
  écrite sur disque. Les catégories arrivent avec la fiche d'un objet (`categories` du
  détail d'un objet, côté serveur).
- `PropertySheet.tsx` — les rendus maison et la fiche :
  - **lecture d'abord** : nom de la propriété (chasse fixe atténuée, colonne fixe),
    valeur en texte normal, tiret atténué si vide ; aucune bordure au repos ;
  - **édition en place** : un clic (ou Entrée) ouvre le champ sur cette ligne seulement ;
    Échap le referme sans modifier ; un choix discret (segment, liste, interrupteur,
    échelle) referme la ligne aussitôt ;
  - trait de la couleur primaire à gauche d'une valeur modifiée (`saved`) ; erreur sous
    le champ (validation du schéma par JSON Forms, messages traduits `pgError_*`, plus
    les problèmes du serveur passés en `problems`) ;
  - lignes verrouillées (`locked`) et repères (`marks`) : clé d'une valeur, propriété
    liée à un référentiel, propriété mappée ;
  - objets imbriqués et tableaux d'objets repliés avec leur nombre, dépliés en retrait ;
  - deux variantes : `inline` (28 px) et `inspector` (grille à deux colonnes, 24 px).
- Validation : le schéma est passé tel quel, sauf `additionalProperties` (retiré pour la
  fiche : une propriété montrée ailleurs ne doit pas compter en erreur ; le serveur garde
  la règle). Les formats propres à Ossie (`color`…) sont acceptés.
- Styles : classes `pg-*` de `styles.css`, uniquement des jetons du thème ; la couleur
  primaire ne sert qu'au focus, à la sélection et au trait « modifiée ».

## Où il sert

- Fiche d'un objet de cartographie et onglet « Résumé » d'un type (ticket 83c2cf15).

## Historique

Une autre version du ticket 83c2cf15, maison et sans JSON Forms, a été livrée en
parallèle sur `dev`. Gael a gardé la version JSON Forms (conforme à sa décision) ; en
ont été repris : les catégories renvoyées avec le détail d'un objet et la section
« Attributs ArchiMate », ainsi que ses tests de l'onglet Résumé (adaptés).
