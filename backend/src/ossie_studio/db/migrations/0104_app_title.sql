-- Nom de l'application réglable dans Réglages › Paramètres (Gael, 10/12/2026). Une ligne
-- unique ; vide : le nom par défaut (« Ossie Studio », traduit par l'écran).
CREATE TABLE app_title (
    id         smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    title      text NOT NULL DEFAULT '',
    updated_by uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
