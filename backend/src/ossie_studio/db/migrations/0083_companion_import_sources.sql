-- Import des rôles et skills du compagnon depuis des dépôts. Gael : « url import. dedans
-- on peut ajouter des fichiers sur des repos qui pointent sur une toc. [...] par défaut
-- tu met notre nouveau fichier dedans ».
--
-- Une source est l'URL d'une table des matières (`toc.yml`) et la langue des fichiers à
-- en lire (les rôles et skills d'Ossie n'ont qu'une langue ; une TOC en propose
-- plusieurs). Le serveur ne lit une source que quand un administrateur demande
-- « Importer » : rien n'est importé sans être choisi à l'écran.
CREATE TABLE companion_import_sources (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    url        text NOT NULL,
    language   text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_companion_import_source_url CHECK (url ~ '^https://'),
    CONSTRAINT ck_companion_import_source_language
        CHECK (language ~ '^[a-z]{2,3}(-[a-z0-9]{2,8})?$')
);
-- La même TOC peut être lue dans deux langues, pas deux fois dans la même.
CREATE UNIQUE INDEX uq_companion_import_source ON companion_import_sources (url, language);

-- La TOC d'Ossie-studio, en français : présente par défaut, retirable comme les autres.
INSERT INTO companion_import_sources (url, language) VALUES
    ('https://raw.githubusercontent.com/gaelgael5/ossie-studio/main/roles/toc.yml', 'fr-fr');
