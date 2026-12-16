import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates } from './urbanArchimate'

// Cultures d'un modèle ArchiMate (ticket cde9907e) : l'écran ne fait que la saisie, par l'API
// du composant `urban-archimate` 0.13.0, qui garde les cultures et les libellés dans son
// modèle. Un modèle inventé de librairie.
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

// Le composant remplacé : l'état des cultures et l'événement `culture-change`, comme le vrai.
class FakeDiagram extends HTMLElement {
  static last: FakeDiagram | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  cultures = ['en-GB', 'de']
  shown: string | null = null
  labels: Record<string, Record<string, string>> = { 'en-GB': { 'APP-LIBRAIRIE': 'Online bookshop', 'FLX-PANIER': 'Sends the basket' } }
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
  getCultures() {
    return this.cultures
  }
  getDisplayedCulture() {
    return this.shown
  }
  setCultures(cultures: string[]) {
    this.calls.push(['setCultures', cultures])
    this.cultures = cultures
    this.announce()
  }
  setDisplayedCulture(culture: string | null) {
    this.calls.push(['setDisplayedCulture', culture])
    this.shown = culture
    this.announce()
  }
  setLabel(culture: string, cle: string, texte: string | null) {
    this.calls.push(['setLabel', culture, cle, texte])
    // Comme le composant : le libellé est rogné.
    this.labels[culture] = { ...this.labels[culture], [cle]: texte?.trim() ?? '' }
    if (!this.readOnly) this.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
  }
  getLabels(cle: string) {
    return Object.fromEntries(this.cultures.flatMap((c) => (this.labels[c]?.[cle] ? [[c, this.labels[c][cle]]] : [])))
  }
  countLabels(culture: string) {
    return Object.values(this.labels[culture] ?? {}).filter(Boolean).length
  }
  announce() {
    this.dispatchEvent(new CustomEvent('culture-change', { detail: { cultures: this.cultures, culture_affichee: this.shown } }))
    if (!this.readOnly) this.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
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

function setup(capabilities = ['cartographie:read', 'cartographie:write']) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/modeles/librairie`) body = SUMMARY
      else if (path === `${BASE}/modeles/librairie/hydrate`) body = HYDRATED
      else if (path === `${BASE}/objets/application/APP-LIBRAIRIE`) body = APP
      else if (path === '/api/spaces/s1/branches/b1/definitions/-/cultures')
        body = { path: 'c', cultures: ['en-GB', 'de', 'it'], problems: [], state: null }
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

async function openProperties() {
  await diagram()
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Propriétés' }))
  return screen.getByRole('dialog')
}

describe('Cultures d’un modèle ArchiMate (ticket cde9907e)', () => {
  it('ajouter une culture gérée dans « Propriétés » passe par setCultures et attend « Enregistrer »', async () => {
    setup()
    const dialog = await openProperties()
    expect(within(dialog).getByText(/Anglais/)).toBeInTheDocument()
    const choice = within(dialog).getByRole('combobox', { name: 'Cultures du modèle' })
    // Seules les cultures gérées qui ne sont pas déjà prises.
    expect(within(choice).getAllByRole('option').map((o) => o.getAttribute('value'))).toEqual(['', 'it'])
    const user = userEvent.setup()
    await user.selectOptions(choice, 'it')
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    const d = await diagram()
    expect(d.calls).toEqual([['setCultures', ['en-GB', 'de', 'it']]])
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeEnabled()
  })

  it('retirer une culture qui a des libellés les annonce par countLabels avant de les retirer', async () => {
    setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    const dialog = await openProperties()
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: /Retirer Anglais/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('2 libellés traduits'))
    const d = await diagram()
    expect(d.calls).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(d.calls).toEqual([['setCultures', ['de']]])
  })

  it('retirer une culture sans libellé ne demande rien', async () => {
    setup()
    const confirm = vi.spyOn(window, 'confirm')
    const dialog = await openProperties()
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('button', { name: /Retirer Allemand/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(confirm).not.toHaveBeenCalled()
    expect((await diagram()).calls).toEqual([['setCultures', ['en-GB']]])
  })

  it('la culture affichée se choisit dans les propriétés du diagramme, en lecture seule aussi', async () => {
    setup(['cartographie:read'])
    const d = await diagram()
    const user = userEvent.setup()
    const row = await within(inspector()).findByTestId('pg-row-shown')
    expect(row).toHaveTextContent('Origine')
    await user.click(within(row).getByRole('button', { name: /Modifier/ }))
    await user.click(within(row).getByRole('radio', { name: /Anglais/ }))
    expect(d.calls).toEqual([['setDisplayedCulture', 'en-GB']])
    await waitFor(() => expect(within(inspector()).getByTestId('pg-row-shown')).toHaveTextContent(/Anglais/))
    await user.click(within(inspector()).getByRole('button', { name: /Modifier/ }))
    await user.click(within(inspector()).getByRole('radio', { name: 'Origine' }))
    expect(d.calls.at(-1)).toEqual(['setDisplayedCulture', null])
  })

  it('un élément : une ligne de libellé par culture, lue par getLabels et posée par setLabel', async () => {
    setup()
    const d = await diagram()
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    const region = await within(inspector()).findByRole('region', { name: 'Libellés par culture' })
    expect(within(region).getByTestId('pg-row-en-GB')).toHaveTextContent('Online bookshop')
    const user = userEvent.setup()
    await user.click(within(region).getByRole('button', { name: /Modifier Allemand/ }))
    await user.type(within(region).getByRole('textbox'), 'Buchladen{Enter}')
    await waitFor(() => expect(d.calls.at(-1)).toEqual(['setLabel', 'de', 'APP-LIBRAIRIE', 'Buchladen']))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
  })

  it('un espace se tape dans un libellé (Gael, 15/12/2026) : la saisie le garde, le composant reçoit le texte rogné', async () => {
    setup()
    const d = await diagram()
    act(() => d.select({ cle: 'APP-LIBRAIRIE', kind: 'node', viewElementId: 'N1' }))
    const region = await within(inspector()).findByRole('region', { name: 'Libellés par culture' })
    const user = userEvent.setup()
    await user.click(within(region).getByRole('button', { name: /Modifier Allemand/ }))
    const box = within(region).getByRole('textbox')
    await user.type(box, 'Buch ')
    expect(box).toHaveValue('Buch ')
    await user.type(box, 'laden {Enter}')
    await waitFor(() => expect(d.calls.at(-1)).toEqual(['setLabel', 'de', 'APP-LIBRAIRIE', 'Buch laden']))
    expect(d.getLabels('APP-LIBRAIRIE').de).toBe('Buch laden')
  })
})
