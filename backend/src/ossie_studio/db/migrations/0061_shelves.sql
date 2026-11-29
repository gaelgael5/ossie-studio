-- Mettre de côté et rappeler ses modifications (epic « Publication par branche
-- personnelle et pull requests », ticket e1825225).
--
-- publication_objects : ce qu'une publication en attente a publié (chemin, base de
-- départ du brouillon, contenu publié ; contenu NULL = supprimé). Sert à séparer, dans
-- le brouillon figé, ce qui est publié de ce qui a changé depuis ; à retirer du
-- brouillon ce qui a été fusionné ; à rendre au brouillon ce qui a été refusé. Vidé
-- quand la publication est réglée (fusionnée, refusée, retirée).
CREATE TABLE publication_objects (
    publication_id uuid NOT NULL REFERENCES publications (id) ON DELETE CASCADE,
    path           text NOT NULL,
    base_blob      text,
    content        bytea,
    PRIMARY KEY (publication_id, path)
);

-- La dernière fois que l'état d'une PR en attente a été relu sur la forge (fusionnée
-- ou fermée hors d'Ossie) : la relecture est espacée.
ALTER TABLE publications ADD COLUMN checked_at timestamptz;

-- La mise de côté d'une personne sur une branche de l'espace (une au plus). Ses objets
-- gardent leur empreinte de base : `base_blob`, la base Git de départ ; et, pour un
-- objet modifié par-dessus le contenu de sa publication en attente, `publication_id`
-- et `published_blob` (le blob publié, NULL si la publication le supprimait). Au
-- rappel, la base retenue est le blob publié si la publication a été fusionnée,
-- `base_blob` sinon.
CREATE TABLE shelves (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    space_id   uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    branch_id  uuid NOT NULL REFERENCES space_branches (id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, branch_id)
);

CREATE TABLE shelf_objects (
    shelf_id       uuid NOT NULL REFERENCES shelves (id) ON DELETE CASCADE,
    path           text NOT NULL,
    base_blob      text,
    content        bytea,
    publication_id uuid REFERENCES publications (id) ON DELETE SET NULL,
    published_blob text,
    shelved_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (shelf_id, path)
);
