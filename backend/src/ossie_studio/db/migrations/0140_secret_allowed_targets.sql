-- Les cibles autorisées d'un secret partagé : là seulement où il peut partir.
--
-- Un secret sans propriétaire partagé par l'administrateur pouvait être choisi par toute
-- personne connectée, puis envoyé à l'adresse qu'elle saisissait (une connexion vers un
-- hôte à elle recevait le jeton). Désormais, un secret partagé ne part que vers une de
-- ses cibles : l'origine d'une adresse http(s) (`https://hôte[:port]`) ou `hôte:port`
-- d'une base. La règle vit dans `secretstore/targets.py`.
--
--   NULL : secret d'avant cette migration, dont les cibles n'ont jamais été posées. Le
--          démarrage les calcule une fois, d'après les usages en place du secret
--          (`secretstore/usage_targets.py`), puis la colonne n'est plus jamais NULL ;
--   '{}' : aucune cible. C'est l'état de tout secret créé désormais : partagé, il n'est
--          utilisable par personne tant que l'administrateur n'a pas posé une cible.
--
-- Le calcul n'est pas fait ici : la forme d'une cible (schéma et hôte en minuscules, port
-- par défaut omis, port par défaut de chaque moteur de base) doit être exactement celle
-- que le serveur compare à chaque envoi, et les imports par API citent leur secret dans
-- les fichiers des branches, que seul le serveur lit.
ALTER TABLE secrets ADD COLUMN allowed_targets text[];
ALTER TABLE secrets ALTER COLUMN allowed_targets SET DEFAULT '{}';
