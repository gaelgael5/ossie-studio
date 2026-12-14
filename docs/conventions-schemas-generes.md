# Conventions des schémas générés

Ce document fixe **ce que produit** tout parseur de code et tout extracteur SQL,
pour que les schémas d'un fichier C# et d'une table Snowflake se lisent, se
comparent et se relient de la même façon. Un **validateur partagé**
(`ossie_studio.parsers.conventions.validate_schema`) l'applique à chaque schéma
produit : un schéma non conforme fait échouer la lecture du fichier concerné (il
est signalé dans le compte rendu, jamais écrit).

## Forme générale

- **JSON Schema 2020-12**, **un fichier par objet** (classe, record, struct,
  enum, interface, table, vue), **écrit en YAML** : `<clé>.schema.yaml` dans
  `raw/` (et l'asset de même nom dans `assets/`). Le suffixe double évite la
  collision avec les index YAML de `raw/` (`manifest.yaml`, `docs-index.yaml`).
  Écriture déterministe : clés triées, blocs, textes multilignes en `|`.
- **Identité stable** : `$id` dérivé de la source et du nom qualifié de l'objet
  (espace de noms / module + nom ; schéma + table). Le nom de fichier en dérive.
  Jamais de dépendance à l'ordre de lecture.
- `title` = nom de l'objet ; `description` = commentaire de documentation (doc
  comment, docstring, commentaire de colonne) quand il existe, au niveau de
  l'objet et de chaque champ.
- **Toute clef non standard commence par `x-`** (métadonnées d'origine) ; toute
  clef de noyau commence par `$`. Une clef non standard sans `x-` est refusée.
- **Sortie déterministe** : clefs triées, propriétés dans un ordre stable, aucune
  donnée volatile, fin de ligne (`\n`) et encodage (UTF-8) fixés. Deux lectures
  du même original produisent les mêmes octets (`dump_schema`).

## Champs et types

- **Propriétés** : une par champ ou propriété lu, avec un type JSON Schema.
  Chaque parseur publie sa **table de correspondance** des types de son langage
  vers JSON Schema (`type`, `format`).
- **Obligatoire / facultatif** : non nullable → dans `required` ; nullable → hors
  de `required`.
- **Collections** → `array` + `items`. **Dictionnaires** → `object` +
  `additionalProperties`.
- **Énumérations** → `enum` avec les valeurs.

Exemple (énumération) :

```yaml
$id: app.statut.schema.yaml
enum:
- ouvert
- fermé
title: Statut
x-kind: enum
x-language: csharp
x-visibility: public
```

## Références et héritage

- **Référence à un autre objet** → `$ref` vers le `$id` de l'autre schéma.
- **Clef étrangère SQL** → `x-references` sur la colonne (la relation vit sur le
  champ et disparaît avec lui).
- **Héritage** → `allOf` + `$ref` vers le parent, **sans aplatir** les propriétés
  héritées : un schéma ne dépend ainsi que de son propre fichier, ce qui garde la
  collecte incrémentale exacte.
- **Type non résolu** (bibliothèque externe, type absent de la source) →
  `x-unresolved-type` avec le nom tel qu'écrit, sans `$ref` cassé.
- **Langage insensible à la casse** (Apex) : une référence portée par un schéma de
  ce langage se relie à sa cible **sans tenir compte de la casse** — `account` et
  `ACCOUNT` donnent `$ref: Account.schema.yaml`. Les autres langages gardent le nom
  exact.
- **Référence vers une autre source** (`x-ref-source`, ticket 590c6db9 ; Apex
  seulement) : un type du code Apex d'un dépôt Git que la source ne définit pas se
  relie à l'objet de même nom d'une **org Salesforce collectée à part**. Le lien
  garde le nom tel qu'écrit :

  ```yaml
  account:
    $ref: Account.schema.yaml
    x-ref-source: org-acme
    x-unresolved-type: account
  ```

  `$ref` vise un fichier de la source `x-ref-source` (dans un export, le chemin
  devient `../../org-acme/assets/Account.schema.yaml`). Ce lien est **recalculé**,
  pas figé : la collecte du dépôt, la collecte d'une org et la suppression d'une
  source le refont ; quand l'objet disparaît de l'org ou que l'org change, le nœud
  revient à `x-unresolved-type` seul, sans perte. La **même source passe avant** :
  dès que le dépôt définit lui-même l'objet (parseur `sfdx`), le lien redevient un
  `$ref` local sans `x-ref-source`. L'org visée : celle déclarée dans le manifeste
  du dépôt (`parameters.salesforce_org`, champ « Org Salesforce » de l'écran de la
  source Git), sinon la seule org collectée dans l'espace ; avec plusieurs orgs et
  sans déclaration, rien n'est relié et la collecte le signale
  (`org_ambiguous`). Une déclaration changée s'applique à la prochaine collecte du
  dépôt. Les clefs étrangères SFDX (`x-references`) ne suivent pas ce lien : elles
  restent dans leur source.

Exemple (héritage) :

```yaml
$id: app.commande-web.schema.yaml
allOf:
- $ref: app.commande.schema.yaml
properties:
  origine:
    type: string
    x-visibility: public
title: CommandeWeb
x-language: csharp
x-visibility: public
```

## Visibilité (code uniquement)

`x-visibility` est **obligatoire** sur tout objet issu d'un parseur de **code**
(repéré par la présence de `x-language`) et sur chacun de ses champs, avec une
valeur normalisée parmi `public`, `internal`, `protected`, `private`.
`x-visibility-source` garde le mot-clef d'origine tel qu'écrit
(`protected internal`, `package-private`…). La visibilité est **absente** pour les
tables SQL, les schémas de contrats et les objets module (`x-kind: module`).

Les parseurs **lisent tous les types**, quelle que soit leur visibilité : on veut
voir un objet `internal` ou `private`, pas le perdre.

| Langage | Mot-clef d'origine | `x-visibility` |
|---|---|---|
| C# | `public` | `public` |
| C# | `internal`, `file`, absence de mot-clef sur un type de premier niveau | `internal` |
| C# | `protected`, `protected internal`, `private protected` | `protected` |
| C# | `private`, absence de mot-clef sur un membre | `private` |
| Java | `public` / `protected` / `private` | même valeur |
| Java | absence de mot-clef (paquet) | `internal` (`x-visibility-source: package-private`) |
| Kotlin | `public` ou absence / `internal` / `protected` / `private` | même valeur (`public` par défaut) |
| TypeScript | type exporté du module | `public` |
| TypeScript | type non exporté | `internal` |
| TypeScript | membre `public` / `protected` / `private` ou `#nom` | même valeur (`private` pour `#nom`) |
| Python | nom sans tiret bas | `public` |
| Python | nom commençant par `_` ou `__` | `private` (`x-visibility-source: convention`) |
| Apex | `public` / `protected` / `private` | même valeur |
| Apex | `global`, `webservice` | `public` (`x-visibility-source: global` ou `webservice`) |
| Apex | absence de mot-clef (classe interne, membre) | `private` |

## Métadonnées d'origine

Sous des clefs `x-` : `x-source` (fichier, ligne ou objet de catalogue),
`x-kind` (class, record, enum, table, view, materialized-view, json-content…),
`x-namespace` (espace de noms d'origine : namespace C#, paquet Java/Kotlin,
module TypeScript ou Python ; absent pour une table ou un contrat),
`x-language` ou `x-engine`, et
`x-annotations` (attributs, décorateurs, annotations : `[Table]`, `@Entity`,
`@Column`, `Field(...)`…). Ces annotations serviront à relier une classe à sa
table. `x-test: true` marque une classe de test Apex (`@IsTest`).

## Objets Salesforce

Un objet Salesforce (`x-engine: salesforce`, `x-kind: sobject`) suit ces conventions
et une extension qui lui est propre — famille, types normalisés, relations, picklists,
record types, objet partiel — décrite dans
[Conventions des schémas Salesforce](conventions-schemas-salesforce.md). Le même
validateur l'applique. Le format est le même que l'objet vienne d'une org ou d'un
dépôt SFDX.

## Enrichissement humain (assets) : `<clé>.extend.yaml`

Le travail humain d'un asset curé **n'est pas écrit dans son schéma** : il vit
dans le fichier voisin `sources/<slug>/assets/<clé>.extend.yaml` (ticket
7a284e55). Raison (Gael, 23/11/2026) : « garder les standards non altérés » — le
`<clé>.schema.yaml` reste un JSON Schema relisible par n'importe quel outil, et le
rafraîchissement depuis le brut ne touche jamais au `.extend.yaml`.

```yaml
object:
  businessName: Commande client   # nom métier
  description: |                  # description métier (≠ `description` du code)
    …
  concept: Vente                  # concept métier rattaché (texte libre)
  tags: [rgpd]                    # étiquettes (liste)
fields:
  montant:
    businessName: Montant TTC
```

- liste **fermée** de clés ; une entrée vide n'est pas écrite, un fichier sans
  entrée est supprimé ; écriture déterministe (clés triées) ;
- la classification et la certification s'y ajouteront sous `object` /
  `fields.<nom>` ;
- un asset écrit avant ce ticket peut encore porter `x-businessName`,
  `x-description`, `x-concept`, `x-tags` dans son schéma : ces clés sont lues, puis
  déplacées dans `.extend.yaml` à la prochaine écriture de l'asset.

Dans le schéma de l'asset, toute clé (standard, ou `x-` venue du parseur comme
`x-source`, `x-annotations`) est en lecture seule côté curation. `x-origin` donne
le chemin du schéma brut d'origine.

