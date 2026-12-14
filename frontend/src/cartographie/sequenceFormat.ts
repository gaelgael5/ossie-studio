// Le format d'un diagramme de séquence collé dans la fenêtre d'import (ticket 03a34bd2 ;
// Gael, 14/12/2026 : « importer un diagramme de séquence depuis un copier-coller du
// clipboard. Autodétection du contenu pour l'import »). Un texte collé n'a ni nom ni
// extension : seul son contenu dit s'il s'agit de Mermaid ou de PlantUML. Fonctions
// pures, sans appel au composant urban-sequence : c'est lui qui, ensuite, convertit le
// PlantUML et vérifie le Mermaid, comme pour un fichier.

export type SequenceFormat = 'mermaid' | 'plantuml'

/** `empty` : rien à importer, la fenêtre ne dit rien. `refused` : pas un diagramme de
 *  séquence reconnu ; `text` reste disponible si la personne force le format. */
export type PastedSequence =
  | { kind: 'empty' }
  | { kind: 'refused'; text: string }
  | { kind: 'sequence'; format: SequenceFormat; text: string; fenced: boolean }

// Un bloc Markdown entier : la langue annoncée sert de format ; l'enveloppe est retirée
// parce que ni le serveur ni le convertisseur ne la lisent.
const FENCE = /^(`{3,}|~{3,})[ \t]*\{?[ \t]*([\w-]*)[^\n]*\n([\s\S]*?)\n?[ \t]*\1[`~]*[ \t]*$/
const FENCE_FORMATS: Record<string, SequenceFormat> = { mermaid: 'mermaid', plantuml: 'plantuml', puml: 'plantuml' }

// Les autres genres Mermaid : un flowchart ou un classDiagram contient lui aussi des
// flèches `-->`, il doit être refusé avant que les flèches ne le fassent passer pour du
// PlantUML sans bornes.
const MERMAID_OTHER =
  /^(graph|flowchart|classDiagram(-v2)?|stateDiagram(-v2)?|erDiagram|journey|gantt|pie|quadrantChart|requirementDiagram|gitGraph|C4\w+|mindmap|timeline|zenuml|sankey(-beta)?|xychart(-beta)?|block(-beta)?|packet(-beta)?|kanban|architecture(-beta)?|radar(-beta)?|treemap(-beta)?)\b/

// `@startuml` ouvre un diagramme UML que le convertisseur refuse clairement s'il n'est
// pas une séquence (il dit la ligne) ; les autres `@start…` (mindmap, gantt, json…) ne
// sont jamais des séquences.
const PLANTUML_START = /(^|\n)[ \t]*@startuml\b/i
const PLANTUML_OTHER_START = /(^|\n)[ \t]*@start(?!uml\b)\w+/i

// PlantUML sans `@startuml` : une déclaration de participant ou un message, chacun sur
// sa ligne. Les identifiants sont un mot ou un texte entre guillemets, pour qu'une
// phrase qui contient « -> » ne passe pas pour un message.
const PLANTUML_PARTICIPANT = /^(participant|actor|boundary|control|entity|database|collections|queue)\s+\S/
const ID = String.raw`(?:"[^"\n]+"|[\p{L}\p{N}_.]+)`
const RIGHT_ARROW = String.raw`[ox]?-{1,2}(?:\[[^\]\n]*\]-?)?(?:>{1,2}|\\{1,2}|\/{1,2}|x)[ox]?`
const LEFT_ARROW = String.raw`[ox]?(?:<{1,2}|\\{1,2}|\/{1,2})-{1,2}(?:\[[^\]\n]*\]-?)?>?[ox]?`
const PLANTUML_MESSAGE = new RegExp(String.raw`^${ID}\s*(?:${RIGHT_ARROW}|${LEFT_ARROW})\s*${ID}\s*(?::.*)?$`, 'u')

function lines(text: string): string[] {
  return text.split(/\r?\n/).map((l) => l.trim())
}

