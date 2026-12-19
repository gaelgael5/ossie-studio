-- Le dépôt d'un espace et la surveillance de ses branches passent sur des connexions
-- d'espace (epic 20eafba0, ticket fd8c350e). Décisions de Gael (17 et 18/12/2026) : la
-- connexion appartient à l'espace, pas à une personne (« pour deux espaces, on crée deux
-- connexions ») ; le départ de qui a créé l'espace ne coupe pas l'accès au dépôt.
--
-- Seules des instances d'essai existent : la reprise ne doit pas échouer, et chaque espace
-- doit rester ouvrable avec une connexion d'espace faite de celle qu'il cite aujourd'hui.

-- 1. Le jeton de flux GitLab devient le second secret d'une connexion d'espace, posé par
--    ses administrateurs ; une connexion personnelle ou de l'application n'en a pas.
ALTER TABLE connections
    ADD COLUMN feed_secret_slug text REFERENCES secrets (slug) ON DELETE RESTRICT;
ALTER TABLE connections ADD CONSTRAINT ck_connection_feed_space
    CHECK (feed_secret_slug IS NULL OR space_id IS NOT NULL);

-- 2. Chaque espace reçoit sa connexion de dépôt : une copie de celle qu'il cite (même
--    forge, adresse, compte et libellé ; slug gardé s'il est libre dans l'espace, suffixé
--    sinon) avec une copie de son secret. Une connexion de l'espace sur le même compte,
--    déjà créée par un administrateur, sert telle quelle. Une connexion qui servait
--    plusieurs espaces est copiée une fois par espace ; l'originale reste inchangée.
--    Les identifiants personnels (un jeton par personne et par connexion de dépôt) suivent
--    sur la copie : personne n'a à ressaisir le sien.
DO $$
DECLARE
    s          record;
    c          record;
    repo       uuid;
    new_secret text;
    new_slug   text;
    n          integer;
BEGIN
    FOR s IN SELECT id, connection_id FROM git_spaces ORDER BY created_at, id LOOP
        SELECT * INTO c FROM connections WHERE id = s.connection_id;
        CONTINUE WHEN c.space_id IS NOT DISTINCT FROM s.id;
        SELECT id INTO repo FROM connections
         WHERE space_id = s.id AND forge = c.forge AND url = c.url AND identity = c.identity;
        IF repo IS NULL THEN
            new_secret := 'espace-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 24);
            INSERT INTO secrets (slug, label, category, value_encrypted, shared, space_id)
            SELECT new_secret, c.label, category, value_encrypted, false, s.id
              FROM secrets WHERE slug = c.secret_slug;
            new_slug := c.slug;
            n := 1;
            WHILE EXISTS (SELECT 1 FROM connections WHERE space_id = s.id AND slug = new_slug)
            LOOP
                n := n + 1;
                new_slug := c.slug || '-' || n;
            END LOOP;
            INSERT INTO connections (label, slug, forge, url, secret_slug, identity,
                                     last_status, last_error_code, last_checked_at, space_id)
            VALUES (c.label, new_slug, c.forge, c.url, new_secret, c.identity,
                    c.last_status, c.last_error_code, c.last_checked_at, s.id)
            RETURNING id INTO repo;
        END IF;
        UPDATE git_spaces SET connection_id = repo WHERE id = s.id;
        INSERT INTO personal_credentials (user_id, connection_id, value_encrypted, status,
                                          forge_login, error_code, checked_at, created_at,
                                          updated_at)
        SELECT user_id, repo, value_encrypted, status, forge_login, error_code, checked_at,
               created_at, updated_at
          FROM personal_credentials WHERE connection_id = c.id
        ON CONFLICT (user_id, connection_id) DO NOTHING;
    END LOOP;
END $$;

-- Un identifiant personnel ne sert qu'au dépôt d'un espace : ceux des connexions qui n'en
-- servent plus aucun n'ont plus d'usage.
DELETE FROM personal_credentials p
 WHERE NOT EXISTS (SELECT 1 FROM git_spaces s WHERE s.connection_id = p.connection_id);

-- 3. Le jeton de flux choisi par une surveillance passe sur la connexion d'espace qu'elle
--    lit (celle du dépôt pour un espace, celle que cite la source sinon), en copie propre à
--    l'espace, s'il avait été confié à l'adresse actuelle de cette connexion (règle du
--    ticket e88b2f7b). Le plus récemment réglé l'emporte quand plusieurs surveillances
--    lisent la même connexion. Le secret d'origine reste dans le coffre, à son propriétaire.
DO $$
DECLARE
    w          record;
    target     uuid;
    new_secret text;
BEGIN
    FOR w IN SELECT * FROM branch_watches WHERE feed_secret_slug IS NOT NULL
             ORDER BY updated_at DESC, id LOOP
        IF w.kind = 'space' THEN
            SELECT c.id INTO target FROM git_spaces s JOIN connections c ON c.id = s.connection_id
             WHERE s.id = w.space_id
               AND c.feed_secret_slug IS NULL
               AND rtrim(btrim(c.url), '/') = rtrim(btrim(w.feed_url), '/');
        ELSE
            SELECT c.id INTO target FROM connections c
             WHERE c.space_id = w.space_id AND c.slug = w.connection_slug
               AND c.feed_secret_slug IS NULL
               AND rtrim(btrim(c.url), '/') = rtrim(btrim(w.feed_url), '/');
        END IF;
        IF target IS NOT NULL THEN
            new_secret := 'espace-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 24);
            INSERT INTO secrets (slug, label, category, value_encrypted, shared, space_id)
            SELECT new_secret, label, category, value_encrypted, false, w.space_id
              FROM secrets WHERE slug = w.feed_secret_slug;
            UPDATE connections SET feed_secret_slug = new_secret WHERE id = target;
        END IF;
    END LOOP;
END $$;

-- La surveillance ne choisit plus de jeton : elle lit celui de la connexion.
ALTER TABLE branch_watches DROP COLUMN feed_secret_slug;
ALTER TABLE branch_watches DROP COLUMN feed_url;

-- 4. La base garantit que la connexion de dépôt d'un espace est une connexion de cet
--    espace : jamais celle d'une personne, ni celle d'un autre espace. Différée à la fin de
--    la transaction : l'espace et sa connexion se créent ensemble, l'un citant l'autre.
--    NO ACTION (et non RESTRICT) : supprimer l'espace emporte sa connexion.
ALTER TABLE connections ADD CONSTRAINT uq_connection_id_space UNIQUE (id, space_id);
ALTER TABLE git_spaces DROP CONSTRAINT git_spaces_connection_id_fkey;
ALTER TABLE git_spaces ADD CONSTRAINT fk_space_repo_connection
    FOREIGN KEY (connection_id, id) REFERENCES connections (id, space_id)
    DEFERRABLE INITIALLY DEFERRED;
