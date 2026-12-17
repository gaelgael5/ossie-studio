import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CollectedContract, ContratExposure } from '../apiClient'
import { ContractExplorer } from './ContractExplorerPage'

// « Exploration des contrats » (ticket 5f34499f) : un seul appel pour toutes les sources,
// « Exposer… » repris de l'explorateur raw. Exemples inventés : une librairie (contrat
// trouvé) et une boutique en ligne (deux contrats reconstruits depuis le code).

const BASE = '/api/spaces/s1/branches/b1'
const ORDERS = 'file~src~Shop~orders.py.code.openapi.yaml'
const CARTS = 'file~src~Shop~carts.py.code.openapi.yaml'

function row(over: Partial<CollectedContract>): CollectedContract {
  return {
    source: 'boutique',
    source_label: 'Boutique',
    path: ORDERS,
    exposure_path: ORDERS,
    origin_file: 'src/Shop/orders.py',
    name: 'orders.py',
    origin: 'code',
    format: 'openapi',
    module_title: '',
    exposures: [],
    ...over,
  }
}

const ROWS = (exposures: ContratExposure[] = []): CollectedContract[] => [
  row({ exposures }),
  row({ path: CARTS, exposure_path: CARTS, origin_file: 'src/Shop/carts.py', name: 'carts.py' }),
  row({
    source: 'librairie',
    source_label: 'Librairie',
    path: 'api/contrat.full.graphql',
    exposure_path: 'api/catalog.graphql',
    origin_file: 'api/catalog.graphql',
    name: 'Catalogue',
    origin: 'found',
    format: 'graphql',
  }),
]

const EXPOSED: ContratExposure = {
  source: 'boutique',
  path: ORDERS,
  kind: 'version',
  contract_key: 'CTR-COMMANDES',
  contract_name: 'Commandes',
  format: 'openapi',
  item: 'v1',
}

function Where() {
  const location = useLocation()
  return <div data-testid="where">{location.pathname + location.search}</div>
}

