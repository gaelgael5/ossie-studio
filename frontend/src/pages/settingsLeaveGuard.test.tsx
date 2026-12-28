import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { RouterProvider, createMemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ExportThemePage } from './ExportThemePage'
import { ParametersPage } from './ParametersPage'
import { ParsingPluginsPage } from './ParsingPluginsPage'
import { MailServerPage } from './MailServerPage'
import { CompanionsPage } from './CompanionsPage'
import { CompanionPersonalizationPage } from './CompanionPersonalizationPage'

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») sur les réglages et
// l'administration des compagnons : une saisie non enregistrée pose la question à la sortie
// de la page ; « Enregistrer et quitter » refusé par le serveur laisse sur l'écran, saisie
// intacte et erreur visible ; « Quitter sans enregistrer » s'en va. Un panneau qui se ferme
// (« Annuler ») avec une saisie en cours pose la même question.

type Out = [number, unknown]
type Handler = (path: string, method: string, body: unknown) => Out | undefined

const WRITE_REFUSED: Out = [500, { error: 'internal' }]
const TITLE = 'Modifications non enregistrées'

function reply([status, out]: Out) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

/** Un faux serveur : `handler` répond, sinon `{}`. Les écritures sont refusées par défaut. */
function serve(handler: Handler, capabilities: string[], admin = false) {
  const calls: { path: string; method: string; body?: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ path, method, body })
      if (path === '/api/session')
        return reply([200, { authenticated: true, user: { email: 'a@example.com' }, capabilities, is_admin: admin }])
      return reply(handler(path, method, body) ?? (method === 'GET' ? [200, {}] : WRITE_REFUSED))
    }),
  )
  return calls
}

function mount(page: ReactNode) {
  const router = createMemoryRouter(
    [
      { path: '/ici', element: page },
      { path: '/ailleurs', element: <p>Ailleurs</p> },
    ],
    { initialEntries: ['/ici'] },
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

async function leave(router: ReturnType<typeof createMemoryRouter>) {
  await act(async () => {
    void router.navigate('/ailleurs')
  })
}

/**
 * La saisie est faite : quitter pose la question et nomme `labels` ; « Enregistrer et quitter »
 * refusé laisse sur l'écran (`intact` le vérifie) avec l'erreur ; « Quitter sans enregistrer »
 * s'en va.
 */
async function expectGuarded(router: ReturnType<typeof createMemoryRouter>, labels: string[], intact: () => void) {
  const user = userEvent.setup()
  await leave(router)
  const dialog = await screen.findByRole('dialog', { name: TITLE })
  for (const label of labels) expect(within(dialog).getByText(label)).toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: TITLE })).not.toBeInTheDocument())
  expect(screen.queryByText('Ailleurs')).not.toBeInTheDocument()
  expect((await screen.findAllByRole('alert')).length).toBeGreaterThan(0)
  intact()
  await leave(router)
  await user.click(within(await screen.findByRole('dialog', { name: TITLE })).getByRole('button', { name: 'Quitter sans enregistrer' }))
  expect(await screen.findByText('Ailleurs')).toBeInTheDocument()
}

/** Sans saisie : on quitte sans question. */
async function expectFree(router: ReturnType<typeof createMemoryRouter>) {
  await leave(router)
  expect(await screen.findByText('Ailleurs')).toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: TITLE })).not.toBeInTheDocument()
}

afterEach(() => vi.unstubAllGlobals())

describe('Couleurs des exports', () => {
  const COLORS = { node_fill: '#ffffff', layer_application: '#0072b2' }
  const handler: Handler = (path, method) =>
    path === '/api/settings/export-theme/mermaid' && method === 'GET'
      ? [200, { colors: COLORS, defaults: COLORS, changed: [] }]
      : undefined

  it('une couleur changée pose la question à la sortie', async () => {
    serve(handler, ['settings:read', 'settings:write'])
    const router = mount(<ExportThemePage />)
    const app = await screen.findByLabelText('Application')
    fireEvent.input(app, { target: { value: '#123456' } })
    await expectGuarded(router, ['Couleurs des exports'], () => expect(screen.getByLabelText('Application')).toHaveValue('#123456'))
  })

  it('une couleur remise à sa valeur ne retient pas', async () => {
    serve(handler, ['settings:read', 'settings:write'])
    const router = mount(<ExportThemePage />)
    const app = await screen.findByLabelText('Application')
    fireEvent.input(app, { target: { value: '#123456' } })
    fireEvent.input(app, { target: { value: '#0072b2' } })
    await expectFree(router)
  })
})

