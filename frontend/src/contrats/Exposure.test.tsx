import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ExposurePanel } from './Exposure'

// « Exposer » depuis l'explorateur raw (ticket 072448de) : badges visibles avec la
// lecture, actions avec « Contrats : modifier » ; un contrat d'un autre format n'est
// pas proposé.

const BASE = '/api/spaces/s1/branches/b1/contrats'

function contract(key: string, name: string, format: string, domain = 'ventes') {
  return {
    key,
    name,
    format,
    domain,
    path: `contrats/${key.toLowerCase()}/contrat.yaml`,
    versions_deposited: 0,
    versions_raw: 0,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
  }
}

const EXPOSURES = [
  {
    source: 'depot',
    path: 'api/v2/openapi.yaml',
    kind: 'version',
    contract_key: 'CTR-COMMANDES',
    contract_name: 'API Commandes',
    format: 'openapi',
    item: 'v2',
  },
]

function setup(target: Parameters<typeof ExposurePanel>[0]['target'], path: string, capabilities = ['contrats:read', 'contrats:write']) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path: url, body: init?.body as string | undefined })
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities }
      else if (url.startsWith(`${BASE}/expositions`)) body = { exposures: EXPOSURES }
      else if (url.startsWith(`${BASE}/exposer/nom-propose`)) body = { name: 'v3', format: 'openapi' }
      else if (url === BASE && method === 'GET') {
        body = {
          contracts: [
            contract('CTR-COMMANDES', 'API Commandes', 'openapi'),
            contract('CTR-SOAP', 'Service SOAP', 'wsdl'),
            contract('CTR-STOCKS', 'API Stocks', 'openapi', 'logistique'),
          ],
          problems: [],
          formats: [],
          domains: [
            { slug: 'logistique', label: 'Logistique', contracts: 1 },
            { slug: 'ventes', label: 'Ventes', contracts: 2 },
          ],
        }
      } else if (url.startsWith(`${BASE}/CTR-`) && method === 'GET') {
        body = { ...contract('CTR-COMMANDES', 'API Commandes', 'openapi'), versions: [{ name: 'v2', origin: 'raw' }], document_list: [] }
      } else body = { ...contract('CTR-COMMANDES', 'API Commandes', 'openapi'), versions: [], document_list: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ExposurePanel spaceId="s1" branchId="b1" source="depot" path={path} target={target} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer depuis l’explorateur raw (ticket 072448de)', () => {
  it('un contrat exposé porte son badge, lien vers le contrat, et « Ne plus exposer »', async () => {
    const calls = setup({ kind: 'version', format: 'openapi' }, 'api/v2/openapi.yaml')
    const badge = await screen.findByRole('link', { name: 'Exposé · CTR-COMMANDES' })
    expect(badge).toHaveAttribute('href', '/contrats/CTR-COMMANDES')
    // Déjà la version d'un contrat : plus de « Exposer… » (pas de contrat en double).
    expect(screen.queryByRole('button', { name: 'Exposer…' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ne plus exposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    expect(calls.find((c) => c.method === 'DELETE')!.path).toBe(`${BASE}/CTR-COMMANDES/versions/v2`)
  })

  it('« Exposer… » fait choisir le domaine d’abord, puis ne propose que ses contrats du même format', async () => {
    const calls = setup({ kind: 'version', format: 'openapi' }, 'api/v3/openapi.yaml')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    // Avant le domaine : ni contrat, ni version, et « Exposer » grisé (Gael, 07/12/2026).
    const domain = await within(dialog).findByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(4))
    expect(within(dialog).queryByLabelText('Contrat')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Exposer' })).toBeDisabled()
    await userEvent.selectOptions(domain, 'ventes')
    // Par défaut, un nouveau contrat (07/12/2026) : le contrat existant se choisit.
    expect(within(dialog).getByRole('button', { name: 'Un nouveau contrat' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(dialog).queryByLabelText('Contrat')).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un contrat existant' }))
    const choice = await within(dialog).findByLabelText('Contrat')
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual(['API Commandes (CTR-COMMANDES)'])
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v3'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')!
    expect(post.path).toBe(`${BASE}/exposer`)
    expect(JSON.parse(post.body!)).toEqual({
      key: 'CTR-COMMANDES',
      name: '',
      create: false,
      version: 'v3',
      source: 'depot',
      path: 'api/v3/openapi.yaml',
    })
  })

  // Ticket c43ce3e4 : le mode « existant » survivait au changement de domaine et visait
  // d'office le premier contrat du nouveau domaine.
  it('changer de domaine après « Un contrat existant » revient à « Un nouveau contrat »', async () => {
    setup({ kind: 'version', format: 'openapi', title: 'API Commandes v3' }, 'api/v3/openapi.yaml')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    const domain = await within(dialog).findByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(4))
    await userEvent.selectOptions(domain, 'ventes')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un contrat existant' }))
    expect(await within(dialog).findByLabelText('Contrat')).toBeInTheDocument()
    await userEvent.selectOptions(domain, 'logistique')
    expect(within(dialog).getByRole('button', { name: 'Un nouveau contrat' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(dialog).queryByLabelText('Contrat')).not.toBeInTheDocument()
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('API Commandes v3')
    // Retour au premier domaine : nouveau contrat aussi.
    await userEvent.selectOptions(domain, 'ventes')
    expect(within(dialog).getByRole('button', { name: 'Un nouveau contrat' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(dialog).queryByLabelText('Contrat')).not.toBeInTheDocument()
  })

  it('un contrat GraphQL sans contrat de son format : seulement « nouveau contrat »', async () => {
    setup({ kind: 'version', format: 'graphql' }, 'api/schema.graphql')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    const domain = await within(dialog).findByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(4))
    await userEvent.selectOptions(domain, 'ventes')
    expect(await within(dialog).findByText('Aucun contrat de ce format dans ce domaine : créez-en un.')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Nom')).toBeInTheDocument()
  })

  it('un domaine sans contrat du format : nouveau contrat rangé dans ce domaine', async () => {
    const calls = setup({ kind: 'version', format: 'wsdl', title: 'Service Stocks' }, 'api/stocks.wsdl')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    const domain = await within(dialog).findByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(4))
    // Le contrat WSDL existe, mais dans « ventes » : pas proposé dans « logistique ».
    await userEvent.selectOptions(domain, 'logistique')
    expect(await within(dialog).findByText('Aucun contrat de ce format dans ce domaine : créez-en un.')).toBeInTheDocument()
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).not.toHaveValue(''))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = JSON.parse(calls.find((c) => c.method === 'POST')!.body!) as { create: boolean; domain: string }
    expect([post.create, post.domain]).toEqual([true, 'logistique'])
  })

  it('nouveau contrat : nommé d’après le titre du contrat collecté, clé déduite', async () => {
    const calls = setup({ kind: 'version', format: 'graphql', title: 'API Articles' }, 'api/schema.graphql')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer ce contrat' })
    // Le domaine est obligatoire (07/12/2026) : ici un domaine neuf, saisi.
    const domain = await within(dialog).findByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(4))
    await userEvent.selectOptions(domain, '+ Nouveau domaine…')
    expect(within(dialog).getByRole('button', { name: 'Exposer' })).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText('Libellé du domaine'), 'Livraison')
    expect(await within(dialog).findByLabelText('Nom')).toHaveValue('API Articles')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('CTR-API-ARTICLES')
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).not.toHaveValue(''))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = JSON.parse(calls.find((c) => c.method === 'POST')!.body!) as { key: string; name: string; create: boolean; domain: string }
    // Le libellé tel que saisi : le serveur le slugifie et le garde pour un domaine neuf.
    expect([post.key, post.name, post.create, post.domain]).toEqual(['CTR-API-ARTICLES', 'API Articles', true, 'Livraison'])
  })

  it('exposer un document à côté d’un contrat', async () => {
    const calls = setup({ kind: 'document', title: 'README du dépôt' }, 'docs/README.md')
    await userEvent.click(await screen.findByRole('button', { name: 'Exposer à côté d’un contrat…' }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer à côté d’un contrat' })
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('readme')
    expect(within(dialog).getByLabelText('Sujet')).toHaveValue('README du dépôt')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')!
    expect(post.path).toBe(`${BASE}/CTR-COMMANDES/documents`)
    expect(JSON.parse(post.body!)).toEqual({ key: 'readme', subject: 'README du dépôt', version: '', source: 'depot', path: 'docs/README.md' })
  })

  it('sans « Contrats : modifier » : badges visibles, actions absentes', async () => {
    setup({ kind: 'version', format: 'openapi' }, 'api/v2/openapi.yaml', ['contrats:read'])
    expect(await screen.findByRole('link', { name: 'Exposé · CTR-COMMANDES' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ne plus exposer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Exposer…' })).not.toBeInTheDocument()
  })
})
