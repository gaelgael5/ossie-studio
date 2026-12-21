-- Remarques sur les objets publiés (epic « Remarques », ticket 1) : une remarque épinglée
-- sur un objet, façon commentaire de présentation, avec sa conversation et ses
-- destinataires. Tenue en base, jamais dans l'espace Git : ce n'est pas du contenu du
-- modèle, elle ne passe ni par un brouillon ni par une publication.
--
-- `remarks` : la remarque et sa cible.
-- - `space_id` + `path` : l'objet, par son fichier relatif à la racine de l'espace. Index
--   sur le couple : les remarques d'un objet se lisent à chaque ouverture de sa fiche, et
--   le suivi des déplacements (ticket 5) les cherche par chemin.
-- - `property_path` : la propriété visée, par son chemin dans l'objet (`name`,
--   `properties.owner`…). NULL : l'objet entier.
-- - `visibility` : `public` (tous ceux qui tiennent le droit « Remarques » et voient
--   l'objet) ou `private` (l'auteur et ses destinataires).
-- - `author_id` / `author_label` : l'auteur, et son nom figé à la création (lisible si le
--   compte est supprimé, comme le journal d'audit).
-- - `last_activity_at` : date du dernier message, pour trier.
-- - `resolved_at` / `resolved_by` : posés par le ticket 3 (Résoudre, rouvrir, purger).
--   Prévus ici pour que la lecture filtre dès maintenant les remarques ouvertes.
CREATE TABLE remarks (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id         uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    path             text NOT NULL CHECK (path <> ''),
    property_path    text CHECK (property_path IS NULL OR property_path <> ''),
    visibility       text NOT NULL CHECK (visibility IN ('public', 'private')),
    author_id        uuid REFERENCES users (id) ON DELETE SET NULL,
    author_label     text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    last_activity_at timestamptz NOT NULL DEFAULT now(),
    resolved_at      timestamptz,
    resolved_by      uuid REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX remarks_target_idx ON remarks (space_id, path);

-- La conversation : les messages d'une remarque, dans l'ordre. Le premier est le texte de
-- la remarque. `by_agent` : écrit par un agent pour le compte de `author_id` (ticket 6,
-- primitives MCP) ; toujours faux depuis l'écran.
CREATE TABLE remark_messages (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    remark_id    uuid NOT NULL REFERENCES remarks (id) ON DELETE CASCADE,
    author_id    uuid REFERENCES users (id) ON DELETE SET NULL,
    author_label text NOT NULL,
    by_agent     boolean NOT NULL DEFAULT false,
    body         text NOT NULL CHECK (btrim(body) <> ''),
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX remark_messages_remark_idx ON remark_messages (remark_id, created_at);

-- Les destinataires (personnes taguées) : uniquement des comptes, jamais un agent ni une
-- clé d'API. `read_at` : sert à l'enveloppe du menu utilisateur (ticket 4) ; NULL : rien
-- de lu depuis le tag ou le dernier message.
CREATE TABLE remark_recipients (
    remark_id uuid NOT NULL REFERENCES remarks (id) ON DELETE CASCADE,
    user_id   uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    added_at  timestamptz NOT NULL DEFAULT now(),
    read_at   timestamptz,
    PRIMARY KEY (remark_id, user_id)
);

CREATE INDEX remark_recipients_user_idx ON remark_recipients (user_id);
