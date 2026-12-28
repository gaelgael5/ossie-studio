import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ForgesPage } from './ForgesPage'
import { salesforceNavigation } from './SalesforcePopup'
import { stubSessionFetch } from '../sessionStub'

// Ticket 8f6ce237 — connexion Salesforce : compte technique et connexion utilisateur.
// L'org est simulée : seules les réponses de l'API d'Ossie-studio sont jouées ici.

const SALESFORCE = {
  engine: 'salesforce',
  secret_category: 'salesforce',
  secret_kind: 'masked',
  target_field: 'domain',
  fields: [
    { name: 'domain', kind: 'text', default: '', required: true, options: [] },
    { name: 'client_id', kind: 'text', default: '', required: true, options: [] },
    { name: 'mode', kind: 'select', default: 'client_credentials', required: true, options: ['client_credentials', 'user'] },
  ],
}
const CALLBACK = 'https://ossie.example/api/db-connections/salesforce/oauth/callback'
const AUTHORIZE = 'https://acme.my.salesforce.com/services/oauth2/authorize?response_type=code&state=abc'

function row(over: Record<string, unknown> = {}) {
  return {
    id: 'sf-1',
    label: 'Org Acme',
    slug: 'org-acme',
    engine: 'salesforce',
    target: 'https://acme.my.salesforce.com',
    identity: 'integration@acme.example',
    server_version: 'API v68.0',
    last_status: 'valid',
    last_error_code: null,
    last_checked_at: null,
    secret_slug: 'sf-app',
    secret_label: 'Secret Salesforce',
    secret_used_by_others: 0,
    details: { mode: 'client_credentials', org_id: '00D5g000004XyZaEAK', org_name: 'Acme SAS', api_version: '68.0' },
    ...over,
  }
}

interface Call {
  method: string
  path: string
  body: unknown
}

function setup(options: { url?: string; rows?: unknown[]; refuse?: Record<string, string> } = {}) {
  const calls: Call[] = []
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null })
      let status = 200
      let body: unknown = {}
      const refused = options.refuse?.[`${method} ${path}`]
      if (refused) {
        status = 400
        body = { error: refused }
      } else if (method === 'POST' && path === '/api/db-connections/salesforce/oauth/start') body = { url: AUTHORIZE }
      else if (path === '/api/db-connections/salesforce/setup')
        body = { callback_url: CALLBACK, scopes: ['api', 'refresh_token'], api_version: '68.0' }
      else if (path === '/api/connections') body = { connections: [] }
      else if (path === '/api/connections/spaces') body = { spaces: [{ id: 's1', name: 'Librairie' }] }
      else if (path === '/api/connections/forges') body = { forges: [] }
      else if (path.startsWith('/api/me/secrets/choices'))
        body = { secrets: [{ slug: 'sf-app', label: 'Secret Salesforce', category: 'salesforce' }] }
      else if (path === '/api/db-connections') body = { connections: options.rows ?? [] }
      else if (path === '/api/db-connections/engines') body = { engines: [SALESFORCE] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  function Where() {
    return <output data-testid="search">{useLocation().search}</output>
  }
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.url ?? '/forges']}>
        <ForgesPage />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

async function openPopup() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: '+ Ajouter une base' }))
  await user.click(await screen.findByRole('button', { name: /^Salesforce —/ }))
  const dialog = await screen.findByRole('dialog', { name: 'Connexion à une org Salesforce' })
  return { user, dialog }
}

async function fill(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.type(within(dialog).getByLabelText('Libellé'), 'Org Acme')
  // Ticket 88bc0595 : la connexion est déclarée dans un espace.
  await within(dialog).findByRole('option', { name: 'Librairie' })
  await user.selectOptions(within(dialog).getByLabelText('Espace'), 's1')
  await user.type(within(dialog).getByLabelText("Adresse de l'org (My Domain)"), 'https://acme.my.salesforce.com')
  await user.type(within(dialog).getByLabelText('Clé consommateur (Consumer Key)'), '3MVG9cle')
  await within(dialog).findByRole('option', { name: 'Secret Salesforce (sf-app)' })
  await user.selectOptions(within(dialog).getByLabelText('Secret consommateur (Consumer Secret)'), 'sf-app')
}

let go: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  sessionStorage.clear()
  go = vi.spyOn(salesforceNavigation, 'go').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  go.mockRestore()
})