## Cartographie applicative : modules, fonctions, vue

Epic « Cartographie applicative dans raw » (enabler 6c97ad98, décisions de Gael
du 25/11/2026) : la couche **Application** d'ArchiMate, en matière brute. Trois
formes, chacune avec son **JSON Schema de validation**
(`backend/src/ossie_studio/parsers/formats/`) et l'écrivain déterministe des
schémas. Code : `ossie_studio.parsers.application`.

### Objet module : `module-<chemin>.schema.yaml`

Un **module** = un fichier de projet (`.csproj`, `.sqlproj`, module Gradle ou
Maven, `package.json`, `pyproject.toml`). C'est un objet raw **comme les autres**
(il apparaît dans l'Explorateur, la recherche, la lecture MCP), repéré par
`x-kind: module`, rangé dans le dossier de son fichier de projet (`x-source`).
Sa clé dérive du **chemin** du fichier de projet (unique dans la source, même pour
deux projets homonymes). Pas de visibilité.

```yaml
$id: module-src-boutique-api-boutique-api.schema.yaml
title: Boutique.Api
x-kind: module
x-language: csharp
x-module:
  dependencies:
  - module: module-src-boutique-domain-boutique-domain.schema.yaml
    project: src/Boutique.Domain/Boutique.Domain.csproj
  - project: ../Partage/Outils.csproj
  nature: web
  project: src/Boutique.Api/Boutique.Api.csproj
  targets:
  - net8.0
x-source:
- file: src/Boutique.Api/Boutique.Api.csproj
```

- `nature` : `library`, `web`, `worker`, `console`, `test`, `sql`, `application`
  (application d'un autre langage : Spring Boot, Node, FastAPI…) ;
- une dépendance porte le chemin du projet référencé, et `module` (le `$id` de son
  module) quand ce projet est dans la source ; sans `module`, elle est **externe,
  non résolue** ;
- **appartenance** : un objet raw appartient au module dont le fichier de projet
  est **le plus proche en remontant** l'arborescence de son fichier d'origine (la
  règle du compilateur .NET). Elle n'est **pas écrite** (le module serait réécrit
  à chaque classe ajoutée) : l'Explorateur et les primitives l'appliquent à la
  lecture (`module_of`).

### Fonctions : `<clé>.extend.yaml` (dans `raw/`)

Écrit par le **parseur**, à côté du schéma de la classe (ses méthodes) ou du
module (ses **fonctions libres** : Python, TypeScript, minimal API C#),
**régénéré à chaque collecte**. Le `<clé>.schema.yaml` d'une classe reste du JSON
Schema standard : il ne contient **aucune méthode** (le validateur refuse
`x-methods`, `x-functions`, `x-entry-point`, `x-entry-points`). Ce n'est pas un
objet de l'Explorateur. À ne pas confondre avec le `<clé>.extend.yaml` d'un
**asset** (travail humain, dans `assets/`) : la curation ne recopie jamais celui
de `raw/`.

```yaml
methods:
- async: true
  entryPoint:
    kind: http
    route: /api/commandes/{id}
    verb: GET
  name: Lire
  parameters:
  - name: id
    schema:
      format: uuid
      type: string
    type: Guid
  returns:
    schema:
      $ref: boutique-api-commande.schema.yaml
    type: Commande
  source:
    file: src/Boutique.Api/Controllers/CommandesController.cs
    line: 18
  static: false
  visibility: public
- name: Calculer
  parameters:
  - name: lignes
    schema:
      items:
        x-unresolved-type: LigneExterne
      type: array
    type: List<LigneExterne>
  visibility: internal
```

- **méthodes** : nom, paramètres (`type` tel qu'écrit, `schema` son équivalent JSON
  Schema comme pour un champ : `$ref` vers l'objet raw quand il est résolu,
  `x-unresolved-type` sinon), retour, `visibility` (mêmes valeurs que les champs),
  `static`, `async`, emplacement (`source`) ; les méthodes `private` ne sont pas
  écrites ;
- **point d'entrée** (`entryPoint`, sur une méthode, une fonction, ou sur la classe
  elle-même pour un service d'arrière-plan) : `kind` (`http`, `task`, `message`),
  `verb` et `route` pour HTTP (`route: null` = route impossible à calculer),
  `contract` une fois rapproché des contrats OpenAPI de la source (`status` :
  `linked` avec les `operations`, ou `absent`) ; provenance des paramètres, réponses
  et autorisation : voir « Point d'entrée HTTP » plus bas ;
- ordre déterministe (nom, types des paramètres, ligne) : deux collectes
  identiques donnent les mêmes octets.
- **fonctions libres** : un parseur ne connaît pas les modules ; il les note par
  fichier d'origine dans son index `functions-<parseur>.yaml` (par exemple
  `functions-csharp.yaml` pour la minimal API), et le socle les range dans le
  `.extend.yaml` du module qui contient le fichier (même langage).

### Point d'entrée et contrat OpenAPI

Rempli par le **socle** à la collecte (ticket 90ed0967), après les parseurs : chaque
point d'entrée HTTP dont la route est connue est comparé aux opérations des
contrats OpenAPI **de la même source** (copies `raw/contracts/…`). Le contrat
n'est jamais modifié. `file` est le chemin de la copie sous `contracts/`.

```yaml
methods:
- entryPoint:
    contract:
      status: absent
    kind: http
    route: /api/commandes/{id}/statut
    verb: PUT
  name: Changer
  visibility: public
- entryPoint:
    contract:
      operations:
      - file: api/contrat.full.openapi.yaml
        operationId: lireCommande
        path: /commandes/{commandeId}
        verb: GET
      status: linked
    kind: http
    route: /api/commandes/{id}
    verb: GET
  name: Lire
  visibility: public
```

- **même verbe, même route** : les paramètres se comparent par position (`{id}`,
  `{commandeId}`, `{id:guid}`, `{id?}` se valent), sans tenir compte de la casse ni
  de la barre finale ;
- le **chemin des `servers`** du contrat compte : avec `servers: [{url:
  https://boutique.example/api}]`, l'opération `/commandes/{commandeId}` répond à la
  route `/api/commandes/{id}` comme à `/commandes/{id}` ;
- une opération trouvée dans deux contrats est listée deux fois (une par contrat) ;
- **non comparé** (pas de `contract`) : route inconnue (`route: null`), point
  d'entrée non HTTP, source sans contrat — un état d'une collecte précédente est
  alors retiré ;
- le `.extend.yaml` n'est réécrit que si l'état au contrat change.

### Point d'entrée HTTP : provenance, réponses, autorisation

Écrit par le **parseur** (ticket a3be8bb0, C# d'abord ; Python, ticket 4adb0ec3 ;
Java et Kotlin, ticket 72995883) : de quoi reconstruire un contrat OpenAPI. Aucun champ n'est propre à
un langage, sauf `area`, facultatif.

```yaml
methods:
- entryPoint:
    area: Back
    authorization:
      requires:
      - roles:
        - Admin
        - Manager
      - policy: Interne
    kind: http
    route: /back/commandes
    tags:
    - Back/Commandes
    verb: GET
  name: Chercher
  parameters:
  - in: query
    name: statut
    schema:
      type: string
    type: string
  - in: query
    name: page
    optional: true
    schema:
      format: int32
      type: integer
    type: int
  - httpName: X-Trace
    in: header
    name: trace
    schema:
      type: string
    type: string
  returns:
    schema:
      items:
        $ref: boutique-api-commande.schema.yaml
      type: array
    type: List<Commande>
  source:
    file: src/Boutique.Api/Areas/Back/CommandesController.cs
    line: 13
  visibility: public
- entryPoint:
    area: Back
    authorization:
      anonymous: true
    consumes:
    - application/json
    kind: http
    responses:
    - schema:
        $ref: boutique-api-commande.schema.yaml
      status: 201
      type: Commande
    - status: 404
    route: /back/commandes
    tags:
    - Back/Commandes
    verb: POST
  name: Creer
  parameters:
  - in: body
    name: commande
    required: true
    schema:
      x-unresolved-type: NouvelleCommande
    type: NouvelleCommande
  - in: none
    name: ct
    schema:
      x-unresolved-type: CancellationToken
    type: CancellationToken
  returns:
    type: IActionResult
  source:
    file: src/Boutique.Api/Areas/Back/CommandesController.cs
    line: 20
  visibility: public
- entryPoint:
    area: Back
    authorization:
      requires:
      - roles:
        - Admin
        - Manager
    kind: http
    route: /back/commandes/{id:guid}
    tags:
    - Back/Commandes
    verb: GET
  name: Lire
  parameters:
  - in: path
    name: id
    required: true
    schema:
      format: uuid
      type: string
    type: Guid
  returns:
    schema:
      $ref: boutique-api-commande.schema.yaml
    type: ActionResult<Commande>
  source:
    file: src/Boutique.Api/Areas/Back/CommandesController.cs
    line: 9
  visibility: public
```

- **paramètre** : `in` dit d'où vient la valeur (`path`, `query`, `header`,
  `cookie`, `body`, `form`) ou `none` quand ce n'est pas un paramètre HTTP
  (service injecté, `CancellationToken`, `HttpContext`) ; `httpName` quand le nom
  côté HTTP diffère du nom dans le code ; `required` quand l'appelant doit le fournir
  (paramètre de chemin, `[Required]`, `[BindRequired]`, corps non nullable sans valeur
  par défaut). Une valeur par défaut ou un type nullable le rend facultatif. Sans
  attribut, C# suit l'inférence d'ASP.NET Core : nom présent dans la route → chemin,
  `IFormFile` → formulaire, interface → service injecté, type complexe → corps, type
  simple → requête ;
