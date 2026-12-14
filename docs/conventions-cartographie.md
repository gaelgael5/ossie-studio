# Conventions — cartographie (types, objets, relations, modèles, processus)

Epic « Cartographie — types et objets » (docflow 65d94dd0), enablers f8167ae1 (format)
et 0e088eaa (catalogue ArchiMate 3.2, règles de relation, points de vue).
On garde la **sémantique** d'ArchiMate 3.2, pas son format de fichier : tout est en
YAML dans l'espace Git, sous `cartographie/`. Code : `backend/src/ossie_studio/cartographie/`.

## Le catalogue ArchiMate (livré avec l'application)

`cartographie/archimate-3.2.yaml`, à côté du code (pas dans l'espace Git) : les
**61 éléments** d'ArchiMate 3.2 (stratégie, métier, application, technologie,
physique, motivation, mise en œuvre et migration, regroupement, lieu, jonction) et
ses **11 relations**. Pour chaque type : `kind` (`element` ou `relation`), `layer`
(couche d'un élément), `label` (libellé français, nom par défaut d'un nouveau type
de l'espace), `definition` (une phrase en français, pour la fenêtre « Ajouter un
type ») et `attributes`, les attributs propres au type, avec pour un attribut à
valeurs fermées les **valeurs ArchiMate** (stockées) et leur **libellé français**
(affiché), et `unset`, le libellé affiché quand l'attribut est absent :

```yaml
Access:
  kind: relation
  label: Accès
  definition: Un comportement lit ou écrit une information.
  attributes:
    acces:
      label: Sens de l'accès
      values: {Read: lecture, Write: écriture, ReadWrite: lecture-écriture}
      unset: non précisé
```

Quatre types ont des attributs propres ; leurs noms sont **ceux du contrat
d'`urban-archimate`** (décision de Gael du 26 novembre), qui reprend le format
d'échange de l'Open Group :

| Type | Attribut | Valeurs | Absent |
|---|---|---|---|
| Accès (`Access`) | `acces` | `Read`, `Write`, `ReadWrite` | non précisé |
| Influence (`Influence`) | `modificateur` | texte libre (`+`, `++`, `-`…) | — |
| Association (`Association`) | `dirigee` | booléen | non dirigée |
| Jonction (`Junction`) | `jonction` | `And`, `Or` | et |

L'**icône** d'un type est `cartographie/icons/<type>.svg` : le pictogramme ArchiMate
dessiné d'un trait (`currentColor`, sans couleur de couche), 24 × 24. Le catalogue
porte aussi le libellé français des couches et des **points de vue**.

Ossie est la **source unique** de ce catalogue et des règles de relation
(décision de Gael) : le composant de dessin `urban-archimate` n'en tient pas de
copie, il pose la question à Ossie par ses délégués (`allowedRelations`…).

## Règles de relation et points de vue

On ne retape pas l'annexe des relations de la spécification : on lit la table
d'**Archi** (l'outil ArchiMate de référence, co-maintenu avec The Open Group),
recopiée telle quelle dans `cartographie/archi/` avec sa licence MIT (commit et
procédure de mise à jour dans `archi/README.md`). Code : `cartographie/rules.py`.

- `allowed_relations(source, cible)` : les types de relation permis entre deux types
  ArchiMate, dans l'ordre du catalogue. Une relation prise comme extrémité vaut le
  concept `Relationship` d'Archi : d'un Objet métier vers une relation de Flux, seule
  l'association est permise. `outgoing` / `incoming` donnent toutes les cibles ou
  toutes les sources possibles d'un type.
- Entre deux **objets de l'espace** (`space.allowed_between`), un type de l'espace suit
  le type ArchiMate sur lequel il repose (`x-archimate`) ; `space.relation_types_between`
  donne les types de relation **de l'espace** que l'on peut créer entre eux (ce que
  proposent « + Relier… » et le délégué des relations permises du diagramme).
- **Points de vue** (`viewpoints()`) : les 25 points de vue d'Archi ; identifiant =
  celui d'Archi avec des tirets (`application-cooperation`), comme dans les modèles
  d'`urban-archimate`. Comme dans Archi : un point de vue sans élément (`layered`) les
  autorise tous ; le regroupement, la jonction et toutes les relations sont permis
  partout.

### La page « Liaisons » (ticket 12fd37ad)

`/cartographie/liaisons` (menu « Cartographie ▾ », après Objets), lecture avec
`cartographie:read`. Une matrice des **types d'objet** de l'espace (lignes : source,
colonnes : cible ; les types de relation remplissent les cases), rendue par la grille de
la vue « Matrice » (`MatrixGrid`, `MatrixView.tsx`). Route `GET …/cartographie/liaisons`
(`api/cartographie_liaisons.py`), calcul `cartographie/liaisons.py`, sur la vue de la
personne (brouillon compris) ; aucune règle n'y est refaite :

- onglet « Permises par ArchiMate » : par couple, `allowed_relations` des deux types de
  base (lettres de la table d'Archi : `c g i r v a n t f s o`), et les écarts de la règle
  effective (`desactives`, `ajoutes`) ; une lettre est en gras quand un type de relation de
  l'espace la porte pour ce couple, « + » signale un couple ajouté hors ArchiMate. Le
  détail d'une case mène à « Nouvelle relation » entre deux objets du couple ;
- onglet « Réellement reliées » : par couple et par type de relation, les relations
  existantes ; une relation signalée `relation_not_allowed` à la lecture est mise en
  évidence. Une relation dont une extrémité est une relation est listée à part
  (`hors_matrice`).

## Un type de l'espace

`cartographie/types/<slug>.schema.yaml` — un type ArchiMate et un nom donné par la
personne. Plusieurs types peuvent reposer sur le même type ArchiMate.

```yaml
title: Processus de vente
x-archimate: BusinessProcess
type: object
properties:
  canal:
    type: string
    enum:
    - site
    - magasin
  volume_jour:
    type: integer
```

- `title` : le libellé ; le **slug** (nom du fichier) suit la règle de l'application
  et est **figé** (renommer change `title`, pas le fichier) ;
- `x-archimate` : le type ArchiMate, **figé** ;
- `x-details` (facultatif) : les standards des documents qui détaillent les objets du
  type ; absent, le type n'a pas de document de détail. Une valeur seule s'écrit telle
  quelle (`x-details: dmn`) ; un type qui en accepte plusieurs porte une liste
  (ticket 2e089666) :

  ```yaml
  x-details:
  - bpmn
  - dmn
  ```

  Chaque standard n'est permis que sur certains types ArchiMate (`DETAIL_BASES`,
  `cartographie/model.py`) :

  | `x-details` | Document | Types ArchiMate |
  |---|---|---|
  | `bpmn` | processus BPMN | Processus métier |
  | `dmn` | décision DMN | Processus métier |
  | `sequence` | diagramme de séquence | Interaction métier, Interaction applicative |

  Valeur inconnue ou non permise sur le type : signalée à la lecture, refusée à l'écriture.
  Le catalogue servi à l'écran donne, pour chaque type ArchiMate, les standards permis
  (`details`) : la fenêtre « Ajouter un type » les propose, le premier par défaut. Un type
  sur Processus métier écrit avant le repère `cartographie/format.yaml` se lit `bpmn`
  (tickets 2b16e67b et 53812186).

  **Diagrammes associables** (ticket 2e089666, qui lève le gel à la création) : le bloc de
  l'onglet « Résumé » de l'écran d'un type liste les standards acceptés, avec le nombre de
  documents rattachés à des objets du type (`detail_documents` du détail d'un type,
  `cartographie/detail_documents.py`) ; on en ajoute (seuls ceux permis pour le type
  ArchiMate de base sont proposés) ou on en retire, puis on enregistre le type. Retirer un
  standard qui a des documents rattachés est refusé (`carto_type_details_in_use`, 409,
  `documents` : standard, clé, nom, objet détaillé) : on les détache ou on les supprime
  d'abord. Un document qui omet `x-details` garde les standards actuels ; une liste vide
  les retire tous. Les réponses de l'API (`details` des types et des objets) donnent la
  liste des standards effectifs. Les écrans Processus, Décisions et Séquences disent en
  tête « Se rattache à : » et les types qui acceptent leur standard ;
