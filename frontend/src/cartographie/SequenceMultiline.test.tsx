import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { SequenceInspector, patchOf } from './SequenceInspector'
import { foundReferences } from './SequenceLinks'
import { brToLines, linesToBr, sameLines, sameText } from './sequenceText'
import type { SequenceItem, SequenceMessage, SequenceNote, SequencePatch } from './urbanSequence'

// BlockNote ne tourne pas dans jsdom.
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

// Bug b1ac1839 : le texte d'une note et le libellé d'un message se saisissent sur plusieurs
// lignes ; chaque `<br/>` du Mermaid est un saut de ligne dans l'inspecteur et inversement.

describe('conversion des sauts de ligne', () => {
  it('toutes les formes de la balise, quelle que soit la casse, sont des sauts de ligne (piège 1)', () => {
    expect(brToLines('a<br/>b<br>c<BR />d<Br\t/>e')).toBe('a\nb\nc\nd\ne')
  })

  it('à l’écriture, une seule forme : <br/>', () => {
    expect(linesToBr('a\nb\nc')).toBe('a<br/>b<br/>c')
  })

  it('aucun saut de ligne brut ne subsiste, retours chariot compris (piège 3)', () => {
    const out = linesToBr('Bonjour\r\nle monde\rici\nla fin')
    expect(out).toBe('Bonjour<br/>le monde<br/>ici<br/>la fin')
    expect(out).not.toMatch(/[\r\n]/)
  })

  it('les lignes vides et les espaces de bout de ligne sont gardés (piège 4)', () => {
    expect(linesToBr('a \n\n  b')).toBe('a <br/><br/>  b')
    expect(brToLines('a <br/><br/>  b')).toBe('a \n\n  b')
  })

  it('les autres balises et les chevrons restent tels quels (piège 6)', () => {
    expect(brToLines('<b>x</b> a < b <brother>')).toBe('<b>x</b> a < b <brother>')
    expect(linesToBr('<i>x</i>\n1 < 2')).toBe('<i>x</i><br/>1 < 2')
  })

  it('même texte malgré la forme de la balise ; rognure ignorée pour reconnaître la saisie', () => {
    expect(sameText('a<br>b', 'a<br/>b')).toBe(true)
    expect(sameText('a<br/>b', 'a\r\nb')).toBe(true)
    expect(sameText('a<br/>b', 'a<br/>c')).toBe(false)
    expect(sameLines('a \nb', 'a<br/>b')).toBe(true)
    expect(sameLines('a\nb', 'a<br/>c')).toBe(false)
  })
})

const note = (text: string): SequenceNote => ({
  kind: 'note', id: 'n1', position: 'over', participants: ['A'], text, extend: {},
})
const message = (label: string): SequenceMessage => ({
  kind: 'message', id: 'm1', from: 'A', to: 'B', arrow: 'solid-arrow', label, number: null, extend: {},
})
const noRef = () => null

describe('modification renvoyée au composant', () => {
  it('ajouter une ligne à a<br/>b<br>c donne a<br/>b<br/>c<br/>d (critère 1)', () => {
    const item = note('a<br/>b<br>c')
    const before = { text: brToLines(item.text) }
    expect(before.text).toBe('a\nb\nc')
    expect(patchOf(item, before, { text: 'a\nb\nc\nd' }, noRef)).toEqual({ text: 'a<br/>b<br/>c<br/>d' })
  })

  it('même chose pour le libellé d’un message (critère 4)', () => {
    const item = message('Commande<br>reçue')
    const patch = patchOf(item, { label: 'Commande\nreçue' }, { label: 'Commande\nreçue\nde la librairie' }, noRef)
    expect(patch).toEqual({ label: 'Commande<br/>reçue<br/>de la librairie' })
  })

  it('texte inchangé : aucune modification, <br> n’est pas réécrit en <br/> (critère 2, piège 2)', () => {
    expect(patchOf(note('a<br>b'), { text: 'a\nb' }, { text: 'a\nb' }, noRef)).toBeNull()
    // Même si l'un des côtés porte encore la balise.
    expect(patchOf(note('a<br>b'), { text: 'a<br>b' }, { text: 'a\nb' }, noRef)).toBeNull()
  })

  it('un texte collé avec \\r\\n ne donne aucun saut de ligne brut (critère 3)', () => {
    const patch = patchOf(note('x'), { text: 'x' }, { text: 'Acme\r\nGlobex\r\nInitech' }, noRef) as SequencePatch
    expect(patch.text).toBe('Acme<br/>Globex<br/>Initech')
    expect(patch.text).not.toMatch(/[\r\n]/)
  })

  it('plusieurs sauts de suite donnent plusieurs <br/> (piège 4)', () => {
    expect(patchOf(note('a'), { text: 'a' }, { text: 'a\n\n\nb' }, noRef)).toEqual({ text: 'a<br/><br/><br/>b' })
  })
})

