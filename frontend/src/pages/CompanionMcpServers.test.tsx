import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CompanionMcpRemoteTool, CompanionMcpServer, MyCompanionMcp } from '../apiClient'
import { mcpNavigation } from '../companion/McpAccess'
import { CompanionMcpServers } from './CompanionMcpServers'

// Ticket e1c4c9ae : MCP supplémentaires, section du back-office des compagnons —
// propositions à valider ou refuser, catalogue, outils autorisés.

const ADMIN = '/api/admin/companion-mcp'
const MINE = '/api/me/companion-mcp'
const LIMITS = { label: 80, url: 500, reason: 500, token: 4096, proposals: 10, tools: 200 }

function mcp(patch: Partial<CompanionMcpServer> = {}): CompanionMcpServer {
  return {
    id: 's1',
    label: 'Notion',
    url: 'https://mcp.notion.test/mcp',
    status: 'validated',
    refusal_reason: '',
    proposed_by: 'Alice Martin',
    proposed_at: '2026-12-04T09:00:00+00:00',
    decided_at: null,
    open_access: false,
    tools: [],
    users: 0,
    session_name: 'x0a1b2c3d',
    ...patch,
  }
}

function remote(name: string, patch: Partial<CompanionMcpRemoteTool> = {}): CompanionMcpRemoteTool {
  return { name, description: `Outil ${name}`, read_only_hint: false, allowed: false, read_only: false, ...patch }
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

type Fake = {
  servers: CompanionMcpServer[]
  /** Ce que le serveur MCP expose, ou le refus rendu à la lecture. */
  remote: CompanionMcpRemoteTool[]
  readError?: string
  ignored: number
}

const CALLBACK = 'https://ossie.test/api/companion-mcp/oauth/callback'
const EDITOR = 'https://as.test/authorize?client_id=app&state=abc'
const OAUTH_SECRETS = [{ slug: 'notion-oauth', label: 'Application Notion' }]

/** Un faux serveur qui tient le catalogue, avec les mêmes refus que le vrai. `at` :
 * l'adresse de la page (le retour du parcours OAuth y laisse son résultat). */
function setup(
  initial: CompanionMcpServer[] = [],
  capabilities = ['companions:read', 'companions:write'],
  at = '/compagnons',
) {
  const fake: Fake = { servers: [...initial], remote: [], ignored: 0 }
  const calls: { path: string; method: string; body?: Record<string, unknown> }[] = []
  const mine = (): MyCompanionMcp => ({
    catalog: fake.servers
      .filter((s) => s.status === 'validated')
      .map((s) => ({
        id: s.id,
        label: s.label,
        url: s.url,
        tools: s.tools,
        open: s.open_access,
        enabled: false,
        access: { state: 'none', kind: '', secret: null, checked_at: null },
      })),
    proposals: [],
    secrets: [],
    limits: LIMITS,
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined
      calls.push({ path, method, body })
      if (path === '/api/session') return reply(200, { user: { email: 'a@b.c', capabilities }, capabilities })
      if (path === MINE) return reply(200, mine())
      if (path.startsWith(MINE) && path.endsWith('/oauth/start')) return reply(200, { url: EDITOR })
      if (!path.startsWith(ADMIN)) return reply(200, {})
      if (path === ADMIN && method === 'GET')
        return reply(200, { servers: fake.servers, limits: LIMITS, callback_url: CALLBACK, oauth_secrets: OAUTH_SECRETS })
      if (path === ADMIN) {
        const url = String(body?.url ?? '')
        if (!url.startsWith('https://')) return reply(400, { error: 'companion_mcp_url_not_https', error_args: { max: 500 } })
        const added = mcp({ id: `s${fake.servers.length + 1}`, label: String(body?.label), url, proposed_by: 'Admin' })
        fake.servers = [...fake.servers, added]
        return reply(201, added)
      }
      const [id, ...rest] = path.slice(ADMIN.length + 1).split('/')
      const found = fake.servers.find((s) => s.id === id)
      if (!found) return reply(404, { error: 'companion_mcp_not_found', error_args: {} })
      const store = (next: CompanionMcpServer) => {
        fake.servers = fake.servers.map((s) => (s.id === id ? next : s))
        return reply(200, next)
      }
      const action = rest.join('/')
      if (method === 'DELETE') {
        fake.servers = fake.servers.filter((s) => s.id !== id)
        return reply(200, { ok: true, users: found.users })
      }
      if (action === 'decision') {
        if (body?.decision === 'refuse' && !String(body.reason).trim())
          return reply(400, { error: 'companion_mcp_reason_required', error_args: {} })
        return store(
          body?.decision === 'validate'
            ? { ...found, status: 'validated' }
            : { ...found, status: 'refused', refusal_reason: String(body?.reason) },
        )
      }
      if (action === 'tools/read') {
        if (fake.readError) return reply(409, { error: fake.readError, error_args: {} })
        const allowed = new Map(found.tools.map((tool) => [tool.name, tool.read_only]))
        const names = new Set(fake.remote.map((tool) => tool.name))
        return reply(200, {
          tools: fake.remote.map((tool) => ({ ...tool, allowed: allowed.has(tool.name), read_only: allowed.get(tool.name) === true })),
          missing: [...allowed.keys()].filter((name) => !names.has(name)),
          ignored: fake.ignored,
          truncated: false,
        })
      }
      // Ticket 21ea221f : modes d'accès, accès global, et la liste d'outils de chaque mode.
      if (action === 'modes')
        return store({ ...found, individual_access: body?.individual === true, global_access: body?.global === true })
      if (action === 'global/token') return store({ ...found, global: { kind: 'token', state: 'ok', checked_at: null } })
      if (action === 'tools' && body?.mode === 'global')
        return store({ ...found, global_tools: body?.tools as CompanionMcpServer['tools'] })
      if (action === 'tools') return store({ ...found, tools: body?.tools as CompanionMcpServer['tools'] })
      return store({
        ...found,
        label: String(body?.label),
        open_access: body?.open_access === true,
        oauth_client_id: String(body?.oauth_client_id ?? found.oauth_client_id ?? ''),
        oauth_secret_slug:
          body?.oauth_secret_slug === undefined ? found.oauth_secret_slug : String(body.oauth_secret_slug) || null,
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <CompanionMcpServers />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, fake }
}

const writes = (calls: { path: string; method: string; body?: Record<string, unknown> }[]) =>
  calls.filter((c) => c.path.startsWith(ADMIN) && c.method !== 'GET')

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('MCP supplémentaires (back-office)', () => {
  it('catalogue vide : rien à valider, rien au catalogue', async () => {
    setup()
    const section = await screen.findByRole('region', { name: 'MCP supplémentaires' })
    expect(await within(section).findByText('Aucun MCP au catalogue.')).toBeInTheDocument()
    expect(within(section).queryByRole('group', { name: 'Propositions à valider' })).not.toBeInTheDocument()
  })

  it('une proposition en attente est validée : elle passe au catalogue, sans aucun outil autorisé', async () => {
    const { calls } = setup([mcp({ status: 'pending' })])
    const user = userEvent.setup()
    const pending = await screen.findByRole('group', { name: 'Propositions à valider' })
    const row = within(pending).getByRole('row', { name: /Notion/ })
    expect(within(row).getByText('https://mcp.notion.test/mcp')).toBeInTheDocument()
    expect(within(row).getByText(/Proposé par Alice Martin le /)).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: 'Valider' }))

    expect(await screen.findByText(/MCP « Notion » validé : il est au catalogue pour tout le monde/)).toBeInTheDocument()
    const catalog = screen.getByRole('group', { name: 'Catalogue des MCP' })
    const entry = await within(catalog).findByRole('row', { name: /Notion/ })
    expect(within(entry).getByText('Aucun outil autorisé')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Propositions à valider' })).not.toBeInTheDocument()
    expect(writes(calls)).toEqual([
      { path: `${ADMIN}/s1/decision`, method: 'PUT', body: { decision: 'validate', reason: '' } },
    ])
    // La fiche s'ouvre pour choisir les outils : aucun n'est coché.
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    expect(within(panel).getByText('Aucun outil n’est autorisé. Lisez les outils du serveur pour en cocher.')).toBeInTheDocument()
  })

  it('refuser demande un motif, que l’auteur lira', async () => {
    const { calls } = setup([mcp({ status: 'pending' })])
    const user = userEvent.setup()
    const pending = await screen.findByRole('group', { name: 'Propositions à valider' })
    await user.click(within(pending).getByRole('button', { name: 'Refuser' }))

    const dialog = screen.getByRole('region', { name: 'Refuser « Notion »' })
    const confirm = within(dialog).getByRole('button', { name: 'Refuser la proposition' })
    expect(confirm).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Motif du refus'), 'Service non approuvé')
    await user.click(confirm)

    expect(await screen.findByText('Proposition « Notion » refusée.')).toBeInTheDocument()
    const refused = await screen.findByRole('group', { name: 'Propositions refusées' })
    expect(within(refused).getByText('Motif : Service non approuvé')).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      { path: `${ADMIN}/s1/decision`, method: 'PUT', body: { decision: 'refuse', reason: 'Service non approuvé' } },
    ])
    // Refusé : jamais au catalogue.
    expect(screen.getByText('Aucun MCP au catalogue.')).toBeInTheDocument()
  })

  it('ajout direct : une adresse non HTTPS est refusée avec un message, une adresse HTTPS entre au catalogue', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Ajouter un MCP' }))
    const form = screen.getByRole('region', { name: 'Ajouter un MCP au catalogue' })
    await user.type(within(form).getByLabelText('Libellé du MCP'), 'Docs')
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'http://docs.test/mcp')
    await user.click(within(form).getByRole('button', { name: 'Ajouter au catalogue' }))
    expect(await within(form).findByText(/L’adresse doit commencer par https:\/\//)).toBeInTheDocument()

    await user.clear(within(form).getByLabelText('Adresse du MCP (URL)'))
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'https://docs.test/mcp')
    await user.click(within(form).getByRole('button', { name: 'Ajouter au catalogue' }))

    expect(await screen.findByText(/MCP « Docs » ajouté au catalogue\. Aucun outil n’est encore autorisé/)).toBeInTheDocument()
    const catalog = screen.getByRole('group', { name: 'Catalogue des MCP' })
    expect(await within(catalog).findByRole('row', { name: /Docs/ })).toBeInTheDocument()
    // Un libellé et une URL, rien d'autre : ni type de transport, ni commande.
    expect(writes(calls).at(-1)).toEqual({ path: ADMIN, method: 'POST', body: { label: 'Docs', url: 'https://docs.test/mcp' } })
  })

  it('outils : aucun coché par défaut ; « lecture seule » est pré-rempli par le serveur mais décidé par l’administrateur', async () => {
    const { calls, fake } = setup([mcp()])
    fake.remote = [remote('search', { read_only_hint: true }), remote('create_page'), remote('list_pages', { read_only_hint: true })]
    fake.ignored = 1
    const user = userEvent.setup()
    const catalog = await screen.findByRole('group', { name: 'Catalogue des MCP' })
    await user.click(await within(catalog).findByRole('button', { name: 'Régler' }))
    const tools = screen.getByRole('group', { name: 'Outils autorisés' })
    await user.click(within(tools).getByRole('button', { name: 'Lire les outils du serveur' }))

    // Tout ce que le serveur expose est montré, rien n'est coché.
    const allowSearch = await within(tools).findByRole('checkbox', { name: 'Autoriser search' })
    for (const name of ['search', 'create_page', 'list_pages']) {
      expect(within(tools).getByRole('checkbox', { name: `Autoriser ${name}` })).not.toBeChecked()
      expect(within(tools).getByRole('checkbox', { name: `${name} : lecture seule, sans confirmation` })).toBeDisabled()
    }
    expect(within(tools).getByText('1 outil au nom inutilisable n’est pas proposé.')).toBeInTheDocument()
    expect(within(tools).getByRole('button', { name: 'Enregistrer les outils' })).toBeDisabled()

    // Cocher : l'indication du serveur pré-remplit la case « lecture seule »…
    await user.click(allowSearch)
    expect(within(tools).getByRole('checkbox', { name: 'search : lecture seule, sans confirmation' })).toBeChecked()
    await user.click(within(tools).getByRole('checkbox', { name: 'Autoriser list_pages' }))
    // … que l'administrateur retire s'il n'y croit pas : cet outil demandera confirmation.
    await user.click(within(tools).getByRole('checkbox', { name: 'list_pages : lecture seule, sans confirmation' }))
    // Sans indication du serveur : confirmation par défaut.
    await user.click(within(tools).getByRole('checkbox', { name: 'Autoriser create_page' }))
    expect(within(tools).getByRole('checkbox', { name: 'create_page : lecture seule, sans confirmation' })).not.toBeChecked()

    await user.click(within(tools).getByRole('button', { name: 'Enregistrer les outils' }))
    expect(await screen.findByText(/Outils de « Notion » enregistrés : 3 outils autorisés/)).toBeInTheDocument()
    expect(writes(calls).at(-1)).toEqual({
      path: `${ADMIN}/s1/tools`,
      method: 'PUT',
      body: {
        tools: [
          { name: 'search', read_only: true },
          { name: 'create_page', read_only: false },
          { name: 'list_pages', read_only: false },
        ],
      },
    })
    const entry = within(screen.getByRole('group', { name: 'Catalogue des MCP' })).getByRole('row', { name: /Notion/ })
    await waitFor(() => expect(within(entry).getByText('3 outils')).toBeInTheDocument())
  })

  it('décocher un outil lui retire « lecture seule » : il n’est plus envoyé', async () => {
    const { calls } = setup([mcp({ tools: [{ name: 'search', read_only: true }, { name: 'create_page', read_only: false }] })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const tools = screen.getByRole('group', { name: 'Outils autorisés' })
    // Sans lecture du serveur, les outils déjà autorisés sont montrés, cochés.
    expect(within(tools).getByRole('checkbox', { name: 'Autoriser search' })).toBeChecked()
    expect(within(tools).getByRole('checkbox', { name: 'search : lecture seule, sans confirmation' })).toBeChecked()

    await user.click(within(tools).getByRole('checkbox', { name: 'Autoriser search' }))
    expect(within(tools).getByRole('checkbox', { name: 'search : lecture seule, sans confirmation' })).not.toBeChecked()
    await user.click(within(tools).getByRole('button', { name: 'Enregistrer les outils' }))

    await screen.findByText(/Outils de « Notion » enregistrés : 1 outil autorisé/)
    expect(writes(calls).at(-1)?.body).toEqual({ tools: [{ name: 'create_page', read_only: false }] })
  })

  it('un outil coché que le serveur n’expose plus est signalé, et se décoche', async () => {
    const { calls, fake } = setup([mcp({ tools: [{ name: 'old_tool', read_only: false }, { name: 'search', read_only: true }] })])
    fake.remote = [remote('search', { read_only_hint: true })]
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const tools = screen.getByRole('group', { name: 'Outils autorisés' })
    await user.click(within(tools).getByRole('button', { name: 'Lire les outils du serveur' }))

    const gone = (await within(tools).findByText('N’est plus exposé par le serveur')).closest('tr') as HTMLElement
    expect(within(gone).getByText('old_tool')).toBeInTheDocument()
    // Ce qui était coché le reste : la lecture ne change rien toute seule.
    expect(within(tools).getByRole('checkbox', { name: 'Autoriser search' })).toBeChecked()
    expect(within(tools).getByRole('checkbox', { name: 'Autoriser old_tool' })).toBeChecked()
    expect(within(tools).getByRole('button', { name: 'Enregistrer les outils' })).toBeDisabled()

    await user.click(within(tools).getByRole('checkbox', { name: 'Autoriser old_tool' }))
    await user.click(within(tools).getByRole('button', { name: 'Enregistrer les outils' }))
    await screen.findByText(/Outils de « Notion » enregistrés : 1 outil autorisé/)
    expect(writes(calls).at(-1)?.body).toEqual({ tools: [{ name: 'search', read_only: true }] })
  })

  it('un outil changé par le serveur depuis sa validation est signalé suspendu, et se valide à nouveau', async () => {
    // Ticket 8ef749fc : la version validée est figée ; un outil changé est suspendu seul.
    const { calls, fake } = setup([
      mcp({ tools: [{ name: 'search', read_only: true, suspended: true }, { name: 'create_page', read_only: false }] }),
    ])
    fake.remote = [remote('search', { read_only_hint: true, changed: true }), remote('create_page')]
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const tools = screen.getByRole('group', { name: 'Outils autorisés' })
    const changed = within(tools).getByText(/^Suspendu : changé par le serveur/).closest('tr') as HTMLElement
    expect(within(changed).getByText('search')).toBeInTheDocument()
    // Enregistrer valide la version lue : il faut donc d'abord relire la liste.
    const save = within(tools).getByRole('button', { name: 'Enregistrer les outils' })
    expect(save).toBeDisabled()
    await user.click(within(tools).getByRole('button', { name: 'Lire les outils du serveur' }))
    await within(tools).findByText('Outil search')
    expect(within(tools).getAllByText(/^Suspendu : changé par le serveur/)).toHaveLength(1)
    expect(save).toBeEnabled()
    await user.click(save)
    await screen.findByText(/Outils de « Notion » enregistrés/)
    expect(writes(calls).at(-1)?.body).toEqual({
      tools: [
        { name: 'search', read_only: true },
        { name: 'create_page', read_only: false },
      ],
    })
  })

  it('lecture des outils sans accès : le message dit de brancher son accès, que la fiche propose', async () => {
    const { fake } = setup([mcp()])
    fake.readError = 'companion_mcp_access_required'
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    await user.click(within(panel).getByRole('button', { name: 'Lire les outils du serveur' }))

    expect(await within(panel).findByText(/Ce serveur demande un accès : branchez d’abord votre propre accès/)).toBeInTheDocument()
    // Mon propre accès se branche ici même.
    const access = await within(panel).findByRole('group', { name: 'Mon accès à Notion' })
    expect(within(access).getByLabelText('Jeton d’accès')).toBeInTheDocument()
  })

  it('réglages : le libellé et « serveur ouvert » s’enregistrent ; l’adresse ne se modifie pas', async () => {
    const { calls } = setup([mcp()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    expect(within(panel).queryByLabelText('Adresse du MCP (URL)')).not.toBeInTheDocument()
    expect(within(panel).getByText('Nom dans les sessions et les journaux : x0a1b2c3d')).toBeInTheDocument()
    const save = within(panel).getByRole('button', { name: 'Enregistrer les réglages' })
    expect(save).toBeDisabled()

    await user.clear(within(panel).getByLabelText('Libellé du MCP'))
    await user.type(within(panel).getByLabelText('Libellé du MCP'), 'Notion (équipe)')
    await user.click(within(panel).getByRole('checkbox', { name: 'Ce serveur ne demande aucun accès' }))
    await user.click(save)

    expect(await screen.findByText('MCP « Notion (équipe) » enregistré.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      {
        path: `${ADMIN}/s1`,
        method: 'PUT',
        // L'application OAuth, laissée vide, reste vide.
        body: { label: 'Notion (équipe)', open_access: true, oauth_client_id: '', oauth_secret_slug: '' },
      },
    ])
  })

  it('application OAuth : l’adresse de retour à déclarer, l’identifiant et le secret choisi par son slug', async () => {
    const { calls } = setup([mcp()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    const app = within(panel).getByRole('group', { name: 'Application OAuth (facultatif)' })
    expect(within(app).getByText(CALLBACK)).toBeInTheDocument()
    // Le secret se choisit dans une liste (slug et libellé) : sa valeur ne se saisit pas ici.
    expect(within(app).queryByLabelText('Secret de l’application')).toHaveProperty('tagName', 'SELECT')

    await user.type(within(app).getByLabelText('Identifiant de l’application (client ID)'), ' app-notion ')
    await user.selectOptions(within(app).getByLabelText('Secret de l’application'), 'Application Notion')
    await user.click(within(panel).getByRole('button', { name: 'Enregistrer les réglages' }))

    expect(await screen.findByText('MCP « Notion » enregistré.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      {
        path: `${ADMIN}/s1`,
        method: 'PUT',
        body: { label: 'Notion', open_access: false, oauth_client_id: 'app-notion', oauth_secret_slug: 'notion-oauth' },
      },
    ])
  })

  it('sans application réglée, l’enregistrement automatique obtenu est signalé', async () => {
    setup([mcp({ oauth_registered: true })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    expect(within(panel).getByText(/Ossie-studio s’est enregistré lui-même auprès de l’éditeur/)).toBeInTheDocument()
  })

  it('« Se connecter » depuis la fiche : le retour ramènera au back-office', async () => {
    const go = vi.spyOn(mcpNavigation, 'go').mockImplementation(() => {})
    const { calls } = setup([mcp()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    const access = await within(panel).findByRole('group', { name: 'Mon accès à Notion' })

    await user.click(within(access).getByRole('button', { name: 'Se connecter' }))

    await waitFor(() => expect(go).toHaveBeenCalledWith(EDITOR))
    expect(calls.filter((c) => c.method === 'POST')).toEqual([
      { path: `${MINE}/servers/s1/oauth/start`, method: 'POST', body: { return_to: 'admin' } },
    ])
  })

  it('retour de l’éditeur : le message s’affiche et la fiche du MCP se rouvre', async () => {
    setup([mcp()], undefined, '/compagnons?mcp_connected=s1')
    const notice = await screen.findByRole('group', { name: 'Retour de la connexion au MCP' })
    expect(await within(notice).findByText('Vous êtes connecté à « Notion ».')).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'MCP « Notion »' })).toBeInTheDocument()
  })

  it('retour de l’éditeur refusé : la raison s’affiche, aucune fiche ne s’ouvre', async () => {
    setup([mcp()], undefined, '/compagnons?mcp_error=companion_mcp_oauth_denied')
    const notice = await screen.findByRole('group', { name: 'Retour de la connexion au MCP' })
    expect(within(notice).getByText(/refusée ou abandonnée chez l’éditeur du MCP/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'MCP « Notion »' })).not.toBeInTheDocument()
  })

  it('retirer du catalogue : le nombre d’utilisateurs qui l’ont activé est dit avant, et rappelé après', async () => {
    const { calls } = setup([mcp({ users: 2 })])
    const user = userEvent.setup()
    const catalog = await screen.findByRole('group', { name: 'Catalogue des MCP' })
    expect(await within(catalog).findByText('2 utilisateurs')).toBeInTheDocument()
    await user.click(within(catalog).getByRole('button', { name: 'Retirer' }))

    const dialog = screen.getByRole('alertdialog', { name: 'Retirer un MCP du catalogue' })
    expect(within(dialog).getByText(/Retirer « Notion » du catalogue \? Il disparaît pour tout le monde/)).toBeInTheDocument()
    expect(within(dialog).getByText('2 utilisateurs l’ont activé : leur compagnon démarrera sans ce MCP.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Retirer du catalogue' }))

    expect(await screen.findByText('MCP « Notion » retiré du catalogue. 2 utilisateurs l’avaient activé.')).toBeInTheDocument()
    expect(await screen.findByText('Aucun MCP au catalogue.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${ADMIN}/s1`, method: 'DELETE', body: undefined }])
  })

  it('une proposition refusée se supprime', async () => {
    const { calls } = setup([mcp({ status: 'refused', refusal_reason: 'Doublon' })])
    const user = userEvent.setup()
    const refused = await screen.findByRole('group', { name: 'Propositions refusées' })
    expect(within(refused).getByText('Motif : Doublon')).toBeInTheDocument()
    await user.click(within(refused).getByRole('button', { name: 'Supprimer la proposition refusée « Notion »' }))
    expect(await screen.findByText('Proposition « Notion » supprimée.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${ADMIN}/s1`, method: 'DELETE', body: undefined }])
  })

  it('en lecture seule (companions:read) : ni ajout, ni décision, ni retrait, ni case à cocher active', async () => {
    const { calls } = setup(
      [
        mcp({ id: 's1', status: 'pending', label: 'Proposé' }),
        mcp({ id: 's2', label: 'Notion', tools: [{ name: 'search', read_only: true }] }),
      ],
      ['companions:read'],
    )
    const user = userEvent.setup()
    const pending = await screen.findByRole('group', { name: 'Propositions à valider' })
    expect(within(pending).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter un MCP' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Voir' }))
    const panel = screen.getByRole('region', { name: 'MCP « Notion »' })
    expect(within(panel).getByLabelText('Libellé du MCP')).toBeDisabled()
    expect(within(panel).getByRole('checkbox', { name: 'Autoriser search' })).toBeDisabled()
    expect(within(panel).queryByRole('button', { name: 'Lire les outils du serveur' })).not.toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Enregistrer les outils' })).not.toBeInTheDocument()
    // Pas d'accès personnel à brancher ici : rien n'est lu de « mes MCP ».
    expect(calls.some((c) => c.path === MINE)).toBe(false)
    expect(writes(calls)).toEqual([])
  })
})

// Ticket 21ea221f : accès global, individuel ou les deux, chacun avec ses outils.
describe('MCP supplémentaires : modes d’accès', () => {
  const GLOBAL = { kind: '' as const, state: 'none' as const, checked_at: null }

  it('un MCP d’avant reste en accès individuel seul, avec une seule liste d’outils', async () => {
    setup([mcp({ tools: [{ name: 'search', read_only: true }] })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const modes = screen.getByRole('group', { name: 'Modes d’accès' })
    expect(within(modes).getByRole('checkbox', { name: 'Accès individuel' })).toBeChecked()
    expect(within(modes).getByRole('checkbox', { name: 'Accès global' })).not.toBeChecked()
    expect(screen.getByRole('group', { name: 'Outils autorisés' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Outils autorisés — accès global' })).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Accès global' })).not.toBeInTheDocument()
  })

  it('cocher l’accès global : enregistré, puis la fiche montre l’accès global et ses outils', async () => {
    const { calls } = setup([mcp()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const modes = screen.getByRole('group', { name: 'Modes d’accès' })
    const save = within(modes).getByRole('button', { name: 'Enregistrer les modes d’accès' })
    expect(save).toBeDisabled()
    // Aucun mode : refusé dès l'écran.
    await user.click(within(modes).getByRole('checkbox', { name: 'Accès individuel' }))
    expect(within(modes).getByText('Cochez au moins un mode d’accès.')).toBeInTheDocument()
    expect(save).toBeDisabled()
    await user.click(within(modes).getByRole('checkbox', { name: 'Accès individuel' }))
    await user.click(within(modes).getByRole('checkbox', { name: 'Accès global' }))
    await user.click(save)
    expect(await screen.findByText(/Modes d’accès de « Notion » enregistrés/)).toBeInTheDocument()
    expect(writes(calls).at(-1)).toEqual({
      path: `${ADMIN}/s1/modes`,
      method: 'PUT',
      body: { individual: true, global: true },
    })
    expect(await screen.findByRole('group', { name: 'Accès global' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Outils autorisés — accès global' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Outils autorisés — accès individuel' })).toBeInTheDocument()
  })

  it('le jeton de l’accès global est envoyé une fois et jamais réaffiché', async () => {
    const TOKEN = 'jeton-du-compte-de-service-9999'
    const { calls } = setup([mcp({ global_access: true, global_tools: [], global: GLOBAL })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    const block = screen.getByRole('group', { name: 'Accès global' })
    expect(within(block).getByText(/Aucun accès global n’est fourni/)).toBeInTheDocument()
    await user.type(within(block).getByLabelText('Jeton de l’accès global'), TOKEN)
    await user.click(within(block).getByRole('button', { name: 'Enregistrer le jeton' }))
    expect(await screen.findByText('Accès global de « Notion » enregistré.')).toBeInTheDocument()
    expect(writes(calls).at(-1)).toEqual({ path: `${ADMIN}/s1/global/token`, method: 'PUT', body: { token: TOKEN } })
    const after = await screen.findByRole('group', { name: 'Accès global' })
    expect(await within(after).findByText(/Accès global vérifié : le serveur l’accepte\. — jeton/)).toBeInTheDocument()
    expect(within(after).getByLabelText('Jeton de l’accès global')).toHaveValue('')
    expect(document.body.textContent).not.toContain(TOKEN)
  })

  it('un outil d’écriture permis sur l’accès global : l’écran avertit de l’identité du compte global', async () => {
    const { calls } = setup([
      mcp({ global_access: true, individual_access: false, global_tools: [{ name: 'search', read_only: true }], global: GLOBAL }),
    ])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Régler' }))
    // Accès global seul : pas de liste d'outils pour l'individuel.
    expect(screen.queryByRole('group', { name: 'Outils autorisés' })).not.toBeInTheDocument()
    const tools = screen.getByRole('group', { name: 'Outils autorisés — accès global' })
    const warning = /apparaîtra chez l’éditeur sous l’identité du compte de l’accès global/
    expect(within(tools).queryByText(warning)).not.toBeInTheDocument()
    // L'outil n'est plus « lecture seule » : il écrit, sous le compte global.
    await user.click(within(tools).getByRole('checkbox', { name: 'search : lecture seule, sans confirmation' }))
    expect(within(tools).getByText(warning)).toBeInTheDocument()
    await user.click(within(tools).getByRole('button', { name: 'Enregistrer les outils' }))
    await screen.findByText(/Outils de « Notion » enregistrés : 1 outil autorisé/)
    expect(writes(calls).at(-1)).toEqual({
      path: `${ADMIN}/s1/tools`,
      method: 'PUT',
      body: { tools: [{ name: 'search', read_only: false }], mode: 'global' },
    })
  })
})
