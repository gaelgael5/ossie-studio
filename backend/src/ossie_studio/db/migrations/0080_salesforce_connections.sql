-- Connexions Salesforce (ticket 8f6ce237, epic « Salesforce — collecter la structure
-- d'une org et d'un dépôt SFDX dans raw »).
--
-- Une connexion Salesforce est une ligne de `db_connections` (moteur `salesforce`) :
-- même page, même contrat, mêmes droits que les connexions aux bases. Deux modes :
-- compte technique (flux OAuth client credentials) et connexion utilisateur (flux
-- OAuth web avec PKCE).

-- Connexion utilisateur : le jeton de rafraîchissement obtenu de Salesforce est un
-- secret (catégorie `salesforce-token`), rangé par le serveur. La connexion n'en garde
-- que le slug ; tant qu'elle le désigne, ce secret ne peut pas être supprimé.
ALTER TABLE db_connections
    ADD COLUMN token_secret_slug text REFERENCES secrets (slug) ON DELETE RESTRICT;

-- Parcours OAuth en cours (connexion utilisateur). L'état (`state`) envoyé à Salesforce
-- n'est jamais stocké : seulement son empreinte. Une ligne est liée à la personne qui a
-- ouvert le parcours, sert une fois (supprimée dès qu'elle est présentée) et expire vite.
CREATE TABLE salesforce_oauth_flows (
    state_hash  text PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    -- Ce qu'il faut pour finir le parcours (vérificateur PKCE, adresse de l'org,
    -- identifiant client, secret client désigné, libellé de la connexion), chiffré.
    flow        bytea NOT NULL,
    expires_at  timestamptz NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_salesforce_oauth_flows_expiry ON salesforce_oauth_flows (expires_at);
