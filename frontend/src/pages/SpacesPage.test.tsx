import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SpacesPage } from './SpacesPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket 153d3873 : « Éprouver » ne finit jamais en silence, et une épreuve en échec dit
// quel droit manque, avec les phrases de la création d'un espace.

const SPACE = {
  id: 's1', name: 'Ossie', slug: 'ossie', connection_id: 'c1', repo_url: 'https://forge.example/ossie.git',
  last_probe_status: 'valid', last_probe_at: null, my_rights: ['spaces:admin'],
}

type Reply = { status: number; body: string }

/** `probes` : les réponses successives de `POST /api/spaces/s1/probe`. */
function setup(probes: Reply[], spaces: object[] = [SPACE]): string[] {
  const calls: string[] = []
  stubSessionFetch('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path}`)
    let reply: Reply = { status: 200, body: '{}' }
    if (path === '/api/spaces/s1/probe') reply = probes.shift() ?? reply
    else if (path === '/api/spaces') reply = { status: 200, body: JSON.stringify({ spaces }) }
    else if (path === '/api/connections') reply = { status: 200, body: JSON.stringify({ connections: [] }) }
    return Promise.resolve({ ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(reply.body) })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SpacesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const json = (body: unknown, status = 200): Reply => ({ status, body: JSON.stringify(body) })
const FAILED = json({ ok: false, failed_right: 'push_commit', cause: 'auth_failed', residuals: ['ossie-probe-1'] })

afterEach(() => vi.unstubAllGlobals())

describe('SpacesPage : « Éprouver »', () => {
  it('requête en échec (504 du relais, page HTML) : le message traduit s’affiche et la liste est relue', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup([{ status: 504, body: '<html>Gateway Timeout</html>' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    // L'épreuve a pu aboutir côté serveur : le statut réel est relu.
    await waitFor(() => expect(calls.filter((c) => c === 'GET /api/spaces')).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Éprouver' })).toBeEnabled()
  })

  it('connexion de l’espace disparue (400 invalid_request) : le message traduit s’affiche', async () => {
    await i18n.changeLanguage('fr')
    setup([json({ error: 'invalid_request', error_args: { field: 'connection_required' } }, 400)])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('dépôt hors de la forge de la connexion : le message le dit, avec l’adresse de la connexion (décision de Gael, ticket e096c6c5)', async () => {
    await i18n.changeLanguage('fr')
    setup([
      json(
        { error: 'invalid_request', error_args: { fields: ['repo_url_outside_connection'], connection_url: 'https://github.com' } },
        400,
      ),
    ])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(
      await screen.findByText('Ce dépôt n’appartient pas à la forge de la connexion choisie (https://github.com).'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/doit être une URL http\(s\)/)).toBeNull()
  })

  it('épreuve qui répond ok: false : le droit en échec, sa cause et les restes à supprimer sont dits', async () => {
    await i18n.changeLanguage('fr')
    setup([FAILED])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    expect(await screen.findByText('Épreuve échouée — droit « pousser un commit » : identifiants refusés.')).toBeInTheDocument()
    expect(screen.getByText('À supprimer à la main sur la forge : ossie-probe-1.')).toBeInTheDocument()
  })

  it('épreuve réussie après un échec : le message d’échec disparaît', async () => {
    await i18n.changeLanguage('fr')
    setup([FAILED, json({ ok: true })])
    await userEvent.click(await screen.findByRole('button', { name: 'Éprouver' }))
    await screen.findByText(/Épreuve échouée/)
    await userEvent.click(screen.getByRole('button', { name: 'Éprouver' }))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })
})

// Décision de Gael du 11/12/2026, ticket ff8b024b : la relance de la sonde écrit sur la
// forge, « Éprouver » n'est montré qu'avec `spaces:admin` sur l'espace.
describe('SpacesPage : « Éprouver » réservé à l’administrateur de l’espace', () => {
  it('montre « Éprouver » sur l’espace administré, et seulement là', async () => {
    await i18n.changeLanguage('fr')
    setup([], [{ ...SPACE, my_rights: [] }, { ...SPACE, id: 's2', name: 'Mien', slug: 'mien' }])
    await screen.findByText('Mien')
    expect(screen.getAllByRole('button', { name: 'Éprouver' })).toHaveLength(1)
  })

  it('sans droits rendus par le serveur, aucun « Éprouver »', async () => {
    await i18n.changeLanguage('fr')
    setup([], [{ ...SPACE, my_rights: undefined }])
    await screen.findByText('Ossie')
    expect(screen.queryByRole('button', { name: 'Éprouver' })).toBeNull()
  })
})

// Décision de Gael, ticket 19a24032 : « Supprimer » n'est montré qu'à qui tient
// `spaces:delete` sur l'espace (rendu par la liste, `my_rights`) ; le serveur refait le contrôle.
describe('SpacesPage : « Supprimer »', () => {
  const MINE = { ...SPACE, id: 's2', name: 'Mien', slug: 'mien', my_rights: ['spaces:admin', 'spaces:delete'] }
  const ADMINISTERED = { ...SPACE, id: 's3', name: 'Administré', slug: 'administre', my_rights: ['spaces:admin'] }

  it('montre « Supprimer » sur l’espace où la personne tient spaces:delete, et seulement là', async () => {
    await i18n.changeLanguage('fr')
    setup([], [{ ...SPACE, my_rights: [] }, MINE, ADMINISTERED])
    await screen.findByText('Mien')
    const deletes = screen.getAllByRole('button', { name: 'Supprimer' })
    expect(deletes).toHaveLength(1)
    expect(deletes[0]?.closest('tr')).toHaveTextContent('Mien')
  })

  it('sans droits rendus par le serveur, aucun « Supprimer »', async () => {
    await i18n.changeLanguage('fr')
    setup([])
    await screen.findByText('Ossie')
    expect(screen.queryByRole('button', { name: 'Supprimer' })).toBeNull()
  })

  it('supprime après confirmation l’espace où le droit est tenu', async () => {
    await i18n.changeLanguage('fr')
    vi.stubGlobal('confirm', vi.fn(() => true))
    const calls = setup([], [MINE])
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls).toContain('DELETE /api/spaces/s2'))
  })
})

// Ticket fd8c350e : la connexion du dépôt appartient à l'espace. À la création, Ossie copie
// une connexion de la personne, ou range dans l'espace le jeton qu'elle saisit.
describe('SpacesPage : accès au dépôt à la création', () => {
  function stub(connections: object[]): { method: string; path: string; body: unknown }[] {
    const calls: { method: string; path: string; body: unknown }[] = []
    stubSessionFetch('fetch', vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let body: unknown = {}
      if (path === '/api/spaces' && method === 'GET') body = { spaces: [] }
      else if (path === '/api/connections') body = { connections }
      else if (path.endsWith('/repositories')) body = { repositories: [], total: 0 }
      else if (path === '/api/spaces') body = { ...SPACE, connection_label: 'Ossie' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }))
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <SpacesPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return calls
  }
  const posted = (calls: { method: string; path: string; body: unknown }[]) =>
    calls.find((c) => c.method === 'POST' && c.path === '/api/spaces')?.body as Record<string, unknown> | undefined

  it('sans connexion personnelle : le jeton saisi part avec la forge, son adresse et le dépôt', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([])
    await userEvent.click(await screen.findByRole('button', { name: '+ Nouvel espace' }))
    await userEvent.type(screen.getByLabelText("Nom de l'espace"), 'Librairie')
    expect(await screen.findByRole('radio', { name: 'Une de mes connexions' })).toBeDisabled()
    expect(screen.getByRole('radio', { name: 'Saisir un jeton' })).toBeChecked()
    expect(screen.getByLabelText('URL de la forge ou de l’organisation')).toHaveValue('https://github.com')
    await userEvent.selectOptions(screen.getByLabelText('Forge'), 'gitlab')
    expect(screen.getByLabelText('URL de la forge ou de l’organisation')).toHaveValue('https://gitlab.com')
    await userEvent.type(screen.getByLabelText("Jeton d'accès personnel"), 'jeton-1')
    await userEvent.type(screen.getByLabelText('URL du dépôt'), 'https://gitlab.com/acme/librairie.git')
    await userEvent.click(screen.getByRole('button', { name: 'Éprouver les cinq droits et créer' }))
    await waitFor(() => expect(posted(calls)).toBeDefined())
    expect(posted(calls)).toMatchObject({
      name: 'Librairie',
      forge: 'gitlab',
      url: 'https://gitlab.com',
      token: 'jeton-1',
      repo_url: 'https://gitlab.com/acme/librairie.git',
    })
    expect(posted(calls)).not.toHaveProperty('connection_id')
  })

  it('avec une connexion personnelle : elle est proposée d’abord, et seul son id part', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([{ id: 'c1', label: 'Mon GitHub' }])
    await userEvent.click(await screen.findByRole('button', { name: '+ Nouvel espace' }))
    await userEvent.type(screen.getByLabelText("Nom de l'espace"), 'Librairie')
    expect(await screen.findByRole('radio', { name: 'Une de mes connexions' })).toBeChecked()
    expect(screen.getByLabelText('Connexion')).toHaveValue('c1')
    await userEvent.click(screen.getByRole('button', { name: 'Saisir l’URL à la main' }))
    await userEvent.type(screen.getByLabelText('URL du dépôt'), 'https://github.com/acme/librairie.git')
    await userEvent.click(screen.getByRole('button', { name: 'Éprouver les cinq droits et créer' }))
    await waitFor(() => expect(posted(calls)).toBeDefined())
    expect(posted(calls)).toMatchObject({ connection_id: 'c1', repo_url: 'https://github.com/acme/librairie.git' })
    expect(posted(calls)).not.toHaveProperty('token')
    expect(posted(calls)).not.toHaveProperty('forge')
  })

  it('la liste montre le libellé de la connexion de l’espace, sans lire les connexions personnelles', async () => {
    await i18n.changeLanguage('fr')
    const calls = setup([], [{ ...SPACE, connection_label: 'Dépôt de la librairie' }])
    expect(await screen.findByText('Dépôt de la librairie')).toBeInTheDocument()
    expect(calls).not.toContain('GET /api/connections')
  })
})
