"""Les domaines vus par l'index des documents (ticket fc5bb3b4, « Recherche par l'index
(3/6) »).

Les listes `domaine`, `dataset`, `relation_dataset` et `reference_dataset` montrent
presque tout le contenu d'un domaine (son `.domain.yaml`, ses documents Ossie et leurs
`.extend.yaml`) : l'index en garde le contenu lu, comme pour les valeurs d'un
référentiel (Gael, ticket c854ad1e : « oui » aux contenus entiers dans l'index, pour un
seul index).

**Faits** (`file_facts`) : pour chaque fichier d'un domaine (`<domaine>.domain.yaml`,
`<domaine>.<nom>.dataset.yaml`, `<domaine>.<nom>.vdataset.yaml`,
`<domaine>.<nom>.extend.yaml` — ticket 8962ed8d), le document lu, ou le motif de
l'échec de lecture. Un fichier de mise en page d'un diagramme (`.class.yaml`) ou un
diagramme ajouté (`.diagram.class.yaml`, ticket 579e0064) n'est ni un domaine ni un
dataset : aucun fait. **Domaines reconstruits** (`IndexedDomains`) :
`domain_from` assemble le domaine depuis ces documents, exactement comme `read_domain`
depuis les fichiers (mêmes validations, même ordre, mêmes erreurs).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ossie_studio.domains.documents import (
    CLASS_KIND,
    DIAGRAM_KIND,
    DOMAINS_DIR,
    Domain,
    DomainError,
    domain_from,
    domain_names,
    domains_of,
    is_valid_domain_name,
    parse_file_name,
)
from ossie_studio.parsers.conventions import SchemaReadError, check_json_types, load_schema


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Les faits d'un fichier posé directement dans `domaines/` ; None pour les autres."""
    parts = path.split("/")
    if len(parts) != 2 or parts[0] != DOMAINS_DIR:
        return None
    file = parse_file_name(parts[1])
    if file is None or file.kind in (CLASS_KIND, DIAGRAM_KIND):
        return None
    try:
        doc = load_schema(data.decode("utf-8"))
        # Ticket f19d34e8 : hors JSON, le document est illisible (comme à la lecture des
        # fichiers, `documents._load`), sinon ses faits ne se rangent pas en base.
        check_json_types(doc)
    except (UnicodeDecodeError, SchemaReadError) as exc:
        return {"domain_file": {"ok": False, "error": str(exc)}}
    return {"domain_file": {"ok": True, "doc": doc}}


Files = Mapping[str, tuple[str, dict[str, Any] | None]]


class IndexedDomains:
    """Les domaines d'une vue de l'index (fichiers posés dans `domaines/`)."""

    def __init__(self, files: Files) -> None:
        self._files = {
            path.split("/", 1)[1]: found
            for path, found in files.items()
            if path.startswith(f"{DOMAINS_DIR}/") and path.count("/") == 1
        }

    def names(self) -> list[str]:
        """Comme `list_domain_names` : les domaines qui ont leur `.domain.yaml`."""
        return domain_names(self._files)

    def read(self, name: str) -> Domain | None:
        """Comme `read_domain(root, name)`, depuis l'index."""
        if not is_valid_domain_name(name):
            return None

        def load(file: str) -> Any:
            facts = (self._files[file][1] or {}).get("domain_file") or {}
            if not facts.get("ok"):
                raise DomainError("document_unreadable", f"{file} : {facts.get('error')}")
            return facts.get("doc")

        return domain_from(name, self._files, load)

    def domains(self) -> list[Domain]:
        """Comme `list_domains(root)`, depuis l'index."""
        return domains_of(self.names(), self.read)
