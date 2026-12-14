# Conventions — imports de fichiers (référentiels et cartographie)

Module commun : `backend/src/ossie_studio/imports/` (déclaration, lecture, JSLT,
essai, compte rendu, journal), routes communes `api/import_routes.py`. Une **cible**
apporte ce qui dépend du domaine : un référentiel (`referentiels/import_target.py`),
un type de cartographie (`cartographie/import_target.py`). À l'écran seulement : une
clé d'API n'importe rien ; tout s'écrit dans le brouillon de la personne.

## Les fichiers d'un import

Dans le dossier d'imports de la cible (`referentiels/<nom>/imports/`,
`cartographie/imports/<slug du type>/`) :

| Fichier | Contenu |
|---|---|
| `<slug>.yaml` | la déclaration : libellé, format (csv, json, xlsx, rest, graphql), lecture (séparateur, encodage, en-tête, feuille), correspondances colonne → propriété, **stratégie de suppression** (`deletion`), contrat d'import lu (`contract`, formats d'API), identifiants de dédoublonnage (`dedup`, cartographie) |
| `<slug>.jslt` | le template JSLT : une ligne du fichier → un élément |
| `<slug>.exemple.<format>` | le fichier d'exemple |
| `<slug>.provenance.yaml` | tenu par l'import : `created`, les clés des éléments qu'il a créés |

## Contrats d'import (ticket 7b164d3f, epic « Imports par API »)

Gael : « il ne faut pas le mettre avec les autres contrats ». Les contrats des API lues
par les imports (OpenAPI 3.x ou Swagger 2.0, GraphQL SDL ou introspection) vivent dans
un répertoire dédié, jamais dans `contrats/` (espace Contrats), raw ou l'index des
contrats exposés. Module `imports/contracts.py`, routes `api/import_contracts.py`, page
« Connecteurs Imports » du menu Réglages.

```
contrats-imports/<clé en minuscules>/     ← proposition, en attente de validation
  contrat.yaml                            ← clé, nom, format (openapi | graphql), versions
  versions/<version>.<ext>                ← fichiers déposés, tels quels
```

