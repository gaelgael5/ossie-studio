"""Règle de publication de l'espace Documentation (ticket docflow e00feca5, epic
« Documentation — un espace unique pour les documents » 7609b4d5).

Le répertoire `documentation/` est vérifié avant publication, comme les autres dossiers du
travail. La règle ne contrôle rien elle-même : elle lit l'arborescence par le service
(`format.read_tree`) et range ses problèmes de lecture par niveau.

**Erreurs** (la publication est refusée) : un lien externe sans titre ou sans URL valide,
ou dont le fichier n'est pas un lien ; l'annexe d'une copie de raw illisible ou incomplète ;
une annexe sans son Markdown ; deux documents de même slug dans un répertoire ; un Markdown
qui n'est pas en UTF-8 ; le manifeste d'un répertoire qui n'en est pas un. Un YAML illisible
est déjà signalé par la règle « fichier lisible » (`drafts.validation.ParseableRule`) : il
ne l'est pas une seconde fois ici.

**Avertissements** (la publication passe) : un fichier d'un autre genre, un nom qui n'est
pas un slug, un répertoire au nom invalide ou trop profond. Ces fichiers ne sont pas des
documents : l'espace Documentation ne les montre pas. Un répertoire n'est pas un fichier de
l'index : le constat est porté par chacun de ses fichiers, que l'espace ignore tous.

**Original disparu d'une copie de raw** : avertissement, sur l'annexe, où la liaison est
écrite. Même mécanisme et même niveau que les références d'une relation Flux vers un
contrat (ticket 38b57b11) : raw vit en base, par espace ; la passe de validation le pose
dans la portée (`contrats.raw.raw_scope`) et la règle l'y prend (`scoped_raw`). Hors
portée, l'état de l'original est inconnu : rien n'est signalé, jamais « disparu » faute
d'avoir pu le vérifier. Un original qui a seulement changé n'est pas un problème : la
copie se rafraîchit depuis l'écran.

**Source en attente de publication** (ticket 15183a72, décision de Gael du 11/12/2026) :
une copie dont la source n'est déclarée que dans le brouillon d'une autre personne sur la
même branche (`RawContracts.pending`) n'a pas perdu son original : pas d'« original
disparu », un avertissement `source_pending_publication` qui nomme la source. La
publication attend la sienne. Brouillon de l'autre supprimé sans publier : « original
disparu » revient.

Le type de document `documentation` déclare cette règle au niveau « erreur » : un constat
garde le niveau que la règle lui donne (`doc_index.rules.level_for`).
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.contrats.format import source_exists
from ossie_studio.contrats.raw import scoped_raw
from ossie_studio.documentation.format import (
    NATURE_RAW_COPY,
    ORIGIN_MISSING,
    DocProblem,
    origin_state,
    read_tree,
)
from ossie_studio.drafts.validation import Finding, Level, ParseableRule, _digest
from ossie_studio.sources.pending import SOURCE_PENDING

RULE = "documentation"
ORIGINAL_MISSING = "documentation_original_missing"

# Ce que la lecture signale sans bloquer : des fichiers que l'espace ne montre pas.
WARNINGS = frozenset(
    {
        "documentation_file_unknown",
        "documentation_name_invalid",
        "documentation_directory_name_invalid",
        "documentation_directory_too_deep",
    }
)

_PARSEABLE = ParseableRule()


class DocumentationRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        tree = read_tree(view)
        out: list[Finding] = []
        for problem in tree.problems:
            level: Level = "warning" if problem.code in WARNINGS else "error"
            for path in _files_of(view, problem):
                try:
                    data = (view / path).read_bytes()
                except OSError:
                    data = b""
                if level == "error" and _PARSEABLE.check_file(path, data) is not None:
                    continue  # déjà signalé : fichier illisible
                out.append(
                    Finding(level, path, self.name, problem.code, dict(problem.args),
                            _digest(view / path))
                )  # fmt: skip
        raw = scoped_raw()
        for document in tree.documents:
            origin = document.origin
            if document.nature != NATURE_RAW_COPY or origin is None:
                continue  # une liaison illisible est déjà une erreur de l'annexe
            if (
                raw is not None
                and origin.source in raw.pending
                and not source_exists(view, origin.source)
            ):
                out.append(
                    Finding("warning", document.annex, self.name, SOURCE_PENDING,
                            {"id": document.id, "source": origin.source},
                            _digest(view / document.annex))
                )  # fmt: skip
            if origin_state(view, origin, raw) != ORIGIN_MISSING:
                continue
            args = {"id": document.id, "source": origin.source, "path": origin.path}
            out.append(
                Finding("warning", document.annex, self.name, ORIGINAL_MISSING, args,
                        _digest(view / document.annex))
            )  # fmt: skip
        return out


def _files_of(view: Path, problem: DocProblem) -> list[str]:
    """Les fichiers qui portent le constat : le fichier en cause, ou, pour un répertoire
    (nom invalide, trop profond), chacun des fichiers qu'il contient."""
    target = view / problem.path
    if not target.is_dir():
        return [problem.path]
    return [p.relative_to(view).as_posix() for p in sorted(target.rglob("*")) if p.is_file()]
