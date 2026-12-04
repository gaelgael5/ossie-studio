-- Arrivée des nouveaux comptes par domaine (epic 0b93ce3a, ticket 462a6bf1). Gael,
-- 04/12/2026 : « ton domaine c'est ça, tu as accès à cet espace en lecteur ou en
-- contributeur ; c'est le paramétrage par défaut pour les nouveaux arrivants ».
--
-- Décision : domaine → ÉQUIPE. L'équipe porte déjà ses accès aux espaces
-- (space_team_profiles) ; un domaine qui listerait directement espaces et profils
-- aurait été une seconde façon de donner des droits (écartée par Gael).
--
-- Un réglage de l'application, pas du travail d'un espace : en base, pas dans Git.
-- Une règle par domaine ; une équipe peut servir à plusieurs domaines. L'équipe
-- supprimée emporte ses règles (jamais de règle orpheline).
CREATE TABLE domain_team_rules (
    domain      text PRIMARY KEY,
    team_id     uuid NOT NULL REFERENCES teams (id) ON DELETE CASCADE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  uuid REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX ix_domain_team_rules_team ON domain_team_rules (team_id);

-- Le rattachement posé par une règle a sa propre origine : la synchronisation des
-- équipes OIDC ne retire que l'origine 'oidc', elle ne touche donc jamais un
-- rattachement venu du domaine.
ALTER TABLE user_teams DROP CONSTRAINT user_teams_origin_check;
ALTER TABLE user_teams ADD CONSTRAINT user_teams_origin_check
    CHECK (origin IN ('oidc', 'manual', 'domain'));
