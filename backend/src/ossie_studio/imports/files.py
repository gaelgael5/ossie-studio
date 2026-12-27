"""Lire et écrire les trois fichiers d'un import dans un dossier d'imports
(`folder`, relatif à la racine de la vue), quelle que soit la cible (enabler
4f32c8c6, repris de `referentiels/repo.py`). Tout est vérifié **avant**
d'écrire ; un refus lève ImportsError."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ossie_studio.imports.declaration import (
    FORMATS,
    Import,
    ImportDeclaration,
    check_declaration,
    declaration_document,
    dump_declaration,
    example_name,
    parse_declaration,
)
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.provenance import SUFFIX as PROVENANCE_SUFFIX
from ossie_studio.roundtrip import write_document
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import plain_path


def import_paths(folder: str, decl: ImportDeclaration) -> list[str]:
    return [
        f"{folder}/{decl.slug}.yaml",
        f"{folder}/{decl.slug}.jslt",
        f"{folder}/{example_name(decl.slug, decl.format)}",
    ]


def _read_one(directory: Path, slug: str) -> Import:
    """Les trois fichiers d'un import dont la déclaration existe. Une déclaration
    illisible, même non UTF-8, est refusée « import_unreadable » (ticket D20a)."""
    try:
        text = (directory / f"{slug}.yaml").read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ImportsError("import_unreadable", slug=slug) from None
    decl = parse_declaration(slug, text)
    template = directory / f"{slug}.jslt"
    example = directory / example_name(slug, decl.format)
    return Import(
        decl,
        template.read_text(encoding="utf-8") if template.is_file() else "",
        example.read_bytes() if example.is_file() else b"",
    )


def _slugs(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    # `<slug>.provenance.yaml` n'est pas un slug valide : tenu par l'import lui-même.
    return [f.stem for f in sorted(directory.glob("*.yaml")) if is_valid_slug(f.stem)]


def scan_imports(root: Path, folder: str) -> tuple[list[Import], list[str]]:
    """Les imports lisibles du dossier, et les slugs de ceux dont la déclaration est
    illisible (ticket D20a) : une déclaration abîmée n'empêche pas de lister les autres,
    et elle est désignée, pour que la personne sache quel fichier réparer."""
    directory = root / folder
    found: list[Import] = []
    unreadable: list[str] = []
    for slug in _slugs(directory):
        try:
            found.append(_read_one(directory, slug))
        except ImportsError as exc:
            if exc.code != "import_unreadable":
                raise
            unreadable.append(slug)
    return found, unreadable


def read_imports(root: Path, folder: str) -> list[Import]:
    """Tous les imports du dossier, pour un traitement qui doit les voir tous (suivre un
    renommage de propriété, lire un référentiel) : la première déclaration illisible
    est refusée « import_unreadable », qui la nomme."""
    directory = root / folder
    return [_read_one(directory, slug) for slug in _slugs(directory)]


def read_import(root: Path, folder: str, slug: str) -> Import:
    """Un import, par sa seule déclaration : celle d'un autre import du dossier, même
    illisible, n'y change rien (ticket D20a)."""
    directory = root / folder
    if not is_valid_slug(slug) or not (directory / f"{slug}.yaml").is_file():
        raise ImportsError("import_not_found", 404, slug=slug)
    return _read_one(directory, slug)


def _write_text(root: Path, rel: str, text: str) -> None:
    target = plain_path(root, root / rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def write_import(
    root: Path,
    folder: str,
    decl: ImportDeclaration,
    template: str,
    example: bytes,
    *,
    create: bool,
) -> Import:
    """Écrit les trois fichiers d'un import. `create` : le slug doit être libre
    (« import_slug_taken ») ; sinon l'import doit exister."""
    if not is_valid_slug(decl.slug):
        raise ImportsError("import_slug_invalid", slug=decl.slug)
    if not example and decl.example_file:
        # Plus de fichier d'exemple (retiré, ou format changé) : plus de nom d'origine.
        decl = replace(decl, example_file="")
    problems = check_declaration(decl)
    if problems:
        raise ImportsError("import_invalid", problems=problems)
    directory = root / folder
    declaration = directory / f"{decl.slug}.yaml"
    if create and declaration.is_file():
        raise ImportsError("import_slug_taken", 409, slug=decl.slug)
    if not create and not declaration.is_file():
        raise ImportsError("import_not_found", 404, slug=decl.slug)
    yaml_rel, jslt_rel, example_rel = import_paths(folder, decl)
    # Règle de sécurité (ticket bed6872e) : aucun des trois fichiers, ni l'ancien exemple
    # retiré, ne s'écrit ou ne se supprime à travers un lien symbolique ; tout est contrôlé
    # avant la première écriture.
    declaration_file = plain_path(root, root / yaml_rel)
    target = plain_path(root, root / example_rel)
    plain_path(root, root / jslt_rel)
    # Aller-retour (14bb8eb8) : la déclaration garde commentaires et forme.
    write_document(declaration_file, declaration_document(decl), lambda _d: dump_declaration(decl))
    _write_text(root, jslt_rel, template)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(example)
    # Format changé : l'ancien fichier d'exemple (autre extension) disparaît. Comparé par
    # nom : les formats d'API (« API REST », « GraphQL ») rangent leur réponse sous la même
    # extension que le JSON.
    current = example_name(decl.slug, decl.format)
    for other in {example_name(decl.slug, f) for f in FORMATS} - {current}:
        stale = plain_path(root, directory / other)
        if stale.is_file():
            stale.unlink()
    return Import(decl, template, example)


def delete_import(root: Path, folder: str, slug: str) -> None:
    """Supprime les trois fichiers d'un import, et sa provenance (« import_not_found »
    s'il n'existe pas)."""
    directory = root / folder
    if not is_valid_slug(slug) or not (directory / f"{slug}.yaml").is_file():
        raise ImportsError("import_not_found", 404, slug=slug)
    files = [f"{slug}.yaml", f"{slug}.jslt", *{example_name(slug, f) for f in FORMATS}]
    for file in [*files, f"{slug}{PROVENANCE_SUFFIX}"]:
        # Règle de sécurité (ticket bed6872e) : rien ne se supprime à travers un lien.
        target = plain_path(root, directory / file)
        if target.is_file():
            target.unlink()
