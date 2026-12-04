-- MCP supplémentaires des compagnons (epic « Compagnons — lot 2 », ticket e1c4c9ae).
-- Gael : « L'admin valide. L'utilisateur pose son lien mais si l'admin ne valide pas ça
-- ne passe pas. » / « Pour tout le monde. Il valide surtout l'URL et le catalogue. »
--
-- Une ligne est soit une **proposition** d'une personne (`pending`, puis `refused` avec
-- son motif), soit une **entrée du catalogue** (`validated`), visible de tous. Seule une
-- entrée validée peut être branchée sur une session.
--
-- MCP distants seulement : une URL HTTPS, rien d'autre. Il n'y a volontairement ni type
-- de transport, ni commande, ni argument : un MCP local lancé comme processus n'a pas de
-- représentation en base.
--
-- Un réglage de l'application, pas du travail d'un espace : en base, pas dans Git.
CREATE TABLE companion_mcp_servers (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Nom du serveur dans la session du compagnon : tiré au hasard par le serveur, jamais
    -- du libellé libre. Sa forme l'empêche de valoir « ossie » (le MCP d'Ossie-studio).
    session_name   text NOT NULL UNIQUE,
    label          text NOT NULL,
    url            text NOT NULL,
    -- L'URL ramenée à une forme comparable (hôte en minuscules, port par défaut et barre
    -- finale retirés) : c'est elle qui dit si deux saisies désignent le même serveur.
    url_key        text NOT NULL,
    status         text NOT NULL DEFAULT 'pending',
    refusal_reason text NOT NULL DEFAULT '',
    proposed_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    proposed_at    timestamptz NOT NULL DEFAULT now(),
    decided_by     uuid REFERENCES users (id) ON DELETE SET NULL,
    decided_at     timestamptz,
    -- Serveur ouvert : il ne demande aucun accès personnel. Décidé par l'administrateur ;
    -- par défaut, chacun doit brancher son accès.
    open_access    boolean NOT NULL DEFAULT false,
    -- Accès OAuth : l'application enregistrée chez l'éditeur, quand il en faut une
    -- (identifiant saisi par l'administrateur ; son secret est un secret sans
    -- propriétaire, comme pour les autres objets de l'application).
    oauth_client_id   text NOT NULL DEFAULT '',
    oauth_secret_slug text REFERENCES secrets (slug) ON DELETE RESTRICT,
    -- Sinon, l'enregistrement automatique obtenu du serveur d'autorisation (chiffré :
    -- il peut contenir un secret de client). Écrit par le serveur seulement.
    oauth_registration bytea,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_companion_mcp_label CHECK (btrim(label) <> ''),
    CONSTRAINT ck_companion_mcp_https CHECK (url ~ '^https://[^/]'),
    CONSTRAINT ck_companion_mcp_status CHECK (status IN ('pending', 'validated', 'refused')),
    CONSTRAINT ck_companion_mcp_session_name CHECK (session_name ~ '^x[0-9a-f]{8}$')
);
-- Une seule entrée du catalogue par serveur : c'est la base qui tranche.
CREATE UNIQUE INDEX uq_companion_mcp_validated_url
    ON companion_mcp_servers (url_key) WHERE status = 'validated';
-- Une personne ne propose pas deux fois le même serveur tant que sa demande attend.
CREATE UNIQUE INDEX uq_companion_mcp_pending_url
    ON companion_mcp_servers (url_key, proposed_by) WHERE status = 'pending';
CREATE INDEX ix_companion_mcp_proposer ON companion_mcp_servers (proposed_by);

-- Outils qu'un compagnon peut appeler sur un MCP du catalogue : ceux que
-- l'administrateur a cochés après avoir lu la liste du serveur. Aucune ligne : aucun
-- outil, et le MCP n'est pas branché. `read_only` : l'administrateur a marqué l'outil
-- « lecture seule », il part sans confirmation ; sinon chaque appel est confirmé.
CREATE TABLE companion_mcp_allowed_tools (
    server_id uuid NOT NULL REFERENCES companion_mcp_servers (id) ON DELETE CASCADE,
    name      text NOT NULL,
    read_only boolean NOT NULL DEFAULT false,
    PRIMARY KEY (server_id, name),
    CONSTRAINT ck_companion_mcp_tool_name CHECK (name ~ '^[A-Za-z0-9_-]{1,128}$')
);

-- Ce que chaque personne a fait d'un MCP du catalogue : activé ou non, et l'accès
-- qu'elle y a branché. L'accès est un secret qu'elle peut utiliser (le sien, ou un
-- secret partagé par l'administrateur), vérifié à chaque ouverture de session.
--
-- Le secret supprimé vide l'accès (SET NULL) sans bloquer la suppression ni défaire
-- l'activation : la page signale alors « accès absent » et la session suivante ignore
-- ce MCP. Le MCP retiré du catalogue emporte les activations de tous (CASCADE).
CREATE TABLE companion_mcp_activations (
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    server_id    uuid NOT NULL REFERENCES companion_mcp_servers (id) ON DELETE CASCADE,
    enabled      boolean NOT NULL DEFAULT false,
    secret_slug  text REFERENCES secrets (slug) ON DELETE SET NULL,
    -- Résultat de la dernière vérification de l'accès (à l'ouverture d'une session, ou
    -- sur demande) : '' (jamais vérifié), 'ok', 'refused', 'expired', 'unreachable',
    -- 'invalid'.
    check_status text NOT NULL DEFAULT '',
    checked_at   timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, server_id),
    CONSTRAINT ck_companion_mcp_check_status
        CHECK (check_status IN ('', 'ok', 'refused', 'expired', 'unreachable', 'invalid'))
);
CREATE INDEX ix_companion_mcp_activations_server ON companion_mcp_activations (server_id);
CREATE INDEX ix_companion_mcp_activations_secret ON companion_mcp_activations (secret_slug);

-- Parcours OAuth en cours (connexion d'une personne à un MCP du catalogue). L'état
-- envoyé au serveur d'autorisation n'est jamais stocké : seulement son empreinte. Une
-- ligne est liée à une personne, sert une fois (supprimée à la lecture) et expire vite.
CREATE TABLE companion_mcp_oauth_flows (
    state_hash    text PRIMARY KEY,
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    server_id     uuid NOT NULL REFERENCES companion_mcp_servers (id) ON DELETE CASCADE,
    -- Ce qu'il faut pour échanger le code (vérificateur PKCE, client, émetteur, points
    -- d'accès, ressource), chiffré.
    flow          bytea NOT NULL,
    expires_at    timestamptz NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_companion_mcp_oauth_flows_expiry ON companion_mcp_oauth_flows (expires_at);
