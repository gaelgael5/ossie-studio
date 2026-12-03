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
| `<slug>.yaml` | la déclaration : libellé, format (csv, json, xlsx, rest), lecture (séparateur, encodage, en-tête, feuille), correspondances colonne → propriété, **stratégie de suppression** (`deletion`), contrat d'import lu (`contract`, formats d'API) |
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
- **Secret** : catégories `api_token` (jeton, `Authorization: Bearer`) et `api_basic`
  (identifiant et mot de passe, `Authorization: Basic`), portées par `AuthSpec`
  d'urban-http (`rest.SECRET_AUTH`). Les autres catégories (jetons de forge, mots de passe
  de base, OIDC…) sont refusées : envoyées à une adresse choisie dans un import, elles
  y seraient divulguées. Secret supprimé : `import_rest_secret_missing`, aucun appel ne part.
- **L'appel part toujours du serveur** : Tester, essai (`…/essai`) et import (`…/import`
  sans fichier) refont l'appel ; la réponse JSON passe par le template comme un fichier
  JSON. Pas de redirection suivie (urllib renverrait `Authorization` à l'hôte cible).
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
- **Pas de pagination** : un appel, une réponse (point « s'arrêter et demander »).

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
