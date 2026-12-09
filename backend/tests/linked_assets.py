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

LINK_FORMS = ("fichier", "dossier_assets", "dossier_source", "dossier_sources")
# Le dossier réel (relatif à la racine de l'arbre) de la source `crm` dans chaque forme :
# là où un test pose ce que la source contient d'autre (manifeste, raw).
_LEAK_SOURCE_DIR = {
    "fichier": f"sources/{LEAK_SOURCE}",
    "dossier_assets": f"sources/{LEAK_SOURCE}",
    "dossier_source": "stockage",
    "dossier_sources": f"stockage/{LEAK_SOURCE}",
}


def _form(
    form: str, leak: str, plain: str
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Forme → (fichiers ordinaires, liens, fichiers posés hors de l'arbre)."""
    if form == "fichier":
        return (
            {PLAIN_PATH: plain, f"sources/{LEAK_SOURCE}/assets/autre.schema.yaml": PLAIN_TEXT},
            {LEAK_PATH: f"{{outside}}/{LEAK_NAME}"},
            {LEAK_NAME: leak},
        )
    if form == "dossier_assets":
        return (
            {PLAIN_PATH: plain},
            {f"sources/{LEAK_SOURCE}/assets": "{outside}"},
            {LEAK_NAME: leak},
        )
    # Lien interne au dépôt : refusé lui aussi (Latitude du ticket, règle de `tree_guard`).
    if form == "dossier_source":
        return (
            {PLAIN_PATH: plain, f"stockage/assets/{LEAK_NAME}": leak},
            {f"sources/{LEAK_SOURCE}": "../stockage"},
            {},
        )
    return (
        {f"stockage/{LEAK_SOURCE}/assets/{LEAK_NAME}": leak},
        {"sources": "stockage"},
        {},
    )


def linked_assets(
    tmp_path: Path, form: str, leak_text: str = LEAK_TEXT, plain_text: str = PLAIN_TEXT
) -> LinkedTree:
    """`leak_text` / `plain_text` : le contenu de l'asset visé et de l'asset ordinaire,
    quand un lecteur a besoin d'autre chose que le schéma par défaut (un `$ref`…)."""
    files, links, outside = _form(form, leak_text, plain_text)
    return linked_tree(tmp_path, files, links, outside)


def leak_source_dir(tree: LinkedTree, form: str) -> Path:
    """Le dossier réel de la source `crm` (hors lien), pour y poser un manifeste ou un
    raw sans passer par le lien."""
    return tree.root / _LEAK_SOURCE_DIR[form]


def has_plain(form: str) -> bool:
    """L'asset ordinaire existe-t-il dans cette forme ?"""
    return form != "dossier_sources"
