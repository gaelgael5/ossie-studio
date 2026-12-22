-- Remarques : résoudre, rouvrir, purger (epic « Remarques », ticket 3).
--
-- La résolution s'inscrit dans la conversation comme un message système : `kind` dit ce
-- qu'est un message.
-- - `message` : un message écrit (le texte de la remarque, une réponse) ; texte non vide.
-- - `resolved` / `reopened` : la remarque a été résolue / rouverte par `author_id`, à
--   `created_at`. Pas de texte : l'écran le rédige dans la langue de la personne.
--
-- `remarks.resolved_at` / `resolved_by` (migration 0150) portent l'état : NULL, la
-- remarque est ouverte. Une remarque rouverte puis re-résolue prend la nouvelle date ; la
-- purge supprime celles résolues depuis plus longtemps que le délai réglé
-- (`remarks_resolved_days`), conversation comprise (cascade).
ALTER TABLE remark_messages
    ADD COLUMN kind text NOT NULL DEFAULT 'message'
        CHECK (kind IN ('message', 'resolved', 'reopened'));

ALTER TABLE remark_messages DROP CONSTRAINT remark_messages_body_check;
ALTER TABLE remark_messages
    ADD CONSTRAINT remark_messages_body_check CHECK (kind <> 'message' OR btrim(body) <> '');

-- La purge lit les remarques résolues par date de résolution.
CREATE INDEX remarks_resolved_idx ON remarks (resolved_at) WHERE resolved_at IS NOT NULL;