describe('Paramètres', () => {
  const handler: Handler = (path, method) => {
    if (method !== 'GET') return undefined
    if (path === '/api/settings')
      return [
        200,
        {
          settings: [
            { key: 'max_upload', value: 1024 * 1024, default: 1024 * 1024, minimum: 1024, maximum: 1024 ** 3, source: 'config', updated_at: null, updated_by: null, unit: 'bytes' },
          ],
        },
      ]
    if (path === '/api/public-url')
      return [200, { public_url: '', public_url_effective: '', public_url_source: 'none', public_url_configured: '' }]
    if (path === '/api/import-api-hosts') return [200, { hosts: [] }]
    if (path === '/api/app-title') return [200, { title: '' }]
    return undefined
  }

  it('chaque ligne modifiée est nommée dans la question', async () => {
    serve(handler, ['settings:read', 'settings:write'])
    const router = mount(<ParametersPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Nom de l’application'), 'Librairie Acme')
    await user.type(screen.getByLabelText('Adresses internes des imports par API'), 'api.example.com')
    await expectGuarded(router, ['Nom de l’application', 'Adresses internes des imports par API'], () => {
      expect(screen.getByLabelText('Nom de l’application')).toHaveValue('Librairie Acme')
      expect(screen.getByLabelText('Adresses internes des imports par API')).toHaveValue('api.example.com')
    })
  })

  it('sans droit de modifier, rien ne retient', async () => {
    serve(handler, ['settings:read'])
    const router = mount(<ParametersPage />)
    const user = userEvent.setup()
    // Le champ est en lecture seule : la frappe n'y change rien.
    await user.type(await screen.findByLabelText('Nom de l’application'), 'Librairie Acme')
    await expectFree(router)
  })
})

describe('Plugins de parsing', () => {
  it('un paramètre modifié pose la question à la sortie', async () => {
    serve(
      (path, method) =>
        path === '/api/parsing/plugins' && method === 'GET'
          ? [
              200,
              {
                plugins: [
                  {
                    id: 'csv',
                    label: 'Lecteur CSV',
                    version: '1.0',
                    cible: 'dataset',
                    globs: ['*.csv'],
                    parametres: [{ slug: 'sep', label: 'Séparateur', doc: '', type: 'string', default: ';', value: ';' }],
                  },
                ],
              },
            ]
          : undefined,
      [],
    )
    const router = mount(<ParsingPluginsPage />)
    const user = userEvent.setup()
    const field = await screen.findByLabelText('Séparateur')
    await user.clear(field)
    await user.type(field, ',')
    await expectGuarded(router, ['Lecteur CSV · Séparateur'], () => expect(screen.getByLabelText('Séparateur')).toHaveValue(','))
  })
})

describe('Serveur de mail', () => {
  const SERVER = {
    enabled: false,
    url: '',
    secret_slug: null,
    from_email: '',
    from_name: '',
    secrets: [],
    templates: { expected: 0, synced: [] },
  }
  const handler: Handler = (path, method) => {
    if (method !== 'GET') return undefined
    if (path === '/api/mail/server') return [200, SERVER]
    if (path === '/api/mail/templates') return [200, { messages: [] }]
    return undefined
  }

  it('la connexion modifiée pose la question à la sortie', async () => {
    serve(handler, ['settings:read', 'settings:write'], true)
    const router = mount(<MailServerPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://mail.example.com')
    await expectGuarded(router, ['Connexion à Listmonk'], () =>
      expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://mail.example.com'),
    )
  })

  it('sans être administrateur, rien ne retient', async () => {
    serve(handler, ['settings:read', 'settings:write'], false)
    const router = mount(<MailServerPage />)
    expect(await screen.findByLabelText('Adresse de Listmonk')).toBeDisabled()
    await expectFree(router)
  })
})

describe('Compagnons', () => {
  const COMPANIONS = {
    companions: [
      {
        id: 'assistant',
        label: 'Assistant Acme',
        app_requires: [],
        accepted: true,
        client_id: '',
        secret_slug: null,
        missing: [],
        callback_url: '',
        turn_idle_minutes: 10,
        queue_max: 3,
      },
    ],
    secrets: [],
    secret_category: 'oauth',
    turn_bounds: { turn_idle_minutes: { min: 1, max: 60, default: 10 }, queue_max: { min: 1, max: 10, default: 3 } },
  }
  const CONNECTION = {
    id: 'c1',
    label: 'Passerelle Globex',
    protocol: 'openai',
    base_url: 'https://llm.example.com/v1',
    has_key: false,
    personal_keys: false,
    models: [],
    identity_header: '',
    portal_url: '',
    created_at: '2026-12-07T09:00:00+00:00',
    updated_at: '2026-12-07T09:00:00+00:00',
  }
  const ROLE = {
    id: 'r1',
    label: 'Libraire',
    description: 'Conseille les lecteurs',
    instructions: 'Tu conseilles.',
    users: 0,
    created_at: '2026-12-04T09:00:00+00:00',
    updated_at: '2026-12-04T09:00:00+00:00',
  }
  const SKILL = {
    id: 's1',
    name: 'resume',
    description: 'Résume un livre.',
    instructions: 'Résume.',
    status: 'public',
    author: '',
    users: 0,
    revision: 1,
    refusal_reason: '',
    updated_at: '2026-12-04T09:00:00+00:00',
  }
  const RULE = { id: 'rule-all', role_id: null, role_label: null, copilot: false, connections: [], updated_at: '' }
  const MCP = {
    id: 'm1',
    label: 'Catalogue Initech',
    url: 'https://mcp.example.org/mcp',
    status: 'validated',
    refusal_reason: '',
    proposed_by: '',
    proposed_at: '2026-12-04T09:00:00+00:00',
    decided_at: null,
    open_access: false,
    tools: [{ name: 'lire', read_only: true }],
    users: 0,
    session_name: 'x0a1b2c3d',
  }
  const handler: Handler = (path, method) => {
    if (method !== 'GET') return undefined
    if (path === '/api/admin/companions') return [200, COMPANIONS]
    if (path === '/api/admin/companion-connections')
      return [200, { connections: [CONNECTION], protocols: ['anthropic', 'openai'], limits: { label: 80, url: 500, key: 4096, model: 200, models: 500, header: 100 } }]
    if (path === '/api/admin/companion-roles')
      return [200, { roles: [ROLE], limits: { label: 80, description: 300, instructions: 20000 } }]
    if (path === '/api/admin/companion-skills')
      return [200, { skills: [SKILL], proposals: [], limits: { name: 64, description: 1024, instructions: 20000, reason: 500 } }]
    if (path === '/api/admin/companion-choice-rules')
      return [200, { rules: [RULE], roles: [], connections: [], limits: { model: 200, models: 500 } }]
    if (path === '/api/admin/companion-mcp')
      return [200, { servers: [MCP], limits: { label: 80, url: 500, reason: 500, token: 4096, proposals: 10, tools: 200 } }]
    return undefined
  }
  const WRITE = ['companions:read', 'companions:write']

  it('les réglages d’un compagnon modifiés posent la question à la sortie', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const panel = await screen.findByRole('region', { name: 'Assistant Acme' })
    const user = userEvent.setup()
    const field = within(panel).getAllByRole('spinbutton')[0]!
    await user.clear(field)
    await user.type(field, '20')
    await expectGuarded(router, ['Assistant Acme'], () => expect(within(panel).getAllByRole('spinbutton')[0]).toHaveValue(20))
  })

  /** Ouvre la fiche de `row` dans la section `section`, y change `field` ; « Annuler » pose la question. */
  async function editInSection(section: string, row: string, open: string, field: string, value: string) {
    const user = userEvent.setup()
    const area = await screen.findByRole('region', { name: section })
    const line = (await within(area).findByText(row)).closest('tr')!
    await user.click(within(line).getByRole('button', { name: open }))
    const input = within(area).getByLabelText(field)
    await user.clear(input)
    await user.type(input, value)
    return { area, user }
  }

  async function cancelAsks(area: HTMLElement, user: ReturnType<typeof userEvent.setup>, cancel = 'Annuler') {
    await user.click(within(area).getByRole('button', { name: cancel }))
    const dialog = await screen.findByRole('dialog', { name: TITLE })
    await user.click(within(dialog).getByRole('button', { name: 'Rester' }))
    expect(screen.queryByRole('dialog', { name: TITLE })).not.toBeInTheDocument()
  }

  it('connexion de modèles : « Annuler » et la sortie posent la question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const { area, user } = await editInSection('Connexions de modèles', 'Passerelle Globex', 'Modifier', 'Libellé', 'Passerelle Initech')
    await cancelAsks(area, user)
    await expectGuarded(router, ['Modifier la connexion'], () => expect(within(area).getByLabelText('Libellé')).toHaveValue('Passerelle Initech'))
  })

  it('rôle : « Annuler » et la sortie posent la question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const { area, user } = await editInSection('Rôles d’agent', 'Libraire', 'Modifier', 'Libellé', 'Bibliothécaire')
    await cancelAsks(area, user)
    await expectGuarded(router, ['Modifier le rôle'], () => expect(within(area).getByLabelText('Libellé')).toHaveValue('Bibliothécaire'))
  })

  it('rôle ouvert sans modification : « Annuler » ferme sans question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const user = userEvent.setup()
    const area = await screen.findByRole('region', { name: 'Rôles d’agent' })
    const line = (await within(area).findByText('Libraire')).closest('tr')!
    await user.click(within(line).getByRole('button', { name: 'Modifier' }))
    await user.click(within(area).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog', { name: TITLE })).not.toBeInTheDocument()
    expect(within(area).queryByLabelText('Libellé')).not.toBeInTheDocument()
    await expectFree(router)
  })

  it('skill publique : « Annuler » et la sortie posent la question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const { area, user } = await editInSection('Skills', 'resume', 'Modifier', 'Description', 'Résume un roman.')
    await cancelAsks(area, user)
    await expectGuarded(router, ['Modifier la skill'], () => expect(within(area).getByLabelText('Description')).toHaveValue('Résume un roman.'))
  })

  it('règle de choix : « Annuler » et la sortie posent la question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const user = userEvent.setup()
    const area = await screen.findByRole('region', { name: 'Règles de choix du moteur' })
    const line = (await within(area).findByText('Pour tout le monde')).closest('tr')!
    await user.click(within(line).getByRole('button', { name: 'Modifier' }))
    await user.click(within(area).getByLabelText('GitHub Copilot permis'))
    await cancelAsks(area, user)
    await expectGuarded(router, ['Règle : Pour tout le monde'], () => expect(within(area).getByLabelText('GitHub Copilot permis')).toBeChecked())
  })

  it('MCP du catalogue : réglages et outils modifiés sont nommés ; « Fermer » pose la question', async () => {
    serve(handler, WRITE)
    const router = mount(<CompanionsPage />)
    const { area, user } = await editInSection('MCP supplémentaires', 'Catalogue Initech', 'Régler', 'Libellé du MCP', 'Catalogue Acme')
    await user.click(within(area).getByLabelText('Autoriser lire'))
    await cancelAsks(area, user, 'Fermer')
    await expectGuarded(router, ['MCP « Catalogue Initech »', 'Outils autorisés'], () =>
      expect(within(area).getByLabelText('Libellé du MCP')).toHaveValue('Catalogue Acme'),
    )
  })

  it('sans droit de modifier, une fiche ouverte ne retient pas', async () => {
    serve(handler, ['companions:read'])
    const router = mount(<CompanionsPage />)
    const user = userEvent.setup()
    const area = await screen.findByRole('region', { name: 'Rôles d’agent' })
    const line = (await within(area).findByText('Libraire')).closest('tr')!
    await user.click(within(line).getByRole('button', { name: 'Consulter' }))
    expect(within(area).getByLabelText('Libellé')).toBeDisabled()
    await expectFree(router)
  })
})

