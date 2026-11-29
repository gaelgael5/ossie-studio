# Property grid 1 — fiche d'un objet en lecture d'abord (JSON Forms) — ticket 83c2cf15

- Socle JSON Forms maison (`frontend/src/propertyGrid/`) : contrôles déduits du schéma,
  UI schema généré depuis les catégories du type, rendus dans le thème, variantes
  « édition en place » et « inspecteur ». Voir `docs/property-grid.md`.
- Fiche d'un objet (`/cartographie/objets/<type>/<clé>`) : propriétés rangées par
  catégorie, édition en place, compteur « n modifications · n erreurs », pastille de la
  couleur de l'objet dans l'en-tête. Identité, documentation, relations, repli des
  facultatives vides, garde de sortie, Ctrl+S et Annuler / Enregistrer inchangés.
- Onglet « Résumé » d'un type : le panneau de droite est la fiche de l'objet (éditable
  sur place, enregistrement propre), le YAML à un clic ; changer d'objet ou d'onglet
  avec une fiche modifiée pose la question habituelle.
- La fenêtre « Nouvelle relation » reprend la même présentation (composant partagé).
- Tests : `propertyGrid/PropertySheet.test.tsx`, critères 1 à 9 dans
  `cartographie/CartoObjects.test.tsx`, Résumé dans `CartoTypePage.test.tsx`.