- **`responses`** : code HTTP, et type et `schema` quand une réponse a un contenu
  (`[ProducesResponseType]`, `StatusCodes.*` et `HttpStatusCode.*` traduits en
  nombres ; un 200 ou 201 déclaré sans type prend le type de retour). Absent : rien de
  déclaré, le contrat prendra 200 et le type de retour ;
- **`produces`**, **`consumes`** : types de contenu déclarés ;
- **`tags`** : un par contrôleur, `Area/Nom` quand il a une Area (`[Tags]` et
  `.WithTags()` l'emportent) ; **`area`** ; **`deprecated`** (`[Obsolete]`) ;
- **`authorization`** : `{anonymous: true}` (`[AllowAnonymous]`, `.AllowAnonymous()`,
  qui l'emporte sur tout `[Authorize]`), ou `requires` : la liste des exigences, toutes
  à la fois (`[Authorize]` de la classe et de la méthode, `RequireAuthorization` du
  groupe et du point d'entrée) ; dans une exigence, **un seul** des `roles` suffit
  (`Roles = "Admin,Manager"`), de même pour les `schemes` ; `policy` : la politique
  nommée ; `unresolved` : le texte écrit qu'on n'a pas su lire. **Absente** :
  autorisation inconnue (une règle globale peut s'appliquer) — jamais « anonyme » par
  défaut ;
- **constantes** : `Roles = Roles.Admin`, `[Route(Routes.Base + "/x")]` se lisent
  quand la constante `const string` est déclarée dans la même source (index
  `constants-csharp.yaml`) ; un fichier qui nomme une constante modifiée est relu.
  Introuvable : texte gardé dans `unresolved` (autorisation) ou `route: null` ;
- **un point d'entrée par verbe** : `[HttpGet][HttpHead]`, `[AcceptVerbs("PUT",
  "PATCH")]` donnent chacun leur méthode (même nom) ;
- **`dependencies`** : les dépendances **non interprétées** (aujourd'hui les
  `Depends(…)` de FastAPI), leurs noms tels qu'écrits, dans l'ordre, une fois chacun. Elles
  ne disent **rien** de l'autorisation (décision de Gael du 14/12/2026) : `get_db` (ouvrir
  la base) et `require_admin` (vérifier un rôle) s'écrivent pareil, et Ossie ne devine pas
  d'après un nom. Le lecteur les voit et juge lui-même ;
- **attribut de route maison** (ticket 59235e4e) : une classe de la source qui dérive
  de `RouteAttribute`, sur un niveau ou plusieurs, au besoin déclarée dans un autre
  fichier, donne le gabarit comme `[Route]` (sur l'action comme sur la classe ; le
  gabarit d'un verbe l'emporte, comme pour `[Route]`). `routeAttribute` dit lequel :
  `name` (tel qu'écrit, sans `Attribute`), `description` (le `/// <summary>` de sa
  classe). Classe absente de la source (paquet) : un attribut d'action en `…Route`
  dont le premier argument est un texte est pris pour un attribut de route, avec
  `inferred: true`. Les classes d'attribut et les attributs employés vont dans
  l'index `constants-csharp.yaml` : quand une classe d'attribut change, les fichiers
  qui l'emploient sont relus ;
- la **route** garde ses contraintes (`{id:guid}`, `{id?}`) : le rapprochement avec
  les contrats déposés et le contrat reconstruit les retirent.

### Contrat OpenAPI reconstruit depuis le code

Écrit par le **socle** à la collecte (ticket a3be8bb0), après le rapprochement avec
les contrats déposés : **un document OpenAPI 3.1 par contrôleur** (ticket 15b74980,
Gael : « Plus facile de trouver les deltas »), c'est-à-dire :

- par **classe** qui porte au moins un point d'entrée HTTP (contrôleur ASP.NET ou
  Spring, classe à routes…) : `<clé de la classe>.code.openapi.yaml`, à côté de
  `<clé>.schema.yaml` et `<clé>.extend.yaml` ; titre : le nom de la classe ;
