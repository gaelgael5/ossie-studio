-- Adresse publique de l'application réglée sur la page Inscriptions (ticket 8d42cd94,
-- epic « Inscription ») : prioritaire sur PUBLIC_BASE_URL de la configuration, qui
-- reste la valeur par défaut. Vide : la configuration décide.
ALTER TABLE signup_settings ADD COLUMN public_url text NOT NULL DEFAULT '';
