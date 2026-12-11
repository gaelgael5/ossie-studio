"""Règle de publication des imports (ticket docflow 108a4a81).

Gael, 28/11/2026 : « assure-toi que dans la page de publication on fasse bien tous
les tests pour que ce que l'on pousse soit cohérent. » Les contrôles d'un import
existaient (`parse_declaration`, `check_declaration`, `check_template`) mais ne
servaient qu'à son enregistrement ; ils passent dans le journal de validation, au
niveau **erreur**, pour les imports des référentiels (`referentiels/<nom>/imports/`)
comme de la cartographie (`cartographie/imports/<type>/`) :

- déclaration illisible, ou dont un réglage est faux (libellé, format, séparateur,
  encodage, stratégie de suppression) : sur la déclaration ;
- template JSLT absent (le trio est incomplet) : sur la déclaration ;
- template JSLT qui ne se compile pas : sur le template, avec la ligne.

Le fichier d'exemple n'est pas exigé : un import peut s'enregistrer sans lui.
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.import_target import IMPORTS_DIR as CARTO_IMPORTS_DIR
from ossie_studio.cartographie.key_rules import key_registry
from ossie_studio.drafts.validation import Finding, _digest
from ossie_studio.imports.declaration import check_declaration, parse_declaration
from ossie_studio.imports.engine import check_template
from ossie_studio.imports.errors import ImportsError
from ossie_studio.referentiels.repo import imports_dir, list_referentiels
from ossie_studio.slugs import is_valid_slug


def import_folders(view: Path) -> list[str]:
    """Les dossiers d'imports de la vue : ceux des référentiels, puis ceux des types
    de la cartographie (un dossier par type)."""
    folders = [imports_dir(name) for name in list_referentiels(view)]
    carto = view / CARTO_IMPORTS_DIR
    if carto.is_dir():
        folders += [f"{CARTO_IMPORTS_DIR}/{d.name}" for d in sorted(carto.iterdir()) if d.is_dir()]
    return [f for f in folders if (view / f).is_dir()]


class ImportRule:
    name = "import"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for folder in import_folders(view):
            for file in sorted((view / folder).glob("*.yaml")):
                slug = file.stem
                if not is_valid_slug(slug):
                    continue  # `<slug>.provenance.yaml`, tenu par l'import lui-même
                out.extend(self._check_import(view, folder, slug))
        return out

    def _check_import(self, view: Path, folder: str, slug: str) -> list[Finding]:
        rel = f"{folder}/{slug}.yaml"
        digest = _digest(view / rel)

        def error(path: str, code: str, digest_of: str, **args: str) -> Finding:
            return Finding("error", path, self.name, code, {"import": slug, **args}, digest_of)

        try:
            decl = parse_declaration(slug, (view / rel).read_text(encoding="utf-8"))
        except (ImportsError, OSError, UnicodeDecodeError):
            return [error(rel, "import_unreadable", digest)]
        out = [
            error(rel, p.code, digest, field=p.path, detail=p.detail)
            for p in check_declaration(decl)
        ]
        template_rel = f"{folder}/{slug}.jslt"
        template = view / template_rel
        if not template.is_file():
            out.append(error(rel, "import_template_missing", digest))
            return out
        try:
            source = template.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            out.append(error(template_rel, "template_syntax", _digest(template)))
            return out
        # Le template d'un import de la cartographie peut appeler `sequence`, `object` et
        # `type` (ticket b2dbad17) ; celui d'un référentiel, non.
        registry = key_registry() if folder.startswith(f"{CARTO_IMPORTS_DIR}/") else None
        for problem in check_template(source, registry):
            out.append(
                error(template_rel, problem.code, _digest(template), detail=problem.message,
                      line=str(problem.line) if problem.line is not None else "")
            )  # fmt: skip
        return out
