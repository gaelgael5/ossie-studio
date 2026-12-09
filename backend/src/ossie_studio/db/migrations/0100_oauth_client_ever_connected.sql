-- Ménage des clients OAuth enregistrés dynamiquement (décision de Gael, ticket docflow
-- 9685c84c) : un client qui n'a jamais abouti à une connexion est supprimé au bout de
-- 30 jours ; un client qui a déjà abouti à une connexion est gardé, même quand cette
-- connexion a été révoquée puis purgée (il peut revenir avec son client_id). La
-- connexion disparaissant 24 h après sa révocation, la trace doit vivre sur le client.
--
-- ever_connected : vrai dès qu'un code a été échangé contre des jetons ; faux pour un
-- client enregistré après cette migration qui n'y est jamais arrivé ; NUL pour un client
-- d'avant cette migration sans connexion encore en base — indiscernable d'un client dont
-- la connexion a déjà été purgée. Lecture prudente : NUL n'est jamais purgé (une
-- suppression est irréversible et oblige le client à se réenregistrer).
ALTER TABLE oauth_clients ADD COLUMN ever_connected boolean;

UPDATE oauth_clients c SET ever_connected = true
WHERE EXISTS (SELECT 1 FROM oauth_connections oc WHERE oc.client_id = c.client_id);

ALTER TABLE oauth_clients ALTER COLUMN ever_connected SET DEFAULT false;
