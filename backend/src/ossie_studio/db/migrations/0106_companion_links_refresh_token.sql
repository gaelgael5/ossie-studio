-- Renouvellement du jeton GitHub de la personne (ticket b0c3d25b). Une application OAuth
-- GitHub avec « Expire user access tokens » (case cochée par défaut par GitHub) rend un
-- jeton d'accès valable 8 heures et un jeton de renouvellement valable 6 mois ; sans ce
-- dernier, la personne devait relier son compte plusieurs fois par jour.
--
-- Même règle que le jeton d'accès : chiffré par la clé maîtresse, rattaché à la liaison de
-- la personne seule, supprimé avec elle (délier). NULL : application sans expiration,
-- liaison enregistrée avant ce ticket, ou jeton de renouvellement refusé par GitHub — il
-- faut alors relier le compte, et aucun renouvellement n'est plus tenté.
ALTER TABLE companion_links ADD COLUMN refresh_token_encrypted bytea;
ALTER TABLE companion_links ADD COLUMN refresh_token_expires_at timestamptz;
