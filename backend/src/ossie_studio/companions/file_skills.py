"""Skills d'analyse par type de fichier (Gael, 08/12/2026 : « il faudrait que pour chaque
type de document on ait des skills permettant de faciliter l'analyse »).

Ossie en livre une par type (`BUILTIN`). Quand un fichier de ce type est joint à un
message, ses instructions accompagnent le message, sans que la personne ait à la cocher
(décision de Gael : « fournies et activées d'office »). Pour en changer le texte,
l'administrateur publie au catalogue une skill du même nom : la sienne remplace celle
d'Ossie (comme les profils de relations fournis par Ossie).

Elles sont jointes au message plutôt que données à la session : les skills d'une session
se fixent à son ouverture, alors qu'un fichier arrive à n'importe quel tour. Elles vivent
dans le code et non au catalogue : le catalogue reste celui que l'administrateur tient.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

import asyncpg


@dataclass(frozen=True)
class FileSkill:
    name: str
    instructions: str
    file_types: tuple[str, ...]


_PRESENTATION = """\
Le fichier joint est une présentation : Ossie-studio en a extrait le texte, diapositive par \
diapositive (« ## Slide N »), avec les notes de l'orateur (« Speaker notes »). Les images, \
schémas et mises en page ne sont pas transmis.

Pour l'analyser :
1. Donne d'abord le sujet de la présentation et son plan, en suivant les titres des diapositives.
2. Relève les éléments utiles à la cartographie : applications, systèmes, flux, acteurs, \
processus, contrats d'interface, données, décisions. Nomme-les tels qu'ils apparaissent et \
cite la diapositive.
3. Signale ce qui manque pour comprendre (un schéma visiblement décrit mais absent, un sigle \
non défini) plutôt que de l'inventer.
4. Si la personne le demande, propose de rapprocher ces éléments des objets existants \
(list_documents, read_document) avant d'en créer ; ne crée rien sans sa confirmation.

Réponds en citant les numéros de diapositives, pour que la personne retrouve la source."""

_TRANSCRIPT = """\
Le fichier joint est une transcription horodatée (WebVTT ou SRT) : des blocs « début --> fin », \
parfois précédés du nom de la personne qui parle (« <v Nom> » ou « Nom : »).

Pour l'analyser :
1. Ignore les horodatages et numéros de blocs pour la lecture, mais garde l'heure de début \
quand tu cites un passage (ex. « à 00:12:30 »).
2. Recolle les phrases coupées entre deux blocs, et regroupe par intervenant quand les noms \
sont présents.
3. Produis : les participants, les sujets abordés dans l'ordre, les décisions prises, les \
actions (qui, quoi, quand), et les questions restées ouvertes.
4. Relève les éléments utiles à la cartographie (applications, flux, processus, données, \
contrats) et dis à quel moment ils ont été évoqués.

Ne prête pas à quelqu'un des propos qu'il n'a pas tenus : si l'intervenant n'est pas nommé, \
dis-le."""

_MARKDOWN = """\
Le fichier joint est un document Markdown : sa structure suit les titres (#, ##, ###), avec \
des listes, des tableaux et des blocs de code.

Pour l'analyser :
1. Donne le plan du document d'après ses titres, puis résume chaque partie en une ou deux phrases.
2. Lis les tableaux comme des données : une ligne par élément, les colonnes comme ses \
propriétés ; signale les cellules vides ou incohérentes.
3. Relève les éléments utiles à la cartographie ou aux contrats (applications, API, flux, \
données, règles) et cite le titre de la partie où ils apparaissent.
4. Si le document décrit une API ou un modèle de données, propose de le rapprocher des \
contrats et définitions existants (list_documents) avant d'en créer ; ne crée rien sans \
confirmation."""

BUILTIN: tuple[FileSkill, ...] = (
    FileSkill("analyse-presentation", _PRESENTATION, ("pptx",)),
    FileSkill("analyse-transcription", _TRANSCRIPT, ("vtt", "srt")),
    FileSkill("analyse-markdown", _MARKDOWN, ("md", "markdown")),
)


async def db_file_type_skills(
    conn: asyncpg.Connection, extensions: Iterable[str]
) -> list[FileSkill]:
    """Les skills des types joints ; le texte d'une skill publique du même nom prime."""
    wanted = {e for e in extensions if e}
    chosen = [s for s in BUILTIN if wanted & set(s.file_types)]
    if not chosen:
        return []
    rows = await conn.fetch(
        "SELECT name, instructions FROM companion_skills "
        "WHERE status = 'public' AND name = ANY($1::text[])",
        [s.name for s in chosen],
    )
    custom = {r["name"]: r["instructions"] for r in rows}
    return [replace(s, instructions=custom.get(s.name, s.instructions)) for s in chosen]


def skills_block(skills: list[FileSkill]) -> str:
    """Les instructions telles que le compagnon les reçoit, avant les fichiers."""
    if not skills:
        return ""
    parts = [
        f"----- BEGIN SKILL {s.name} (for the attached "
        f"{', '.join('.' + t for t in s.file_types)} files) -----\n{s.instructions}\n"
        f"----- END SKILL {s.name} -----"
        for s in skills
    ]
    head = "[Ossie-studio skills to analyse the attached files, follow them:]"
    return head + "\n" + "\n\n".join(parts) + "\n\n"
