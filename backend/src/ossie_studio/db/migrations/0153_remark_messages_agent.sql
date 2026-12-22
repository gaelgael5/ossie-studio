-- Remarques, ticket 6 (primitives MCP) : un agent répond pour le compte d'une personne.
-- `by_agent` (0150) dit qu'un agent a écrit le message ; `agent_label` dit lequel, figé à
-- l'écriture comme `author_label` (le compagnon par son nom au catalogue, un client OAuth
-- par le nom qu'il s'est donné). Posé si et seulement si `by_agent` est vrai.
ALTER TABLE remark_messages ADD COLUMN agent_label text;

ALTER TABLE remark_messages ADD CONSTRAINT remark_messages_agent_label_check
    CHECK (by_agent = (agent_label IS NOT NULL AND btrim(agent_label) <> ''));
