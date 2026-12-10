import { act, render, screen, waitFor } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { ClassDiagram, withCurrentPositions } from './ClassDiagram'
import type { ClassExtend, ClassSchemaResolver, ClassSource, UrbanClassElement } from '../urbanClass'

// Le composant partagé qui crée `<urban-class>` (epic docflow dfd37035) : ce qu'il donne à
// l'élément (texte, annexe, lecture seule, délégué de chargement des boîtes par référence)
// et ce qu'il en fait remonter (sélection, lien tracé, référence non résolue). L'élément est
// remplacé par une doublure qui note ce qu'on lui donne : son dessin se vérifie dans un
// navigateur.

vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))

class FakeClass extends HTMLElement {
  readonly = false
  structure = 'component'
  toolbox = 'default'
  schemaResolver: ClassSchemaResolver | null = null
  sources: ClassSource[] = []
  places: Record<string, { x: number; y: number }> | null = {}
  setSource(source: ClassSource) {
    this.sources.push(source)
  }
  getModel() {
    if (this.places === null) throw new Error('UNSUPPORTED_DIAGRAM')
    return { genre: 'er', boxes: Object.entries(this.places).map(([id, position]) => ({ id, label: id, position })) }
  }
}

beforeAll(() => {
  customElements.define('urban-class', FakeClass)
})

const MERMAID = 'erDiagram\n  Livre\n  Auteur\n'
const reference = (nom: string) => ({ contenu: 'reference' as const, reference: { cle: `bibli/${nom}`, type: 'dataset', nom } })
const EXTEND: ClassExtend = { version: 1, items: { Livre: reference('Livre'), Auteur: reference('Auteur') } }

async function drawn(count = 1): Promise<FakeClass> {
  let element: FakeClass | null = null
  await waitFor(() => {
    element = document.querySelector<FakeClass>('urban-class')
    expect(element?.sources.length).toBe(count)
  })
  return element as unknown as FakeClass
}

function emit(element: FakeClass, type: string, detail: unknown): CustomEvent {
  const event = new CustomEvent(type, { detail, cancelable: true })
  act(() => {
    element.dispatchEvent(event)
  })
  return event
}

