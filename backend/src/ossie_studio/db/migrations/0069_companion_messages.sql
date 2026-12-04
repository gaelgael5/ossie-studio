-- Conversation d'une personne avec un compagnon (volet, ticket 39c6c26c) : une seule par
-- personne et par compagnon, stockée ici pour survivre au rechargement, à la
-- déconnexion et au redémarrage du serveur. « Nouvelle conversation » la vide.
CREATE TABLE companion_messages (
    id           bigserial PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    companion_id text NOT NULL,
    role         text NOT NULL CHECK (role IN ('user', 'assistant')),
    content      text NOT NULL,
    -- Réponse : les appels d'outils du compagnon, en forme compacte
    -- ([{"tool": "...", "success": true}]), et le code d'erreur si le tour a échoué.
    tools        jsonb NOT NULL DEFAULT '[]',
    error        text,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ix_companion_messages_conversation
    ON companion_messages (user_id, companion_id, id);
