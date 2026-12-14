import { BlockNoteEditor } from '@blocknote/core'
import { describe, expect, it } from 'vitest'
import { editorSchema, knownLanguage, safeCodeLanguages } from './MarkdownEditor'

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
