-- Configurations d'inscription (epic 0b93ce3a, ticket 572f1c2e). Gael, 05/12/2026 :
-- « ossie refuse uniquement si on a mis des contraintes. […] on commence par faire
-- "ajouter" une config d'inscription. spécifier les noms de domaines qui matchent avec
-- cette config. si pas de nom de domaine c est qu il n'y a pas de restriction sur la
-- population. puis on précise l'équipe dans laquelle on place les nouveaux arrivants.
-- si pas dans une équipe alors on applique un profil. »
--
-- Remplace les règles « domaine → équipe » (0074) ET la liste « Domaines permis »
-- (`signup_settings.allowed_domains`, 0064) : une seule contrainte de population, pour
-- l'inscription comme pour la première connexion OIDC.
--
-- Une configuration donne au plus une équipe OU un profil, jamais les deux ; ni l'un ni
-- l'autre est permis (Gael, 05/12/2026 : « il faut ajouter une assignation automatique à
-- une team non obligatoire. s'il n'y en a pas il ne voit rien. »).
-- L'équipe supprimée emporte sa configuration (jamais de configuration orpheline) ; un
-- profil visé par une configuration ne se supprime pas (garde dans l'API des profils).
CREATE TABLE signup_configs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    position    integer NOT NULL DEFAULT 0,
    team_id     uuid REFERENCES teams (id) ON DELETE CASCADE,
    profile_id  uuid REFERENCES profiles (id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    CONSTRAINT signup_configs_target_check CHECK (team_id IS NULL OR profile_id IS NULL)
);
CREATE INDEX ix_signup_configs_team ON signup_configs (team_id);
CREATE INDEX ix_signup_configs_profile ON signup_configs (profile_id);

-- Un domaine n'appartient qu'à une configuration (clé primaire) : sinon le choix serait
-- arbitraire. « Au plus une configuration sans domaine » ne s'exprime pas en DDL : vérifié
-- par l'application à l'enregistrement.
CREATE TABLE signup_config_domains (
    domain     text PRIMARY KEY,
    config_id  uuid NOT NULL REFERENCES signup_configs (id) ON DELETE CASCADE
);
CREATE INDEX ix_signup_config_domains_config ON signup_config_domains (config_id);

-- Reprise sans perte de l'existant.
DO $$
DECLARE
    allowed   text[];
    fallback  uuid;
    has_rules boolean;
    cfg       uuid;
    pos       integer := 0;
    team      uuid;
BEGIN
    SELECT EXISTS (SELECT 1 FROM domain_team_rules) INTO has_rules;
    SELECT coalesce(s.allowed_domains, '{}'),
           coalesce(s.profile_id, (SELECT id FROM profiles WHERE is_default LIMIT 1))
      INTO allowed, fallback
      FROM signup_settings s WHERE s.id = 1;
    IF allowed IS NULL THEN
        allowed := '{}';
        fallback := (SELECT id FROM profiles WHERE is_default LIMIT 1);
    END IF;

    -- 1. Une configuration par équipe des anciennes règles, avec ses domaines.
    FOR team IN SELECT DISTINCT team_id FROM domain_team_rules ORDER BY team_id LOOP
        INSERT INTO signup_configs (team_id, position) VALUES (team, pos) RETURNING id INTO cfg;
        INSERT INTO signup_config_domains (domain, config_id)
            SELECT domain, cfg FROM domain_team_rules WHERE team_id = team;
        pos := pos + 1;
    END LOOP;

    -- 2. Domaines permis sans règle : ils étaient acceptés sans équipe, avec le « Profil
    --    attribué » → une configuration à profil.
    IF fallback IS NOT NULL AND EXISTS (
        SELECT 1 FROM unnest(allowed) d WHERE d NOT IN (SELECT domain FROM domain_team_rules)
    ) THEN
        INSERT INTO signup_configs (profile_id, position) VALUES (fallback, pos) RETURNING id INTO cfg;
        INSERT INTO signup_config_domains (domain, config_id)
            SELECT DISTINCT d, cfg FROM unnest(allowed) d
             WHERE d NOT IN (SELECT domain FROM domain_team_rules);
        pos := pos + 1;
    END IF;

    -- 3. Des règles existaient et aucun domaine n'était restreint : tout le monde était
    --    accepté → une configuration sans domaine, sans quoi les autres domaines seraient
    --    désormais refusés. Rien de configuré du tout : rien à créer (aucune contrainte).
    IF has_rules AND cardinality(allowed) = 0 AND fallback IS NOT NULL THEN
        INSERT INTO signup_configs (profile_id, position) VALUES (fallback, pos);
    END IF;
END $$;

-- Les anciennes tables ne servent plus. `signup_settings.allowed_domains` est gardée
-- (inutilisée) plutôt que supprimée : retour arrière possible tant qu'Ossie est en test.
DROP TABLE domain_team_rules;
