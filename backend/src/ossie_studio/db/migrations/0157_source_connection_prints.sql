-- Empreinte des paramètres d'une source qui cite une connexion personnelle (epic deaa6d1c,
-- ticket 7ed258bb ; décision de Gael du 25/12/2026).
--
-- Quand le propriétaire de la connexion, un administrateur global ou un administrateur de
-- l'espace enregistre la source par Ossie, Ossie garde une empreinte de ce qu'elle lit :
-- la connexion, puis le dépôt, la branche et les répertoires, ou la base et ses schémas.
-- À chaque usage, le manifeste doit avoir une empreinte enregistrée ici, pour cet espace,
-- cette branche de l'espace et cette source ; sinon l'usage est refusé avant de lire le
-- secret (`sources/connection_prints.py`).
--
-- Une ligne par empreinte enregistrée : le brouillon de chaque personne pose la sienne sur
-- la branche, et la version publiée garde celle de son enregistrement.
--
-- Table nouvelle, vide : la migration ne touche à aucune donnée existante.
CREATE TABLE source_connection_prints (
    space_id uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    branch_id uuid NOT NULL REFERENCES space_branches (id) ON DELETE CASCADE,
    source_slug text NOT NULL,
    digest text NOT NULL,
    recorded_by uuid REFERENCES users (id) ON DELETE SET NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, branch_id, source_slug, digest)
);
