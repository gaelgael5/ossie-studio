-- Compagnons (epic « Compagnons », enabler d990a3d2) : un agent IA (GitHub Copilot
-- d'abord) avec lequel une personne converse dans Ossie-studio, et qui n'agit sur
-- l'application que par la surface MCP, pour elle.
--
-- Le catalogue des compagnons est dans le code (`companions/catalog.py`) : les
-- identifiants ci-dessous y renvoient, sans contrainte de clé étrangère.

-- Compagnons acceptés sur l'application par un administrateur (écran : ticket
-- b4ebfb45). Absent de cette table → le compagnon ne démarre pour personne.
CREATE TABLE companion_acceptances (
    companion_id text PRIMARY KEY,
    accepted_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    accepted_at  timestamptz NOT NULL DEFAULT now()
);

-- Liaison d'une personne à un compagnon (écran : ticket 97a9e0c6) : son propre
-- jeton chez le fournisseur (chacun vient avec sa licence, jamais de compte
-- partagé), chiffré par la clé maîtresse, et le profil agent qu'elle lui accorde.
CREATE TABLE companion_links (
    user_id          uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    companion_id     text NOT NULL,
    -- Un profil agent supprimé est marqué (deleted_at), jamais effacé : la
    -- liaison reste lisible et ne donne plus rien.
    agent_profile_id uuid NOT NULL REFERENCES agent_profiles (id) ON DELETE RESTRICT,
    token_encrypted  bytea,
    -- NULL : jeton sans échéance (application OAuth GitHub classique).
    token_expires_at timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, companion_id)
);

-- Jetons d'accès à la surface MCP émis pour une session de compagnon. Opaques,
-- seule leur empreinte SHA-256 est gardée. Le profil agent n'y est pas recopié :
-- il est relu dans `companion_links` à chaque appel.
CREATE TABLE companion_mcp_tokens (
    token_hash   text PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    companion_id text NOT NULL,
    resource     text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    revoked_at   timestamptz
);
