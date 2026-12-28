import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConnectorsPage } from './ConnectorsPage'
import { withSession } from '../sessionStub'
import { ELSEWHERE, renderUnderDataRouter } from './leaveGuardTesting'

// Garde de sortie des connecteurs OIDC (ticket 2 de l'epic « Ne jamais perdre une saisie ») :
// chaque section qui s'enregistre à part (revendication des rôles, connexion par domaine,
// équipe) retient la sortie quand elle porte une saisie. Exemples inventés.

const CONNECTOR = {
  id: 'o1', label: 'Annuaire Acme', slug: 'acme', issuer: 'https://id.example.com', accounts: 0,
  client_secret_slug: 'acme-secret', roles_claim: 'roles', mappings: [], team_claim: 'groups', teams: [],
  email_domains: ['acme.example.com'], login_prompt: 'Continuez avec Acme',
}

function serve(isAdmin = true) {
  const calls: { method: string; path: string; body?: string }[] = []
  const impl = (path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ method, path, body: init?.body as string | undefined })
    let body: unknown = {}
    if (path === '/api/oidc/connectors')
      body = { connectors: [CONNECTOR], callback_url: 'https://ossie.example.org/cb', default_scopes: 'openid' }
    if (path === '/api/profiles') body = { profiles: [], catalog: [] }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  }
  vi.stubGlobal('fetch', vi.fn(withSession(impl, undefined, isAdmin)))
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('ConnectorsPage — garde de sortie', () => {
  it('deux sections modifiées retiennent le changement de page ; « Enregistrer et quitter » enregistre les deux', async () => {
    const calls = serve()
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<ConnectorsPage />)
    const claim = await screen.findByLabelText(/Chemin du claim des rôles/)
    await user.clear(claim)
    await user.type(claim, 'realm_access.roles')
    const prompt = screen.getByLabelText('Phrase sur l’écran de connexion')
    await user.clear(prompt)
    await user.type(prompt, 'Bienvenue')
    await leave()
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Profil selon les rôles du jeton — Annuaire Acme')
    expect(dialog).toHaveTextContent('Connexion par domaine — Annuaire Acme')
    expect(dialog).not.toHaveTextContent('Équipe')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText(ELSEWHERE)).toBeInTheDocument()
    const put = (end: string) => calls.find((c) => c.method === 'PUT' && c.path.endsWith(end))?.body
    expect(JSON.parse(put('/roles-claim') ?? '{}')).toEqual({ roles_claim: 'realm_access.roles' })
    expect(JSON.parse(put('/login-routing') ?? '{}')).toMatchObject({ login_prompt: 'Bienvenue' })
  })

  it('dans les Réglages, ouvrir une autre section avec une saisie en cours pose la question', async () => {
    serve()
    const user = userEvent.setup()
    const { leave } = renderUnderDataRouter(<ConnectorsPage />, '/?section=oidc')
    await user.type(await screen.findByLabelText(/Chemin du claim de l’équipe/), '_web')
    await leave('/?section=inscriptions')
    const dialog = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('Équipe — Annuaire Acme')
  })
})
