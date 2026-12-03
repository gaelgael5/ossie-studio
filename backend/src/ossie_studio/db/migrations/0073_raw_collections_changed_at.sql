-- Date du dernier changement du raw d'une source (epic « Raw hors du dépôt de travail »,
-- ticket 8e38a05e). `collected_at` ne bouge qu'à une collecte ; or exclure un répertoire
-- retire aussi tout de suite des objets raw, hors collecte (`db_prune_raw`). Les caches
-- calculés sur raw (Explorateur, catalogue des contrats) prennent pour clé l'empreinte
-- `db_raw_digest` : elle se fonde désormais sur `changed_at`, que la collecte et le
-- retrait hors collecte font avancer tous les deux.
ALTER TABLE raw_collections ADD COLUMN changed_at timestamptz NOT NULL DEFAULT now();
UPDATE raw_collections SET changed_at = collected_at;
