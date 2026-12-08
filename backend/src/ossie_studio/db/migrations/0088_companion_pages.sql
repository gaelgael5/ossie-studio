-- La page que la personne regarde (Gael, 08/12/2026 : « une primitive permettant à
-- l'agent de connaître la page dans laquelle on est »). Rangée à chaque message envoyé au
-- compagnon, avec l'espace regardé et l'objet sélectionné : la primitive
-- `get_current_page` la relit. Une ligne par personne, remplacée à chaque message.
CREATE TABLE companion_pages (
    user_id     uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    path        text NOT NULL,
    space_id    uuid REFERENCES git_spaces (id) ON DELETE SET NULL,
    selected    jsonb,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
