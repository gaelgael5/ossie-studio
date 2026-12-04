-- Page de bienvenue à la première entrée (epic 0b93ce3a « Arrivée des nouveaux comptes »,
-- ticket def81316). Gael, 04/12/2026 : « quand un utilisateur d'un domaine arrive pour la
-- première fois, que voit-il ? » — une page de bienvenue, une seule fois par compte.
--
-- L'état « vue » est rangé en base, pas dans le navigateur : la personne peut changer de
-- poste, et la page ne doit pas revenir (critère du ticket). NULL : pas encore vue.
ALTER TABLE users ADD COLUMN welcome_seen_at timestamptz;

-- Les comptes créés avant cette livraison ne sont pas de nouveaux arrivants : ils ne
-- voient pas la page (critère du ticket). Seuls les comptes créés ensuite naissent à NULL.
UPDATE users SET welcome_seen_at = now();
