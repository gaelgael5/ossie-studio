-- Connexions d'espace (epic 20eafba0, ticket bafcd5de). Décisions de Gael (17 et
-- 18/12/2026) : une connexion d'espace appartient à un espace, pas à une personne ; seuls
-- l'administrateur global et un administrateur de l'espace la gèrent ; ceux qui déclarent
-- des sources dans l'espace la voient et la testent ; elle ne sert que dans son espace.
--
-- `space_id` posé : connexion d'espace. Elle n'a ni propriétaire ni partage, et part
-- avec son espace.
ALTER TABLE connections
    ADD COLUMN space_id uuid REFERENCES git_spaces (id) ON DELETE CASCADE;
ALTER TABLE db_connections
    ADD COLUMN space_id uuid REFERENCES git_spaces (id) ON DELETE CASCADE;
ALTER TABLE connections ADD CONSTRAINT ck_connection_space_ownerless
    CHECK (space_id IS NULL OR (owner_id IS NULL AND NOT shared));
ALTER TABLE db_connections ADD CONSTRAINT ck_db_connection_space_ownerless
    CHECK (space_id IS NULL OR (owner_id IS NULL AND NOT shared));

-- Le secret d'une connexion d'espace lui est propre : créé et supprimé avec elle par le
-- serveur, jamais choisi par un autre objet, absent du coffre. `space_id` le marque, et
-- l'espace supprimé l'emporte.
ALTER TABLE secrets
    ADD COLUMN space_id uuid REFERENCES git_spaces (id) ON DELETE CASCADE;
ALTER TABLE secrets ADD CONSTRAINT ck_secret_space_ownerless
    CHECK (space_id IS NULL OR (owner_id IS NULL AND shared IS FALSE));
CREATE INDEX ix_secrets_space ON secrets (space_id) WHERE space_id IS NOT NULL;

-- Le slug d'une connexion d'espace est unique dans son espace : deux espaces peuvent
-- chacun avoir leur « github », et un refus de slug pris ne révèle rien d'un autre espace.
-- Les autres connexions gardent un slug unique entre elles, sous le même nom d'index.
DROP INDEX uq_connection_slug;
CREATE UNIQUE INDEX uq_connection_slug ON connections (slug) WHERE space_id IS NULL;
CREATE UNIQUE INDEX uq_space_connection_slug ON connections (space_id, slug)
    WHERE space_id IS NOT NULL;
DROP INDEX uq_db_connection_slug;
CREATE UNIQUE INDEX uq_db_connection_slug ON db_connections (slug) WHERE space_id IS NULL;
CREATE UNIQUE INDEX uq_space_db_connection_slug ON db_connections (space_id, slug)
    WHERE space_id IS NOT NULL;

-- Un doublon se juge par propriétaire, par espace, ou parmi les connexions de
-- l'application : deux espaces peuvent se connecter au même compte, chacun par sa
-- connexion (Gael : « pour deux espaces, on crée deux connexions »).
DROP INDEX uq_connection_forge_url_identity;
CREATE UNIQUE INDEX uq_connection_forge_url_identity ON connections
    (COALESCE(owner_id, space_id, '00000000-0000-0000-0000-000000000000'::uuid),
     forge, url, identity);
DROP INDEX uq_db_connection;
CREATE UNIQUE INDEX uq_db_connection ON db_connections
    (COALESCE(owner_id, space_id, '00000000-0000-0000-0000-000000000000'::uuid),
     engine, target, identity);
