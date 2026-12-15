import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { SettingsPage } from '../pages/SettingsPage'
import { ContractViewsSection } from './ContractViewsSection'
import { ContratPage } from './ContratPage'
import { ExposurePanel } from './Exposure'

// Vues d'une version de contrat (ticket 9cfc2116, Gael, 15/12/2026) : déclarées dans les
// Réglages par un administrateur, choisies à l'exposition, corrigées sur la fiche, montrées
// en badge dans la liste des versions. Exemples inventés : une librairie, la vue « Passerelle ».

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const SPACE = '/api/spaces/s1/branches/b1'
const BASE = `${SPACE}/contrats`
const GATEWAY = { key: 'passerelle', label: 'Passerelle', format: 'openapi' }

type Call = [string, RequestInit | undefined]

function serve(routes: (url: string, init?: RequestInit) => unknown, session: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const body = url === '/api/session' ? { authenticated: true, ...session } : routes(url, init)
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body ?? {})) })
    }),
  )
}

function calls(): Call[] {
  return (fetch as unknown as { mock: { calls: Call[] } }).mock.calls
}

function show(element: ReactElement, entry = '/') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/contrats/:key" element={element} />
          <Route path="*" element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Réglages › Vues des contrats', () => {
  it('la vignette n’est montrée qu’aux administrateurs', async () => {
    serve(() => ({}), { capabilities: ['settings:read', 'contrats:read', 'contrats:write'], is_admin: false })
    show(<SettingsPage />)
    await screen.findByRole('link', { name: /^Paramètres/ })
    expect(screen.queryByRole('link', { name: /^Vues des contrats/ })).not.toBeInTheDocument()
  })

  it('un administrateur voit la vignette, ouverte en place', async () => {
    serve(() => ({}), { capabilities: ['settings:read'], is_admin: true })
    show(<SettingsPage />)
    expect(await screen.findByRole('link', { name: /^Vues des contrats/ })).toHaveAttribute(
      'href',
      '/reglages?section=vues-contrats',
    )
  })

  it('ajouter une vue en choisissant son format et son nom', async () => {
    serve(() => ({ views: [], state: null }), { capabilities: [], is_admin: true })
    show(<ContractViewsSection />)
    expect(await screen.findByText('Aucune vue déclarée.')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Format'), 'graphql')
    await userEvent.type(screen.getByLabelText('Nom de la vue'), 'Passerelle')
    await userEvent.click(screen.getByRole('button', { name: '+ Nouvelle vue' }))
    await waitFor(() => {
      const [, init] = calls().find(([u, i]) => u === `${SPACE}/contrats-vues` && i?.method === 'POST') ?? []
      expect(JSON.parse(String(init?.body))).toEqual({ format: 'graphql', label: 'Passerelle' })
    })
  })

  it('retirer une vue portée par des versions : la fenêtre les nomme', async () => {
    const used = {
      ...GATEWAY,
      uses: [{ contract_key: 'CTR-COMMANDES', contract_name: 'Commandes', version: '1.0' }],
    }
    serve(() => ({ views: [used, { key: 'interne', label: 'Interne', format: 'graphql', uses: [] }], state: null }), {
      capabilities: [],
      is_admin: true,
    })
    show(<ContractViewsSection />)
    const table = await screen.findByRole('table', { name: 'Vues des contrats' })
    // Liste filtrable par format.
    await userEvent.click(screen.getByRole('button', { name: 'GraphQL' }))
    expect(within(table).queryByText('Passerelle')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'OpenAPI' }))
    const row = within(screen.getByRole('table', { name: 'Vues des contrats' })).getByText('Passerelle').closest('tr')!
    await userEvent.click(within(row).getByRole('button', { name: 'Retirer' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Retirer la vue « Passerelle »' })
    expect(dialog).toHaveTextContent('contrat Commandes (CTR-COMMANDES), version 1.0')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer la vue' }))
    await waitFor(() =>
      expect(calls().some(([u, i]) => u === `${SPACE}/contrats-vues/openapi/passerelle` && i?.method === 'DELETE')).toBe(true),
    )
  })
})

