-- Remarques, ticket 5 : suivre l'objet (déplacement, renommage, suppression publiés), et
-- ticket 6 : nommer une remarque purgée.
--
-- `remarks.orphaned_at` : la remarque est **orpheline** depuis cette date : son chemin
-- (ou sa propriété) ne mène plus à rien dans le contenu publié de la branche de base de
-- l'espace, sans qu'une publication d'Ossie-studio l'ait expliqué (fichier retiré par un
-- push direct, renommage non reconnu). Elle reste consultable. NULL : l'objet est trouvé.
-- Une remarque résolue l'est d'abord, même orpheline (`remark_state`).
ALTER TABLE remarks ADD COLUMN orphaned_at timestamptz;

-- Deux messages système de plus dans la conversation : la remarque a été résolue parce
-- que la publication a supprimé l'objet (`object_deleted`) ou la propriété visée
-- (`property_deleted`). Sans auteur (`author_id` NULL) ni texte : l'écran les rédige.
ALTER TABLE remark_messages DROP CONSTRAINT remark_messages_kind_check;
ALTER TABLE remark_messages
    ADD CONSTRAINT remark_messages_kind_check
        CHECK (kind IN ('message', 'resolved', 'reopened', 'object_deleted', 'property_deleted'));

-- La trace d'une remarque purgée (ticket 3) : son identifiant, son espace et la date,
-- rien de son contenu ni de ses personnes. Elle sert à répondre « remarque purgée »
-- plutôt que « introuvable » à qui en garde l'identifiant (primitive MCP `read_remark`).
CREATE TABLE remark_purges (
    remark_id uuid PRIMARY KEY,
    space_id  uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    purged_at timestamptz NOT NULL DEFAULT now()
);
