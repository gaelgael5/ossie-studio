import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import { SHORTCUTS } from '../components/shortcuts'
import { newItemId, removedMarks } from './ModelLegend'
import type { ArchimateDelegates, ArchimateLegendItem, ArchimateLegendTarget } from './urbanArchimate'

// Légende d'un modèle ArchiMate (ticket 87a8eec1) : l'écran ne fait que la saisie, par l'API du
// composant `urban-archimate` 0.17.0, qui garde items, marquages et cartouche dans son modèle.
// Un modèle inventé de librairie.
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const GROUP: ArchimateLegendItem = { id: 'a', libelle: 'Groupe applicatif', couleur: '#2e7d32' }
const SCOPE: ArchimateLegendItem = { id: 'acme', libelle: 'Périmètre Acme', couleur: '#1565c0' }

const keyOf = (target: ArchimateLegendTarget) => (typeof target === 'string' ? target : `#${target.viewElementId}`)

// Le composant remplacé : l'état de la légende et l'événement `legend-change`, comme le vrai
// (en lecture seule, montrer le cartouche n'émet pas `changed`).
class FakeDiagram extends HTMLElement {
  static last: FakeDiagram | null = null
  static items: ArchimateLegendItem[] = []
  delegates: ArchimateDelegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  items: ArchimateLegendItem[] = FakeDiagram.items
  marks: Record<string, string[]> = {}
  shown = false
  calls: unknown[][] = []
  connectedCallback() {
    FakeDiagram.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    this.announce(false)
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return {
      modele: {
        id: 'MOD-LIBRAIRIE',
        regles: 'r',
        graphique: 'g',
        vues: [{ id: 'V1', noeuds: [{ id: 'N7', generique: { type: 'application', archimate: 'ApplicationComponent', nom: 'Futur entrepôt' } }] }],
      },
      graphique: { vues: {} },
      nouvellesRelations: [],
    }
  }
  select(detail: Record<string, unknown>) {
    this.dispatchEvent(new CustomEvent('selection', { detail }))
  }
  getLegend() {
    return this.items
  }
  setLegend(items: ArchimateLegendItem[]) {
    this.calls.push(['setLegend', items])
    this.items = items
    this.announce(true)
  }
  countLegendMarks(id: string) {
    return Object.values(this.marks).filter((ids) => ids.includes(id)).length
  }
  getElementLegend(target: ArchimateLegendTarget) {
    return this.marks[keyOf(target)] ?? []
  }
  setElementLegend(target: ArchimateLegendTarget, ids: string[]) {
    this.calls.push(['setElementLegend', target, ids])
    this.marks[keyOf(target)] = ids
    this.announce(true)
  }
  isLegendShown() {
    return this.shown
  }
  setLegendShown(shown: boolean) {
    this.calls.push(['setLegendShown', shown])
    this.shown = shown
    this.announce(!this.readOnly)
  }
  announce(changed: boolean) {
    this.dispatchEvent(new CustomEvent('legend-change', { detail: { items: this.items, affichee: this.shown } }))
    if (changed && !this.readOnly) this.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeDiagram)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  FakeDiagram.last = null
  FakeDiagram.items = []
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const HYDRATED = {
  id: 'MOD-LIBRAIRIE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  elements: ['APP-LIBRAIRIE'],
  documents: [{ chemin: 'a', data: { cle: 'APP-LIBRAIRIE', type: 'application', nom: 'Librairie en ligne' } }],
}
const SUMMARY = {
  slug: 'librairie', id: 'MOD-LIBRAIRIE', name: 'Librairie', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 1, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const APP = {
  key: 'APP-LIBRAIRIE', type: 'application', ref: 'application/APP-LIBRAIRIE', type_title: 'Application', archimate: 'ApplicationComponent',
  name: 'Librairie en ligne', documentation: '', properties: {}, source: null, target: null, path: 'a', schema: { type: 'object', properties: {} },
  categories: { categories: [], properties: {} }, relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
}

function setup(capabilities = ['cartographie:read', 'cartographie:write'], items: ArchimateLegendItem[] = []) {
  FakeDiagram.items = items
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/modeles/librairie`) body = SUMMARY
      else if (path === `${BASE}/modeles/librairie/hydrate`) body = HYDRATED
      else if (path === `${BASE}/objets/application/APP-LIBRAIRIE`) body = APP
      else if (path === `${BASE}/types`)
        body = { readonly: false, types: [{ slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: '', properties: 0, objects: 1, state: null }] }
      else if (path === `${BASE}/catalogue`) body = { viewpoints: [], types: [] }
      else if (path.includes('/referentiels/valeurs')) body = { slug: 'x', links: [] }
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
const legendButton = () => screen.getByRole('button', { name: 'Légende' })

async function openProperties() {
  await diagram()
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Propriétés' }))
  return screen.getByRole('dialog')
}

describe('Légende d’un modèle ArchiMate : « Propriétés » (ticket 87a8eec1)', () => {
  it('ajouter « Groupe applicatif » vert puis Appliquer : setLegend, et « Enregistrer » s’active', async () => {
    setup()
    const dialog = await openProperties()
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter un item' }))
    // Piège 7 : la saisie garde l'espace tapé en fin de texte ; le composant reçoit le texte rogné.
    const label = within(dialog).getByRole('textbox', { name: 'Libellé de l’item 1' })
    await user.type(label, 'Groupe ')
    expect(label).toHaveValue('Groupe ')
    expect(within(dialog).getByRole('button', { name: 'Appliquer' })).toBeEnabled()
    await user.type(label, 'applicatif ')
    fireEvent.input(within(dialog).getByLabelText('Couleur de « Groupe applicatif »'), { target: { value: '#2e7d32' } })
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    const d = await diagram()
    expect(d.calls).toEqual([['setLegend', [{ id: 'item-1', libelle: 'Groupe applicatif', couleur: '#2e7d32' }]]])
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeEnabled()
  })

  it('un item sans libellé bloque « Appliquer »', async () => {
    setup()
    const dialog = await openProperties()
    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Ajouter un item' }))
    expect(within(dialog).getByText('Libellé requis')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Appliquer' })).toBeDisabled()
  })

  it('renommer, réordonner : les ids restent, un nouvel item ne reprend pas l’id d’un item retiré', async () => {
    setup(undefined, [GROUP, SCOPE])
    const dialog = await openProperties()
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: 'Descendre « Groupe applicatif »' }))
    const first = within(dialog).getByRole('textbox', { name: 'Libellé de l’item 1' })
    expect(first).toHaveValue('Périmètre Acme')
    await user.clear(first)
    await user.type(first, 'Périmètre Globex')
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect((await diagram()).calls).toEqual([
      ['setLegend', [{ ...SCOPE, libelle: 'Périmètre Globex' }, GROUP]],
    ])
    expect(newItemId(['a', 'item-1', 'item-2'])).toBe('item-3')
  })

  it('retirer un item qui marque des objets demande confirmation avec leur nombre (piège 2)', async () => {
    setup(undefined, [GROUP, SCOPE])
    const d = await diagram()
    d.marks = { 'APP-LIBRAIRIE': ['a'], '#N7': ['a', 'acme'] }
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    const dialog = await openProperties()
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: 'Retirer « Groupe applicatif »' }))
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('2 objets'))
    expect(d.calls).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(d.calls).toEqual([['setLegend', [SCOPE]]])
  })

  it('retirer un item qui ne marque rien ne demande rien', () => {
    expect(removedMarks([GROUP, SCOPE], [SCOPE], () => 0)).toEqual({ items: [], count: 0 })
  })

  it('sans droit de modifier : la légende se lit, sans saisie', async () => {
    setup(['cartographie:read'], [GROUP])
    const dialog = await openProperties()
    expect(within(dialog).getByText('Groupe applicatif')).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Ajouter un item' })).toBeNull()
    expect(within(dialog).queryByRole('textbox', { name: /Libellé de l’item/ })).toBeNull()
  })
})

describe('Légende d’un modèle ArchiMate : cases de l’inspecteur (ticket 87a8eec1)', () => {
  it('cocher « Groupe applicatif » sur un élément pose la marque ; décocher la retire', async () => {
    setup(undefined, [GROUP, SCOPE])
    const d = await diagram()
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    const region = await within(inspector()).findByRole('region', { name: 'Légende' })
    const user = userEvent.setup()
    await user.click(within(region).getByRole('checkbox', { name: 'Groupe applicatif' }))
    expect(d.calls).toEqual([['setElementLegend', 'APP-LIBRAIRIE', ['a']]])
    expect(within(region).getByRole('checkbox', { name: 'Groupe applicatif' })).toBeChecked()
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeEnabled()
    // Les ids suivent l'ordre des items.
    await user.click(within(region).getByRole('checkbox', { name: 'Périmètre Acme' }))
    expect(d.calls.at(-1)).toEqual(['setElementLegend', 'APP-LIBRAIRIE', ['a', 'acme']])
    await user.click(within(region).getByRole('checkbox', { name: 'Groupe applicatif' }))
    expect(d.calls.at(-1)).toEqual(['setElementLegend', 'APP-LIBRAIRIE', ['acme']])
  })

  it('un élément générique est désigné par son nœud dans la vue', async () => {
    setup(undefined, [GROUP])
    const d = await diagram()
    act(() => d.select({ kind: 'node', viewElementId: 'N7', generique: true, elements: [{ kind: 'node', viewElementId: 'N7', generique: true }] }))
    const region = await within(inspector()).findByRole('region', { name: 'Légende' })
    await userEvent.setup().click(within(region).getByRole('checkbox', { name: 'Groupe applicatif' }))
    expect(d.calls).toEqual([['setElementLegend', { viewElementId: 'N7' }, ['a']]])
  })

  it('une relation ne se marque pas ; sans item, aucune case', async () => {
    setup(undefined, [GROUP])
    const d = await diagram()
    act(() => d.select({ cle: 'FLX-PANIER', kind: 'connection', viewElementId: 'C1' }))
    await waitFor(() => expect(within(inspector()).queryByRole('region', { name: 'Légende' })).toBeNull())
    act(() => d.setLegend([]))
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    await waitFor(() => expect(within(inspector()).getAllByText('APP-LIBRAIRIE').length).toBeGreaterThan(0))
    expect(within(inspector()).queryByRole('region', { name: 'Légende' })).toBeNull()
  })

  it('les marques relues dans le composant : un changement venu d’ailleurs (annulation) se voit (piège 4)', async () => {
    setup(undefined, [GROUP])
    const d = await diagram()
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    const region = await within(inspector()).findByRole('region', { name: 'Légende' })
    expect(within(region).getByRole('checkbox', { name: 'Groupe applicatif' })).not.toBeChecked()
    act(() => {
      d.marks['APP-LIBRAIRIE'] = ['a']
      d.announce(true)
    })
    expect(within(region).getByRole('checkbox', { name: 'Groupe applicatif' })).toBeChecked()
  })

  it('sans droit de modifier : les cases se lisent sans se changer', async () => {
    setup(['cartographie:read'], [GROUP])
    const d = await diagram()
    d.marks['APP-LIBRAIRIE'] = ['a']
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    const region = await within(inspector()).findByRole('region', { name: 'Légende' })
    const box = within(region).getByRole('checkbox', { name: 'Groupe applicatif' })
    expect(box).toBeChecked()
    expect(box).toBeDisabled()
  })
})

describe('Légende d’un modèle ArchiMate : bouton et raccourci (ticket 87a8eec1)', () => {
  it('grisé sans item', async () => {
    setup()
    await diagram()
    expect(legendButton()).toBeDisabled()
    expect(legendButton()).toHaveAttribute('title', expect.stringContaining('aucun item'))
  })

  it('montre puis cache le cartouche, au clic et par Alt + G', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Win32')
    setup(undefined, [GROUP])
    const d = await diagram()
    await waitFor(() => expect(legendButton()).toBeEnabled())
    expect(legendButton()).toHaveAttribute('title', 'Montrer la légende de la vue (Alt+G)')
    await userEvent.setup().click(legendButton())
    expect(d.calls).toEqual([['setLegendShown', true]])
    expect(legendButton()).toHaveAttribute('aria-pressed', 'true')
    act(() => void document.body.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, altKey: true, code: 'KeyG', key: '©' })))
    expect(d.calls.at(-1)).toEqual(['setLegendShown', false])
    expect(legendButton()).toHaveAttribute('aria-pressed', 'false')
  })

  it('en lecture seule, le bouton reste utilisable (affichage seul)', async () => {
    setup(['cartographie:read'], [GROUP])
    const d = await diagram()
    await waitFor(() => expect(legendButton()).toBeEnabled())
    await userEvent.setup().click(legendButton())
    expect(d.calls).toEqual([['setLegendShown', true]])
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
  })

  it('le raccourci ne reprend aucune touche des autres boutons', () => {
    const codes = Object.values(SHORTCUTS).map((s) => s.code)
    expect(new Set(codes).size).toBe(codes.length)
  })
})
