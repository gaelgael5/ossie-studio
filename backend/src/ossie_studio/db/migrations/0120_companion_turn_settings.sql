-- Deux réglages de conversation par compagnon, dans son back-office (ticket b44dd67c,
-- retours de Gael du 11/12/2026 : « paramétrages dans le compagnon ») :
--
-- - `turn_idle_minutes` : un tour qui ne reçoit plus aucune activité (fragment de texte,
--   appel ou résultat d'outil, outil d'Ossie encore en cours) pendant ce délai se termine
--   en erreur (`companion_turn_stalled`), et la file d'attente repart. Pas une durée
--   totale : un long travail actif n'est jamais coupé.
-- - `queue_max` : messages en attente au plus par personne, en plus du tour en cours ;
--   au-delà, l'envoi est refusé (`companion_queue_full`).
--
-- Un compagnon déjà réglé prend les valeurs par défaut (10 minutes, 3 messages) par la
-- valeur par défaut des colonnes ; un compagnon sans ligne les reçoit du code
-- (`companions/settings.py`). Bornes répétées ici pour qu'aucune écriture ne les passe.
ALTER TABLE companion_settings
    ADD COLUMN turn_idle_minutes integer NOT NULL DEFAULT 10
        CHECK (turn_idle_minutes BETWEEN 1 AND 60),
    ADD COLUMN queue_max integer NOT NULL DEFAULT 3
        CHECK (queue_max BETWEEN 1 AND 10);
