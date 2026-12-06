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

La liste des rôles et skills, avec leurs fichiers par langue, est dans
[`toc.yml`](toc.yml) : c'est elle qui fait foi.

## Utiliser un rôle

Pas encore d'import : dans le back-office, créer un rôle et y recopier le titre `#`
(Label), le titre `##` (Short description) et le reste du fichier (Instructions), sans
les `#` des deux titres. Les consignes sont lues
à l'ouverture de chaque session du compagnon : une session déjà ouverte garde les
anciennes jusqu'à sa fermeture.
