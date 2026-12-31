# Installer Ossie-studio sur Azure : questions pour l'équipe IT

Installation visée : une instance interne, pour une équipe, dans l'abonnement Azure de
l'entreprise. Elle comprend une VM Linux qui fait tourner [`compose.yaml`](compose.yaml)
avec Docker Compose, une base Azure Database for PostgreSQL (version 16) et un Azure Key
Vault pour les secrets.

Ces questions sont à poser à l'équipe qui gère Azure **avant** l'installation. Les trois
premières sont celles qui changent le plus la façon d'installer.

## Les trois questions qui comptent le plus

1. **La sortie internet passe-t-elle par un proxy obligatoire ? Avec inspection TLS ?**
   Trois fonctions d'Ossie se connectent en direct, sans passer par le proxy : les
   serveurs MCP supplémentaires, les contrats lus par leur URL et les imports par API.
   C'est voulu : elles contrôlent ainsi que l'adresse saisie n'atteint pas le réseau
   interne. Derrière un proxy obligatoire, ces trois fonctions ne marchent pas sans une
   évolution d'Ossie. Si le proxy inspecte le TLS (il re-signe les certificats), il faut
   fournir le certificat racine de l'entreprise au conteneur du backend.

2. **L'appli peut-elle être joignable depuis internet, ou seulement depuis le réseau de
   l'entreprise ?**
   Sur le réseau interne seul, l'équipe utilise Ossie normalement depuis ses postes. Mais
   deux usages ne marchent pas :
   - un service d'IA hébergé dans le cloud et branché sur Ossie (`/mcp`) ;
   - les liens publics (page publique d'un contrat, diagramme affiché sur un autre site)
     ouverts par des lecteurs extérieurs à l'entreprise.

3. **Y a-t-il un modèle imposé : zone d'accueil Azure, images de VM validées, règles
   Azure Policy ?**
   La réponse fixe qui crée les ressources (VM, disque, base, Key Vault, réseau) et
   comment.

## Les autres questions

4. **Les images peuvent-elles venir de `ghcr.io`, ou faut-il passer par un registre
   interne ?**
   Avec un registre interne (Azure Container Registry), il faut y recopier ou y construire
   les images à chaque nouvelle version d'Ossie
   ([Images d'un registre interne](README.md#images-dun-registre-interne)).

5. **Quel relais HTTPS utiliser, et qui gère le nom DNS et le certificat ?**
   Le relais doit attendre une réponse jusqu'à 300 s, accepter des envois jusqu'à 100 Mo,
   ne pas mettre en tampon `/mcp` (réponses en flux), et transmettre les en-têtes `Host`
   et `X-Forwarded-Proto`.

6. **Qui enregistre l'application dans Entra ID pour la connexion des personnes ?**
   Adresse de retour à déclarer : `https://<nom DNS>/auth/oidc/callback`.

7. **Quels flux sortants peuvent être ouverts ?**
   Indispensables : `ghcr.io` et `pkg-containers.githubusercontent.com` (images), les
   dépôts du système de la VM, le serveur PostgreSQL (5432), `login.microsoftonline.com`
   (Entra ID). Les autres dépendent des fonctions que l'équipe activera : forges Git
   (GitHub, GitLab, Azure DevOps), bases lues par Ossie (PostgreSQL, SQL Server,
   Snowflake, Salesforce), fournisseurs d'IA (Anthropic, GitHub Copilot, OpenAI ou
   compatible, passerelle LiteLLM), serveurs MCP supplémentaires, contrats lus par URL,
   imports par API, envoi de mails par Listmonk.

8. **Quelles règles s'appliquent aux données ?**
   Ossie lit du code source et en envoie des extraits aux fournisseurs d'IA choisis.
   Région Azure imposée ? Fournisseurs d'IA admis ? Un service Azure OpenAI ou Foundry
   reste dans le périmètre Azure de l'entreprise : c'est souvent le plus simple à faire
   accepter.

9. **Qui se charge des mises à jour de sécurité de la VM, de la supervision et des
   sauvegardes ?**
   Pour la supervision, l'adresse `/api/health` n'est verte que si la base répond, si le
   schéma est à jour et si les volumes sont inscriptibles. À sauvegarder : la base, les
   volumes `work` et `snapshots`, et la clé `SECRETS_MASTER_KEY`.

10. **Quel budget mensuel, et sur quel centre de coût ?**

## À vérifier de notre côté

- **Taille de la VM** : la mesurer avec `docker stats` sur l'instance de test, pendant
  une collecte et pendant une session de compagnon (les deux moments les plus gourmands).
  Hypothèse de départ : 4 vCPU et 16 Go.
- **Taille du disque** : mesurer la place prise par les volumes sur l'instance de test.
- **Derrière un proxy** : tester sur place les flux Git, Copilot, OpenAI, bases lues et
  mails. Le code ne dit pas encore s'ils suivent le proxy déclaré (`HTTPS_PROXY`) ;
  seul l'assistant Claude est vérifié.
