-- Message jamais envoyé au moteur (ticket b44dd67c, second tour de revue de Gael le
-- 11/12/2026) : retiré de la file, refusé avant son tour, ou abandonné avant d'atteindre
-- le moteur. Montré dans la conversation avec son erreur, mais jamais rejoué au moteur en
-- tête d'une session neuve. Un code d'erreur ne suffit pas à le reconnaître : le même
-- (fournisseur indisponible…) peut finir un tour réellement envoyé. Les messages d'avant
-- restent rejoués comme avant.
ALTER TABLE companion_messages ADD COLUMN unsent boolean NOT NULL DEFAULT false;
