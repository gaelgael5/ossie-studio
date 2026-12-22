-- Remarques : une remarque orpheline reste visible à qui pouvait voir son objet
-- (décision de Gael, 22/12/2026).
--
-- `remarks.object_kinds` : les types d'objet de la cartographie dont le droit « voir »
-- montrait l'objet visé à la création de la remarque : le sien pour un objet, ceux des
-- objets au bout d'une relation. Ils ne décident que si l'objet ne se trouve plus dans le
-- contenu publié ; sinon les droits se lisent sur l'objet lui-même. NULL : la remarque ne
-- vise pas un objet de la cartographie.
ALTER TABLE remarks ADD COLUMN object_kinds text[];
