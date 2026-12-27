"""Skills livrées par Ossie pour faire des DSL (Gael, 08/12/2026 : « il faut que tu
ajoutes des skills pour améliorer les capacités de l'agent pour faire des DSL »).

Une skill par langage de diagramme d'Ossie — modèle ArchiMate (`carto_modele` et son
dessin), processus BPMN (`processus`), décision DMN (`decision`), séquence Mermaid
(`sequence`) — et une pour la méthode commune. Elles sont données à **chaque** session du
compagnon, sans rien cocher : le moteur n'en voit que le nom et la description, et charge
le texte d'une skill quand la demande la concerne (outil `skill`) ; elles ne coûtent donc
presque rien tant qu'elles ne servent pas.

Elles complètent les standards de la surface MCP (`describe_standard`), sans les répéter :
le standard dit ce qu'Ossie accepte, la skill dit comment s'y prendre pour réussir du
premier coup (ordre des gestes, pièges, mise en page, vérification).

Pour en changer le texte, l'administrateur publie au catalogue une skill du même nom : la
sienne remplace celle d'Ossie (même règle que les skills par type de fichier). Une skill
du même nom cochée par la personne la remplace aussi.
"""

from __future__ import annotations

from collections.abc import Sequence

import asyncpg

from ossie_studio.companions.runtime import SessionSkill

_METHOD = """\
Méthode pour créer ou modifier un diagramme dans Ossie-studio (modèle ArchiMate, processus \
BPMN, décision DMN, séquence). Les skills dsl-modele-archimate, dsl-processus-bpmn, \
dsl-decision-dmn et dsl-sequence-mermaid donnent le détail de chaque langage.

1. Se situer. La ligne de contexte en tête de chaque message donne le slug de l'espace de la \
conversation : travaille dans celui-là, sauf si la personne en demande un autre \
(`list_spaces` les donne). Si la personne parle de « ce \
modèle », « cette page », « ici », appelle `get_current_page` : elle dit la page regardée et \
le document qu'elle montre.
2. Lire le standard avant la première écriture : `describe_standard` avec le nom du type \
(`carto-modele`, `carto-graphique`, `bpmn`, `dmn`, `sequence`). Recopie exactement les noms de \
types, de champs d'identité et de filtres de `list_document_types` : ils sont souvent en \
français (`cible`, `carto_modele`). Ne devine jamais un nom.
3. Partir de l'existant. Cherche les objets de la cartographie avec `list_documents` \
(document_type `carto_objet`, filtres `nature`, `source`, `cible`, view='draft'). N'invente \
jamais une clé : un diagramme ne référence que des objets qui existent. S'il en manque, \
propose de les créer (`carto_objet`), relations comprises, AVANT le diagramme, et attends \
l'accord de la personne.
4. Écrire dans le brouillon : `write_documents` pour créer ou remplacer, `patch_document` \
pour une retouche (JSONPath pour le YAML et la séquence, XPath pour BPMN et DMN). Une \
écriture groupée (plusieurs documents dans un même `write_documents`) passe ou échoue d'un \
bloc : mets-y les objets, les relations et le diagramme qui vont ensemble.
5. Vérifier. Relis avec `read_document` (view='draft') ; pour un modèle, `snapshot_model` \
montre ce que la page dessine (nœuds, liens, éléments sautés). Lis les avertissements rendus \
par l'écriture.
6. Montrer. Termine en donnant le lien de la page avec `get_document_url`, en lien Markdown.

En cas de refus : lis le message, les noms possibles et la suggestion qu'il propose, \
corrige ce qui est nommé, et ne relance pas le même appel à l'identique."""

