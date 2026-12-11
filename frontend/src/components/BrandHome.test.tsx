import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { App } from '../App'

// Gael (11/12/2026) : l'accueil ne s'ouvre plus par le menu de la personne, mais par la marque
// en haut à gauche de la barre.

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function stubServer() {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string) => {
      const reply = (body: unknown) => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      if (input === '/api/session')
        return reply({ bootstrap_required: false, authenticated: true, user: { email: 'alice@example.org', role: 'user' }, capabilities: [] })
      if (input === '/api/me/secrets') return reply({ secrets: [], categories: {}, category_inputs: {} })
      if (input === '/api/me/bienvenue') return reply({ show: false, domain: null, spaces: [] })
      if (input === '/api/spaces') return reply({ spaces: [] })
      if (input === '/api/companions') return reply([])
      if (input === '/api/watches/outdated') return reply({ count: 0, watches: [] })
      return reply({})
    }),
  )
}

describe('accès à l’accueil depuis la barre', () => {
  it('la marque en haut à gauche mène à l’accueil ; le menu de la personne n’a plus « Accueil »', async () => {
    await i18n.changeLanguage('fr')
    stubServer()
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/mes-secrets']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /alice@example\.org/ }))
    expect(screen.getByRole('menuitem', { name: 'Mes secrets' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Accueil' })).toBeNull()
    await user.keyboard('{Escape}')
    const brand = screen.getByRole('link', { name: /Ossie Studio/i })
    expect(brand).toHaveAttribute('href', '/')
    expect(brand).toHaveAttribute('title', 'Accueil')
  }, 20000)
})