describe('ClassDiagram', () => {
  it('donne le texte et l’annexe à l’élément, en lecture seule par défaut', async () => {
    const onReady = vi.fn()
    render(<ClassDiagram mermaid={MERMAID} extend={null} label="Diagramme d’essai" onReady={onReady} />)
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(element.sources).toEqual([{ mermaid: MERMAID, extend: null }])
    expect(screen.getByRole('region', { name: 'Diagramme d’essai' })).toContainElement(element)
    expect(onReady).toHaveBeenCalledWith(element)
  })

  it('un nouveau texte ou une nouvelle version recharge le même élément', async () => {
    const { rerender } = render(<ClassDiagram mermaid={MERMAID} extend={EXTEND} version="a" label="x" />)
    const element = await drawn()
    // Même texte, même annexe, autre version : le contenu par référence est redemandé.
    rerender(<ClassDiagram mermaid={MERMAID} extend={EXTEND} version="b" label="x" />)
    await drawn(2)
    rerender(<ClassDiagram mermaid={MERMAID + '  Editeur\n'} extend={EXTEND} version="b" label="x" />)
    await drawn(3)
    expect(document.querySelectorAll('urban-class')).toHaveLength(1)
    expect(document.querySelector('urban-class')).toBe(element)
    expect(element.sources[2].mermaid).toContain('Editeur')
  })

  it('le délégué de chargement suit la page ; sans page à l’écoute, la référence échoue', async () => {
    const resolver = vi.fn(() => Promise.resolve({ title: 'Livre' }))
    const { rerender } = render(<ClassDiagram mermaid={MERMAID} extend={EXTEND} label="x" resolver={resolver} />)
    const element = await drawn()
    await expect(element.schemaResolver?.(EXTEND.items.Livre.reference!)).resolves.toEqual({ title: 'Livre' })
    expect(resolver).toHaveBeenCalledWith({ cle: 'bibli/Livre', type: 'dataset', nom: 'Livre' })
    rerender(<ClassDiagram mermaid={MERMAID} extend={EXTEND} label="x" />)
    await expect(element.schemaResolver?.(EXTEND.items.Livre.reference!)).rejects.toThrow('aucune source pour le contenu de cette boîte')
  })

  it('une référence non résolue est dite au-dessus du dessin, par le nom de l’objet', async () => {
    render(<ClassDiagram mermaid={MERMAID} extend={EXTEND} label="x" />)
    const element = await drawn()
    expect(screen.queryByRole('alert')).toBeNull()
    emit(element, 'urban-class-error', { code: 'REFERENCE_UNRESOLVED', message: '404', id: 'Auteur' })
    expect(screen.getByRole('alert')).toHaveTextContent('Le contenu d’une boîte n’a pas pu être chargé : Auteur. Le reste du diagramme est intact.')
    // La même boîte signalée deux fois n'est dite qu'une fois ; une deuxième s'ajoute.
    emit(element, 'urban-class-error', { code: 'REFERENCE_UNRESOLVED', message: '404', id: 'Auteur' })
    emit(element, 'urban-class-error', { code: 'REFERENCE_UNRESOLVED', message: '404', id: 'Livre' })
    expect(screen.getByRole('alert')).toHaveTextContent('Le contenu de 2 boîtes n’a pas pu être chargé : Auteur, Livre.')
    // Une autre erreur du composant n'est pas une référence cassée.
    emit(element, 'urban-class-error', { code: 'PARSE_ERROR', message: 'ligne 3' })
    expect(screen.getAllByRole('alert')).toHaveLength(1)
  })

  it('la sélection n’est interceptée que si la page l’écoute', async () => {
    const onSelect = vi.fn()
    const { rerender } = render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" />)
    const element = await drawn()
    // Sans page à l'écoute, le composant garde sa propre sélection.
    expect(emit(element, 'urban-class-select', { items: [{ id: 'Livre', kind: 'box' }] }).defaultPrevented).toBe(false)
    rerender(<ClassDiagram mermaid={MERMAID} extend={null} label="x" onSelect={onSelect} />)
    expect(emit(element, 'urban-class-select', { items: [{ id: 'Livre', kind: 'box' }] }).defaultPrevented).toBe(true)
    expect(onSelect).toHaveBeenCalledWith([{ id: 'Livre', kind: 'box' }], { afterMove: false })
    emit(element, 'urban-class-select', { items: [] })
    expect(onSelect).toHaveBeenLastCalledWith([], { afterMove: false })
  })

  it('un lien tracé n’ajoute rien : l’événement est annulé et remonté à la page', async () => {
    const onConnect = vi.fn()
    render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" readOnly={false} onConnect={onConnect} />)
    const element = await drawn()
    expect(element.readonly).toBe(false)
    const traced = emit(element, 'urban-class-connect', { from: 'Livre', to: 'Auteur' })
    expect(traced.defaultPrevented).toBe(true)
    expect(onConnect).toHaveBeenCalledWith({ from: 'Livre', to: 'Auteur' })
    expect(element.sources).toHaveLength(1)
  })

  // Ticket 2edcc93e : le mode « host » d'urban-class 1.1.0. Le diagramme est une vue : seule
  // la place des boîtes change dans le dessin, toute demande de changer la structure est
  // refusée.
  it('2edcc93e : l’élément est toujours en mode « host », sans boîte à outils', async () => {
    const { unmount } = render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" />)
    let element = await drawn()
    expect(element.structure).toBe('host')
    expect(element.toolbox).toBe('none')
    unmount()
    render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" readOnly={false} />)
    element = await drawn()
    expect(element.readonly).toBe(false)
    expect(element.structure).toBe('host')
    expect(element.toolbox).toBe('none')
  })

  it('2edcc93e : une demande de changer la structure est refusée, jamais appliquée, et une note le dit', async () => {
    const onChange = vi.fn()
    render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" readOnly={false} onChange={onChange} />)
    const element = await drawn()
    expect(screen.queryByRole('status')).toBeNull()
    for (const action of ['remove', 'update', 'add']) {
      const apply = vi.fn()
      const request = emit(element, 'urban-class-request', { action, args: { id: 'Livre' }, apply })
      expect(request.defaultPrevented).toBe(true)
      expect(apply).not.toHaveBeenCalled()
    }
    expect(screen.getByRole('status')).toHaveTextContent('Ce diagramme est une vue : seule la place des boîtes se modifie ici.')
    expect(onChange).not.toHaveBeenCalled()
    expect(element.sources).toHaveLength(1)
    // Une boîte déplacée : la page l'apprend, la note s'efface.
    emit(element, 'urban-class-change', { mermaid: MERMAID, extend: EXTEND })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('2edcc93e : la sélection qui suit un déplacement le dit, les suivantes non', async () => {
    const onSelect = vi.fn()
    render(<ClassDiagram mermaid={MERMAID} extend={null} label="x" readOnly={false} onSelect={onSelect} />)
    const element = await drawn()
    // Glisser une boîte non sélectionnée : le composant émet le changement puis la
    // sélection, dans la même tâche (vu dans Chromium, urban-class 1.1.0).
    act(() => {
      element.dispatchEvent(new CustomEvent('urban-class-change', { detail: { mermaid: MERMAID, extend: EXTEND } }))
      element.dispatchEvent(new CustomEvent('urban-class-select', { detail: { items: [{ id: 'Livre', kind: 'box' }] }, cancelable: true }))
    })
    expect(onSelect).toHaveBeenLastCalledWith([{ id: 'Livre', kind: 'box' }], { afterMove: true })
    await act(() => Promise.resolve())
    emit(element, 'urban-class-select', { items: [{ id: 'Auteur', kind: 'box' }] })
    expect(onSelect).toHaveBeenLastCalledWith([{ id: 'Auteur', kind: 'box' }], { afterMove: false })
  })

  it('withCurrentPositions : chaque boîte de l’annexe garde la place qu’elle a à l’écran', () => {
    const element = new FakeClass()
    element.places = { Livre: { x: 170, y: 106 }, Editeur: { x: 5, y: 5 } }
    expect(withCurrentPositions(element as unknown as UrbanClassElement, EXTEND)).toEqual({
      version: 1,
      items: { Livre: { ...reference('Livre'), position: { x: 170, y: 106 } }, Auteur: reference('Auteur') },
    })
    // L'annexe d'origine n'est pas modifiée.
    expect(EXTEND.items.Livre).toEqual(reference('Livre'))
    // Aucun diagramme chargé : l'annexe telle quelle.
    element.places = null
    expect(withCurrentPositions(element as unknown as UrbanClassElement, EXTEND)).toBe(EXTEND)
  })
})
