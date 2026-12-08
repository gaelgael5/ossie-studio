-- Couleurs des exports de diagrammes (Gael, 08/12/2026 : « ajoute un paramétrage des
-- couleurs de mermaid pour les exports ; par défaut reprends le thème d'Ossie Studio »).
-- Une ligne par format d'export (« mermaid ») ; seules les couleurs changées y sont : les
-- autres restent celles du thème d'Ossie, défini dans le code. Pas de ligne : le thème
-- d'Ossie tel quel.
CREATE TABLE export_themes (
    format      text PRIMARY KEY,
    colors      jsonb NOT NULL,
    updated_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
