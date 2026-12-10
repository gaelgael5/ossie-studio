-- MCP supplémentaires : accès global, individuel ou les deux (ticket 21ea221f).
-- Gael : « sur les services mcp il faut que l'admin choisisse si la connexion est globale
-- ou individuelle. ou les deux. on peut imaginer une connexion globale en lecture seule et
-- des connexions individuelles pour updater. »
--
-- Décision 7 du ticket : les MCP déjà au catalogue gardent exactement leur comportement.
-- Les valeurs par défaut le portent : accès individuel seul, et leurs outils cochés
-- deviennent ceux de l'accès individuel.
ALTER TABLE companion_mcp_servers
    ADD COLUMN individual_access boolean NOT NULL DEFAULT true,
    ADD COLUMN global_access     boolean NOT NULL DEFAULT false,
    -- L'accès global fourni par l'administrateur : un secret SANS propriétaire, créé par
    -- le serveur (jeton saisi : catégorie `mcp_global_token`, que personne ne peut
    -- choisir comme accès individuel ; connexion OAuth : `mcp_oauth`). Jamais rendu.
    -- Le secret supprimé à la main vide l'accès global (SET NULL) : l'écran le signale.
    ADD COLUMN global_secret_slug text REFERENCES secrets (slug) ON DELETE SET NULL,
    -- Dernière vérification de l'accès global (ouverture d'une session de quiconque, ou
    -- demande de l'administrateur) : ce que Réglages › Compagnons montre.
    ADD COLUMN global_check_status text NOT NULL DEFAULT '',
    ADD COLUMN global_checked_at   timestamptz,
    ADD CONSTRAINT ck_companion_mcp_access_mode CHECK (individual_access OR global_access),
    ADD CONSTRAINT ck_companion_mcp_global_check
        CHECK (global_check_status IN ('', 'ok', 'refused', 'expired', 'unreachable', 'invalid'));
CREATE INDEX ix_companion_mcp_global_secret ON companion_mcp_servers (global_secret_slug);

-- Deux listes d'outils permis par MCP (décision 5) : une par mode d'accès. Le défaut
-- range les lignes existantes, et celles qu'un ancien code écrirait, dans l'individuel.
ALTER TABLE companion_mcp_allowed_tools
    ADD COLUMN mode text NOT NULL DEFAULT 'individual',
    ADD CONSTRAINT ck_companion_mcp_tool_mode CHECK (mode IN ('individual', 'global')),
    DROP CONSTRAINT companion_mcp_allowed_tools_pkey,
    ADD PRIMARY KEY (server_id, mode, name);

-- L'interrupteur de la personne prend un troisième état : NULL, « jamais choisi ». Un MCP
-- en accès global est alors allumé pour elle sans aucune démarche (décision 2) ; en accès
-- individuel seul, NULL vaut éteint, comme `false` avant.
--
-- Un `false` d'avant ne disait pas « éteint par choix » : il était aussi écrit quand la
-- personne branchait un accès sans avoir activé le MCP. Il redevient NULL, ce qui ne change
-- rien aux MCP d'aujourd'hui (tous en accès individuel seul) et laisse un futur accès
-- global atteindre tout le monde. Écarté : garder `false`, qui aurait privé de l'accès
-- global des personnes qui n'ont jamais rien éteint.
ALTER TABLE companion_mcp_activations
    ALTER COLUMN enabled DROP NOT NULL,
    ALTER COLUMN enabled DROP DEFAULT;
UPDATE companion_mcp_activations SET enabled = NULL WHERE enabled = false;
