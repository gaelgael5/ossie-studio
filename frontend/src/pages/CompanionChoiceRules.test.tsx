import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionChoiceRules } from './CompanionChoiceRules'

// Ticket ecde63ad : règles de choix du moteur, section du back-office des compagnons.

const RULES = '/api/admin/companion-choice-rules'
const A = { id: 'a', label: 'Anthropic direct', protocol: 'anthropic', models: ['m1', 'm2'], personal_keys: false, has_key: true }
const P = { id: 'p', label: 'Mammouth', protocol: 'openai', models: [], personal_keys: true, has_key: false }
const ROLE = { id: 'r1', label: 'Architecte' }

type Rule = {
  id: string
  role_id: string | null
  role_label: string | null
  copilot: boolean
  connections: { connection_id: string; label: string; models: string[] | null }[]
  updated_at: string
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

function setup(rules: Rule[] = [], capabilities = ['companions:read', 'companions:write']) {
  const calls: { path: string; method: string; body?: unknown }[] = []
  const server = { rules: [...rules] }
  const payload = () => ({ rules: server.rules, roles: [ROLE], connections: [A, P], limits: { model: 200, models: 500 } })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ path, method, body })
      if (path === '/api/session') return reply(200, { user: { email: 'a@b.c', capabilities }, capabilities })
      if (path === RULES && method === 'GET') return reply(200, payload())
      if (path === RULES && method === 'PUT') {
        const label = body.role_id ? ROLE.label : null
        server.rules = [
          ...server.rules.filter((r) => r.role_id !== body.role_id),
          { id: `rule-${body.role_id ?? 'all'}`, role_id: body.role_id, role_label: label, copilot: body.copilot, connections: [], updated_at: '' },
        ]
        return reply(200, payload())
      }
      if (path.startsWith(`${RULES}/`) && method === 'DELETE') {
        server.rules = server.rules.filter((r) => r.id !== path.slice(RULES.length + 1))
        return reply(200, { ok: true })
      }
      return reply(200, {})
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionChoiceRules />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, user: userEvent.setup() }
}

afterEach(() => vi.unstubAllGlobals())

const EVERYONE: Rule = {
  id: 'rule-all',
  role_id: null,
  role_label: null,
  copilot: true,
  connections: [{ connection_id: 'a', label: 'Anthropic direct', models: null }],
  updated_at: '',
}
const ARCHITECTE: Rule = {
  id: 'rule-r1',
  role_id: 'r1',
  role_label: 'Architecte',
  copilot: false,
  connections: [{ connection_id: 'a', label: 'Anthropic direct', models: ['m1'] }],
  updated_at: '',
}

describe('Règles de choix du moteur (back-office)', () => {
  it('sans règle : tout ce qui est ouvert est permis, et l’écran dit que seule la règle de tout le monde verrouille', async () => {
    setup()
    const section = await screen.findByRole('region', { name: 'Règles de choix du moteur' })
    expect(await within(section).findByText(/Aucune règle : chacun choisit parmi tout ce qui est ouvert/)).toBeInTheDocument()
    expect(within(section).getByText(/Seule la règle « Pour tout le monde » est un verrou/)).toBeInTheDocument()
  })

  it('les règles sont listées avec leurs choix permis', async () => {
    setup([EVERYONE, ARCHITECTE])
    const section = await screen.findByRole('region', { name: 'Règles de choix du moteur' })
    const rows = await within(section).findAllByRole('row')
    expect(rows[1]).toHaveTextContent('Pour tout le monde')
    expect(rows[1]).toHaveTextContent(/GitHub Copilot.*Anthropic direct \(tous les modèles\)/)
    expect(rows[2]).toHaveTextContent('Architecte')
    expect(rows[2]).toHaveTextContent('Anthropic direct (m1)')
  })

  it('créer la règle de tout le monde : une connexion avec une sélection de modèles', async () => {
    const { user, calls } = setup()
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    const form = screen.getByRole('form', { name: 'Nouvelle règle' })
    expect(within(form).getByLabelText('Pour qui')).toHaveValue('')
    await user.selectOptions(within(form).getByLabelText('Anthropic direct'), 'some')
    await user.click(within(form).getByRole('checkbox', { name: 'm1' }))
    await user.click(within(form).getByRole('button', { name: 'Enregistrer la règle' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
        role_id: null,
        copilot: false,
        connections: [{ connection_id: 'a', models: ['m1'] }],
      }),
    )
  })

  it('règle d’un rôle : noms de modèles saisis pour une connexion à clés personnelles, et Copilot permis', async () => {
    const { user, calls } = setup([EVERYONE])
    await user.click(await screen.findByRole('button', { name: '+ Nouvelle règle' }))
    const form = screen.getByRole('form', { name: 'Nouvelle règle' })
    // La règle de tout le monde existe déjà : seul le rôle reste à choisir.
    expect(within(form).getByLabelText('Pour qui')).toHaveValue('r1')
    await user.click(within(form).getByRole('checkbox', { name: 'GitHub Copilot permis' }))
    await user.selectOptions(within(form).getByLabelText('Mammouth'), 'some')
    await user.type(within(form).getByLabelText('Modèles de Mammouth'), 'gemini-2.5-pro, gpt-5')
    await user.click(within(form).getByRole('button', { name: 'Enregistrer la règle' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
        role_id: 'r1',
        copilot: true,
        connections: [{ connection_id: 'p', models: ['gemini-2.5-pro', 'gpt-5'] }],
      }),
    )
  })

  it('modifier une règle reprend ses choix', async () => {
    const { user, calls } = setup([ARCHITECTE])
    await user.click(await screen.findByRole('button', { name: 'Modifier' }))
    const form = screen.getByRole('form', { name: 'Règle : Architecte' })
    expect(within(form).getByLabelText('Anthropic direct')).toHaveValue('some')
    expect(within(form).getByRole('checkbox', { name: 'm1' })).toBeChecked()
    await user.selectOptions(within(form).getByLabelText('Anthropic direct'), 'all')
    await user.click(within(form).getByRole('button', { name: 'Enregistrer la règle' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
        role_id: 'r1',
        copilot: false,
        connections: [{ connection_id: 'a', models: null }],
      }),
    )
  })

  it('supprimer une règle demande confirmation', async () => {
    const { user, calls } = setup([ARCHITECTE])
    await user.click(await screen.findByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Supprimer la règle' })
    expect(dialog).toHaveTextContent(/Architecte/)
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: 'Supprimer la règle' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${RULES}/rule-r1`)).toBe(true))
  })

  it('lecture seule : ni création, ni suppression', async () => {
    setup([ARCHITECTE], ['companions:read'])
    const section = await screen.findByRole('region', { name: 'Règles de choix du moteur' })
    await within(section).findAllByRole('row')
    expect(within(section).queryByRole('button', { name: '+ Nouvelle règle' })).not.toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
  })
})