describe('Exposer avec une vue', () => {
  it('le champ « Vue » liste les vues du format, « Aucune » par défaut, et part avec l’exposition', async () => {
    serve(
      (url) => {
        if (url.startsWith(`${BASE}/expositions`)) return { exposures: [] }
        if (url.startsWith(`${BASE}/exposer/nom-propose`)) {
          const view = new URL(url, 'http://x').searchParams.get('view')
          return { name: view ? '1.0' : 'v2', format: 'openapi', views: [GATEWAY] }
        }
        if (url === BASE) return { contracts: [], problems: [], formats: [], domains: [{ slug: 'ventes', label: 'Ventes', contracts: 0 }] }
        return {}
      },
      { capabilities: ['contrats:read', 'contrats:write'] },
    )
    show(
      <ExposurePanel
        spaceId="s1"
        branchId="b1"
        source="librairie"
        path="passerelle/commandes.yaml"
        target={{ kind: 'version', format: 'openapi', title: 'Commandes' }}
      />,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    const view = await within(dialog).findByRole('combobox', { name: 'Vue' })
    expect(view).toHaveValue('')
    expect(within(view).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucune', 'Passerelle'])
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v2'))
    // La version prise s'entend avec la vue : la proposition est relue.
    await userEvent.selectOptions(view, 'passerelle')
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('1.0'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => {
      const [, init] = calls().find(([u, i]) => u === `${BASE}/exposer` && i?.method === 'POST') ?? []
      expect(JSON.parse(String(init?.body))).toMatchObject({ version: '1.0', view: 'passerelle' })
    })
  })
})

describe('Fiche du contrat : badge et correction de la vue', () => {
  const version = (name: string, extra: Record<string, unknown> = {}) => ({
    name,
    version: '1.0',
    view: '',
    view_label: '',
    origin: 'raw',
    file: '',
    source: 'librairie',
    path: 'api/commandes.yaml',
    available: false,
    problems: [],
    ...extra,
  })
  const DETAIL = {
    key: 'CTR-COMMANDES', name: 'Commandes', format: 'openapi', path: 'contrats/ventes.ctr-commandes.contrat.yaml',
    versions_deposited: 0, versions_raw: 2, versions_signaled: 0, documents: 0, problems: [],
    operations: [], flows: [], flow_count: 0, tags: [], tag_vocabulary: [], document_list: [],
    views: [GATEWAY, { key: 'interne', label: 'Interne', format: 'openapi' }],
    versions: [
      version('1.0'),
      version('1.0@passerelle', { view: 'passerelle', view_label: 'Passerelle', path: 'passerelle/commandes.yaml' }),
    ],
  }

  it('badge sur la version qui a une vue, aucun sur l’autre ; la vue se change', async () => {
    serve(() => DETAIL, { capabilities: ['contrats:read', 'contrats:write'] })
    show(<ContratPage />, '/contrats/CTR-COMMANDES')
    const table = await screen.findByRole('table')
    const [, plain, viewed] = within(table).getAllByRole('row')
    expect(within(viewed).getByTitle('Vue de cette version')).toHaveTextContent('Passerelle')
    expect(within(plain).queryByTitle('Vue de cette version')).not.toBeInTheDocument()
    await userEvent.click(within(viewed).getByRole('button', { name: 'Vue…' }))
    await userEvent.selectOptions(within(viewed).getByRole('combobox', { name: 'Vue de la version 1.0' }), 'interne')
    await userEvent.click(within(viewed).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => {
      const [, init] =
        calls().find(([u, i]) => u === `${BASE}/CTR-COMMANDES/versions/1.0%40passerelle/vue` && i?.method === 'PUT') ?? []
      expect(JSON.parse(String(init?.body))).toEqual({ view: 'interne' })
    })
  })
})
