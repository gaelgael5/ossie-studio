import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { App } from '../App'
import { ErrorBoundary } from './ErrorBoundary'

// Enabler G11 : une exception levée au rendu ne remplace plus tout l'écran par une page blanche.

const BOOM = 'rendu impossible dans /src/pages/Exemple.tsx'

function Boom(): never {
  throw new Error(BOOM)
}

vi.mock('../pages/AgentConnectionsPage', () => ({
  AgentConnectionsPage: () => Boom(),
}))
vi.mock('../pages/SecretsPage', () => ({
  SecretsPage: () => <p>page des secrets de l’espace</p>,
  MySecretsPage: () => <p>page de mes secrets</p>,
}))

let consoleError: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  // React et le périmètre écrivent l'exception dans la console : on la lit sans l'afficher.
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
})

afterEach(() => {
  consoleError.mockRestore()
  vi.unstubAllGlobals()
})

function stubSession() {
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    const reply = (body: unknown) =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    if (input === '/api/session')
      return reply({
        bootstrap_required: false, authenticated: true,
        user: { email: 'alice@example.org', role: 'user' }, capabilities: [],
      })
    if (input === '/api/spaces') return reply({ spaces: [] })
    if (input === '/api/companions') return reply([])
    if (input === '/api/watches/outdated') return reply({ count: 0, watches: [] })
    return reply({})
  }))
}

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('périmètre d’erreur de la page', () => {
  it('une page qui lève une exception : le menu reste, le message s’affiche, sans trace', async () => {
    await i18n.changeLanguage('fr')
    stubSession()
    renderApp('/agent-connections')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Une erreur inattendue empêche d’afficher cette page.')
    expect(alert.textContent).not.toContain(BOOM)
    expect(alert.textContent).not.toMatch(/\.tsx|at /)
    expect(screen.getByRole('button', { name: 'Recharger la page' })).toBeInTheDocument()
    // Le menu de la personne est toujours là.
    expect(screen.getByRole('button', { name: /alice@example\.org/ })).toBeInTheDocument()
    // L'exception est écrite dans la console, avec sa trace.
    expect(consoleError).toHaveBeenCalledWith(expect.objectContaining({ message: BOOM }), expect.stringContaining('AgentConnectionsPage'))
  })

  it('après l’erreur, une autre entrée du menu affiche la page demandée', async () => {
    await i18n.changeLanguage('fr')
    stubSession()
    renderApp('/agent-connections')
    await screen.findByRole('alert')
    await userEvent.click(screen.getByRole('button', { name: /alice@example\.org/ }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Mes secrets' }))
    expect(await screen.findByText('page de mes secrets')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('périmètre d’erreur de dernier recours', () => {
  it('donne le même message, en anglais aussi, au lieu d’une page blanche', async () => {
    await i18n.changeLanguage('en')
    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>,
    )
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('An unexpected error prevents this page from being displayed.')
    expect(alert.textContent).not.toContain(BOOM)
    expect(screen.getByRole('button', { name: 'Reload the page' })).toBeInTheDocument()
    await i18n.changeLanguage('fr')
  })

  it('une autre clé de remise à zéro réaffiche le contenu', () => {
    const { rerender } = render(
      <ErrorBoundary resetKey="/a">
        <Boom />
      </ErrorBoundary>,
    )
    expect(screen.getByRole('alert')).toBeInTheDocument()
    rerender(
      <ErrorBoundary resetKey="/b">
        <p>page suivante</p>
      </ErrorBoundary>,
    )
    expect(screen.getByText('page suivante')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
