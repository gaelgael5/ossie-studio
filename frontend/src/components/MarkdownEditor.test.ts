import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it, vi } from 'vitest'
import { blocksToMarkdownSafely, editorSchema, knownLanguage, parseMarkdownBlocks, safeCodeLanguages } from './MarkdownEditor'

// Critère 6 du ticket aeb2e429 : une description s'ouvre telle qu'elle a été
// enregistrée — aller-retour Markdown → blocs → Markdown sans perte, diagramme
// Mermaid compris (vrai BlockNote, sans l'interface).
function roundTrip(markdown: string): string {
  const editor = BlockNoteEditor.create({ schema: editorSchema })
  const blocks = editor.tryParseMarkdownToBlocks(markdown)
  return editor.blocksToMarkdownLossy(blocks)
}

describe('MarkdownEditor (BlockNote)', () => {
  it('garde un diagramme Mermaid comme bloc de code de langage mermaid', () => {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const blocks = editor.tryParseMarkdownToBlocks('```mermaid\ngraph TD; A-->B\n```\n')
    expect(blocks[0].type).toBe('codeBlock')
    expect((blocks[0].props as { language: string }).language).toBe('mermaid')
  })

  it('aller-retour stable : texte, titre, liste, gras et diagramme', () => {
    const md =
      '## Règle\n\nArticles commandés : **au moins une** ligne.\n\n* première\n* seconde\n\n```mermaid\ngraph TD; A-->B\n```\n'
    const once = roundTrip(md)
    expect(once).toContain('```mermaid\ngraph TD; A-->B\n```')
    expect(once).toContain('**au moins une**')
    expect(once).toContain('## Règle')
    // Une fois normalisé par l'éditeur, le texte ne bouge plus.
    expect(roundTrip(once)).toBe(once)
  })

  // Gael, 14/12/2026 : un SKILL.md avec un bloc ```markdown faisait tomber la page de
  // l'explorateur raw (« Language markdown is not supported »).
  it('un bloc de code de langage inconnu se lit en texte, un alias prend son langage', () => {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const md = '```markdown\n# Titre\n```\n\n```cobol\nDISPLAY X.\n```\n\n* point\n\n  ```sh\n  ls\n  ```\n'
    const blocks = safeCodeLanguages(editor.tryParseMarkdownToBlocks(md))
    const languages = (list: typeof blocks): string[] =>
      list.flatMap((b) => [
        ...(b.type === 'codeBlock' ? [(b.props as { language: string }).language] : []),
        ...languages(b.children ?? []),
      ])
    expect(languages(blocks)).toEqual(['markdown', 'text', 'bash'])
    // Les blocs ainsi corrigés se rendent sans lever d'erreur.
    expect(() => editor.replaceBlocks(editor.document, blocks)).not.toThrow()
  })

  it('knownLanguage : nom, alias, casse, vide et inconnu', () => {
    expect(knownLanguage('Markdown')).toBe('markdown')
    expect(knownLanguage('yml')).toBe('yaml')
    expect(knownLanguage(' C# ')).toBe('csharp')
    expect(knownLanguage('')).toBe('text')
    expect(knownLanguage(undefined)).toBe('text')
    expect(knownLanguage('brainfuck')).toBe('text')
  })
})

// Ticket 06cf8e16 : une image ou une vidéo distante d'une description n'est pas chargée ;
// le bloc montre un lien vers son adresse, et le Markdown enregistré ne change pas.
describe('MarkdownEditor : médias distants', () => {
  function mounted(markdown: string) {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    editor.replaceBlocks(editor.document, parseMarkdownBlocks(editor, markdown))
    return { editor, host }
  }

  it('une image distante devient un lien, une image d’Ossie reste affichée', () => {
    const { editor, host } = mounted('![plan](https://example.org/pixel.png?doc=1)\n\n![ici](/api/assets/a.png)\n')
    const sources = [...host.querySelectorAll('img, video, audio')].map((m) => m.getAttribute('src'))
    expect(sources).toEqual(['/api/assets/a.png'])
    const link = host.querySelector('a.remote-media')
    expect(link?.getAttribute('href')).toBe('https://example.org/pixel.png?doc=1')
    expect(editor.blocksToMarkdownLossy(editor.document)).toContain('![plan](https://example.org/pixel.png?doc=1)')
    editor.unmount()
  })

  it('la lecture du Markdown ne met aucune adresse distante dans la page', () => {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const setter = vi.spyOn(Element.prototype, 'innerHTML', 'set')
    const blocks = parseMarkdownBlocks(editor, 'Texte\n\n![plan](https://example.org/pixel.png?doc=1)\n\n![ici](/api/a.png)\n')
    const written = setter.mock.calls.map(([html]) => String(html))
    setter.mockRestore()
    expect(written.length).toBeGreaterThan(0)
    expect(written.join('\n')).not.toContain('example.org')
    expect(blocks.map((b) => (b.props as { url?: string }).url).filter(Boolean)).toEqual(['https://example.org/pixel.png?doc=1', '/api/a.png'])
    expect(editor.blocksToMarkdownLossy(blocks)).toBe(editor.blocksToMarkdownLossy(editor.tryParseMarkdownToBlocks('Texte\n\n![plan](https://example.org/pixel.png?doc=1)\n\n![ici](/api/a.png)\n')))
  })

  it('une vidéo distante devient un lien', () => {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    editor.replaceBlocks(editor.document, [{ type: 'video', props: { url: 'http://192.0.2.5/v.mp4' } }])
    expect(host.querySelector('video')).toBeNull()
    expect(host.querySelector('a.remote-media')?.getAttribute('href')).toBe('http://192.0.2.5/v.mp4')
    editor.unmount()
  })

  it('l’écriture du Markdown ne crée aucun média distant, et écrit le même texte', () => {
    const editor = BlockNoteEditor.create({ schema: editorSchema })
    const urls = ['https://example.org/a b.png', 'https://example.org/a(1).png', 'https://example.org/a.png?x=1&y=[2]', 'https://example.org/a"b<c>.png', 'http://192.0.2.4/v.mp4']
    const blocks = urls.flatMap((url) => [
      { type: 'image', props: { url, name: 'n' } },
      { type: 'video', props: { url, caption: 'légende' } },
      { type: 'audio', props: { url } },
    ]) as never[]
    blocks.push({ type: 'image', props: { url: '/api/a.png', name: 'ici' } } as never)
    const expected = editor.blocksToMarkdownLossy(blocks)
    const set: string[] = []
    const spies = [HTMLImageElement, HTMLMediaElement].map((kind) => {
      const descriptor = Object.getOwnPropertyDescriptor(kind.prototype, 'src')!
      return vi.spyOn(kind.prototype, 'src', 'set').mockImplementation(function (this: HTMLElement, value: string) {
        set.push(value)
        descriptor.set!.call(this, value)
      })
    })
    const written = blocksToMarkdownSafely(editor, blocks)
    spies.forEach((spy) => spy.mockRestore())
    expect(written).toBe(expected)
    expect(set.filter((url) => url.includes('example.org') || url.includes('192.0.2.4'))).toEqual([])
  })
})
