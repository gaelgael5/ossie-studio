-- Libellé et type de la source, inscrits avec sa collecte (ticket 490a4b3c).
-- L'Explorateur raw montre le raw de toutes les sources collectées dans l'espace, y
-- compris celles que la vue de la personne ne déclare pas (déclarées dans le brouillon
-- de quelqu'un d'autre). Le manifeste de ces sources n'est jamais lu pour elle : ce que
-- l'écran en affiche vient de la base. Seuls le libellé et le type y sont gardés — pas
-- la connexion ni les paramètres (base, règles), qui restent dans le manifeste.
-- Vides pour une collecte d'avant cette migration : l'écran montre alors le slug.
ALTER TABLE raw_collections
    ADD COLUMN source_label text NOT NULL DEFAULT '',
    ADD COLUMN source_type  text NOT NULL DEFAULT '';