_ARCHIMATE = """\
Faire un modèle ArchiMate de la cartographie (document_type `carto_modele`, et son dessin \
`carto_graphique`). Suis d'abord la méthode de la skill dsl-methode.

Ce qu'est un modèle : une sélection d'objets et de relations de la cartographie (`elements`, \
`relationships` : des clés), et des vues qui les dessinent. Le modèle ne porte jamais le \
contenu des objets.

Étapes :
1. Liste les objets et relations à montrer (`list_documents carto_objet`, view='draft'). Pour \
chaque clé gardée, relève le `path` de son document : `documents` doit contenir le chemin de \
CHAQUE objet et relation gardés (sinon refus).
2. Une relation relie deux éléments eux-mêmes gardés par le modèle. Choisis le type de \
relation selon ArchiMate : Serving (une application sert un processus), Access (lit/écrit une \
donnée), Flow (échange d'information), Triggering (enchaînement), Assignment (un acteur ou un \
composant réalise un comportement), Realization, Composition, Aggregation, Association. Les \
types de la cartographie sont des slugs de l'espace (`list_documents carto_type`) basés sur \
ces types ArchiMate : utilise le slug, pas le nom ArchiMate.
3. Les vues : chaque nœud a un `id` unique dans la vue (N1, N2…) et désigne un `element` gardé \
(ou une `note`, ou un `cadre` avec des `enfants`). Chaque connexion a un `id`, une \
`relationship` gardée, et `de` / `vers` qui sont des ids de nœuds de la même vue dont les \
éléments sont la source et la cible de la relation. Une vue lisible montre 5 à 20 éléments ; \
au-delà, fais plusieurs vues (par couche, par processus, par point de vue).
4. Le dessin (`carto_graphique`, identité : le slug du modèle) : sans lui, tout s'empile. Place \
les nœuds sur une grille : largeur `l` 160, hauteur `h` 70, 80 à 120 px d'écart. Range par \
couche, de haut en bas : métier (acteurs, processus), puis application (composants, \
services, données), puis technologie. À l'intérieur d'une couche, de gauche à droite dans le \
sens des flux. Pour les connexions, choisis des ancres qui évitent les croisements \
(`droite`→`gauche` sur une même ligne, `bas`→`haut` entre couches).
5. Écris objets manquants, relations, modèle et dessin dans un même `write_documents`, puis \
appelle `snapshot_model` : vérifie le nombre de nœuds et de connexions, et que `skipped` est \
vide. Donne le lien avec `get_document_url` (document_type `carto_modele`).

Pièges : deux objets de même clé dans un modèle (`model_key_ambiguous`) ; une connexion entre \
nœuds qui ne portent pas la source et la cible de la relation ; un id de nœud réutilisé dans \
une autre vue est permis, pas dans la même."""

_BPMN = """\
Faire un processus BPMN 2.0 (document_type `processus`). Suis d'abord la méthode de la skill \
dsl-methode, et lis `describe_standard bpmn`.

Règles d'Ossie :
- Le processus détaille un processus métier de la cartographie : sur le `bpmn:process`, mets \
`<urban:reference cle="…" type="…"/>` dans `bpmn:extensionElements` vers un objet de type \
BusinessProcess (sinon `write_process_unattached`). Déclare le namespace `urban` \
(https://github.com/gaelgael5/urban-bpmn/schema/1.0) sur `bpmn:definitions`.
- Le fichier contient son diagramme (`bpmndi:BPMNDiagram`) : sans lui, refus.
- Les couloirs (`bpmn:lane`), participants, objets et magasins de données peuvent référencer \
l'objet qu'ils représentent (acteur, rôle, document métier, application) : vérifie que la clé \
existe.

Construire un XML juste du premier coup :
1. Un `bpmn:startEvent`, au moins un `bpmn:endEvent` ; des `bpmn:task` (ou userTask, \
serviceTask) nommées par un verbe à l'infinitif (« Valider la commande »).
2. Chaque `bpmn:sequenceFlow` a un `id`, un `sourceRef` et un `targetRef` existants. Un \
`bpmn:exclusiveGateway` qui se divise a un flux sortant par branche, chacun nommé par sa \
condition (« Montant > 1000 », « Sinon »), et une passerelle de jonction plus loin.
3. Des ids uniques et lisibles (Task_Valider, Flow_3). Les couloirs listent leurs éléments avec \
`bpmn:flowNodeRef`.
4. Le diagramme : un `bpmndi:BPMNShape` par élément (bpmnElement = son id), un \
`bpmndi:BPMNEdge` par flux avec au moins deux `di:waypoint`. Tailles : événement 36 x 36, tâche \
100 x 80, passerelle 50 x 50. Mise en page de gauche à droite, environ 150 px entre deux étapes ; \
une branche alternative décalée de 120 px vers le bas ; un couloir de 150 à 200 px de haut, \
les éléments centrés dans leur couloir. Les waypoints partent du bord droit d'une forme et \
arrivent au bord gauche de la suivante (y = centre de la forme).
5. Écris, puis lis les avertissements : un élément rattaché à un objet que le processus métier \
ne relie pas n'est qu'un avertissement, mais signale-le à la personne. Pour une retouche, \
`patch_document` en XPath (`describe_standard xpath`). Termine par le lien \
`get_document_url` (document_type `processus`)."""

