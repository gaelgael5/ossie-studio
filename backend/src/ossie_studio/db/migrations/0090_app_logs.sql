-- Copie en base des journaux sortis sur stdout (Gael, 08/12/2026 : « il faut également
-- que les logs soient insérés en base de données dans une table partitionnée.
-- L'activation des logs en base est manuelle par l'administrateur »). Partitionnée par
-- jour : les partitions sont créées par la copie au premier événement du jour, et celles
-- qui ont passé la conservation sont supprimées d'un coup (logsink.py). Activation et
-- conservation : paramètres `logs_to_database` et `logs_retention_days`.
CREATE TABLE app_logs (
    id         bigint GENERATED ALWAYS AS IDENTITY,
    logged_at  timestamptz NOT NULL,
    level      text NOT NULL,
    event      text NOT NULL,
    -- Les autres champs de l'événement, tels qu'écrits sur stdout.
    data       jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (id, logged_at)
) PARTITION BY RANGE (logged_at);

CREATE INDEX ix_app_logs_logged_at ON app_logs (logged_at);
CREATE INDEX ix_app_logs_event ON app_logs (event, logged_at);
