-- Connexions personnelles déclarées dans un espace (epic deaa6d1c, ticket 88bc0595).
-- Décisions de Gael (24/12/2026) : une connexion personnelle a un propriétaire ET l'espace
-- où il l'a déclarée ; seuls lui et les administrateurs globaux la voient et la gèrent.
--
-- Trois sortes de connexions, forges (`connections`) comme bases et orgs Salesforce
-- (`db_connections`) :
--   - d'espace : `space_id` posé, sans propriétaire (migration 0141, inchangée) ;
--   - personnelle : un propriétaire, et son espace ; sans espace, elle attend que son
--     propriétaire en choisisse un (connexions d'avant ce ticket, gardées telles quelles) ;
--   - de l'application : ni l'un ni l'autre.
--
-- Aucune donnée n'est réécrite : la migration ne peut pas échouer sur l'existant.

-- 1. Une connexion personnelle peut porter un espace.
ALTER TABLE connections DROP CONSTRAINT ck_connection_space_ownerless;
ALTER TABLE db_connections DROP CONSTRAINT ck_db_connection_space_ownerless;

-- 2. Le jeton de flux reste le second secret d'une connexion d'espace seulement.
ALTER TABLE connections DROP CONSTRAINT ck_connection_feed_space;
ALTER TABLE connections ADD CONSTRAINT ck_connection_feed_space
    CHECK (feed_secret_slug IS NULL OR (space_id IS NOT NULL AND owner_id IS NULL));

-- 3. La connexion du dépôt d'un espace reste une connexion de cet espace, jamais celle
--    d'une personne (migration 0143) : la clé étrangère vise désormais l'espace des seules
--    connexions sans propriétaire. Une connexion personnelle n'y a pas d'espace.
ALTER TABLE connections ADD COLUMN repo_space_id uuid
    GENERATED ALWAYS AS (CASE WHEN owner_id IS NULL THEN space_id END) STORED;
ALTER TABLE connections ADD CONSTRAINT uq_connection_id_repo_space UNIQUE (id, repo_space_id);
ALTER TABLE git_spaces DROP CONSTRAINT fk_space_repo_connection;
ALTER TABLE git_spaces ADD CONSTRAINT fk_space_repo_connection
    FOREIGN KEY (connection_id, id) REFERENCES connections (id, repo_space_id)
    DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE connections DROP CONSTRAINT uq_connection_id_space;

-- 4. Le slug reste unique dans un espace, toutes connexions confondues, d'espace et
--    personnelles (index `uq_space_connection_slug` et `uq_space_db_connection_slug` de
--    0141, inchangés), et unique entre celles qui n'ont pas d'espace.
--
-- 5. Un doublon se juge par propriétaire ET par espace : une personne déclare la même
--    connexion dans deux espaces, une par espace (Gael : « on en crée une par espace »).
DROP INDEX uq_connection_forge_url_identity;
CREATE UNIQUE INDEX uq_connection_forge_url_identity ON connections
    (COALESCE(owner_id, '00000000-0000-0000-0000-000000000000'::uuid),
     COALESCE(space_id, '00000000-0000-0000-0000-000000000000'::uuid),
     forge, url, identity);
DROP INDEX uq_db_connection;
CREATE UNIQUE INDEX uq_db_connection ON db_connections
    (COALESCE(owner_id, '00000000-0000-0000-0000-000000000000'::uuid),
     COALESCE(space_id, '00000000-0000-0000-0000-000000000000'::uuid),
     engine, target, identity);