- `properties` / `required` : seulement les **propriétés ajoutées** (mêmes types
  que le modèle d'un référentiel : texte, date, liste de valeurs, nombre, booléen,
  objet, tableau ; noms en minuscules, chiffres et `_`) ; la base — clé, nom,
  documentation, attributs propres au type ArchiMate — vient du catalogue et n'est
  pas réécrite ; une propriété ajoutée ne peut pas porter le nom d'un attribut
  ArchiMate du type.

### Liens vers les référentiels (ticket 43478978)

`cartographie/types/<slug>.extend.yaml` — à côté du type, pas dans son JSON Schema
(Gael : « on fait propre puisqu'on n'est plus tenu de respecter des schémas JSON ») :

```yaml
referentiels:
- referentiel: pays
  proprietes:
    pays_livraison: code        # propriété du type: propriété de la clé du référentiel
- referentiel: sites            # clé composée : une propriété du type par partie
  proprietes:
    site_pays: pays
    site: site
```

- un lien couvre **toute la clé** du référentiel, avec des propriétés de même type
  simple (une énumération ou une date sont des chaînes) ; une propriété du type
  n'est liée qu'à un seul référentiel ; attributs ArchiMate compris ;
- n'importe quel référentiel peut être visé, quels que soient ses **tags**
  (`x-tags` du modèle du référentiel : étiquettes libres, « entreprise »,
  « contrainte »…) ;
- réglé dans l'onglet « Propriétés » de l'écran du type, bloc « Liens vers les
  référentiels », enregistré à chaque ajout ou retrait (`cartographie.space.save_links`,
  refus `type_links_invalid` avec les problèmes) ; sans lien, le fichier disparaît ;
- une propriété liée renommée : le lien suit ; retirée : refusé (`property_linked`) ;
  son type changé pour un autre que la clé : refusé (`type_invalid`) ; le type
  supprimé : son fichier d'extension aussi ;
- **valeur absente** du référentiel : refusée à l'écran et par l'agent quand elle est
  nouvelle (`object_invalid`, problème `property_referentiel_unknown`, détail
  « <référentiel> : <valeur> ») ; une valeur inchangée qui a quitté le référentiel
  n'est pas refusée, elle est signalée ; à l'import, la ligne est taguée et la
  personne peut la refuser (`docs/conventions-imports.md`) ;
- la fiche d'un objet choisit la valeur dans une liste des valeurs du référentiel (une
  clé composée d'un coup) et mène à la valeur (`/referentiels/<nom>?valeur=…`) ;
- l'agent lit le lien dans `read_schema` (`x-referentiel` sur la propriété,
  `extras.referentiels`).

### Identifiant généré (epic d7de066e, ticket 7734ac1c)

La règle qui calcule la clé des objets créés d'un type, activable type par type, dans le
même fichier d'extension (section `identifiant`) :

```yaml
identifiant:
  actif: true
  formule: upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))
```

- `formule` : une expression JSLT (moteur urban-json) avec trois fonctions d'Ossie,
  `sequence("<compteur>")`, `object(<clé>, <type ou null>)` et `type()`
  (`cartographie/key_rules.py`) ; une règle désactivée garde sa formule ;
- réglée dans le Résumé de la fiche du type (bloc « Identifiant généré » : case, formule,
  « Tester » sur un objet du type, par l'aperçu qui ne tire aucun numéro), enregistrée
  avec le type ; à la première activation, l'écran préremplit la formule ci-dessus avec
  le trigramme du type ;
- une formule qui ne s'analyse pas, ou une règle active sans formule, est refusée
  (`type_invalid`, problème `key_rule_*` sur `formule`) ; un écrivain qui réécrit le type
  sans la règle la garde ; l'agent la lit et l'écrit dans `carto_type` (`x-identifiant`) ;
- changer ou désactiver la règle ne touche à aucune clé existante.

À la création d'un objet d'un type à règle active (ticket bf0709ed,
`cartographie/key_generation.py`) :

- la clé ne se saisit pas : le champ, en lecture seule, montre l'aperçu de la formule (numéro
  fictif `0`), relu quand la saisie s'arrête ; la création l'envoie vide ;
- à l'enregistrement, la formule est évaluée une fois sur l'objet tel qu'il est rempli, puis
  la clé obtenue est cherchée dans le type (vue de la personne, fichiers compris) ; prise,
  la formule entière est réévaluée (nouveaux numéros). Deux essais de suite qui donnent la
  même clé : refus « identifiant déjà pris » (`key_rule_key_taken`) ; au plus autant
  d'essais que de clés du type, plus un (`key_rule_attempts`) ;
- refus, rien d'écrit : la formule ne s'évalue pas (`key_rule_failed`, avec la raison du
  refus de la règle), la clé n'a pas la forme d'une clé (`key_rule_key_invalid`) ;
