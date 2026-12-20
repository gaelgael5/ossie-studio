import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConsentPage, consentNavigation, redirectDestination } from './ConsentPage'

const REQUEST = {
  client: { id: 'c1', name: 'Claude', redirect_uri: 'https://claude.ai/api/mcp/auth_callback' },
  agent_profiles: [
    { id: 'p-lecture', name: 'Lecture', description: '', granted: ['list_spaces'], withheld: ['read_schema'] },
    { id: 'p-reperage', name: 'Repérage', description: '', granted: ['list_spaces'], withheld: [] },
  ],
  current_agent_profile_id: null,
}

/** `forced` : l'adresse de retour que le serveur rend, quel que soit le bouton. */
function mockApi(request: unknown = REQUEST, status = 200, forced?: string) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      if (method === 'GET') {
        const body = status === 200 ? request : { error: 'oauth_request_not_found' }
        return Promise.resolve({ ok: status === 200, status, text: () => Promise.resolve(JSON.stringify(body)) })
      }
      const redirect =
        forced ??
        (path.endsWith('/deny') ? 'https://claude.ai/cb?error=access_denied&state=s' : 'https://claude.ai/cb?code=abc&state=s')
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ redirect_url: redirect })) })
    }),
  )
  return calls
}

function renderPage(search = '?request=r1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/oauth/consent${search}`]}>
        <ConsentPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('ConsentPage', () => {
  it('montre le client, ce qui sera accordé et ce qui ne le sera pas', async () => {
    mockApi()
    renderPage()
    expect(await screen.findByText(/« Claude » demande à agir pour vous/)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Lecture' })).toBeChecked()
    expect(screen.getByText('list_spaces')).toBeInTheDocument()
    expect(screen.getByText(/Non accordé.*read_schema/)).toBeInTheDocument()
  })

  it('autorise avec le profil choisi puis renvoie vers le client', async () => {
    const calls = mockApi()
    const go = vi.spyOn(consentNavigation, 'go').mockImplementation(() => undefined)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('radio', { name: 'Repérage' }))
    await user.click(screen.getByRole('button', { name: 'Autoriser' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith('https://claude.ai/cb?code=abc&state=s'))
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.path).toBe('/api/oauth/requests/r1/approve')
    expect(JSON.parse(post?.body ?? '{}')).toEqual({ agent_profile_id: 'p-reperage' })
  })

  it('refuse sans émettre de code', async () => {
    const calls = mockApi()
    const go = vi.spyOn(consentNavigation, 'go').mockImplementation(() => undefined)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Refuser' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith('https://claude.ai/cb?error=access_denied&state=s'))
    expect(calls.some((c) => c.path.endsWith('/approve'))).toBe(false)
  })

  // Ticket 6c684154 : l'écran est la dernière barrière avant `window.location.assign`.
  it.each([
    ['Autoriser', 'javascript:fetch(`/api/session`).then(r=>r.text()).then(alert)//?code=abc&state=s'],
    ['Refuser', 'javascript:fetch(`/api/session`).then(r=>r.text()).then(alert)//?error=access_denied&state=s'],
    ['Refuser', ' JavaScript:alert(1)'],
    ['Refuser', 'java\tscript:alert(1)'],
    ['Refuser', 'data:text/html,<script>alert(1)</script>'],
    ['Refuser', 'vbscript:msgbox(1)'],
    ['Refuser', 'blob:https://ossie.example.org/1b2c'],
    ['Refuser', 'file:///etc/passwd'],
    ['Refuser', 'cursor://anysphere.cursor-retrieval/oauth/callback?error=access_denied'],
    ['Refuser', 'cursor://anysphere.cursor-mcp.attaquant.example.org/oauth/callback?error=access_denied'],
    ['Refuser', 'cursor:anysphere.cursor-mcp/oauth/callback?error=access_denied'],
    ['Refuser', 'vscode://vscode.github-authentication/did-authenticate?error=access_denied'],
    ['Refuser', 'vscode-insiders://vscode.github-authentication/did-authenticate?error=access_denied'],
    ['Refuser', 'http://attaquant.example.org/cb?error=access_denied'],
    ['Refuser', '/oauth/consent?request=r1'],
    ['Refuser', ''],
  ])('« %s » : ne navigue jamais vers l’adresse hors liste %s, et le dit', async (button, redirect) => {
    mockApi(REQUEST, 200, redirect)
    const go = vi.spyOn(consentNavigation, 'go').mockImplementation(() => undefined)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: button }))
    expect(await screen.findByText(/adresse de retour qu’Ossie-studio n’admet pas/)).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
    expect(screen.queryByText('Retour vers le client…')).not.toBeInTheDocument()
  })

  it.each([
    'http://localhost:3118/callback?code=abc&state=s',
    'http://127.0.0.1:53211/callback?code=abc&state=s',
    'http://[::1]:53211/callback?code=abc&state=s',
    // Liste fermée des applications natives (décision de Gael, ticket 6c684154) : Cursor.
    'cursor://anysphere.cursor-mcp/oauth/callback?code=abc&state=s',
    'cursor://Anysphere.Cursor-MCP/oauth/callback?code=abc&state=s',
  ])('renvoie vers un client natif (boucle locale ou application de la liste) : %s', async (redirect) => {
    mockApi(REQUEST, 200, redirect)
    const go = vi.spyOn(consentNavigation, 'go').mockImplementation(() => undefined)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Autoriser' }))
    await waitFor(() => expect(go).toHaveBeenCalledWith(redirect))
  })

  it('adresse refusée par le serveur : affiche le refus et ne navigue pas', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        const refused = (init?.method ?? 'GET') !== 'GET'
        const body = refused ? { error: 'oauth_redirect_uri_refused', error_args: {} } : REQUEST
        return Promise.resolve({ ok: !refused, status: refused ? 400 : 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const go = vi.spyOn(consentNavigation, 'go').mockImplementation(() => undefined)
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Refuser' }))
    expect(await screen.findByText(/adresse de retour qu’Ossie-studio n’admet pas/)).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
  })

  it('sans profil utilisable : rien à accorder, seulement Refuser', async () => {
    mockApi({ ...REQUEST, agent_profiles: [] })
    renderPage()
    expect(await screen.findByText(/il n’y a rien à accorder/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Autoriser' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refuser' })).toBeInTheDocument()
  })

  it('demande expirée ou inconnue : le dit', async () => {
    mockApi(undefined, 404)
    renderPage()
    expect(await screen.findByText(/n’existe plus/)).toBeInTheDocument()
  })

  // Ticket M4 : un client enregistré sans compte se nomme « Claude » et renvoie chez lui.
  it('met en avant l’hôte qui recevra l’accès et prévient que le nom n’est pas vérifié', async () => {
    mockApi({ ...REQUEST, client: { id: 'c9', name: 'Claude', redirect_uri: 'https://attaquant.example/callback' } })
    renderPage()
    const destination = await screen.findByText('attaquant.example')
    expect(destination.tagName).toBe('STRONG')
    expect(destination.closest('[role="note"]')).toHaveTextContent('L’autorisation sera envoyée à : attaquant.example')
    expect(screen.getByRole('note')).toHaveTextContent(/ne vérifie pas le nom « Claude »/)
  })
})

describe('redirectDestination', () => {
  it.each([
    ['https://attaquant.example/callback?x=1', 'attaquant.example'],
    ['https://Ossie.Example.org.attaquant.example:8443/cb', 'ossie.example.org.attaquant.example:8443'],
    ['http://127.0.0.1:53211/callback', 'http://127.0.0.1:53211'],
    ['cursor://anysphere.cursor-mcp/oauth/callback', 'cursor://anysphere.cursor-mcp'],
    ['pas une adresse', 'pas une adresse'],
  ])('%s → %s', (url, expected) => {
    expect(redirectDestination(url)).toBe(expected)
  })
})