- par **fichier source** qui porte des fonctions libres à route (minimal API
  `MapGet`, routes FastAPI ou Flask hors classe, lues dans `functions-<parseur>.yaml`) :
  `file~<chemin>.code.openapi.yaml`, le chemin du fichier avec ses `/` remplacés par
  `~` (`src/Boutique.Api/Program.cs` → `file~src~Boutique.Api~Program.cs.code.openapi.yaml`) ;
  titre : le chemin. La clé se relit en chemin : l'explorateur range le contrat dans le
  dossier du fichier sans l'ouvrir.

Il n'est **pas** listé dans `contracts-index.yaml` : le rapprochement ne le voit
jamais. Réécrit seulement quand son contenu change ; retiré quand sa classe ou son
fichier n'a plus de point d'entrée HTTP. Tout autre `*.code.openapi.yaml` de la racine
de raw est retiré à la collecte, dont les anciens contrats par module
(`<clé du module>.code.openapi.yaml`, `source.code.openapi.yaml`) écrits avant ce
découpage. Celui du contrôleur de l'exemple précédent, avec l'objet raw `Commande` :

```yaml
components:
  schemas:
    Commande:
      properties:
        id:
          format: uuid
          type: string
        total:
          format: double
          type: number
      required:
      - id
      - total
      title: Commande
      type: object
  securitySchemes:
    default:
      description: 'Schéma d''authentification par défaut de l''application : le code n''en nomme aucun, son type est supposé.'
      scheme: bearer
      type: http
      x-ossie-inferred: true
info:
  description: 'Contrat reconstruit depuis le code par la collecte : il décrit ce que le code déclare, pas un contrat publié.'
  title: CommandesController
  version: 0.0.0
  x-ossie-class: boutique-api-areas-back-commandescontroller.schema.yaml
  x-ossie-module: module-src-boutique-api-boutique-api.schema.yaml
  x-ossie-origin: code
openapi: 3.1.0
paths:
  /back/commandes:
    get:
      operationId: Back_Commandes_Chercher
      parameters:
      - in: query
        name: statut
        schema:
          type: string
      - in: query
        name: page
        schema:
          format: int32
          type: integer
      - in: header
        name: X-Trace
        schema:
          type: string
      responses:
        '200':
          content:
            application/json:
              schema:
                items:
                  $ref: '#/components/schemas/Commande'
                type: array
          description: OK
      security:
      - default:
        - Admin
      - default:
        - Manager
      tags:
      - Back/Commandes
      x-ossie-area: Back
      x-ossie-function: Chercher
      x-ossie-policies:
      - Interne
      x-ossie-source:
        file: src/Boutique.Api/Areas/Back/CommandesController.cs
        line: 13
    post:
      operationId: Back_Commandes_Creer
      requestBody:
        content:
          application/json:
            schema:
              x-unresolved-type: NouvelleCommande
        required: true
      responses:
        '201':
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Commande'
          description: Created
        '404':
          description: Not Found
      security: []
      tags:
      - Back/Commandes
      x-ossie-area: Back
      x-ossie-function: Creer
      x-ossie-source:
        file: src/Boutique.Api/Areas/Back/CommandesController.cs
        line: 20
  /back/commandes/{id}:
    get:
      operationId: Back_Commandes_Lire
      parameters:
      - in: path
        name: id
        required: true
        schema:
          format: uuid
          type: string
      responses:
        '200':
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Commande'
          description: OK
      security:
      - default:
        - Admin
      - default:
        - Manager
      tags:
      - Back/Commandes
      x-ossie-area: Back
      x-ossie-function: Lire
      x-ossie-source:
        file: src/Boutique.Api/Areas/Back/CommandesController.cs
        line: 9
tags:
- name: Back/Commandes
```

