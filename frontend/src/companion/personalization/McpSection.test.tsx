import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../../i18n'
import type { CompanionMcpAccess, CompanionMcpEntry, CompanionMcpProposal, MyCompanionMcp } from '../../apiClient'
import { mcpNavigation } from '../McpAccess'
import { McpSection } from './McpSection'

// Ticket e1c4c9ae : section « MCP supplémentaires » de la page de personnalisation —
// proposer une URL (vignette « En attente de validation »), activer un MCP du catalogue,
// y brancher son propre accès.

const MINE = '/api/me/companion-mcp'
const LIMITS = { label: 80, url: 500, reason: 500, token: 4096, proposals: 10, tools: 200 }
const TOKEN = 'jeton-tres-secret-4242'

function access(patch: Partial<CompanionMcpAccess> = {}): CompanionMcpAccess {
  return { state: 'none', kind: '', secret: null, checked_at: null, ...patch }
}

function entry(patch: Partial<CompanionMcpEntry> = {}): CompanionMcpEntry {
  return {
    id: 's1',
    label: 'Notion',
    url: 'https://mcp.notion.test/mcp',
    tools: [
      { name: 'search', read_only: true },
      { name: 'create_page', read_only: false },
    ],
    open: false,
    enabled: false,
    access: access(),
    ...patch,
  }
}

function proposal(patch: Partial<CompanionMcpProposal> = {}): CompanionMcpProposal {
  return {
    id: 'p1',
    label: 'Docs',
    url: 'https://docs.test/mcp',
    status: 'pending',
    refusal_reason: '',
    proposed_at: '2026-12-04T09:00:00+00:00',
    ...patch,
  }
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

type Fake = MyCompanionMcp & {
  /** Ce que le serveur MCP répond à la vérification d'un accès. */
  verdict: CompanionMcpAccess['state']
  proposeError?: { error: string; error_args: Record<string, unknown> }
  /** Le refus du départ OAuth (« Se connecter »), s'il y en a un. */
  oauthError?: { error: string; error_args: Record<string, unknown> }
}

const EDITOR = 'https://as.test/authorize?client_id=app&state=abc'

/** Un faux serveur qui tient « mes MCP » ; chaque écriture rend la charge complète.
 * `at` : l'adresse de la page (le retour du parcours OAuth y laisse son résultat). */
function setup(initial: Partial<Fake> = {}, onSubmit = vi.fn(), at = '/companion-personalization') {
  const fake: Fake = { catalog: [], proposals: [], secrets: [], limits: LIMITS, verdict: 'ok', ...initial }
  const calls: { path: string; method: string; body?: Record<string, unknown> }[] = []
  const payload = (): MyCompanionMcp => ({
    catalog: fake.catalog,
    proposals: fake.proposals,
    secrets: fake.secrets,
    limits: fake.limits,
  })
  const patch = (id: string, change: (e: CompanionMcpEntry) => CompanionMcpEntry) => {
    fake.catalog = fake.catalog.map((e) => (e.id === id ? change(e) : e))
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined
      calls.push({ path, method, body })
      if (!path.startsWith(MINE)) return reply(200, {})
      if (path === MINE) return reply(200, payload())
      const [kind, id, ...rest] = path.slice(MINE.length + 1).split('/')
      if (kind === 'proposals' && method === 'POST') {
        if (fake.proposeError) return reply(400, fake.proposeError)
        fake.proposals = [...fake.proposals, proposal({ id: `p${fake.proposals.length + 1}`, label: String(body?.label), url: String(body?.url) })]
        return reply(201, payload())
      }
      if (kind === 'proposals') {
        fake.proposals = fake.proposals.filter((p) => p.id !== id)
        return reply(200, payload())
      }
      const action = rest.join('/')
      if (action === 'oauth/start') return fake.oauthError ? reply(400, fake.oauthError) : reply(200, { url: EDITOR })
      if (action === 'activation') patch(id, (e) => ({ ...e, enabled: body?.enabled === true }))
      else if (action === 'access/token')
        // Le jeton devient un secret de la personne : seul son libellé revient, jamais sa valeur.
        patch(id, (e) => ({
          ...e,
          access: access({ state: fake.verdict, kind: 'token', secret: { slug: 'mcp-0a1b2c3d-aaaaaa', label: `${e.label} (MCP)`, mine: true } }),
        }))
      else if (action === 'access' && method === 'PUT') {
        const chosen = fake.secrets.find((s) => s.slug === body?.secret_slug)
        if (!chosen) return reply(400, { error: 'companion_mcp_secret_unavailable', error_args: {} })
        patch(id, (e) => ({ ...e, access: access({ state: fake.verdict, kind: 'token', secret: chosen }) }))
      } else if (action === 'access') patch(id, (e) => ({ ...e, access: access() }))
      else if (action === 'check') patch(id, (e) => ({ ...e, access: { ...e.access, state: fake.verdict } }))
      return reply(200, payload())
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        {/* Comme dans la page : la section vit dans le formulaire de la personnalisation. */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            onSubmit()
          }}
        >
          <McpSection />
        </form>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, fake, onSubmit }
}

