-- Lien public d'un contrat (ticket docflow a5207031, epic « Diffuser un contrat — PDF et
-- lien public ») : une adresse, impossible à deviner, que toute personne qui l'a ouvre
-- sans compte.
--
-- Un lien par contrat, attaché à sa clé (unique parmi les contrats de l'espace), jamais à
-- son domaine ni au nom de ses fichiers : un contrat change de domaine sans casser son lien.
-- Le secret n'est jamais écrit dans le dépôt Git (lisible par d'autres personnes que celles
-- qui ont le droit de diffuser) :
-- - `secret_hash` : son empreinte SHA-256, par laquelle la page publique retrouve le lien ;
-- - `secret_encrypted` : le secret chiffré par la clé maître, pour que la fiche le recopie.
-- Désactiver pose `revoked_at` ; la ligne reste (qui a diffusé, quand). Réactiver crée une
-- nouvelle ligne, donc une nouvelle adresse : un lien coupé parce qu'il a fuité ne revit
-- jamais (décision de Gael, 9 décembre 2026).
CREATE TABLE contract_public_links (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    contract_key text NOT NULL,
    secret_hash bytea NOT NULL UNIQUE,
    secret_encrypted bytea NOT NULL,
    created_by uuid REFERENCES users (id) ON DELETE SET NULL,
    created_by_label text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_by uuid REFERENCES users (id) ON DELETE SET NULL,
    revoked_at timestamptz
);

-- Au plus un lien actif par contrat (la clé se compare sans la casse, comme le nom du
-- manifeste qui la porte).
CREATE UNIQUE INDEX uq_contract_public_link_active
    ON contract_public_links (space_id, lower(contract_key))
    WHERE revoked_at IS NULL;
