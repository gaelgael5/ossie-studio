import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates, ArchimateNoteColor } from './urbanArchimate'

// Couleur de fond d'une note (ticket b7963f48) : l'inspecteur propose la palette du composant
// `urban-archimate` 0.17.0 (`getNoteColors`) et passe le choix par `setNoteColor`. Un modèle
// inventé de librairie ; la palette de la doublure n'est volontairement pas celle du composant :
// l'écran ne doit montrer que ce que le composant donne.
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const PALETTE: ArchimateNoteColor[] = [
  { id: 'blue', libelle: { fr: 'Bleu', en: 'Blue' }, couleur: '#D6E8FA' },
  { id: 'sand', libelle: { fr: 'Sable', en: 'Sand' }, couleur: '#F3EAD3' },
]

class FakeDiagram extends HTMLElement {
  static last: FakeDiagram | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  colors: Record<string, string | null> = {}
  calls: unknown[][] = []
  connectedCallback() {
    FakeDiagram.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: { id: 'MOD-LIBRAIRIE', regles: 'r', graphique: 'g' }, graphique: { vues: {} }, nouvellesRelations: [] }
  }
  select(detail: Record<string, unknown>) {
    this.dispatchEvent(new CustomEvent('selection', { detail }))
  }
  getNoteColors() {
    return PALETTE
  }
  getNoteColor(id: string) {
    return this.colors[id] ?? null
  }
  setNoteColor(id: string, couleur: string | null) {
    if (this.readOnly) throw new Error('lecture-seule')
    this.calls.push(['setNoteColor', id, couleur])
    this.colors[id] = couleur
    this.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeDiagram)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  FakeDiagram.last = null
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const HYDRATED = {
  id: 'MOD-LIBRAIRIE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  elements: [],
  documents: [],
}
const SUMMARY = {
  slug: 'librairie', id: 'MOD-LIBRAIRIE', name: 'Librairie', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

function setup(capabilities = ['cartographie:read', 'cartographie:write']) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/modeles/librairie`) body = SUMMARY
      else if (path === `${BASE}/modeles/librairie/hydrate`) body = HYDRATED
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/modeles/librairie']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function diagram(): Promise<FakeDiagram> {
  await waitFor(() => expect(FakeDiagram.last?.loaded).toBeTruthy())
  return FakeDiagram.last as FakeDiagram
}
const inspector = () => screen.getByRole('complementary', { name: 'Inspecteur du diagramme' })
const selectNote = (d: FakeDiagram) =>
  act(() => d.select({ kind: 'note', viewElementId: 'N4', couleur: d.colors.N4 ?? null, elements: [{ kind: 'note', viewElementId: 'N4' }] }))

describe('Couleur de fond d’une note (ticket b7963f48)', () => {
  it('choisir « Bleu » : le composant reçoit l’ordre, « Enregistrer » s’active', async () => {
    setup()
    const d = await diagram()
    selectNote(d)
    const choices = await within(inspector()).findByRole('radiogroup', { name: 'Couleur de fond' })
    // La palette du composant, telle quelle, précédée de « Par défaut ».
    expect(within(choices).getAllByRole('radio').map((r) => r.getAttribute('aria-label'))).toEqual(['Par défaut', 'Bleu', 'Sable'])
    expect(within(choices).getByRole('radio', { name: 'Par défaut' })).toHaveAttribute('aria-checked', 'true')
    await userEvent.setup().click(within(choices).getByRole('radio', { name: 'Bleu' }))
    expect(d.calls).toEqual([['setNoteColor', 'N4', 'blue']])
    expect(within(choices).getByRole('radio', { name: 'Bleu' })).toHaveAttribute('aria-checked', 'true')
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeEnabled()
  })

  it('« Par défaut » : le composant reçoit le retrait', async () => {
    setup()
    const d = await diagram()
    d.colors.N4 = 'sand'
    selectNote(d)
    const choices = await within(inspector()).findByRole('radiogroup', { name: 'Couleur de fond' })
    expect(within(choices).getByRole('radio', { name: 'Sable' })).toHaveAttribute('aria-checked', 'true')
    const user = userEvent.setup()
    // La même teinte : rien n'est envoyé.
    await user.click(within(choices).getByRole('radio', { name: 'Sable' }))
    expect(d.calls).toEqual([])
    await user.click(within(choices).getByRole('radio', { name: 'Par défaut' }))
    expect(d.calls).toEqual([['setNoteColor', 'N4', null]])
  })

  it('une valeur inconnue de la palette se montre « Par défaut », sans être réécrite', async () => {
    setup()
    const d = await diagram()
    d.colors.N4 = 'turquoise'
    selectNote(d)
    const choices = await within(inspector()).findByRole('radiogroup', { name: 'Couleur de fond' })
    expect(within(choices).getByRole('radio', { name: 'Par défaut' })).toHaveAttribute('aria-checked', 'true')
    expect(d.calls).toEqual([])
    expect(d.colors.N4).toBe('turquoise')
  })

  it('une couleur changée ailleurs (clic droit du composant) se relit', async () => {
    setup()
    const d = await diagram()
    selectNote(d)
    await within(inspector()).findByRole('radiogroup', { name: 'Couleur de fond' })
    act(() => {
      d.colors.N4 = 'blue'
      d.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    expect(within(inspector()).getByRole('radio', { name: 'Bleu' })).toHaveAttribute('aria-checked', 'true')
  })

  it('en lecture : la couleur s’affiche, aucun choix possible', async () => {
    setup(['cartographie:read'])
    const d = await diagram()
    d.colors.N4 = 'blue'
    selectNote(d)
    const panel = await within(inspector()).findByRole('region', { name: 'Note' })
    expect(panel).toHaveTextContent('Bleu')
    expect(within(panel).queryByRole('radio')).toBeNull()
  })
})
