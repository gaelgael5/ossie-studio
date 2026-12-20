-- Clés d'API bornées par la personne qui les a émises (ticket M1, recherche de failles du
-- 17/12/2026 ; décisions de Gael du 20/12/2026).
--
-- Une clé ne lit jamais plus que la personne qui l'a émise, avec ses droits actuels ; elle
-- est révoquée quand ce compte est désactivé ou supprimé. Les clés déjà émises par un
-- compte supprimé (`created_by` passé à NULL) ou désactivé ne sont plus reconnues : elles
-- sont révoquées ici, pour que la liste des clés le montre.
UPDATE api_keys k
   SET revoked_at = now(),
       revoked_by = (SELECT u.disabled_by FROM users u WHERE u.id = k.created_by)
 WHERE k.revoked_at IS NULL
   AND (k.created_by IS NULL
        OR EXISTS (SELECT 1 FROM users u WHERE u.id = k.created_by AND u.disabled_at IS NOT NULL));
