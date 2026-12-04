-- Skills des compagnons (epic « Compagnons — lot 2 », ticket e79a0079). Gael : « Il
-- choisit parmi les publiques (il les coche), et peut faire des propositions à l'admin
-- qui les valide. »
--
-- Une skill suit le format des Agent Skills : le contenu d'un fichier `SKILL.md`, soit
-- un nom, une description et des instructions. Rien d'autre : ni outils, ni fichiers
-- joints, ni droits — ceux du compagnon restent ceux du profil agent choisi par la
-- personne (`companion_links`).
--
-- Un réglage de l'application, pas du travail d'un espace : en base, pas dans Git.
--
-- `status` :
--   public  : au catalogue ; chacun peut la cocher pour son compagnon ;
--   pending : proposée par une personne, en attente de la décision de l'administrateur ;
--   refused : refusée ; son auteur peut la reprendre et la proposer de nouveau.
-- Seule une skill publique est donnée à un compagnon : une proposition n'est utilisable
-- par personne, pas même par son auteur.
--
-- `author_id` : la personne qui a proposé la skill (NULL : créée par l'administrateur, ou
-- compte supprimé). Gardé après validation : l'auteur voit que sa proposition est validée.
-- `owner_id`  : la même personne, tant que la skill n'est qu'une proposition. Le compte
-- supprimé emporte ses propositions ; une skill validée est au catalogue, elle reste.
--
-- `revision` : avance à chaque modification du texte. L'administrateur décide d'une
-- révision précise : une proposition modifiée depuis qu'il l'a lue n'est ni validée ni
-- refusée à son insu.
CREATE TABLE companion_skills (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    description    text NOT NULL,
    instructions   text NOT NULL,
    status         text NOT NULL,
    author_id      uuid REFERENCES users (id) ON DELETE SET NULL,
    owner_id       uuid REFERENCES users (id) ON DELETE CASCADE,
    refusal_reason text NOT NULL DEFAULT '',
    revision       integer NOT NULL DEFAULT 1,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_companion_skill_status CHECK (status IN ('public', 'pending', 'refused')),
    -- Le nom d'une Agent Skill : minuscules, chiffres et tirets simples, 64 caractères au
    -- plus. C'est aussi le nom de son répertoire quand elle est donnée au moteur : la
    -- base garantit qu'il ne peut pas être un chemin.
    CONSTRAINT ck_companion_skill_name
        CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND char_length(name) <= 64),
    CONSTRAINT ck_companion_skill_description CHECK (btrim(description) <> ''),
    CONSTRAINT ck_companion_skill_instructions CHECK (btrim(instructions) <> ''),
    CONSTRAINT ck_companion_skill_owner CHECK ((status = 'public') = (owner_id IS NULL))
);
-- Deux skills publiques n'ont jamais le même nom : c'est la base qui tranche (deux
-- validations simultanées n'en laissent qu'une). Deux propositions peuvent porter le même
-- nom : nul ne voit les propositions des autres, la première validée prend le nom.
CREATE UNIQUE INDEX uq_companion_skill_public_name ON companion_skills (name)
    WHERE status = 'public';
-- « Mes propositions », et celles qui attendent l'administrateur.
CREATE INDEX ix_companion_skills_author ON companion_skills (author_id)
    WHERE author_id IS NOT NULL;
CREATE INDEX ix_companion_skills_owner ON companion_skills (owner_id)
    WHERE owner_id IS NOT NULL;

-- Les skills publiques qu'une personne a cochées pour son compagnon. Une ligne par
-- personne et par skill, et non par compagnon : comme la personnalisation (0076).
--
-- La skill retirée du catalogue disparaît des choix de ceux qui l'avaient cochée
-- (CASCADE) : leur compagnon démarre sans elle, sans erreur.
CREATE TABLE companion_skill_choices (
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    skill_id   uuid NOT NULL REFERENCES companion_skills (id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, skill_id)
);
-- Compter ceux qui ont coché une skill (confirmation de retrait).
CREATE INDEX ix_companion_skill_choices_skill ON companion_skill_choices (skill_id);
