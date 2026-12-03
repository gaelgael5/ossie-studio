import { createExtension } from '@blocknote/core'
import type { Node as ProseMirrorNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { type Glossary, type GlossaryEntry, findTerms } from './glossaryMatch'

// Les termes du glossaire repérés dans un texte affiché en lecture (epic b4ec4298, ticket
// 39a9960d). Le composant commun de lecture (`MarkdownView`, BlockNote en lecture seule)
// reçoit une extension : des décorations ProseMirror, calculées à l'affichage. Rien n'est
// écrit dans le texte ; le document de l'éditeur ne change pas.
//
// Chaque occurrence devient un lien discret vers la fiche de la définition : atteignable au
// clavier, son nom accessible dit le terme et le début de la définition (lu par un lecteur
// d'écran), l'infobulle les montre au survol et au focus ; un clic ouvre la fiche (dans
// l'application, sans recharger la page). Les titres du texte (niveaux 1 à 6) sont repérés
// comme le reste, sans casse ni accents (décision du 3 décembre 2026). Exclus : les blocs
// de code et le code en ligne, les liens existants.

/** Les blocs et les marques où l'on ne repère rien (noms du schéma de BlockNote). */
const SKIPPED_BLOCKS = new Set(['codeBlock'])
const SKIPPED_MARKS = new Set(['code', 'link'])

export const GLOSSARY_CLASS = 'glossary-term'

/** Ce que l'éditeur sait du glossaire : l'arbre des termes, les textes à afficher, et
 *  l'ouverture de la fiche. */
export interface GlossaryHighlight {
  glossary: Glossary
  href: (key: string) => string
  /** Le nom accessible du lien : le texte repéré, le terme et le début de la définition. */
  label: (text: string, entry: GlossaryEntry) => string
  /** L'infobulle : le terme et le début de la définition. */
  tip: (entry: GlossaryEntry) => string
  open: (key: string) => void
}

/** La source lue par l'extension : changée par l'éditeur quand le glossaire arrive. */
export interface GlossarySource {
  current: GlossaryHighlight | null
}

export const glossaryKey = new PluginKey<DecorationSet>('ossieGlossary')

/** Les décorations d'un document : un lien par terme repéré. */
export function glossaryDecorations(doc: ProseMirrorNode, highlight: GlossaryHighlight | null): DecorationSet {
  if (!highlight) return DecorationSet.empty
  const decorations: Decoration[] = []
  doc.descendants((node, pos) => {
    if (SKIPPED_BLOCKS.has(node.type.name)) return false
    if (!node.isTextblock) return true
    // Les morceaux de texte qui se suivent hors code et hors lien : un terme ne déborde
    // jamais sur eux.
    let text = ''
    let start = -1
    const flush = () => {
      if (text) {
        for (const match of findTerms(text, highlight.glossary)) {
          const seen = text.slice(match.from, match.to)
          decorations.push(
            Decoration.inline(start + match.from, start + match.to, {
              nodeName: 'a',
              class: GLOSSARY_CLASS,
              href: highlight.href(match.entry.key),
              'data-glossary-key': match.entry.key,
              'data-tip': highlight.tip(match.entry),
              'aria-label': highlight.label(seen, match.entry),
            }),
          )
        }
      }
      text = ''
      start = -1
    }
    node.forEach((child, offset) => {
      if (child.isText && !child.marks.some((mark) => SKIPPED_MARKS.has(mark.type.name))) {
        if (start < 0) start = pos + 1 + offset
        text += child.text ?? ''
      } else {
        flush()
      }
    })
    flush()
    return false
  })
  return DecorationSet.create(doc, decorations)
}

/** Le greffon ProseMirror : décorations recalculées quand le document change ou quand
 *  le glossaire arrive (méta `glossaryKey`) ; clic simple sur un terme → sa fiche. */
export function glossaryPlugin(source: GlossarySource): Plugin<DecorationSet> {
  return new Plugin<DecorationSet>({
    key: glossaryKey,
    state: {
      init: (_config, state) => glossaryDecorations(state.doc, source.current),
      apply: (tr, previous, _old, state) =>
        tr.docChanged || tr.getMeta(glossaryKey) ? glossaryDecorations(state.doc, source.current) : previous,
    },
    props: {
      decorations: (state) => glossaryKey.getState(state),
      handleDOMEvents: {
        click: (_view, event) => {
          const target = event.target instanceof Element ? event.target.closest(`a.${GLOSSARY_CLASS}`) : null
          const key = target?.getAttribute('data-glossary-key')
          // Ctrl/Cmd/Maj-clic, clic du milieu : le navigateur fait comme pour un lien.
          if (!key || !source.current || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
            return false
          }
          event.preventDefault()
          source.current.open(key)
          return true
        },
      },
    },
  })
}

/** L'extension BlockNote qui porte le greffon. */
export function glossaryExtension(source: GlossarySource) {
  return createExtension({ key: 'ossieGlossary', prosemirrorPlugins: [glossaryPlugin(source)] })
}
