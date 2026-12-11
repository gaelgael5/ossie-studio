-- Décision de Gael du 11/12/2026 (ticket 90180136) : une seule ligne par branche git et par
-- espace. Deux créations croisées de la même branche fille pouvaient choisir deux
-- identifiants internes différents (`feat-x`, `feat-x-2`) et laisser deux lignes de même
-- `git_ref` ; l'index unique fait de la seconde un rejeu (`api/branches._record_branch`).

-- 1. Les doublons déjà en base sont fusionnés sur la ligne la plus ancienne. Une base reste
--    toujours la ligne gardée (la supprimer laisserait l'espace sans base).
CREATE TEMP TABLE branch_duplicates ON COMMIT DROP AS
SELECT b.id AS dup, k.id AS keeper
FROM space_branches b
JOIN LATERAL (
    SELECT o.id
    FROM space_branches o
    WHERE o.space_id = b.space_id AND o.git_ref = b.git_ref
    ORDER BY (o.kind = 'base') DESC, o.created_at, o.id
    LIMIT 1
) k ON k.id <> b.id;

-- 2. Ce qui pointe vers un doublon (brouillons, branche regardée, index, publications...)
--    est rattaché à la ligne gardée, ligne par ligne. Une ligne qui ferait double emploi
--    avec une ligne déjà rattachée à la ligne gardée (même brouillon de la même personne)
--    reste sur le doublon et part avec lui : celle de la ligne gardée l'emporte. Les clés
--    étrangères sont lues dans le catalogue : une table ajoutée plus tard est couverte.
DO $$
DECLARE
    fk record;
    pair record;
    row_id tid;
BEGIN
    FOR fk IN
        SELECT c.conrelid::regclass AS tbl, a.attname AS col
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f'
          AND c.confrelid = 'space_branches'::regclass
          AND array_length(c.conkey, 1) = 1
    LOOP
        FOR pair IN SELECT dup, keeper FROM branch_duplicates LOOP
            FOR row_id IN
                EXECUTE format('SELECT ctid FROM %s WHERE %I = $1', fk.tbl, fk.col) USING pair.dup
            LOOP
                BEGIN
                    EXECUTE format('UPDATE %s SET %I = $1 WHERE ctid = $2', fk.tbl, fk.col)
                        USING pair.keeper, row_id;
                EXCEPTION WHEN unique_violation THEN
                    NULL;
                END;
            END LOOP;
        END LOOP;
    END LOOP;
END $$;

DELETE FROM space_branches WHERE id IN (SELECT dup FROM branch_duplicates);

-- 3. L'unicité garantie en base.
CREATE UNIQUE INDEX uq_branch_space_git_ref ON space_branches (space_id, git_ref);
