import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { Toaster, resetToasts, showToast } from '../components/Toast'
import { CartoObjectPage } from './CartoObjectPage'

// Ticket 11e4a372 : un objet sans droit « voir » sur son type reste dans les listes ; ouvrir
// sa fiche montre le toast « Vous n'avez pas les droits » et ne navigue pas.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({ default: () => <div /> }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const el = (name: string, label: string, kind = 'element') => ({ name, kind, layer: 'application', label, definition: label, icon: ICON, attributes: [], relations: [], verbs: { out: 'transmet à', in: 'reçoit de' } })
const CATALOG = { archimate: '3.2', layers: [], base: [], types: [el('ApplicationComponent', 'Composant'), el('Node', 'Nœud'), el('Flow', 'Flux', 'relation')] }
const TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'serveur', title: 'Serveur', archimate: 'Node', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'flux', title: 'Flux', archimate: 'Flow', path: 'p', properties: 0, objects: 1, state: null },
]
const summary = (key: string, type: string, name: string, viewable: boolean) => ({ key, type, ref: `${type}/${key}`, type_title: type, archimate: '', name, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null, viewable })
const OBJECTS = [summary('APP-A', 'application', 'Facturation', true), summary('SRV-1', 'serveur', 'Serveur caché', false)]
const SCHEMA = { type: 'object', additionalProperties: false, properties: {} }
const FLUX_ROW = { key: 'FLX-1', ref: 'flux/FLX-1', name: 'Flux', type: 'flux', type_title: 'Flux', archimate: 'Flow', properties: {}, other: { key: 'SRV-1', ref: 'serveur/SRV-1', name: 'Serveur caché', type_title: 'Serveur', exists: true, viewable: false } }
const APP = { key: 'APP-A', type: 'application', ref: 'application/APP-A', type_title: 'Application', archimate: 'ApplicationComponent', name: 'Facturation', documentation: '', properties: {}, source: null, target: null, path: 'p', schema: SCHEMA, relations: { outgoing: [FLUX_ROW], incoming: [] }, dates: null, state: null, problems: [] }
const FORBIDDEN = { error: 'kind_forbidden', error_args: { kind: 'cartographie-objet:serveur', action: 'view' } }

function Where() {
  const location = useLocation()
  return <div data-testid="where">{location.pathname + location.search}</div>
}

function setup(entries: string[]) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((raw: string) => {
      const path = raw.split('?')[0]
      calls.push(path)
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read'] }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types`) body = { readonly: false, types: TYPES }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path === `${BASE}/objets/application/APP-A`) body = APP
      else if (path === `${BASE}/objets/serveur/SRV-1`) [status, body] = [403, FORBIDDEN]
      else if (path === `${BASE}/objets/flux/FLX-1/calculs`) body = { ref: 'flux/FLX-1', properties: ['nom'], rules: [] }
      else if (path === `${BASE}/modeles`) body = { readonly: false, models: [], rules: [] }
      else if (path === `${BASE}/processus`) body = { readonly: false, processes: [] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
        <Routes>
          <Route path="/cartographie/objets" element={<CartographiePage />} />
          <Route path="/cartographie/objets/:type/:key" element={<CartoObjectPage />} />
        </Routes>
        <Where />
      </MemoryRouter>
      <Toaster />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetToasts()
})

describe('Fiche refusée sans droit de voir son type (ticket 11e4a372)', () => {
  it('liste : l’objet reste affiché, le clic montre le toast sans naviguer', async () => {
    const user = userEvent.setup()
    const calls = setup(['/cartographie/objets'])
    const link = await screen.findByRole('link', { name: 'Serveur caché' })
    await user.click(link)
    expect(await screen.findByText("Vous n'avez pas les droits")).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/objets')
    expect(calls).not.toContain(`${BASE}/objets/serveur/SRV-1`)
  })

  it('adresse directe : un seul toast, retour à la liste du type, aucun contenu', async () => {
    setup(['/cartographie/objets/serveur/SRV-1'])
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/objets?type=serveur'))
    expect(screen.getAllByText("Vous n'avez pas les droits")).toHaveLength(1)
    expect(screen.queryByText('kind_forbidden')).not.toBeInTheDocument()
  })

  it('depuis un autre écran : retour à l’écran d’origine', async () => {
    setup(['/cartographie/objets/application/APP-A', '/cartographie/objets/serveur/SRV-1'])
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/objets/application/APP-A'))
    expect(await screen.findByText("Vous n'avez pas les droits")).toBeInTheDocument()
  })

  it('fiche d’une Application : la relation vers le Serveur apparaît, ouvrir le Serveur montre le toast', async () => {
    const user = userEvent.setup()
    const calls = setup(['/cartographie/objets/application/APP-A'])
    // Les relations sont regroupées par objet lié : la ligne se déplie (Gael, 13/12/2026).
    await user.click(await screen.findByRole('button', { name: 'Flux vers Serveur caché : 1 relation' }))
    await user.click(screen.getByRole('button', { name: 'Règle de la relation vers Flux' }))
    const panel = await screen.findByRole('complementary')
    await user.click(within(panel).getByRole('link', { name: 'Ouvrir Serveur caché' }))
    expect(await screen.findByText("Vous n'avez pas les droits")).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/objets/application/APP-A')
    // Arrêté avant la navigation, pas rattrapé par la fiche refusée.
    expect(calls).not.toContain(`${BASE}/objets/serveur/SRV-1`)
  })
})

describe('Toast', () => {
  it('n’empile pas deux fois le même message', () => {
    render(<Toaster />)
    act(() => {
      showToast('Message')
      showToast('Message')
    })
    expect(screen.getAllByText('Message')).toHaveLength(1)
  })
})