_DMN = """\
Faire une décision DMN (document_type `decision`). Suis d'abord la méthode de la skill \
dsl-methode, et lis `describe_standard dmn`.

Règles d'Ossie :
- XML DMN 1.2 à 1.6 avec son diagramme (`dmndi:DMNDI`, un `dmndi:DMNShape` au moins) ; jamais \
d'entité XML déclarée. Le préfixe `dmndi` et le namespace du modèle doivent être de la même \
version (exemple du standard : 20230324).
- Rattachement : `<urban:reference cle="…" type="…"/>` dans `extensionElements` — sur \
`definitions` pour l'objet détaillé (son type doit admettre `dmn`), sur un `inputData`, un \
`knowledgeSource`, une `decision` ou un `businessKnowledgeModel` pour l'objet qu'il \
représente (jamais une relation). Une contrainte, un principe ou une représentation est un \
`knowledgeSource` ; une donnée ou un objet métier un `inputData`.

Construire la logique :
1. Le graphe des exigences (DRD) : chaque `decision` déclare ce dont elle dépend — \
`informationRequirement` avec `requiredInput href="#Input_x"` (donnée) ou `requiredDecision \
href="#Decision_y"` (sous-décision), `knowledgeRequirement` vers un BKM, \
`authorityRequirement` vers une source de connaissance.
2. La table de décision : `hitPolicy` explicite (UNIQUE par défaut : une seule règle doit \
s'appliquer ; FIRST : la première dans l'ordre ; COLLECT : toutes). Une `input` par critère \
avec son `inputExpression` (typeRef : string, number, boolean, date) ; une `output` nommée et \
typée. Chaque `rule` a exactement une `inputEntry` par input et une `outputEntry` par output.
3. Le FEEL des cellules : `-` pour « peu importe », `< 100`, `>= 1000`, `[100..1000)` pour un \
intervalle, `"GOLD"` (chaîne entre guillemets), `"A","B"` pour une liste, `not("X")`, `true`. \
Dans le XML, échappe `<` en `&lt;` et `>` en `&gt;`. Vérifie que les règles couvrent tous les \
cas et ne se chevauchent pas en UNIQUE.
4. Le diagramme : un `dmndi:DMNShape` par élément du graphe (décision 180 x 80, donnée 125 x 45), \
les décisions en haut, leurs données en dessous, et un `dmndi:DMNEdge` par exigence \
(waypoints du bas de l'élément requis vers le bas de la décision).
5. Retouche avec `patch_document` en XPath (préfixes `dmn:` et `dmndi:`). Termine par le lien \
`get_document_url` (document_type `decision`)."""

