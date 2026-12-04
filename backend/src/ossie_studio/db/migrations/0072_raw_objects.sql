-- Objets raw en base, par espace (epic « Raw hors du dépôt de travail », ticket 8f46251b).
-- Raw est un produit dérivé et reproductible (code de la source + manifeste versionné +
-- parseurs) : il quitte le dépôt de travail pour la base, comme ce qui se recalcule
-- (règle « le travail vit dans Git »). Une instance neuve le régénère par recollecte.
--
-- Raw est **par espace**, pas par branche : le raw d'une source est celui de sa dernière
-- collecte, quelle que soit la branche d'où elle a été lancée. Seule la version de la
-- collecte d'avant est gardée (« nouveau / modifié », onglet Changements).

-- La dernière collecte d'une source : quand, depuis quelle tête, par qui, et son compte
-- rendu. Supprimer cette ligne retire tout le raw de la source (cascade).
CREATE TABLE raw_collections (
    space_id      uuid NOT NULL REFERENCES git_spaces (id) ON DELETE CASCADE,
    source_slug   text NOT NULL,
    collected_at  timestamptz NOT NULL DEFAULT now(),
    -- Commit Git de la source collectée ; vide pour une source base de données (la
    -- date de lecture du catalogue est `collected_at`).
    source_head   text NOT NULL DEFAULT '',
    -- Branche de travail d'où la collecte a été lancée (le manifeste lu est le sien).
    branch_slug   text NOT NULL DEFAULT '',
    collected_by  text NOT NULL DEFAULT '',
    -- Compte rendu de la collecte, tel qu'affiché à la personne qui l'a lancée.
    added         integer NOT NULL DEFAULT 0,
    modified      integer NOT NULL DEFAULT 0,
    deleted       integer NOT NULL DEFAULT 0,
    unchanged     integer NOT NULL DEFAULT 0,
    reevaluated   integer NOT NULL DEFAULT 0,
    PRIMARY KEY (space_id, source_slug)
);

-- Un fichier de `raw/` d'une source : un objet (schéma, contrat, document, vue…) ou un
-- index technique de parseur (`manifest-*.yaml`, `docs-index.yaml`…), qui porte les
-- empreintes des fichiers source lus et la version du parseur (collecte incrémentale).
CREATE TABLE raw_objects (
    space_id           uuid NOT NULL,
    source_slug        text NOT NULL,
    -- Chemin relatif à `raw/`, celui d'avant l'epic : les écrans et les pointeurs
    -- (assets, contrats) gardent la même identité. Collation "C" : tri par octets et
    -- recherche par préfixe (`LIKE 'docs/%'`) servie par la clé primaire.
    path               text COLLATE "C" NOT NULL,
    content            text NOT NULL,
    checksum           text NOT NULL,
    -- État depuis la collecte d'avant.
    state              text NOT NULL CHECK (state IN ('new', 'modified', 'unchanged')),
    -- Version de la collecte d'avant : contenu gardé seulement s'il diffère (objet
    -- modifié) ; empreinte vide pour un objet nouveau, égale à `checksum` s'il est
    -- inchangé.
    previous_content   text,
    previous_checksum  text,
    -- La collecte qui a produit le contenu actuel (création ou dernière modification).
    collected_at       timestamptz NOT NULL DEFAULT now(),
    source_head        text NOT NULL DEFAULT '',
    -- Faits du fichier (ce que l'Explorateur, la curation et les listes de l'agent en
    -- lisent, `sources/raw_facts.py`), calculés par la version d'extraction
    -- `facts_version` ; 0 = à calculer (contenu nouveau ou extraction plus récente).
    facts              jsonb,
    facts_version      integer NOT NULL DEFAULT 0,
    PRIMARY KEY (space_id, source_slug, path),
    FOREIGN KEY (space_id, source_slug)
        REFERENCES raw_collections (space_id, source_slug) ON DELETE CASCADE,
    CHECK (
        (state = 'new' AND previous_checksum IS NULL AND previous_content IS NULL)
        OR (state = 'unchanged' AND previous_checksum = checksum AND previous_content IS NULL)
        OR (state = 'modified' AND previous_checksum IS NOT NULL
            AND previous_content IS NOT NULL)
    )
);
