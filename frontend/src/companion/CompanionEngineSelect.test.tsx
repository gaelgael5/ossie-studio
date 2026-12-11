import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket 9ab86ed6 : dans le volet, choisir une connexion puis un modèle ; changer vide la
// conversation après confirmation ; un choix devenu inutilisable fait demander de choisir.

const LIMITS = { max_chars: 200, max_attachment_bytes: 2048, max_attachments: 2 }
const COPILOT = { id: 'github-copilot', label: 'GitHub Copilot', linked: true, ...LIMITS }
const CLAUDE = { id: 'claude', label: 'Claude', linked: true, connection_engine: true, ...LIMITS }
const DIRECT = {
  companion_id: 'claude',
  connection_id: 'c-direct',
  label: 'Anthropic direct',
  personal_key: false,
  models: ['claude-bedrock-sonnet', 'claude-autre'],
}
const ALL_MODELS = { ...DIRECT, connection_id: 'c-tous', label: 'Passerelle', models: null }

type Engine = {
  choice: { companion_id: string; connection_id: string | null; model: string } | null
  valid: boolean
  options: object[]
}

let companions: object[] = []
let engine: Engine = { choice: null, valid: false, options: [] }
let stored: object[] = []
// Refus du serveur à l'envoi d'un message (choix devenu inutilisable entre-temps).
let refuseSend: object | null = null
const puts: object[] = []
const modelReads: string[] = []

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(status === 204 ? null : JSON.stringify(body), { status }))
}

