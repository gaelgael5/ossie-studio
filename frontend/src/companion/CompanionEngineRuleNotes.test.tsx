import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket ecde63ad : ce que les règles de choix de l'administrateur changent dans le volet —
// choix imposé sans sélecteur (et enregistré), choix devenu interdit (bascule ou demande de
// choisir, et le volet dit pourquoi la conversation est vidée), Copilot non permis, aucun
// moteur permis, clé personnelle à saisir.

const LIMITS = { max_chars: 200, max_attachment_bytes: 2048, max_attachments: 2 }
const COPILOT = { id: 'github-copilot', label: 'GitHub Copilot', linked: true, ...LIMITS }
const CLAUDE = { id: 'claude', label: 'Claude', linked: true, connection_engine: true, ...LIMITS }
const DIRECT = {
  companion_id: 'claude',
  connection_id: 'c-direct',
  label: 'Anthropic direct',
  personal_key: false,
  models: ['claude-bedrock-sonnet'],
}
const OTHER = { ...DIRECT, connection_id: 'c-autre', label: 'Passerelle', models: ['m1', 'm2'] }
const IMPOSED = { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-bedrock-sonnet', label: 'Anthropic direct' }
const MESSAGE = { id: 1, role: 'user', content: 'bonjour', tools: [], error: null }

type Engine = Record<string, unknown> & {
  choice: { companion_id: string; connection_id: string | null; model: string } | null
}

let companions: object[] = []
let engine: Engine = { choice: null, valid: false, options: [] }
let stored: object[] = []
let refusePut = false
const puts: object[] = []

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

beforeEach(() => {
  companions = [CLAUDE]
  stored = []
  refusePut = false
  puts.length = 0
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (path === '/api/companions') return json(200, companions)
      if (path === '/api/me/companion-choice' && method === 'GET') return json(200, engine)
      if (path === '/api/me/companion-choice' && method === 'PUT') {
        const body = JSON.parse(String(init!.body))
        puts.push(body)
        if (refusePut) return json(409, { error: 'companion_choice_required', error_args: {} })
        // Comme le serveur : le choix est enregistré, la conversation vidée.
        engine = { ...engine, choice: { connection_id: null, model: '', ...body }, valid: true, stale: false }
        stored = []
        return json(200, engine)
      }
      if (path.endsWith('/conversation')) return json(200, { messages: stored })
      if (path.endsWith('/turn')) return json(200, { state: 'idle' })
      return json(200, {})
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

async function openPanel(label = 'Claude') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionProvider email="ana@example.org">
          <CompanionToggle />
          <CompanionDock>
            <p>écran</p>
          </CompanionDock>
        </CompanionProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
  return { user, panel: await screen.findByRole('complementary', { name: label }) }
}

describe('Règles de choix du moteur dans le volet', () => {
  it('un seul choix possible : affiché sans sélecteur, et enregistré une fois', async () => {
    engine = { choice: null, valid: false, options: [DIRECT], rule: 'everyone', imposed: IMPOSED, stale: false }
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/Moteur imposé : Anthropic direct · claude-bedrock-sonnet/)).toBeInTheDocument()
    expect(within(panel).queryByRole('combobox', { name: 'Moteur' })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(puts).toEqual([{ companion_id: 'claude', connection_id: 'c-direct', model: 'claude-bedrock-sonnet' }]),
    )
    expect(await within(panel).findByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
    // Rien n'était choisi avant : pas de conversation vidée à annoncer.
    expect(within(panel).queryByText(/ont été vidées/)).not.toBeInTheDocument()
  })

  it('l’enregistrement du choix imposé échoue : le volet le dit et permet de réessayer', async () => {
    engine = { choice: null, valid: false, options: [DIRECT], rule: 'everyone', imposed: IMPOSED, stale: false }
    refusePut = true
    const { user, panel } = await openPanel()
    expect(await within(panel).findByText(/Choisissez une connexion et un modèle parmi ceux/)).toBeInTheDocument()
    expect(puts).toHaveLength(1)
    refusePut = false
    await user.click(within(panel).getByRole('button', { name: 'Réessayer' }))
    await waitFor(() => expect(puts).toHaveLength(2))
    expect(await within(panel).findByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
  })

  it('choix devenu interdit, un seul reste : le volet bascule dessus et dit pourquoi la conversation est vidée', async () => {
    engine = {
      choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' },
      valid: false,
      stale: true,
      options: [DIRECT],
      rule: 'role',
      imposed: IMPOSED,
    }
    stored = [MESSAGE]
    const { panel } = await openPanel()
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(await within(panel).findByText(/n’est plus permis.*vos conversations dans tous les espaces ont été vidées/)).toBeInTheDocument()
    await waitFor(() => expect(within(panel).queryByText('bonjour')).not.toBeInTheDocument())
  })

  it('Copilot non permis, plusieurs choix : le volet ne le prend pas, demande de choisir et vide sans confirmation', async () => {
    companions = [COPILOT, CLAUDE]
    engine = {
      choice: null,
      valid: false,
      stale: true,
      options: [DIRECT, OTHER],
      rule: 'everyone',
      imposed: null,
      forbidden_companions: ['github-copilot'],
    }
    stored = [MESSAGE]
    const { user, panel } = await openPanel('Claude')
    expect(await within(panel).findByText(/n’est plus permis : choisissez/)).toBeInTheDocument()
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Moteur' }), 'Passerelle')
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Modèle' }), 'm2')
    // Rester sur l'ancien choix n'est pas possible : aucune confirmation à demander.
    expect(within(panel).queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(puts).toEqual([{ companion_id: 'claude', connection_id: 'c-autre', model: 'm2' }]))
    expect(await within(panel).findByText(/vos conversations dans tous les espaces ont été vidées/)).toBeInTheDocument()
  })

  it('aucun moteur permis : le volet le dit, sans erreur technique ni saisie', async () => {
    companions = [COPILOT, CLAUDE]
    engine = {
      choice: null,
      valid: false,
      options: [],
      rule: 'everyone',
      imposed: null,
      forbidden_companions: ['github-copilot'],
      none_permitted: true,
    }
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/Aucun moteur ne vous est permis/)).toBeInTheDocument()
    expect(within(panel).queryByRole('textbox', { name: 'Message au compagnon' })).not.toBeInTheDocument()
    expect(within(panel).queryByRole('link', { name: 'Relier mon compte' })).not.toBeInTheDocument()
  })

  it('connexion permise sans clé commune ni clé personnelle : le volet invite à saisir sa clé', async () => {
    companions = [{ ...CLAUDE, linked: false }]
    engine = {
      choice: null,
      valid: false,
      options: [],
      rule: 'everyone',
      imposed: null,
      personal_needed: [{ connection_id: 'c-mammouth', label: 'Mammouth' }],
      none_permitted: false,
    }
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/Mammouth/)).toBeInTheDocument()
    const link = within(panel).getByRole('link', { name: 'Saisir ma clé' })
    expect(link).toHaveAttribute('href', '/companion-personalization')
    expect(within(panel).queryByText(/Aucune connexion de modèles ne vous est ouverte/)).not.toBeInTheDocument()
  })
})
