// Préparation du texte d'un diagramme PlantUML avant le moteur (ticket docflow 035c5fe0),
// reprise du prototype de l'étude 9b17aa42 (`lecteur-plantuml.js`, fonction `preparer`).
//
// Règle : aucune requête vers l'extérieur. Un `!include` d'URL connu devient la
// bibliothèque embarquée (C4, ArchiMate) ; les autres sont neutralisés, avec un
// avertissement chacun. Un `!include <bibliothèque>` non embarquée empêche le rendu : le
// diagramme ne peut pas être dessiné tel quel, la page le dit et montre le texte source.
// Chaque ligne garde sa place : les numéros de ligne des messages du moteur restent ceux
// du texte affiché.

import type { PlantUmlError, PlantUmlWarning } from './types'

/** Bibliothèques standard embarquées (`src/plantuml/stdlib/`), par nom de dossier en
 * minuscules → libellé et version, affichés dans les avertissements. Décision de Gael,
 * 14/12/2026 : seulement celles dont la licence (MIT) est vérifiée. */
export const EMBEDDED_LIBRARIES: Readonly<Record<string, string>> = {
  c4: 'C4-PlantUML 2.13.0',
  archimate: 'Archimate-PlantUML 3.2.2',
}

// Include d'URL qu'on sait remplacer par la bibliothèque embarquée : le dépôt officiel de
// la bibliothèque, et celui d'avant son transfert dans plantuml-stdlib.
const KNOWN_URLS: { pattern: RegExp; to: (m: RegExpMatchArray) => string; library: string }[] = [
  {
    pattern: /^https?:\/\/raw\.githubusercontent\.com\/(?:plantuml-stdlib|RicardoNiepel)\/C4-PlantUML\/[^/]+\/(C4(?:_\w+)?)\.puml$/i,
    to: (m) => `<C4/${m[1]}>`,
    library: 'c4',
  },
  {
    pattern: /^https?:\/\/raw\.githubusercontent\.com\/(?:plantuml-stdlib|ebbypeter)\/Archimate-PlantUML\/[^/]+\/Archimate\.puml$/i,
    to: () => '<archimate/Archimate>',
    library: 'archimate',
  },
]

const INCLUDE = /^(\s*)!(include(?:_many|_once|url|sub)?|import)\s+(.+?)\s*$/i
const REMOTE_THEME = /^\s*!theme\s+\S+\s+from\s+https?:\/\//i
// `!define NOM https://…` ou `!$nom = "https://…"` : un include qui commence par NOM vise une URL.
const DEFINE_URL = /^\s*!(?:define\s+(\w+)\s+|\$?(\w+)\s*\??=\s*"?)(https?:\/\/[^"\s]+)/i
const LIBRARY = /^<([^/>]+)(?:\/[^>]*)?>$/

export interface Prepared {
  text: string
  warnings: PlantUmlWarning[]
  /** Le diagramme ne peut pas être dessiné : une bibliothèque non embarquée. */
  blocked: PlantUmlError | null
}

export function prepare(source: string): Prepared {
  const warnings: PlantUmlWarning[] = []
  let blocked: PlantUmlError | null = null
  const urlPrefixes = new Map<string, string>()
  const lines = source.split(/\r\n|\r|\n/).map((line, index) => {
    const number = index + 1
    const defined = DEFINE_URL.exec(line)
    if (defined) urlPrefixes.set(defined[1] ?? defined[2], defined[3])
    if (REMOTE_THEME.test(line)) {
      warnings.push({ code: 'remote_theme_dropped', line: number, params: {} })
      return `' [ossie] ${line.trim()}`
    }
    const found = INCLUDE.exec(line)
    if (!found) return line
    const indent = found[1]
    let target = found[3]
    const head = /^\$?(\w+)(.*)$/.exec(target)
    if (head && urlPrefixes.has(head[1])) target = `${urlPrefixes.get(head[1])}${head[2]}`
    if (/^https?:/i.test(target)) {
      for (const known of KNOWN_URLS) {
        const m = target.match(known.pattern)
        if (m) {
          const local = known.to(m)
          warnings.push({
            code: 'url_include_replaced',
            line: number,
            params: { include: local, library: EMBEDDED_LIBRARIES[known.library] },
          })
          return `${indent}!include ${local}`
        }
      }
      warnings.push({ code: 'url_include_dropped', line: number, params: { url: target } })
      return `' [ossie] ${line.trim()}`
    }
    const library = LIBRARY.exec(target.trim())
    if (library && !(library[1].toLowerCase() in EMBEDDED_LIBRARIES) && blocked === null) {
      blocked = { code: 'library_not_embedded', line: number, params: { library: library[1] } }
    }
    return line
  })
  return { text: lines.join('\n'), warnings, blocked }
}
