-- Règles de choix du moteur du compagnon (epic « Compagnons — lot 3 », ticket ecde63ad).
-- Gael : « soit l'utilisateur laisse la liste des connexions ouverte […] soit l'admin a
-- choisi pour tout le monde et verrouille des fournisseurs et des modèles. il peut même en
-- imposer suivant les rôles. »
--
-- Une règle = la liste des choix permis : Copilot (oui ou non), et pour chaque connexion
-- citée, tous ses modèles ou une sélection. Une connexion absente de la règle n'est pas
-- permise. Une règle « pour tout le monde » (role_id NULL), et au plus une par rôle d'agent,
-- qui remplace celle de tout le monde pour les personnes de ce rôle. Sans aucune ligne : tout
-- ce qui est ouvert est permis (comportement d'avant le ticket).
--
-- Rien ici n'ouvre au-delà des connexions : la sélection est croisée avec leurs modèles
-- autorisés au moment de la résolution (`connections.UsableConnection.allowed_models`), pas
-- à l'enregistrement, parce que ce plafond peut changer après coup.
CREATE TABLE companion_choice_rules (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- NULL : la règle de tout le monde. NULLS NOT DISTINCT : une seule règle de tout le monde,
    -- tranchée par la base (deux enregistrements simultanés n'en créent pas deux). Rôle
    -- supprimé : sa règle disparaît avec lui (critère du ticket).
    role_id    uuid REFERENCES companion_roles (id) ON DELETE CASCADE,
    copilot    boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT companion_choice_rules_role_key UNIQUE NULLS NOT DISTINCT (role_id)
);

CREATE TABLE companion_choice_rule_connections (
    rule_id       uuid NOT NULL REFERENCES companion_choice_rules (id) ON DELETE CASCADE,
    -- Connexion supprimée : elle sort des règles. Une règle restée sans connexion ne permet
    -- plus que Copilot (s'il l'est) ; elle ne redevient pas « aucune règle ».
    connection_id uuid NOT NULL REFERENCES companion_connections (id) ON DELETE CASCADE,
    -- NULL : tous les modèles de la connexion (ou de la clé personnelle). Jamais un tableau
    -- vide : « vide » vaut « tous » pour les modèles autorisés d'une connexion, et le
    -- confondre ici ouvrirait tout au lieu de rien.
    models        text[] CHECK (models IS NULL OR cardinality(models) > 0),
    PRIMARY KEY (rule_id, connection_id)
);

CREATE INDEX companion_choice_rule_connections_connection_idx
    ON companion_choice_rule_connections (connection_id);
