# Rôles du compagnon

Rôles prêts à l'emploi pour le catalogue des rôles d'agent (back-office, page « Rôles »).
Un rôle ne porte que des consignes données au compagnon à l'ouverture de sa session : il
oriente sa façon de travailler et de répondre, il ne donne aucun droit. Les droits restent
ceux du profil agent choisi par la personne, et le compagnon ne publie jamais.

## Organisation

Un dossier par rôle, un sous-dossier par langue (`fr-fr`, `en-us`), et dans chacun un
fichier `role.md` :

- l'en-tête (YAML) porte le **libellé** (`label`, 80 caractères au plus) et la
  **description** (`description`, 300 caractères au plus) ;
- le corps, en Markdown, porte les **consignes** (20 000 caractères au plus).

| Rôle | Dossier |
|---|---|
| Architecte | [`architect/`](architect/) |

## Utiliser un rôle

Pas encore d'import : dans le back-office, créer un rôle et y recopier le libellé, la
description et le corps du fichier `role.md` de la langue voulue. Les consignes sont lues
à l'ouverture de chaque session du compagnon : une session déjà ouverte garde les
anciennes jusqu'à sa fermeture.
