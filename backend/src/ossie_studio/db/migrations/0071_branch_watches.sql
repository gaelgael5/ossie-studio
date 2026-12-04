-- Surveillance des branches distantes (ticket ccb505f1). Un flux = une branche suivie
-- d'un dépôt : la branche d'une source Git (`kind = 'source'`, repérée par son slug dans
-- l'espace) ou la branche de base d'un espace (`kind = 'space'`). Réglage technique et
-- état recalculable (règle « le travail vit dans Git ») : il vit en base, et survit à un
-- redémarrage (`next_check_at` porte le rythme, `remote_commit` le signalement acquis).
CREATE TABLE branch_watches (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id          uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    kind              text NOT NULL CHECK (kind IN ('source', 'space')),
    source_slug       text NOT NULL DEFAULT '',
    -- Libellé de la source (ou nom de l'espace) au dernier réglage : liste des usages
    -- d'un secret, indicateur global.
    label             text NOT NULL DEFAULT '',
    enabled           boolean NOT NULL DEFAULT false,
    interval_minutes  integer NOT NULL DEFAULT 240 CHECK (interval_minutes >= 15),
    -- GitLab : le jeton de flux à utiliser (catégorie « gitlab_feed »).
    feed_secret_slug  text REFERENCES secrets (slug) ON DELETE RESTRICT,
    -- Cible d'une source, relevée dans son manifeste au réglage et à chaque collecte
    -- (celle d'un espace se relit sur l'espace : sa connexion et sa branche de base).
    connection_slug   text NOT NULL DEFAULT '',
    repository        text NOT NULL DEFAULT '',
    branch            text NOT NULL DEFAULT '',
    -- Le commit que connaît Ossie-studio (copie locale de la source, base de l'espace)
    -- et la tête distante lue à la dernière vérification réussie.
    known_commit      text,
    remote_commit     text,
    behind_by         integer,
    last_status       text NOT NULL DEFAULT 'never_checked'
                      CHECK (last_status IN ('never_checked', 'ok', 'error')),
    last_error_code   text,
    last_checked_at   timestamptz,
    next_check_at     timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_branch_watch UNIQUE (space_id, kind, source_slug)
);

CREATE INDEX idx_branch_watches_due ON branch_watches (next_check_at) WHERE enabled;
