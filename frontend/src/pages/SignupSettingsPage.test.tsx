import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { SignupSettingsPage } from './SignupSettingsPage'
import { ELSEWHERE, renderUnderDataRouter } from './leaveGuardTesting'

// Ticket 1061cd69 : la page « Inscriptions ».

const SETTINGS = {
  signup_enabled: false,
  profile_id: null,
  reset_enabled: false,
  link_minutes: 60,
  public_url: '',
  public_url_configured: 'http://192.0.2.20:8083',
  public_url_effective: 'http://192.0.2.20:8083',
  public_url_source: 'config',
  profiles: [{ id: 'p1', name: 'Lecteur' }],
  offered: { signup: false, reset: false, suspended: null },
}

function setup(settings: object = SETTINGS) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === '/api/session') body = { user: { email: 'a@b.c' }, capabilities: ['settings:read', 'settings:write'] }
      else if (path === '/api/signup/configs') body = { configs: [], teams: [], profiles: [] }
      else if (path === '/api/signup/settings') {
        if (init?.method === 'PUT') puts.push(JSON.parse(String(init.body)))
        body = settings
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SignupSettingsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Inscriptions', () => {
  it('accepter les inscriptions : profil, mot de passe oublié, durée ; plus de « Domaines permis »', async () => {
    const puts = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Accepter les inscriptions' }))
    await user.selectOptions(screen.getByLabelText('Profil attribué'), 'p1')
    // Ticket 572f1c2e : « Domaines permis » est absorbé par les configurations d'inscription.
    expect(screen.queryByLabelText('Domaines permis')).not.toBeInTheDocument()
    expect(await screen.findByText(/Aucune configuration : aucune restriction/)).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Proposer « Mot de passe oublié ? »' }))
    const minutes = screen.getByLabelText('Durée de validité des liens (minutes)')
    await user.clear(minutes)
    await user.type(minutes, '30')
    expect(screen.getByText(/http:\/\/192\.0\.2\.20:8083 \(configuration du serveur\)/)).toBeInTheDocument()
    // L'adresse publique se règle sur la page Paramètres : ici, lecture et lien seulement.
    expect(screen.queryByLabelText('Adresse publique de l’application')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'La régler dans Réglages › Paramètres' })).toHaveAttribute('href', '/reglages?section=parametres')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({
      signup_enabled: true,
      profile_id: 'p1',
      reset_enabled: true,
      link_minutes: 30,
    })
  })

  // Ticket A2-bis (epic 0dcc66bc) : accepter les inscriptions peut être refusé à un
  // non-administrateur quand de nouveaux comptes recevraient plus que ses droits ; l'écran le
  // dit et renvoie à un administrateur.
  it('accepter les inscriptions refusé au-delà de ses droits : affiche le texte de la page Inscriptions', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (path === '/api/signup/settings' && init?.method === 'PUT') {
          const refused = { error: 'grant_exceeds_own_rights' }
          return Promise.resolve({ ok: false, status: 403, text: () => Promise.resolve(JSON.stringify(refused)) })
        }
        let body: unknown = {}
        if (path === '/api/session') body = { user: { email: 'a@b.c' }, capabilities: ['settings:read', 'settings:write'] }
        else if (path === '/api/signup/configs') body = { configs: [], teams: [], profiles: [] }
        else if (path === '/api/signup/settings') body = SETTINGS
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <SignupSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Accepter les inscriptions' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/Sur la page Inscriptions, la règle vaut aussi pour ce que recevront les nouveaux comptes/)).toBeInTheDocument()
    expect(screen.getByText(/Demandez à un administrateur de faire ce changement/)).toBeInTheDocument()
    expect(screen.queryByText('Réglage enregistré.')).not.toBeInTheDocument()
  })

  it('acceptées mais suspendues faute de serveur de mail : la page le dit et renvoie au serveur de mail', async () => {
    setup({ ...SETTINGS, signup_enabled: true, profile_id: 'p1', offered: { signup: false, reset: false, suspended: 'mail' } })
    expect(await screen.findByText(/suspendues : le serveur de mail est désactivé/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Serveur de mail' })).toHaveAttribute('href', '/reglages?section=serveur-mail')
  })

  it('suspendues faute d’adresse publique : la page le dit et renvoie aux Paramètres, sans rien relever', async () => {
    setup({
      ...SETTINGS,
      reset_enabled: true,
      public_url_configured: '',
      public_url_effective: '',
      public_url_source: 'none',
      offered: { signup: false, reset: false, suspended: 'url' },
    })
    expect(await screen.findByText(/Un administrateur la règle dans les Paramètres/)).toBeInTheDocument()
    expect(screen.queryByText(/Rechargez cette page/)).not.toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'La régler dans Réglages › Paramètres' })
    expect(links.every((link) => link.getAttribute('href') === '/reglages?section=parametres')).toBe(true)
  })

  // Ticket C14 (epic 0dcc66bc) : une relecture qui ne change aucun des quatre champs du
  // formulaire garde la saisie non enregistrée.
  it('une durée saisie et non enregistrée survit à une relecture qui ne change pas le formulaire', async () => {
    let settings: object = SETTINGS
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        let body: unknown = {}
        if (path === '/api/session') body = { user: { email: 'a@b.c' }, capabilities: ['settings:read', 'settings:write'] }
        else if (path === '/api/signup/configs') body = { configs: [], teams: [], profiles: [] }
        else if (path === '/api/signup/settings') body = settings
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <SignupSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    const minutes = await screen.findByLabelText('Durée de validité des liens (minutes)')
    await user.clear(minutes)
    await user.type(minutes, '45')
    // Un profil créé ailleurs : la réponse change, pas les quatre champs du formulaire.
    settings = { ...SETTINGS, profiles: [...SETTINGS.profiles, { id: 'p2', name: 'Rédacteur' }] }
    await client.invalidateQueries({ queryKey: ['signup-settings'] })
    expect(await screen.findByRole('option', { name: 'Rédacteur' })).toBeInTheDocument()
    expect(screen.getByLabelText('Durée de validité des liens (minutes)')).toHaveValue(45)
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la page et sa section
// « Configurations d'inscription » s'enregistrent chacune par son bouton ; une saisie dans
// l'une ou l'autre retient la sortie.
describe('Inscriptions — garde de sortie', () => {
  function serve({ refuseConfigs = false, capabilities = ['settings:read', 'settings:write'] } = {}) {
    const puts: { path: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        let body: unknown = {}
        if (init?.method === 'PUT') puts.push({ path, body: JSON.parse(String(init.body)) })
        if (path === '/api/session') body = { user: { email: 'a@example.org' }, capabilities }
        else if (path === '/api/signup/configs') {
          if (init?.method === 'PUT' && refuseConfigs) {
            const refusal = { error: 'signup_config_domain_duplicate', error_args: { domain: 'example.org' } }
            return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(refusal)) })
          }
          body = { configs: [], teams: [], profiles: [] }
        } else if (path === '/api/signup/settings') body = SETTINGS
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    return puts
  }

  it('la durée et une configuration non enregistrées retiennent la sortie ; « Enregistrer et quitter » enregistre les deux', async () => {
    const puts = serve()
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<SignupSettingsPage />)
    const minutes = await screen.findByLabelText('Durée de validité des liens (minutes)')
    await user.clear(minutes)
    await user.type(minutes, '30')
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    await user.type(screen.getByTestId('signup-config').querySelector('input') as HTMLInputElement, 'example.org')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Inscriptions')
    expect(dialog).toHaveTextContent('Configurations d’inscription')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
    expect(puts.find((p) => p.path === '/api/signup/settings')?.body).toMatchObject({ link_minutes: 30 })
    expect(puts.find((p) => p.path === '/api/signup/configs')?.body).toEqual({
      configs: [{ domains: ['example.org'], team_id: null, profile_id: null }],
    })
  })

  it('configuration refusée : on reste, la saisie est intacte, le refus se voit', async () => {
    serve({ refuseConfigs: true })
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<SignupSettingsPage />)
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    const domains = screen.getByTestId('signup-config').querySelector('input') as HTMLInputElement
    await user.type(domains, 'example.org')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(/« example.org » figure dans deux configurations/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText(ELSEWHERE)).not.toBeInTheDocument()
    expect(screen.getByTestId('signup-config').querySelector('input')).toHaveValue('example.org')
  })

  it('sans droit de modifier : aucune question', async () => {
    serve({ capabilities: ['settings:read'] })
    const { leave } = renderUnderDataRouter(<SignupSettingsPage />)
    expect(await screen.findByLabelText('Durée de validité des liens (minutes)')).toBeDisabled()
    await leave()
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
  })
})
