-- Réglage d'un compagnon au niveau de l'application (back-office, ticket b4ebfb45) :
-- pour GitHub Copilot, l'application OAuth GitHub par laquelle chaque personne relie
-- son compte. Le secret de l'application est dans `secrets` (catégorie
-- `github_oauth`, chiffré), désigné ici par son slug.
CREATE TABLE companion_settings (
    companion_id text PRIMARY KEY,
    client_id    text NOT NULL DEFAULT '',
    secret_slug  text,
    updated_by   uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
