-- Traitement d'une publication en attente (epic « Publication par branche personnelle
-- et pull requests », ticket 64a91c1c). Une seule personne traite la première
-- publication de la file à la fois : le traitement est un bail, renouvelé tant que la
-- page de traitement est ouverte, et qui expire sans activité (page fermée, backend
-- tombé) ; un autre relecteur peut alors reprendre.
--
-- Le relecteur traite dans sa propre vue : la branche de la publication est chargée
-- dans son brouillon (qu'il a vidé en mettant ses modifications de côté). `draft_id` :
-- ce brouillon de traitement ; `loaded` : chemin → blob tel que chargé ou enregistré
-- sur la branche (NULL : supprimé), pour compter les corrections non enregistrées.
CREATE TABLE publication_reviews (
    publication_id uuid PRIMARY KEY REFERENCES publications (id) ON DELETE CASCADE,
    reviewer_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    draft_id       uuid,
    loaded         jsonb NOT NULL DEFAULT '{}'::jsonb,
    head           text NOT NULL DEFAULT '',
    started_at     timestamptz NOT NULL DEFAULT now(),
    heartbeat_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX publication_reviews_reviewer ON publication_reviews (reviewer_id);
