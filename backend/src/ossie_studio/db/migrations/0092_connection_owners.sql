-- Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
-- secrets et mes connexions, et moi je vois sa connexion Snowflake »). Une connexion
-- (forge, base, org Salesforce) a désormais un propriétaire : elle seule la voit, la
-- modifie, la teste et la supprime, et peut la partager (`shared`) avec les personnes qui
-- lisent les connexions. Sans propriétaire : une connexion de l'application, que seuls
-- les administrateurs voient (sauf partage).
ALTER TABLE connections
    ADD COLUMN owner_id uuid REFERENCES users (id) ON DELETE SET NULL,
    ADD COLUMN shared   boolean NOT NULL DEFAULT false;
ALTER TABLE db_connections
    ADD COLUMN owner_id uuid REFERENCES users (id) ON DELETE SET NULL,
    ADD COLUMN shared   boolean NOT NULL DEFAULT false;

-- Reprise de l'existant : le propriétaire est la personne qui a créé la connexion, lue
-- dans le journal d'audit (première création de l'objet). Une connexion dont le créateur
-- n'est pas connu (antérieure au journal, ou personne supprimée) reste sans propriétaire.
UPDATE connections c SET owner_id = a.actor_id
FROM (
    SELECT DISTINCT ON (object_id) object_id, actor_id
    FROM audit_log
    WHERE action = 'created' AND object_type = 'connection' AND actor_id IS NOT NULL
    ORDER BY object_id, at
) a
WHERE a.object_id = c.id::text AND EXISTS (SELECT 1 FROM users u WHERE u.id = a.actor_id);

UPDATE db_connections c SET owner_id = a.actor_id
FROM (
    SELECT DISTINCT ON (object_id) object_id, actor_id
    FROM audit_log
    WHERE action = 'created' AND object_type = 'db_connection' AND actor_id IS NOT NULL
    ORDER BY object_id, at
) a
WHERE a.object_id = c.id::text AND EXISTS (SELECT 1 FROM users u WHERE u.id = a.actor_id);

-- Un doublon se juge par propriétaire : deux personnes peuvent avoir chacune leur
-- connexion au même compte (même forge, même base, même identité). Le slug reste unique
-- pour tous : les manifestes des sources désignent une connexion par lui.
ALTER TABLE connections DROP CONSTRAINT uq_connection_forge_url_identity;
CREATE UNIQUE INDEX uq_connection_forge_url_identity ON connections
    (COALESCE(owner_id, '00000000-0000-0000-0000-000000000000'::uuid), forge, url, identity);
ALTER TABLE db_connections DROP CONSTRAINT uq_db_connection;
CREATE UNIQUE INDEX uq_db_connection ON db_connections
    (COALESCE(owner_id, '00000000-0000-0000-0000-000000000000'::uuid), engine, target, identity);
