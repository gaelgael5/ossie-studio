-- Adresse à laquelle le jeton de flux d'une surveillance a été confié (ticket e88b2f7b).
-- Le flux suit sa connexion : modifier l'adresse de la connexion elle-même enverrait le
-- jeton à la nouvelle adresse sans que personne l'ait choisi pour elle. Le jeton n'est
-- envoyé que si l'adresse actuelle de la connexion est celle-ci (barre finale près) ;
-- sinon il est retiré, à ressaisir (`watch_feed_token_missing`).
-- Retenue en clair plutôt qu'en empreinte : une adresse de forge n'est pas un secret, et
-- elle se compare à la barre finale près comme le fait 381fa462.
-- NULL : aucun jeton de flux (GitHub, Azure DevOps, ou réglage sans jeton).
-- `IF NOT EXISTS` et `feed_url IS NULL` : rejouable sans effet (le test la rejoue).
ALTER TABLE branch_watches ADD COLUMN IF NOT EXISTS feed_url text;

-- Flux existants : l'adresse actuelle de leur connexion, celle où part déjà le jeton.
-- Source : la connexion relevée dans son manifeste (slug unique, 0092).
UPDATE branch_watches w
   SET feed_url = c.url
  FROM connections c
 WHERE w.kind = 'source'
   AND w.feed_secret_slug IS NOT NULL
   AND w.feed_url IS NULL
   AND c.slug = w.connection_slug;

-- Espace : la connexion de l'espace, relue à chaque vérification (`connection_slug` n'y
-- sert qu'à l'affichage).
UPDATE branch_watches w
   SET feed_url = c.url
  FROM git_spaces s
  JOIN connections c ON c.id = s.connection_id
 WHERE w.kind = 'space'
   AND w.feed_secret_slug IS NOT NULL
   AND w.feed_url IS NULL
   AND s.id = w.space_id;
