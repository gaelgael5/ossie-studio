-- L'espace a-t-il déjà été publié ? L'accueil montre les étapes de départ jusqu'à la première
-- publication fusionnée dans l'espace, quelle que soit la personne qui l'a faite (décision de
-- Gael, 30/12/2026).
--
-- La date est tenue par l'espace, pas déduite de `publications` à chaque lecture : ces lignes
-- partent avec le compte de leur auteur (`ON DELETE CASCADE`). Supprimer le compte de la
-- première personne qui a publié aurait fait revenir les étapes dans un espace en service.
ALTER TABLE git_spaces
    ADD COLUMN first_published_at timestamptz;

UPDATE git_spaces s
SET first_published_at = p.first
FROM (
    SELECT space_id, min(updated_at) AS first
    FROM publications
    WHERE status = 'merged'
    GROUP BY space_id
) p
WHERE p.space_id = s.id;
