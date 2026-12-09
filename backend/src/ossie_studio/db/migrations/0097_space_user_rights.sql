-- Administrateur d'un espace et droit de supprimer un espace (décision de Gael, ticket
-- 19a24032) : « Il faut ajouter un droit administrateur d'un workspace. C'est dans ce
-- périmètre que l'on attribue le droit spaces:delete. Par défaut le créateur d'un
-- workspace l'a dès le départ. »
--
-- Ces deux droits se tiennent par PERSONNE et par espace, jamais par profil : les profils
-- (et les rattachements d'équipes, `space_team_profiles`) sont réglés par qui a
-- `profiles:write`, alors que seuls l'administrateur global et un administrateur de
-- l'espace accordent ces droits. L'administrateur global les a sur tout espace sans ligne
-- ici (calculés, comme ses capacités).
--
-- Pas de reprise des espaces existants : leur création n'était pas inscrite au journal
-- d'audit et `git_spaces` n'a pas de colonne de créateur. Sans ligne, seul l'administrateur
-- global les supprime ou en nomme un administrateur.
CREATE TABLE space_user_rights (
    space_id    uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    right_key   text NOT NULL CHECK (right_key IN ('spaces:admin', 'spaces:delete')),
    granted_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    granted_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, user_id, right_key)
);
CREATE INDEX ix_space_user_rights_user ON space_user_rights (user_id);
