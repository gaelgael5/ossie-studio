# Conventions — index des documents

Epic docflow « Index des documents et validation avant publication » (bc3ece1c),
enabler 15863091. Gael : l'index est « un outil de validation et un outil de
recherche ». Code : `backend/src/ossie_studio/doc_index/`, migration
`0054_document_index.sql`.

C'est un **cache dérivé de Git**, jamais une source de vérité (comme l'index de
l'Explorateur raw) : on peut le vider et le reconstruire sans rien perdre, sauf les
résultats de validation, qui se recalculent.

## Deux niveaux

| Table | Contenu |
|---|---|
| `doc_index_content` | **le contenu**, global par espace : une ligne par fichier et par empreinte (blob Git, la « version » des primitives). Ce que l'extraction en retient : documents, clés, références ; plus tard la validation du document seul |
| `doc_index_view` | **une vue** : la branche publiée (`user_id` NULL) ou le brouillon d'une personne sur une branche ; la tête publiée sur laquelle elle a été comparée au disque (`head`, `compared_at`) |
| `doc_index_file` | les fichiers d'une vue (chemin → contenu) et leur état : `a_valider`, `valide`, `en_erreur`, avec les problèmes des règles entre fichiers (qui dépendent de la vue) |

Le chemin fait partie de la clé du contenu : le type de document et l'identité se
lisent dans le chemin. Deux vues qui ont le même contenu pour un fichier partagent la
même ligne : il n'est indexé, et plus tard validé, qu'une fois pour tout le monde.

## Ce que l'index retient d'un fichier (`doc_index/extract.py`)

Une fonction pure de (chemin, contenu) : `index_file`. Pour chaque type de document du
registre, une reconnaissance par chemin (le pendant des emplacements de
`mcp_surface/document_types.py`) donne l'identité ; le contenu donne le nom, quelques
champs filtrables et les références sortantes.

**Clés et références** : chaînes `<espèce>:<identité>`.
- tout fichier porte `path:<chemin>` (un modèle cite ses objets par chemin) ;
- un document porte `<type de document>:<identité>`, champs d'identité dans l'ordre
  du registre séparés par `/` (`carto_objet:application/APP-01`) ;
- un objet de cartographie porte aussi `carto_objet:*/<CLÉ>`, que cite une extrémité
  de relation écrite en clé seule ;
- le modèle et les valeurs d'un référentiel portent `referentiel:<nom>`, que cite le
  fichier d'extension d'un type de cartographie lié à ce référentiel.

Références retenues aujourd'hui : extrémités d'une relation et type d'un objet, types
cibles ajoutés d'un type, référentiels d'un fichier d'extension de type, chemins d'un
modèle (objets, règles, graphique), objets rattachés à un processus BPMN, objets cités
par l'annexe d'une séquence (sans la règle `references`, voir plus bas), schéma d'une
extension raw, datasets cités par une relation ou une référence de domaine. Une
référence à un document du même fichier n'en est pas une.

Un fichier illisible ou que rien ne reconnaît est indexé sans document (seulement
`path:`). `INDEXER_VERSION` change quand l'extraction change : un contenu indexé par
une version plus ancienne est réindexé.

## Tenir l'index à jour (`doc_index/service.py`)

- **À l'enregistrement** : `DraftWorkdir._store`, le seul point où les services
  écrivent dans le brouillon (écran, agent, import, collecte), appelle
  `record_draft_write`. Les fichiers dont le contenu a changé prennent leur nouvelle
  empreinte dans la vue du brouillon et passent `a_valider`, comme ceux qui les citent.
  Une vue de brouillon qui n'existe pas encore (ou tirée d'une autre tête) repart de la
  vue publiée comparée sur la même tête ; sinon elle ne garde que les fichiers du
  brouillon et attend sa comparaison. Un échec de l'index est journalisé
  (`doc_index_write_failed`), jamais celui de l'écriture.
- **Comparer au disque** : `DraftWorkdir.compare_index` compare la vue publiée (révision
  `head`, `git ls-tree`) puis celle du brouillon (`head` + les objets du brouillon).
  Un fichier nouveau ou d'empreinte différente est indexé et passe `a_valider` ; un
  fichier disparu est retiré ; ceux qui les citent passent `a_valider`. Couvre les
  modifications faites hors de l'application (fusion, pull, édition à la main). Les
  contenus manquants sont lus en un seul `git cat-file --batch`.
- **Reconstruire** : `store.db_clear_space` vide l'index d'un espace ; une comparaison
  le reconstruit à l'identique.

Les passes de validation (file sérialisée) et les règles sont l'objet des autres
tickets de l'epic.

## La file de validation (enabler 6b171b74)

Gael : « on ne peut pas lancer des processus de validation en parallèle, et on ne
peut pas lancer plusieurs processus de validation de différents utilisateurs en même
temps. Il faut plutôt trouver un moyen de les sérialiser ». Code :
`doc_index/queue.py`, `doc_index/passes.py`, migration `0055_validation_queue.sql`.

- **Une table** `validation_requests` : une ligne par demande de passe sur une vue.
  Elle survit à un redémarrage. Deux index la tiennent : une seule demande **en
  attente** par vue (déduplication), une seule passe **en cours** pour toute
  l'application, même avec plusieurs processus serveur.
- **Le travailleur** (`passes.Validation.forever`, lancé au démarrage si
  `validation_worker` est vrai, coupé dans les tests) prend la plus ancienne demande,
  fait la passe, la retire, et recommence. Une passe muette depuis plus de 5 minutes
  (serveur arrêté pendant la passe) est remise en attente.
- **Une passe** : comparer la vue au disque ; valider les fichiers `a_valider`, le
  document seul d'abord (réutilisé pour la même empreinte et la même version des
  règles, `RULES_VERSION`), puis les règles entre fichiers sur la vue (aujourd'hui les
  règles de la publication, `drafts.validation`, gouvernance et domaines compris) ;
  poser `valide` ou `en_erreur` avec les problèmes ; publier sa progression.
- **Échec** : la file est libérée, la vue marquée non validée
  (`doc_index_view.validated_at` NULL, `validation_error`), une ligne
  `validation_pass` part au journal d'audit (auteur « system »).

| Déclencheur | Vue |
|---|---|
| fin d'un import (référentiel, cartographie), d'une collecte, d'un `write_documents` de plusieurs documents | le brouillon de la personne |
| page de publication (`GET …/draft/validation`) | le brouillon de la personne |
| toutes les N minutes (`validation_interval_minutes`, 10 par défaut, page « Paramètres ») | les vues qui ont des fichiers `a_valider` |
| publication | la branche publiée |

