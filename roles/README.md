# Rôles du compagnon

Rôles prêts à l'emploi pour le catalogue des rôles d'agent (back-office, page « Rôles »).
Un rôle ne porte que des consignes données au compagnon à l'ouverture de sa session : il
oriente sa façon de travailler et de répondre, il ne donne aucun droit. Les droits restent
ceux du profil agent choisi par la personne, et le compagnon ne publie jamais.

## Organisation

Un dossier par rôle, un sous-dossier par langue (`fr-fr`, `en-us`), et dans chacun un
fichier `role.md`, dans cet ordre :

- le titre `#` : le **libellé** (80 caractères au plus) ;
- le titre `##` qui suit : la **description courte**, en une phrase (300 caractères au plus) ;
- tout le reste : les **consignes**, en Markdown (20 000 caractères au plus). Leurs
  sections commencent à `###`, pour que le premier `#` et le premier `##` restent le
  libellé et la description.

Les skills suivent le même principe dans `skills/` : un dossier par skill, un
sous-dossier par langue, et dans chacun un fichier `skill.md` :

- le titre `#` : le **nom** de la skill, en minuscules et tirets (`framing`, 64
  caractères au plus) ;
- le titre `##` qui suit : la **description**, sur une ligne (1 024 caractères au plus).
  Le compagnon ne voit qu'elle pour décider de charger la skill : elle dit ce que fait
  la skill **et quand s'en servir** ;
- tout le reste : les **consignes** (20 000 caractères au plus), sections à `###`.

La liste des rôles et skills, avec leurs fichiers par langue, est dans
[`toc.yml`](toc.yml) : c'est elle qui fait foi.

## Importer dans Ossie-studio

Dans le back-office des compagnons, la section « Import par URL » liste les TOC à lire,
chacune avec sa langue. Celle de ce dépôt y est par défaut, en français :
`https://raw.githubusercontent.com/gaelgael5/ossie-studio/main/roles/toc.yml`. Elle est
lue sur `main` : un rôle ou une skill n'est importable qu'une fois arrivé sur `main`.

Le bouton « Importer » des sections « Rôles d'agent » et « Skills » lit toutes les TOC
et montre ce qu'elles proposent. Une entrée dont le nom existe déjà est grisée : elle ne
s'importe pas, et un rôle importé se modifie ensuite dans le back-office, pas ici. Les
consignes sont lues à l'ouverture de chaque session du compagnon : une session déjà
ouverte garde les anciennes jusqu'à sa fermeture.

Une autre TOC peut être ajoutée (lien brut, ou lien de la page GitHub du fichier) : elle
suit la même organisation, et son dépôt doit être public.
