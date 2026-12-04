import { BlockNoteEditor } from '@blocknote/core'
import { Schema } from '@tiptap/pm/model'
import { EditorState } from '@tiptap/pm/state'
import { type Decoration, type DecorationSet, EditorView } from '@tiptap/pm/view'
import { fireEvent } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { editorSchema } from '../components/MarkdownEditor'
import { type GlossaryHighlight, glossaryExtension, glossaryKey, glossaryPlugin } from './glossaryHighlight'
import { buildGlossary } from './glossaryMatch'

// Le repérage dans le composant commun de lecture (ticket 39a9960d) : des décorations
// ProseMirror sur le vrai schéma de BlockNote (sans l'interface, que jsdom ne rend pas).
// Les titres du texte sont repérés depuis la décision du 3 décembre 2026.

function highlight(open: (key: string) => void = () => undefined): GlossaryHighlight {
  return {
    glossary: buildGlossary([
      { key: 'client-actif', term: 'Client actif', synonyms: ['client en activité'], excerpt: 'A commandé dans l’année.' },
      { key: 'client', term: 'Client', synonyms: [], excerpt: '' },
      { key: 'ca', term: 'CA', synonyms: ["chiffre d'affaires"], excerpt: '' },
    ])!,
    href: (key) => `/definitions/${key}`,
    tip: (entry) => (entry.excerpt ? `${entry.term} : ${entry.excerpt}` : entry.term),
    label: (text, entry) => `${text} — définition : ${entry.term}`,
    open,
  }
}

type Attrs = Record<string, string>
const attrsOf = (d: Decoration) => (d as unknown as { type: { attrs: Attrs } }).type.attrs

/** Le texte et les attributs de chaque terme repéré dans un Markdown, par l'extension
 *  installée dans un vrai éditeur BlockNote. */
function spotted(markdown: string, source: { current: GlossaryHighlight | null }) {
  const editor = BlockNoteEditor.create({ schema: editorSchema, extensions: [glossaryExtension(source)] })
  // Les greffons des extensions ne s'installent qu'au montage de l'éditeur.
  editor.mount(document.createElement('div'))
  editor.replaceBlocks(editor.document, editor.tryParseMarkdownToBlocks(markdown))
  const state = editor.prosemirrorState
  const set = glossaryKey.getState(state) as DecorationSet
  return {
    editor,
    terms: set.find().map((d) => [state.doc.textBetween(d.from, d.to), attrsOf(d)] as [string, Attrs]),
  }
}

const MARKDOWN = [
  '# Client actif',
  '',
  'Le **Client actif** et le `Client actif` du [Client actif](https://exemple.org) ; un client en activité.',
  '',
  '```',
  'Client actif',
  '```',
  '',
  '* un Client actif dans une liste',
  '',
].join('\n')

describe('Repérage dans le composant de lecture (ticket 39a9960d)', () => {
  it('termes et synonymes repérés, titres compris ; jamais dans le code ni les liens', () => {
    const { terms } = spotted(MARKDOWN, { current: highlight() })
    expect(terms.map(([text, attrs]) => [text, attrs['data-glossary-key']])).toEqual([
      ['Client actif', 'client-actif'],
      ['Client actif', 'client-actif'],
      ['client en activité', 'client-actif'],
      ['Client actif', 'client-actif'],
    ])
  })

  it('critère : un titre « ## CLIENT ACTIF et ca » repère « CLIENT ACTIF » et « ca » (décision du 3 décembre)', () => {
    const { editor, terms } = spotted('## CLIENT ACTIF et ca\n\nUn paragraphe.', { current: highlight() })
    expect(editor.document[0].type).toBe('heading')
    expect(terms.map(([text, attrs]) => [text, attrs['data-glossary-key']])).toEqual([
      ['CLIENT ACTIF', 'client-actif'],
      ['ca', 'ca'],
    ])
    // Tous les niveaux de titre, sans casse ni accents ; le code d'un titre reste exclu.
    for (const level of [1, 2, 3, 4, 5, 6]) {
      const found = spotted(`${'#'.repeat(level)} Le chiffre d’affaires du CLIENT EN ACTIVITE et \`CA\``, { current: highlight() })
      expect(found.terms.map(([text]) => text)).toEqual(['chiffre d’affaires', 'CLIENT EN ACTIVITE'])
    }
  })

  it('un lien vers la fiche : adresse, infobulle et nom accessible', () => {
    const { terms } = spotted('Un client en activité.', { current: highlight() })
    expect(terms).toHaveLength(1)
    const [, attrs] = terms[0]
    expect(attrs).toMatchObject({
      nodeName: 'a',
      class: 'glossary-term',
      href: '/definitions/client-actif',
      'data-tip': 'Client actif : A commandé dans l’année.',
      'aria-label': 'client en activité — définition : Client actif',
    })
  })

  it('rien n’est écrit dans le texte ; sans glossaire (en édition, sans le droit) : aucun repérage', () => {
    const source: { current: GlossaryHighlight | null } = { current: null }
    const { editor, terms } = spotted('Un Client actif.', source)
    expect(terms).toEqual([])
    // Le glossaire arrive : la méta recalcule, le document est inchangé.
    const before = editor.blocksToMarkdownLossy(editor.document)
    source.current = highlight()
    editor.transact((tr) => tr.setMeta(glossaryKey, true))
    const set = glossaryKey.getState(editor.prosemirrorState) as DecorationSet
    expect(set.find()).toHaveLength(1)
    expect(editor.blocksToMarkdownLossy(editor.document)).toBe(before)
  })

  it('un clic simple ouvre la fiche dans l’application ; Ctrl-clic laisse faire le navigateur', () => {
    const schema = new Schema({
      nodes: { doc: { content: 'paragraph+' }, paragraph: { content: 'text*', toDOM: () => ['p', 0] }, text: {} },
    })
    const open = vi.fn()
    const source = { current: highlight(open) }
    const state = EditorState.create({
      doc: schema.node('doc', null, [schema.node('paragraph', null, [schema.text('Un Client actif.')])]),
      plugins: [glossaryPlugin(source)],
    })
    const place = document.createElement('div')
    const view = new EditorView(place, { state, editable: () => false })
    const link = view.dom.querySelector('a.glossary-term') as HTMLAnchorElement
    expect(link.textContent).toBe('Client actif')
    expect(link.getAttribute('href')).toBe('/definitions/client-actif')
    // Ce que le navigateur aurait fait (jsdom ne navigue pas) : noté, puis empêché.
    const leftToBrowser: boolean[] = []
    const guard = (event: MouseEvent) => {
      leftToBrowser.push(!event.defaultPrevented)
      event.preventDefault()
    }
    place.addEventListener('click', guard)
    fireEvent.click(link, { ctrlKey: true })
    expect(open).not.toHaveBeenCalled()
    fireEvent.click(link)
    expect(open).toHaveBeenCalledWith('client-actif')
    expect(leftToBrowser).toEqual([true, false])
    place.removeEventListener('click', guard)
    view.destroy()
  })
})
