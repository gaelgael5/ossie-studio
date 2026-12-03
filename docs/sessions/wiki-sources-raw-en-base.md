# Wiki « Sources » : texte à jour après la bascule de raw en base

Ticket 1e5b3664 (epic « Raw hors du dépôt de travail »), 3 décembre 2026. Le wiki GitHub
est un autre dépôt : voici le texte des sections de la page `Sources` qui changent, à
reporter tel quel. Il a été écrit sans relire la page actuelle : garder sa structure, et
remplacer ou ajouter les sections ci-dessous à l'endroit qui leur correspond.

---

## Où vit ce que la collecte rapporte

Ce que la collecte descend d'une source (schémas des objets, extensions, manifestes
techniques, copies des documents, des contrats et des diagrammes) s'appelle le **raw**. Il
vit dans la base d'Ossie, par espace, et plus dans le dépôt Git de l'espace.

- Le raw n'est pas du travail : une nouvelle collecte le refait. Si l'application est
  perdue, il suffit de recollecter chaque source.
- Le travail fait sur le raw reste dans le dépôt, et passe par brouillon puis publication
  comme le reste : les assets retenus et leurs enrichissements, les règles de tri de la
  source, les revues, les ancres choisies dans la vue « Application » de l'Explorateur.

## Collecter une source

La collecte lit la source et inscrit son raw en base. **Elle n'écrit rien dans votre
brouillon** : il n'y a rien à publier après une collecte.

- Ce que la collecte rapporte se voit tout de suite, pour tout le monde : Explorateur,
  Curation, recherche, agents.
- Le compte rendu de collecte le dit à l'étape « Inscrit en base ».
- Les objets nouveaux ou modifiés depuis la collecte précédente portent leur pastille
  « nouveau » ou « modifié » ; la revue de curation dit ce qui change pour vos assets.

## Publier

Le raw n'est plus publié. La page « Publier mes modifications » ne montre que votre
travail :

- le bloc **Sources** liste, par source, les assets et les autres fichiers que votre
  brouillon modifie ; il ne montre plus d'objets raw ;
- la validation avant publication ne porte plus sur des fichiers raw : aucune ligne,
  aucune erreur ni information sur `sources/<source>/raw/`.

### Avis « Retirer sources/*/raw/ du dépôt »

Un dépôt qui date d'avant cette version peut encore contenir des dossiers
`sources/<source>/raw/` : plus rien ne les lit. La page Publier l'indique (« Votre dépôt
garde N fichiers sous sources/*/raw/ … ») et propose le bouton **Retirer sources/*/raw/
du dépôt**.

- Le bouton demande une confirmation, qui donne le nombre de fichiers de chaque source.
- La suppression de tous ces dossiers est écrite dans votre brouillon, en une seule
  fois ; le bloc Sources la résume (« Raw retiré du dépôt : N fichiers sous raw/ ») et
  elle s'annule comme toute modification du brouillon.
- À la publication, les dossiers disparaissent du dépôt. La base n'est pas touchée :
  chaque source garde le raw de sa dernière collecte.
- Il faut le droit de déclarer les sources (`sources:declare`) ; sans lui, l'avis
  s'affiche sans bouton.

## Supprimer une source

La suppression d'une source retire **tout de suite** son raw de la base et efface le code
descendu de sa source ; son manifeste et ses assets sont retirés dans votre brouillon,
publiés ensuite. Annuler la suppression dans le brouillon garde la déclaration, mais le
raw est perdu : il faut **recollecter** la source. La fenêtre de suppression le dit
avant de confirmer.