Le chemin et le nom du manifeste tiennent dans une seule constante (`MANIFEST_LAYOUT`).
Un import cite son contrat par sa clé : `contract: <CLÉ>` dans `<slug>.yaml`
(`ImportDeclaration.contract`, rempli par les formats d'API). La page compte les imports
qui citent chaque contrat (référentiels et types de la cartographie) et refuse la
suppression d'un contrat cité, en nommant ces imports. Droits : `referentiels:write` ou
`cartographie:write` pour écrire (une seule suffit), `…:read` pour lire.

## Format « API REST » (ticket cca4fc61, epic « Imports par API »)

Gael : « le fichier d'exemple est remplacé par une liste de sélection dans laquelle on peut
choisir un contrat […] À côté du choix du contrat, on choisit le secret […] En dessous
apparaît un JSON de requêtage […] l'équivalent d'appel REST, un curl. On va utiliser le
package urban-http pour faire les appels. »

Format `rest` d'une déclaration. Modules `imports/rest_request.py` (la requête JSON) et
`imports/rest.py` (l'appel, les opérations d'un contrat) ; routes `PUT …/{slug}/rest`,
`POST …/{slug}/rest/tester`, `GET …/contrats-imports/{clé}/operations`.

```yaml
label: Pays depuis l'API
format: rest
contract: CTR-PAYS          # clé d'un contrat d'import OpenAPI
operation: GET /pays        # opération choisie dans le contrat
secret: jeton-pays          # RÉFÉRENCE du secret (slug), jamais sa valeur
request:                    # la requête, forme du modèle d'urban-http
  method: GET
  url: https://api.exemple.fr/v1/pays
  query: [[limit, '20']]
  headers: [[Accept, application/json]]
  options: {timeout_ms: 30000}
```

- **Requête JSON** : `method`, `url` (http ou https), `query` et `headers` en paires
  `[nom, valeur]` (un objet est aussi lu), `body` (texte, ou JSON envoyé en JSON),
  `options.timeout_ms` (120 s au plus). Les autres options d'urban-http sont refusées
  (certificat, netrc, proxy, socket… lisent des fichiers du serveur ou détournent l'appel),
  l'en-tête `Authorization` aussi : l'authentification vient du secret.
- **Opérations** : `openapi_to_curl` d'urban-http sur la dernière version disponible du
  contrat, relu par `parse_curl` ; la requête est préremplie avec les paramètres d'exemple.
- **Secret** : quatre catégories, portées par `AuthSpec` d'urban-http (`rest.SECRET_AUTH`) :
  `api_token` (jeton, `Authorization: Bearer`), `api_basic` (identifiant et mot de passe,
  `Authorization: Basic`), `api_key` (clé d'API, en-tête ou paramètre) et
  `api_oauth2_client` (client OAuth2, client credentials) ; ces deux dernières ont des
  réglages non secrets dans la déclaration (`auth`), voir « Clé d'API et client OAuth2 »
  plus bas. Les autres catégories (jetons de forge, mots de passe de base, Listmonk,
  OIDC…) sont refusées (`import_rest_secret_unsupported`) : envoyées à une adresse
  choisie dans un import, elles y seraient divulguées. Secret supprimé :
  `import_rest_secret_missing`, aucun appel ne part.
- **À qui est le secret** (ticket 8b109524, `secretstore/access.py`) : l'import est fait
  **au nom de la personne** qui le règle ou le lance. Elle y choisit un de ses secrets
  (« Mes secrets »), un secret partagé par l'administrateur ou, si elle administre les
  secrets, un secret sans propriétaire ; « + » lui crée un secret à elle. Le secret est
  vérifié pour elle à chaque appel (Tester, essai, import) : le secret d'un autre, ou un
  secret dont le partage a été retiré, répond comme un secret supprimé
  (`import_rest_secret_missing`, `secret_missing` dans le détail de l'import), sans rien
  dire de plus. Plus de tolérance (décision de Gael, ticket 1491e6ba) : un secret d'avant
  le ticket 8b109524, dont le partage n'a jamais été réglé, ne sert plus que
  l'administrateur des secrets. L'import qui le cite répond, pour l'appel enregistré
  (même origine et mêmes réglages d'authentification que la déclaration),
  `import_rest_secret_unshared` (409, `secret_unshared` dans le détail) : faire régler le
  partage par l'administrateur. Ces secrets sont nommés au journal au démarrage
  (`secrets_sharing_unsettled`) et marqués « Partage à régler » sur la page Secrets ;
  chaque refus nomme l'import (`import_secret_sharing_unsettled`). Vers une autre
  destination, la personne doit pouvoir choisir le secret (sinon `import_rest_secret_missing`).
- **Droit exigé** (décision de Gael, tickets 1491e6ba et 5172f09c) : « Tester », l'essai et
  le compte rendu d'erreurs se font avec le droit de lecture pour la requête enregistrée
  (sans corps, ou renvoyée telle quelle) ; une requête modifiée (requête, secret, réglages
  d'authentification, pagination) exige le droit d'écriture de la cible, sinon
  `import_api_call_write_required` (403), avant tout appel.
- **L'appel part toujours du serveur** : Tester, essai (`…/essai`) et import (`…/import`
  sans fichier) refont l'appel ; la réponse JSON passe par le template comme un fichier
  JSON. urban-http prépare la requête ; l'envoi est fait par `imports/api_send.py` (ticket
  5172f09c) : **adresses publiques seulement** (le nom est résolu par le serveur, toutes
  ses adresses doivent être publiques, la connexion part vers l'adresse vérifiée ; cela
  vaut pour chaque page et pour l'adresse du jeton OAuth2), aucune redirection suivie
  (`Authorization` partirait vers l'hôte cible), réponse bornée pendant la lecture,
  `timeout_ms` pour l'appel entier, pas de mandataire de l'environnement, ni identifiant
  ni mot de passe dans l'adresse. Une API sur un réseau privé n'est pas appelée
  (`import_api_address_forbidden`, 422), sauf si l'administrateur d'Ossie l'admet.
- **Adresses internes admises** (décision de Gael du 11/12/2026, ticket 5172f09c) :
  Réglages > Paramètres, « Imports par API vers une API interne » (`settings:write`,
  `PUT /api/import-api-hosts`, réglage global `import_api_internal_hosts`, journalisé).
  Liste vide par défaut : la règle stricte ci-dessus. Une entrée par ligne, au plus 100 :
  un nom d'hôte exact (sans joker) ou une adresse ou plage privée (10/8, 172.16/12,
  192.168/16, 100.64/10, fc00::/7). La boucle locale, le lien local (dont les
  métadonnées 169.254.169.254), les adresses publiques et les noms faits de chiffres sont
  refusés à l'écriture (`import_api_hosts_invalid`, 422, entrées nommées). À l'appel,
  **chaque** adresse résolue doit être publique ou admise (le nom listé, ou une plage qui
  la contient) **et** dans une plage privée ; la connexion part vers l'adresse vérifiée,
  les redirections ne sont toujours pas suivies, et l'adresse du jeton OAuth2 passe par la
  même règle (l'API admise n'admet pas son jeton). La liste ne vaut que pour les imports
  par API (`imports/internal_hosts.py`, passée par `api_send.admitting`) : la garde des
  MCP supplémentaires reste stricte.
  Échecs nommés (502) : `import_rest_status` (statut, motif, extrait), `import_rest_not_json`,
  `import_rest_timeout`, `import_rest_unreachable` (cause) ; rien n'est importé ni journalisé.
- **Le secret ne sort jamais** : la déclaration porte son slug ; toute occurrence de sa
  valeur dans une réponse (une API qui renvoie les en-têtes reçus) est remplacée par `***`
  avant l'aperçu, l'essai, l'import et les messages ; le journal nomme l'appel (méthode et
  adresse sans paramètres) ; les logs donnent méthode, hôte, chemin, statut et durée.
- **Écran** : la réponse de « Tester » remplit l'aperçu (fichier d'exemple en attente,
  `<slug>.exemple.json` à l'enregistrement) ; le curl équivalent est calculé dans le
  navigateur à chaque frappe, le secret y est écrit `***`. La requête est vérifiée comme
  par le serveur (`frontend/src/imports/restRequest.ts`) : mal formée, l'erreur s'affiche
  sous le champ et « Tester », l'essai, l'import et « Enregistrer » attendent. « Importer
  depuis l'API » remplace les deux imports de fichier.
- **Pagination** : réglage `pagination` à côté de la requête (numéro de page, décalage,
  curseur, en-tête `Link`) ; voir « Pagination des imports par API » plus bas. Sans
  réglage : un appel, une réponse.
- **Chemin des éléments** (`pagination.items`, réglable même sans pagination) : renseigné,
  il désigne les enregistrements, un par élément du tableau désigné (`{"items": [...]}` et
  `items` : un enregistrement par élément d'`items`) ; vide : la réponse telle quelle (un
  tableau à la racine donne un enregistrement par élément, un objet en donne un seul).
  Voir « Le chemin des éléments désigne les enregistrements » plus bas.

## Format « GraphQL » (ticket 28032759, epic « Imports par API »)

Gael : « Une fois qu'on a fait ça on implémente également pour faire un appel GraphQL. »
Reprend le format « API REST » sans le copier : mêmes règles de sécurité, même appel
(urban-http), même écran (secret, curl, « Tester » : `frontend/src/imports/ApiSourceParts.tsx`).

Format `graphql` d'une déclaration. Modules `imports/graphql_request.py` (la requête :
adresse, requête GraphQL, variables) et `imports/graphql_api.py` (le contrat, la
vérification, l'appel) ; le schéma d'un contrat se construit par
`parsers/graphql.executable_schema` (graphql-core). Routes `PUT …/{slug}/graphql`,
`POST …/{slug}/graphql/tester`, `POST …/{slug}/graphql/verification` ; `GET
…/contrats-imports/{clé}/operations` rend, pour un contrat GraphQL, les champs racine de
`Query`.

```yaml
label: Pays depuis GraphQL
format: graphql
contract: CTR-GQL           # clé d'un contrat d'import GraphQL (SDL ou introspection)
operation: pays             # champ racine de Query choisi dans le contrat
secret: jeton-pays          # RÉFÉRENCE du secret (slug), jamais sa valeur
request:
  url: https://api.exemple.fr/graphql   # un contrat GraphQL ne porte pas l'adresse
  query: |
    query($limite: Int) {
      pays(limite: $limite) {
        code
        nom
      }
    }
  variables: {limite: 20}
  headers: [[X-Tenant, demo]]   # facultatif ; jamais Authorization
  options: {timeout_ms: 30000}
```

- **L'appel** : un `POST` JSON de corps `{"query": …, "variables": …}` et
  `Accept: application/json` (`graphql_api.to_rest`), envoyé par l'appel REST
  (`rest.send`). **urban-http n'a pas eu à évoluer** : c'est la forme qu'il construit
  lui-même pour le mode `graphql` de Postman. Les règles du format REST valent donc
  telles quelles :
  - secrets `api_token`, `api_basic`, `api_key` et `api_oauth2_client` seulement, avec
    les mêmes réglages `auth` (voir « Clé d'API et client OAuth2 » plus bas) ;
  - en-tête `Authorization` refusé (`import_rest_authorization_header`) ;
  - pas de redirection suivie ;
  - seule option : `options.timeout_ms`, 120 s au plus ;
  - réponse plafonnée (`import_rest_too_large`) ;
  - secret masqué (`***`) dans le curl, la réponse, les messages, le journal et les logs
    (log `import_rest_call`) ;
  - l'appel part toujours du serveur.
- **Requête** : une seule opération (`import_graphql_single_operation`), de type `query`
  seulement : un import ne fait que lire (`import_graphql_query_only`). La syntaxe est
  vérifiée à la lecture (`import_graphql_syntax`, avec ligne et colonne), à
  l'enregistrement compris. Les variables sont un objet JSON.
- **Contrat** : choisir un champ racine de `Query` préremplit la requête : arguments
  obligatoires en variables avec des valeurs d'exemple, champs scalaires du type rendu.
  Le contrat doit être GraphQL (`import_graphql_contract_not_graphql`) ; s'il ne se
  construit pas, `import_graphql_contract_invalid` et l'appel ne part pas.
- **Vérification avant l'appel** (`graphql_api.request_errors`) : `validate` de
  graphql-core (champ inconnu, argument manquant…), puis les variables par rapport à leurs
  types déclarés. Elle a lieu à « Tester », à l'essai et à l'import : en cas d'erreur,
  `import_graphql_invalid` (422) liste les erreurs et **aucun appel ne part**.
  `…/graphql/verification` donne ces erreurs sans appel (`{"checked", "errors"}`) ;
  l'écran les affiche sous la requête, avec leur ligne et leur colonne, et « Tester »,
  l'essai et l'import attendent. L'enregistrement reste possible, car le contrat peut
  changer après coup.
- **Réponse** : une réponse qui porte `errors` est refusée (`import_graphql_errors`, 502,
  avec le statut, le nombre d'erreurs et leurs messages), même avec un `data` partiel ou
  un statut hors 2xx : **rien n'est importé ni journalisé**. Sans `data` ni `errors` :
  `import_graphql_not_graphql`. Autres statuts : `import_rest_status`.
- **Ce que l'aperçu reçoit** (`graphql_api.content_of`) : le contenu de `data`. Avec un
  seul champ racine, sa valeur (une liste donne une ligne par élément ; `null` ne donne
  aucune ligne). Avec plusieurs champs, `data` tel quel (une seule ligne). **Avec un
  chemin des éléments** (`pagination.items`, lu dans `data` : `pays.nodes`), le tableau
  qu'il désigne, un enregistrement par élément : il prend le pas sur cette règle, avec ou
  sans pagination. Sans chemin, la règle reste telle quelle.
- **Pagination** : connexion Relay (`pageInfo.endCursor` passé en variable) ; voir
  « Pagination des imports par API » plus bas. `graphql_api.fetch_page(request, auth)`
  fait **un** appel et rend une page (`Page` : l'échange brut, `data` masquée et `data`
  brute, d'où se lit le curseur).
- **Écran** : contrat (GraphQL seulement), secret, champ de Query, adresse, requête,
  variables, curl (`POST`, secret `***`) et « Tester », dont la réponse remplit l'aperçu
  comme pour REST. La requête affichée part en vérification un instant après la frappe.
  Formulaires et corps de l'essai, de l'import et d'`erreurs.csv` : le champ `rest`, commun
  aux formats d'API.

## Pagination des imports par API (ticket 1d19915c, epic « Imports par API »)

Gael : « gère la pagination dès le début ». Une API qui renvoie ses résultats par pages
est lue page après page ; **toutes les pages sont importées comme une seule réponse**.
Modules `imports/pagination.py` (le réglage, sans appel) et `imports/api_pages.py` (**une
seule boucle**, `_collect`, pour REST et GraphQL : seuls diffèrent les pas qui trouvent la
page suivante, `_rest_step` et `_relay_step`). Écran : `frontend/src/imports/apiPagination.ts`
(vérification, document, requête de la première page) et `ApiPagination.tsx` (le réglage,
sous la requête).

```yaml
pagination:              # absent : « Aucune », un appel, une réponse (comme avant)
  mode: page             # none | page | offset | cursor | link (rest) ; none | relay (graphql)
  items: data.results    # chemin des éléments : les enregistrements, cumulés de page en page ;
                         # vide : la réponse elle-même (REST paginé : elle doit être le tableau)
  param: page            # page, offset, cursor : le paramètre envoyé
  first: 1               # page : première valeur, 0 ou 1
  size_param: per_page   # page : facultatifs, les deux ou aucun ; offset : obligatoires
  size: 50               # 10 000 au plus
  cursor: meta.next      # cursor : chemin du curseur suivant dans la réponse
  page_info: pays.pageInfo  # relay : chemin de pageInfo dans data
  variable: after        # relay : la variable qui reçoit endCursor (déclarée par la requête)
  max_pages: 100         # 1 000 au plus ; l'atteindre avec une page suivante est une erreur
```

Sans pagination, avec un chemin des éléments : `pagination: {mode: none, items: …}`, seule
clé gardée de ce mode ; sans chemin, rien n'est écrit (comme avant). Une déclaration écrite
avant se lit telle quelle, sans migration.

La déclaration n'écrit que les clés du mode (`pagination_document`). Chemins JSON : notation
pointée, un `$.` en tête toléré, un nombre désigne un rang de tableau. Un réglage mal formé
est refusé à l'enregistrement et aux appels (`import_api_pagination_invalid`, avec le champ) ;
l'écran le vérifie de même : erreur sous le réglage, « Tester », l'essai, l'import et
« Enregistrer » attendent.

- **Modes** :
  - `page` : `param` vaut `first`, puis `first + 1`… ;
  - `offset` : `param` vaut 0, puis le nombre d'éléments déjà lus ; `size_param` = `size` ;
  - `cursor` : le curseur lu au chemin `cursor` repart dans `param` ;
  - `link` : l'adresse `rel="next"` de l'en-tête `Link` (RFC 8288, adresse relative
    résolue) ; lu dans `HttpResponse.headers` d'urban-http, **qui n'a pas eu à évoluer** ;
  - `relay` : `hasNextPage` vrai, et `endCursor` passé dans `$variable`. La requête doit
    déclarer la variable (`query($after: String)`), sinon refus avant tout appel
    (`import_api_relay_variable`).
  - Le paramètre de page est posé dans `query` (à sa place s'il y est, ajouté sinon) et
    retiré de l'adresse s'il y était écrit.
- **Cumul** : les éléments de chaque page sont mis bout à bout dans **une seule
  réponse**, le tableau du chemin des éléments ; il passe au template comme un fichier
  JSON dont la racine est un tableau, un enregistrement par élément (voir plus bas) : le
  template écrit sur une page reste inchangé. GraphQL : le chemin se lit dans `data`.
- **Arrêt** : plus de page suivante (pas de curseur, pas de `rel="next"`, `hasNextPage`
  faux), une page vide, ou une page plus courte que `size` (`page`, `offset`).
- **Erreurs : rien n'est importé ni journalisé**, l'aperçu garde son contenu :
  - `import_api_too_many_pages` : limite atteinte avec une page suivante annoncée (pages
    lues, limite) ;
  - `import_api_page_failed` : une page après la première en erreur (statut, délai, JSON
    invalide, réponse trop lourde, hôte injoignable…) ; le message donne son numéro et le
    message de l'erreur d'appel, dont le code est dans `page_error` et les paramètres à
    côté (`Page {{page}} : $t(errors.{{page_error}})`) ;
  - `import_api_pagination_loop` : un curseur (ou une adresse suivante) identique à celui
    de la page qui vient d'être lue ;
  - `import_api_items_missing`, `import_api_items_not_list` : le chemin des éléments
    absent, ou pas un tableau (à Tester comme à l'essai et à l'import, avec ou sans
    pagination ; sans pagination, la page est la 1) ;
  - `import_api_cursor_invalid`, `import_api_page_info_missing` : curseur ni texte ni
    nombre, `pageInfo` introuvable ;
  - `import_api_total_too_large` : les pages dépassent 50 Mo au total (cinq fois la limite
    d'une page, `api_pages.MAX_TOTAL_BYTES`) ; les limites de taille et de délai valent
    aussi par page.
- **Sécurité** : le secret part à chaque page, et seulement vers la même origine (schéma,
  hôte, port) que la requête écrite. Une adresse `rel="next"` qui mène ailleurs est
  refusée **avant tout appel vers elle** (`import_api_next_foreign`, avec schéma, hôte et
  port). Un curseur ou une adresse suivante qui contient le jeton repart tel quel vers le
  même hôte, mais n'est montré que masqué (`***`) : réponse, page suivante de « Tester »,
  messages, logs (chemin masqué dans le log `import_rest_call`).
- **Tester** n'appelle que la première page (`only_first`) : ses éléments remplissent
  l'aperçu, un enregistrement par élément, et la ligne de statut dit « Page suivante
  trouvée : … » (numéro, décalage, curseur ou adresse, masqués) ou « Une seule page. ».
  Le chemin des éléments y est déjà vérifié.
- **Curl** : celui de la première page (numéro de page ou décalage posés, taille
  demandée), précédé d'une ligne `# Pagination : …` qui dit le mode.
- **Journal** : une exécution paginée note le nombre de pages lues (`pages` du détail),
  que la page de l'exécution affiche (« Pages lues »).

### Le chemin des éléments désigne les enregistrements (décision de Gael, 3 décembre 2026)

Le moteur lit une réponse JSON comme un fichier (`engine.read_example`) : un tableau à la
racine donne un enregistrement par élément, un objet en donne **un seul**. Une liste
imbriquée (`{"items": [...], "meta": …}`, toujours le cas en `cursor` et en `relay`)
s'importait donc en un seul enregistrement. Gael : le chemin des éléments sert aussi de
chemin des enregistrements, toujours.

- **Renseigné** (avec ou sans pagination, REST comme GraphQL) : la réponse rendue par
  `api_pages._collect` est le tableau qu'il désigne, cumulé de page en page (Tester :
  celui de la première page). Elle passe par la lecture d'un fichier JSON dont la racine
  est un tableau, **sans autre chemin de lecture** : Tester (son `count` et l'aperçu de sa
  réponse), l'essai, l'import et `erreurs.csv` voient un enregistrement par élément, et le
  template reçoit chaque élément. Le reste de la réponse (`meta`, `pageInfo`, `total`) ne
  passe pas au template.
- **GraphQL** : le chemin se lit dans `data` (`pays.nodes`) et prend le pas sur la règle
  « un seul champ racine → sa valeur » (`content_of`), qui reste telle quelle sans chemin.
- **Vide** : comportement inchangé (la réponse telle quelle ; GraphQL : `content_of`).
- **Réglable en mode « Aucune »** : l'écran montre le champ dans tous les modes ; la
  déclaration écrit `pagination: {mode: none, items: …}` (voir plus haut). Le curl n'a pas
  de ligne `# Pagination` pour ce mode, et « Tester » ne dit rien de la page suivante.
- **Erreurs** : chemin absent, ou qui ne désigne pas un tableau : `import_api_items_missing`
  ou `import_api_items_not_list` (chemin, page, type trouvé) à Tester, à l'essai et à
  l'import ; rien n'est importé ni journalisé.

## Clé d'API et client OAuth2 (ticket 9f2bbf44, epic « Imports par API »)

Deux catégories de secret s'ajoutent à `api_token` et `api_basic`, pour les formats « API
REST » et « GraphQL », et deux seulement (`rest.SECRET_AUTH`) :

- `api_key`, « Clé d'API (en-tête ou paramètre) » : la valeur de la clé ;
- `api_oauth2_client`, « Client OAuth2 (client credentials) » : l'identifiant et le secret
  du client, saisis à part (forme `user_token`, rangés `identifiant:secret` ;
  l'identifiant ne contient pas de « : »).

Ce qui n'est **pas** secret va dans la déclaration, clé `auth` (module
`imports/api_auth.py`), visible et modifiable sous le secret dans l'onglet de l'appel :

```yaml
secret: cle-pays            # api_key
auth:
  name: X-API-Key           # nom de l'en-tête ou du paramètre
  location: header          # header | query
---
secret: client-pays         # api_oauth2_client
auth:
  token_url: https://auth.exemple.fr/oauth/token
  scope: pays:lire          # facultatif
  audience: https://api.exemple.fr   # facultatif
  client_auth: basic        # basic (en-tête Authorization) | body (corps de la demande)
```

- **Jamais une valeur secrète** dans `auth` : clés connues seulement (`name`, `location`,
  `token_url`, `scope`, `audience`, `client_auth`). Un réglage mal formé (nom d'en-tête
  invalide, nom de paramètre avec espace, adresse du jeton non http(s), caractère de
  contrôle, clé inconnue) est refusé à l'enregistrement et à « Tester »
  (`import_api_auth_invalid`, champ `auth.<clé>`). Le document est normalisé :
  l'emplacement suit le nom, l'envoi de l'identifiant suit l'adresse du jeton ; sans
  réglage, pas de clé `auth`. Choisir un autre secret ne garde que les réglages de sa
  catégorie.
- **Réglage exigé** : le nom de la clé (`api_key`), l'adresse du jeton
  (`api_oauth2_client`). Il manque au moment de l'appel : `import_api_auth_incomplete`
  (422, secret, catégorie, champ), aucun appel ne part. L'écran le dit sous le champ et
  « Tester » attend.
- **Clé d'API** : urban-http l'envoie dans l'en-tête nommé, ou l'ajoute en paramètre de
  l'adresse (sans l'écraser s'il y est déjà).
- **Client OAuth2** : le serveur, et lui seul, demande le jeton au point d'accès du jeton
  (`grant_type=client_credentials`, identifiant en Basic ou dans le corps), puis appelle
  l'API avec `Authorization: Bearer <jeton>`. Le jeton reste dans le cache **en mémoire**
  d'urban-http (par processus ; clé : adresse du jeton, identifiant, portée, audience,
  empreinte du secret) jusqu'à son expiration : Tester, l'essai et l'import le réutilisent.
  Il n'est écrit nulle part ailleurs (ni base, ni fichier, ni journal). Un 401 de l'API
  fait redemander le jeton une fois. Pas de redirection suivie vers le point d'accès du
  jeton. Le navigateur n'appelle jamais le point d'accès du jeton ni l'API.
- **Jeton refusé** (502, aucun appel à l'API, rien n'est importé ni journalisé) :
  `import_api_oauth2_token_http_error` (hôte, statut, champ `error` de la réponse :
  `invalid_client`…), `import_api_oauth2_token_invalid_response` (hôte, statut, motif :
  réponse non JSON, `access_token` absent…), `import_api_oauth2_token_unreachable` (hôte,
  motif, dans `problem`). Log `import_api_oauth2_token_refused` (hôte, code, statut).
- **Masquage** (`rest.secret_forms`) : la clé, l'identifiant et le secret du client (et
  leur paire en base64), et le **jeton OAuth2** obtenu, sont remplacés par `***` partout
  où une réponse pourrait les renvoyer : aperçu, réponse de « Tester », essai, import,
  page suivante (adresse `Link`, curseur), messages d'erreur, journal, logs. Chaque valeur
  est cherchée telle quelle, échappée en JSON et encodée pour une adresse (`%xx` et `+`) :
  une API qui renvoie l'adresse reçue (clé en paramètre) est masquée aussi.
- **Clé en paramètre de l'adresse** : jamais dans ce qu'Ossie journalise ou logue. Le
  journal nomme l'appel par la méthode et l'adresse sans paramètres ; le log
  `import_rest_call` donne l'hôte et le chemin ; l'adresse `rel="next"` qui la renvoie est
  masquée.
- **Curl** (navigateur, valeur `***`) : `-H 'X-API-Key: ***'` ou `?api_key=***` dans
  l'adresse (pas doublé s'il est déjà écrit dans la requête) ; client OAuth2 :
  `-H 'Authorization: Bearer ***'`, précédé d'une ligne `# Le jeton Bearer est obtenu par le
  serveur auprès de <adresse du jeton> (client credentials).`
- **Écran** : « + » crée sur place une clé d'API (un champ masqué) ou un client OAuth2
  (identifiant en clair, secret masqué), comme les autres secrets. Les réglages
  s'affichent sous le secret (`ApiAuthFields`, `frontend/src/imports/apiAuth.ts`) ; ils
  partent à « Tester », à l'essai, à l'import et à l'enregistrement (champ `auth` du corps
  `rest`), jamais à la vérification GraphQL.

## Fusion seulement, et stratégie de suppression (ticket 6d36073b)

Gael : « la cartographie comme les référentiels doivent être en fusion seulement : je
corrige ou remplace si l'élément est différent, et j'ajoute si manquant ».

Un import corrige les éléments existants qui diffèrent (comparés par leur clé), ajoute
ceux qui manquent, laisse inchangés les identiques. Les éléments **absents du
fichier** suivent la stratégie choisie dans « Fichier d'exemple » :

| `deletion` | Choix à l'écran | Effet |
|---|---|---|
| `keep` (défaut) | On garde les éléments existants qui ne sont pas dans la liste | aucun absent n'est supprimé |
| `created` | On supprime les éléments absents que cet import a créés | seuls les absents dont la clé est dans la provenance de cet import |
| `all` | On supprime tous les éléments absents | tous les absents |

L'ancien mode « remplacement » (`mode: replace` dans une déclaration) se lit comme
`all`. L'essai suit la stratégie demandée, sinon celle enregistrée.

**Provenance** : après chaque import réussi, `created` = les clés qu'il avait créées et
qui existent encore, plus celles qu'il vient de créer. Un élément corrigé (existant
avant) n'y entre pas ; un élément supprimé à la main en sort. Les documents des
éléments ne sont pas touchés.

**Encore utilisé** : un absent à supprimer qu'un élément qui **reste** utilise (état
final) est gardé, et le reste de l'import s'applique (succès, « N éléments gardés car
utilisés »). Pour la cartographie : une relation qui reste vise l'objet, en source ou en
cible (la règle de l'écran) ; une relation supprimée dans le même import ne retient
rien, la présence dans un modèle non plus. Pour un référentiel : aucune règle
d'utilisation aujourd'hui. Les suppressions passent par le service
(`cartographie.space.delete_objects`, `referentiels.repo.write_referentiel`).

## Identifiants de dédoublonnage de la cartographie (ticket 468a71e0)

Gael : « ajouter un identifiant de dédoublonnage, puis choisir les champs. on peut en
ajouter plusieurs. quand ca match avec un item de dédoublonage, on identifie que c est
le meme item. il ne peut pas y avoir d'item en double. »

- **Réglage par import** (onglet « 4. Dédoublonnage ») : rangé dans la déclaration,
  écrit seulement s'il y en a (sans identifiant, la déclaration ne change pas) :

  ```yaml
  dedup:
  - name: source-cible
    fields:
    - source
    - cible
  ```

  Champs permis : `nom`, `source` et `cible` (type de relation) et les propriétés du
  type ; ni `cle` ni `documentation`. Routes `GET`/`PUT …/imports/{slug}/dedoublonnage`
  (cartographie seulement). L'essai, l'import et le CSV des erreurs prennent aussi les
  identifiants affichés non enregistrés (`dedup`).
- **Règle** : une ligne est l'objet existant du type de même clé, **ou** celui dont,
  pour un identifiant, tous les champs sont égaux. Comparaison exacte (sources et
  cibles sous leur forme `type/CLÉ`) ; un champ vide sur la ligne, l'identifiant ne
  s'applique pas.
- **Erreurs** (la ligne n'est pas importée) : `import_dedup_key_differs` (un seul objet
  trouvé, de clé différente : une clé existante ne change pas),
  `import_dedup_several` (plusieurs objets trouvés), `import_dedup_duplicate` (une autre
  ligne du fichier, de clé différente, a les mêmes valeurs). Les deux premières
  portent les objets en cause (`objects` : clé, fiche, nom, par quoi trouvés) ; l'écran
  les liste avec « Supprimer », qui passe par la suppression de la fiche. Un objet
  désigné par une ligne en erreur n'est pas supprimé par la stratégie de suppression.
- La règle ne produit que des erreurs : une ligne valide retrouve toujours l'objet de
  même clé, et le moteur commun compare toujours par la clé.

## Relation dont la source ou la cible change (ticket 91d9830f)

Gael (11/12/2026) : « Remplacer le flux » — puisque le fichier fait foi, une ligne de
même clé qu'une relation existante, dont la source ou la cible diffère, la **remplace**
sous la même clé (nom, propriétés et bouts de la ligne ; tags et verrou gardés comme pour
toute mise à jour). Bouts comparés résolus (`SAGE` vaut `application/SAGE`,
`space.changed_ends`).

- **Essai et import** : comptée à part, `replaced` (« N remplacée(s) »), différence de
  `kind: replaced` ; repris dans le journal de l'exécution (`counts.replaced`). La
  relation remplacée passe les vérifications d'une création (nouveaux bouts existants,
  relation permise).
- **Encore utilisée** (dessinée dans un modèle, citée en source ou en cible par une autre
  relation de l'état final) : pas remplacée, la ligne est en erreur
  `import_relation_ends_in_use` (champ : le bout qui change) ; le message dit le bout,
  d'où à où, et ce qui l'utilise : « FLX-3751 : cible actuelle application/SAGE, le
  fichier donne application/CRM ; dessinée dans le modèle Paiements. Relation encore
  utilisée : elle n'est pas remplacée. » Ici, le modèle retient (contrairement à la
  suppression d'un absent).
- **Historique Git** : le fichier est réécrit au même chemin (la clé ne change pas) :
  une modification, jamais une suppression suivie d'une création.
- **Ailleurs** (fiche, agent, écriture commune) : les bouts restent figés. Le refus
  `relation_ends_frozen` de l'agent nomme le bout : « La cible d'une relation existante
  ne change pas : actuelle "application/SAGE", reçue "application/CRM". Créer la nouvelle
  relation et supprimer l'ancienne. » La fiche n'envoie pas les bouts (elle garde ceux
  du fichier).
- Réglage du code : `replace_ends=True` passé par la cible d'import de la cartographie à
  `space.check_batch` (via `check_import(…, check=…)`) et à `save_objects` (via
  `CartoObjectStore.write_batch`). Les référentiels n'ont pas de relation : inchangés.

## Lignes taguées (ticket 43478978)

Gael : « taguer la ligne et laisser l'utilisateur la refuser ». Une cible peut taguer
un élément valide sans le refuser (`tags`) ; aujourd'hui, la cartographie tague une
ligne dont une propriété liée à un référentiel a une valeur absente de ce référentiel
(index des clés lu une fois par import).

- **Essai** : le compte rendu donne les lignes taguées (`tagged`, `tagged_lines` :
  place dans le fichier, clé, nouveau / modifié / inchangé, et chaque tag).
- **Import** : s'il y a des lignes taguées, le premier envoi n'écrit rien et ne
  journalise rien (409 `import_review_required`, compte rendu joint). L'écran les
  montre avec une case « Refuser » ; la personne renvoie le même fichier avec
  `reviewed` et les lignes refusées (`refuse`, « ligne 3 »).
- Une ligne **refusée** n'est pas écrite (l'élément existant de même clé reste tel
  quel) et n'est **pas absente** du fichier : la stratégie de suppression ne la touche
  pas. Une ligne taguée non refusée est écrite ; l'objet est signalé sur sa fiche.
- Compte rendu et journal : `tagged` et `refused` en plus des autres nombres.

## Clé calculée dans le template d'un import de la cartographie (ticket b2dbad17)

Gael (epic « Identifiants générés ») : « on place la formule dans le template. le reste c
est la procedure d'import qui gère. si la formule plante ca remonte une erreur dans la trace
d'import. » Le template d'un import vers un type de la cartographie peut appeler les trois
fonctions de la règle d'un type (`cartographie/key_rules.py`) ; celui d'un référentiel, non.

```
{"cle": upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")]))),
 "nom": $.nom}
```

- `type()` rend le type visé par l'import ; `object(<clé>, <type ou null>)` lit un objet de
  la vue de la personne (ce qu'elle peut consulter) ; `sequence("<compteur>")` tire le
  numéro suivant du compteur de l'espace, à chaque appel, dans l'ordre des lignes.
- **Import** : de vrais numéros ; un import refusé ensuite (aucune ligne valide, lignes
  taguées à revoir) ne les rend pas (trous admis).
- **Essai** (« Tester ») et compte rendu des erreurs en CSV : rien n'est tiré. Les compteurs
  sont copiés en mémoire : l'essai montre les numéros qui suivraient (`FLX-00004`,
  `FLX-00005`…), un par ligne, sans faire bouger le compteur.
- Une formule qui échoue sur une ligne est l'erreur de cette ligne
  (`template_evaluation`, avec le message de la règle : « aucun objet de clé … dans la
  cartographie », « propriété absente ou vide : … ») ; les autres lignes suivent la
  procédure d'import (import partiel).
- **Clé tirée déjà prise** (décision de Gael, ticket de668dcc point 2) : quand le numéro
  tiré donne une clé qui existe déjà dans le type (objet saisi à la main), le compteur
  saute au numéro libre suivant, comme à la création depuis l'écran ; l'objet existant
  n'est jamais modifié. La ligne abandonne son numéro (trou admis) ; elle et les lignes
  suivantes prennent les numéros d'après, qui restent dans l'ordre des lignes. L'essai
  montre les mêmes clés, sans rien tirer. Au-delà d'autant de sauts que le type a de
  clés (+1), la ligne est en erreur (`key_rule_keys_taken`). Une ligne dont la clé ne
  dépend pas de ses numéros (la clé vient de la ligne, `sequence` sert ailleurs) garde
  sa clé : l'import met l'objet à jour, comme avant (`key_rules._Lines.skip_taken`).
- Ni la règle du type, ni le contrôle d'unicité avec nouvel essai ne s'appliquent : la clé
  est celle que rend le template, et la fusion par la clé reste celle de toujours. Un
  template sans aucune de ces fonctions s'évalue exactement comme avant.
- Catalogue : enregistrement du template, essai, import et règle de publication admettent
  les trois fonctions pour la cartographie (`ImportAdapter.registry`) ; l'éditeur les
  propose (`/api/jslt-functions/identifiants`).

## Compte rendu, journal et page des éléments gardés

- Compte rendu (essai et import) : nouveaux, modifiés, inchangés, en erreur, supprimés
  (`deleted`), absents gardés (`kept`, avec la raison `strategy_keep`,
  `not_created`, `in_use` et les utilisations), dont gardés car utilisés
  (`kept_in_use`).
- Journal (`audit_log`, types `referentiel_import` et `carto_import`) : auteur,
  fichier, stratégie, nombres. Les éléments gardés car utilisés d'une exécution sont
  rattachés à sa ligne (table `import_kept`, migration 0053).
- Page « Éléments gardés car utilisés » d'une exécution :
  `…/imports/<import>/executions/<id>` sous l'écran de la cible (API :
  `GET …/imports/{slug}/executions/{id}`). On y arrive depuis le compte rendu et depuis
  la page Historique.
