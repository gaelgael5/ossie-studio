-- Le journal du compagnon survit à la suppression d'un compte (ticket 5f912462). Décision
-- de Gael (19/12/2026) : « Garder le journal », comme le journal d'audit (migration 0039).
-- Jusqu'ici, la clé étrangère `ON DELETE CASCADE` effaçait les échanges de la personne
-- avec son compte.
--
-- - `user_id` perd sa clé étrangère : la ligne reste après le départ de la personne.
-- - `user_label` est l'adresse de la personne, figée à l'écriture de la ligne. Elle est
--   affichée quand le compte n'existe plus.
-- - La durée de conservation (`companion_journal_days`) s'applique toujours : les lignes
--   d'une personne partie sont purgées comme les autres.
ALTER TABLE companion_journal ADD COLUMN user_label text NOT NULL DEFAULT '';

UPDATE companion_journal j SET user_label = u.email FROM users u WHERE u.id = j.user_id;

ALTER TABLE companion_journal DROP CONSTRAINT companion_journal_user_id_fkey;
