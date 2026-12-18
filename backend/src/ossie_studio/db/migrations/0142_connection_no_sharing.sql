-- Une connexion personnelle ne se partage plus (epic 20eafba0, ticket d6c0e8f2). Décisions
-- de Gael (17 et 18/12/2026) : un utilisateur garde ses connexions pour lui seul ; ce qui
-- sert à plusieurs personnes est une connexion d'espace, créée par un administrateur et
-- limitée à son espace. La case « partagée » disparaît, avec la contrainte de 0141 qui la
-- citait, reposée sans elle : une connexion d'espace n'a toujours pas de propriétaire.
--
-- Une connexion partagée jusqu'ici redevient visible de son seul propriétaire.
ALTER TABLE connections DROP CONSTRAINT ck_connection_space_ownerless;
ALTER TABLE db_connections DROP CONSTRAINT ck_db_connection_space_ownerless;
ALTER TABLE connections DROP COLUMN shared;
ALTER TABLE db_connections DROP COLUMN shared;
ALTER TABLE connections ADD CONSTRAINT ck_connection_space_ownerless
    CHECK (space_id IS NULL OR owner_id IS NULL);
ALTER TABLE db_connections ADD CONSTRAINT ck_db_connection_space_ownerless
    CHECK (space_id IS NULL OR owner_id IS NULL);
