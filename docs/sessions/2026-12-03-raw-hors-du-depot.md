# Session du 3 décembre 2026 (soir) — Epic « Raw hors du dépôt de travail »

Workspace docflow `ossie-studio`, bloc `backlog`, epic **d92d068f**. Note écrite pour
reprendre sans perte ; elle fait suite à `2026-12-03-verification-tickets-et-lot-cartographie.md`,
dont les **règles de Gael restent valables** (fusion sur `dev` décidée par Gael, pas de PR
sans sa demande, jamais `--force` ni rebase, pas deux suites pytest en même temps, passage
en Done décidé par Gael).

Branche : `claude/eloquent-newton-m6qqf0`. **Rien n'est poussé** : le push a été refusé par
le contrôle de sécurité de la session (trois fois) ; à pousser par Gael ou avec son accord
explicite. **Ticket 7 (clôture) : avec Gael uniquement.**

## L'epic en une phrase
Raw (ce que la collecte produit) quitte le dépôt Git de travail et vit en base, par espace ;
seule la version de la collecte précédente est gardée ; seul le travail humain reste dans
Git (assets, contrats, documents, manifestes, ancres choisies des modules).

## Ce qui a été fait (commits locaux, dans l'ordre)
| Ticket | Docflow | Commits | Statut docflow |
|---|---|---|---|
| 1. Stockage en base + collecte incrémentale | 8f46251b | `bc0bf20` | en_review |
| 5. Primitives MCP lisent raw en base | 69c297b7 | `aee68dc`, complément `ad8bce1` | en_review |
| 2. Explorateur raw lit la base | e9016242 | `57b7aca` | en_review |
| 3. Curation, orphelins, tri, exclusions | 8e38a05e | `3cfa41f`, `6aee35c`, `2da0ac3` | en_review |
| 4. Contrats marqués depuis raw | fe9b62bd | `cc3d249` | en_review |
| 6. Bascule (plus rien dans Git) | 1e5b3664 | `d8ce65c` (lot A), `437064a` + `28cd4f9` (lot B), `538b26c` | en_dev → en_review après suite verte |

Chaque fiche docflow a sa section « Réalisation », ses écarts et ses questions.

### Points de conception à retenir
- **Tables** (`0072_raw_objects.sql`) : `raw_collections` (dernière collecte d'une source)
  et `raw_objects` (un fichier de raw par ligne : contenu, sha256, état
  new/modified/unchanged, version précédente, faits). **`0073`** : `raw_collections.changed_at`,
  avancée par la collecte **et** par un retrait hors collecte (exclusion) ; c'est la base de
  `db_raw_digest`, clé des caches de l'Explorateur et du catalogue des contrats.
- **Modules** : `sources/raw_store.py` (stockage), `sources/raw_index.py` (`db_raw_index`,
  `with_raw` : raw de la vue ignoré, raw de la base ajouté), `sources/raw_reads.py` (état raw
  pour la curation et la validation), `contrats/raw.py` (catalogue des contrats, portée
  `raw_scope`), `mcp_surface/raw_documents.py`, `sources/leftover_raw.py` (avis « Retirer »).
- **Ancres des modules** : seules les ancres choisies, dans
  `sources/<source>/views/<clé du module>.view.yaml` ; liens calculés à la lecture depuis le
  module en base (décision de l'orchestrateur, **à valider par Gael**).
- **Version d'un objet raw** pour les agents : sha256 en base (plus l'empreinte Git).
- **Index des documents** : plus aucun fichier sous `sources/*/raw/` ; `INDEXER_VERSION` 21.
- **Aides de test** : `tests/raw_helpers.py` (`store_raw`, `forge_collect`, `recollect`,
  `raw_copies`…), une seule implémentation.

## Vérifications
- Avant le ticket 6 : suite backend complète **2 950 passés**.
- Après le ticket 6 : frontend complet 1 411 passés, `tsc` et eslint sans erreur (un
  avertissement préexistant dans `CurationPage.tsx`) ; mypy : 15 erreurs préexistantes dans
  4 fichiers hors epic (`api/classifications.py`, `api/referentiels.py`,
  `api/cartographie_referentiels.py`, `property_controls.py`). Suite backend complète :
  relancée après fusion (résultat dans la fiche du ticket 6).

## Questions ouvertes pour Gael (les plus structurantes ; détail dans chaque fiche)
1. Ancres des modules dans `sources/<source>/views/` : emplacement validé ?
2. Historique d'un objet raw (onglet « Historique », `review/history`, `review/raw-at`) :
   le retirer (recommandé) ou un historique des collectes en base (ticket à part) ?
3. Revue de curation : ajouter la date de collecte au jeton (`head_sha`) pour qu'une
   collecte la périme (recommandé) ?
4. Brouillon d'avant l'epic qui écrit encore sous `raw/` : filtrer ces écritures à la
   publication, sauf les suppressions (recommandé) ?
5. Bouton « Retirer sources/*/raw/ » : droit `sources:declare` (choisi) ou `sources:collect` ?
6. Raw par espace : une exclusion (ou une suppression) dans une branche le retire pour toutes
   les branches ; une collecte depuis une autre branche le fait revenir. C'est voulu ?
7. Suppression d'une source par un agent MCP : aligner sur l'écran (index et surveillance
   gardés jusqu'à la publication) ?
8. Version raw = sha256 ; libellés « modifié à la collecte » / « Depuis la collecte
   précédente » / « Revue de la curation » ; texte wiki prêt dans
   `docs/sessions/wiki-sources-raw-en-base.md`.

## Pistes techniques notées
- Deux mécanismes donnent le raw aux règles de validation (paramètre explicite du ticket 3,
  portée `raw_scope` du ticket 4) : à unifier.
- `raw_texts` (lecture groupée) est dans `explorer_service.py` ; `db_get_raw_objects` existe
  dans `raw_store.py` : à rapprocher.
- Le message du commit `28cd4f9` dit que la liste `module_views` reste : elle a été retirée
  à la fusion (code mort).
