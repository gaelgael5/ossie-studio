-- Une conversation par espace avec chaque compagnon (ticket b8198b6f, Gael 27/12/2026) :
-- chaque message appartient à l'espace depuis lequel il a été envoyé. NULL : aucun espace
-- choisi, pour une personne qui n'en voit aucun — une conversation à part entière.
-- ON DELETE CASCADE : la conversation part avec son espace, et ne bloque jamais sa
-- suppression ; le journal des échanges, sans clé étrangère, garde les siens.
--
-- La conversation d'avant est rattachée au dernier espace depuis lequel la personne a
-- écrit (`companion_pages`). Cet espace n'existe plus, ou n'est pas connu : elle est
-- effacée (décision de Gael), le journal en garde la trace pendant sa durée réglée.
--
-- Rattachement et effacement seulement quand la colonne vient d'être ajoutée : rejouée,
-- la migration ne touche pas aux conversations sans espace écrites depuis.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'companion_messages' AND column_name = 'space_id'
    ) THEN
        RETURN;
    END IF;

    ALTER TABLE companion_messages
        ADD COLUMN space_id uuid REFERENCES git_spaces (id) ON DELETE CASCADE;

    UPDATE companion_messages m SET space_id = p.space_id
    FROM companion_pages p
    WHERE p.user_id = m.user_id AND p.space_id IS NOT NULL;

    DELETE FROM companion_messages WHERE space_id IS NULL;
END
$$;

-- Lecture d'une conversation, dans l'ordre d'écriture ; l'ancien index n'avait pas l'espace.
DROP INDEX IF EXISTS ix_companion_messages_conversation;
CREATE INDEX ix_companion_messages_conversation
    ON companion_messages (user_id, companion_id, space_id, id);
-- Suppression d'un espace : ses messages se retrouvent sans parcourir toute la table.
CREATE INDEX IF NOT EXISTS ix_companion_messages_space ON companion_messages (space_id);
