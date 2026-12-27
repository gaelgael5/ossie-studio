import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from './apiClient'
import type { ContratDetail } from './apiClient'
import { ContractDomainSection } from './contrats/ContractDomainSection'
import { ContractViewsSection } from './contrats/ContractViewsSection'
import { AgentConnectionsPage } from './pages/AgentConnectionsPage'
import { ApiKeysPage } from './pages/ApiKeysPage'
import { ConnectorsPage } from './pages/ConnectorsPage'
import { GovernanceClassificationsPage } from './pages/GovernanceClassificationsPage'
import { SecretsPage } from './pages/SecretsPage'
import { withSession } from './sessionStub'

// Cause C de l'epic « Ne jamais perdre une saisie » (ticket 133374a1) : des formulaires
// toujours affichés copiaient la lecture une seule fois, au montage. Un champ non touché
// doit suivre la relecture ; une saisie en cours doit y survivre (règle `useFormEdits`).
// Exemples inventés : une librairie.

vi.mock('./workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

type Call = { method: string; path: string; body?: string }
let calls: Call[] = []
let client: QueryClient

function serve(routes: (path: string, method: string) => unknown, session?: Record<string, unknown>) {
  calls = []
  const impl = (path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ method, path, body: init?.body as string | undefined })
    const body = path === '/api/session' && session ? { authenticated: true, ...session } : routes(path, method)
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body ?? {})) })
  }
  vi.stubGlobal('fetch', vi.fn(session ? impl : withSession(impl, undefined, true)))
}

function show(element: ReactElement) {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrap = (el: ReactElement) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>{el}</MemoryRouter>
    </QueryClientProvider>
  )
  const view = render(wrap(element))
  return { rerender: (el: ReactElement) => view.rerender(wrap(el)) }
}

/** Une relecture en arrière-plan : toutes les requêtes sont relues, rien n'est remonté. */
async function reread() {
  await act(() => client.invalidateQueries())
}

function sent(method: string, path: string): unknown {
  const call = [...calls].reverse().find((c) => c.method === method && c.path === path)
  return call?.body ? JSON.parse(call.body) : undefined
}

beforeEach(() => setCurrentWorkspace('s1', 'b1'))
afterEach(() => vi.unstubAllGlobals())

describe('Gouvernance, schéma de classification', () => {
  const BASE = '/api/spaces/s1/branches/b1/governance/classifications'
  let scheme: Record<string, unknown>
  beforeEach(() => {
    scheme = {
      id: 'diffusion', name: 'Confidentialité', description: 'Niveaux de diffusion', badge_prefix: '',
      multi_value: false, is_primary: true, display_order: 0, used_assets: 0, used_fields: 0, levels: [],
    }
    serve(
      (path) => {
        if (path === BASE) return { schemes: [scheme] }
        if (path === `${BASE}/invalid-values`) return { values: [] }
        return scheme
      },
      { capabilities: ['governance:read', 'governance:write'] },
    )
  })

  it('un champ non touché suit la relecture, et « Enregistrer » envoie la nouvelle valeur', async () => {
    const user = userEvent.setup()
    show(<GovernanceClassificationsPage />)
    await user.click(await screen.findByRole('button', { name: /Confidentialité/ }))
    expect(screen.getByLabelText('Description')).toHaveValue('Niveaux de diffusion')

    scheme = { ...scheme, description: 'Niveaux de diffusion des documents' }
    await reread()
    await waitFor(() => expect(screen.getByLabelText('Description')).toHaveValue('Niveaux de diffusion des documents'))

    await user.type(screen.getByLabelText('Préfixe de badge (ex. RGPD)'), 'CONF')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() =>
      expect(sent('PUT', `${BASE}/diffusion`)).toMatchObject({
        description: 'Niveaux de diffusion des documents',
        badge_prefix: 'CONF',
      }),
    )
  })

  it('une saisie en cours survit à une relecture', async () => {
    const user = userEvent.setup()
    show(<GovernanceClassificationsPage />)
    await user.click(await screen.findByRole('button', { name: /Confidentialité/ }))
    await user.type(screen.getByLabelText('Préfixe de badge (ex. RGPD)'), 'CONF')
    scheme = { ...scheme, description: 'Autre description' }
    await reread()
    await waitFor(() => expect(screen.getByLabelText('Description')).toHaveValue('Autre description'))
    expect(screen.getByLabelText('Préfixe de badge (ex. RGPD)')).toHaveValue('CONF')
  })
})

