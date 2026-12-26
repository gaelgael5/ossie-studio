import { BlockNoteEditor } from '@blocknote/core'
import { act, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import MarkdownEditor, {
  editorMarkdown,
  editorSchema,
  lostOnOpen,
  parseMarkdownBlocks,
  safeCodeLanguages,
  savedMarkdown,
  type MarkdownEditorHandle,
} from './MarkdownEditor'

// Le repérage du glossaire (lecture seule) demande l'espace et le routeur : hors sujet ici.
vi.mock('../definitions/useGlossary', () => ({ useGlossaryHighlight: () => null }))

// Ticket C6 : ouvrir un texte dans l'éditeur visuel et l'enregistrer sans rien changer
// rend le texte reçu, à l'octet près ; après une modification, l'écran dit ce que
// l'ouverture a fait disparaître.

const DESTROYED = [
  'Texte ![alt](/api/x.png) suite\n',
  'Avant\n\n<!-- commentaire -->\n\nAprès\n',
  '* point\n\n  ```sh\n  ls\n  ```\n\n* autre\n',
  '1. un\n\n   paragraphe sous un\n\n2. deux\n',
  '* item\n\n  | A | B |\n  |---|---|\n  | 1 | 2 |\n',
  '| Champ | Note |\n|-------|:----:|\n| prix  | a<br>b |\n',
  'Voir [la doc](https://example.com/a_b?x=1&y=2 "titre") et <https://example.org>.\n',
  '![alt texte](/api/x.png "titre")\n',
  'Avant <b>gras</b> et <br> après\n\n<details><summary>S</summary>caché</details>\n',
  'Un \\*astérisque\\* et 2 * 3 * 4 et a_b_c et <tag> et [x] et # pas titre\n',
  '1986\\. Une année\n',
  'ligne 1\nligne 2\n',
  '> citation\n> suite\n>\n> > imbriquée\n',
  '    code indenté\n',
]

/** Ce que fait l'éditeur : ouverture, puis le texte à enregistrer (`after` : ce que la
 *  personne fait entre les deux). */
function openThenSave(initial: string, after?: (editor: BlockNoteEditor<typeof editorSchema.blockSchema>) => void) {
  const editor = BlockNoteEditor.create({ schema: editorSchema })
  const host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)
  const blocks = safeCodeLanguages(parseMarkdownBlocks(editor, initial))
  if (blocks.length > 0) editor.replaceBlocks(editor.document, blocks)
  const rewritten = editorMarkdown(editor)
  after?.(editor)
  const saved = savedMarkdown(editorMarkdown(editor), rewritten, initial)
  editor.unmount()
  host.remove()
  return { saved, rewritten }
}

describe('MarkdownEditor : texte enregistré sans modification', () => {
  it.each(DESTROYED.map((md, i) => [i + 1, md]))('forme %i rendue telle quelle', (_n, md) => {
    expect(openThenSave(md as string).saved).toBe(md)
  })

  it.each([
    ['vide', ''],
    ['sans saut de ligne final', 'Un paragraphe sans fin de ligne'],
    ['fins de ligne CRLF', 'Titre\r\n\r\n* un\r\n* deux\r\n'],
    ['500 Ko', `${'Une ligne de texte ordinaire, assez longue pour peser. '.repeat(30)}\n\n`.repeat(300)],
  ])('cas limite %s rendu tel quel', (_name, md) => {
    expect(openThenSave(md).saved).toBe(md)
  })

  it('une vraie modification est rendue, et l’annuler rend de nouveau le texte reçu', () => {
    const initial = 'Avant\n\n<!-- commentaire -->\n\nAprès\n'
    const changed = openThenSave(initial, (editor) => {
      editor.insertBlocks([{ type: 'paragraph', content: 'ajouté' }], editor.document[editor.document.length - 1], 'after')
    })
    expect(changed.saved).toContain('ajouté')
    expect(changed.saved).not.toBe(initial)
    const undone = openThenSave(initial, (editor) => {
      editor.insertBlocks([{ type: 'paragraph', content: 'ajouté' }], editor.document[editor.document.length - 1], 'after')
      editor.removeBlocks([editor.document[editor.document.length - 1]])
    })
    expect(undone.saved).toBe(initial)
  })
})

describe('lostOnOpen : éléments disparus à l’ouverture', () => {
  it.each([
    [DESTROYED[0], ['image']],
    [DESTROYED[1], ['comment']],
    [DESTROYED[6], ['title']],
    [DESTROYED[7], ['title']],
    [DESTROYED[8], ['html']],
    [DESTROYED[9], ['html']],
  ])('%j', (md, kinds) => {
    expect(lostOnOpen(md, openThenSave(md).rewritten)).toEqual(kinds)
  })

  it('rien de signalé quand rien ne disparaît', () => {
    for (const md of ['## Titre\n\nTexte **gras** et [lien](https://example.com).\n', '![plan](/api/a.png)\n', 'Voir <https://example.org>.\n']) {
      expect(lostOnOpen(md, openThenSave(md).rewritten)).toEqual([])
    }
  })
})

describe('MarkdownEditor (composant)', () => {
  // Mantine lit le thème du système au rendu ; jsdom n'a pas `matchMedia`.
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  })) as typeof window.matchMedia

  it('sans modification, getMarkdown rend le texte reçu, sans avertissement ni onChange', async () => {
    const initial = 'Avant\n\n<!-- commentaire -->\n\nAprès <b>gras</b>\n'
    let handle: MarkdownEditorHandle | null = null
    const changes: string[] = []
    await act(async () => {
      render(
        <I18nextProvider i18n={i18n}>
          <MarkdownEditor initial={initial} label="texte" onReady={(h) => (handle = h)} onChange={(md) => changes.push(md)} />
        </I18nextProvider>,
      )
    })
    await waitFor(() => expect(handle).not.toBeNull())
    expect(handle!.getMarkdown()).toBe(initial)
    expect(changes).toEqual([])
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('après une modification, onChange la reçoit et l’avertissement nomme ce qui disparaît', async () => {
    const initial = 'Avant\n\n<!-- commentaire -->\n\nAprès\n'
    let handle: MarkdownEditorHandle | null = null
    const changes: string[] = []
    let container: HTMLElement | null = null
    await act(async () => {
      container = render(
        <I18nextProvider i18n={i18n}>
          <MarkdownEditor initial={initial} label="texte" onReady={(h) => (handle = h)} onChange={(md) => changes.push(md)} />
        </I18nextProvider>,
      ).container
    })
    await waitFor(() => expect(handle).not.toBeNull())
    // L'éditeur TipTap sous BlockNote est accroché à son élément : une frappe simulée.
    const dom = container!.querySelector('.ProseMirror') as HTMLElement & {
      editor: { commands: { focus: (at: string) => void; insertContent: (text: string) => void } }
    }
    await act(async () => {
      dom.editor.commands.focus('end')
      dom.editor.commands.insertContent(' ajouté')
    })
    await waitFor(() => expect(changes.length).toBe(1))
    expect(changes[0]).toContain('ajouté')
    expect(handle!.getMarkdown()).toBe(changes[0])
    const warning = await screen.findByRole('status')
    expect(warning.textContent).toContain(i18n.t('markdownEditor.lost.comment'))
  })

  it('l’avertissement existe en français et en anglais', () => {
    for (const lng of ['fr', 'en']) {
      const text = i18n.t('markdownEditor.lostOnOpen', { lng, kinds: i18n.t('markdownEditor.lost.comment', { lng }) })
      expect(text).not.toContain('markdownEditor')
      expect(text.length).toBeGreaterThan(20)
    }
  })
})
