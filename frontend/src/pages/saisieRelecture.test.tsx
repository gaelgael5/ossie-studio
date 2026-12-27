import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api } from '../apiClient'
import type { AppSetting, CompanionsAdmin, ExportTheme, MailServer, ParsingPlugin, PublicUrlState } from '../apiClient'
import { CompanionsPage } from './CompanionsPage'
import { ExportThemePage } from './ExportThemePage'
import { MailServerPage } from './MailServerPage'
import { ParametersPage } from './ParametersPage'
import { ParsingPluginsPage } from './ParsingPluginsPage'

// Cause B (ticket a4bc300a) : les pages de réglages gardent la saisie à part de la lecture
// (`useFormEdits`). Une relecture qui change la valeur enregistrée ne remplace plus ce qui
// est tapé, un champ non modifié suit la lecture, et une frappe faite pendant l'envoi est
// encore là au retour.

vi.mock('../hooks', () => ({
  useSession: () => ({
    data: {
      authenticated: true,
      is_admin: true,
      capabilities: ['admin', 'settings:read', 'settings:write', 'secrets:write', 'companions:read', 'companions:write'],
    },
  }),
}))

/** Une réponse qu'on rend quand on veut : pour taper pendant l'envoi. */
function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

function renderPage(page: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  )
  // Une relecture en arrière-plan (retour sur la fenêtre, invalidation).
  return () => client.invalidateQueries()
}

beforeEach(() => {
  // Les sections voisines (modèles de mails, administration des compagnons) lisent ailleurs.
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let out: unknown = {}
      if (path.startsWith('/api/mail/templates')) out = { messages: [] }
      else if (path === '/api/admin/companion-roles') out = { roles: [], limits: { label: 80, description: 300, instructions: 20000 } }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(out)) })
    }),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Couleurs des exports', () => {
  const DEFAULTS = { node_fill: '#ffffff', line: '#4f626e', layer_application: '#0072b2' }
  let colors: Record<string, string>
  beforeEach(() => {
    colors = { ...DEFAULTS }
    vi.spyOn(api, 'getMermaidTheme').mockImplementation(() =>
      Promise.resolve({ colors: { ...colors }, defaults: DEFAULTS, changed: [] } as ExportTheme),
    )
  })

  it('une écriture faite ailleurs ne remplace pas la couleur changée ; les autres suivent la lecture', async () => {
    const relire = renderPage(<ExportThemePage />)
    const app = await screen.findByLabelText('Application')
    fireEvent.input(app, { target: { value: '#123456' } })
    colors = { ...colors, layer_application: '#abcdef', line: '#111111' }
    await relire()
    await waitFor(() => expect(screen.getByLabelText('Liens')).toHaveValue('#111111'))
    expect(screen.getByLabelText('Application')).toHaveValue('#123456')
  })

  it('une couleur changée pendant l’envoi est encore là au retour', async () => {
    const answer = deferred<ExportTheme>()
    const save = vi.spyOn(api, 'setMermaidTheme').mockReturnValue(answer.promise)
    renderPage(<ExportThemePage />)
    fireEvent.input(await screen.findByLabelText('Application'), { target: { value: '#123456' } })
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ ...DEFAULTS, layer_application: '#123456' }))
    fireEvent.input(screen.getByLabelText('Application'), { target: { value: '#654321' } })
    colors = { ...colors, layer_application: '#123456' }
    answer.resolve({ colors: { ...colors }, defaults: DEFAULTS, changed: ['layer_application'] })
    await screen.findByText('Couleurs enregistrées : elles valent pour les prochains exports.')
    expect(screen.getByLabelText('Application')).toHaveValue('#654321')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })

  it('la couleur changée ici et ailleurs : l’avis le dit, « Recharger » montre celle du serveur', async () => {
    const relire = renderPage(<ExportThemePage />)
    fireEvent.input(await screen.findByLabelText('Application'), { target: { value: '#123456' } })
    colors = { ...colors, layer_application: '#abcdef' }
    await relire()
    expect(await screen.findByText(/Ce contenu a été modifié ailleurs/)).toBeInTheDocument()
    expect(screen.getByLabelText('Application')).toHaveValue('#123456')
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(screen.getByLabelText('Application')).toHaveValue('#abcdef')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })
})

