-- Catalogue des rôles d'agent (epic « Compagnons — lot 2 », ticket 35bdf5ea). Gael :
-- « On fait un catalogue de rôles qui sont dans l'application. Un utilisateur choisit
-- un rôle. »
--
-- Un rôle ne porte que des consignes (un prompt en Markdown) données au compagnon au
-- démarrage de sa session : ni skills, ni MCP, ni droits. Les droits du compagnon
-- restent ceux du profil agent choisi par la personne (`companion_links`).
--
-- Un réglage de l'application, pas du travail d'un espace : en base, pas dans Git.
CREATE TABLE companion_roles (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    label        text NOT NULL,
    description  text NOT NULL DEFAULT '',
    instructions text NOT NULL DEFAULT '',
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_companion_role_label CHECK (btrim(label) <> '')
);
-- Un seul rôle par libellé, sans tenir compte de la casse ni des espaces en trop :
-- c'est la base qui tranche (deux créations simultanées n'en laissent qu'une).
CREATE UNIQUE INDEX uq_companion_role_label
    ON companion_roles (lower(btrim(regexp_replace(label, '\s+', ' ', 'g'))));

-- Personnalisation du compagnon par personne (écran : ticket 89ec7140). Une ligne par
-- utilisateur, et non par couple (utilisateur, compagnon) : « un utilisateur choisit
-- un rôle », et il n'y a qu'un compagnon aujourd'hui.
--
-- Le rôle supprimé vide le choix de ceux qui l'avaient (SET NULL) : leur compagnon
-- démarre alors sans consignes de rôle, et leur page leur demande d'en choisir un.
CREATE TABLE companion_personalizations (
    user_id               uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    role_id               uuid REFERENCES companion_roles (id) ON DELETE SET NULL,
    personal_instructions text NOT NULL DEFAULT '',
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);
-- Compter ceux qui ont choisi un rôle (confirmation de suppression).
CREATE INDEX ix_companion_personalizations_role ON companion_personalizations (role_id);