Un enregistrement isolé ne lance pas de passe : il marque le fichier `a_valider`.

**État** : `GET …/draft/validation/file` rend la passe en cours (vue, fichiers faits
sur total), le nombre de demandes en attente, la position du brouillon de la personne
et de la branche publiée, et leur état dans l'index (fichiers, à valider, en erreur,
dernière passe réussie).

## Règles de validation par type de document, et règle d'or (ticket d7139b17)

Gael : « La validation dépend en premier du type de document. On valide le document,
les références et les règles entre fichiers. » Code : `doc_index/rules.py`, déclarations
dans le registre (`mcp_surface/document_types.py`, champ `validation`).

- **Déclaration** : chaque type de document liste ses règles (`RuleDeclaration` : nom,
  portée `document` / `references` / `cross_file`, niveau `error` bloquant ou
  `warning` informatif). Ajouter une règle revient à la déclarer ici, sans toucher à
  la publication.
- **Niveau** : le niveau déclaré est le plus haut que la règle peut donner pour ce
  type. Un fichier raw (`sources/<source>/raw/…`) n'est plus validé : il n'entre pas
  dans l'index (ticket 1e5b3664, plus bas). Un fichier hors registre (déclaration
  d'import, extension d'un type…) garde le niveau de la règle.
- **Document seul** : fichier lisible (`parseable`, celui d'avant, appelé fichier par
  fichier), description d'un dataset (`dataset_description`). Réutilisé pour la même
  empreinte et la même version des règles (`RULES_VERSION`).
- **Références** (`references`) : chaque identité citée existe dans la vue (clés de
  l'index). Une relation qui cite un objet supprimé est en erreur, avec un lien vers
  la relation.
- **Entre fichiers** : les règles d'avant, mêmes constats (`source_manifest`,
  `broken_ref`, `orphan_asset`, `governance`, `domain`), plus la cartographie (`carto` :
  schéma du type, relation permise par les règles effectives, clés…) et les
  référentiels (`referentiel` : modèle, valeurs).

| Type de document | Règles |
|---|---|
| tous les types écrits | `parseable` ; `references` là où ils citent |
| `carto_type`, `carto_objet` | `carto` |
| `dataset` | `dataset_description`, `domain` |
| `domaine`, `relation_dataset`, `reference_dataset` | `domain` |
| `tag`, `classification`, `certification`, `regle_tag`, `regle_classification` | `governance` |
| `source`, `regles_tri` | `source_manifest` |
| `referentiel_modele`, `referentiel_valeur` | `referentiel` |
| `schema_asset` | `broken_ref` (bloquant), `orphan_asset` (informatif) |
| `schema_raw`, `extension_raw`, `point_entree` | aucune (raw vit en base, hors de l'index) |
| `vue_module` | `parseable`, informatif |
| `documentation` | `parseable` ; `documentation` (bloquant ou informatif selon le constat, voir plus bas) |
| `theme`, `theme_document` | `parseable` ; `themes` (bloquant ou informatif selon le constat ; une référence cassée est informative, voir plus bas) |

**Règle d'or** (Gael) : « tu ne peux pousser que des choses valides et conformes ».
- Le journal de validation (page de publication, `get_validation_log`, conditions de
  publication) se lit dans l'index, après une passe à jour sur la vue de la personne
  (`Validation.ensure`, par la file).
- Une erreur bloque, qu'elle soit dans le brouillon ou non, qu'elle ait existé avant
  ou non (`validation_errors`). Rien ne se publie tant que la vue a des fichiers à
  valider ou n'a pas été comparée (`validation_pending`). Un avertissement ne bloque
  jamais.
- Supprimés : l'erreur « préexistante » qui ne bloquait pas, l'acceptation d'un
  avertissement (route, primitive `accept_validation_warning`, ligne du commit ;
  migration `0056`).

## Page de publication et état de validation (ticket 48618517)

Gael : « Quand on arrive sur la page de publication […] tu regardes en asynchrone les
fichiers qui nécessitent d'être revalidés et tu le fais. Puis tu checks que tous les
fichiers présents sur le disque sont bien dans l'index et validés. Tout ça en
asynchrone. Le bouton publier ne s'active que quand tout est validé. »

- **Lecture sans attente** : `doc_index/state.py` (`view_state`) lit l'état de la vue
  dans l'index : chaque fichier (document, état dans le brouillon, statut `valid` /
  `error` / `warning` / `to_validate` / `deleted`, « nouveau sur le disque », problèmes),
  les comptes par filtre, la comparaison disque / index, la dernière passe complète
  (date, déclencheur, échec) et la place de la vue dans la file.
- **Routes** : `POST …/draft/validation/passes` demande une passe (ouverture de la
  page) ; `GET …/draft/validation/state?filter=&q=&limit=` lit l'état. Filtres : `all`,
  `problems`, `errors`, `warnings`, `to_validate`, `mine`. La page relit l'état toutes
  les 1,5 s tant que la passe de la vue est dans la file.
- **« Déjà en erreur dans la version publiée »** : le même problème (règle, code,
  arguments), au même chemin, dans la vue publiée validée. Il bloque quand même.