- même calcul pour l'écran (fiche de création, « Relier », « Rattacher »), l'API (création
  sans clé) et les agents (`carto_objet` créé sans `key` dans l'identité) ; une clé envoyée
  est gardée telle quelle ; les imports ne calculent rien (leur formule vit dans le template
  de l'import, ticket b2dbad17 : voir `conventions-imports.md`) ;
- dans une formule, `object()` accepte aussi `type/CLÉ` (l'extrémité d'une relation).

## Un objet, une relation

Un fichier par objet : `cartographie/objets/<slug du type>/<clé en minuscules>.yaml`.
La personne ne choisit pas le fichier : son chemin se déduit du type et de la clé,
tous deux figés, donc il ne change jamais.

```yaml
cle: PRC-PRISE-COMMANDE
type: processus-de-vente
nom: Prise de commande
documentation: |
  Du panier validé jusqu'à la commande **enregistrée et confirmée**.

  - contrôle du stock disponible ;
  - envoi de la confirmation par courriel.
proprietes:
  canal: site
  volume_jour: 160
```

Une **relation** est un objet comme les autres, avec `source` et `cible` (objets ou
relations, désignés par `<slug du type>/<CLÉ>`) :

```yaml
cle: REL-PRISE-COMMANDE-ECRIT-COMMANDE
type: acces
source: processus-de-vente/PRC-PRISE-COMMANDE
cible: objet-metier/OBJ-COMMANDE
nom: Écrit la commande
proprietes:
  acces: Write
```

- **clé fonctionnelle** : majuscules, chiffres et tirets, **unique dans son type**,
  **figée**. L'identité d'un objet est **(type, clé)**, écrite `<type>/<CLÉ>` : deux
  types peuvent porter la même clé (ticket 421832ee, Gael : « On ne peut pas garantir
  dans les imports que les clefs que nous définissons sont uniques à travers tous les
  types. On assure l'unicité uniquement dans un type. »). La fiche d'un objet est
  `/cartographie/objets/<type>/<CLÉ>` (écran et API) ;
- **extrémités d'une relation** : `<type>/<CLÉ>`. Une clé seule (forme d'avant) se lit
  encore quand elle n'existe que dans un type, et la relation est réécrite en
  `type/CLÉ` à sa prochaine écriture (pas de réécriture en masse). Présente dans
  plusieurs types, elle est signalée sur la relation (`relation_endpoint_ambiguous`),
  sans bloquer le reste de l'espace ;
- `documentation` : du markdown (rédigé avec BlockNote) ;
- `proprietes` : attributs ArchiMate (valeurs ArchiMate, jamais le libellé
  français) et propriétés ajoutées, validés par le schéma du type ; rien d'autre
  n'est accepté ; une propriété facultative vide n'est pas écrite ;
- ordre des clés **fixe à la création** du fichier (`cle`, `type`, `source`,
  `cible`, `nom`, `documentation`, `proprietes`, `tags`, `locked`) ; ensuite le
  fichier est réécrit **en aller-retour** (`roundtrip.py`) : seules les lignes qui
  changent bougent, les commentaires restent, une clé ajoutée va à la fin — ou à sa
  place alphabétique si les clés existantes sont triées. Deux objets de même contenu
  peuvent donc avoir des fichiers aux octets différents selon leur histoire ; un
  enregistrement sans changement ne modifie aucun octet (décision de Gael du
  9/12/2026, ticket 19102d5c : l'aller-retour l'emporte sur l'ordre fixe) ;
- **dates et auteurs** : tirés de l'historique Git de la branche, jamais stockés ;
  un fichier du seul brouillon est « non publié » ;
- **supprimer** un objet supprime son fichier ; refusé tant qu'une relation l'utilise.

## Signalements à la lecture

`cartographie.space.read_cartographie` lit toute la cartographie d'une branche et
signale : fichier illisible ; objet rangé hors de `cartographie/objets/<type>/`
(`object_misplaced`) ou sous le dossier d'un autre type (`object_wrong_folder`) ;
clé différente du nom du fichier (`object_key_mismatch`) ; **clé en double dans un
même type** (`object_key_duplicate` — aucune écriture n'est acceptée tant que ce
n'est pas corrigé ; deux types qui portent la même clé n'en sont pas une) ; extrémité
de relation absente (`relation_endpoint_unknown`) ou désignée par une clé seule
présente dans plusieurs types (`relation_endpoint_ambiguous`) ; relation
que les règles d'ArchiMate ne permettent pas entre les types de ses extrémités
(`relation_not_allowed`, avec « source -> cible : relation ») ; propriété
hors du schéma (`property_invalid`, `property_unknown`, `property_required`, avec
la propriété en cause) ; type inconnu ou mal formé. Liens vers les référentiels
(ticket 43478978) : fichier d'extension illisible (`type_extend_unreadable`) ou sans
type (`type_extend_orphan`), lien cassé (`referentiel_link_unknown`,
`referentiel_link_incomplete`, `referentiel_link_type_mismatch`,
`referentiel_link_field`, `referentiel_link_taken`, sur le fichier d'extension), et
valeur d'un objet absente du référentiel lié (`property_referentiel_unknown`, sur
l'objet : signalée sur sa fiche).

## Écriture

Dans le brouillon de la personne (`cartographie.service.CartographieTarget`), comme les
sources, les référentiels et les modèles, sur toute branche, racine comprise ; rien
n'atteint la branche avant la publication. L'écran « Cartographie » et ses routes
(`api/cartographie.py`) passent par là. Refus nommés (`CartographieError`) :
`type_exists`, `type_not_found`, `type_archimate_frozen`, `type_invalid`,
`object_key_taken`, `object_not_found`, `object_type_frozen`, `object_invalid`,
`object_keys_duplicate`, `object_in_use`, `property_in_use`, `type_objects_invalid`,
`type_in_use`, `type_links_invalid`, `property_linked`. Une relation non permise est refusée (`object_invalid`, problème
`relation_not_allowed`).

Modifier un type ne doit jamais rendre ses objets invalides : retirer une propriété
qu'ils utilisent est refusé (`property_in_use`, avec le nombre d'objets), comme toute
autre modification qui casserait leurs valeurs (`type_objects_invalid`). Un type ne
se supprime pas tant qu'il a des objets (`type_in_use`).

## Un modèle (diagramme) : trois fichiers

Epic « Cartographie — modèles et vues » (docflow 4976292f), enabler e338fe14. Code :
`cartographie/diagram.py`. Les structures sont **celles du composant `urban-archimate`**
(son `docs/contrat.md`) : Ossie relit le JSON Schema livré avec le paquet Python
(`urban_archimate.STATIC_DIR / "hydrated-model.schema.json"`) pour contrôler la forme
des trois fichiers ; le modèle stocké est le modèle hydraté sans les `data`.

- **Le modèle** — `cartographie/modeles/<slug>.modele.yaml` : `id` (clé), `nom`,
  `description`, `regles` (chemin), `graphique` (chemin), `documents` (chemins des
  objets chargés), `elements` et `relationships` (clés retenues), `vues` (`id`, `nom`,
  `point_de_vue` facultatif, `noeuds`, `connexions`). Un nœud a son propre `id` et
  porte un `element` (clé), une `note` ou un `cadre`, avec ses `enfants` ; une
  connexion porte `relationship` (clé), `de` et `vers` (identifiants de nœuds).
  **Ni coordonnée ni contenu d'objet** (décisions de Gael).
- **Le fichier de règles** — `cartographie/regles/<slug>.rules.yaml` : `lang`,
  `defaut` (facultatif), `elements` et `relationships`, des blocs rangés par `type`
  (slug d'un type de l'espace ; à défaut, un type ArchiMate) avec `name`,
  `documentation`, `properties` (`propertyDefinitionRef`, `value`) et les attributs
  ArchiMate (`accessType`, `modifier`, `isDirected`…). Une valeur est un chemin dans
  l'objet (`$.nom`, `$.proprietes.acces`) ou un littéral. **Règle d'un objet** : celle
  de son type, sinon celle de son type ArchiMate (`x-archimate`), sinon `defaut`
  (`diagram.rule_block`). Les définitions de propriété et l'identifiant ArchiMate ne
  sont pas stockés : le composant les déduit (schéma du type, clé).
- **Le fichier graphique** — `cartographie/modeles/<slug>.graphique.yaml`, un par
  modèle (son chemin est imposé) : `vues.<vue>.noeuds.<nœud>` (`x`, `y` ou `relatif`,
  `dx`, `dy` ; `l`, `h`) et `vues.<vue>.connexions.<connexion>` (`ancre_source`,
  `ancre_cible` parmi gauche/droite/haut/bas, `points`, `libelle`).

**La règle par défaut** (enabler 00d7cd6d, `diagram.default_rule`) est livrée avec
Ossie et s'applique à tout objet sans règle propre : `name` ← `$.nom`, `documentation`
← `$.documentation`, chaque attribut propre à un type ArchiMate ← la même propriété
de l'objet sous son nom du format d'échange (`accessType` ← `$.proprietes.acces`,
`modifier` ← `$.proprietes.modificateur`, `isDirected` ← `$.proprietes.dirigee` ; le
catalogue porte ce nom, `exchange`), et chaque propriété ajoutée à un type de l'espace
← une propriété ArchiMate du même nom. Elle n'est **jamais écrite** dans un fichier :
elle est mise dans le bloc `defaut` du modèle hydraté (`with_default`), sauf si le
fichier de règles a son propre `defaut`. Le composant ne reçoit donc jamais de modèle
sans `defaut`. Créer un modèle dont le fichier de règles n'existe pas le crée vide
(`lang: fr`). La jonction (élément) transmet son type par `junctionType` ←
`$.proprietes.jonction` (`urban-archimate` 0.1.2 et plus).

**Écriture déterministe** : clés dans l'ordre du contrat, valeurs vides omises, une
géométrie par ligne (`N1: {x: 40, y: 60, l: 320, h: 180}`), un nombre entier écrit en
flottant redevient entier. Déplacer un nœud ne change donc qu'une ligne, du seul
fichier graphique. Le graphique est réécrit dans l'ordre du modèle, sans les entrées
qui ne correspondent à rien.

**Contrôles à la lecture** (`diagram.read_diagram`), chacun avec l'identifiant en cause
(`detail`) et sa place dans le fichier (`field`) — les cinq du contrat :
`model_key_without_document` (clé retenue absente des documents),
`model_relation_end_not_retained`, `model_node_not_retained`,
`model_connection_not_retained`, `model_connection_node_unknown`,
`model_document_unused`, et `graphic_entry_unknown` (avertissement : ignorée,
jamais un refus). En plus : forme (`model_invalid`, `rules_invalid`,
`graphic_invalid`), fichier absent ou illisible (`*_missing`, `*_unreadable`),
document absent ou en double, clé répétée, élément qui est une relation (ou
l'inverse), vue, nœud ou connexion en double, point de vue inconnu, chemin des règles
ou du graphique hors de sa place ; dans les règles, type inconnu, dans la mauvaise
section ou réglé deux fois, chemin de valeur mal écrit.

**Écriture** (`save_diagram`, `save_rules`) : refus nommés `model_exists`,
`model_not_found`, `model_id_taken`, `model_slug_invalid`, `model_invalid`,
`rules_invalid` ; rien n'est écrit en cas de refus. **Hydratation** (`hydrate`) : le
modèle que reçoit le composant (règles, graphique, schémas des types présents et
objets avec leur `data`) ; un modèle incohérent est refusé (`model_invalid`, 409).

**Onglet « Modèles »** (ticket 5a05c7bb, `api/cartographie_models.py`) : `GET
…/cartographie/modeles` (vignettes : aperçu de la première vue, vues, nombres, clés
retenues pour « contient l'objet », documents sans objet retenu, problèmes, dates
tirées de l'historique du modèle et de son graphique, état du brouillon ; et les
fichiers de règles), `POST` (créer : identifiant `MOD-<SLUG>`, première vue
`VUE-<NOM>`, fichier de règles créé vide s'il manque), `GET …/{slug}` (avec les
problèmes), `DELETE …/{slug}` (le modèle et son graphique, jamais les objets ni le
fichier de règles). Un objet retenu par un modèle ne se supprime pas
(`object_in_model`, avec le nom des modèles) ; sa fiche liste ses modèles. Le
journal d'audit compte un modèle et son graphique pour un seul objet (`carto_model`).

**Ouvrir un modèle** (ticket f5421cc7) : la page `/cartographie/modeles/<slug>` crée
l'élément `<urban-archimate>` (chargé une fois depuis `/api/archimate/urban-archimate.js`,
`cartographie/urbanArchimate.ts`), lui passe le modèle hydraté (`GET …/{slug}/hydrate`)
et ses délégués : `toolbox` → `GET …/{slug}/outils?point_de_vue=` (objets existants
par type avec le pictogramme de leur type ArchiMate, puis les relations existantes ;
le point de vue filtre ; aucun outil de création), `drop` → `GET …/{slug}/pose/{clé}`
(objet, schéma de son type, bloc de règles), `allowedRelations` → `GET
…/objets/{type}/{clé}/relations-permises?cible=<type>/<CLÉ>` (types de relation de
l'espace avec leur `type_schema`). Le composant désigne un objet par la clé de son
nœud ; l'écran la traduit en `type/CLÉ` par les documents du modèle. Un outil de la
boîte porte `type/CLÉ` (le composant le rend tel quel au délégué de pose). Un modèle
ne retient pas deux objets de même clé (`model_key_ambiguous`) : son format ne change
pas, ses clés se lisent par ses `documents`. Un modèle « à nettoyer » s'ouvre sans ses documents inutiles ; tout
autre problème refuse l'ouverture (`model_invalid`, 409). Sans le droit
« Cartographie : modifier », le diagramme est en lecture seule. Le thème suit Ossie
par le raccord `urban-archimate { --ua-* }` de `styles.css` (repris du contrat).

**Enregistrer un modèle** (ticket c3dd045c) : « Enregistrer » (ou Ctrl+S) envoie ce
que rend `save()` du composant à `PUT …/modeles/{slug}` (`diagram.save_drawing`), en
une seule écriture du brouillon : chaque nouvelle relation est créée comme tout objet
(clé unique, schéma du type, relation permise ; refus `model_relation_refused` avec
sa clé et la raison), ses documents sont ajoutés au modèle, puis le modèle et son
graphique sont écrits après les contrôles du format. Un refus, à quelque étape que ce
soit, n'écrit rien (la vue du brouillon est reconstruite). Un fichier n'est réécrit
que si son contenu change : un fichier écrit à la main garde sa forme, et un
déplacement ne touche que le graphique. Après l'enregistrement, le modèle est
réhydraté (les nouvelles relations deviennent des objets existants).

**Inspecteur du diagramme** (ticket 5468fbed) : le panneau de propriétés du composant est
masqué (`no-properties`) ; à droite du diagramme, l'inspecteur d'Ossie montre l'objet de
l'élément ou de la relation sélectionné (événement `selection`). Les objets qu'on y
modifie (nom, documentation, propriétés) restent dans la page et partent avec le modèle
dans `objets` (`[{ref: "type/CLÉ", name, documentation, properties}]`) : la même
écriture du brouillon, écrits d'abord avec les contrôles de leur fiche (`save_object`) ;
un refus nomme l'objet (`model_object_refused`, avec la raison et les problèmes) et
n'écrit rien. Limites du composant jusqu'à urban-archimate 0.1.3 (la 0.2.0 signale toute la sélection et sait `updateObject`) : la sélection ne portait que
le premier élément sélectionné, et le libellé d'un objet renommé dans l'inspecteur ne se
met à jour sur le dessin qu'après l'enregistrement (rechargement du modèle).

**Plusieurs objets sélectionnés** (ticket 85ad9e27) : le clic droit sur le dessin ouvre le
menu du composant (« Tout sélectionner ») et Ctrl + A (Cmd + A sur Mac) sélectionne toute la
vue quand le dessin a le focus ; le geste est dans urban-archimate (0.12.0), Ossie ne
l'écoute pas. L'inspecteur lit tous les objets de l'événement `selection` (`elements`) :
dès qu'il y en a plusieurs, il montre leur nombre par genre (« Sélectionnés : 3 éléments,
2 relations, 1 note ») au lieu de la fiche du premier. Les modifier d'un coup n'est pas
prévu. Pendant un enregistrement, le dessin est `inert` : ni le menu ni le raccourci n'y
agissent.

**Copier-coller entre vues** (ticket 5c7290d2) : le copier et le coller sont dans
urban-archimate (0.12.0) ; Ossie fournit le délégué `paste`. Les clés collées partent
en un seul appel, `POST …/modeles/{slug}/coller` (`{point_de_vue, objets: ["type/CLÉ"]}`,
`diagram.paste`), qui rend la même chose qu'une pose (objet, schéma de chaque type
une fois, bloc de règles du type) et ce qu'il refuse, avec un code : `object_not_found`
(l'objet n'existe plus) ou `viewpoint_forbidden` (son type est interdit par le point de
vue de la vue cible). Le composant affiche lui-même le compte rendu ; l'écran traduit la
raison. Coller n'écrit rien : seul « Enregistrer » ajoute les objets au modèle, comme
après une pose. Pour coller dans un autre modèle, la page garde les `type/CLÉ` de la
dernière copie (événement `copy`) : une clé copiée désigne le même objet, même si le
modèle cible a un autre objet de même clé. Droit requis : « Cartographie : lire », comme
la pose.

**Éléments génériques (maquette)** (ticket 4a43e2d2, urban-archimate 0.12.0) : pour
maquetter avant de créer les objets. Dans la boîte à outils, chaque type d'élément commence
par son élément générique (outil `generique:<type>`, nommé comme le type, pictogramme
pointillé) ; un type sans objet a donc aussi son groupe. Le composant le pose seul, sans
délégué : un nœud `generique: {type, archimate, nom}`, dessiné en pointillé avec la mention
« maquette », renommé par double-clic comme une note. Un lien tracé depuis ou vers un
générique est un lien dessiné seulement (connexion `generique` au lieu de `relationship`) :
ses types viennent de `GET …/modeles/{slug}/liens-dessines?source=<type>&cible=<type>`
(délégué `allowedGenericRelations`, la règle effective entre les deux types). Ni l'un ni
l'autre ne crée d'objet ou de relation dans la cartographie. L'inspecteur montre la fiche
du générique : « Rattacher à un objet… » (`attachGeneric`, délégué `attach`) ouvre la
fenêtre « Rattacher » des processus sur `GET …/{slug}/rattachables?archimate=&type=` (les
objets des types de même type ArchiMate, le type du générique en tête, sans création
d'objet), puis l'objet choisi revient par la pose et prend la place du générique ; le modèle
le retient comme une pose ordinaire. « Associer à une relation… » (`associateLink`), permis
quand les deux bouts sont des objets, ouvre la fenêtre « Relier » : la relation est choisie
ou créée comme pour un tracé ordinaire et prend la place du lien. Contrôles à la lecture
(les mêmes que le composant) : un lien dessiné relie deux éléments, jamais une note ou un
cadre (`model_link_end_not_element`) ; une relation ne touche jamais un générique
(`model_relationship_on_generic`). Un modèle avec des génériques est valide et se publie ;
la vignette (`kind: generique`), le résumé d'un modèle et `list_documents(kind:
carto_modele)` les comptent (`generics: {elements, links}`). Les exports Mermaid et
PlantUML les montrent marqués « maquette » (sous-titre « type · maquette », bordure
pointillée en Mermaid ; « «maquette» » sur le libellé d'un lien) et les comptent
(`generics`, repris par `snapshot_model`) ; `read_document` rend le modèle tel qu'écrit,
`generique` compris. Un modèle sans générique est relu et réécrit à l'identique.

**Lecture des modèles par l'agent** (primitives communes, ticket 2113e7bc, qui
remplacent `list_carto_models` et `get_carto_model` du ticket be89037a) :
`list_documents(kind: carto_modele)` (nom, description, nombre d'objets et de relations
retenus, vues et points de vue, fichier de règles, problèmes ; filtre `contains` = une
clé : les modèles qui la retiennent) et `read_document(kind: carto_modele)` (le modèle
tel qu'il est écrit : objets et relations retenus, vues, nœuds, connexions). Le dessin
est un document à part (`carto_graphique`), jamais mêlé au modèle.

**Le composant** est servi par l'application sous `/api/archimate`
(`urban_archimate.mount`, paquet `urban-archimate==0.12.0`) : `urban-archimate.js` et
le schéma. Comme tous les composants embarqués (`/api/bpmn`, `/api/dmn`, `/api/sequence`,
`/api/jslt-editor`), il est servi en `Cache-Control: no-cache` (`editor_assets.py`) et
chargé avec le repère de construction du frontend (`?v=`, `assetBuild.ts`) : une montée
de paquet est reprise au rechargement, même sans nouvelle construction du frontend
(`tests/test_editor_assets.py`). Un modèle rechargé (après « Enregistrer ») recrée
l'élément ; l'ancien, retiré du document, n'est plus appelé (`onDetached` de
`ModelDiagram`, bug 6b5aa6d4).

## Un processus BPMN

Epic « Cartographie — processus BPMN » (docflow f97e7afe), enabler 1d35290d. Code :
`cartographie/process.py`.

- **Un fichier XML BPMN 2.0 standard**, dessin compris (`bpmndi`), rangé dans
  `cartographie/processus/<clé en minuscules>.bpmn`. La clé (règle des clés de la
  cartographie) est aussi l'`id` du `bpmn:definitions`.
- **Gardé tel quel** : Ossie lit avec `defusedxml` (entités refusées) et ne fait que des
  retouches ciblées du texte — `id` du document aligné sur la clé
  (`with_definitions_id`), rattachement au processus métier (`with_detail`). Préfixes,
  extensions d'autres outils, commentaires et dessin sont conservés.
- **Rattachements** : l'extension du composant `urban-bpmn`, `<urban:reference cle type/>`
  dans `bpmn:extensionElements` (espace de noms
  `https://github.com/gaelgael5/urban-bpmn/schema/1.0`). Sur `bpmn:process` : le
  processus métier détaillé (`BusinessProcess`) ; sur `bpmn:collaboration` : la
  collaboration métier (`BusinessCollaboration`, une seule) ; sur un participant, un
  couloir, un objet ou un stockage de données : l'objet Ossie. Quand Ossie ajoute une
  référence, il déclare l'espace de noms sur la balise elle-même. L'objet se retrouve
  par son type et sa clé ; à défaut (pas de type, ou un type que l'objet n'a pas —
  fichier venu d'un autre espace), par sa clé seule si elle n'existe que dans un type
  (ticket 421832ee). Un outil de la boîte porte la clé seule, sauf si elle est ambiguë :
  il porte alors `type/CLÉ`, et l'enregistrement remet la clé seule dans `cle`.
- **Noms** : le XML garde le nom de chaque élément rattaché ; la source est l'objet Ossie.
  `referenced_objects` donne la liste (clé, nom à jour, type) que le composant reçoit à
  l'ouverture (`references`) et applique.
- **Contrôles à la lecture** (`read_process`, identifiant en cause et élément BPMN) :
  `process_unreadable` (message de l'analyseur), `process_not_bpmn`,
  `process_no_diagram`, `process_id_mismatch`, `process_reference_unknown`,
  `process_detail_not_bpmn` (le type de l'objet détaillé n'a pas `bpmn` dans `x-details`),
  `process_collaboration_not_business_collaboration`, `process_collaboration_multiple`.
  Supprimer un objet référencé reste permis : la référence est signalée à la lecture.
- **Écriture** (`save_process`) : refus nommés `process_key_invalid`, `process_exists`,
  `process_not_found`, `process_invalid` ; rien n'est écrit en cas de refus.
  `new_process_xml` crée un processus avec un événement de début dessiné.
- Vérifié avec bpmn-moddle (l'analyseur de bpmn.io) : les fichiers créés ou retouchés
  par Ossie se lisent sans avertissement, l'extension ignorée ; avec l'extension
  d'urban-bpmn chargée, le rattachement est retrouvé.

### L'écran Processus (feature 7e061c3e)

Ouvert depuis le menu « Cartographie ▾ » (Types, Objets, Modèles, Processus ; ticket
1bea81d8), à l'adresse `/cartographie/processus`.

Code : `api/cartographie_processes.py` (routes sous
`/api/spaces/{space}/branches/{branch}/cartographie/processus`), front
`cartographie/ProcessesTab.tsx`, `ProcessDialogs.tsx`, `CartoProcessPage.tsx`,
`ProcessPreview.tsx`.

- **Liste** (`GET …/processus`) : par processus, la clé, le nom, le processus métier
  détaillé (`detail_of`, avec son nom à jour), les nombres (participants, couloirs, objets
  rattachés hors processus et collaboration), les noms des participants (pour le filtre)
  et un **aperçu** calculé depuis le dessin (`preview` : boîtes `pool`, `lane`, `event`,
  `gateway`, `task`, `data`, et les flux). Dates de publication et état du brouillon
  comme les autres fichiers de la cartographie.
- **Créer** (`POST …/processus`) : clé, nom, processus métier facultatif ; refus
  `process_name_missing`, `process_key_invalid`, `process_exists`.
- **Importer** : `POST …/processus/verifier` vérifie sans rien écrire (XML BPMN 2.0
  valide, dessin présent, nombres, éléments rattachés, aperçu, nom et clé proposés
  `PRC-<NOM>`) ; `POST …/processus/importer` range le fichier **tel quel** — seules
  retouches : `id` du document = clé, nom du processus s'il a été changé, rattachement
  s'il a été choisi. Un fichier sans dessin est refusé ; taille limitée à 5 Mo
  (`process_too_large`).
- **Rattacher / détacher** (`POST …/processus/{clé}/rattacher`, `detail_of` à `null` pour
  détacher) ; **supprimer** (`DELETE …/processus/{clé}`) : les objets rattachés restent.
- **Fiche d'un processus métier** (`BusinessProcess`) : section « Détail BPMN »
  — « Ouvrir le détail BPMN » s'il existe (champ `processes` de la fiche), sinon « Créer
  le détail BPMN » (fenêtre de création, processus métier déjà choisi).
- **Droits** : lecture avec `cartographie:read`, toute écriture avec
  `cartographie:write`.

### L'éditeur d'un processus (feature 48335b93)

Le composant `urban-bpmn` (paquet `urban-bpmn==0.4.0`) est servi par l'application sous
`/api/bpmn` (`urban_bpmn.mount`). Code : `cartographie/process_tools.py`, routes dans
`api/cartographie_processes.py`, front `CartoProcessPage.tsx`, `ProcessEditor.tsx`,
`urbanBpmn.ts`.

- **Ouvrir** (`GET …/{clé}/contenu`) : le XML tel quel et les objets référencés avec leur
  nom à jour (`references`) ; le composant affiche et réexporte ces noms.
- **Processus non rattaché** : l'écran demande d'abord le processus métier (« Rattacher
  et ouvrir ») ; « Continuer sans » ouvre l'éditeur, la boîte montre alors tout l'espace.
- **Boîte à outils** (`GET …/{clé}/outils`) : groupe `lies` (« Liés au processus » :
  acteurs, rôles, collaborations affectés au processus métier — Assignment ; objets
  métier qu'il accède — Access ; applications qui le servent — Serving), puis `autres`
  (« Autres objets de l'espace », du même genre) ; sans processus métier, un seul groupe
  `objets`. Outil : libellé, pictogramme ArchiMate du type, `clé · type` au survol.
- **Pose** (`GET …/{clé}/pose/{objet}?collaboration=`) : acteur → `participant`, rôle →
  `couloir`, objet métier → `objet-donnees`, application → `stockage-donnees`,
  collaboration → `collaboration` avec ses `membres` (acteurs et rôles qu'elle agrège ou
  compose). Tout autre type est refusé (`process_drop_unsupported`) : à décider avec Gael.
  Non relié, l'objet porte un avertissement qui nomme la relation qui manque (`relation`,
  `source`, `target`) ; un acteur membre de la collaboration désignée par le dessin est
  relié. L'écran en fait la phrase et l'action « Créer la relation » : la fenêtre
  « Nouvelle relation » s'ouvre avec les deux extrémités et le type choisis, et se ferme
  sans quitter l'éditeur. La pose n'est jamais bloquée ; rien n'est créé d'office.
- **Rattacher un élément du dessin** (délégué `attach`, `GET …/{clé}/rattachables?element=`) :
  participant → acteurs, couloir → rôles, objet de données → objets métier, stockage →
  applications, collaboration → collaborations, processus → processus métier ; une tâche
  ne se rattache à rien.
- **Enregistrer** (`PUT …/{clé}`, Ctrl+S) : le XML rendu par le composant, contrôlé comme
  tout processus (BPMN lisible, dessin, clés existantes et du bon type) ; refusé sinon,
  rien n'est écrit. Sans `cartographie:write` : lecture seule.

## Un diagramme de séquence

Epic « Cartographie — diagrammes de séquence » (docflow 49fadefc), enabler 587af259. Code :
`cartographie/sequence.py`. Aligné sur la décision DMN : clé propre, un répertoire par type
de document, rattachement écrit dans le document, import possible non rattaché.

- **Un couple de fichiers** dans `cartographie/sequences/` : le diagramme en **Mermaid
  pur** `<clé en minuscules>.mmd` (`sequenceDiagram`) et son **annexe** facultative
  `<clé en minuscules>.extend.yaml`. Format défini par le contrat du composant
  `urban-sequence` (`formats.diagramme`, `formats.annexe`). La clé suit la règle des clés
  de la cartographie (préfixe d'usage `SEQ-`) ; elle n'est écrite que dans le nom des
  fichiers.
- **Le Mermaid est lu par le parseur du paquet `urban-sequence`** (`urban_sequence.parse`,
  le modèle de `getModel()` du composant ; décision de Gael : pas de parseur Mermaid dans
  Ossie) et écrit tel quel. Seuls des lignes vides et des commentaires `%%` peuvent précéder
  `sequenceDiagram`. Il ne contient rien de propre à Ossie et reste lisible par n'importe
  quel outil Mermaid.
- **Ce qui est propre à Ossie va dans l'annexe**, sous des clés que le composant conserve
  sans les lire :

  ```yaml
  version: 1
  nom: Passage de commande                          # le nom de la séquence
  detaille: interaction-applicative/INT-COMMANDE    # l'objet Interaction détaillé
  origine:                                          # importée depuis raw (facultatif)
    source: depot-commandes                         # la source
    chemin: docs/commande.mmd/1.mmd                 # la copie sous raw/diagrams/
  diagram:                                          # entrée du diagramme entier (composant)
    references:                                     # objets liés, sans rôle (facultatif)
      - cle: APP-ERP                                # clé de l'objet
        type: application                           # son type dans Ossie
        nom: ERP                                    # nom lisible (la source : l'objet)
  items:
    C:                                              # alias d'un participant
      description: Le **site** de vente.            # (clé du composant)
      reference:                                    # l'objet qu'il représente (composant)
        cle: APP-BOUTIQUE
        type: application
        nom: Boutique
    m-7f3a:                                         # id d'un message
      reference:                                    # la relation Flux qu'il porte (composant)
        cle: FLX-COMMANDE
        type: flux
        nom: Commande passée
  ```

  `detaille` s'écrit `<type>/<CLÉ>`, comme les extrémités d'une relation. L'annexe est
  réécrite sur son texte (seules les lignes qui changent bougent : descriptions,
  commentaires et clés inconnues sont gardés). `nom`, `detaille` et `origine` sont les clés
  d'Ossie à la racine.
- **Lien d'un participant ou d'un message** (`items.<id>.reference`, ticket 481c0dc1,
  urban-sequence 1.0.0) : la clé du composant `reference` de l'entrée d'annexe de l'item,
  au format `{ cle, type, nom }` des objets liés au diagramme. Sur un **participant**,
  l'objet qu'il représente (tout type) ; sur un **message**, la relation qu'il porte, qui
  doit reposer sur Flow. Le composant dessine un **marqueur** sur l'item lié (info-bulle :
  « nom (type) »). Même résolution que les objets liés (par type et clé, à défaut par la clé
  seule), même règle des noms (la source est l'objet Ossie : le serveur rend les noms à
  jour, l'éditeur les applique à l'ouverture). Un seul endroit pour un lien : `reference`.
- **Anciennes clés `objet` et `flux`** (avant le ticket 481c0dc1 : `objet:
  application/APP-BOUTIQUE` sur un participant, `flux: flux/FLX-COMMANDE` sur un message) :
  encore **lues** comme la `reference` équivalente (contrôles, fiche des objets, liste),
  mais jamais écrites. L'ouverture dans l'éditeur rend l'annexe convertie
  (`with_references` : `{ cle, type, nom }` de l'objet trouvé ; pour un objet introuvable,
  `{ cle, type }` tels qu'écrits) ; **toute écriture** de l'annexe (enregistrer, rattacher,
  surface MCP) la convertit de même, à la place de l'ancienne clé, le reste du texte
  inchangé (descriptions, `nom`, `detaille`, `origine`, `diagram`). Une ancienne clé
  rangée sur une entrée qui porte déjà `reference` est retirée. Aucun fichier n'est
  réécrit sans écriture demandée.
- **Objets liés au diagramme** (`diagram.references`, ticket d5c307a2, urban-sequence
  1.0.0) : une **liste d'objets liés, sans rôle**, dans l'entrée du composant pour le
  diagramme entier, au format du composant `{ cle, type, nom }` — même convention que les
  rattachements BPMN et DMN (`cle` = clé de l'objet, `type` = son type dans Ossie, `nom` =
  nom lisible). Elle **s'ajoute à `detaille` sans le remplacer** : `detaille` reste le seul
  objet détaillé (contrôlé par `x-details`, changé par « Rattacher ») et peut aussi figurer
  parmi les objets liés. L'objet se retrouve par son type et sa clé, à défaut par sa clé
  seule si elle n'existe que dans un type (comme le BPMN). La source du nom est l'objet
  Ossie : à l'ouverture, le serveur rend les noms à jour et l'éditeur les applique. Le
  composant retire l'entrée `diagram` quand elle est vide (dernier objet retiré). Tout type
  d'objet est permis.
- **Origine** (`origine`, ticket 4ddec033) : une séquence importée depuis raw note d'où
  elle vient — la source et le chemin de la copie sous `raw/diagrams/`
  (`<fichier d'origine>/<n>.<puml|mmd>`, voir les parseurs PlantUML et Mermaid). À titre
  d'information seulement : l'import fait une **copie indépendante**, la séquence se
  modifie librement et ne suit pas le diagramme de raw (un changement dans Git ne la
  touche pas ; aucun suivi ni réimport proposé). Une origine incomplète est ignorée à la
  lecture.
- **Participants** : un objet de **n'importe quel type** (Gael, 2 décembre 2026 : « on
  laisse ouvert » ; ticket de rappel « Participants d'une séquence : quels types d'objets
  autoriser »).
- **Contrôles à la lecture** (item en cause) : `sequence_unreadable` (avec la ligne donnée
  par le parseur), `sequence_not_mermaid`, `sequence_annex_unreadable`, `sequence_annex_version_unknown`,
  `sequence_detail_unknown`, `sequence_detail_not_sequence` (le type de l'objet ne porte
  pas `x-details: sequence`), `sequence_object_unknown` (objet d'un participant
  introuvable), `sequence_object_not_on_participant` (ancienne clé `objet` ailleurs que sur
  un participant du diagramme), `sequence_flow_unknown` (relation d'un message
  introuvable), `sequence_flow_not_flow` (le message est lié à un objet qui n'est pas une
  relation reposant sur Flow), `sequence_flow_not_on_message` (ancienne clé `flux` ailleurs
  que sur un message), `sequence_item_reference_invalid` (`reference` d'un item sans `cle`
  ou sans `type`, détail : l'id de l'item), et en avertissement `sequence_item_orphan`
  (entrée d'annexe sans item du diagramme : gardée par le composant, sans effet ; ne bloque
  ni l'écriture ni la publication). Pour les objets liés au diagramme (champ `diagram`) :
  `sequence_reference_unknown` (objet introuvable, détail `type/CLÉ`),
  `sequence_reference_invalid` (référence sans `cle` ou sans `type`, détail : sa place
  dans la liste à partir de 1) et `sequence_diagram_invalid` (`diagram` ou sa liste
  `references` mal formés). Ces trois-là sont **signalés à la lecture, jamais refusés à
  l'enregistrement** (`SAVE_WARNINGS`) : supprimer un objet référencé reste permis, comme en
  BPMN ; la règle « carto » de la publication les remonte comme les autres références
  cassées. Pour les liens des items, `sequence_object_unknown`, `sequence_flow_unknown` et
  `sequence_item_reference_invalid` ne bloquent l'enregistrement que s'ils sont **nouveaux**
  (`KEPT_ON_SAVE`) : un lien déjà cassé dans le fichier actuel (objet supprimé depuis,
  même code, même détail, même item) n'empêche pas d'enregistrer le reste ; poser un lien
  vers un objet absent reste refusé.
- **Écriture** (`save_sequence`) : refus nommés `sequence_key_invalid`, `sequence_exists`,
  `sequence_not_found`, `sequence_not_mermaid`, `sequence_annex_unreadable`,
  `sequence_invalid` ; rien n'est écrit en cas de refus. Supprimer retire les deux
  fichiers, jamais les objets cités.
- **Fiche d'un objet** : `sequences` (les séquences qui le détaillent, `sequences_detailing`)
  et `sequences_citing` (celles qui le citent parmi les objets liés au diagramme, ticket
  d5c307a2, ou par la `reference` d'un participant ou d'un message, ticket 481c0dc1) : deux
  sections distinctes.
- **Surface MCP** (document de type `sequence`, `mcp_surface/document_type_stores.py`,
  standard `standards/sequence.md`) : lit et écrit `reference` ; une annexe à anciennes
  clés est rendue convertie à la lecture (le fichier n'est pas réécrit), et toute écriture
  la convertit. `list_documents` lit les séquences dans l'index des documents.
- **Index des documents** (ticket b81d7bf6) : le diagramme et l'annexe sont indexés comme
  le document `sequence` de leur clé ; l'annexe porte le nom et les références (voir
  `conventions-index-documents.md`, « Diagrammes de séquence dans l'index »).

### L'éditeur d'une séquence

Le composant `urban-sequence` (paquet `urban-sequence==2.0.0`) est servi par l'application
sous `/api/sequence` (`urban_sequence.mount`, sans cache comme les autres éditeurs). Routes
sous `/api/spaces/{space}/branches/{branch}/cartographie/sequences` (`api/cartographie_sequences.py`) :

- **Ouvrir** (`GET …/{clé}/contenu`) : `{ mermaid, extend }` pour `setSource` (`extend`
  converti si l'annexe porte encore `objet` ou `flux`), les objets et relations cités avec
  leur nom à jour (`references`), les objets liés au diagramme tels qu'écrits avec l'objet
  trouvé et son nom à jour (`diagram_references` : `{ cle, type, nom, ref }`, `ref` null
  pour un objet introuvable) et, de même, les liens des items (`item_references` :
  `{ item, cle, type, nom, ref }`), que l'éditeur applique à l'annexe avant `setSource`.
- **Boîte à outils** (`GET …/{clé}/outils`) : **tous les objets de l'espace** (types des
  participants non restreints) et toutes les relations Flux, que porte un message (avec
  leur `type`, pour former la `reference`).
- **Enregistrer** (`PUT …/{clé}`) : ce que rend `getSource()`, contrôlé comme toute
  séquence ; `nom`, `detaille` et `origine` absents de l'annexe rendue sont repris de
  l'annexe actuelle. Le composant conserve les clés inconnues de l'annexe, à la racine comme sous
  un item. Les objets liés (`diagram`) partent avec l'annexe et sont écrits tels quels ;
  une annexe rendue sans `diagram` le retire du fichier.
- **Liste** : nombres de participants et de messages, nombre d'objets liés au diagramme
  (`references_count`), et un aperçu (premiers participants et messages) lu par le
  parseur, pour la vignette.

Écran (`CartoSequencePage.tsx`, `SequenceEditor.tsx`, `SequenceToolbox.tsx`,
`SequenceInspector.tsx`, `SequenceDescription.tsx`, chargeur `urbanSequence.ts`) :

- page pleine fenêtre comme celle d'une décision : boîte à outils d'Ossie à gauche
  (`toolbox="none"` sur le composant), dessin ou source au milieu (`view`), propriétés à
  droite ; Enregistrer et Ctrl+S (`getSource()` → `PUT`), modifications non enregistrées
  signalées, lecture seule sans `cartographie:write` (`readonly`) ;
- **boîte à outils** : tous les objets de `…/outils` (recherche) ; un clic ajoute un
  participant lié à l'objet (alias Mermaid tiré de la clé, `OBJ-PANIER` → `OBJ_PANIER`,
  `_2` en cas de doublon ; `extend.reference` = `{ cle, type, nom }`, le marqueur paraît
  aussitôt) ; participant ou acteur libre, message, note, et les blocs autour de la
  sélection (`wrap`) ;
- **message tracé au dessin** (ticket 481c0dc1) : tirer d'un participant à un autre crée
  un message ; le composant le sélectionne aussitôt, la grille le montre ; « Enregistrer »
  écrit le Mermaid ;
- **propriétés** : chaque sélection (`urban-sequence-select`) est interceptée
  (`preventDefault`) et montrée dans la `PropertySheet` d'Ossie ; les changements repartent
  par `apply(id, patch)` — participant (libellé, type, objet lié), message (émetteur,
  destinataire, libellé, flèche, relation Flux liée, lien vers sa fiche), note, bloc ;
  **description** Markdown par BlockNote (aussi posé comme délégué `textEditor`). Lier ou
  délier un participant ou un message envoie `apply(id, { extend: { reference } })`
  (`{ cle, type, nom }`, ou `null` pour retirer) : le marqueur du composant suit sans
  recharger. Une `reference` incomplète est montrée comme telle, pour être remplacée ou
  retirée ; un objet introuvable reste affiché par sa désignation. En lecture seule : ni
  tracé ni changement de lien, les marqueurs restent visibles ;
- **objets liés** (`SequenceLinks.tsx`, ticket d5c307a2) : sans sélection, sous le résumé
  de la séquence, la zone « Objets liés » liste `diagram.references` (nom, type, clé, lien
  vers la fiche ; « introuvable » pour un objet supprimé ; une référence incomplète est
  listée pour être retirée). « Ajouter » ouvre le choix parmi tous les objets de `…/outils`,
  rangés par type comme la boîte à outils, les objets déjà liés marqués ; « Retirer » sur
  chaque ligne. Chaque changement passe par `updateDiagram({ extend: { references } })`
  (`null` pour la liste vide) : la page est marquée modifiée, « Enregistrer » écrit
  l'annexe. Un objet déjà présent (même retrouvé par sa clé seule) ne s'ajoute pas : rien
  n'est envoyé au composant. En lecture seule : la liste, sans « Ajouter » ni « Retirer » ;
- **fiche d'un objet** : la section « Séquences liées » (`sequences_citing`) liste les
  séquences qui le citent (objets liés au diagramme, participants, messages), avec un lien
  vers chacune, à côté de « Détail
  séquence » (celles qui le détaillent) ; même composant que la section des modèles ;
- `nom`, `detaille` et `origine` ne partent pas à l'enregistrement (`SERVER_KEYS`) : le
  serveur garde ceux de l'annexe actuelle (un rattachement fait pendant l'édition n'est
  pas défait) ; `diagram` part avec l'annexe ;
- **import** : un `.mmd`, ou un PlantUML (`.puml`, `.plantuml`, `.txt` commençant par
  `@startuml`) converti dans le navigateur par `fromPlantUml` du composant, ses
  avertissements montrés avant l'import ; vérification (`POST …/verifier`, nom proposé
  `name` ou celui du fichier, clé `SEQ-<NOM>`) puis import (`POST …/importer`) ;
- **import depuis raw** (ticket 4ddec033, `RawSequencePicker.tsx`) : à côté de « Depuis
  un fichier », « Depuis raw » ouvre une fenêtre de sélection des diagrammes de séquence
  collectés (`GET /raw-explorer/diagrams?kind=sequence`, genre `sequence`, Mermaid ou
  PlantUML) : titre, source, chemin d'origine, format, nombre de participants ; recherche
  par titre, chemin ou participant, filtre par source ; sans diagramme, la fenêtre le dit
  et renvoie vers l'import d'un fichier. Le texte intégral (`GET
  /raw-explorer/{source}/diagram?path=`) suit le chemin d'un fichier (conversion
  PlantUML, avertissements, vérification, nom proposé = titre du diagramme ou nom du
  fichier d'origine) ; l'import envoie aussi `origin: {source, path}`, contrôlé par
  `diagram_file` (refus `carto_sequence_origin_invalid`) et écrit sous `origine`. Le choix
  demande `cartographie:write` (l'import) et `sources:read` (lire raw) ; la page de la
  séquence affiche « Importée depuis raw : <source> / <chemin> » (lien « voir dans raw »
  avec `sources:read`) ;
- **vignette** de la liste (`SequencePreview.tsx`) dessinée depuis l'aperçu du serveur.

## Se repérer dans un diagramme : recherche et recadrage

Tout diagramme affiché par l'application (modèle ArchiMate, processus BPMN, schéma d'une
décision DMN, séquence, classes et entité-relation ; en édition comme en lecture seule, y
compris dans la Documentation) porte la même barre d'outils, au-dessus du dessin
(`components/DiagramFrame.tsx`) :

- **Rechercher** (bouton, ou Ctrl + F / Commande + F) : une fenêtre de recherche s'ouvre
  sur le diagramme, le champ actif. Les objets dont le nom correspond sont proposés au fil
  de la saisie (casse et accents ignorés, 50 au plus) ; un clic, ou ↑ ↓ puis Entrée,
  sélectionne l'objet dans le diagramme et l'amène à l'écran. Échap ferme la fenêtre ; le
  texte saisi est repris à la réouverture ;
- **Recentrer** : le dessin revient au milieu de sa zone, à une taille lisible (`fit` du
  composant ; un très grand dessin n'est pas réduit sous son seuil de lisibilité).

Le raccourci est laissé au navigateur quand le dessin n'est pas affiché (table d'une
décision, source d'une séquence : les deux outils sont alors inactifs), quand une fenêtre
de l'application est ouverte, ou quand la saisie est dans un éditeur de code.

**Libellé et code.** Chaque ligne proposée montre le libellé de l'objet et son code (sa clé
dans le composant : la clé de l'objet de la cartographie, sinon l'identifiant de l'élément
dans le diagramme), quand il diffère du libellé. Une relation sans nom — un flux BPMN, une
relation ArchiMate, un message sans texte —, que le composant ne sait nommer que par sa
clé, prend le libellé « source → cible » : on la trouve par le nom de ses extrémités, et sa
clé reste son code. Dans une séquence, seul un participant montre un code (son alias
Mermaid) : l'identifiant d'un message, d'une note ou d'un bloc est interne au composant, il
n'est pas affiché. De même dans une décision : un élément rattaché montre la clé de son
objet ; l'identifiant DMN d'un élément non rattaché (un UUID) n'est pas affiché.

**Objets liés.** Un objet d'un diagramme peut être lié à un objet de la cartographie : un
élément BPMN ou DMN rattaché, le participant d'une séquence (ou un message, lié à une
relation), une boîte par référence d'un diagramme de classes, l'objet même d'un modèle
ArchiMate. La recherche le trouve aussi :

- par le nom de cet objet, et la ligne le dit (« lié à … ») : un participant « Boutique »
  lié à l'objet « Site marchand » est trouvé en tapant « site » ; une tâche rattachée,
  renommée dans le dessin, reste trouvée par le nom de son objet ;
- par le nom d'un objet que la cartographie **relie** à cet objet par une relation, dans un
  sens ou dans l'autre, qu'il soit dessiné ou non (« relié à … ») : taper « CRM » trouve la
  tâche dont l'objet utilise l'application CRM. Pour une relation, ses deux extrémités
  comptent aussi.

L'ordre des résultats : les objets que le composant trouve par leur nom, dans son ordre ;
ceux trouvés par le nom de l'objet lié ; les relations sans nom (trouvées par leur code ou
par « source → cible ») ; enfin ceux trouvés par le seul nom d'un objet relié.

Chaque composant urban-* a ses propres `search`, `select` et `fit` (urban-archimate 0.6.0,
urban-bpmn 0.4.0, urban-dmn 3.0.0, urban-sequence 2.0.0, urban-class 1.0.0), de formes
voisines. L'application ne voit qu'un contrat commun, `DiagramNavigator`
(`diagramNavigator.ts`) ; la traduction de chaque composant est à côté de ses types
(`archimateNavigator`, `bpmnNavigator`, `dmnNavigator`, `sequenceNavigator`,
`classNavigator`). Un nouveau type de diagramme n'a qu'à fournir son `DiagramNavigator` et
rendre `DiagramFrame` à la place de sa zone de dessin.

La recherche par l'objet lié passe par le délégué `search` de chaque composant : il reçoit
le texte et tous les objets du diagramme (avec le verdict du composant, `trouve`, et leurs
données), et rend les clés à garder. La règle est commune (`linkedSearch`, dans
`diagramNavigator.ts`) ; chaque composant dit seulement où lire, dans ses objets, le nom de
l'objet lié, l'objet de la cartographie (`type/CLÉ`, ou la clé seule) et les extrémités
d'une relation (`archimateLinkedSearch`, `bpmnLinkedSearch`, `dmnLinkedSearch`,
`sequenceLinkedSearch`, `classLinkedSearch`).

Les objets reliés viennent du serveur : `POST …/cartographie/objets/relies` reçoit les
objets du diagramme (`refs`) et rend, pour chacun, les objets à une relation de distance
(`cartographie/related.py`, lu dans l'index des documents ; droit `cartographie:read`). La
page donne à son éditeur de quoi les demander (`useRelatedNames`, prop `related`) ; ils sont
demandés une fois par diagramme ouvert, à l'ouverture de la fenêtre de recherche. Sans
réponse du serveur, la recherche reste celle des noms du diagramme. Les diagrammes de
classes n'ont pas encore d'objets de la cartographie derrière leurs boîtes : aucune page ne
leur donne `related`.

À savoir sur les composants :

- urban-dmn (3.0.0) cherche et sélectionne tous les éléments dessinés sur le schéma,
  rattachés ou non à un objet de la cartographie, comme urban-bpmn : la clé d'un élément non
  rattaché est son identifiant DMN, et chaque candidat du délégué `search` dit s'il est
  rattaché (`rattache`). La 2.0.0 écartait les éléments non rattachés (ticket docflow
  `urban-dmn` ce21a07f). Les liens et les annotations ne sont pas cherchés ;
- urban-bpmn mesure encore mal sa zone juste après l'ouverture : `refreshCanvasSize`
  (`urbanBpmn.ts`) la lui fait relire avant une sélection, à retirer quand le composant le
  fera lui-même.
