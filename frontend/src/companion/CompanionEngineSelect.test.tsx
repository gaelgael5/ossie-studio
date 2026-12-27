import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider, imposedToSave } from './CompanionProvider'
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
// Une conversation dans un autre espace (ticket b8198b6f) ; `null` : lecture en échec.
let elsewhere: boolean | null = false
// Refus du serveur à l'envoi d'un message (choix devenu inutilisable entre-temps).
let refuseSend: object | null = null
const puts: object[] = []
const modelReads: string[] = []
// Modèles que Copilot propose à la personne (ticket 6f84fe9f) ; null : liste illisible.
let copilotModels: object[] | null = []
// Réponse d'un message jamais finie : un tour reste en cours.
let hangSend = false

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(status === 204 ? null : JSON.stringify(body), { status }))
}

beforeEach(() => {
  companions = [CLAUDE]
  engine = { choice: null, valid: false, options: [DIRECT, ALL_MODELS] }
  stored = []
  elsewhere = false
  refuseSend = null
  puts.length = 0
  modelReads.length = 0
  copilotModels = [
    { id: 'gpt-5', display_name: 'GPT-5' },
    { id: 'claude-sonnet-4.5', display_name: 'Claude Sonnet 4.5' },
  ]
  hangSend = false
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
      if (path.includes('/companion-choice/companions/')) {
        modelReads.push(path)
        return copilotModels === null
          ? json(502, { error: 'companion_models_unavailable' })
          : json(200, { models: copilotModels })
      }
      if (path.endsWith('/messages') && refuseSend) return json(409, refuseSend)
      if (path.endsWith('/messages') && hangSend) return new Promise<Response>(() => {})
      if (path.endsWith('/conversation')) {
        if (elsewhere === null) return json(500, { error: 'internal_error' })
        return json(200, { messages: stored, other_conversations: elsewhere })
      }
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
  it('Copilot seul : pas de sélecteur de moteur, seulement son modèle', async () => {
    companions = [COPILOT]
    engine = { choice: null, valid: false, options: [{ companion_id: 'github-copilot', label: 'GitHub Copilot' }] }
    const { panel } = await openPanel('GitHub Copilot')
    expect(await within(panel).findByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
    expect(within(panel).queryByRole('combobox', { name: 'Moteur' })).not.toBeInTheDocument()
    // Ticket 6f84fe9f : « Par défaut » et la liste de la personne, lue pour elle.
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    expect(await within(model).findByRole('option', { name: 'GPT-5' })).toBeInTheDocument()
    expect(model).toHaveValue('')
    expect(within(model).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Par défaut',
      'GPT-5',
      'Claude Sonnet 4.5',
    ])
    expect(modelReads).toEqual(['/api/me/companion-choice/companions/github-copilot/models'])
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
    expect(dialog).toHaveTextContent(/efface vos conversations avec le compagnon dans tous les espaces/)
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

// Ticket 6f84fe9f : le modèle de Copilot, choisi dans le volet parmi ceux qu'il propose à
// la personne ; changer vide la conversation après confirmation.
describe('Changer de moteur efface les conversations de tous les espaces (ticket b8198b6f)', () => {
  const choose = async () => {
    engine = { ...engine, choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' }, valid: true }
    const { user, panel } = await openPanel()
    await within(panel).findByRole('textbox', { name: 'Message au compagnon' })
    return { user, panel, model: within(panel).getByRole('combobox', { name: 'Modèle' }) }
  }

  it('rien ici, une conversation dans un autre espace apparue depuis : la confirmation est demandée', async () => {
    const { user, panel, model } = await choose()
    // Écrite d'un autre onglet après l'ouverture du volet : relue au moment de choisir.
    elsewhere = true
    await user.selectOptions(model, 'claude-bedrock-sonnet')
    const dialog = await within(panel).findByRole('alertdialog')
    expect(dialog).toHaveTextContent('efface vos conversations avec le compagnon dans tous les espaces')
    expect(puts).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(puts).toEqual([])
    expect(model).toHaveValue('claude-autre')
  })

  it('lecture impossible : la confirmation est demandée, dans le doute', async () => {
    const { user, panel, model } = await choose()
    elsewhere = null
    await user.selectOptions(model, 'claude-bedrock-sonnet')
    expect(await within(panel).findByRole('alertdialog')).toBeInTheDocument()
    expect(puts).toEqual([])
  })

  it('aucune conversation nulle part : enregistré sans rien demander', async () => {
    const { user, panel, model } = await choose()
    await user.selectOptions(model, 'claude-bedrock-sonnet')
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(within(panel).queryByRole('alertdialog')).not.toBeInTheDocument()
  })
})

describe('Modèle de Copilot', () => {
  const COPILOT_OPTION = { companion_id: 'github-copilot', label: 'GitHub Copilot' }
  const BONJOUR = { id: 1, role: 'user', content: 'bonjour', tools: [], error: null }

  beforeEach(() => {
    companions = [COPILOT]
    engine = { choice: null, valid: false, options: [COPILOT_OPTION] }
  })

  it('conversation vide : le modèle est pris sans confirmation', async () => {
    const { user, panel } = await openPanel('GitHub Copilot')
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    await within(model).findByRole('option', { name: 'GPT-5' })
    await user.selectOptions(model, 'GPT-5')
    await waitFor(() => expect(puts).toEqual([{ companion_id: 'github-copilot', model: 'gpt-5' }]))
    expect(within(panel).queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('conversation non vide : confirmation ; annuler ne change rien, accepter efface', async () => {
    engine = { choice: { companion_id: 'github-copilot', connection_id: null, model: 'gpt-5' }, valid: true, options: [COPILOT_OPTION] }
    stored = [BONJOUR]
    const { user, panel } = await openPanel('GitHub Copilot')
    await within(panel).findByText('bonjour')
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    await within(model).findByRole('option', { name: 'GPT-5' })
    expect(model).toHaveValue('gpt-5')
    await user.selectOptions(model, 'Par défaut')
    const dialog = within(panel).getByRole('alertdialog', { name: 'Modèle' })
    expect(dialog).toHaveTextContent(/efface vos conversations avec le compagnon dans tous les espaces/)
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(puts).toEqual([])
    expect(model).toHaveValue('gpt-5')
    expect(within(panel).getByText('bonjour')).toBeInTheDocument()

    await user.selectOptions(model, 'Claude Sonnet 4.5')
    await user.click(within(panel).getByRole('button', { name: 'Changer et effacer' }))
    await waitFor(() =>
      expect(puts).toEqual([{ companion_id: 'github-copilot', model: 'claude-sonnet-4.5' }]),
    )
    await waitFor(() => expect(within(panel).queryByText('bonjour')).not.toBeInTheDocument())
  })

  it('rechoisir le modèle en cours ne change rien', async () => {
    engine = { choice: { companion_id: 'github-copilot', connection_id: null, model: 'gpt-5' }, valid: true, options: [COPILOT_OPTION] }
    stored = [BONJOUR]
    const { user, panel } = await openPanel('GitHub Copilot')
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    await within(model).findByRole('option', { name: 'GPT-5' })
    await user.selectOptions(model, 'GPT-5')
    expect(within(panel).queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(puts).toEqual([])
  })

  it('modèle choisi qui n’est plus proposé : le volet dit que le modèle par défaut est utilisé', async () => {
    engine = { choice: { companion_id: 'github-copilot', connection_id: null, model: 'o3' }, valid: true, options: [COPILOT_OPTION] }
    const { panel } = await openPanel('GitHub Copilot')
    expect(await within(panel).findByText(/« o3 » ne vous est plus proposé.*modèle par défaut/)).toBeInTheDocument()
    expect(within(panel).getByRole('combobox', { name: 'Modèle' })).toHaveValue('o3')
    expect(within(panel).getByRole('textbox', { name: 'Message au compagnon' })).toBeInTheDocument()
  })

  it('liste illisible : le volet le dit, la conversation reste utilisable', async () => {
    copilotModels = null
    engine = { choice: { companion_id: 'github-copilot', connection_id: null, model: 'gpt-5' }, valid: true, options: [COPILOT_OPTION] }
    const { panel } = await openPanel('GitHub Copilot')
    expect(await within(panel).findByText(/La liste de vos modèles n’a pas pu être lue/)).toBeInTheDocument()
    expect(within(panel).getByRole('combobox', { name: 'Modèle' })).toBeDisabled()
    expect(within(panel).queryByText(/ne vous est plus proposé/)).not.toBeInTheDocument()
    expect(within(panel).getByRole('textbox', { name: 'Message au compagnon' })).toBeEnabled()
  })

  it('pendant un tour, le sélecteur est désactivé', async () => {
    hangSend = true
    const { user, panel } = await openPanel('GitHub Copilot')
    const model = within(panel).getByRole('combobox', { name: 'Modèle' })
    await within(model).findByRole('option', { name: 'GPT-5' })
    expect(model).toBeEnabled()
    await user.type(within(panel).getByRole('textbox', { name: 'Message au compagnon' }), 'bonjour{Enter}')
    await waitFor(() => expect(model).toBeDisabled())
  })

  it('avec d’autres moteurs : le modèle de Copilot suit le choix de Copilot comme moteur', async () => {
    companions = [COPILOT, CLAUDE]
    engine = {
      choice: { companion_id: 'github-copilot', connection_id: null, model: 'gpt-5' },
      valid: true,
      options: [COPILOT_OPTION, DIRECT],
    }
    const { user, panel } = await openPanel('GitHub Copilot')
    const models = within(panel).getAllByRole('combobox', { name: 'Modèle' })
    expect(models).toHaveLength(1)
    expect(await within(models[0]).findByRole('option', { name: 'GPT-5' })).toBeInTheDocument()
    // Une connexion prise dans la liste des moteurs : seul son modèle reste à choisir.
    await user.selectOptions(within(panel).getByRole('combobox', { name: 'Moteur' }), 'Anthropic direct')
    const after = within(panel).getAllByRole('combobox', { name: 'Modèle' })
    expect(after).toHaveLength(1)
    expect(within(after[0]).getByRole('option', { name: 'claude-autre' })).toBeInTheDocument()
  })

  it('Copilot imposé par une règle : le modèle choisi par la personne n’est pas réimposé', () => {
    const imposed = { companion_id: 'github-copilot', label: 'GitHub Copilot', connection_id: null, model: '' }
    const base = { options: [COPILOT_OPTION], imposed, stale: false }
    expect(
      imposedToSave({
        ...base,
        choice: { companion_id: 'github-copilot', connection_id: null, model: 'gpt-5' },
        valid: true,
      } as never),
    ).toBeNull()
    // Un autre moteur enregistré : Copilot est imposé, sans modèle.
    expect(
      imposedToSave({
        ...base,
        choice: { companion_id: 'claude', connection_id: 'c-direct', model: 'claude-autre' },
        valid: false,
      } as never),
    ).toEqual({ companion_id: 'github-copilot' })
  })
})
