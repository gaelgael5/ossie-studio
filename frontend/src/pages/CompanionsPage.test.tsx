import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionsPage } from './CompanionsPage'

// Ticket b4ebfb45 : back-office des compagnons acceptés sur l'application. Réglages de
// conversation : ticket b44dd67c (retours de Gael du 11/12/2026).

type Companion = {
  id: string
  accepted: boolean
  client_id: string
  secret_slug: string | null
  missing: string[]
  turn_idle_minutes: number
  queue_max: number
}

function admin(patch: Partial<Companion> = {}) {
  return {
    companions: [
      {
        id: 'github-copilot',
        label: 'GitHub Copilot',
        app_requires: ['github_oauth_app'],
        accepted: false,
        client_id: '',
        secret_slug: null,
        missing: ['companion_client_id_required', 'companion_client_secret_required'],
        callback_url: 'https://ossie.example/api/companions/github-copilot/oauth/callback',
        turn_idle_minutes: 10,
        queue_max: 3,
        ...patch,
      },
    ],
    secrets: [{ slug: 'gh-app', label: 'App GitHub' }],
    secret_category: 'github_oauth',
    turn_bounds: { turn_idle_minutes: { min: 1, max: 60, default: 10 }, queue_max: { min: 1, max: 10, default: 3 } },
  }
}

// Refus du serveur (400), tel que le renvoie l'API pour un réglage hors bornes.
const OUT_OF_BOUNDS = {
  error: 'invalid_request',
  error_args: {
    fields: ['companion_queue_max_invalid'],
    min_minutes: 1,
    max_minutes: 60,
    min_messages: 1,
    max_messages: 10,
  },
}