/** Le Mermaid sans son front matter (`---` … `---`), et le `title` qu'il donnait. Le
 *  parseur du composant refuse un front matter (« la ligne 1 n'est pas sequenceDiagram »,
 *  constaté le 14/12/2026) : il est retiré avant la vérification, au prix de sa
 *  configuration éventuelle, que l'éditeur ne lirait de toute façon pas. */
export function mermaidFrontMatter(text: string): { mermaid: string; title: string | null } {
  const all = text.split(/\r?\n/)
  const start = all.findIndex((l) => l.trim() !== '')
  if (start < 0 || all[start]?.trim() !== '---') return { mermaid: text, title: null }
  const end = all.findIndex((l, i) => i > start && l.trim() === '---')
  if (end < 0) return { mermaid: text, title: null }
  const titled = all.slice(start + 1, end).map((l) => /^title\s*:\s*(.+)$/.exec(l.trim())?.[1])
  const title = titled.find((v) => v !== undefined)
  return { mermaid: all.slice(end + 1).join('\n'), title: title ? unquote(title) : null }
}

/** Le `title …` d'un sequenceDiagram Mermaid (celui d'un PlantUML converti y est repris
 *  par le convertisseur) : le nom proposé pour la séquence. */
export function mermaidTitle(mermaid: string): string | null {
  for (const line of lines(mermaid)) {
    const found = /^title(?:\s*:\s*|\s+)(.+)$/.exec(line)
    if (found?.[1]) return unquote(found[1])
  }
  return null
}

function unquote(value: string): string {
  return value.trim().replace(/^(["'])(.*)\1$/, '$2').trim()
}

/** La première ligne qui compte d'un Mermaid : ni vide, ni commentaire `%%` (une
 *  directive `%%{init}%%` aussi), après le front matter. */
function mermaidHeader(text: string): string {
  return lines(mermaidFrontMatter(text).mermaid).find((l) => l !== '' && !l.startsWith('%%')) ?? ''
}

function isMermaidSequence(text: string): boolean {
  return /^sequenceDiagram\b/.test(mermaidHeader(text))
}

function looksLikePlantUmlSequence(text: string): boolean {
  return lines(text).some((l) => PLANTUML_PARTICIPANT.test(l) || PLANTUML_MESSAGE.test(l))
}

function detectBody(text: string): SequenceFormat | null {
  if (isMermaidSequence(text)) return 'mermaid'
  if (MERMAID_OTHER.test(mermaidHeader(text))) return null
  if (PLANTUML_OTHER_START.test(text)) return null
  if (PLANTUML_START.test(text)) return 'plantuml'
  return looksLikePlantUmlSequence(text) ? 'plantuml' : null
}

/** Le format d'un texte collé, dans cet ordre : bloc Markdown (sa langue décide, mais un
 *  bloc `mermaid` qui n'est pas un sequenceDiagram reste refusé), sequenceDiagram Mermaid
 *  (front matter et `%%` admis), autre genre Mermaid refusé, `@startuml`, puis PlantUML
 *  sans bornes reconnu à ses participants ou à ses messages. */
export function detectSequenceFormat(pasted: string): PastedSequence {
  const trimmed = pasted.trim()
  const fence = FENCE.exec(trimmed)
  const text = fence ? (fence[3] ?? '') : trimmed
  if (!text.trim()) return { kind: 'empty' }
  const fenced = fence !== null
  const announced = fence ? FENCE_FORMATS[(fence[2] ?? '').toLowerCase()] : undefined
  let format: SequenceFormat | null
  if (announced === 'mermaid') format = isMermaidSequence(text) ? 'mermaid' : null
  else if (announced === 'plantuml') format = PLANTUML_OTHER_START.test(text) ? null : 'plantuml'
  else format = detectBody(text)
  return format ? { kind: 'sequence', format, text, fenced } : { kind: 'refused', text }
}
