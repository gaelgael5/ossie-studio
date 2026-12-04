# Navigation : revenir là d'où l'on vient

Ticket docflow 0a5b6031 (epic « Documentation » 7609b4d5).

> « Il faut que l'expérience utilisateur (la flèche de retour en haut à gauche) nous ramène
> au bon endroit. » — « Oui l'origine mais aussi la vue. Si j'avais fait un filtre dans la
> liste des documents, quand je reviens j'ai les mêmes. » — Gael

## Le principe

Un écran qui en ouvre un autre lui donne **son adresse complète** (chemin et paramètres)
dans le paramètre d'URL `retour`. L'écran ouvert affiche alors, en haut à gauche,
« ← d'où l'on vient ». Comme la vue d'un écran est elle-même dans ses paramètres d'URL,
revenir à cette adresse restaure la vue : filtres, élément sélectionné, dépliage.

```
/contrats/CTR-COMMANDES?document=guide&retour=%2Fdocumentation%3Fnature%3Draw_copy%26doc%3D…
```

- **Tout est dans l'URL** : un rechargement de page ou un lien partagé garde le retour.
- **Sans `retour`** (écran ouvert depuis son menu) : l'écran garde son retour habituel.
- **Une origine peut porter sa propre origine** : les retours s'enchaînent.
- **Sécurité** : seule une adresse de l'application est acceptée (un chemin qui commence par
  un seul `/`). Tout le reste est ignoré : le retour ne mène jamais vers un autre site.
- **Origine qui n'existe plus** : c'est l'écran d'origine qui s'en occupe. La Documentation
  ouvre le répertoire parent le plus proche, avec un mot pour le dire.

## Le code (`frontend/src/navigation/origin.tsx`)

| Élément | Rôle |
|---|---|
| `OriginLink` | un lien vers un autre écran, qui retient l'écran où l'on est et sa vue |
| `withOrigin(to, origine)` | la même chose pour une adresse construite à la main |
| `OriginBack` | le bouton « ← … », à poser en haut de l'écran ouvert ; rien sans origine |
| `BackLink` | pour un écran qui a déjà son bouton de retour (« ← Modèles ») : il ramène à l'origine, sinon reste ce qu'il était |
| `useOrigin()` | l'origine lue dans l'URL (pour y revenir après une suppression, par exemple) |
| `useHere()` | l'adresse de l'écran où l'on est, vue comprise |
| `ORIGIN_LABELS` | le nom affiché d'une origine, par préfixe d'adresse (`/documentation` → « Documentation ») ; un écran absent de la liste s'appelle « Retour » |

## Brancher un écran

1. **L'écran d'origine** porte sa vue dans ses paramètres d'URL (voir
   `documentation/view.ts`) et utilise `OriginLink` pour ses liens sortants.
2. **L'écran ouvert** pose `<OriginBack />` en haut à gauche, ou remplace son bouton de
   retour par `<BackLink>`. S'il réécrit ses paramètres d'URL, il conserve `retour` (ne pas
   repartir d'une liste de paramètres vide). S'il navigue vers un écran voisin dont on
   revient (fiche d'une relation), il transmet l'origine avec `withOrigin`.
3. Ajouter le nom de l'écran d'origine dans `ORIGIN_LABELS` s'il doit être nommé.

## Ce qui est branché

Écrans d'origine (leurs liens sortants retiennent la vue) :

| Origine | Vers |
|---|---|
| Documentation (document ou répertoire d'un contrat) | fiche d'un contrat |
| Documentation (répertoire thématique : ligne d'un élément, répertoire d'un thème — ticket 5c0bd047) | objet, modèle, séquence, processus, décision ; écran du thème |
| écran d'un thème (`ElementLink`, le seul composant qui pose ces liens) | objet, modèle, séquence, processus, décision, document de la Documentation |

Écrans qui savent revenir à une origine :

| Écran | Retour |
|---|---|
| fiche d'un contrat | `OriginBack` ; après suppression du contrat, retour à l'origine |
| Documentation | `OriginBack` |
| objet de cartographie | `BackLink` (« ← Retour aux objets ») ; l'origine suit le détour par la fiche d'une relation ; après suppression, retour à l'origine |
| modèle, séquence, processus, décision | `BackLink` (« ← Modèles », « ← Séquences », …) |
| écran d'un thème | `OriginBack` |

« Position dans la liste » : au retour, la ligne sélectionnée de l'arborescence est ramenée
à l'écran.

Les écrans d'origine qui ont un nom sur le bouton de retour (« ← Documentation »,
« ← Thèmes ») sont déclarés dans `ORIGIN_LABELS` ; les autres donnent « ← Retour ».
