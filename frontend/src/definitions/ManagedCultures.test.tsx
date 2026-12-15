import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DefinitionCulturesSection, culturesToWrite } from './DefinitionCulturesSection'
import { DefinitionPage } from './DefinitionPage'
import { defaultCulture, managedOrNull } from './managedCultures'

// Les cultures gérées par l'application (Réglages, section « Cultures »). Gael, 15/12/2026 :
// « dans la liste n'affiche que ce qui est déclaré comme géré ». Exemples inventés : le
// glossaire d'une librairie.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <textarea aria-label={`éditeur ${label}`} defaultValue={initial} />
  },
}))

const BASE = '/api/spaces/s1/branches/b1/definitions'
const PATH = 'definitions/_modele/cultures.yaml'

function served(cultures: string[], extra: Record<string, unknown> = {}) {
  return { path: PATH, cultures, problems: [], state: null, ...extra }
}

const PAPERBACK = {
  key: 'livre-de-poche',
  term: 'Livre de poche',
  synonyms: [],
  domain: '',
  domain_slug: null,
  domain_label: '',
  owner: '',
  excerpt: '',
  path: 'definitions/livre-de-poche.yaml',
  problems: [],
  state: null,
  culture: 'fr',
  culture_detected: 'fr',
  culture_chosen: 'fr',
  synonym_cultures: {},
  plurals_enabled: true,
  plurals: [],
  culture_names: [],
  text: 'Ouvrage de petit format.',
  objects: [],
  datasets: [],
  fields: [],
  properties: [],
}

function stub(capabilities: string[], managed: unknown) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/-/cultures`)
        body = method === 'PUT' ? served((JSON.parse(String(init?.body)) as { cultures: string[] }).cultures, { state: 'modified' }) : managed
      else if (path === `${BASE}/-/modele`) body = { document: { type: 'object', properties: {} }, proprietes: {} }
      else if (path === `${BASE}/livre-de-poche/emplois`) body = { objects: null, documents: null }
      else if (path === `${BASE}/livre-de-poche`) body = PAPERBACK
      else if (path === `${BASE}/apercu`) body = { culture: 'fr', culture_detected: 'fr', plurals: [] }
      else if (path.startsWith(BASE)) body = { definitions: [], problems: [], domains: [], total: 0 }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Culture proposée par défaut', () => {
  it('la sienne si elle est gérée, sinon une de la même langue, sinon la première', () => {
    expect(defaultCulture('fr-FR', null)).toBe('fr-FR')
    expect(defaultCulture('fr-FR', ['en-GB', 'fr-FR'])).toBe('fr-FR')
    expect(defaultCulture('fr-FR', ['en-GB', 'fr-BE'])).toBe('fr-BE')
    expect(defaultCulture('fr-FR', ['de-DE', 'en-GB'])).toBe('de-DE')
  })

  it('une liste vide ou absente ne restreint rien ; l’écriture est triée', () => {
    expect(managedOrNull([])).toBeNull()
    expect(managedOrNull(undefined)).toBeNull()
    expect(culturesToWrite(new Set(['fr-FR', 'en-GB', 'de']))).toEqual(['de', 'en-GB', 'fr-FR'])
  })
})

describe('Réglages › Cultures', () => {
  function renderSection() {
    render(
      <QueryClientProvider client={client()}>
        <DefinitionCulturesSection />
      </QueryClientProvider>,
    )
  }

  it('sans cartographie:write, les cases se lisent sans se modifier', async () => {
    stub(['definitions:read'], served(['en-GB']))
    renderSection()
    expect(await screen.findByText(/Lecture seule : modifier les cultures gérées/)).toBeInTheDocument()
    expect(screen.getByText('1 culture gérée.')).toBeInTheDocument()
    const english = screen.getByRole('checkbox', { name: /en-GB/ })
    expect(english).toBeChecked()
    expect(english).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  it('cocher, filtrer, puis enregistrer dans le brouillon', async () => {
    const calls = stub(['definitions:read', 'cartographie:write'], served([]))
    renderSection()
    expect(await screen.findByText('Aucune culture gérée : toutes les cultures sont proposées.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filtrer les cultures' }), 'pt-')
    const list = screen.getByRole('list', { name: 'Cultures' })
    expect(within(list).getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)).toEqual([
      expect.stringContaining('pt-BR'),
      expect.stringContaining('pt-PT'),
    ])
    await userEvent.click(within(list).getByRole('checkbox', { name: /pt-PT/ }))
    await userEvent.clear(screen.getByRole('searchbox', { name: 'Filtrer les cultures' }))
    await userEvent.click(screen.getByRole('checkbox', { name: /fr-FR/ }))
    expect(screen.getByText('2 cultures gérées.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(String(put.body))).toEqual({ cultures: ['fr-FR', 'pt-PT'] })
  })

  it('une culture du fichier hors de la liste du glossaire reste affichée', async () => {
    stub(['definitions:read', 'cartographie:write'], served(['fr-FR', 'zh-Hant-TW']))
    renderSection()
    expect(await screen.findByRole('checkbox', { name: /zh-Hant-TW/ })).toBeChecked()
  })

  it('les lignes ignorées du fichier sont signalées', async () => {
    stub(['definitions:read'], served(['fr-FR'], { problems: [{ code: 'managed_culture_invalid', args: { culture: '12' } }] }))
    renderSection()
    expect(await screen.findByText(/« 12 » n’est pas un code de culture/)).toBeInTheDocument()
  })
})

describe('Fiche d’une définition : les menus ne proposent que les cultures gérées', () => {
  function renderPage(at: string) {
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={[at]}>
          <Routes>
            <Route path="/definitions/nouvelle" element={<DefinitionPage />} />
            <Route path="/definitions/:key" element={<DefinitionPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  function codes(select: HTMLElement): string[] {
    return within(select)
      .getAllByRole('option')
      .map((o) => (o as HTMLOptionElement).value)
      .filter(Boolean)
  }

  it('une nouvelle définition prend une culture gérée, et le menu ne propose qu’elles', async () => {
    stub(['definitions:read', 'definitions:write'], served(['de-DE', 'en-GB']))
    renderPage('/definitions/nouvelle')
    const select = await screen.findByLabelText('Culture du terme')
    expect((select as HTMLSelectElement).value).toBe('de-DE')
    expect(codes(select).sort()).toEqual(['de-DE', 'en-GB'])
  })

  it('une culture déjà portée qui n’est plus gérée reste proposée pour cette définition', async () => {
    stub(['definitions:read', 'definitions:write'], served(['de-DE', 'en-GB']))
    renderPage('/definitions/livre-de-poche')
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const select = await screen.findByLabelText('Culture du terme')
    expect((select as HTMLSelectElement).value).toBe('fr')
    expect(codes(select).sort()).toEqual(['de-DE', 'en-GB', 'fr'])
  })

  it('sans réglage, toutes les cultures du glossaire restent proposées', async () => {
    stub(['definitions:read', 'definitions:write'], served([]))
    renderPage('/definitions/nouvelle')
    const select = await screen.findByLabelText('Culture du terme')
    expect(codes(select).length).toBeGreaterThan(60)
  })
})
