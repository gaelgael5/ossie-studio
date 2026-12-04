"""L'aperçu d'un modèle de message (modèles de messages : aperçu) : le mail tel que le
destinataire le verra, rempli avec des valeurs d'exemple. C'est le seul endroit où Ossie
rend un modèle : un mail réellement envoyé est rendu par Listmonk.

Listmonk rend ses modèles avec le moteur de modèles de Go. On ne le refait pas : on lit
le petit sous-ensemble qu'emploient les modèles d'Ossie —

- `{{ .Tx.Data.nom }}` : la valeur ;
- `{{ if .Tx.Data.oidc }} … {{ else }} … {{ end }}` : l'une ou l'autre partie ;

et toute autre construction est refusée (`PreviewError`) plutôt que rendue de travers.
Un test rend chaque modèle : un modèle qui emploierait autre chose, ou une variable sans
valeur d'exemple, ne passe pas la suite de tests.

Comme Listmonk, on échappe les valeurs dans le corps (HTML) et pas dans le sujet (texte).
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass

from ossie_studio.mail.service import Template

# Les valeurs d'exemple, visiblement fictives : une par variable des modèles. Le domaine
# « .example » est réservé aux exemples, il ne mène nulle part.
SAMPLE_DATA: Mapping[str, object] = {
    "nom": "Camille Exemple",
    "lien": "https://ossie.example/lien-d-exemple",
    "lien_connexion": "https://ossie.example/login",
    "minutes": 60,
    "oidc": False,
}

_ACTION = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_VARIABLE = re.compile(r"\.Tx\.Data\.(\w+)")


class PreviewError(ValueError):
    """Le modèle emploie une construction que l'aperçu ne sait pas rendre."""


@dataclass(frozen=True)
class Preview:
    subject: str
    html: str


def _value(expression: str, data: Mapping[str, object]) -> object:
    found = _VARIABLE.fullmatch(expression.strip())
    if found is None:
        raise PreviewError(f"construction non prise en charge : {{{{ {expression.strip()} }}}}")
    if found.group(1) not in data:
        raise PreviewError(f"variable sans valeur d'exemple : {found.group(1)}")
    return data[found.group(1)]


def _text(value: object) -> str:
    # Go écrit un booléen en minuscules.
    return str(value).lower() if isinstance(value, bool) else str(value)


def render(source: str, data: Mapping[str, object], *, escape: bool) -> str:
    """Le texte d'un modèle, ses variables remplacées par `data`. `escape` : les valeurs
    sont échappées pour le HTML (jamais interprétées comme du balisage)."""
    out: list[str] = []
    # Les « if » ouverts : pour chacun, sa condition et si l'on a passé son « else ».
    opened: list[tuple[bool, bool]] = []
    position = 0
    for found in _ACTION.finditer(source):
        shown = all(condition != in_else for condition, in_else in opened)
        if shown:
            out.append(source[position : found.start()])
        position = found.end()
        action = found.group(1).strip()
        if action == "end":
            if not opened:
                raise PreviewError("« end » sans « if »")
            opened.pop()
        elif action == "else":
            if not opened or opened[-1][1]:
                raise PreviewError("« else » sans « if »")
            opened[-1] = (opened[-1][0], True)
        elif action.startswith("if "):
            opened.append((bool(_value(action[3:], data)), False))
        elif shown:
            value = _text(_value(action, data))
            out.append(html.escape(value, quote=True) if escape else value)
        else:
            _value(action, data)  # non affichée, mais lue : une faute y est dite aussi
    if opened:
        raise PreviewError("« if » sans « end »")
    out.append(source[position:])
    return "".join(out)


def preview(template: Template, data: Mapping[str, object] = SAMPLE_DATA) -> Preview:
    return Preview(
        subject=render(template.subject, data, escape=False),
        html=render(template.body, data, escape=True),
    )