function setup(
  initial = admin(),
  capabilities = ['companions:read', 'companions:write', 'secrets:write'],
  refuseSettings = false,
) {
  let state = initial
  const calls: { path: string; method: string; body?: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ path, method, body })
      let out: unknown = {}
      if (path === '/api/session') out = { user: { email: 'a@b.c', capabilities }, capabilities }
      else if (path === '/api/admin/companions') out = state
      // Le catalogue des rôles d'agent, lu par la même page (ses tests : CompanionRoles.test.tsx).
      else if (path === '/api/admin/companion-roles') out = { roles: [], limits: { label: 80, description: 300, instructions: 20000 } }
      else if (path.endsWith('/settings') && refuseSettings) {
        return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(OUT_OF_BOUNDS)) })
      } else if (path.endsWith('/settings')) {
        state = admin({
          client_id: body.client_id,
          secret_slug: body.secret_slug,
          missing: [],
          turn_idle_minutes: body.turn_idle_minutes,
          queue_max: body.queue_max,
        })
        out = state
      } else if (path.endsWith('/acceptance')) {
        state = admin({ ...state.companions[0], accepted: body.accepted })
        out = state
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(out)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Back-office des compagnons', () => {
  it('par défaut non accepté : l’URL de retour est affichée et les champs manquants nommés', async () => {
    setup()
    const panel = await screen.findByRole('region', { name: 'GitHub Copilot' })
    expect(within(panel).getByText('Non accepté')).toBeInTheDocument()
    expect(within(panel).getByText('https://ossie.example/api/companions/github-copilot/oauth/callback')).toBeInTheDocument()
    expect(within(panel).getByText(/L’identifiant client est obligatoire/)).toBeInTheDocument()
  })

  it('on règle l’application OAuth (secret choisi, jamais tapé), on enregistre puis on accepte', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const clientId = await screen.findByLabelText('Identifiant client (Client ID)')
    // Champs actifs une fois la session (et ses capacités) chargée.
    await waitFor(() => expect(clientId).toBeEnabled())
    await user.type(clientId, 'Iv1.abc')
    await user.selectOptions(screen.getByLabelText('Secret client (Client secret)'), 'gh-app')
    expect(screen.getByRole('button', { name: 'Accepter' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Réglage enregistré.')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/settings'))?.body).toEqual({
      client_id: 'Iv1.abc',
      secret_slug: 'gh-app',
      turn_idle_minutes: 10,
      queue_max: 3,
    })

    await user.click(screen.getByRole('button', { name: 'Accepter' }))
    expect(await screen.findByText('Accepté')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/acceptance'))?.body).toEqual({ accepted: true })
  })

  it('refuser demande une confirmation ; annuler ne change rien', async () => {
    const calls = setup(admin({ accepted: true, client_id: 'Iv1.abc', secret_slug: 'gh-app', missing: [] }))
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Refuser' }))
    const dialog = screen.getByRole('alertdialog')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/acceptance'))).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Refuser' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Refuser' }))
    expect(await screen.findByText('Non accepté')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/acceptance'))?.body).toEqual({ accepted: false })
  })

  it('en lecture seule : aucun bouton d’action, champs désactivés', async () => {
    setup(admin(), ['companions:read'])
    expect(await screen.findByLabelText('Identifiant client (Client ID)')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Accepter' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau secret' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Délai sans activité (minutes)')).toBeDisabled()
    expect(screen.getByLabelText('Messages en attente au plus')).toBeDisabled()
  })
})

describe('Réglages de conversation du compagnon (ticket b44dd67c)', () => {
  it('valeurs par défaut affichées avec leurs bornes, modifiées, enregistrées puis relues', async () => {
    const calls = setup(admin({ accepted: true, client_id: 'Iv1.abc', secret_slug: 'gh-app', missing: [] }))
    const user = userEvent.setup()
    const panel = await screen.findByRole('region', { name: 'GitHub Copilot' })
    const idle = within(panel).getByLabelText('Délai sans activité (minutes)')
    const queue = within(panel).getByLabelText('Messages en attente au plus')
    await waitFor(() => expect(idle).toBeEnabled())
    expect(idle).toHaveValue(10)
    expect(queue).toHaveValue(3)
    expect(within(panel).getByText(/De 1 à 60 minutes ; 10 par défaut/)).toBeInTheDocument()
    expect(within(panel).getByText(/De 1 à 10 ; 3 par défaut/)).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()

    await user.clear(idle)
    await user.type(idle, '25')
    await user.clear(queue)
    await user.type(queue, '5')
    await user.click(within(panel).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(panel).findByText('Réglage enregistré.')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/settings'))?.body).toEqual({
      client_id: 'Iv1.abc',
      secret_slug: 'gh-app',
      turn_idle_minutes: 25,
      queue_max: 5,
    })
    expect(idle).toHaveValue(25)
    expect(queue).toHaveValue(5)
    expect(within(panel).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('hors bornes ou vide : la raison sous le champ et « Enregistrer » désactivé', async () => {
    const calls = setup(admin({ accepted: true, client_id: 'Iv1.abc', secret_slug: 'gh-app', missing: [] }))
    const user = userEvent.setup()
    const idle = await screen.findByLabelText('Délai sans activité (minutes)')
    const queue = screen.getByLabelText('Messages en attente au plus')
    await waitFor(() => expect(idle).toBeEnabled())
    const save = screen.getByRole('button', { name: 'Enregistrer' })

    for (const value of ['0', '61', '2.5']) {
      await user.clear(idle)
      await user.type(idle, value)
      expect(
        screen.getByText('Le délai sans activité doit être un nombre entier de minutes, de 1 à 60.'),
      ).toBeInTheDocument()
      expect(save).toBeDisabled()
    }
    await user.clear(idle)
    expect(save).toBeDisabled()
    await user.type(idle, '60')
    expect(screen.queryByText(/Le délai sans activité doit être/)).not.toBeInTheDocument()
    expect(save).toBeEnabled()

    await user.clear(queue)
    await user.type(queue, '11')
    expect(screen.getByText('Le nombre de messages en attente doit être un nombre entier, de 1 à 10.')).toBeInTheDocument()
    expect(save).toBeDisabled()
    await user.clear(queue)
    await user.type(queue, '1')
    expect(screen.queryByText(/Le nombre de messages en attente doit être/)).not.toBeInTheDocument()
    expect(save).toBeEnabled()
    expect(calls.some((c) => c.path.endsWith('/settings'))).toBe(false)
  })

  it('refus du serveur : la raison du champ est affichée et rien n’est relu comme enregistré', async () => {
    setup(admin({ accepted: true, client_id: 'Iv1.abc', secret_slug: 'gh-app', missing: [] }), undefined, true)
    const user = userEvent.setup()
    const queue = await screen.findByLabelText('Messages en attente au plus')
    await waitFor(() => expect(queue).toBeEnabled())
    await user.clear(queue)
    await user.type(queue, '4')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(
      await screen.findByText('Le nombre de messages en attente doit être un nombre entier, de 1 à 10.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Réglage enregistré.')).not.toBeInTheDocument()
    expect(queue).toHaveValue(4)
  })
})
