-- Secrets : propriétaire et partage par l'administrateur (ticket 8b109524, epic
-- « Compagnons — lot 2 »). Aucune ligne existante n'est modifiée.
--
-- `owner_id` : la personne à qui appartient le secret. NULL : secret sans propriétaire,
-- réservé à l'administrateur des secrets — c'est le cas de tous les secrets d'avant cette
-- migration (Gael : ne pas casser l'existant). Le compte supprimé emporte ses secrets.
ALTER TABLE secrets ADD COLUMN owner_id uuid REFERENCES users (id) ON DELETE CASCADE;

-- `shared` : le partage avec tout le monde, que seul l'administrateur règle, et sur un
-- secret sans propriétaire seulement.
--   true  : toute personne connectée peut le choisir (jamais voir sa valeur) ;
--   false : réservé à l'administrateur. C'est l'état de tout secret créé désormais, et
--           celui d'un secret dont on retire le partage ;
--   NULL  : secret d'avant cette migration, dont le partage n'a jamais été réglé. Il se
--           comporte comme `false`, à une tolérance près : un import par API qui le cite
--           déjà continue de fonctionner comme avant (`secretstore/access.py`).
-- La colonne est ajoutée sans valeur par défaut (les lignes existantes restent à NULL),
-- puis reçoit son défaut pour les lignes à venir.
ALTER TABLE secrets ADD COLUMN shared boolean;
ALTER TABLE secrets ALTER COLUMN shared SET DEFAULT false;

-- Le secret d'une personne ne se partage pas : il n'est qu'à elle.
ALTER TABLE secrets ADD CONSTRAINT ck_secret_shared_ownerless
    CHECK (owner_id IS NULL OR shared IS NOT TRUE);

-- « Mes secrets » : les secrets d'une personne.
CREATE INDEX ix_secrets_owner ON secrets (owner_id) WHERE owner_id IS NOT NULL;
