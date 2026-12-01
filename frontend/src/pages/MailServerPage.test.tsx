import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { MailServerPage } from './MailServerPage'

// Ticket 97b00ec2 : la page « Serveur de mail (Listmonk) ».

const SERVER: { secrets: { slug: string; label: string }[]; [k: string]: unknown } = {
  enabled: false,
  url: '',
  secret_slug: null,
  from_email: '',
  from_name: '',
  secrets: [{ slug: 'listmonk', label: 'Listmonk prod' }],
  templates: { expected: 10, synced: [] },
}

function setup(capabilities: string[] = ['settings:read', 'settings:write', 'secrets:write']) {
  const calls: { path: string; method: string; body?: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { user: { email: 'a@b.c', capabilities }, capabilities }
      else if (path === '/api/mail/server') body = method === 'PUT' ? { ...SERVER, ...JSON.parse(String(init!.body)) } : SERVER
      else if (path === '/api/mail/server/test') body = { ok: true }
      else if (path === '/api/secrets' && method === 'POST') {
        SERVER.secrets = [...SERVER.secrets, { slug: 'listmonk-prod', label: 'Listmonk prod 2' }]
        body = { slug: 'listmonk-prod' }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <MailServerPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Serveur de mail', () => {
  it('l’identifiant se choisit parmi les secrets Listmonk ; on teste puis on enregistre le réglage saisi', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://listmonk.exemple.fr')
    await user.selectOptions(screen.getByLabelText('Identifiant d’API'), 'listmonk')
    await user.type(screen.getByLabelText('Adresse de l’expéditeur'), 'no-reply@exemple.fr')
    await user.click(screen.getByRole('checkbox', { name: 'Activé' }))
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByText('Connexion acceptée par Listmonk.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/mail/server/test')?.body).toMatchObject({
      url: 'https://listmonk.exemple.fr',
      secret_slug: 'listmonk',
    })
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
      enabled: true,
      url: 'https://listmonk.exemple.fr',
      secret_slug: 'listmonk',
      from_email: 'no-reply@exemple.fr',
      from_name: '',
    })
    expect(screen.getByText('0 modèle(s) synchronisé(s) sur 10')).toBeInTheDocument()
  })
})

describe('Serveur de mail — « + » à droite du secret', () => {
  it('crée le secret Listmonk sur place et le choisit, sans perdre la saisie', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://listmonk.exemple.fr')
    await user.click(screen.getByRole('button', { name: 'Nouveau secret' }))
    await user.type(screen.getByLabelText('Libellé'), 'Listmonk prod')
    await user.type(screen.getByLabelText('Utilisateur d’API'), 'ossie-api')
    await user.type(screen.getByLabelText('Jeton'), 'le-jeton')
    await user.click(screen.getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByLabelText('Identifiant d’API')).toHaveValue('listmonk-prod'))
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://listmonk.exemple.fr')
    expect(calls.find((c) => c.path === '/api/secrets')?.body).toEqual({
      slug: 'listmonk-prod',
      label: 'Listmonk prod',
      category: 'listmonk',
      username: 'ossie-api',
      value: 'le-jeton',
    })
  })
})
