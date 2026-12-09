-- Décision de Gael (ticket e59f8a26) : l'index de travail des collectes passe à une clé
-- (espace, source), comme le raw qu'il décrit (migration 0072). Par branche, la collecte
-- l'écrivait pour la branche qui lançait, l'Explorateur le lisait pour la branche regardée,
-- et « dernière collecte » et badges d'erreur contredisaient les objets montrés.

-- 1. Une seule branche gardée par (espace, source) : celle d'où la dernière collecte de
--    l'espace a été lancée (`raw_collections.branch_slug`) si elle a des lignes, sinon la
--    plus récemment collectée. Les lignes d'une source sans raw en base (jamais collectée
--    depuis la bascule, ou retirée) partent : il n'y a plus de raw qu'elles décriraient.
WITH per_branch AS (
    SELECT s.space_id, s.source_slug, s.branch_slug,
           max(s.scanned_at) AS last_scan,
           bool_or(s.branch_slug = r.branch_slug) AS of_collection
    FROM scan_files s
    JOIN raw_collections r ON r.space_id = s.space_id AND r.source_slug = s.source_slug
    GROUP BY s.space_id, s.source_slug, s.branch_slug
), kept AS (
    SELECT DISTINCT ON (space_id, source_slug) space_id, source_slug, branch_slug
    FROM per_branch
    ORDER BY space_id, source_slug, of_collection DESC, last_scan DESC, branch_slug
)
DELETE FROM scan_files s
WHERE NOT EXISTS (
    SELECT 1 FROM kept k
    WHERE k.space_id = s.space_id
      AND k.source_slug = s.source_slug
      AND k.branch_slug = s.branch_slug
);

-- 2. Doublons de chemin dans la branche gardée (deux remises à plat concurrentes, avant
--    que l'écriture ne passe dans la transaction du raw) : un seul exemplaire reste.
DELETE FROM scan_files a
USING scan_files b
WHERE a.space_id = b.space_id
  AND a.source_slug = b.source_slug
  AND a.path = b.path
  AND (a.scanned_at, a.id) < (b.scanned_at, b.id);

-- 3. La clé par espace : la colonne de branche disparaît, l'unicité est garantie en base.
DROP INDEX IF EXISTS idx_scan_files_lookup;
ALTER TABLE scan_files DROP COLUMN branch_slug;
CREATE UNIQUE INDEX scan_files_source_path ON scan_files (space_id, source_slug, path);

-- 4. Connexion et paramètres du manifeste collecté, inscrits avec la collecte : une autre
--    branche ne peut pas déclarer la même source avec d'autres réglages (même décision).
--    NULL pour une collecte d'avant cette migration : rien à comparer, la déclaration
--    passe jusqu'à la collecte suivante, qui les inscrit.
ALTER TABLE raw_collections
    ADD COLUMN source_connection text NOT NULL DEFAULT '',
    ADD COLUMN source_parameters jsonb;