describe('Paramètres', () => {
  const SETTING: AppSetting = {
    key: 'document_max_bytes',
    value: 204800,
    default: 204800,
    minimum: 1024,
    maximum: 10485760,
    source: 'config',
    updated_at: null,
    updated_by: null,
  } as AppSetting
  let state: { title: string; url: string; hosts: string[]; bytes: number }
  beforeEach(() => {
    state = { title: 'Acme', url: '', hosts: [], bytes: 204800 }
    vi.spyOn(api, 'getAppTitle').mockImplementation(() => Promise.resolve({ title: state.title }))
    vi.spyOn(api, 'getPublicUrl').mockImplementation(() =>
      Promise.resolve({
        public_url: state.url,
        public_url_configured: '',
        public_url_effective: state.url,
        public_url_source: 'page',
      } as PublicUrlState),
    )
    vi.spyOn(api, 'getImportApiHosts').mockImplementation(() => Promise.resolve({ hosts: state.hosts }))
    vi.spyOn(api, 'listSettings').mockImplementation(() => Promise.resolve({ settings: [{ ...SETTING, value: state.bytes }] }))
  })

  it('une écriture faite ailleurs ne remplace la saisie d’aucune ligne', async () => {
    const relire = renderPage(<ParametersPage />)
    const user = userEvent.setup()
    const size = await screen.findByLabelText('Taille maximale d’un document écrit par un agent')
    await user.clear(size)
    await user.type(size, '300')
    await user.type(screen.getByLabelText('Nom de l’application'), ' Studio')
    await user.type(screen.getByLabelText('Adresse publique de l’application'), 'https://studio.example.com')
    await user.type(screen.getByLabelText('Adresses internes des imports par API'), 'api.example.org')
    state = { title: 'Globex', url: 'https://other.example.org', hosts: ['10.0.0.0/8'], bytes: 409600 }
    await relire()
    // Les lectures sont revenues : l'adresse utilisée, montrée en lecture, a changé.
    await screen.findByText(/other\.example\.org/)
    expect(screen.getByLabelText('Taille maximale d’un document écrit par un agent')).toHaveValue('300')
    expect(screen.getByLabelText('Nom de l’application')).toHaveValue('Acme Studio')
    expect(screen.getByLabelText('Adresse publique de l’application')).toHaveValue('https://studio.example.com')
    expect(screen.getByLabelText('Adresses internes des imports par API')).toHaveValue('api.example.org')
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    const answer = deferred<{ title: string }>()
    const save = vi.spyOn(api, 'saveAppTitle').mockReturnValue(answer.promise)
    renderPage(<ParametersPage />)
    const user = userEvent.setup()
    const box = await screen.findByLabelText('Nom de l’application')
    await waitFor(() => expect(box).toHaveValue('Acme'))
    await user.type(box, ' Studio')
    await user.click(screen.getByRole('button', { name: 'Enregistrer le nom de l’application' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith('Acme Studio'))
    await user.type(box, ' Pro')
    state.title = 'Acme Studio'
    answer.resolve({ title: 'Acme Studio' })
    await screen.findByText(/enregistré/i)
    expect(screen.getByLabelText('Nom de l’application')).toHaveValue('Acme Studio Pro')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })

  it('chaque ligne modifiée ici et ailleurs : l’avis le dit, « Recharger » montre la valeur du serveur', async () => {
    const relire = renderPage(<ParametersPage />)
    const user = userEvent.setup()
    const size = await screen.findByLabelText('Taille maximale d’un document écrit par un agent')
    await waitFor(() => expect(screen.getByLabelText('Nom de l’application')).toHaveValue('Acme'))
    await user.clear(size)
    await user.type(size, '300')
    await user.type(screen.getByLabelText('Nom de l’application'), ' Studio')
    await user.type(screen.getByLabelText('Adresse publique de l’application'), 'https://studio.example.com')
    await user.type(screen.getByLabelText('Adresses internes des imports par API'), 'api.example.org')
    state = { title: 'Globex', url: 'https://other.example.org', hosts: ['10.0.0.0/8'], bytes: 409600 }
    await relire()
    await waitFor(() => expect(screen.getAllByText(/Ce contenu a été modifié ailleurs/)).toHaveLength(4))
    for (const button of screen.getAllByRole('button', { name: 'Recharger' })) await user.click(button)
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
    expect(screen.getByLabelText('Taille maximale d’un document écrit par un agent')).toHaveValue('400')
    expect(screen.getByLabelText('Nom de l’application')).toHaveValue('Globex')
    expect(screen.getByLabelText('Adresse publique de l’application')).toHaveValue('https://other.example.org')
    expect(screen.getByLabelText('Adresses internes des imports par API')).toHaveValue('10.0.0.0/8')
  })
})

describe('Greffons d’analyse', () => {
  let value: string
  let version: string
  const plugin = (): ParsingPlugin => ({
    id: 'librairie',
    label: 'Catalogue de la librairie',
    version,
    cible: 'catalogue',
    globs: ['*.csv'],
    parametres: [{ slug: 'separateur', label: 'Séparateur', doc: '', type: 'str', default: ';', value }],
  })
  beforeEach(() => {
    value = ';'
    version = '1.0'
    vi.spyOn(api, 'listParsingPlugins').mockImplementation(() => Promise.resolve({ plugins: [plugin()] }))
  })

  it('une écriture faite ailleurs ne remplace pas la saisie', async () => {
    const relire = renderPage(<ParsingPluginsPage />)
    const user = userEvent.setup()
    const box = await screen.findByLabelText('Séparateur')
    await user.clear(box)
    await user.type(box, '|')
    value = ','
    version = '1.1'
    await relire()
    await screen.findByText('librairie · 1.1')
    expect(screen.getByLabelText('Séparateur')).toHaveValue('|')
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    const answer = deferred<unknown>()
    const save = vi.spyOn(api, 'setPluginParam').mockReturnValue(answer.promise as never)
    renderPage(<ParsingPluginsPage />)
    const user = userEvent.setup()
    const box = await screen.findByLabelText('Séparateur')
    await user.clear(box)
    await user.type(box, '|')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith('librairie', 'separateur', '|'))
    await user.type(box, '|')
    value = '|'
    answer.resolve({})
    await waitFor(() => expect(api.listParsingPlugins).toHaveBeenCalledTimes(2))
    expect(screen.getByLabelText('Séparateur')).toHaveValue('||')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })

  it('la valeur modifiée ici et ailleurs : l’avis le dit, « Recharger » montre celle du serveur', async () => {
    const relire = renderPage(<ParsingPluginsPage />)
    const user = userEvent.setup()
    const box = await screen.findByLabelText('Séparateur')
    await user.clear(box)
    await user.type(box, '|')
    value = ','
    await relire()
    expect(await screen.findByText(/Ce contenu a été modifié ailleurs/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(screen.getByLabelText('Séparateur')).toHaveValue(',')
  })
})

describe('Serveur de mail', () => {
  let server: MailServer
  beforeEach(() => {
    server = {
      enabled: false,
      url: '',
      secret_slug: null,
      from_email: '',
      from_name: 'Acme',
      secrets: [{ slug: 'listmonk', label: 'Listmonk' }],
      templates: { expected: 10, synced: [] },
    }
    vi.spyOn(api, 'getMailServer').mockImplementation(() => Promise.resolve({ ...server }))
  })

  it('une écriture faite ailleurs ne remplace pas la saisie ; un champ non modifié suit la lecture', async () => {
    const relire = renderPage(<MailServerPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://mail.example.com')
    server = { ...server, url: 'https://other.example.org', from_name: 'Globex' }
    await relire()
    await waitFor(() => expect(screen.getByLabelText('Nom de l’expéditeur')).toHaveValue('Globex'))
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://mail.example.com')
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    const answer = deferred<MailServer>()
    const save = vi.spyOn(api, 'saveMailServer').mockReturnValue(answer.promise)
    renderPage(<MailServerPage />)
    const user = userEvent.setup()
    const url = await screen.findByLabelText('Adresse de Listmonk')
    await user.type(url, 'https://mail.example')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(url, '.com')
    server = { ...server, url: 'https://mail.example' }
    answer.resolve({ ...server })
    await screen.findByText('Réglage enregistré.')
    await waitFor(() => expect(api.getMailServer).toHaveBeenCalledTimes(2))
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://mail.example.com')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })

  it('l’adresse modifiée ici et ailleurs : l’avis le dit, « Recharger » montre celle du serveur', async () => {
    const relire = renderPage(<MailServerPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://mail.example.com')
    server = { ...server, url: 'https://other.example.org' }
    await relire()
    expect(await screen.findByText(/Ce contenu a été modifié ailleurs/)).toBeInTheDocument()
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://mail.example.com')
    await user.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://other.example.org')
  })
})

describe('Compagnons, réglages d’un compagnon', () => {
  let admin: CompanionsAdmin
  const companion = (patch: Record<string, unknown> = {}) =>
    ({
      companions: [
        {
          id: 'assistant',
          label: 'Assistant',
          app_requires: ['github_oauth_app'],
          accepted: false,
          client_id: '',
          secret_slug: null,
          missing: [],
          callback_url: 'https://studio.example.com/callback',
          turn_idle_minutes: 10,
          queue_max: 3,
          ...patch,
        },
      ],
      secrets: [{ slug: 'app', label: 'Application' }],
      secret_category: 'github_oauth',
      turn_bounds: { turn_idle_minutes: { min: 1, max: 60, default: 10 }, queue_max: { min: 1, max: 10, default: 3 } },
    }) as unknown as CompanionsAdmin
  beforeEach(() => {
    admin = companion()
    vi.spyOn(api, 'getCompanionsAdmin').mockImplementation(() => Promise.resolve(admin))
  })

  it('une écriture faite ailleurs ne remplace pas la saisie ; un champ non modifié suit la lecture', async () => {
    const relire = renderPage(<CompanionsPage />)
    const user = userEvent.setup()
    const panel = await screen.findByRole('region', { name: 'Assistant' })
    await user.type(within(panel).getByLabelText('Identifiant client (Client ID)'), 'Iv1.abc')
    admin = companion({ client_id: 'autre', queue_max: 5 })
    await relire()
    await waitFor(() => expect(within(panel).getByLabelText('Messages en attente au plus')).toHaveValue(5))
    expect(within(panel).getByLabelText('Identifiant client (Client ID)')).toHaveValue('Iv1.abc')
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    const answer = deferred<CompanionsAdmin>()
    const save = vi.spyOn(api, 'saveCompanionSettings').mockReturnValue(answer.promise)
    renderPage(<CompanionsPage />)
    const user = userEvent.setup()
    const panel = await screen.findByRole('region', { name: 'Assistant' })
    const box = within(panel).getByLabelText('Identifiant client (Client ID)')
    await user.type(box, 'Iv1')
    await user.click(within(panel).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(box, '.abc')
    admin = companion({ client_id: 'Iv1' })
    answer.resolve(admin)
    await within(panel).findByText('Réglage enregistré.')
    expect(within(panel).getByLabelText('Identifiant client (Client ID)')).toHaveValue('Iv1.abc')
    expect(screen.queryByText(/Ce contenu a été modifié ailleurs/)).toBeNull()
  })

  it('l’identifiant modifié ici et ailleurs : l’avis le dit, « Recharger » montre celui du serveur', async () => {
    const relire = renderPage(<CompanionsPage />)
    const user = userEvent.setup()
    const panel = await screen.findByRole('region', { name: 'Assistant' })
    await user.type(within(panel).getByLabelText('Identifiant client (Client ID)'), 'Iv1.abc')
    admin = companion({ client_id: 'autre' })
    await relire()
    expect(await within(panel).findByText(/Ce contenu a été modifié ailleurs/)).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Recharger' }))
    expect(within(panel).getByLabelText('Identifiant client (Client ID)')).toHaveValue('autre')
  })
})
