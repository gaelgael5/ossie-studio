import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionLinks } from './CompanionLinks'

// Ticket 97a9e0c6 : relier son compte au compagnon et choisir le profil agent accordé.

type Mine = {
  id: string
  label: string
  needs_account?: boolean
  linked: boolean
  provider_login: string
  agent_profile_id: string | null
}

let mine: Mine[] = []
const calls: { path: string; method: string; body?: unknown }[] = []

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(status === 204 ? null : JSON.stringify(body), { status }))
}

function payload() {
  return { companions: mine, agent_profiles: [{ id: 'p-lecture', name: 'Lecture', description: '', granted: [], withheld: [] }] }
}

beforeEach(() => {
  mine = [{ id: 'github-copilot', label: 'GitHub Copilot', linked: false, provider_login: '', agent_profile_id: null }]
  calls.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ path, method, body })
      if (path === '/api/me/companions') return json(200, payload())
      if (path.endsWith('/agent-profile')) {
        mine = mine.map((m) => ({ ...m, agent_profile_id: body.agent_profile_id }))
        return json(200, payload())
      }
      if (method === 'DELETE') {
        mine = mine.map((m) => ({ ...m, linked: false, provider_login: '', agent_profile_id: null }))
        return json(204, null)
      }
      return json(200, [])
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function setup(path = '/agent-connections') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <CompanionLinks />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('Compagnons de la page personnelle', () => {
  it('non relié : le bouton part vers le flux OAuth', async () => {
    setup()
    const link = await screen.findByRole('link', { name: 'Relier mon compte' })
    expect(link).toHaveAttribute('href', '/api/companions/github-copilot/oauth/start')
    expect(screen.getByText('Non relié')).toBeInTheDocument()
  })

  it('sans compagnon accepté : rien n’est affiché', async () => {
    mine = []
    setup()
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    expect(screen.queryByRole('region', { name: 'Compagnons' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Personnaliser le compagnon' })).not.toBeInTheDocument()
  })

  it('un lien mène à la personnalisation du compagnon, relié ou non (ticket 89ec7140)', async () => {
    setup()
    const section = await screen.findByRole('region', { name: 'Compagnons' })
    expect(within(section).getByRole('link', { name: 'Personnaliser le compagnon' })).toHaveAttribute(
      'href',
      '/companion-personalization',
    )
  })

  it('retour du flux : succès annoncé, ou erreur traduite', async () => {
    mine = [{ ...mine[0]!, linked: true, provider_login: 'ana' }]
    setup('/agent-connections?companion_linked=github-copilot&login=ana')
    expect(await screen.findByText(/Compte GitHub ana relié/)).toBeInTheDocument()
  })

  it('retour du flux en erreur : message clair, rien de relié', async () => {
    setup('/agent-connections?companion_error=companion_no_license')
    expect(await screen.findByText('Votre compte n’a pas de licence pour ce compagnon.')).toBeInTheDocument()
    expect(screen.getByText('Non relié')).toBeInTheDocument()
  })

  it('relié : on choisit le profil accordé, puis on délie après confirmation', async () => {
    mine = [{ ...mine[0]!, linked: true, provider_login: 'ana' }]
    setup()
    const user = userEvent.setup()
    expect(await screen.findByText('Relié : ana')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Profil agent accordé'), 'p-lecture')
    await waitFor(() =>
      expect(calls.find((c) => c.path.endsWith('/agent-profile'))?.body).toEqual({ agent_profile_id: 'p-lecture' }),
    )
    expect(await screen.findByText(/dès le prochain appel d’outil/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Délier' }))
    const dialog = screen.getByRole('alertdialog')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Délier' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Délier' }))
    expect(await screen.findByText('Non relié')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'DELETE')?.path).toBe('/api/me/companions/github-copilot')
  })

  // Ticket 9ab86ed6 : Claude n'a pas de compte à relier, seulement un profil à accorder.
  it('Claude : le profil se choisit sans compte à relier ni à délier', async () => {
    mine = [
      {
        id: 'claude',
        label: 'Claude',
        needs_account: false,
        linked: true,
        provider_login: '',
        agent_profile_id: null,
      },
    ]
    setup()
    const user = userEvent.setup()
    const card = await screen.findByRole('generic', { name: 'Claude' })
    expect(within(card).getByText(/Aucun compte à relier/)).toBeInTheDocument()
    expect(within(card).queryByText(/Relié/)).not.toBeInTheDocument()
    expect(within(card).queryByRole('link', { name: /Relier/ })).not.toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Délier' })).not.toBeInTheDocument()
    await user.selectOptions(within(card).getByLabelText('Profil agent accordé'), 'p-lecture')
    await waitFor(() =>
      expect(calls.find((c) => c.path === '/api/me/companions/claude/agent-profile')?.body).toEqual({
        agent_profile_id: 'p-lecture',
      }),
    )
  })
})
