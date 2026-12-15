import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { RawContractPage } from './RawContractPage'

// Ticket a3007ecb (Gael, 15/12/2026 : « les rendre exposables ») : un contrat reconstruit
// depuis le code s'expose depuis l'explorateur raw comme un contrat trouvé, désigné par
// son fichier dans raw.

const BASE = '/api/spaces/s1/branches/b1'
const CODE = 'orders-controller.code.openapi.yaml'

const DETAIL = {
  path: CODE,
  source: 'src/Shop/OrdersController.cs',
  title: 'OrdersController',
  version: '',
  operations: 1,
  format: 'openapi',
  origin: 'code',
  module: '',
  module_title: '',
  scope: 'class',
  yaml: 'openapi: 3.1.0\n',
  readable: null,
}

function setup() {
  const exposures: unknown[] = []
  const posts: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'contrats:write'] }
      else if (url.startsWith(`${BASE}/raw-explorer/boutique/contract`)) body = DETAIL
      else if (url.startsWith(`${BASE}/contrats/expositions`)) body = { exposures }
      else if (url.startsWith(`${BASE}/contrats/exposer/nom-propose`)) body = { name: 'v1', format: 'openapi' }
      else if (url === `${BASE}/contrats/exposer` && method === 'POST') {
        posts.push(init?.body as string)
        exposures.push({
          source: 'boutique',
          path: CODE,
          kind: 'version',
          contract_key: 'CTR-COMMANDES',
          contract_name: 'Commandes',
          format: 'openapi',
          item: 'v1',
        })
        body = { key: 'CTR-COMMANDES', versions: [] }
      } else if (url === `${BASE}/contrats`) {
        body = { contracts: [], problems: [], formats: [], domains: [{ slug: 'ventes', label: 'Ventes', contracts: 0 }] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <RawContractPage spaceId="s1" branchId="b1" slug="boutique" path={CODE} onBack={vi.fn()} onOpenObject={vi.fn()} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return posts
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer un contrat reconstruit depuis le code (ticket a3007ecb)', () => {
  it('montre « Exposer… », puis le badge après exposition', async () => {
    const posts = setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v1'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    expect(await screen.findByRole('link', { name: 'Exposé · CTR-COMMANDES' })).toBeInTheDocument()
    // Désigné par son fichier dans raw, pas par le fichier de sa classe.
    expect(JSON.parse(posts[0]!)).toMatchObject({ source: 'boutique', path: CODE, create: true, domain: 'ventes' })
  })
})