describe('Contrat, domaine', () => {
  const DOMAINS = [
    { slug: 'ventes', label: 'Ventes', contracts: 1 },
    { slug: 'logistique', label: 'Logistique', contracts: 1 },
    { slug: 'achats', label: 'Achats', contracts: 0 },
  ]
  const contract = (domain: string, name = 'Catalogue des livres') =>
    ({
      key: 'CTR-LIV', name, format: 'openapi', domain, path: `contrats/${domain}.ctr-liv.contrat.yaml`,
      versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
      tags: [], tag_vocabulary: [], owner: null, versions: [], document_list: [], operations: [], flows: [],
    }) as unknown as ContratDetail
  const section = (c: ContratDetail) => <ContractDomainSection spaceId="s1" branchId="b1" contract={c} editable />

  beforeEach(() => serve((path) => (path.endsWith('/contrats') ? { contrats: [], domains: DOMAINS } : {})))

  it('un déplacement fait ailleurs est montré, sans proposer « Enregistrer »', async () => {
    const view = show(section(contract('ventes')))
    const select = await screen.findByRole('combobox', { name: 'Domaine' })
    await screen.findByRole('option', { name: 'Logistique' })
    expect(select).toHaveValue('ventes')
    view.rerender(section(contract('logistique')))
    expect(select).toHaveValue('logistique')
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  it('un choix en cours survit à une relecture', async () => {
    const user = userEvent.setup()
    const view = show(section(contract('ventes')))
    const select = await screen.findByRole('combobox', { name: 'Domaine' })
    await screen.findByRole('option', { name: 'Achats' })
    await user.selectOptions(select, 'achats')
    view.rerender(section(contract('ventes', 'Catalogue des livres anciens')))
    expect(select).toHaveValue('achats')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeInTheDocument()
  })
})

describe('Contrat, vues (renommer)', () => {
  const VIEWS = '/api/spaces/s1/branches/b1/contrats-vues'
  let label = 'Passerelle'
  beforeEach(() => {
    label = 'Passerelle'
    serve((path) => (path === VIEWS ? { views: [{ key: 'passerelle', label, format: 'openapi', uses: [] }], state: null } : {}), {
      capabilities: [],
      is_admin: true,
    })
  })

  it('« Renommer » part du libellé de la dernière lecture', async () => {
    const user = userEvent.setup()
    show(<ContractViewsSection />)
    await screen.findByText('Passerelle')
    label = 'Passerelle publique'
    await reread()
    await screen.findByText('Passerelle publique')
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    expect(screen.getByLabelText('Nom de la vue', { selector: 'td input' })).toHaveValue('Passerelle publique')
  })

  it('un renommage en cours survit à une relecture', async () => {
    const user = userEvent.setup()
    show(<ContractViewsSection />)
    await screen.findByText('Passerelle')
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    const input = screen.getByLabelText('Nom de la vue', { selector: 'td input' })
    await user.clear(input)
    await user.type(input, 'Vitrine')
    label = 'Passerelle publique'
    await reread()
    await waitFor(() => expect(calls.filter((c) => c.path === VIEWS).length).toBeGreaterThan(1))
    expect(screen.getByLabelText('Nom de la vue', { selector: 'td input' })).toHaveValue('Vitrine')
  })
})

describe('Connecteurs OIDC : revendications et consigne de connexion', () => {
  let connector: Record<string, unknown>
  beforeEach(() => {
    connector = {
      id: 'o1', label: 'Annuaire Acme', slug: 'acme', issuer: 'https://id.example.com', accounts: 0,
      client_secret_slug: 'acme-secret', roles_claim: 'roles', mappings: [], team_claim: 'groups', teams: [],
      email_domains: ['acme.example.com'], login_prompt: 'Continuez avec Acme',
    }
    serve((path) => {
      if (path === '/api/oidc/connectors') return { connectors: [connector], callback_url: 'https://ossie.example.org/cb', default_scopes: 'openid' }
      if (path === '/api/profiles') return { profiles: [], catalog: [] }
      return {}
    })
  })

  it('les trois champs non touchés suivent la relecture', async () => {
    show(<ConnectorsPage />)
    expect(await screen.findByLabelText(/Chemin du claim des rôles/)).toHaveValue('roles')
    connector = { ...connector, roles_claim: 'realm_access.roles', team_claim: 'department', login_prompt: 'Entrez par Acme' }
    await reread()
    await waitFor(() => expect(screen.getByLabelText(/Chemin du claim des rôles/)).toHaveValue('realm_access.roles'))
    expect(screen.getByLabelText(/Chemin du claim de l’équipe/)).toHaveValue('department')
    expect(screen.getByLabelText('Phrase sur l’écran de connexion')).toHaveValue('Entrez par Acme')
  })

  it('une saisie en cours survit à une relecture ; la consigne part avec les domaines relus', async () => {
    const user = userEvent.setup()
    show(<ConnectorsPage />)
    const prompt = await screen.findByLabelText('Phrase sur l’écran de connexion')
    await user.clear(prompt)
    await user.type(prompt, 'Bienvenue')
    connector = { ...connector, email_domains: ['globex.example.com'] }
    await reread()
    await waitFor(() => expect(screen.getByLabelText("Domaines d'email attendus")).toHaveValue('@globex.example.com'))
    expect(prompt).toHaveValue('Bienvenue')
    const form = prompt.closest('form') as HTMLFormElement
    await user.click(within(form).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method !== 'GET' && c.body?.includes('Bienvenue'))).toBe(true))
    const body = calls.find((c) => c.method !== 'GET' && c.body?.includes('Bienvenue'))?.body ?? ''
    expect(body).toContain('globex.example.com')
  })
})

