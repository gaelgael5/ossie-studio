-- Inscription et mot de passe oublié (epic « Inscription », tickets e932a493 et cdd479c6).
--
-- Un lien envoyé par mail porte un jeton ; seule son empreinte (sha256) est rangée,
-- jamais le jeton. `kind` : `signup` (demande d'inscription en attente : email, nom,
-- empreinte du mot de passe, aucun compte avant confirmation) ou `reset`
-- (réinitialisation d'un compte local existant). Usage unique (`used_at`), expirant.
CREATE TABLE account_tokens (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind          text NOT NULL CHECK (kind IN ('signup', 'reset')),
    token_hash    text NOT NULL UNIQUE,
    email         text NOT NULL,
    user_id       uuid REFERENCES users (id) ON DELETE CASCADE,
    display_name  text NOT NULL DEFAULT '',
    password_hash text,
    language      text NOT NULL DEFAULT 'fr',
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    used_at       timestamptz
);

CREATE INDEX account_tokens_email ON account_tokens (kind, lower(email));

-- Les demandes reçues, pour limiter leur nombre par adresse et par adresse IP sur une
-- courte durée (on ne doit pas pouvoir inonder une boîte de mails). Purgées au fil
-- de l'eau.
CREATE TABLE account_requests (
    id         bigserial PRIMARY KEY,
    kind       text NOT NULL,
    email      text NOT NULL,
    ip         text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX account_requests_recent ON account_requests (kind, created_at);

-- Réinitialiser le mot de passe ferme toutes les sessions ouvertes du compte : une
-- session émise avant cet instant n'est plus reconnue (les sessions sont des cookies
-- signés, on ne peut pas les effacer côté serveur).
ALTER TABLE users ADD COLUMN sessions_valid_after timestamptz;

-- L'adresse de l'application pour construire les liens envoyés par mail, quand
-- `public_base_url` n'est pas configurée : celle qu'utilisait l'administrateur,
-- authentifié, en enregistrant le réglage. Jamais l'en-tête Host d'une requête
-- anonyme, qu'un attaquant choisit (lien de réinitialisation détourné).
ALTER TABLE signup_settings ADD COLUMN app_url text NOT NULL DEFAULT '';