describe('Personnalisation du compagnon', () => {
  const handler: Handler = (path, method) => {
    if (method !== 'GET') return undefined
    if (path === '/api/me/companion-personalization')
      return [
        200,
        {
          role_id: null,
          personal_instructions: '',
          roles: [],
          limits: { personal_instructions: 5000 },
          skill_ids: [],
          skills: [],
        },
      ]
    if (path === '/api/me/companion-skill-proposals')
      return [200, { proposals: [], limits: { name: 64, description: 1024, instructions: 20000 } }]
    if (path === '/api/me/companion-mcp')
      return [200, { catalog: [], proposals: [], limits: { label: 80, url: 500, reason: 500, token: 4096, proposals: 10, tools: 200 } }]
    return undefined
  }

  it('une skill en cours de proposition : « Annuler », Échap et la sortie posent la question', async () => {
    serve(handler, [])
    const router = mount(<CompanionPersonalizationPage />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Proposer une skill' }))
    const window = screen.getByRole('dialog', { name: 'Proposer une skill' })
    await user.type(within(window).getByLabelText('Nom'), 'resume')
    await user.click(within(window).getByRole('button', { name: 'Annuler' }))
    await user.click(within(await screen.findByRole('dialog', { name: TITLE })).getByRole('button', { name: 'Rester' }))
    await user.keyboard('{Escape}')
    await user.click(within(await screen.findByRole('dialog', { name: TITLE })).getByRole('button', { name: 'Rester' }))
    expect(within(window).getByLabelText('Nom')).toHaveValue('resume')
    await expectGuarded(router, ['Proposer une skill'], () =>
      expect(within(screen.getByRole('dialog', { name: 'Proposer une skill' })).getByLabelText('Nom')).toHaveValue('resume'),
    )
  })

  it('un MCP en cours de proposition pose la question à la sortie', async () => {
    serve(handler, [])
    const router = mount(<CompanionPersonalizationPage />)
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Proposer un MCP' })
    await user.type(within(group).getByLabelText('Libellé du MCP'), 'Catalogue Acme')
    await user.type(within(group).getByLabelText('Adresse du MCP (URL)'), 'https://mcp.example.com/mcp')
    await expectGuarded(router, ['Proposer un MCP'], () =>
      expect(within(group).getByLabelText('Libellé du MCP')).toHaveValue('Catalogue Acme'),
    )
  })
})