beforeEach(() => {
  companions = [CLAUDE]
  engine = { choice: null, valid: false, options: [DIRECT, ALL_MODELS] }
  stored = []
  refuseSend = null
  puts.length = 0
  modelReads.length = 0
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
        engine = { ...engine, choice: { connection_id: null, model: '', ...body }, valid: true }
        stored = []
        return json(200, engine)
      }
      if (path.includes('/companion-choice/connections/')) {
        modelReads.push(path)
        return json(200, { models: [{ id: 'm-annonce', display_name: 'Modèle annoncé' }] })
      }
      if (path.endsWith('/messages') && refuseSend) return json(409, refuseSend)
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

describe('Sélecteur du moteur du compagnon', () => {
  it('Copilot seul : aucun sélecteur, le volet est celui d’avant', async () => {
    companions = [COPILOT]
    engine = { choice: null, valid: false, options: [{ companion_id: 'github-copilot', label: 'GitHub Copilot' }] }
    const { panel } = await openPanel('GitHub Copilot')
    expect(await within(panel).findByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
    expect(within(panel).queryByRole('combobox', { name: 'Moteur' })).not.toBeInTheDocument()
  })

  it('sans choix : le volet demande de choisir, puis enregistre connexion et modèle sans confirmation', async () => {
    const { user, panel } = await openPanel()
    expect(await within(panel).findByText(/Choisissez une connexion, puis un modèle/)).toBeInTheDocument()
    expect(within(panel).queryByRole('textbox', { name: 'Message au compagnon' })).not.toBeInTheDocument()
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Moteur' }), 'Anthropic direct')
    expect(puts).toEqual([])
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Modèle' }), 'claude-autre')
    await waitFor(() =>
      expect(puts).toEqual([{ companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' }]),
    )
    expect(await within(panel).findByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
  })

  it('connexion sans liste autorisée : les modèles sont lus pour elle', async () => {
    const { user, panel } = await openPanel()
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Moteur' }), 'Passerelle')
    const models = within(panel).getByRole('combobox', { name: 'Modèle' })
    expect(await within(models).findByRole('option', { name: 'Modèle annoncé' })).toBeInTheDocument()
    expect(modelReads).toEqual(['/api/me/companion-choice/connections/c-tous/models'])
  })

  it('conversation non vide : changer de modèle demande confirmation, annuler ne change rien', async () => {
    engine = {
      choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-bedrock-sonnet' },
      valid: true,
      options: [DIRECT],
    }
    stored = [{ id: 1, role: 'user', content: 'bonjour', tools: [], error: null }]
    const { user, panel } = await openPanel()
    await within(panel).findByText('bonjour')
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    expect(model).toHaveValue('claude-bedrock-sonnet')
    await user.selectOptions(model, 'claude-autre')
    const dialog = within(panel).getByRole('alertdialog', { name: 'Modèle' })
    expect(dialog).toHaveTextContent(/efface la conversation/)
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(puts).toEqual([])
    expect(model).toHaveValue('claude-bedrock-sonnet')
    expect(within(panel).getByText('bonjour')).toBeInTheDocument()

    await user.selectOptions(model, 'claude-autre')
    await user.click(within(panel).getByRole('button', { name: 'Changer et effacer' }))
    await waitFor(() =>
      expect(puts).toEqual([{ companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' }]),
    )
    await waitFor(() => expect(within(panel).queryByText('bonjour')).not.toBeInTheDocument())
  })

  it('rechoisir le modèle en cours ne change rien', async () => {
    engine = {
      choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' },
      valid: true,
      options: [DIRECT],
    }
    stored = [{ id: 1, role: 'user', content: 'bonjour', tools: [], error: null }]
    const { user, panel } = await openPanel()
    await within(panel).findByText('bonjour')
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Modèle' }), 'claude-autre')
    expect(within(panel).queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(puts).toEqual([])
  })

  it('connexion supprimée ou modèle retiré : le volet le dit et demande de choisir', async () => {
    engine = {
      choice: { companion_id: 'claude', connection_id: null, model: 'claude-autre' },
      valid: false,
      options: [DIRECT],
    }
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/n’est plus proposé/)).toBeInTheDocument()
    expect(within(panel).getByText(/Choisissez une connexion, puis un modèle/)).toBeInTheDocument()
    expect(within(panel).getByRole('combobox', { name: 'Moteur' })).toHaveValue('')
  })

  it('Claude sans aucune connexion ouverte : le volet le dit, sans inviter à relier un compte', async () => {
    companions = [{ ...CLAUDE, linked: false }]
    engine = { choice: null, valid: false, options: [] }
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/Aucune connexion de modèles ne vous est ouverte/)).toBeInTheDocument()
    expect(within(panel).queryByRole('link', { name: 'Relier mon compte' })).not.toBeInTheDocument()
  })

  it('passer de Copilot à une connexion : le volet suit le choix enregistré', async () => {
    companions = [COPILOT, CLAUDE]
    engine = {
      choice: { companion_id: 'github-copilot', connection_id: null, model: '' },
      valid: true,
      options: [{ companion_id: 'github-copilot', label: 'GitHub Copilot' }, DIRECT],
    }
    const { user, panel } = await openPanel('GitHub Copilot')
    const select = within(panel).getByRole('combobox', { name: 'Moteur' })
    expect(select).toHaveValue('github-copilot:')
    await user.selectOptions(select, 'Anthropic direct')
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Modèle' }), 'claude-bedrock-sonnet')
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(await screen.findByRole('complementary', { name: 'Claude' })).toBeInTheDocument()
  })

  it('connexion retirée entre-temps : le refus à l’envoi fait relire le choix et demander de choisir', async () => {
    engine = {
      choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' },
      valid: true,
      options: [DIRECT],
    }
    const { user, panel } = await openPanel()
    const input = await within(panel).findByRole('textbox', { name: 'Message au compagnon' })
    // Le serveur a vu la connexion supprimée : il refuse l'envoi (écrit dans la
    // conversation, second tour du ticket b44dd67c) et ne propose plus le choix.
    refuseSend = { error: 'companion_choice_required', error_args: { stored: true } }
    engine = { choice: { companion_id: 'claude', connection_id: null, model: 'claude-autre' }, valid: false, options: [] }
    await user.type(input, 'bonjour{Enter}')
    expect(await within(panel).findByText(/Choisissez une connexion, puis un modèle/)).toBeInTheDocument()
  })
})
