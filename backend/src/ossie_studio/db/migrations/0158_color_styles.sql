-- Styles de couleur (Gael, 28/12/2026 : « dans le paramétrage global je veux pouvoir avoir
-- plusieurs styles de couleur, et associer un style à un workspace »). Un style colore la
-- barre du haut, son repère (l'entrée ouverte, le logo), les boutons et les liens ; les
-- autres nuances en sont calculées par l'écran. La règle de lisibilité est dans le code
-- (`app_settings/color_styles.py`) ; ici, seulement la forme des couleurs.
CREATE TABLE color_styles (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text NOT NULL CHECK (name <> ''),
    bar_color     text NOT NULL CHECK (bar_color ~ '^#[0-9a-f]{6}$'),
    accent_color  text NOT NULL CHECK (accent_color ~ '^#[0-9a-f]{6}$'),
    button_color  text NOT NULL CHECK (button_color ~ '^#[0-9a-f]{6}$'),
    updated_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_color_style_name ON color_styles (lower(name));

-- Pas de style : l'espace garde les couleurs d'Ossie. Un style supprimé les lui rend.
ALTER TABLE git_spaces
    ADD COLUMN color_style_id uuid REFERENCES color_styles (id) ON DELETE SET NULL;

-- Les styles fournis : des lignes comme les autres, modifiables et supprimables. Créées ici,
-- une seule fois : un style supprimé ne revient pas.
INSERT INTO color_styles (name, bar_color, accent_color, button_color) VALUES
    ('Bleu et jaune', '#003da6', '#fcc900', '#003da6'),
    ('Bleu nuit', '#101c3d', '#7aa2ff', '#2450b8'),
    ('Prune', '#2a1230', '#e7a3f5', '#86309b'),
    ('Brique', '#2d1510', '#ffa583', '#a63f1c');
