-- Liaison du compte (ticket 97a9e0c6) : relier son compte GitHub et choisir le profil
-- agent accordé sont deux gestes distincts. Tant qu'aucun profil n'est choisi, le
-- compagnon converse mais n'a aucun accès MCP (fermé par défaut).
ALTER TABLE companion_links ALTER COLUMN agent_profile_id DROP NOT NULL;
-- Le compte GitHub relié, affiché à la personne (jamais le jeton).
ALTER TABLE companion_links ADD COLUMN provider_login text NOT NULL DEFAULT '';
