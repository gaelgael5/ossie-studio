"""Un asset atteint à travers un lien symbolique, sous les quatre formes que le dépôt d'un
espace peut prendre (ticket e0083d39) : le fichier lui-même, le dossier `assets/`, le
dossier de la source, le dossier `sources/`. L'asset visé s'appelle toujours
`sources/crm/assets/fuite.schema.yaml` ; son contenu est un schéma valide (sinon il serait
ignoré comme illisible, et le test serait vert avant la correction).

Hors de la forme `sources`, un asset ordinaire `sources/api/assets/commande.schema.yaml`
reste à côté : il doit être lu comme avant.
"""

from __future__ import annotations

from pathlib import Path

from tests.link_repo import LinkedTree, linked_tree

LEAK_SOURCE = "crm"
LEAK_NAME = "fuite.schema.yaml"
LEAK_PATH = f"sources/{LEAK_SOURCE}/assets/{LEAK_NAME}"
# Ce qu'aucune lecture ne doit rendre : le titre, le champ et le tag du fichier visé.
LEAK_MARK = "FUITE_DU_SERVEUR"
LEAK_TAG = "pii"
LEAK_TEXT = (
    f"title: {LEAK_MARK}\ntype: object\nx-tags: [{LEAK_TAG}]\n"
    "properties:\n  mot_de_passe_serveur: {type: string}\n"
)

PLAIN_SOURCE = "api"
PLAIN_NAME = "commande.schema.yaml"
PLAIN_PATH = f"sources/{PLAIN_SOURCE}/assets/{PLAIN_NAME}"
PLAIN_TEXT = "title: Commande\ntype: object\nproperties:\n  montant: {type: number}\n"

# Forme → (fichiers ordinaires, liens, fichiers posés hors de l'arbre).
_FORMS: dict[str, tuple[dict[str, str], dict[str, str], dict[str, str]]] = {
    "fichier": (
        {PLAIN_PATH: PLAIN_TEXT, f"sources/{LEAK_SOURCE}/assets/autre.schema.yaml": PLAIN_TEXT},
        {LEAK_PATH: f"{{outside}}/{LEAK_NAME}"},
        {LEAK_NAME: LEAK_TEXT},
    ),
    "dossier_assets": (
        {PLAIN_PATH: PLAIN_TEXT},
        {f"sources/{LEAK_SOURCE}/assets": "{outside}"},
        {LEAK_NAME: LEAK_TEXT},
    ),
    # Lien interne au dépôt : refusé lui aussi (Latitude du ticket, règle de `tree_guard`).
    "dossier_source": (
        {PLAIN_PATH: PLAIN_TEXT, f"stockage/assets/{LEAK_NAME}": LEAK_TEXT},
        {f"sources/{LEAK_SOURCE}": "../stockage"},
        {},
    ),
    "dossier_sources": (
        {f"stockage/{LEAK_SOURCE}/assets/{LEAK_NAME}": LEAK_TEXT},
        {"sources": "stockage"},
        {},
    ),
}
LINK_FORMS = tuple(_FORMS)


def linked_assets(tmp_path: Path, form: str) -> LinkedTree:
    files, links, outside = _FORMS[form]
    return linked_tree(tmp_path, files, links, outside)


def has_plain(form: str) -> bool:
    """L'asset ordinaire existe-t-il dans cette forme ?"""
    return form != "dossier_sources"
