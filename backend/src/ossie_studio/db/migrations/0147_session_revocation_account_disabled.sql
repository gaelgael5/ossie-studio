-- Sessions révocables côté serveur et compte désactivé (ticket M2, recherche de failles du
-- 17/12/2026).
--
-- - `revoked_sessions` : les sessions fermées par « Se déconnecter ». La session est un
--   cookie signé : on ne peut pas l'effacer chez qui en garde une copie. Chaque session
--   porte un identifiant tiré au hasard ; un identifiant de cette table n'est plus reconnu.
--   Une ligne part quand le cookie qu'elle vise a de toute façon expiré.
-- - `users.disabled_at` : un compte désactivé par un administrateur ne se connecte plus, et
--   tout ce qui agit en son nom est révoqué à la désactivation. Réversible : le compte, ses
--   données et ses droits restent.
CREATE TABLE revoked_sessions (
    session_id text PRIMARY KEY,
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    revoked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_revoked_sessions_revoked_at ON revoked_sessions (revoked_at);

ALTER TABLE users ADD COLUMN disabled_at timestamptz;
ALTER TABLE users ADD COLUMN disabled_by uuid REFERENCES users (id) ON DELETE SET NULL;
