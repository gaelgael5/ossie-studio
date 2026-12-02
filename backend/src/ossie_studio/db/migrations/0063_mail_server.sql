-- Serveur de mail Listmonk (epic « Inscription », ticket 97b00ec2). Une seule ligne :
-- Ossie n'envoie ses mails que par un serveur. L'identifiant d'API n'est jamais rangé
-- ici : seulement le slug du secret qui le porte (catégorie « listmonk »).
CREATE TABLE mail_server (
    id          smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enabled     boolean NOT NULL DEFAULT false,
    url         text NOT NULL DEFAULT '',
    secret_slug text,
    from_email  text NOT NULL DEFAULT '',
    from_name   text NOT NULL DEFAULT '',
    updated_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Les modèles de messages d'Ossie poussés dans Listmonk (« Synchroniser les
-- modèles ») : l'identifiant Listmonk de chaque message et langue, pour mettre à jour
-- au lieu de doubler, et l'empreinte du contenu poussé.
CREATE TABLE mail_templates (
    message     text NOT NULL,
    language    text NOT NULL,
    listmonk_id integer NOT NULL,
    fingerprint text NOT NULL,
    synced_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (message, language)
);
