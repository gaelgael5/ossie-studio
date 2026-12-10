-- Clé personnelle par connexion de modèles (epic « Compagnons — lot 3 », ticket
-- cbcd24b2). Gael : « soit en mettre une à tout le monde soit laisser la possibilité aux
-- utilisateurs de mettre la leur. ça reste l'admin qui choisit les plateformes
-- possibles. la clé personnelle prime. »
--
-- Une ligne par personne et par connexion. La clé elle-même est un secret du magasin
-- dont la personne est propriétaire (`secrets.owner_id`), de la catégorie
-- `companion_personal_key` : cette table ne fait que relier la personne, la connexion et
-- ce secret.
CREATE TABLE companion_personal_keys (
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    -- Le lien part avec la connexion ; le secret, lui, est supprimé par le serveur dans
    -- la même transaction (`connections.db_delete_connection`), avant la connexion.
    connection_id uuid NOT NULL REFERENCES companion_connections (id) ON DELETE CASCADE,
    -- CASCADE, pas RESTRICT comme les objets de l'application : supprimer le secret,
    -- c'est supprimer la clé personnelle ; un RESTRICT ferait échouer en erreur 500 toute
    -- suppression du secret par un autre chemin (compte supprimé, « Mes secrets »).
    secret_slug   text NOT NULL UNIQUE REFERENCES secrets (slug) ON DELETE CASCADE,
    -- Le protocole et l'adresse de la connexion au moment où la personne a saisi sa clé.
    -- La clé ne part que vers eux : si l'administrateur change l'adresse ou le protocole
    -- de la connexion, la clé ne sert plus tant que la personne ne l'a pas ressaisie
    -- (sinon, modifier une connexion suffirait à faire partir les clés des autres vers
    -- une adresse de son choix — même règle que la clé commune, ticket 4c851115).
    protocol      text NOT NULL,
    base_url      text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, connection_id)
);
-- Les clés qui visent une connexion (suppression de la connexion).
CREATE INDEX ix_companion_personal_keys_connection ON companion_personal_keys (connection_id);