function setup({
  caps = ['sources:read', 'contrats:read', 'contrats:write'],
  rows = ROWS(),
  entry = '/exploration-contrats',
}: { caps?: string[]; rows?: CollectedContract[]; entry?: string } = {}) {
  const calls: { method: string; url: string; body?: string }[] = []
  let exposed = false
  const readContracts = caps.includes('contrats:read')
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, url, body: init?.body as string | undefined })
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: caps }
      else if (url === `${BASE}/raw-explorer/contracts`) {
        const current = exposed ? ROWS([EXPOSED]) : rows
        body = {
          contracts: readContracts ? current : current.map((r) => ({ ...r, exposures: null })),
          exposures_visible: readContracts,
        }
      } else if (url.startsWith(`${BASE}/contrats/exposer/nom-propose`)) body = { name: 'v1', format: 'openapi' }
      else if (url === `${BASE}/contrats/exposer` && method === 'POST') {
        exposed = true
        body = { key: 'CTR-COMMANDES', versions: [] }
      } else if (url === `${BASE}/contrats`) {
        body = { contracts: [], problems: [], formats: [], domains: [{ slug: 'ventes', label: 'Ventes', contracts: 0 }] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="*" element={<><ContractExplorer spaceId="s1" branchId="b1" /><Where /></>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const bodyRows = () => screen.getAllByRole('row').slice(1)
const cells = (r: HTMLElement) => within(r).getAllByRole('cell').map((c) => c.textContent)

afterEach(() => vi.unstubAllGlobals())

describe('Exploration des contrats (ticket 5f34499f)', () => {
  it('liste les contrats des deux sources en un seul appel, avec source, nom, chemin, origine et format', async () => {
    const calls = setup()
    await screen.findByText('Catalogue')
    expect(bodyRows().map((r) => cells(r).slice(0, 5))).toEqual([
      ['Boutique', 'orders.py', `${ORDERS}src/Shop/orders.py`, 'Reconstruit depuis le code', 'OpenAPI'],
      ['Boutique', 'carts.py', `${CARTS}src/Shop/carts.py`, 'Reconstruit depuis le code', 'OpenAPI'],
      ['Librairie', 'Catalogue', 'api/catalog.graphql', 'Trouvé', 'GraphQL'],
    ])
    // Une seule requête de contenu : ni une par source, ni une exposition par ligne (les
    // panneaux, droits lus, sont montés : leurs requêtes seraient parties).
    await screen.findAllByRole('button', { name: 'Exposer…' })
    expect(calls.filter((c) => c.url.startsWith(BASE)).map((c) => c.url)).toEqual([`${BASE}/raw-explorer/contracts`])
  })

  it('une ligne cliquée ouvre le contrat dans l’explorateur raw de sa source', async () => {
    setup()
    await userEvent.click(await screen.findByText('Catalogue'))
    expect(screen.getByTestId('where').textContent).toBe(
      '/sources?tab=raw&source=librairie&open=api%2Fcontrat.full.graphql&retour=%2Fexploration-contrats',
    )
  })

  it('les filtres sont dans l’adresse ; la ligne ouverte garde l’adresse filtrée pour le retour (Gael, 15/12/2026)', async () => {
    setup()
    await screen.findByText('Catalogue')
    await userEvent.click(within(screen.getByRole('group', { name: 'Origine' })).getByRole('button', { name: 'Trouvé' }))
    await userEvent.type(screen.getByRole('searchbox'), 'cata')
    const filtered = screen.getByTestId('where').textContent ?? ''
    expect(filtered.startsWith('/exploration-contrats?')).toBe(true)
    expect(filtered).toContain('q=cata')
    await userEvent.click(screen.getByText('Catalogue'))
    const opened = new URLSearchParams((screen.getByTestId('where').textContent ?? '').split('?')[1])
    expect(opened.get('retour')).toBe(filtered)
  })

  it('les filtres de l’adresse sont repris à l’arrivée', async () => {
    setup({ entry: '/exploration-contrats?q=carts' })
    await screen.findByText('carts.py')
    expect(screen.getByRole('searchbox')).toHaveValue('carts')
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['carts.py'])
  })

  it('« Exposer… » ouvre la fenêtre de l’explorateur ; confirmé, la ligne porte le badge', async () => {
    const calls = setup()
    const [first] = await screen.findAllByRole('button', { name: 'Exposer…' })
    await userEvent.click(first!)
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v1'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    expect(await screen.findByRole('link', { name: 'Exposé · CTR-COMMANDES' })).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST')!
    expect(JSON.parse(post.body!)).toMatchObject({ source: 'boutique', path: ORDERS })
    // Les clics de la fenêtre n'ont pas ouvert la ligne.
    expect(screen.getByTestId('where').textContent).toBe('/exploration-contrats')
    expect(within(bodyRows()[0]!).getByRole('button', { name: 'Ne plus exposer' })).toBeInTheDocument()
  })

  it('les filtres réduisent la liste', async () => {
    setup({ rows: ROWS([EXPOSED]) })
    await screen.findByText('Catalogue')
    await userEvent.type(screen.getByRole('searchbox'), 'carts')
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['carts.py'])
    await userEvent.clear(screen.getByRole('searchbox'))
    await userEvent.click(within(screen.getByRole('group', { name: 'Origine' })).getByRole('button', { name: 'Trouvé' }))
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['Catalogue'])
    await userEvent.click(within(screen.getByRole('group', { name: 'Origine' })).getByRole('button', { name: 'Toutes' }))
    await userEvent.click(within(screen.getByRole('group', { name: 'Format' })).getByRole('button', { name: 'GraphQL' }))
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['Catalogue'])
    await userEvent.click(within(screen.getByRole('group', { name: 'Format' })).getByRole('button', { name: 'Tous' }))
    await userEvent.click(within(screen.getByRole('group', { name: 'Exposé' })).getByRole('button', { name: 'Exposé' }))
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['orders.py'])
    await userEvent.click(within(screen.getByRole('group', { name: 'Exposé' })).getByRole('button', { name: 'Non exposé' }))
    expect(bodyRows().map((r) => cells(r)[1])).toEqual(['carts.py', 'Catalogue'])
    await userEvent.type(screen.getByRole('searchbox'), 'introuvable')
    expect(screen.getByText('Aucun contrat ne correspond aux filtres.')).toBeInTheDocument()
  })

  it('la recherche lit « & », « | », « ! » et les guillemets sur tous les champs (ticket 8e48b01c)', async () => {
    setup({ rows: ROWS() })
    await screen.findByText('Catalogue')
    const box = screen.getByRole('searchbox')
    const names = () => bodyRows().map((r) => cells(r)[1])
    await userEvent.type(box, 'boutique & !carts')
    expect(names()).toEqual(['orders.py'])
    await userEvent.clear(box)
    await userEvent.type(box, 'carts | graphql')
    expect(names()).toEqual(['carts.py', 'Catalogue'])
    await userEvent.clear(box)
    await userEvent.type(box, '(orders | catalog) & !librairie')
    expect(names()).toEqual(['orders.py'])
    // Sans opérateur : chaque mot, dans n'importe quel champ et n'importe quel ordre.
    await userEvent.clear(box)
    await userEvent.type(box, 'carts boutique')
    expect(names()).toEqual(['carts.py'])
    await userEvent.clear(box)
    await userEvent.type(box, '"shop/orders"')
    expect(names()).toEqual(['orders.py'])
    // Saisie en cours, mal formée : aucune erreur, l'opérateur en trop est ignoré.
    await userEvent.clear(box)
    await userEvent.type(box, 'catalog & (')
    expect(names()).toEqual(['Catalogue'])
    expect(box).toHaveAttribute('title', expect.stringContaining('a & b'))
  })

  it('sans « Contrats : lire », ni badge ni action ; sans « Contrats : modifier », pas d’action', async () => {
    setup({ caps: ['sources:read'], rows: ROWS([EXPOSED]) })
    await screen.findByText('Catalogue')
    expect(screen.queryByRole('columnheader', { name: 'Exposé' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Exposer…' })).not.toBeInTheDocument()
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
    setup({ caps: ['sources:read', 'contrats:read'], rows: ROWS([EXPOSED]) })
    expect(await screen.findByRole('link', { name: 'Exposé · CTR-COMMANDES' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Exposer…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ne plus exposer' })).not.toBeInTheDocument()
  })

  it('aucun contrat : un état vide clair', async () => {
    setup({ rows: [] })
    expect(
      await screen.findByText('Aucun contrat trouvé ni reconstruit depuis le code dans les sources de cet espace.'),
    ).toBeInTheDocument()
  })
})
