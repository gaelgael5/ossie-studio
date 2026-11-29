# Property grid 2 — panneau de valeur des Référentiels en édition en place — ticket 68a5bd56

- Le panneau de valeur de l'onglet Valeurs reprend la fiche de l'epic (socle
  `propertyGrid`) : lecture d'abord, contrôles déduits du modèle, trait sur une valeur
  modifiée, erreur sous le champ, compteur « n modifications · n erreurs ».
- Écarts propres aux Référentiels : pas de sections ; clé (`x-key`) marquée d'un
  astérisque et figée une fois la valeur créée ; objet imbriqué ou tableau d'objets replié
  avec son nombre d'éléments, déplié en retrait (plus de fil d'Ariane ni de sous-tableau).
- Inchangés : saisie, vérification par le serveur, clé unique, Appliquer / Supprimer,
  enregistrement (fichier écrit comme avant).
- Socle : chaque saisie remonte aussitôt ; messages alignés sur ceux du serveur.
- Tests : critères 1 à 7 dans `referentiels/ValuesTab.test.tsx` ; tests existants adaptés
  à l'interaction « lecture d'abord ».
