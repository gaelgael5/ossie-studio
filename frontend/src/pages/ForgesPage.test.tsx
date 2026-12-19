import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { ForgesPage } from './ForgesPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket 153d3873 : « Tester » une connexion (forge ou base) ne finit jamais en silence.

const FORGE = {
  id: 'c1', label: 'GitLab interne', slug: 'gitlab-interne', forge: 'gitlab', url: 'https://gitlab.example',
  identity: 'gael', last_status: 'valid', last_error_code: null, last_checked_at: null, secret_slug: 'gl',
  secret_label: 'Jeton GitLab', secret_used_by_others: 0,
}
const DB = {
  id: 'pg-1', label: 'PG ventes', slug: 'pg-ventes', engine: 'postgres', target: 'pg.example:5432/ventes',
  identity: 'ossie', server_version: '16.2', last_status: 'valid', last_error_code: null, last_checked_at: null,
  secret_slug: 'pg', secret_label: 'Mot de passe', secret_used_by_others: 0,
}

type Reply = { status: number; body: string }

/** `tests` : réponses successives des `POST …/test`, par chemin. */
function setup(tests: Record<string, Reply[]>) {
  stubSessionFetch('fetch', vi.fn((path: string) => {
    let reply: Reply = { status: 200, body: '{}' }
    if (tests[path]) reply = tests[path].shift() ?? reply
    else if (path === '/api/connections') reply = { status: 200, body: JSON.stringify({ connections: [FORGE] }) }
    else if (path === '/api/connections/forges') reply = { status: 200, body: JSON.stringify({ forges: [] }) }
    else if (path === '/api/db-connections') reply = { status: 200, body: JSON.stringify({ connections: [DB] }) }
    else if (path === '/api/db-connections/engines') reply = { status: 200, body: JSON.stringify({ engines: [] }) }
    return Promise.resolve({ ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(reply.body) })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ForgesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const TIMEOUT: Reply = { status: 504, body: '<html>Gateway Timeout</html>' }
const ok = (body: unknown): Reply => ({ status: 200, body: JSON.stringify(body) })
const testButtons = async () => {
  await screen.findByText('PG ventes')
  return screen.findAllByRole('button', { name: 'Tester' })
}

afterEach(() => vi.unstubAllGlobals())

describe('ForgesPage : « Tester »', () => {
  it('forge : requête en échec (504) → le message traduit s’affiche et le bouton redevient cliquable', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/connections/c1/test': [TIMEOUT] })
    const [forgeTest] = await testButtons()
    await userEvent.click(forgeTest)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(forgeTest).toBeEnabled()
  })

  it('forge : test refusé par la forge (réponse 200) → la ligne se met à jour, aucun message', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/connections/c1/test': [ok({ ...FORGE, last_status: 'error', last_error_code: 'connection_token_invalid' })] })
    const [forgeTest] = await testButtons()
    await userEvent.click(forgeTest)
    await waitFor(() => expect(forgeTest).toBeEnabled())
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('forge : test réussi après un échec → le message d’échec disparaît', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/connections/c1/test': [TIMEOUT, ok(FORGE)] })
    const [forgeTest] = await testButtons()
    await userEvent.click(forgeTest)
    await screen.findByRole('alert')
    await userEvent.click(forgeTest)
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('base de données : requête en échec (504) → le message traduit s’affiche', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/db-connections/pg-1/test': [TIMEOUT] })
    const [, dbTest] = await testButtons()
    await userEvent.click(dbTest)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(dbTest).toBeEnabled()
  })
})

// Ticket 0c59c37d : la case « supprimer aussi le secret » n'est proposée que si le serveur
// supprimera vraiment le secret (`secret_deletable`) ; il répond 204 même quand il le garde.
describe('ForgesPage : supprimer aussi le secret (ticket 0c59c37d)', () => {
  const forgeDelete = async () => {
    await screen.findByText('GitLab interne')
    const [forgeButton] = await screen.findAllByRole('button', { name: 'Supprimer' })
    await userEvent.click(forgeButton)
  }

  it('secret que le serveur gardera : la case n’est pas proposée', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/connections': [ok({ connections: [{ ...FORGE, secret_deletable: false }] })] })
    await forgeDelete()
    expect(screen.getByRole('button', { name: 'Confirmer la suppression' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).toBeNull()
  })

  it('secret que la personne peut supprimer : la case est proposée et part avec la suppression', async () => {
    await i18n.changeLanguage('fr')
    setup({ '/api/connections': [ok({ connections: [{ ...FORGE, secret_deletable: true }] })] })
    await forgeDelete()
    await userEvent.click(screen.getByRole('checkbox'))
    await userEvent.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    const calls = () => vi.mocked(fetch).mock.calls.map(([path, init]) => `${init?.method ?? 'GET'} ${String(path)}`)
    await waitFor(() => expect(calls()).toContain('DELETE /api/connections/c1?delete_secret=true'))
  })
})

// Ticket 44750f30 : une connexion personnelle ne sert ni de dépôt à un espace (ticket fd8c350e)
// ni à une autre personne (ticket d6c0e8f2). La fiche n'a plus de compteur d'espaces, et la
// liste plus de mention « Partagée par une autre personne ».
describe('ForgesPage : connexion personnelle sans compteur ni mention de partage', () => {
  it('la fiche dit qui est connecté, sans « Utilisée par », et les gestes restent', async () => {
    await i18n.changeLanguage('fr')
    setup({})
    await userEvent.click(await screen.findByText('GitLab interne'))
    expect(await screen.findByText(/Connecté en tant que gael/)).toBeInTheDocument()
    expect(screen.queryByText(/Utilisée par/)).toBeNull()
    expect(screen.queryByText(/Partagée par une autre personne/)).toBeNull()
    expect((await screen.findAllByRole('button', { name: 'Supprimer' })).length).toBeGreaterThan(0)
  })
})
