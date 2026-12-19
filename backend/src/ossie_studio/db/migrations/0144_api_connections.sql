-- Connexions d'API d'espace (epic 20eafba0, ticket 06e4a2f2). Décision de Gael (17/12/2026) :
-- un import par API cite une connexion (adresse de base et secret) au lieu d'un secret et
-- d'une adresse. Comme les autres connexions d'espace (migration 0141), elle appartient à
-- un espace, pas à une personne, et part avec lui ; seuls ses administrateurs la gèrent.
--
-- L'adresse appelée par un import est toujours l'adresse de base suivie du chemin écrit
-- dans la déclaration ; le secret ne part qu'à l'adresse de base et, pour un client
-- OAuth2, à l'adresse du jeton réglée ici (`auth.token_url`).
CREATE TABLE api_connections (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id        uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    label           text NOT NULL,
    slug            text NOT NULL,
    base_url        text NOT NULL,
    -- none : API sans authentification ; bearer, basic, apikey, oauth2 : la façon dont le
    -- secret est envoyé (`imports/rest.py`, SECRET_AUTH).
    auth_mode       text NOT NULL
        CHECK (auth_mode IN ('none', 'bearer', 'basic', 'apikey', 'oauth2')),
    -- Réglages non secrets de l'authentification (`imports/api_auth.py`) : nom et
    -- emplacement d'une clé d'API ; adresse du jeton, portée, audience et envoi de
    -- l'identifiant d'un client OAuth2. Jamais une valeur secrète.
    auth            jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- Le secret propre à la connexion (`secrets.space_id`), créé et supprimé avec elle.
    secret_slug     text REFERENCES secrets (slug) ON DELETE RESTRICT,
    last_status     text NOT NULL DEFAULT 'never_tested',
    last_error_code text,
    last_checked_at timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_api_connection_secret CHECK ((auth_mode = 'none') = (secret_slug IS NULL))
);

-- Le slug est unique dans l'espace : deux espaces peuvent chacun avoir leur « catalogue ».
CREATE UNIQUE INDEX uq_api_connection_slug ON api_connections (space_id, slug);
CREATE INDEX ix_api_connections_secret ON api_connections (secret_slug)
    WHERE secret_slug IS NOT NULL;
