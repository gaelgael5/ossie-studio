-- Le moteur choisi par chaque personne dans le volet du compagnon (epic « Compagnons —
-- lot 3 », ticket 9ab86ed6) : Copilot, ou une connexion de modèles et un modèle. Gael :
-- « pour chacun on doit pouvoir choisir le modèle ». Le choix survit au rechargement de la
-- page et au redémarrage du serveur : en base, une ligne par personne.
--
-- Rien n'y est cru sur parole : à chaque ouverture de session, le serveur revérifie que la
-- connexion existe, qu'une clé est retenue pour la personne et que le modèle est autorisé.
CREATE TABLE companion_choices (
    user_id       uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    -- Identifiant du catalogue des compagnons (`companions/catalog.py`).
    companion_id  text NOT NULL,
    -- Connexion supprimée : le choix reste, sans connexion, et le volet demande de choisir
    -- (pas d'échec silencieux, critère du ticket).
    connection_id uuid REFERENCES companion_connections (id) ON DELETE SET NULL,
    -- Nom du modèle tel que la connexion l'annonce ; vide pour Copilot.
    model         text NOT NULL DEFAULT '',
    updated_at    timestamptz NOT NULL DEFAULT now()
);
