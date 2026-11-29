# Property grid 3 — Inspecteur de l'onglet Propriétés d'un type — ticket 053d7451

- Partie droite de l'onglet Propriétés : onglets « Inspecteur » et « YAML » ; le YAML
  est l'éditeur d'avant, inchangé (Monaco, « Copier »). L'onglet choisi est retenu.
- La liste de gauche (jsonjoy-builder) n'est pas modifiée : la propriété choisie se
  déduit d'un clic ou d'un focus dans sa carte ; sa carte porte un trait de sélection.
- Inspecteur : fiche commune en variante « inspector », sections repliables avec compteur
  (Définition, Contraintes selon le type, Affichage, Documentation), recherche, édition
  au clic, trait « modifié », erreur sous le champ.
- Même document en mémoire que la liste et le YAML ; la catégorie va dans le fichier
  d'extension, jamais dans le schéma ; Annuler / Enregistrer inchangés.
- Refus du serveur (objets rendus invalides) : affichés dans l'Inspecteur de la
  propriété concernée.
- Tests : `cartographie/CartoTypePage.test.tsx` (critères 2 à 7),
  `referentiels/SchemaEditor.test.tsx` (onglets, sélection sur la vraie liste),
  `cartographie/propertySettings.test.ts` (lecture et réécriture des réglages).
