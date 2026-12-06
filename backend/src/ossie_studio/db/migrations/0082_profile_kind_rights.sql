-- Droits par genre d'élément dans un profil (epic 0cbf1a62, ticket e33f145d) : l'affinage
-- des capacités d'un domaine, par type d'objet et par type de relation de la cartographie,
-- puis d'autres genres (ticket 6aee9bd6) sans nouvelle colonne.
--
-- Forme : { "<genre>:<type>" | "<genre>" : ["view", "create", "update", "delete"] }, par
-- exemple { "cartographie-objet:application": ["view", "update"] }. Une liste vide est un
-- réglage (« aucune action ») ; une clé absente suit les capacités du profil, comme avant.
-- La validation est dans le code (`authz/kind_rights.py`) : la liste des genres y vit.
-- Un type supprimé d'un espace laisse sa clé orpheline : ignorée, signalée par l'écran.
ALTER TABLE profiles ADD COLUMN kind_rights jsonb NOT NULL DEFAULT '{}'::jsonb;
