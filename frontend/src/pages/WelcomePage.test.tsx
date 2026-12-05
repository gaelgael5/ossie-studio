import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { WelcomeState } from '../apiClient'
import { WelcomeGate } from './WelcomePage'

// Ticket def81316 (epic 0b93ce3a) : page de bienvenue à la première entrée, une seule fois.

const setSpace = vi.fn()
vi.mock('../workspace', () => ({ useWorkspace: () => ({ setSpace }) }))

function setup(state: WelcomeState) {
  const calls: string[] = []
  let current = state
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${path}`)
      if (path === '/api/me/bienvenue/vue') current = { show: false, domain: null, spaces: [] }
      const body = path === '/api/me/bienvenue' ? current : { ok: true }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <WelcomeGate>
          <p>accueil habituel</p>
        </WelcomeGate>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  setSpace.mockReset()
})

describe('Page de bienvenue', () => {
  it('avec accès : le domaine, chaque espace et son profil, lien qui ouvre l’espace ; « Continuer » une seule fois', async () => {
    const calls = setup({ show: true, domain: 'exemple.fr', spaces: [{ space_id: 'sx', space: 'Espace X', profile: 'lecteur' }] })
    expect(await screen.findByText('Votre domaine exemple.fr vous donne accès à :')).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Espace X — lecteur' })
    expect(link).toHaveAttribute('href', '/spaces/sx')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Continuer' }))
    expect(await screen.findByText('accueil habituel')).toBeInTheDocument()
    expect(calls.filter((c) => c === 'POST /api/me/bienvenue/vue')).toHaveLength(1)
  })

  it('le lien d’un espace règle le sélecteur du bandeau', async () => {
    setup({ show: true, domain: null, spaces: [{ space_id: 'sy', space: 'Espace Y', profile: 'contributeur' }] })
    expect(await screen.findByText('Vous avez accès à :')).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('link', { name: 'Espace Y — contributeur' }))
    expect(setSpace).toHaveBeenCalledWith('sy')
  })

  it('sans espace : « demandez l’accès », pas de liste vide', async () => {
    setup({ show: true, domain: 'exemple.fr', spaces: [] })
    expect(
      await screen.findByText('Vous n’avez encore accès à aucun espace : demandez l’accès à un administrateur.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('list')).toBeNull()
  })

  it('déjà vue : l’accueil habituel, rien n’est écrit', async () => {
    const calls = setup({ show: false, domain: null, spaces: [] })
    expect(await screen.findByText('accueil habituel')).toBeInTheDocument()
    await waitFor(() => expect(calls).toEqual(['GET /api/me/bienvenue']))
  })
})