describe('Connexion Salesforce (ticket 8f6ce237)', () => {
  it('compte technique : vérifié puis enregistré, comme une connexion de base', async () => {
    const calls = setup()
    const { user, dialog } = await openPopup()
    // La popup dit ce qu'il faut créer côté Salesforce : une External Client App.
    expect(within(dialog).getByText(/External Client App créée dans l'org/)).toBeInTheDocument()
    expect(within(dialog).getByRole('radio', { name: 'Compte technique' })).toBeChecked()
    // Compte technique : pas d'adresse de retour à déclarer.
    expect(within(dialog).queryByTestId('sf-callback-url')).not.toBeInTheDocument()
    await fill(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Vérifier et enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const created = calls.find((c) => c.method === 'POST' && c.path === '/api/db-connections')
    expect(created?.body).toEqual({
      label: 'Org Acme',
      slug: 'org-acme',
      engine: 'salesforce',
      params: { domain: 'https://acme.my.salesforce.com', client_id: '3MVG9cle', mode: 'client_credentials' },
      secret_slug: 'sf-app',
      space_id: 's1',
    })
    expect(go).not.toHaveBeenCalled()
  })

  it('compte technique : chaque refus se dit dans la popup, qui reste ouverte', async () => {
    setup({ refuse: { 'POST /api/db-connections': 'sf_flow_disabled' } })
    const { user, dialog } = await openPopup()
    await fill(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Vérifier et enregistrer' }))
    expect(await within(dialog).findByText(/le flux « client credentials » n'est pas activé/)).toBeInTheDocument()
    expect(dialog).toBeInTheDocument()
  })

  it('connexion utilisateur : part chez Salesforce, sans rien enregistrer', async () => {
    const calls = setup()
    const { user, dialog } = await openPopup()
    await fill(user, dialog)
    await user.click(within(dialog).getByRole('radio', { name: 'Connexion utilisateur' }))
    // L'adresse de retour à déclarer dans l'External Client App, et l'avertissement sur les droits.
    expect(await within(dialog).findByText(CALLBACK)).toBeInTheDocument()
    expect(within(dialog).getByText(/ne lira que ce que vos droits Salesforce vous laissent voir/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Se connecter avec Salesforce' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith(AUTHORIZE))
    const started = calls.find((c) => c.path === '/api/db-connections/salesforce/oauth/start')
    expect(started?.body).toEqual({
      label: 'Org Acme',
      slug: 'org-acme',
      domain: 'https://acme.my.salesforce.com',
      client_id: '3MVG9cle',
      secret_slug: 'sf-app',
      space_id: 's1',
    })
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/db-connections')).toBe(false)
    // Ce qui est gardé pour le retour : la saisie en clair, jamais une valeur de secret.
    expect(JSON.parse(sessionStorage.getItem('ossie.salesforceDraft') ?? '{}')).toEqual({
      label: 'Org Acme',
      slug: 'org-acme',
      domain: 'https://acme.my.salesforce.com',
      clientId: '3MVG9cle',
      secretSlug: 'sf-app',
      spaceId: 's1',
    })
  })

  it('connexion utilisateur : une saisie refusée au départ ne quitte pas la page', async () => {
    setup({ refuse: { 'POST /api/db-connections/salesforce/oauth/start': 'sf_domain_invalid' } })
    const { user, dialog } = await openPopup()
    await fill(user, dialog)
    await user.click(within(dialog).getByRole('radio', { name: 'Connexion utilisateur' }))
    await user.click(within(dialog).getByRole('button', { name: 'Se connecter avec Salesforce' }))
    expect(await within(dialog).findByText(/il faut l'adresse « My Domain » de l'org/)).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
    expect(sessionStorage.getItem('ossie.salesforceDraft')).toBeNull()
  })

  it('retour après un abandon : la popup se rouvre avec la saisie et le message', async () => {
    sessionStorage.setItem(
      'ossie.salesforceDraft',
      JSON.stringify({ label: 'Org Acme', slug: 'org-acme', domain: 'https://acme.my.salesforce.com', clientId: '3MVG9cle', secretSlug: 'sf-app' }),
    )
    setup({ url: '/forges?sf_error=sf_oauth_denied' })
    const dialog = await screen.findByRole('dialog', { name: 'Connexion à une org Salesforce' })
    expect(within(dialog).getByText("Connexion abandonnée ou refusée chez Salesforce. Rien n'a été enregistré.")).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Libellé')).toHaveValue('Org Acme')
    expect(within(dialog).getByLabelText("Adresse de l'org (My Domain)")).toHaveValue('https://acme.my.salesforce.com')
    expect(within(dialog).getByRole('radio', { name: 'Connexion utilisateur' })).toBeChecked()
    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    // Le résultat est retiré de l'adresse, et la saisie gardée effacée.
    expect(screen.getByTestId('search')).toHaveTextContent('')
    expect(sessionStorage.getItem('ossie.salesforceDraft')).toBeNull()
    expect(screen.queryByText(/Connexion abandonnée/)).not.toBeInTheDocument()
  })

  it('retour réussi : la page dit au nom de qui la collecte tournera', async () => {
    sessionStorage.setItem('ossie.salesforceDraft', JSON.stringify({ label: 'x' }))
    setup({
      url: '/forges?sf_connected=sf-1',
      rows: [row({ identity: 'moi@acme.example', details: { mode: 'user', org_id: '00D5g000004XyZaEAK', org_name: 'Acme SAS', api_version: '68.0' } })],
    })
    const note = await screen.findByText('Connexion « Org Acme » enregistrée. La collecte tournera au nom de moi@acme.example.')
    expect(note).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(sessionStorage.getItem('ossie.salesforceDraft')).toBeNull())
    const group = screen.getByRole('group', { name: 'Retour de Salesforce' })
    await userEvent.setup().click(within(group).getByRole('button', { name: 'Fermer' }))
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Retour de Salesforce' })).not.toBeInTheDocument())
    expect(screen.getByTestId('search')).toHaveTextContent('')
  })

  it("retour : un code inconnu ne s'affiche jamais tel quel", async () => {
    setup({ url: '/forges?sf_error=%3Cb%3Epirate%3C%2Fb%3E' })
    const group = await screen.findByRole('group', { name: 'Retour de Salesforce' })
    expect(within(group).getByText('Salesforce a refusé la connexion.')).toBeInTheDocument()
    // (Seule la sonde d'adresse du test le montre encore : la page, non.)
    expect(within(group).queryByText(/pirate/)).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('la liste dit le mode, l’org, l’utilisateur de collecte et la version d’API', async () => {
    setup({ rows: [row()] })
    const line = (await screen.findByText('Org Acme')).closest('tr') as HTMLElement
    expect(within(line).getByText('Compte technique')).toBeInTheDocument()
    expect(within(line).getByText('Acme SAS')).toBeInTheDocument()
    expect(within(line).getByText('00D5g000004XyZaEAK')).toBeInTheDocument()
    expect(within(line).getByText('Collecte au nom de integration@acme.example')).toBeInTheDocument()
    expect(within(line).getByText('API v68.0')).toBeInTheDocument()
    // Pas de reconnexion pour un compte technique.
    expect(within(line).queryByRole('button', { name: 'Se reconnecter' })).not.toBeInTheDocument()
  })

  it('jeton révoqué : « Se reconnecter » repart chez Salesforce pour cette connexion', async () => {
    const user = userEvent.setup()
    const details = { mode: 'user', org_id: '00D5g000004XyZaEAK', org_name: 'Acme SAS', api_version: '68.0' }
    const calls = setup({
      rows: [
        row({ id: 'sf-ok', label: 'Valide', slug: 'valide', details }),
        row({ id: 'sf-ko', label: 'Révoquée', slug: 'revoquee', identity: 'moi@acme.example', last_status: 'error', last_error_code: 'sf_token_revoked', details }),
        row({ id: 'sf-tech', label: 'Technique', slug: 'technique', last_status: 'error', last_error_code: 'sf_flow_disabled' }),
      ],
    })
    const revoked = (await screen.findByText('Révoquée')).closest('tr') as HTMLElement
    expect(within(revoked).getByText('Connexion utilisateur')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Se reconnecter' })).toHaveLength(1)
    await user.click(within(revoked).getByRole('button', { name: 'Se reconnecter' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith(AUTHORIZE))
    const started = calls.find((c) => c.path === '/api/db-connections/salesforce/oauth/start')
    expect(started?.body).toEqual({ reconnect: 'sf-ko' })
  })

  it('retour d’une reconnexion refusée : le message, sans popup', async () => {
    setup({ url: '/forges?sf_error=sf_org_mismatch', rows: [row()] })
    const group = await screen.findByRole('group', { name: 'Retour de Salesforce' })
    expect(within(group).getByText(/une autre org que celle de cette connexion/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
