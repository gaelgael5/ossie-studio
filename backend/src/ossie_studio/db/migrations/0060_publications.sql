-- Publications par branche personnelle (epic « Publication par branche personnelle et
-- pull requests », ticket ee6b9813). Publier pousse le brouillon sur la branche
-- personnelle de la personne, recréée depuis la base, puis selon ses droits :
--   outcome = merged : la PR a été fusionnée tout de suite par la forge ;
--   outcome = pr     : une PR est ouverte vers la base (pr_id, pr_url) ;
--   outcome = ready  : la branche est « prête pour la fusion », sans PR.
-- status : pending (dans la file de la base), merged, closed (refusée), withdrawn
-- (retirée par la personne). Une seule publication en attente par personne et par
-- branche ; la file se lit dans l'ordre de création.
CREATE TABLE publications (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id        uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    branch_id       uuid NOT NULL REFERENCES space_branches (id) ON DELETE CASCADE,
    user_id         uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    personal_branch text NOT NULL,
    target_ref      text NOT NULL,
    outcome         text NOT NULL CHECK (outcome IN ('merged', 'pr', 'ready')),
    status          text NOT NULL CHECK (status IN ('pending', 'merged', 'closed', 'withdrawn')),
    pr_id           text,
    pr_url          text,
    comment         text NOT NULL DEFAULT '',
    commit_sha      text NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX publications_queue ON publications (branch_id, created_at) WHERE status = 'pending';
CREATE UNIQUE INDEX publications_one_pending ON publications (branch_id, user_id)
    WHERE status = 'pending';