- **Comparaison** : `doc_index_view.disk_files` (fichiers sur le disque) et `detected`
  (fichiers que la dernière comparaison a trouvés nouveaux ou changés : modifiés hors
  de l'application ; vide au premier remplissage) ; `validated_trigger` : déclencheur
  de la dernière passe complète (migration `0057`).
- **Conditions de publication** (`publish_readiness`) : lues dans le même état, sans
  attendre. `validation_errors` (une erreur, n'importe où dans la vue),
  `validation_pending` (vue jamais comparée, fichiers à valider, ou passe dans la file),
  `validation_failed` (la dernière passe a échoué). La réponse porte aussi
  `validation` : erreurs, dont hors brouillon, fichiers à valider, place dans la file.
- **Publier** : le serveur fait une passe à jour (`Validation.ensure`) après la fusion
  automatique, puis relit les conditions ; il ne se fie pas à l'écran.
- **Agents** : `get_publish_readiness` rend la même réponse que la page, au même moment.
  `get_validation_log` demande une passe sans l'attendre et rend le même état que la
  page (arguments `filter`, `search`, `limit`) ; on le rappelle tant que `queue.state`
  est posé.
- `GET …/draft/validation` (journal après une passe à jour, qui attend) reste pour les
  usages qui veulent un verdict final ; l'écran ne l'appelle plus.

## La recherche passe par l'index (ticket 06171fd3)

Gael : l'index est « un outil de validation **et un outil de recherche** ».

- **Lecture** : `doc_index/search.py` — `snapshot` (les documents de quelques types dans
  une vue, avec leur fichier et sa version), `citing` (les fichiers qui citent une
  identité : recherche inverse sur les références sortantes), `holding` (ceux qui la
  portent), `find` (identité partielle).
- **Fraîcheur** : `DraftWorkdir.indexed_view` rend la vue lue (publiée, ou brouillon de
  la personne s'il existe) et la compare de nouveau à Git seulement si la tête de la
  branche a bougé. Les écritures du brouillon mettent l'index à jour à l'enregistrement,
  avant toute validation : la recherche est à jour même quand la validation ne l'est pas.
- **Cartographie dans l'index** : un type et un objet sont lus par le service de la
  cartographie (`parse_type`, `parse_object`), aux chemins que lit `read_cartographie` ;
  leurs champs gardent `readable` et ce qu'il en lit (`INDEXER_VERSION` 2). Les
  standards de détail d'un type (`x-details`) y sont gardés en liste, `null` si la clé
  est absente (ticket 2e089666, `INDEXER_VERSION` 18).
  `cartographie/indexed.py` les range comme `Cartographie` (fichier illisible ignoré,
  première occurrence d'un identifiant, clé seule résolue si un seul type la porte).
- **list_documents** : un type de document qui déclare `index_lister` (registre) est
  listé par l'index, sans parcourir le dépôt. Aujourd'hui : `carto_type`, `carto_objet`.
  Les autres gardent leur `lister`.
- **Recherche par relation** (ticket 35cfae90) : avec `source`, `cible` ou `voisin_de`,
  `list_documents` sur `carto_objet` ne charge pas toute la cartographie de la vue
  (`index_snapshot` du registre, `cartographie/indexed.partial`). Il lit seulement :
  - les relations qui citent chaque objet consulté (`refs`, index GIN, sous la forme
    `type/CLÉ` ou clé seule) ;
  - tous les porteurs de chaque clé lue, tous types confondus (`keys`) ;
  - pour chaque relation lue, les porteurs de sa clé et des clés de ses extrémités, de
    proche en proche ;
  - les types des objets lus.

  Un parcours à plusieurs niveaux recommence tant qu'il consulte un objet dont les
  relations ne sont pas encore lues. Les mêmes règles s'appliquent qu'au tout (première
  occurrence d'un identifiant, clé seule portée par un seul type, droits par type) : les
  résultats sont identiques, et une relation qui ne cite un objet ni par `type/CLÉ` ni par
  sa clé seule ne peut pas se résoudre vers lui. Sans migration : `refs` et `keys`
  portaient déjà les extrémités et les identités.

  Mesure sur 50 000 objets et 50 000 relations (100 000 fichiers dans la vue) :

  | Recherche | Avant | Après |
  |---|---|---|
  | `source` ou `cible` | 3,4 à 4,1 s | 15 à 20 ms |
  | `voisin_de`, profondeur 3 (107 objets lus) | 3,7 s | 45 ms |

  Une extrémité écrite en nombre YAML nu (`source: 123` sans guillemets) n'est pas dans
  `refs` (`carto_ref` ne garde que le texte). Elle n'est trouvée ni ici ni par
  `users_from_index` ; c'est une limite connue, que corrigerait une réindexation.
- **Qui utilise** : supprimer un objet de cartographie visé par une relation est refusé
  avec les relations tirées de l'index (`users_from_index`) ; la suppression revérifie
  sur les fichiers.
- **Identité seule** : `read_document` complète une identité partielle (une clé de
  cartographie sans son type) par l'index ; plusieurs candidats : `identity_ambiguous`.
  Le contenu vient toujours du fichier.
- **Écrans** : les listes des types et des objets de cartographie lisent l'index. Pour un
  objet, l'index garde aussi ce que la liste en montre (extrait de la documentation,
  premières propriétés : `cartographie/summary.py`, `INDEXER_VERSION` 3) ; la liste des
  objets garde son cache par empreinte pour les dates de publication (historique Git).
- **Index corrigé** : la liste des documents d'un contenu est rangée telle quelle en
  `jsonb` (elle était encodée deux fois, illisible pour les requêtes) ; un contenu
  inchangé mais indexé par une version plus ancienne de l'extraction est réindexé sur
  place à la comparaison suivante (sans être compté comme nouveau ni à revalider).

## Recherche par l'index (1/6) : schémas raw, assets, extensions, points d'entrée (ticket 4618ee38)

Gael : « tout mettre dans l'index des documents », pour qu'il n'y ait qu'un seul index à
terme (fait : l'Explorateur raw lit l'index des documents, ticket ae14a99b, plus bas).

- **Faits d'un fichier** (`sources/raw_facts.py`, `file_facts`, colonne
  `doc_index_content.facts`, migration `0058`) : pour un fichier de
  `sources/<source>/`, ce que l'Explorateur et la curation en lisent, calculé par leurs
  propres fonctions. Rôles : `source_manifest`, `raw_schema` (résumé `_summarize` et
  ce que lisent la rétention et les règles de tri), `module_view` (ancres choisies,
  sous `views/` depuis le ticket 1e5b3664 ; c'était `raw_view` sous `raw/`), `raw_extend`
  (compteurs, synthèse, points d'entrée seulement), `tech_manifest`, `docs`,
  `contracts`, `asset_schema`. Jamais de contenu entier. `INDEXER_VERSION` 4.
- **Une seule règle, deux sources de faits** : `collect_source_entries` passe par
  `build_source_entries` (`RawLayer`), `list_curation` par `curation_objects`, et
  `module_detail` accepte des extensions déjà lues. `IndexedSources` /
  `IndexedSource` reconstruisent une source depuis l'index pour ces mêmes fonctions.
- **Listes** : `schema_raw`, `schema_asset`, `extension_raw` et `point_entree` sont
  listés par l'index (`index_facts: "sources/"` dans le registre). Les listes de
  `mcp_surface/document_type_lists.py` passent par un fournisseur de sources
  (`_FileSources` ou `_IndexSources`) : le même code de liste pour les deux.
  Ticket 1e5b3664 : ces types n'ont plus de liste sur fichiers (`lister` vide), raw
  vivant en base ; `_FileSources` ne sert plus qu'aux sources et aux règles de tri.
- `read_document` d'un point d'entrée lit raw en base (`raw_reader`).

## Recherche par l'index (2/6) : modèles et valeurs des référentiels (ticket c854ad1e)

Gael : « oui » à garder les **valeurs entières** dans l'index (la liste des valeurs rend
chaque valeur en entier ; sans elles, il faudrait relire `valeurs.json`).

- **Faits** (`referentiels/indexed.py`, `file_facts`) : le modèle lu par `load_model`
  (`referentiel_model`), les valeurs lues par `load_values` (`referentiel_values`), et
  pour chaque déclaration d'import `imports/<slug>.yaml` son refus éventuel
  (`referentiel_import` : une déclaration illisible rend le référentiel illisible).
  La clé d'une valeur dépend du modèle, un autre fichier : elle se calcule à la
  lecture. `INDEXER_VERSION` 5.
- **Référentiels reconstruits** : `IndexedReferentiels.read(name)` lève exactement
  comme `read_referentiel` (mêmes codes, même ordre : modèle, valeurs, imports).
- `referentiels/published.py` sépare la lecture du calcul (`readable`,
  `summaries_of`, `search_in`) : les fichiers et l'index passent par les mêmes
  fonctions.
- **Listes** : `referentiel_modele` et `referentiel_valeur` déclarent `index_lister` et
  `index_facts` (`referentiels/`). Coût : une copie des valeurs en base par version de
  `valeurs.json` (les versions qu'aucune vue ne lit sont purgées).

## Recherche par l'index (3/6) : domaines, datasets, relations, références (ticket fc5bb3b4)

- **Faits** (`domains/indexed.py`) : pour chaque fichier d'un domaine, le document lu, ou
  le motif de l'échec (`domain_file`). Les listes montrent presque tout le contenu d'un
  domaine : même choix que pour les valeurs d'un référentiel (contenus entiers, Gael :
  « oui »).
- **Une seule règle** : `read_domain` passe par `domain_from(name, files, load)` et
  `list_domains` par `domains_of` ; `IndexedDomains` les nourrit depuis l'index.
- Listes `domaine`, `dataset`, `relation_dataset`, `reference_dataset` par l'index
  (`index_facts` : `domaines/`). `INDEXER_VERSION` 6.

### Les fichiers d'un domaine (ticket 8962ed8d, Gael, 5 décembre 2026)

Dans `domaines/`, à plat ; seule porte d'écriture : `domains/documents.py`.

| Fichier | Contenu | Dans l'index |
|---|---|---|
| `<domaine>.domain.yaml` | libellé, description, ordre des datasets, relations et métriques (clés de la norme Ossie), `metric_extensions` (datasets et type d'une métrique), références. Pas un document Ossie (la norme exige un dataset par modèle) : schéma `DOMAIN_SCHEMA`. Le domaine existe par lui. | documents `domaine`, `relation_dataset`, `reference_dataset`, `metrique_dataset` ; ils citent leurs datasets |
| `<domaine>.<nom>.dataset.yaml` | **un** dataset consultable : document Ossie 0.1.1 valide, un seul modèle nommé comme le domaine, ni relation ni métrique | document `dataset` ; il cite son domaine |
| `<domaine>.<nom>.vdataset.yaml` | **un** dataset non consultable (virtuel), même forme | document `dataset` |
| `<domaine>.<nom>.extend.yaml` | ce qui sort de la norme pour ce dataset (`derived`, asset, propriété, type et lien de référentiel de chaque champ) ; la nature du dataset n'y est pas : le suffixe du fichier la porte seul. Schéma `EXTEND_SCHEMA`. | faits seulement, aucun document |
| `<domaine>.class.yaml`, `<domaine>.<nom>.class.yaml` | mise en page des diagrammes (ticket 05744921, ci-dessous) : `version: 1` et `positions`, la position `{x, y}` de chaque boîte par le nom de son dataset ; `cliches` facultatif, les GUID des clichés exposés du diagramme (ticket 91a40b5e). Schéma `CLASS_SCHEMA`. | ni fait ni document : ni un domaine ni un dataset |

- `<nom>` est le slug du nom du dataset (`slugs.slugify`, la même règle que
  `frontend/src/slug.ts`, ticket e5f34151 : œ, æ et ß s'écrivent `oe`, `ae`, `ss` ;
  décomposition NFKD et retrait des accents ; minuscules ; toute suite d'autres
  caractères devient un tiret ; 64 caractères au plus). Deux noms longs qui ne diffèrent
  qu'après le 64ᵉ caractère du slug ont donc les mêmes fichiers : le second est refusé.
  Un slug n'a pas de point : un nom de fichier se découpe sans ambiguïté
  (`parse_file_name`). Deux datasets d'un domaine n'ont pas le même slug
  (`dataset_slug_taken`, le message nomme le dataset déjà présent) ; un nom sans lettre
  latine ni chiffre est refusé (`dataset_slug_empty`), sans nom de repli.
- Refus à la lecture d'un fichier de dataset écrit à la main : invalide (`ossie_invalid`),
  plusieurs modèles ou datasets (`dataset_document_models`, `dataset_document_datasets`),
  une relation ou une métrique (`dataset_document_links`), un modèle qui ne porte pas le
  nom du domaine (`dataset_document_model_name`), un nom de fichier qui n'est pas le slug
  du dataset (`dataset_document_file_name`), les deux natures pour un même nom
  (`dataset_file_duplicate`, les deux fichiers nommés). Un `.extend.yaml` sans dataset
  est un avertissement (`extend_orphan_dataset`), retiré à l'écriture suivante.
- Les fichiers d'avant ce ticket (`<nom>.ossie.yaml`, `<nom>.virtuel.ossie.yaml`,
  `<nom>.extend.yaml` au niveau du domaine) ne sont plus ni lus ni écrits : aucune
  conversion (Gael : « aucune donnée réelle »).
- Les constats de la règle `domain` sont rangés sur `<domaine>.domain.yaml` ; leur
  empreinte couvre tous les fichiers du domaine, hors `.class.yaml`.
- `INDEXER_VERSION` 25.

### Mise en page des diagrammes d'un domaine (ticket 05744921, Gael, 5 décembre 2026)

Le texte d'un diagramme de domaine est généré à chaque ouverture (`domains/diagram.py`)
et n'est jamais rangé : le diagramme ne possède en propre que sa mise en page.

| Fichier | Mise en page |
|---|---|
| `domaines/<domaine>.class.yaml` | du diagramme du **domaine entier** |
| `domaines/<domaine>.<nom>.class.yaml` | du diagramme **consultable depuis le dataset** dont les fichiers s'appellent `<domaine>.<nom>.*` |

```yaml
positions:
  Client web:
    x: 40
    y: 60
  Commande:
    x: 320.5
    y: 60
version: 1
```

- Un fichier ne porte que des positions, par **nom** de dataset (coin haut-gauche de la
  boîte, en px à 100 %, comme dans l'annexe du composant `<urban-class>`). Toute autre clé
  est refusée (`CLASS_SCHEMA`) : ni texte du diagramme, ni colonnes, ni relations.
- Seule exception, `cliches` (ticket 91a40b5e, décision de Gael du 10 décembre 2026) : les
  GUID des clichés exposés du diagramme sur un site tiers, facultatifs (un fichier d'avant
  reste valide). Seul `write_diagram_pointers` les écrit ; ranger la mise en page les garde ;
  un fichier sans position mais avec des GUID reste ; renommé avec son dataset, il les
  emporte ; retiré avec son dataset, eux aussi. Un diagramme ajouté
  (`<domaine>.<slug>.diagram.class.yaml`) porte de même ses `cliches`, gardés par chaque
  écriture et un renommage.
- Lecture et écriture par `domains/documents.py` : `read_layout(root, domain, dataset)`,
  `write_layout(root, domain, positions, dataset)` ; `dataset` absent : le domaine entier.
  Écrire remplace la mise en page rangée et ne touche aucun autre fichier. Aucune
  position : aucun fichier (il est supprimé). Fichier absent : aucune position, sans erreur.
- Les deux mises en page sont indépendantes : une position du diagramme d'un dataset
  n'est pas celle du diagramme du domaine.
- **Elles suivent les datasets** à chaque écriture du domaine (`write_domain`) : la
  position d'un dataset retiré disparaît de tous les fichiers, et son propre fichier est
  supprimé ; un dataset renommé (`Domain.rename_dataset`, noté par
  `manual.save_manual_dataset`) garde ses positions sous son nouveau nom, et son fichier
  est renommé. `delete_domain` les supprime tous.
- Position d'un dataset inconnu (fichier écrit à la main) : ignorée et rendue dans
  `ignored` à la lecture, retirée à l'écriture suivante (de la mise en page ou du domaine).
- Refus, sans rien écrire : une position qui n'est pas `{x, y}` en nombres finis
  (`diagram_position_invalid`, le dataset est nommé) ; le diagramme d'un dataset qui n'est
  pas dans le domaine (`dataset_not_found`). Un fichier écrit à la main qui porte autre
  chose est refusé à la lecture de la mise en page (`class_document_invalid`, avec la
  règle en cause) — pas à celle du domaine, qui se lit sans lui ; l'écriture du domaine
  ne le réécrit pas.
- Routes (lecture `curation:read`, écriture `curation:write`, dans le brouillon de la
  personne, publiée comme les autres fichiers du domaine) :
  - `GET` et `PUT …/domains/{domaine}/diagram/layout` — domaine entier. `PUT` reçoit
    `{"positions": {<dataset>: {x, y}}}` ou `{"extend": <annexe rendue par le composant>}`
    (jamais les deux ; de l'annexe, seules les positions des boîtes du diagramme sont
    gardées, `diagram_text.layout_positions`). Réponse : `positions`, `extend` (les mêmes,
    en annexe à donner au composant, `diagram_text.layout_extend`) et `ignored`.
  - `GET` et `PUT …/domains/{domaine}/datasets/{dataset}/diagram/layout` — diagramme d'un
    dataset. `positions` seulement, à l'aller comme au retour : les identifiants de boîte
    de l'annexe appartiennent au texte d'un diagramme, et celui d'un dataset n'est pas
    encore généré (ticket 947f7416).
- Epic dfd37035, « Attention pour la mise en page » : **aucun écran n'alimente ces routes**
  tant que le défaut de placement des boîtes par référence n'est pas corrigé dans un
  paquet publié du composant.

## Recherche par l'index (4/6) : sources, contrats, règles de tri (ticket 3492625e)

- **Faits** (`sources/raw_facts.py`) : le manifeste lu strictement (`manifest` : champs,
  ou motif du refus), l'index des contrats déposés (`contracts_index`) et l'empreinte
  de chaque fichier de `contrats/` (`contract_checksum`) ; le manifeste technique
  OpenAPI de `raw/` était déjà gardé (`tech_manifest`).
- `IndexedSource.entry()` (comme `read_sources_tree`), `contracts_view()` (comme
  `read_contracts_view`) et `tri_rules_raw()` (comme `read_tri_rules_raw`).
- Listes `source`, `contrat`, `regles_tri` par l'index, à travers le même fournisseur
  que le 1/6. `INDEXER_VERSION` 7.

## Recherche par l'index (5/6) : tags, classifications, certifications, règles, profils (ticket bb279dd6)

- **Faits** (`governance/files.py`, `file_facts`) : le **texte** des fichiers de
  gouvernance que les listes lisent (`governance_text`, None s'il n'est pas en UTF-8) :
  les `.yaml` de `tags/`, `certifications/`, `classifications/`, `tag-rules/`,
  `classification-rules/`, `relation-profiles/`, et l'état des règles fournies
  (`tag-rules-builtin.yaml`, `classification-rules-builtin.yaml`). Des fichiers de
  configuration courts. Les retraits de classification (`classification-removals.yaml`,
  qui grossissent avec l'usage) ne sont pas gardés : aucune liste ne les lit.
- **Une seule façon de lire** : chaque lecteur (`tags_from`, `certs_from`, `schemes_from`,
  `tag_rules_from`, `classification_rules_from`, `profile_files_from`,
  `builtin_disabled_from`) lit par un accès `RepoFiles` (`repo_files.py`) : `DiskFiles`
  (la copie) ou `IndexTexts` (l'index : mêmes fichiers, même ordre, mêmes erreurs). Les
  `read_*(root)` restent, en passant par `DiskFiles`.
- Les règles et le profil fournis par Ossie sont ajoutés par le même code, au même rang
  (`_rule_items`, `_relation_profile_items`) ; l'état d'une règle native se calcule
  depuis la liste des désactivées (`_RuleStore.native_with`).
- Listes `tag`, `classification`, `certification`, `regle_tag`, `regle_classification`,
  `profil_relation` par l'index (`index_facts` : `governance/`). `INDEXER_VERSION` 8.

## Recherche par l'index (6/6) : modèles, graphiques, règles, processus (ticket 3ad04bfc)

- **Faits** (`cartographie/indexed.py`, `file_facts`) : le texte des modèles, de leurs
  graphiques et des fichiers de règles (`carto_text`) ; pour un processus BPMN, ce que sa
  liste en montre (`process` : lisible, nom, processus détaillé, dessin, éléments ;
  `process_summary`). Le texte gardé est celui que rend `Path.read_text` (fins de ligne
  lues `\n`, `repo_files.decoded_text`).
- **Une seule règle** : `read_diagram` passe par `read_diagram_from(files, slug, space_of,
  cat)` ; `list_diagrams`, `list_rules`, `list_processes` par `diagram_slugs`,
  `rule_slugs`, `process_keys`. Les contrôles d'un modèle (`check_diagram`,
  `check_rules`) lisent la cartographie par le protocole `MapView` (`archimate_of`,
  `by_path`, `find`) : `Cartographie` (les fichiers) et `IndexedCartographie` (l'index)
  le remplissent. Les problèmes d'un modèle se calculent donc à la lecture, contre toute
  la cartographie de l'index (écueil du ticket).
- **Chemins** : un modèle ne fait ouvrir que des règles du dossier des règles, sans
  détour (`is_valid_rules_path` : ni `..`, ni `.`, ni segment vide), et que son
  graphique (`graphic_path(slug)`). Un autre chemin est signalé
  (`model_rules_path_invalid`, `model_graphic_path_invalid`) et compte comme absent
  (`rules_missing`, `graphic_missing`) : avant, `cartographie/regles/../../x.rules.yaml`
  faisait ouvrir un fichier hors du dépôt.
- `index_facts` accepte plusieurs préfixes (un modèle lit ses règles dans un autre
  dossier). Listes `carto_modele`, `carto_graphique`, `carto_regles`, `processus` par
  l'index. `INDEXER_VERSION` 9.

## Diagrammes de séquence dans l'index (ticket b81d7bf6)

Une séquence est un couple de fichiers de `cartographie/sequences/` : le diagramme
Mermaid `<clé>.mmd` et son annexe facultative `<clé>.extend.yaml` (seuls ces deux
noms : `list_sequences` ne lit pas de sous-dossier ni d'autre extension).

- **Documents** : chacun des deux fichiers est indexé comme le document `sequence` de sa
  clé (`fields.part` : `diagram` ou `annex`). Le diagramme porte la clé
  `sequence:<CLÉ>` et dit s'il se lit (`readable`, parseur du paquet urban-sequence) ;
  l'annexe porte le nom de la séquence (`nom` : la recherche la retrouve par son nom,
  page de publication comprise) et l'objet détaillé (`detail_of`). Une annexe seule
  n'est pas une séquence : elle ne porte pas la clé.
- **Références** : l'annexe cite l'objet détaillé, les objets liés au diagramme
  (`diagram.references`) et le lien de chaque participant et message (`reference`, ou
  les anciennes clés `objet` et `flux`), écrits comme une extrémité de relation
  (`type/CLÉ`, ou clé seule). Elles servent à la recherche inverse et remettent l'annexe
  `a_valider` quand un objet cité change. Le type de document ne déclare **pas** la règle
  `references` : la règle « carto » contrôle déjà ces références avec le diagramme
  (entrée d'annexe orpheline, objet retrouvé par sa clé seule) ; une référence cassée
  n'est signalée qu'une fois, sur le diagramme.
- **Faits** (`cartographie/indexed.py`, `sequence_text`) : le texte **exact** des deux
  fichiers (fins de ligne gardées ; None s'il n'est pas en UTF-8), car la version d'une
  séquence est l'empreinte des deux fichiers tels quels.
- **Liste** : `list_documents` lit les séquences dans l'index (`index_lister`,
  `index_facts` : `cartographie/sequences/`, `index_types` : types et objets, pour le
  filtre `detail_of`), par le même calcul que la lecture des fichiers (`_sequences`,
  `sequence_content`) : mêmes champs de la vignette, même version que `read_document`.
  L'annexe est un fichier lié du document (`related`). Un fichier qui n'est pas en
  UTF-8 : séquence illisible, sans version.
- **Page de publication** : un problème du diagramme ou de l'annexe mène à la page de la
  séquence. `INDEXER_VERSION` 19.

## Un seul index : l'Explorateur raw lit l'index des documents (ticket ae14a99b)

- **Plus d'index propre à l'Explorateur** : la table `raw_explorer_index`, son code
  (`sources/explorer_store.py`) et la sérialisation des entrées qui allait avec sont
  retirés (migration `0059`).
- **Reconstruction** (`sources/explorer_service.py`, `explorer_sources`) : les sources
  qui ont un manifeste (`IndexedSources.declared`), leurs entrées par les mêmes règles
  que les listes du 1/6 (`IndexedSource.entries`), puis, sur toutes les sources à la
  fois et comme avant, relations virtuelles, tags et classifications, avec la
  gouvernance lue dans le même index (`*_from`, 5/6). L'index garde aussi le texte des
  retraits de tags et de classifications (`tag-removals.yaml`,
  `classification-removals.yaml`), que l'Explorateur applique (`INDEXER_VERSION` 10).
- **Badges « nouveau » / « modifié »** : écart entre les schémas de `raw/` de la vue et
  ceux de la vue publiée de l'index (`IndexedSource.raw_blobs`, comme
  `published_raw_blobs` lisait l'arbre Git). Dans la vue publiée, aucun écart.
- **Fraîcheur** : celle de l'index des documents (`DraftWorkdir.indexed_view`). Le
  résultat (`ExplorerIndex`) est gardé en mémoire par vue, tant que l'empreinte des
  fichiers de `sources/` et `governance/` de la vue (`search.view_digest`), celle des
  `sources/` publiées pour un brouillon, et les versions du produit (format, règles et
  profils fournis, extraction) ne changent pas. Plus de signature propre à
  l'Explorateur. Une clé d'API lit la vue publiée.
- Le graphe des références (`reference_graph(index, mode)`) est gardé par état.

## Vue d'un module : type de document `vue_module` (ticket 34bfd05b)

- Le `<clé du module>.view.yaml` d'une source est reconnu par l'index : document
  `vue_module` d'identité `{source, module}`, qui cite le schéma raw de son module
  (`INDEXER_VERSION` 11). Règle : `parseable`, informatif.
- Ticket 1e5b3664 : le fichier ne garde que les ancres choisies à l'écran, travail
  humain rangé hors de raw, sous `sources/<source>/views/` (fait `module_view`) ; les
  liens se calculent à la lecture depuis le schéma du module, en base. Un `.view.yaml`
  resté sous `raw/` n'est plus lu.


## Termes du glossaire dans l'index : « Employé dans » (ticket c56a976a)

- **Faits** (`definitions/matching.py`, `glossary_text`) : le texte utile d'un document
  rédigé d'un contrat (`contrats/<domaine>.<clé>.<document>.document.md`, `contrats/indexed.py`) et
  de la description d'un objet de la cartographie (`cartographie/objets/<type>/<fichier>.yaml`,
  `cartographie/indexed.py`) : le Markdown sans le code (blocs et extraits) ni les liens,
  découpé par bloc (titres compris). Rien pour un fichier illisible ou sans texte.
  L'extraction ne dépend que du fichier : aucune trace du glossaire dans l'index.
- **Lecture** (`definitions/mentions.py`, `GET …/definitions/{clé}/emplois`) : la
  correspondance avec le glossaire de la vue se calcule à la lecture (`search.fact_under`
  ne lit que ce fait), par la même règle que l'écran (`glossaryMatch.ts`, jeu de cas
  commun `glossaryMatch.cases.json`) ; les objets et les manifestes des contrats se lisent
  aussi dans l'index. Aucun fichier de `contrats/` ni de `cartographie/` n'est relu, et
  rien n'est écrit dans le dépôt : un terme ajouté au glossaire apparaît sans réenregistrer
  les textes. `INDEXER_VERSION` 20.

## Raw hors de l'index (ticket 1e5b3664)

Raw vit en base, par espace (`raw_objects`) ; ses faits y sont gardés
(`raw_objects.facts`, réinjectés par `sources/raw_index.with_raw`). L'index des
documents ne prend plus aucun fichier sous `sources/<source>/raw/` d'une vue :

- **Filtre à l'entrée** (`doc_index/service.indexable`) : à la comparaison (`compare_view`)
  comme à l'enregistrement d'une écriture du brouillon (`record_draft_write`) ; une
  suppression écrite sous `raw/` n'y entre pas non plus. Les ancres des vues de
  module n'y sont plus : elles vivent sous `views/` (type `vue_module`).
- **Motifs retirés** (`doc_index/extract.py`) : `schema_raw`, `extension_raw`,
  `diagramme_raw` (la copie d'un diagramme reste lue pour l'Explorateur, rangée dans les
  faits, sans document) ; `INDEXER_VERSION` 21 : chaque vue se recompare et perd les
  fichiers raw qu'elle gardait (les faits raw en base sont recalculés une fois).
- **Validation** : plus de niveau propre aux fichiers raw (`rules.level_for`) ;
  `ParseableRule` et `BrokenRefRule` ne lisent plus `raw/` ; les types raw ne déclarent
  aucune règle.
- Un `raw/` resté dans un dépôt d'avant l'epic se retire depuis la page Publier
  (`conventions-publication.md`).

## Espace Documentation dans l'index (ticket e00feca5)

Un document de `documentation/` est fait d'un ou deux fichiers (`conventions-documentation.md`) :
le Markdown d'un document local, le Markdown et l'annexe d'une copie de raw, le fichier
d'un lien externe. Type de document `documentation`, identité `{path}` : le chemin du
document dans l'arborescence, sans extension (`architecture/guide`). L'identité se lit dans
le chemin par la règle du service (`documentation.format.document_of_path` : slugs,
profondeur), pas par un motif recopié.

- **Documents** : chaque fichier d'un document est indexé comme le document
  `documentation` de son identité (`fields.part` : `markdown`, `annex` ou `link` ;
  `fields.directory` : son répertoire ; `readable`). Le Markdown et le lien portent la clé
  `documentation:<chemin>` et le titre (premier titre de niveau 1 du Markdown, `titre` du
  lien, le slug à défaut) : la recherche et la page de publication retrouvent le document
  par son titre. L'annexe porte la liaison avec l'original (`nature: raw_copy`, `source`,
  `chemin`) ; une annexe seule n'est pas un document, elle ne porte pas la clé. Un lien
  porte `nature: link` et son `url`. La nature d'un Markdown ne se lit pas dans ce seul
  fichier (local sans annexe, copie de raw avec elle) : ses champs n'en disent rien, elle
  se calcule à la lecture.
- **Pas de référence** : un document ne cite aucune identité de la vue. L'original d'une
  copie vit dans raw, en base, hors de l'index : la règle « documentation » le vérifie.
- **Ce qui n'est pas un document** : le manifeste d'un répertoire (`repertoire.yaml`), un
  fichier d'un autre genre, un nom qui n'est pas un slug, un répertoire au nom invalide ou
  trop profond — indexés sans document (seulement `path:`).
- **Faits** (`documentation/indexed.py`, fait `documentation`) : ce que la liste lit de
  chaque fichier, fonction du seul fichier — le titre du Markdown (jamais son texte), la
  liaison de l'annexe (source, chemin, empreinte), le titre et l'URL du lien, le nom
  affiché du manifeste d'un répertoire.
- **Liste** : `list_documents` lit les documents dans l'index (`index_lister`,
  `index_facts` : `documentation/`). L'arborescence se reconstruit des faits
  (`tree_from_index`), par la règle de `read_tree` : mêmes répertoires, mêmes documents,
  même nature (le Markdown l'emporte sur un lien de même slug). Mêmes éléments et même
  version que la lecture des fichiers ; la version d'une copie couvre ses deux fichiers
  (elle se calcule de leurs empreintes), l'annexe est un fichier lié (`related`). Un
  répertoire sans document n'est pas listé.
- **Validation** (`documentation/rules.py`, règle `documentation`, entre fichiers) : la
  règle lit l'arborescence par le service (`read_tree`) et range ses problèmes par niveau.
  - *Erreur* : lien sans titre ou sans URL valide (`documentation_link_title_missing`,
    `documentation_link_url_invalid`), fichier de lien qui n'en est pas un
    (`documentation_link_unreadable`), Markdown qui n'est pas en UTF-8
    (`documentation_unreadable`), annexe illisible ou incomplète
    (`documentation_annex_invalid`), annexe sans son Markdown
    (`documentation_annex_orphan`), deux documents de même slug
    (`documentation_slug_duplicate`), manifeste de répertoire qui n'en est pas un
    (`documentation_directory_unreadable`). Un YAML illisible est déjà signalé par
    `parseable` : il ne l'est pas une seconde fois.
  - *Avertissement* : fichier d'un autre genre (`documentation_file_unknown`), nom qui
    n'est pas un slug (`documentation_name_invalid`), répertoire au nom invalide ou trop
    profond (`documentation_directory_name_invalid`, `documentation_directory_too_deep` ;
    un répertoire n'est pas un fichier de l'index, chacun de ses fichiers porte le
    constat).
  - *Original disparu d'une copie de raw* (`documentation_original_missing`) :
    avertissement, sur l'annexe. Même mécanisme et même niveau que les références d'une
    relation Flux vers un contrat (ticket 38b57b11) : raw est pris dans la portée que pose
    la passe (`contrats.raw.raw_scope`, `scoped_raw`) ; hors portée, l'état est inconnu et
    rien n'est signalé. Un original qui a seulement changé n'est pas un problème.
- **Page de publication** : un problème sur un fichier d'un document mène à l'écran de la
  Documentation, ouvert sur ce document. `INDEXER_VERSION` 22.

## Thèmes dans l'index (ticket 12843b76)

Le répertoire d'un thème (`themes/<slug>/`, `conventions-themes.md`) range son manifeste et
ses documents locaux. Deux types de document, sur le modèle de l'espace Documentation
(ticket e00feca5) :

- `theme`, identité `{slug}` : le manifeste (`manifest.yaml`) ;
- `theme_document`, identité `{theme, document}` : un document local (`<document>.md`, à
  plat dans le répertoire du thème).

Le slug du thème et celui du document se lisent dans le chemin par la règle du service
(`themes/indexed.py` : slugs, pas de sous-répertoire), pas par un motif recopié.

- **Documents** : le manifeste porte la clé `theme:<slug>` et le label du thème (le slug à
  défaut : manifeste illisible ou sans label) ; `fields` : `readable`, `references` (leur
  nombre). Un document local porte la clé `theme_document:<thème>/<document>` et son titre
  (premier titre de niveau 1, le slug à défaut) ; `fields` : `theme`, `readable`. La
  recherche et la page de publication retrouvent le thème par son label.
- **Références** : le manifeste cite chaque élément référencé par la clé que cet élément
  porte dans l'index — `Reference.key`, `<type>:<identité>`
  (`carto_objet:application/APP-CRM`, `sequence:SEQ-COMMANDE`,
  `documentation:architecture/guide`). Supprimer l'élément fait donc revalider le manifeste
  (`db_mark_dependents`). Une référence écrite à la main, de type inconnu ou d'identité mal
  formée, ne désigne rien : elle n'est pas citée.
- **Pas de règle `references`** : comme pour une séquence, le type ne la déclare pas. C'est
  la règle « themes » qui signale une référence cassée, par le service des thèmes ; elle
  ne l'est pas deux fois, et pas au niveau « erreur » de `reference_unknown`.
- **Ce qui n'est pas un document** : un fichier à la racine de `themes/`, un répertoire
  dont le nom n'est pas un slug, un sous-répertoire d'un thème, l'annexe d'une copie de
  raw, un lien externe, un fichier d'un autre genre ou au nom invalide — indexés sans
  document (seulement `path:`).
- **Faits** (`themes/indexed.py`, fait `theme`) : ce que la liste lit de chaque fichier,
  fonction du seul fichier — pour le manifeste, le thème tel que le service le lit
  (`parse_manifest` : label, description, références dans l'ordre du format) ; pour un
  document local, son titre (jamais son texte).
- **Liste** : `list_documents` lit les thèmes et leurs documents locaux dans l'index
  (`index_lister`, `index_facts` : `themes/`), reconstruits des faits (`themes_from_index`,
  `local_documents_from_index`) : mêmes éléments, même ordre (par label) et même version
  que la lecture des fichiers. Ce qui ne se lit pas dans un seul fichier se calcule sur les
  fichiers de la vue : un Markdown accompagné d'une annexe est une copie de raw, pas un
  document local. Un répertoire sans manifeste lisible n'est pas listé, ni ses documents.
- **Validation** (`themes/rules.py`, règle `themes`, entre fichiers) : la règle lit les
  thèmes par le service (`read_themes`, `broken_references`) et range ses constats par
  niveau.
  - *Référence cassée* (`theme_reference_broken`, arguments `slug`, `type`, `id`) :
    **avertissement**, sur le manifeste, où la référence est écrite. Même mécanisme et même
    niveau que les références d'une relation Flux vers un contrat (ticket 38b57b11) : le
    service détecte, la règle signale, la publication avertit sans bloquer. L'élément a
    été supprimé ailleurs, ou son identité a changé (un document de la Documentation
    déplacé change de chemin, donc d'identité). Rien n'est retiré ni réparé d'office.
  - *Erreur* : manifeste qui n'est pas un objet (`theme_unreadable`), manifeste sans label
    (`theme_label_missing`), rubrique des références mal formée
    (`theme_references_invalid`), document local qui n'est pas en UTF-8
    (`theme_document_unreadable`). Un YAML illisible est déjà signalé par `parseable` : il
    ne l'est pas une seconde fois.
  - *Avertissement* : référence écrite à la main de type inconnu, d'identité mal formée ou
    en double (`theme_reference_type_unknown`, `theme_reference_id_invalid`,
    `theme_reference_duplicate` ; une référence mal formée garde ce constat, elle n'est pas
    en plus « cassée ») ; ce qui n'est pas d'un thème et que l'écran ne montre pas —
    répertoire sans manifeste ou au nom invalide (`theme_manifest_missing`,
    `theme_slug_invalid`), sous-répertoire (`theme_directory_unsupported`), copie de raw ou
    lien externe (`theme_document_unsupported`), fichier d'un autre genre ou au nom invalide
    (`theme_file_unknown`, `theme_document_name_invalid`). Un répertoire n'est pas un
    fichier de l'index : chacun de ses fichiers porte le constat.
- **Page de publication** : chaque constat a son libellé (`validation_theme_*`, français et
  anglais). Le lien vers l'écran des thèmes reste à poser dans `documentPath`
  (`PublicationValidation.tsx`) quand la route de l'écran existe. `INDEXER_VERSION` 23.