- **`paths`** : une opération par point d'entrée dont la route est connue ; chemin
  sans contraintes (`{id:guid}`, `{id?}`, `{*reste}`, `{id=1}` → `{id}`) ; un
  paramètre de route qu'aucun paramètre ne décrit est ajouté, typé par sa contrainte
  (`int`, `guid`…), chaîne sinon ; un segment facultatif reste obligatoire pour
  OpenAPI et porte `x-ossie-optional-segment: true` ;
- **`operationId`** : `<tag>_<nom>` réduit aux lettres et chiffres, unique dans le
  document (le verbe, puis un numéro, départagent) et stable d'une collecte à l'autre ;
- **corps** : `body` → `requestBody` (`application/json` ou les `consumes`) ;
  `form` → `multipart/form-data` ; `none` n'apparaît pas ; un paramètre sans
  provenance hors de la route va dans `x-ossie-unplaced-parameters` ;
- **réponses** : celles déclarées ; à défaut, 200 avec le type de retour (ou sans
  contenu) ;
- **`components/schemas`** : les objets raw référencés, recopiés avec ceux qu'ils
  référencent (nommés par leur titre, la clé départage) ; aucun `$ref` vers un fichier
  raw ; les extensions propres à raw sont retirées, sauf `x-unresolved-type`,
  `x-type-arity`, `x-generic-type`, `x-nullability`, `x-enum-members` ;
- **sécurité** : anonyme → `security: []` ; inconnue → pas de `security` ; exigée →
  une exigence OpenAPI par combinaison d'un rôle de chaque exigence (« ou » = plusieurs
  exigences, « et » = rôles réunis dans une même exigence), pour chaque schéma
  d'authentification nommé, `default` sinon. Les schémas de `securitySchemes` sont
  **déduits** du nom (`x-ossie-inferred`) : le code ne dit pas comment il
  s'authentifie. Les politiques vont dans `x-ossie-policies`, les textes non lus dans
  `x-ossie-authorization-unresolved` ; les dépendances non interprétées dans
  `x-ossie-dependencies`, sans effet sur `security` ;
- **rien n'est perdu en silence** : route inconnue → `x-ossie-unplaced` (nom, verbe,
  fichier, ligne) ; deux points d'entrée pour un même verbe et un même chemin (casse et
  noms de paramètres ignorés) **dans un même contrat** → le premier par fichier, ligne
  et nom est gardé, les autres vont dans `x-ossie-collisions` ; deux contrôleurs qui
  déclarent la même route gardent chacun leur opération, dans leur contrat, sans
  collision signalée ; un objet raw introuvable → `x-ossie-missing-schemas` ;
- **origine** : `info.x-ossie-origin: code` ; `info.x-ossie-module` (le module de la
  classe ou du fichier, absent hors module ; Java et Kotlin partagent leurs modules : une
  classe Java d'un module Gradle `kotlin` y est rattachée) ; `info.x-ossie-class` (le schéma de la
  classe) ou `info.x-ossie-file` (le fichier des fonctions libres) ; chaque opération
  porte `x-ossie-source` (fichier, ligne), `x-ossie-function` et `x-ossie-area` ;
- **attribut de route maison** (ticket 59235e4e) : `x-ossie-route-attribute` (son nom),
  `x-ossie-route-attribute-description` (la description de sa classe) et
  `x-ossie-route-inferred: true` quand seul son nom l'a fait retenir. Ossie ne
  l'interprète pas : le nom dit, par exemple, qu'une opération est publiée à
  l'extérieur.

### Quels modules pour une source

Un module de langage n'est produit que si le **parseur de ce langage est choisi
pour la source** : `csharp` (`.csproj`), `kotlin-java` (Gradle, Maven),
`typescript` (`package.json`), `python` (`pyproject.toml`, `setup.cfg`,
`setup.py`), `sqlserver-projet` (`.sqlproj`). Une source
« contrats OpenAPI » n'a donc pas de module npm même si son dépôt contient un
`package.json`. Retirer un parseur du choix retire ses modules à la collecte
suivante.

### Kotlin / Java : modules Gradle et Maven, méthodes, points d'entrée Spring

Ticket e34e5c29, sur le modèle C# (les fichiers de build sont lus, jamais
exécutés) :

- **modules** (étape du socle `sources/jvm_modules.py`) : un par sous-projet
  Gradle déclaré dans `settings.gradle(.kts)` qui a son `build.gradle(.kts)`, un
  par build Gradle sans `settings`, un par `pom.xml` qui n'est pas un agrégateur
  (`packaging pom`) ; la racine d'un build multi-projets n'est un module que si
  elle a son propre `src/`. Dépendances : `project(":x")`, `projects.x`, et côté
  Maven une dépendance vers le `groupId:artifactId` d'un autre pom de la source.
  Nature : Spring Boot → `web` (avec `spring-boot-starter-web` / `webflux`) ou
  `application`, sinon `library`. Cible : `java17`… Langage : `kotlin` (plugin
  Kotlin ou fichiers `.kt`) ou `java`. Fichier de build illisible :
  `build_file_unreadable` dans le compte rendu, module précédent gardé ;
- **méthodes** (parseur `kotlin-java` 1.2) : `public`, `protected`, visibilité de
  paquet (`internal`) en Java, `internal` en Kotlin ; jamais `private`. Retour
  déballé (`ResponseEntity<T>`, `Mono<T>`, `Optional<T>`… → `T` ; `Flux<T>` →
  liste) ; `suspend` → `async` ; paramètre Kotlin avec valeur par défaut →
  `optional` ;