describe('Secrets, libellé', () => {
  let label = 'Jeton CI'
  beforeEach(() => {
    label = 'Jeton CI'
    serve((path, method) =>
      method === 'GET' && path.startsWith('/api/secrets')
        ? {
            secrets: [{ slug: 'gh-ci', label, category: 'github', updated_at: '2026-01-01T00:00:00Z', used_by: 0 }],
            categories: { github: 'GitHub' },
            category_inputs: { github: 'masked' },
          }
        : {},
    )
  })

  it('le libellé non touché suit la relecture ; une saisie en cours y survit', async () => {
    const user = userEvent.setup()
    show(<SecretsPage />)
    const input = await screen.findByLabelText('Libellé', { selector: 'td input' })
    expect(input).toHaveValue('Jeton CI')
    label = 'Jeton de la chaîne CI'
    await reread()
    await waitFor(() => expect(input).toHaveValue('Jeton de la chaîne CI'))

    await user.clear(input)
    await user.type(input, 'Jeton forge')
    label = 'Jeton encore renommé'
    await reread()
    await waitFor(() => expect(calls.filter((c) => c.path.startsWith('/api/secrets')).length).toBeGreaterThan(2))
    expect(input).toHaveValue('Jeton forge')
  })
})

describe('Clés d’API et connexions d’agent, profil', () => {
  it('clé d’API : un profil changé ailleurs est montré sans « Appliquer » ; un choix en cours survit', async () => {
    let profile = { id: 'p-lecture', name: 'Lecture' }
    const key = () => ({
      id: 'k1', label: 'Agent de la librairie', prefix: 'osk_abcdefgh', agent_profile: profile, state: 'active',
      created_at: '2026-11-22T10:00:00Z', created_by: 'lea@example.org', revoked_at: null, revoked_by: null, last_used_at: null,
    })
    serve((path) => {
      if (path === '/api/api-keys') return { keys: [key()] }
      if (path === '/api/api-keys/options')
        return {
          endpoint: 'https://ossie.example.org/mcp', endpoint_configured: true,
          agent_profiles: [
            { id: 'p-lecture', name: 'Lecture', description: '', primitives: [], grantable: true, beyond: [] },
            { id: 'p-tri', name: 'Tri', description: '', primitives: [], grantable: true, beyond: [] },
            { id: 'p-vide', name: 'Vide', description: '', primitives: [], grantable: true, beyond: [] },
          ],
        }
      return {}
    })
    const user = userEvent.setup()
    show(<ApiKeysPage />)
    await screen.findByText('Agent de la librairie')
    await screen.findByRole('option', { name: 'Tri' })
    profile = { id: 'p-tri', name: 'Tri' }
    await reread()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Profil agent' })).toHaveValue('p-tri'))
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeDisabled()

    await user.selectOptions(screen.getByRole('combobox', { name: 'Profil agent' }), 'p-vide')
    profile = { id: 'p-lecture', name: 'Lecture' }
    await reread()
    await waitFor(() => expect(calls.filter((c) => c.path === '/api/api-keys').length).toBeGreaterThan(2))
    expect(screen.getByRole('combobox', { name: 'Profil agent' })).toHaveValue('p-vide')
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeEnabled()
  })

  it('connexion d’agent : un profil changé ailleurs est montré sans « Appliquer » ; un choix en cours survit', async () => {
    let profile = { id: 'p-lecture', name: 'Lecture' }
    const PROFILES = [
      { id: 'p-lecture', name: 'Lecture', description: '', granted: [], withheld: [] },
      { id: 'p-tri', name: 'Tri', description: '', granted: [], withheld: [] },
      { id: 'p-vide', name: 'Vide', description: '', granted: [], withheld: [] },
    ]
    serve((path) =>
      path === '/api/agent-connections'
        ? {
            connections: [
              {
                id: 'c1', client: { id: 'agent-1', name: 'Agent de la librairie' }, agent_profile: profile,
                user: 'lea@example.org', state: 'active', created_at: '2026-11-22T10:00:00Z',
                updated_at: '2026-11-22T10:00:00Z', last_used_at: null, revoked_at: null,
              },
            ],
            agent_profiles: PROFILES,
          }
        : {},
    )
    const user = userEvent.setup()
    show(<AgentConnectionsPage canSeeAll={false} canRevokeAll={false} />)
    await screen.findByText('Agent de la librairie')
    profile = { id: 'p-tri', name: 'Tri' }
    await reread()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Profil agent' })).toHaveValue('p-tri'))
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeDisabled()

    await user.selectOptions(screen.getByRole('combobox', { name: 'Profil agent' }), 'p-vide')
    profile = { id: 'p-lecture', name: 'Lecture' }
    await reread()
    await waitFor(() => expect(calls.filter((c) => c.path === '/api/agent-connections').length).toBeGreaterThan(2))
    expect(screen.getByRole('combobox', { name: 'Profil agent' })).toHaveValue('p-vide')
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeEnabled()
  })
})