_SEQUENCE = """\
Faire un diagramme de séquence (document_type `sequence`). Suis d'abord la méthode de la \
skill dsl-methode, et lis `describe_standard sequence`.

Le contenu a deux champs : `mermaid` (un `sequenceDiagram` en Mermaid pur, rien de propre à \
Ossie) et `extend` (l'annexe : nom, objet détaillé, références vers la cartographie).

Écrire le Mermaid :
1. Déclare les participants en tête, avec un alias court : `participant B as Boutique`, \
`actor C as Client`. L'alias identifie le participant dans l'annexe.
2. Les messages : `->>` appel synchrone, `-->>` réponse, `-)` envoi asynchrone ; \
`activate B` / `deactivate B` pour montrer qui travaille. Les blocs : `alt condition` / \
`else autre cas` / `end`, `opt`, `loop`, `par` / `and`. Les notes : `Note over A,B: texte`.
3. Identifiants : la ligne juste avant chaque message, note ou bloc porte un commentaire \
`%% @m-xxxx` (message), `%% @n-xxxx` (note) ou `%% @b-xxxx` (bloc), avec 4 à 8 caractères \
minuscules ou chiffres. Quand tu modifies une séquence existante, GARDE les ids existants : \
l'annexe s'y rattache.

L'annexe (`extend`, version 1) :
- `nom` ; `detaille` : l'objet détaillé `<type>/<CLÉ>`, dont le type admet `sequence` \
(souvent une interaction) ;
- `items.<alias>.reference` : l'objet que le participant représente, `{cle, type, nom}` \
(application, acteur…) ;
- `items.<id de message>.reference` : la relation de type Flow que le message porte. Cherche-la \
avec `list_documents carto_objet` filtre `source` / `cible` entre les deux objets ; s'il n'y en \
a pas, propose de la créer avant.
- `items.<id>.description` : une description en Markdown.

Vérifie que chaque échange important a sa référence de flux, puis relis avec `read_document` \
(view='draft'). Pour une retouche : `patch_document` en JSONPath (`$.mermaid` pour le texte, \
`$.extend.items['m-7f3a'].reference`). Termine par le lien `get_document_url` \
(document_type `sequence`)."""

BUILTIN: tuple[SessionSkill, ...] = (
    SessionSkill(
        "dsl-methode",
        "Méthode commune pour créer ou modifier un diagramme (modèle, processus BPMN, "
        "décision DMN, séquence) dans Ossie-studio : se situer, lire le standard, partir de "
        "l'existant, écrire, vérifier, donner le lien.",
        _METHOD,
    ),
    SessionSkill(
        "dsl-modele-archimate",
        "Créer ou modifier un modèle ArchiMate de la cartographie (carto_modele) et son "
        "dessin (carto_graphique) : éléments, relations, vues, mise en page, vérification.",
        _ARCHIMATE,
    ),
    SessionSkill(
        "dsl-processus-bpmn",
        "Créer ou modifier un processus BPMN 2.0 (processus) rattaché à un processus métier : "
        "XML valide, passerelles, couloirs, diagramme et mise en page.",
        _BPMN,
    ),
    SessionSkill(
        "dsl-decision-dmn",
        "Créer ou modifier une décision DMN (decision) : graphe des exigences, table de "
        "décision, FEEL des cellules, rattachement à la cartographie, diagramme.",
        _DMN,
    ),
    SessionSkill(
        "dsl-sequence-mermaid",
        "Créer ou modifier un diagramme de séquence (sequence) : Mermaid sequenceDiagram, "
        "identifiants des messages, annexe rattachant participants et flux à la cartographie.",
        _SEQUENCE,
    ),
)


async def builtin_skills(
    conn: asyncpg.Connection, chosen: Sequence[SessionSkill]
) -> tuple[SessionSkill, ...]:
    """Les skills d'Ossie pour une session : texte remplacé par une skill publique du même
    nom ; écartée si la personne a coché une skill du même nom (la sienne prime)."""
    rows = await conn.fetch(
        "SELECT name, description, instructions FROM companion_skills "
        "WHERE status = 'public' AND name = ANY($1::text[])",
        [s.name for s in BUILTIN],
    )
    custom = {r["name"]: SessionSkill(r["name"], r["description"], r["instructions"]) for r in rows}
    mine = {s.name for s in chosen}
    return tuple(custom.get(s.name, s) for s in BUILTIN if s.name not in mine)