const writes = (calls: { path: string; method: string }[]) => calls.filter((c) => c.method !== 'GET')

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Mes MCP supplémentaires', () => {
  it('rien au catalogue, aucune proposition : la section le dit et propose d’en proposer un', async () => {
    setup()
    const section = await screen.findByRole('region', { name: 'MCP supplémentaires' })
    expect(await within(section).findByText('Aucun MCP n’est proposé au catalogue pour l’instant.')).toBeInTheDocument()
    expect(within(section).queryByRole('group', { name: 'Mes propositions' })).not.toBeInTheDocument()
    expect(within(section).getByRole('group', { name: 'Proposer un MCP' })).toBeInTheDocument()
  })

  it('proposer une URL : la vignette « En attente de validation » apparaît, et le MCP n’est pas au catalogue', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    const form = await screen.findByRole('group', { name: 'Proposer un MCP' })
    const send = within(form).getByRole('button', { name: 'Proposer' })
    expect(send).toBeDisabled()
    await user.type(within(form).getByLabelText('Libellé du MCP'), 'Docs')
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'https://docs.test/mcp')
    await user.click(send)

    expect(await screen.findByText('Proposition « Docs » envoyée : elle attend la validation d’un administrateur.')).toBeInTheDocument()
    const mine = screen.getByRole('group', { name: 'Mes propositions' })
    expect(within(mine).getByText('Docs')).toBeInTheDocument()
    expect(within(mine).getByText('En attente de validation')).toBeInTheDocument()
    expect(within(mine).getByText(/d’ici là ce MCP n’est utilisable par personne, pas même par vous/)).toBeInTheDocument()
    // Toujours rien à activer : une proposition n'est pas une entrée du catalogue.
    expect(screen.getByText('Aucun MCP n’est proposé au catalogue pour l’instant.')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Activer pour mon compagnon' })).not.toBeInTheDocument()
    // Un libellé et une URL, rien d'autre — et aucun identifiant d'utilisateur.
    expect(writes(calls)).toEqual([
      { path: `${MINE}/proposals`, method: 'POST', body: { label: 'Docs', url: 'https://docs.test/mcp' } },
    ])
    // La saisie est vidée.
    expect(within(form).getByLabelText('Libellé du MCP')).toHaveValue('')
  })

  it.each([
    ['companion_mcp_url_not_https', {}, /L’adresse doit commencer par https:\/\//],
    ['companion_mcp_unreachable', {}, /Le serveur ne répond pas à cette adresse/],
    ['companion_mcp_url_private', {}, /Cette adresse désigne un réseau interne ou local/],
    ['companion_mcp_already_in_catalog', { label: 'Notion' }, /Cette adresse est déjà au catalogue : « Notion »/],
  ])('proposition refusée (%s) : le message est affiché, la saisie est gardée', async (error, error_args, message) => {
    const { fake } = setup()
    fake.proposeError = { error, error_args }
    const user = userEvent.setup()
    const form = await screen.findByRole('group', { name: 'Proposer un MCP' })
    await user.type(within(form).getByLabelText('Libellé du MCP'), 'Docs')
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'http://docs.test/mcp')
    await user.click(within(form).getByRole('button', { name: 'Proposer' }))

    expect(await within(form).findByText(message)).toBeInTheDocument()
    expect(within(form).getByLabelText('Adresse du MCP (URL)')).toHaveValue('http://docs.test/mcp')
    expect(screen.queryByRole('group', { name: 'Mes propositions' })).not.toBeInTheDocument()
  })

  it('Entrée dans la saisie propose le MCP sans envoyer le formulaire de la page', async () => {
    const { calls, onSubmit } = setup()
    const user = userEvent.setup()
    const form = await screen.findByRole('group', { name: 'Proposer un MCP' })
    await user.type(within(form).getByLabelText('Libellé du MCP'), 'Docs')
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'https://docs.test/mcp{Enter}')

    await screen.findByRole('group', { name: 'Mes propositions' })
    expect(writes(calls)).toHaveLength(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('une proposition refusée montre le refus et son motif ; je peux la retirer', async () => {
    const { calls } = setup({ proposals: [proposal({ status: 'refused', refusal_reason: 'Service non approuvé' })] })
    const user = userEvent.setup()
    const mine = await screen.findByRole('group', { name: 'Mes propositions' })
    expect(within(mine).getByText('Validation refusée')).toBeInTheDocument()
    expect(within(mine).getByText('Refusée par l’administrateur : Service non approuvé')).toBeInTheDocument()

    await user.click(within(mine).getByRole('button', { name: 'Retirer ma proposition « Docs »' }))
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Mes propositions' })).not.toBeInTheDocument())
    expect(writes(calls)).toEqual([{ path: `${MINE}/proposals/p1`, method: 'DELETE', body: undefined }])
  })

  it('activer un MCP du catalogue est immédiat ; sans accès il est signalé comme ignoré', async () => {
    const { calls } = setup({ catalog: [entry()] })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })
    expect(within(card).getByText('2 outils autorisés : search, create_page')).toBeInTheDocument()
    expect(within(card).getAllByText('Accès absent').length).toBeGreaterThan(0)
    expect(within(card).queryByRole('alert')).not.toBeInTheDocument()

    await user.click(within(card).getByRole('checkbox', { name: 'Activer pour mon compagnon' }))

    await waitFor(() => expect(within(card).getByRole('checkbox', { name: 'Activer pour mon compagnon' })).toBeChecked())
    expect(within(card).getByRole('alert')).toHaveTextContent(/ce MCP est ignoré à l’ouverture de vos sessions \(le compagnon démarre quand même\)/)
    expect(writes(calls)).toEqual([{ path: `${MINE}/servers/s1/activation`, method: 'PUT', body: { enabled: true } }])
  })

  it('saisir un jeton : envoyé une fois, jamais réaffiché ; l’accès passe « en ordre »', async () => {
    const { calls } = setup({ catalog: [entry({ enabled: true })] })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })
    const field = within(card).getByLabelText('Jeton d’accès')
    expect(field).toHaveAttribute('type', 'password')
    await user.type(field, TOKEN)
    await user.click(within(card).getByRole('button', { name: 'Enregistrer le jeton' }))

    await waitFor(() => expect(within(card).getAllByText('Accès en ordre').length).toBeGreaterThan(0))
    expect(within(card).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(card).getByText('Secret branché : Notion (MCP) (à vous).')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${MINE}/servers/s1/access/token`, method: 'POST', body: { token: TOKEN } }])
    // Le champ est vidé, et le jeton n'est nulle part à l'écran.
    expect(within(card).getByLabelText('Remplacer le jeton')).toHaveValue('')
    expect(document.body.innerHTML).not.toContain(TOKEN)
  })

  it.each([
    ['refused', 'Accès refusé', /Le serveur a refusé votre accès/],
    ['expired', 'Accès expiré', /Votre accès a expiré/],
    ['unreachable', 'Serveur injoignable', /Le serveur n’a pas répondu/],
    ['missing', 'Accès absent', /Le secret branché n’est plus utilisable/],
  ] as const)('accès « %s » : le MCP activé est signalé en erreur dans la page', async (state, badge, hint) => {
    setup({
      catalog: [entry({ enabled: true, access: access({ state, kind: 'token', secret: { slug: 'k', label: 'Mon jeton', mine: true } }) })],
    })
    const card = await screen.findByRole('group', { name: 'Notion' })
    expect(within(card).getAllByText(badge).length).toBeGreaterThan(0)
    expect(within(card).getByText(hint)).toBeInTheDocument()
    expect(within(card).getByRole('alert')).toBeInTheDocument()
  })

  it('l’administrateur choisit un secret de l’application, vérifie, puis débranche', async () => {
    const { calls, fake } = setup({
      catalog: [entry({ enabled: true })],
      secrets: [
        { slug: 'mien', label: 'Mon jeton', mine: true },
        { slug: 'appli', label: 'Jeton Acme', mine: false },
      ],
    })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })
    const use = within(card).getByRole('button', { name: 'Utiliser ce secret' })
    expect(use).toBeDisabled()
    await user.selectOptions(within(card).getByLabelText('Ou utiliser un secret existant'), 'Jeton Acme (réservé à l’administrateur)')
    await user.click(use)

    expect(await within(card).findByText('Secret branché : Jeton Acme (réservé à l’administrateur).')).toBeInTheDocument()
    expect(within(card).getAllByText('Accès en ordre').length).toBeGreaterThan(0)

    fake.verdict = 'refused'
    await user.click(within(card).getByRole('button', { name: 'Vérifier mon accès' }))
    await waitFor(() => expect(within(card).getAllByText('Accès refusé').length).toBeGreaterThan(0))

    await user.click(within(card).getByRole('button', { name: 'Débrancher' }))
    await waitFor(() => expect(within(card).getAllByText('Accès absent').length).toBeGreaterThan(0))
    expect(writes(calls)).toEqual([
      { path: `${MINE}/servers/s1/access`, method: 'PUT', body: { secret_slug: 'appli' } },
      { path: `${MINE}/servers/s1/check`, method: 'POST', body: undefined },
      { path: `${MINE}/servers/s1/access`, method: 'DELETE', body: undefined },
    ])
  })

  it('un serveur ouvert ne demande ni jeton ni secret', async () => {
    setup({ catalog: [entry({ open: true, enabled: true, access: access({ state: 'open' }) })] })
    const card = await screen.findByRole('group', { name: 'Notion' })
    expect(within(card).getAllByText('Sans accès personnel').length).toBeGreaterThan(0)
    expect(within(card).queryByLabelText('Jeton d’accès')).not.toBeInTheDocument()
    expect(within(card).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Vérifier mon accès' })).toBeInTheDocument()
  })

  it('un MCP sans outil autorisé le dit : il ne sera pas branché', async () => {
    setup({ catalog: [entry({ tools: [] })] })
    const card = await screen.findByRole('group', { name: 'Notion' })
    expect(within(card).getByText(/Aucun outil n’est encore autorisé par l’administrateur/)).toBeInTheDocument()
  })

  it('« Se connecter » : le serveur ouvre le parcours, le navigateur part chez l’éditeur', async () => {
    const go = vi.spyOn(mcpNavigation, 'go').mockImplementation(() => {})
    const { calls } = setup({ catalog: [entry({ enabled: true })] })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })

    await user.click(within(card).getByRole('button', { name: 'Se connecter' }))

    await waitFor(() => expect(go).toHaveBeenCalledWith(EDITOR))
    expect(writes(calls)).toEqual([
      { path: `${MINE}/servers/s1/oauth/start`, method: 'POST', body: { return_to: 'personalization' } },
    ])
  })

  it('« Se connecter » refusé : la raison s’affiche, le navigateur ne part pas', async () => {
    const go = vi.spyOn(mcpNavigation, 'go').mockImplementation(() => {})
    setup({
      catalog: [entry({ enabled: true })],
      oauthError: { error: 'companion_mcp_oauth_unsupported', error_args: {} },
    })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })

    await user.click(within(card).getByRole('button', { name: 'Se connecter' }))

    expect(await within(card).findByText(/ne propose pas de connexion par OAuth utilisable ici/)).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
  })

  it('un accès par OAuth se montre comme tel, et se refait par « Se reconnecter »', async () => {
    const secret = { slug: 'mcp-oauth-0a1b2c3d-aaaaaa', label: 'Notion (OAuth MCP)', mine: true }
    setup({ catalog: [entry({ enabled: true, access: access({ state: 'expired', kind: 'oauth', secret }) })] })
    const card = await screen.findByRole('group', { name: 'Notion' })
    expect(within(card).getByText('Connecté par OAuth (secret « Notion (OAuth MCP) », à vous).')).toBeInTheDocument()
    expect(within(card).getByText(/Votre accès a expiré : reconnectez-vous/)).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Se reconnecter' })).toBeInTheDocument()
    // Le champ du jeton ne propose pas de « remplacer » un jeton qui n'en est pas un.
    expect(within(card).getByLabelText('Jeton d’accès')).toBeInTheDocument()
  })

  it('retour de l’éditeur réussi : un message, lu une fois puis retiré de l’adresse', async () => {
    setup(
      { catalog: [entry({ enabled: true, access: access({ state: 'ok', kind: 'oauth' }) })] },
      vi.fn(),
      '/companion-personalization?mcp_connected=s1',
    )
    const user = userEvent.setup()
    const notice = await screen.findByRole('group', { name: 'Retour de la connexion au MCP' })
    expect(await within(notice).findByText('Vous êtes connecté à « Notion ».')).toBeInTheDocument()

    await user.click(within(notice).getByRole('button', { name: 'Fermer' }))

    expect(screen.queryByRole('group', { name: 'Retour de la connexion au MCP' })).not.toBeInTheDocument()
  })

  it.each([
    ['companion_mcp_oauth_denied', /refusée ou abandonnée chez l’éditeur du MCP/],
    ['companion_mcp_oauth_state', /n’est plus valable .* recommencez depuis « Se connecter »/],
    // Un texte qui n'est pas un refus de ce parcours (adresse écrite par quelqu'un
    // d'autre) : l'échec générique, jamais un autre message de l'application.
    ['account_disabled', /La connexion au MCP n’a pas abouti/],
    ['<b>x</b>', /La connexion au MCP n’a pas abouti/],
  ])('retour de l’éditeur refusé (%s) : la raison s’affiche', async (code, message) => {
    setup({ catalog: [entry()] }, vi.fn(), `/companion-personalization?mcp_error=${encodeURIComponent(code)}`)
    const notice = await screen.findByRole('group', { name: 'Retour de la connexion au MCP' })
    expect(within(notice).getByText(message)).toBeInTheDocument()
    expect(within(notice).queryByRole('status')).not.toBeInTheDocument()
  })

  it('aucune route ne prend d’identifiant d’utilisateur', async () => {
    const { calls } = setup({ catalog: [entry()] })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })
    await user.click(within(card).getByRole('checkbox', { name: 'Activer pour mon compagnon' }))
    await waitFor(() => expect(writes(calls)).toHaveLength(1))
    for (const call of calls) {
      expect(call.path.startsWith(MINE)).toBe(true)
      expect(call.path).not.toMatch(/user/)
      expect(JSON.stringify(call.body ?? {})).not.toMatch(/user/)
    }
  })
})

// Ticket 61153ea5, comme 223f2395 pour le compagnon : pendant une composition (japonais,
// chinois, coréen), Entrée valide la proposition de caractères, pas le champ.
const COMPOSING = [
  ['composition en cours (Chrome, Edge)', { key: 'Enter', keyCode: 229, isComposing: true }],
  ['validation de composition sous Safari (code 229, isComposing faux)', { key: 'Enter', keyCode: 229 }],
] as const

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)))

describe('Mes MCP : Entrée pendant une composition (IME) ne valide rien (ticket 61153ea5)', () => {
  it.each(COMPOSING)('proposer un MCP, %s : rien n’est proposé ; l’Entrée suivante propose', async (_name, keyEvent) => {
    const { calls } = setup()
    const user = userEvent.setup()
    const form = await screen.findByRole('group', { name: 'Proposer un MCP' })
    await user.type(within(form).getByLabelText('Adresse du MCP (URL)'), 'https://docs.test/mcp')
    const label = within(form).getByLabelText('Libellé du MCP')
    await user.type(label, 'ドキュメント')
    // L'action par défaut (valider la proposition de caractères) n'est pas empêchée.
    expect(fireEvent.keyDown(label, keyEvent)).toBe(true)
    await settle()
    expect(writes(calls)).toHaveLength(0)
    await user.type(label, '{Enter}')
    await waitFor(() => expect(writes(calls)).toHaveLength(1))
  })

  it.each(COMPOSING)('jeton d’accès, %s : rien n’est envoyé ; l’Entrée suivante l’enregistre', async (_name, keyEvent) => {
    const { calls } = setup({ catalog: [entry({ enabled: true })] })
    const user = userEvent.setup()
    const card = await screen.findByRole('group', { name: 'Notion' })
    const field = within(card).getByLabelText('Jeton d’accès')
    await user.type(field, TOKEN)
    expect(fireEvent.keyDown(field, keyEvent)).toBe(true)
    await settle()
    expect(writes(calls)).toHaveLength(0)
    await user.type(field, '{Enter}')
    await waitFor(() =>
      expect(writes(calls)).toEqual([{ path: `${MINE}/servers/s1/access/token`, method: 'POST', body: { token: TOKEN } }]),
    )
  })
})

// Ticket 21ea221f : accès global (fourni par l'administrateur pour tout le monde),
// individuel, ou les deux. La section ne montre que ce que la personne peut faire.
describe('Mes MCP : accès global', () => {
  const GLOBAL_TOOLS = [{ name: 'search', read_only: true }]

  it('accès global seul : allumé sans démarche, ses outils, aucun accès à brancher ; l’éteindre pour soi', async () => {
    const { calls } = setup({
      catalog: [entry({ enabled: true, individual: false, uses: 'global', global: { state: 'ok', tools: GLOBAL_TOOLS } })],
    })
    const user = userEvent.setup()
    const panel = await screen.findByRole('group', { name: 'Notion' })
    expect(within(panel).getByText('Accès global fourni par l’administrateur, 1 outil autorisé : search')).toBeInTheDocument()
    expect(within(panel).getByText(/décochez pour l’éteindre pour vous seul/)).toBeInTheDocument()
    // Rien à brancher : ni jeton, ni connexion, ni la liste des outils de l'individuel.
    expect(within(panel).queryByRole('group', { name: 'Mon accès à Notion' })).not.toBeInTheDocument()
    expect(within(panel).queryByText(/create_page/)).not.toBeInTheDocument()
    const toggle = within(panel).getByRole('checkbox', { name: 'Activer pour mon compagnon' })
    expect(toggle).toBeChecked()
    await user.click(toggle)
    await waitFor(() => expect(toggle).not.toBeChecked())
    expect(writes(calls)).toEqual([{ path: `${MINE}/servers/s1/activation`, method: 'PUT', body: { enabled: false } }])
  })

  it('les deux : les outils de chaque accès, et de quoi brancher le sien, qui remplace le global', async () => {
    setup({
      catalog: [entry({ enabled: true, individual: true, uses: 'global', global: { state: 'ok', tools: GLOBAL_TOOLS } })],
    })
    const panel = await screen.findByRole('group', { name: 'Notion' })
    expect(within(panel).getByText('Accès global fourni par l’administrateur, 1 outil autorisé : search')).toBeInTheDocument()
    expect(within(panel).getByText('Avec votre propre accès, 2 outils autorisés : search, create_page')).toBeInTheDocument()
    expect(within(panel).getByText(/il remplace l’accès global pour vous/)).toBeInTheDocument()
    expect(within(panel).getByRole('group', { name: 'Mon accès à Notion' })).toBeInTheDocument()
    // Sans accès individuel, ce n'est pas une erreur : l'accès global prend le relais.
    expect(within(panel).queryByText(/ce MCP est ignoré à l’ouverture de vos sessions/)).not.toBeInTheDocument()
  })

  it('accès global indisponible : le message le dit, seulement s’il est celui que la session prend', async () => {
    setup({
      catalog: [
        entry({ enabled: true, individual: false, uses: 'global', global: { state: 'unavailable', tools: GLOBAL_TOOLS } }),
        entry({
          id: 's2',
          label: 'Jira',
          enabled: true,
          uses: 'individual',
          access: access({ state: 'ok', kind: 'token' }),
          global: { state: 'unavailable', tools: GLOBAL_TOOLS },
        }),
      ],
    })
    const notion = await screen.findByRole('group', { name: 'Notion' })
    expect(within(notion).getByRole('alert')).toHaveTextContent('L’accès global à ce MCP est indisponible pour le moment')
    const jira = screen.getByRole('group', { name: 'Jira' })
    expect(within(jira).queryByText(/L’accès global à ce MCP est indisponible/)).not.toBeInTheDocument()
  })
})
