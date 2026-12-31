# Ossie Studio

**La cartographie de votre système d'information : dessinée, reliée, et rangée dans votre
propre dépôt Git.**

Quelles applications avons-nous ? Quel processus s'arrête si l'une d'elles tombe ? Quelles
données échangent-elles ? Ossie Studio répond à ces questions avec une cartographie vivante :
chaque application, processus ou serveur a sa fiche, ses liens avec les autres, et sa place
dans les diagrammes.

![Exemple : une boutique en ligne sur trois couches, du métier au serveur](https://raw.githubusercontent.com/wiki/gaelgael5/ossie-studio/images/archimate/exemple-boutique.svg)

Elle repose sur [ArchiMate 3.2](https://github.com/gaelgael5/ossie-studio/wiki/ArchiMate-en-accéléré),
la notation standard de l'architecture d'entreprise. Pas besoin de la connaître pour
commencer : l'écran ne propose que les liens qu'elle permet.

## Ce que fait la cartographie

### Décrire

- **Types** : les sortes d'objets que vous suivez (application, processus, serveur…). Chacun
  repose sur l'un des 61 éléments ou des 11 relations d'ArchiMate, et reçoit vos propres
  propriétés.
- **Objets** : une fiche par élément, avec sa documentation, ses propriétés, ses tags, ses
  relations et son historique.
- **Relations** : une relation est aussi un objet, avec sa fiche. Un lien interdit entre deux
  types est refusé ; vous pouvez ajuster ces règles pour chaque type.
- **Identifiants et champs calculés** : la clé d'un objet peut être générée par une formule, et
  des champs se calculer à partir des autres.

### Dessiner

| Diagramme | Pour montrer | Notation |
|---|---|---|
| **Diagrammes** | les applications, les processus et leurs liens, en une ou plusieurs vues | ArchiMate |
| **Séquences** | qui échange avec qui, dans quel ordre | diagramme de séquence |
| **Processus** | qui fait quoi, étape par étape | BPMN |
| **Décisions** | les règles qui mènent à une décision | DMN |

Un diagramme ArchiMate **réutilise les objets** de la cartographie, il ne les recopie pas :
renommer une application la renomme dans tous ces diagrammes. Une séquence, un processus ou une
décision se rattache à l'objet qu'il détaille.

### Explorer

- Les objets voisins d'un objet, en dessin, en matrice ou en diagramme de flux (Sankey).
- La page **Liaisons** : ce que chaque paire de types peut relier, et ce qui l'est vraiment.
- La **recherche globale** (Ctrl+K), depuis n'importe quel écran.
- Les **thèmes** : des raccourcis vers les objets et les documents d'un même sujet.

### Alimenter

- **Import d'objets** depuis un fichier CSV, Excel ou JSON, une API REST ou GraphQL. Un import
  se prépare une fois, s'essaie sans rien écrire, puis se rejoue.
- **Import de diagrammes** : BPMN, DMN, et séquences Mermaid ou PlantUML.
- **Verrous** : un objet qui vient d'un import peut être mis en lecture seule.

### Relier au réel

Un objet peut pointer vers le **contrat d'interface** qu'il expose, le **jeu de données** qu'il
porte ou la **page de documentation** qui l'explique. Ses propriétés peuvent prendre leurs
valeurs dans un **référentiel** de l'entreprise.

### Partager

- **Export** des diagrammes, séquences et processus en Mermaid, PlantUML ou SVG.
- **Image publique** d'un diagramme, à coller dans un site ou un wiki par un simple lien.
- **Fiches Markdown** produites à la publication, pour un moteur de recherche documentaire.

### Se faire aider par une IA

Un **compagnon** (Claude, GitHub Copilot, ou un modèle compatible OpenAI) lit et complète la
cartographie dans un volet de l'écran. Un agent externe peut faire de même par le serveur MCP
de l'application (`/mcp`). Dans les deux cas, l'IA n'a jamais plus de droits que vous, écrit
dans **votre brouillon**, et ne publie jamais.

## Comment ça marche

1. Vous écrivez dans **votre brouillon** : vous seul le voyez.
2. Ossie **vérifie** : une erreur bloque la publication.
3. Vous **publiez** dans le dépôt Git de votre espace (GitHub, GitLab ou Azure DevOps).

Tout est en fichiers lisibles, dans **votre** dépôt. Par exemple, l'application du dessin et son
lien avec la prise de commande :

```yaml
# cartographie/objets/application/app-boutique.yaml
cle: APP-BOUTIQUE
type: application
nom: Boutique en ligne
documentation: Présente le catalogue et prend les commandes.
proprietes:
  criticite: haute
```

```yaml
# cartographie/objets/sert/rel-boutique-prise-commande.yaml
cle: REL-BOUTIQUE-PRISE-COMMANDE
type: sert
source: application/APP-BOUTIQUE
cible: processus-metier/PRC-PRISE-COMMANDE
nom: Sert
```

Vous gardez donc l'historique, les branches, les versions et la relecture de Git, et vos
données restent à vous si vous arrêtez Ossie.

## Autour de la cartographie

La cartographie s'utilise seule. Ces modules la complètent, et chacun s'ouvre selon les droits
de la personne :

| Module | À quoi il sert |
|---|---|
| **Référentiels** | les listes de valeurs communes (pays, statuts, entités…) |
| **Définitions** | le glossaire métier |
| **Contrats** | les interfaces et leurs versions : OpenAPI, GraphQL, WSDL, Avro, messages, fichiers |
| **Documentation** | les documents rédigés ici, ou repris des sources |
| **Collecte** | lire ce qui existe dans les dépôts Git, PostgreSQL, SQL Server, Snowflake, Salesforce et dbt Cloud |
| **Modèles** | la couche sémantique (Apache Ossie) : domaines, jeux de données, relations, métriques |
| **Gouvernance** | les tags, les certifications et les classifications |

## Installer

Il faut une machine Linux x86_64 avec Docker (Compose 2.24 ou plus récent) et 5 Go libres.
Rien ne se construit sur place : les images sont déjà publiées.

```bash
git clone https://github.com/gaelgael5/ossie-studio.git
```

```bash
sudo ossie-studio/deploy/install.sh
```

Le script pose quelques questions, démarre l'application et attend qu'elle réponde. À la
première ouverture, elle vous fait créer le compte administrateur.

Kit sans clone, stack Komodo, base externe, registre interne, mise à jour et sauvegarde :
[deploy/README.md](deploy/README.md).

## Se servir de l'application

Le [manuel utilisateur](https://github.com/gaelgael5/ossie-studio/wiki) décrit chaque écran ; le
bouton **Aide** ouvre la bonne page. Pour commencer :

1. [Prise en main](https://github.com/gaelgael5/ossie-studio/wiki/Prise-en-main) : se connecter, se repérer.
2. [Espaces et branches](https://github.com/gaelgael5/ossie-studio/wiki/Espaces-et-branches) : relier votre dépôt Git.
3. [Types](https://github.com/gaelgael5/ossie-studio/wiki/Cartographie-Types), puis
   [Objets](https://github.com/gaelgael5/ossie-studio/wiki/Cartographie-Objets) : vos premières fiches.
4. [Diagrammes](https://github.com/gaelgael5/ossie-studio/wiki/Cartographie-Modèles) : votre premier dessin.
5. [Brouillon et publication](https://github.com/gaelgael5/ossie-studio/wiki/Brouillon-et-publication) : partager votre travail.

Les notations en version courte :
[ArchiMate](https://github.com/gaelgael5/ossie-studio/wiki/ArchiMate-en-accéléré),
[BPMN](https://github.com/gaelgael5/ossie-studio/wiki/BPMN-en-accéléré),
[DMN](https://github.com/gaelgael5/ossie-studio/wiki/DMN-en-accéléré).

L'interface existe en français et en anglais. Les comptes, les profils et les connexions se
règlent dans l'application :
[Réglages](https://github.com/gaelgael5/ossie-studio/wiki/Réglages).

## Contribuer

Un bug ou une idée : les [issues](https://github.com/gaelgael5/ossie-studio/issues). Pour
développer, tester, construire les images ou copier le code vers Azure :
[CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

[MIT](LICENSE)
