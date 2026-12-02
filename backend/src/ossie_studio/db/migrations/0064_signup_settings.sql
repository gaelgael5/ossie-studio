-- Paramétrage des inscriptions (epic « Inscription », ticket 1061cd69). Une seule ligne.
-- `allowed_domains` vide : tout domaine est accepté. `profile_id` : le profil donné à un
-- compte créé par inscription (jamais l'administrateur, contrôlé par l'application) ;
-- profil supprimé → NULL, et les inscriptions se suspendent.
CREATE TABLE signup_settings (
    id              smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    signup_enabled  boolean NOT NULL DEFAULT false,
    allowed_domains text[] NOT NULL DEFAULT '{}',
    profile_id      uuid REFERENCES profiles (id) ON DELETE SET NULL,
    reset_enabled   boolean NOT NULL DEFAULT false,
    link_minutes    integer NOT NULL DEFAULT 60 CHECK (link_minutes BETWEEN 10 AND 1440),
    updated_by      uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at      timestamptz NOT NULL DEFAULT now()
);
