-- Fichiers joints à un message au compagnon (demande de Gael du 07/12/2026) : seuls leur
-- nom et leur taille sont gardés ([{"name": "...", "size": 1234}]) pour les montrer dans
-- la conversation relue ; le contenu part au compagnon avec le message, jamais en base.
ALTER TABLE companion_messages ADD COLUMN attachments jsonb NOT NULL DEFAULT '[]';
