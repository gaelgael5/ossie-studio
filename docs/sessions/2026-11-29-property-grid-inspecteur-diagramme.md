# Property grid 4 — Inspecteur du diagramme d'un modèle — ticket 5468fbed

Décisions de Gael (29 novembre 2026), aux trois questions posées avant de coder :
1. Sélection multiple : urban-archimate 0.1.3 ne signale que le premier élément
   sélectionné ; tout le reste est fait, un ticket demande au composant de signaler toute
   la sélection (backlog urban-archimate).
2. « Propriétés mappées » = propriétés liées à un référentiel : en lecture, repère
   « référentiel », comme dans la fiche d'un objet.
3. « Enregistrer » du modèle envoie aussi les objets modifiés, dans la même requête, avec
   les contrôles de la fiche de l'objet.

Réalisé :
- Diagramme et inspecteur côte à côte (barre de séparation) ; panneau du composant masqué.
- Inspecteur : Identité, catégories, « Sans catégorie » ; relation : source et cible en
  lecture ; « Ouvrir la fiche » ; rien de sélectionné : le modèle et ses comptes ; une
  relation tracée non enregistrée : un message.
- Serveur : `objets` dans `PUT …/modeles/{slug}`, `save_changed_objects`, refus
  `model_object_refused`.
- Tests : `cartographie/CartoModelInspector.test.tsx` (critères 1 à 7),
  `backend/tests/test_cartographie_models.py` (objet modifié enregistré, refusé).

Limite connue : le libellé d'un objet renommé dans l'inspecteur ne change sur le dessin
qu'après l'enregistrement (le composant n'offre pas de mise à jour d'un objet chargé).