- **points d'entrée** : HTTP dans une classe `@RestController` / `@Controller`
  seulement (un client Feign n'en est pas un) — `@GetMapping`… et
  `@RequestMapping(method = …)`, route = chemin de la classe + chemin de la
  méthode, `route: null` pour une constante introuvable ou `${…}` ; `@Scheduled` →
  `task` ; `@KafkaListener` / `@RabbitListener` → `message` avec le sujet.

**Contrat HTTP des contrôleurs Spring** (ticket 72995883, parseur `kotlin-java` 1.5) :
les mêmes champs que C# (« Point d'entrée HTTP » plus haut), lus sans compiler ni
exécuter le code (`parsers/jvm_http.py`) :

- **provenance** : `@PathVariable` → chemin, `@RequestParam` → requête,
  `@RequestBody` → corps, `@RequestHeader` → en-tête, `@CookieValue` → cookie,
  `@RequestPart` et `MultipartFile` / `FilePart` → formulaire (chaîne binaire), avec
  leur `name` / `value` (`httpName`). Sans annotation : type simple ou énumération de la
  source → requête, facultatif (règle de Spring). `Pageable` → requête : son schéma
  (objet `page`, `size`, `sort`) se lit, selon OpenAPI (`style: form`, `explode: true`
  par défaut en requête), comme les trois paramètres `page`, `size`, `sort`.
  `HttpServletRequest`, `HttpServletResponse`, `Principal`, `Authentication`,
  `@AuthenticationPrincipal`, `Model`, `BindingResult`… → `in: none`. Un autre objet
  complexe sans annotation (ou `@ModelAttribute`) reste **sans provenance** (non placé
  dans le contrat) : Spring le lit champ par champ, ce n'est pas un corps ;
- **obligatoire** : `@PathVariable` ; `@RequestParam`, `@RequestBody`… par défaut.
  Facultatif : `required = false`, `defaultValue`, `Optional<T>`, type Kotlin nullable
  (`String?`), valeur par défaut Kotlin ;
- **réponses** : `@ResponseStatus` (méthode, sinon classe ; `HttpStatus.CREATED`,
  `201`, constante), `@ApiResponse` / `@ApiResponses` de springdoc (`responseCode`,
  `@Schema(implementation = X.class)`, `@ArraySchema`). Rien de déclaré : pas de
  `responses` (le contrat prend 200 et le type de retour, sans contenu pour `void` /
  `Unit`). `produces` / `consumes` du mapping, celui de la méthode l'emporte sur celui
  de la classe ; `MediaType.APPLICATION_JSON_VALUE`… se lisent ;
- **autorisation** : `@PreAuthorize`, `@Secured`, `@RolesAllowed`, `@PermitAll`,
  `@DenyAll`, sur la classe et la méthode. Par famille (`@PreAuthorize` ; `@Secured` ;
  JSR-250 : `@RolesAllowed`, `@PermitAll`, `@DenyAll`), l'annotation de la méthode
  l'emporte sur celle de la classe ; les familles présentes s'ajoutent (« et »).
  Expressions `@PreAuthorize` découpées sans exécuter de SpEL : `hasRole`,
  `hasAnyRole` (ou), `hasAuthority`, `hasAnyAuthority`, `isAuthenticated()` (`{}`),
  `permitAll()` (anonyme), `denyAll()`, combinées par `and` / `or` / parenthèses. Rôles
  sans le préfixe `ROLE_` ; une autorité est gardée telle quelle. Toute autre
  expression (`#id == principal.id`, `@securite.proprietaire(#id)`, `!`…) garde son
  texte dans `unresolved`, **sans rôle déduit** ; mêlée à un « ou », c'est toute
  l'expression qui est gardée. `@DenyAll` / `denyAll()` : le format n'a pas de champ
  « refusé à tous », l'exigence garde le texte `@DenyAll` dans `unresolved`. Aucune
  annotation : autorisation inconnue. La sécurité centralisée (`SecurityFilterChain`)
  n'est pas lue ;
- **tag** : `@Tag(name = …)` de springdoc sur la classe, sinon le nom de la classe ;
- **constantes** : `static final` (Java, constantes d'interface comprises) et `const
  val` (Kotlin, objets compagnons compris) de la même source se lisent (index
  `constants-kotlin-java.yaml`), entiers compris (`@ResponseStatus(code = X)`) ; une
  constante qui en nomme une autre **du même fichier** (`A + "/v1"`) aussi. Même
  résolution des noms que Python. Introuvable : `route: null`, texte gardé dans
  `unresolved` (rôles). Quand une constante ou une énumération change, les fichiers qui
  la nomment (annotations, paramètres) sont relus.

### TypeScript : modules npm, méthodes, fonctions, points d'entrée NestJS et Express

Ticket f619f4a7, sur le même modèle :

- **modules** (étape du socle `sources/npm_modules.py`, écriture commune
  `sources/project_modules.py`) : un par `package.json` hors `node_modules/` ; la
  racine d'un monorepo (`workspaces`, `pnpm-workspace.yaml`, `lerna.json`) est un
  agrégateur, pas un module, sauf si elle a son propre `src/`. Dépendances : les
  noms des `dependencies` / `devDependencies` / `peerDependencies` /
  `optionalDependencies` qui sont ceux d'un autre paquet de la source (les
  paquets npm externes sont ignorés). Nature : framework serveur ou front dans
  `dependencies` → `web`, script `start` ou `bin` → `application`, sinon
  `library`. Langage `typescript` ou `javascript` ; cible `node20`… ;
- **méthodes** (parseur `typescript` 1.2) des classes **exportées** : jamais
  `private`, `#privées`, accesseurs ni constructeur ; `Promise<T>` → `T` et
  `async` ; paramètre `?` ou avec valeur par défaut → `optional` ;
- **fonctions exportées** (`export function`, `export const f = () => …`) et
  **routes Express** : notées dans l'index `functions-typescript.yaml`, rangées
  par le socle dans le `.extend.yaml` du module ; une route est nommée d'après son
  gestionnaire, sinon « VERBE route » ;
- **points d'entrée** : NestJS (`@Controller('commandes')` + `@Get(':id')` →
  `GET /commandes/{id}` ; `@Cron` / `@Interval` / `@Timeout` → `task` ;
  `@MessagePattern` / `@EventPattern` → `message`) ; Express et routeurs
  semblables (`router.post('/paniers', creer)`) sur un objet nommé comme un
  routeur ou créé par `express()`, `Router()`, `fastify()`, `new Hono()`… Les
  `:id` deviennent `{id}` ; une route non littérale garde son point d'entrée avec
  `route: null`. Le préfixe d'un `app.use('/api', router)` posé dans un autre
  fichier n'est pas recomposé (limite connue).

### Python : modules pyproject, méthodes, fonctions, points d'entrée FastAPI, Flask, Celery

Ticket 3343afe4, sur le même modèle :

- **modules** (étape du socle `sources/python_modules.py`) : un projet par
  dossier — `pyproject.toml`, sinon `setup.cfg`, sinon `setup.py` (lu comme du
  texte, jamais exécuté) ; la racine d'un espace de travail uv sans projet à elle
  est un agrégateur. Dépendances par nom (normalisé PEP 503 : `My_Pkg` = `my-pkg`)
  ou par chemin (sources uv et Poetry `{ path = "../x" }`) ; paquets externes
  ignorés. Nature : FastAPI, Flask, Django… → `web`, Celery… → `worker`, script
  déclaré → `application`, sinon `library`. Cible `python3.12`… ;
- **objets** : en plus des classes de données, **toute classe publique qui a des
  méthodes publiques** a son objet (`x-kind: class`), pour porter ses méthodes ;
- **méthodes** (parseur `python` 1.2) : nom sans `_` initial (ni `__init__`, ni
  `_privee`), hors `@property` ; `self` / `cls` omis ; `@staticmethod` /
  `@classmethod` → `static` ;
- **fonctions publiques de module** et **points d'entrée** : notés dans l'index
  `functions-python.yaml`, rangés par le socle dans le `.extend.yaml` du module.
  FastAPI (`@router.get("/{id}")` avec le `prefix` de l'`APIRouter(...)` du
  fichier ; `api_route(methods=[...])`), Flask (`@app.route(..., methods=[...])`,
  GET par défaut, `@bp.get`, `url_prefix` du `Blueprint(...)` ; `<int:id>` →
  `{id}`), Celery (`@shared_task`, `@app.task` → `task` ; `bind=True` : premier
  paramètre omis). Une route à plusieurs verbes donne une entrée par verbe ; une
  route non littérale garde son point d'entrée avec `route: null` ; seul un objet
  créé dans le fichier par `FastAPI()`, `APIRouter()`, `Flask()`, `Blueprint()`,
  `Celery()` ou nommé comme une application ou un routeur compte. Le préfixe d'un
  `include_router(..., prefix=...)` posé dans un autre fichier n'est pas recomposé.

**Contrat HTTP des routes** (ticket 4adb0ec3, parseur `python` 1.4) : les mêmes champs
que C# (« Point d'entrée HTTP » plus haut), lus sans exécuter le code
(`parsers/py_http.py`) :

- **provenance FastAPI** : `Query()`, `Path()`, `Body()`, `Header()`, `Cookie()`,
  `Form()`, `File()`, en valeur par défaut ou dans `Annotated[T, …]`, avec `alias=`
  (`httpName`) ; un `Header()` sans alias change `_` en `-`, comme FastAPI. Sans
  marqueur : nom présent dans la route → chemin, `UploadFile` → formulaire (chaîne
  binaire), type simple ou énumération de la source → requête, autre type → corps.
  `Depends()`, `Security()`, `Request`, `Response`, `BackgroundTasks` → `in: none`.
  Route illisible : un paramètre simple sans marqueur reste sans provenance ;
- **obligatoire** : chemin ; marqueur sans valeur par défaut ou avec `...` ; paramètre
  sans valeur par défaut. `optional` suit l'appelant (`page: int = Query(...)` est
  obligatoire) ;
