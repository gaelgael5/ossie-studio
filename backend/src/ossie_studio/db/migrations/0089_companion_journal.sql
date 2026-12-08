-- Journal des échanges avec le compagnon (Gael, 08/12/2026 : « je voudrais m'assurer que
-- tu traces tous les appels et logs tous les échanges. Ça permettra d'améliorer
-- l'agent. »). Indépendant de la conversation affichée : « Nouvelle conversation » vide
-- le fil (companion_messages), pas le journal. Lu par les administrateurs seulement ;
-- purgé au-delà de la durée réglée (paramètre companion_journal_days, 90 jours par défaut).
--
-- Une ligne par événement d'un tour (`turn_id`) :
--   user      : le message tel que tapé, le contexte d'écran, les fichiers joints (nom,
--               taille) et le texte complet reçu par le compagnon (`prompt`) ;
--   tool      : un appel d'outil de la surface Ossie (arguments, résultat, durée) ;
--   assistant : la réponse, les outils appelés (forme compacte), l'erreur, la durée du tour.
CREATE TABLE companion_journal (
    id            bigserial PRIMARY KEY,
    turn_id       uuid NOT NULL,
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    companion_id  text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('user', 'tool', 'assistant')),
    content       text NOT NULL DEFAULT '',
    context       jsonb,
    attachments   jsonb NOT NULL DEFAULT '[]',
    prompt        text,
    tool          text,
    arguments     jsonb,
    result        text,
    outcome       text,
    tools         jsonb NOT NULL DEFAULT '[]',
    error         text,
    duration_ms   double precision,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ix_companion_journal_turn ON companion_journal (turn_id, id);
CREATE INDEX ix_companion_journal_created ON companion_journal (created_at);
CREATE INDEX ix_companion_journal_user ON companion_journal (user_id, created_at);
