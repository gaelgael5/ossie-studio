-- Une adresse désigne le même compte quelle que soit la casse (ticket 75931cee).
-- `users.email` était unique à la casse près seulement dans le code (une lecture avant
-- l'écriture) : « Jean.Dupont@exemple.fr » et « jean.dupont@exemple.fr » pouvaient
-- devenir deux comptes. L'unicité est maintenant tranchée par la base, sur la même
-- expression que les lectures (`users/emails.py`) : lower(email).
--
-- La contrainte UNIQUE (email) de 0001 reste : `ON CONFLICT (email)` s'appuie sur elle.
--
-- Des comptes qui ne diffèrent que par la casse peuvent déjà exister. La migration ne
-- les fusionne pas (droits, brouillons, secrets et identités OIDC seraient mélangés) et
-- n'échoue pas (l'application ne démarrerait plus) : elle s'abstient. Le démarrage les
-- nomme alors dans le journal (`users_email_case_duplicates`) et crée l'index dès qu'ils
-- sont résolus (`db_ensure_email_unique_index`) — leur sort est une décision de Gael.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM users GROUP BY lower(email) HAVING count(*) > 1) THEN
        RAISE WARNING 'users : des adresses ne diffèrent que par la casse, index uq_users_email_lower non créé';
    ELSE
        CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));
    END IF;
END
$$;