// L'inspecteur monté, comme la page : chaque modification renvoie l'élément mis à jour.
function Harness({ initial, onPatch, trim = false }: { initial: SequenceItem; onPatch: (p: SequencePatch) => void; trim?: boolean }) {
  const [item, setItem] = useState(initial)
  return (
    <MemoryRouter>
      <SequenceInspector
        selection={[item]}
        participants={[
          { kind: 'participant', id: 'A', type: 'participant', label: 'A', extend: {} },
          { kind: 'participant', id: 'B', type: 'participant', label: 'B', extend: {} },
        ]}
        tools={{ objets: [], flux: [] }}
        references={[]}
        found={foundReferences([])}
        readOnly={false}
        summary={null}
        onApply={(_id, patch) => {
          onPatch(patch)
          // Le composant rogne ce qu'il reçoit : la valeur relue est rognée.
          const raw = (patch.text ?? patch.label) as string | undefined
          if (raw !== undefined) setItem({ ...item, [item.kind === 'note' ? 'text' : 'label']: trim ? raw.trim() : raw } as SequenceItem)
        }}
        onAddBranch={() => undefined}
        onUnwrap={() => undefined}
        onRemove={() => undefined}
      />
    </MemoryRouter>
  )
}

describe('inspecteur d’une note', () => {
  it('montre les lignes, dans l’en-tête comme dans la grille, sans balise (critère 1)', () => {
    const { container } = render(<Harness initial={note('Stock<br/>épuisé<br>chez Acme')} onPatch={() => undefined} />)
    const title = container.querySelector('.pg-head-title') as HTMLElement
    expect(title.textContent).toContain('Stock\népuisé\nchez Acme')
    expect(title.textContent).not.toContain('<br')
    expect(screen.getByRole('button', { name: 'Modifier Texte' }).textContent).toBe('Stock\népuisé\nchez Acme')
  })

  it('ouvrir la zone et en sortir sans rien changer n’écrit rien (critère 2)', async () => {
    const onPatch = vi.fn()
    const user = userEvent.setup()
    render(<Harness initial={note('a<br>b')} onPatch={onPatch} />)
    await user.click(screen.getByRole('button', { name: 'Modifier Texte' }))
    const area = screen.getByRole('textbox', { name: 'Texte' })
    expect(area.tagName).toBe('TEXTAREA')
    expect((area as HTMLTextAreaElement).value).toBe('a\nb')
    await user.tab()
    expect(onPatch).not.toHaveBeenCalled()
  })

  it('Entrée va à la ligne sans valider ; Ctrl+Entrée valide (piège 5)', async () => {
    const onPatch = vi.fn()
    const user = userEvent.setup()
    render(<Harness initial={note('a<br>b')} onPatch={onPatch} />)
    await user.click(screen.getByRole('button', { name: 'Modifier Texte' }))
    await user.type(screen.getByRole('textbox', { name: 'Texte' }), '{Enter}c')
    expect(screen.getByRole('textbox', { name: 'Texte' })).toBeInTheDocument()
    expect(onPatch).toHaveBeenLastCalledWith({ text: 'a<br/>b<br/>c' })
    await user.keyboard('{Control>}{Enter}{/Control}')
    expect(screen.queryByRole('textbox', { name: 'Texte' })).not.toBeInTheDocument()
  })

  it('une espace tapée en fin de ligne ne s’efface pas quand le composant rogne (piège 4)', async () => {
    const user = userEvent.setup()
    render(<Harness initial={note('a')} onPatch={() => undefined} trim />)
    await user.click(screen.getByRole('button', { name: 'Modifier Texte' }))
    await user.type(screen.getByRole('textbox', { name: 'Texte' }), ' ')
    expect((screen.getByRole('textbox', { name: 'Texte' }) as HTMLTextAreaElement).value).toBe('a ')
    await user.type(screen.getByRole('textbox', { name: 'Texte' }), 'b')
    expect((screen.getByRole('textbox', { name: 'Texte' }) as HTMLTextAreaElement).value).toBe('a b')
  })
})

describe('inspecteur d’un message', () => {
  it('le libellé s’édite sur plusieurs lignes (critère 4)', async () => {
    const onPatch = vi.fn()
    const user = userEvent.setup()
    render(<Harness initial={message('Commande<br>reçue')} onPatch={onPatch} />)
    await user.click(screen.getByRole('button', { name: 'Modifier Libellé' }))
    const area = screen.getByRole('textbox', { name: 'Libellé' })
    expect((area as HTMLTextAreaElement).value).toBe('Commande\nreçue')
    await user.type(area, '{Enter}ok')
    expect(onPatch).toHaveBeenLastCalledWith({ label: 'Commande<br/>reçue<br/>ok' })
  })
})
