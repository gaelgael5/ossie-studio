# Instructions pour les agents qui travaillent sur Ossie Studio

## Aucune donnée réelle d'utilisateur ou de client dans le dépôt

Ossie Studio est publié en open source. Le dépôt ne contient **aucune donnée qui vient d'un système réel** sur lequel Ossie a été essayé. Décision de Gael, 14/12/2026 : « sinon ça introduit du code [du client] dans le produit qui doit rester opensource ».

**Ce qui est interdit dans le dépôt** (code, tests, fixtures, commentaires, docstrings, textes de l'écran, messages de commit, descriptions de PR) :
- noms d'entreprises, de marques, de projets, d'applications, de trigrammes, d'équipes ou de personnes ;
- domaines, emails, URLs, noms de machines, adresses IP ;
- organisations et dépôts de forge ;
- noms de bases, de schémas, de tables, de contrats, de chemins d'API, de champs, d'énumérations, d'attributs ou de classes recopiés d'un système réel, même avec le nom de l'entreprise retiré ;
- vocabulaire métier d'un utilisateur réel employé comme données d'exemple ;
- mesures prises sur des données réelles quand elles les identifient.

**Comment faire à la place**
- Quand du code ou des données réels servent d'exemple, il faut les **transposer** avec des noms inventés et un autre métier, en gardant seulement la forme utile au test : `Acme`, `Globex`, `Initech`, `example.com` / `example.org`, adresses `192.0.2.x` (RFC 5737), une librairie ou une boutique en ligne. Un remplaçant ne doit pas être dérivé du nom d'origine.
- Un cas réel se gère par une **règle générique**, jamais par un nom en dur. Exemple : « une classe qui hérite de `RouteAttribute` donne une route », et non le nom de l'attribut du client.
- Dans un commentaire, une décision se justifie par sa raison (« mesuré sur un gros dépôt »), sans désigner la source réelle.
- **Au moindre doute** sur l'origine d'un terme, il faut demander à Gael avant de l'écrire ou de le garder.

**Contrôle avant chaque commit**
- La liste des termes interdits n'est **pas** dans ce dépôt, puisqu'elle les citerait. Elle est tenue dans docflow (workspace `ossie-studio`, epic « Ossie open source : un dépôt sans aucune référence au client de test »).
- Avant chaque commit, `git diff --cached` doit être recherché avec ces termes, et ne doit rien renvoyer.
- Les fichiers ignorés qui gardent d'anciennes valeurs (`__pycache__/`, `frontend/dist/`, `.mcp.json`) ne sont jamais versionnés ni archivés.
