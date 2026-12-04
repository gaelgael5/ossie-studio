"""Règle de publication des thèmes (ticket docflow 12843b76, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation »).

Le répertoire `themes/` est vérifié avant publication, comme les autres dossiers du
travail. La règle ne contrôle rien elle-même : elle lit les thèmes par le service
(`format.read_themes`, `format.broken_references`) et range ce qu'il signale par niveau.

**Référence cassée** (Gael : « ça fait partie des vérifications avant la publication ») :
l'élément a été supprimé ailleurs, ou son identité a changé — un document de la
Documentation déplacé change de chemin, donc d'identité. **Avertissement**, sur le
manifeste du thème, où la référence est écrite : même mécanisme et même niveau que les
références d'une relation Flux vers un contrat (ticket 38b57b11 : le service détecte, la
règle signale, « la publication avertit sans bloquer »). Le thème reste lisible, rien
n'est retiré ni remplacé d'office : la référence se retire à l'écran ou par un agent.

**Erreurs** (la publication est refusée) : un fichier du thème qui ne se lit pas comme ce
qu'il est — un manifeste qui n'est pas un objet (le thème n'est pas rendu), un manifeste
sans label, une rubrique des références mal formée, un document local qui n'est pas en
UTF-8. Un YAML illisible est déjà signalé par la règle « fichier lisible »
(`drafts.validation.ParseableRule`) : il ne l'est pas une seconde fois ici.

**Avertissements** (la publication passe) : une référence écrite à la main de type
inconnu, d'identité mal formée ou en double (gardée, elle ne mène nulle part et se retire
comme les autres) ; et ce qui, sous `themes/`, n'est pas d'un thème et que l'écran ne
montre pas — un fichier ou un répertoire que rien ne reconnaît, un répertoire sans
manifeste ou dont le nom n'est pas un slug, une copie de raw ou un lien externe, un nom de
document qui n'est pas un slug. Un répertoire n'est pas un fichier de l'index : le constat
est porté par chacun de ses fichiers.

Les types de document `theme` et `theme_document` déclarent cette règle au niveau
« erreur » : un constat garde le niveau que la règle lui donne
(`doc_index.rules.level_for`).
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.drafts.validation import Finding, Level, ParseableRule, _digest
from ossie_studio.themes.format import (
    ThemeProblem,
    broken_references,
    manifest_path,
    read_themes,
)

RULE = "themes"
REFERENCE_BROKEN = "theme_reference_broken"

# Ce que la lecture signale sans bloquer : une référence qui ne mène nulle part, et des
# fichiers qui ne sont pas d'un thème.
WARNINGS = frozenset(
    {
        REFERENCE_BROKEN,
        "theme_reference_type_unknown",
        "theme_reference_id_invalid",
        "theme_reference_duplicate",
        "theme_manifest_missing",
        "theme_slug_invalid",
        "theme_file_unknown",
        "theme_directory_unsupported",
        "theme_document_unsupported",
        "theme_document_name_invalid",
    }
)

_PARSEABLE = ParseableRule()


class ThemeRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        themes = read_themes(view)
        out: list[Finding] = []
        for problem in themes.problems:
            level: Level = "warning" if problem.code in WARNINGS else "error"
            for path in _files_of(view, problem):
                try:
                    data = (view / path).read_bytes()
                except OSError:
                    data = b""
                if level == "error" and _PARSEABLE.check_file(path, data) is not None:
                    continue  # déjà signalé : fichier illisible
                out.append(
                    Finding(level, path, self.name, problem.code, _args(problem),
                            _digest(view / path))
                )  # fmt: skip
        for theme in themes.themes:
            path = manifest_path(theme.slug)
            for reference in broken_references(view, theme):
                if not reference.is_valid():
                    continue  # déjà signalée : type inconnu ou identité mal formée
                args = {"slug": theme.slug, "type": reference.type, "id": reference.id}
                out.append(
                    Finding("warning", path, self.name, REFERENCE_BROKEN, args,
                            _digest(view / path))
                )  # fmt: skip
        return out


def _args(problem: ThemeProblem) -> dict[str, str]:
    """Les arguments du constat, sans le détail technique d'une lecture ratée (le texte
    d'une erreur YAML n'est pas un libellé)."""
    return {name: value for name, value in problem.args.items() if name != "detail"}


def _files_of(view: Path, problem: ThemeProblem) -> list[str]:
    """Les fichiers qui portent le constat : le fichier en cause, ou, pour un répertoire
    (sans manifeste, au nom invalide, sous-répertoire d'un thème), chacun des fichiers
    qu'il contient."""
    target = view / problem.path
    if not target.is_dir():
        return [problem.path]
    return [p.relative_to(view).as_posix() for p in sorted(target.rglob("*")) if p.is_file()]
