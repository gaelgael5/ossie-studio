-- Plus aucun secret ne se partage, et les cibles autorisées disparaissent (epic 20eafba0,
-- ticket b8e6820c). Décision de Gael (18/12/2026) : après la bascule vers les connexions
-- d'espace, un secret ne part plus que vers l'adresse de la connexion qui le contient.
-- Partager un secret ne sert plus à rien, et les cibles (migration 0140) font double emploi
-- avec l'adresse de la connexion.
--
-- Il reste trois sortes de secrets : celui d'une personne (`owner_id`), choisi par elle
-- seule ; celui d'une connexion d'espace (`space_id`), qui n'est qu'à elle ; celui de
-- l'application (ni l'un ni l'autre), choisi par l'administrateur de l'instance seul.
--
-- Un secret partagé jusqu'ici redevient un simple secret de l'application. Les contraintes
-- de 0075 et 0141 qui citaient le partage tombent ; celle de 0141 est reposée sans lui :
-- le secret d'une connexion d'espace n'a toujours pas de propriétaire.
ALTER TABLE secrets DROP CONSTRAINT ck_secret_shared_ownerless;
ALTER TABLE secrets DROP CONSTRAINT ck_secret_space_ownerless;
ALTER TABLE secrets DROP COLUMN shared;
ALTER TABLE secrets DROP COLUMN allowed_targets;
ALTER TABLE secrets ADD CONSTRAINT ck_secret_space_ownerless
    CHECK (space_id IS NULL OR owner_id IS NULL);
