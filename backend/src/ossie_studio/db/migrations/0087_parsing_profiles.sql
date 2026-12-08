-- Profils de parsing (Gael, 08/12/2026 : « Le nombre de parseurs est encore trop grand.
-- Dans les réglages on va ajouter la possibilité de faire des profils de parsing en les
-- regroupant. Un item peut faire partie de plusieurs profils. »). Une source Git choisit
-- un profil et le suit : modifier le profil change les parseurs de toutes ses sources à
-- la collecte suivante (décision de Gael). Un réglage de l'application : en base, pas
-- dans Git — le manifeste de la source ne porte que le slug du profil.
CREATE TABLE parsing_profiles (
    slug        text PRIMARY KEY,
    label       text NOT NULL,
    -- Identifiants des parseurs de code, dans l'ordre choisi ; un parseur peut figurer
    -- dans plusieurs profils.
    parsers     text[] NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_parsing_profile_slug CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    CONSTRAINT ck_parsing_profile_label CHECK (btrim(label) <> ''),
    CONSTRAINT ck_parsing_profile_parsers CHECK (cardinality(parsers) > 0)
);

-- Un premier profil, pour qu'une nouvelle source ait toujours de quoi choisir : tous les
-- parseurs de code, sauf la démo JSON Schema (elle se dispute **/*.schema.json avec le
-- projet SQL Server).
INSERT INTO parsing_profiles (slug, label, parsers) VALUES (
    'tous',
    'Tous les parseurs',
    ARRAY['csharp', 'python', 'typescript', 'kotlin-java', 'sqlserver-projet', 'markdown',
          'openapi', 'graphql', 'wsdl', 'avro', 'plantuml', 'mermaid', 'sfdx', 'apex']
);
