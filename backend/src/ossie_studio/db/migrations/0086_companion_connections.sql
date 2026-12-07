-- Connexions de modèles (epic « Compagnons — lot 3 », ticket 4c851115). Gael : « il peut
-- faire les deux. soit en mettre une à tout le monde soit laisser la possibilité aux
-- utilisateurs de mettre la leur. ça reste l'admin qui choisit les plateformes
-- possibles. la clé personnelle prime. »
--
-- Une connexion est ce que les moteurs Claude et « OpenAI et compatibles » utiliseront
-- pour parler à un modèle : un protocole, une adresse, une clé commune et/ou des clés
-- personnelles permises, et les modèles autorisés. Un réglage de l'application : en
-- base, pas dans Git.
CREATE TABLE companion_connections (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    label           text NOT NULL,
    -- Une connexion ne parle qu'un protocole : le moteur s'en déduit.
    protocol        text NOT NULL,
    base_url        text NOT NULL,
    -- La clé commune : un secret sans propriétaire et non partagé, créé par le serveur
    -- avec la connexion et supprimé avec elle. Le magasin de secrets refuse de le
    -- supprimer tant que la connexion le désigne (`secretstore/usages.py`).
    secret_slug     text REFERENCES secrets (slug) ON DELETE RESTRICT,
    personal_keys   boolean NOT NULL DEFAULT false,
    -- Modèles autorisés pour la clé commune ; vide : tous.
    models          text[] NOT NULL DEFAULT '{}',
    -- Nom de l'en-tête où les moteurs enverront l'identifiant de la personne (suivi de
    -- la dépense par la passerelle) ; vide : rien n'est envoyé.
    identity_header text NOT NULL DEFAULT '',
    -- Console de la passerelle, affichée à l'administrateur ; vide : aucune.
    portal_url      text NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_companion_connection_label CHECK (btrim(label) <> ''),
    CONSTRAINT ck_companion_connection_protocol CHECK (protocol IN ('anthropic', 'openai')),
    -- Une connexion sans clé commune ni clé personnelle ne servirait à personne.
    CONSTRAINT ck_companion_connection_key CHECK (secret_slug IS NOT NULL OR personal_keys)
);
-- Un seul libellé, sans tenir compte de la casse ni des espaces en trop : c'est la base
-- qui tranche (deux créations simultanées n'en laissent qu'une).
CREATE UNIQUE INDEX uq_companion_connection_label
    ON companion_connections (lower(btrim(regexp_replace(label, '\s+', ' ', 'g'))));
CREATE UNIQUE INDEX uq_companion_connection_secret
    ON companion_connections (secret_slug) WHERE secret_slug IS NOT NULL;
