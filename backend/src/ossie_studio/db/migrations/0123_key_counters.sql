-- Compteurs des identifiants générés (epic d7de066e, ticket 02199190) : la fonction
-- `sequence("<nom>")` d'une règle de clé tire le numéro suivant du compteur de ce nom.
--
-- Décisions de Gael (10/12/2026) : une table, une ligne par compteur, créée au premier appel
-- d'un nom (« je ne voudrais pas le retrouver avec un create séquence à chaque fois que l'on
-- créé un objet ») ; jamais dans les fichiers de l'espace Git, pour que deux personnes sur
-- deux brouillons ou deux branches ne tirent pas le même numéro. Les compteurs sont propres
-- à un espace, pas à une branche. Un numéro tiré n'est jamais rendu (les trous sont admis) :
-- le tirage est validé seul, hors de toute transaction de la requête qui le demande.
CREATE TABLE key_counters (
    space_id   uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    name       text NOT NULL,
    -- Le dernier numéro tiré : le premier tirage d'un nom rend 1.
    value      bigint NOT NULL CHECK (value > 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, name)
);
