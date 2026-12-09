-- Libellé affiché d'une équipe, distinct de son nom.
--
-- Décision de Gael (9/12/2026, ticket 9b3c392d) : « On ne renomme pas un slug juste
-- le label ». Le nom (`teams.name`) reste la valeur exacte du claim OIDC : c'est par
-- lui qu'une connexion retrouve l'équipe, donc ses droits (profil, espaces). Renommer
-- une équipe venue de l'OIDC (ou dont des membres y entrent par le claim) ne change
-- que ce libellé ; le changer de nom ferait recréer l'équipe, vide de droits, à la
-- connexion suivante de chaque membre.
--
-- Vide = pas encore de libellé : l'affichage retombe sur le nom (une équipe écrite par
-- SQL direct ou par une ancienne version reste lisible). Libellé initial = nom actuel.
-- Rejouable (IF NOT EXISTS, mise à jour des seuls libellés vides).
ALTER TABLE teams ADD COLUMN IF NOT EXISTS label text NOT NULL DEFAULT '';
UPDATE teams SET label = name WHERE label = '';