- **réponses FastAPI** : `status_code=` (`201`, `status.HTTP_201_CREATED`,
  `HTTPStatus.CREATED`, constante), `response_model=` (à défaut l'annotation de retour ;
  une classe `…Response` n'a pas de schéma ; 204 et 304 non plus), `responses={404:
  {"model": Erreur}}`. Rien de déclaré : pas de `responses` (le contrat prend 200 et le
  type de retour). Champs de formulaire sans fichier : `consumes:
  [application/x-www-form-urlencoded]` ;
- **autorisation FastAPI** : `Security(dep, scopes=[…])` → une exigence par scope (tous
  exigés) ; `Security(dep)` sans scope garde le nom de sa dépendance dans `unresolved`,
  **sans rôle déduit**. Un `Depends(…)` — paramètre, `dependencies=` du décorateur ou de
  l'`APIRouter` du fichier — n'est **pas** une exigence : son nom va dans `dependencies`
  (parseur 1.5, décision de Gael du 14/12/2026), car on ne devine pas ce que fait
  `require_admin`. Sans `Security` : autorisation inconnue. Les dépendances d'une
  dépendance ne sont pas lues ;
- **Flask** : seuls les paramètres de la route sont HTTP, typés par leur convertisseur
  (`<int:id>` → entier, `<float:x>` → nombre, `<uuid:id>` → uuid, sinon chaîne) ; les
  autres → `in: none`. Le corps lu par `request.json` n'est pas déclaré : pas de corps.
  `@login_required`, `@jwt_required()` → authentification exigée sans rôle (`{}`) ;
  `@roles_required("a", "b")` → a **et** b ; `@roles_accepted("a", "b")` → a **ou** b ;
- **tags** : ceux de l'`APIRouter` puis du décorateur ; Flask : le nom du `Blueprint` ;
- **constantes** : `ADMIN = "admin"` de niveau module, attribut de classe ou membre
  d'énumération (`Roles.ADMIN`), déclarés dans la même source, se lisent (index
  `constants-python.yaml`) : `X` écrit dans le module `m` vise `m.X`, sinon toute
  constante qualifiée qui finit par `.X`, lue si toutes ont la même valeur.
  Introuvable : texte gardé dans `unresolved` (autorisation), tel quel (tag), ou
  `route: null`. Quand une constante ou une énumération change, les fichiers qui la
  nomment sont relus.

### Apex : classes d'un dépôt Salesforce, méthodes, points d'entrée REST

Ticket a2f5afa8, sur le modèle C#. Le parseur `apex` lit les fichiers `.cls` ; le
code n'est ni compilé ni exécuté. Grammaire : tree-sitter-sfapex (communautaire,
licence MIT), prise dans le paquet `tree-sitter-language-pack`, épinglé — sa
version entre dans celle du parseur. L'image du serveur n'en compile que la
grammaire Apex, depuis la source de ce même paquet à la même version (ticket
d1b32028, `backend/grammars/apex/README.md`) : le parseur lit pareil sur un poste
et dans l'image.

- **un schéma par type** : classe, interface, énumération, et chaque classe
  **interne**. Clé : le nom en minuscules (`FactureService` → `factureservice`,
  sa classe interne `Ligne` → `factureservice-ligne`). Une classe interne porte le
  nom de la classe qui l'englobe dans `x-namespace` (Apex n'a pas d'espace de noms
  dans le code) ;
- **champs** : les variables et propriétés `public` ou `global`, hors `static`.
  Toute variable Apex peut valoir `null` : rien n'est obligatoire, sauf une
  variable `@InvocableVariable(required=true)` ;
- **types** (noms comparés sans la casse) : `String`, `Id` → `string` ;
  `Boolean` → `boolean` ; `Integer` → `integer` `int32` ; `Long` → `integer`
  `int64` ; `Double` → `number` `double` ; `Decimal` → `number` ; `Date`,
  `Datetime`, `Time` → `string` avec `date`, `date-time`, `time` ; `Blob` →
  `string` `byte` ; `Object` → sans type ; `SObject` → `object` ; `List<T>`,
  `Set<T>`, `T[]` → `array` ; `Map<K, V>` → `object` + `additionalProperties` ;
- **références** : un type du même fichier → `$ref` ; tout autre nom (autre
  classe, objet Salesforce, type de la plateforme) → `x-unresolved-type` avec le
  nom tel qu'écrit, que le socle relie sans tenir compte de la casse à l'objet de
  même nom de la source — `account` pointe vers le schéma `Account` écrit par le
  parseur `sfdx`. `Schema.Account` désigne `Account`. Un nom simple ne vise qu'un
  type de premier niveau ou un objet Salesforce ; une classe interne d'un autre
  fichier se nomme `Externe.Interne`. Un objet absent de la source reste
  `x-unresolved-type` ;
- **description** : le commentaire ApexDoc (`/** … */`) qui précède la déclaration —
  le texte de l'étiquette `@description` s'il y en a une, sinon ce qui précède la
  première étiquette (`@param`, `@return`, `@author`…) ;
- **annotations** (`x-annotations`, et `annotations` d'une méthode) : gardées sous
  leur écriture de référence quelle que soit la casse du code (`@isTest` →
  `IsTest`), avec leurs réglages tels qu'écrits (`urlMapping='/factures/*'`) ;
- **classe de test** : une classe `@IsTest` et ses classes internes portent
  **`x-test: true`** ;
- **méthodes** (`<clé>.extend.yaml`) : `global`, `public`, `protected` ; jamais
  `private` (ce qu'est une méthode sans mot-clef) ni un constructeur. Une méthode
  d'interface a la visibilité de son interface. `@Future` → `async` ;
- **points d'entrée** : HTTP pour les méthodes `@HttpGet`, `@HttpPost`, `@HttpPut`,
  `@HttpPatch`, `@HttpDelete` d'une classe `@RestResource` — route =
  `/services/apexrest` + son `urlMapping`, `route: null` s'il n'est pas un
  littéral ; `task` pour une classe `Schedulable`, `Queueable` ou
  `Database.Batchable` ;
- **fichier qui ne s'analyse pas** : cause `syntax` au compte rendu, avec la ligne
  (`ligne 2 : « ; » attendu`) ; rien n'est écrit pour lui, son dernier schéma
  reste, les autres fichiers continuent. Seules les déclarations sont lues : une
  erreur enfermée dans le corps d'une méthode n'empêche rien. Un même type défini
  par deux fichiers (deux dossiers de paquets) : `sfdx_duplicate` sur les deux ;
- **fichiers pris** : `**/*.cls`. C'est aussi l'extension d'une classe LaTeX ou
  Visual Basic : hors d'un dossier `classes/`, un `.cls` n'est pris que s'il porte
  une déclaration de type Apex ;
- **non lu** : les triggers (`.trigger`), le corps des méthodes, les classes
  d'une org (API Tooling). Pas d'objet module pour un projet Salesforce.

### Projet SQL Server : module `sql`, procédures et fonctions

Ticket 30c55418. Le parseur `sqlserver-projet` produit un **objet module** par
`.sqlproj` : nature `sql`, langage `tsql`, cible lue dans `<DSP>` (`Sql160`…),
dépendances = `ProjectReference` (reliées au module quand le projet est dans la
source). Les tables et les vues lui appartiennent par la règle du projet le plus
proche ; leurs schémas ne changent pas.

Les **procédures stockées** et **fonctions** T-SQL sont les fonctions du module :
le parseur les note par fichier d'origine dans `functions-sqlserver-projet.yaml`,
le socle les range dans le `.extend.yaml` du module. Seul l'**en-tête** est lu
(nom qualifié `schéma.nom`, paramètres, `RETURNS`), jamais le corps.

```yaml
functions:
- annotations:
  - PROCEDURE
  name: dbo.LireCommande
  parameters:
  - name: '@Id'
    schema:
      format: uuid
      type: string
      x-db-type: UNIQUEIDENTIFIER
    type: UNIQUEIDENTIFIER
  - name: '@Statut'
    optional: true
    schema:
      maxLength: 50
      type: string
      x-db-type: NVARCHAR(50)
    type: NVARCHAR(50) OUTPUT
  source:
    file: db/Boutique.Database/Programmabilite/LireCommande.sql
    line: 1
  visibility: public
```

- `annotations` : `PROCEDURE` ou `FUNCTION` ; `visibility` : toujours `public` ;
- paramètre : nom avec son `@`, type tel qu'écrit (suivi de `OUTPUT` / `READONLY`),
  `schema` sa forme JSON Schema (comme une colonne), `optional` s'il a une valeur
  par défaut ;
- fonction : `returns.type` (type rendu, ou `TABLE` pour une fonction table) ;
- en-tête illisible : la procédure est laissée de côté et signalée dans le compte
  rendu de collecte (`sql_routine_unreadable`) et dans le journal ; les autres
  sont écrites.

### Vue d'un module : `module-<chemin>.view.yaml`

La **personnalisation de l'affichage** du module dans la vue « Application » :
pour commencer, les **ancres des connecteurs** de chaque lien qui part du module
(indexé par le `$id` du module d'arrivée).

Depuis la bascule de raw en base (ticket 1e5b3664), deux choses sont séparées :

- les **liens** du module se calculent à la lecture, depuis son schéma collecté (en
  base) : ils suivent la dernière collecte, rien ne les écrit ;
- seules les **ancres choisies** à l'écran sont gardées, travail humain dans le dépôt,
  hors de raw : `sources/<source>/views/<clé du module>.view.yaml`, avec les seuls liens
  dont une ancre a été déplacée (un lien remis à `auto` aux deux bouts perd son entrée,
  et le fichier disparaît quand il n'en garde plus). Un `.view.yaml` resté sous `raw/`
  n'est plus lu.

Le fichier, quand il existe :

```yaml
links:
  module-src-boutique-domain-boutique-domain.schema.yaml:
    from: auto
    to:
      at: 0.5
      side: top
  module-src-boutique-infra-boutique-infra.schema.yaml:
    from: auto
    to: auto
```

- `auto` = ancre calculée par la vue ; sinon `side` (`top`, `right`, `bottom`,
  `left`) et `at` (position le long du côté, de 0 à 1) ;
- la collecte n'écrit plus de `.view` : un lien disparu n'est plus affiché, un lien
  nouveau prend `auto` ;
- un `.view` absent n'empêche rien : la vue prend les valeurs par défaut ;
- écrit dans le brouillon de la personne quand elle déplace une ancre à l'écran
  (ticket a1fd0663, capacité `sources:collect`) : **seule l'entrée du lien
  change** ; « Ancre calculée » retire l'entrée.

## Exception : `raw/docs/`

Le validateur des conventions **ne s'applique pas** à `sources/<slug>/raw/docs/`
ni à `docs-index.yaml` : les documents (Markdown…) sont recopiés tels quels et ne
sont pas des schémas.
