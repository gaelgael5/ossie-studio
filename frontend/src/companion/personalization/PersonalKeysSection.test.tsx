import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../../i18n'
import type { CompanionPersonalKeyLine, MyCompanionPersonalKeys } from '../../apiClient'
import { PersonalKeysSection } from './PersonalKeysSection'

// Ticket cbcd24b2 : section « Mes clés de modèles » de la page de personnalisation —
// enregistrer, remplacer, éprouver et supprimer sa clé sur les connexions qui le
// permettent ; la clé n'est jamais affichée après l'enregistrement.

const MINE = '/api/me/companion-keys'
const KEY = 'sk-mammouth-ALICE-0123456789abcdef'

function line(patch: Partial<CompanionPersonalKeyLine> = {}): CompanionPersonalKeyLine {
  return {
    connection_id: 'c1',
    label: 'Mammouth',
    protocol: 'openai',
    base_url: 'https://api.mammouth.ai/v1',
    allowed: true,
    has_key: false,
    state: 'none',
    saved_at: null,
    ...patch,
  }
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

type Call = { path: string; method: string; body?: Record<string, unknown> }

/** Un faux serveur qui tient « mes clés » ; chaque écriture rend la charge complète. */
function setup(
  connections: CompanionPersonalKeyLine[],
  probe: () => Promise<unknown> = () => reply(200, { models: [{ id: 'gemini-2.5-pro', display_name: '' }] }),
  onSubmit = vi.fn(),
) {
  let lines = connections
  const calls: Call[] = []
  const payload = (): MyCompanionPersonalKeys => ({ connections: lines, limits: { key: 4096 } })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined
      calls.push({ path, method, body })
      if (path === MINE) return reply(200, payload())
      const [id, action] = path.slice(MINE.length + 1).split('/')
      if (action === 'models') return probe()
      lines = lines.map((l) =>
        l.connection_id !== id
          ? l
          : method === 'PUT'
            ? { ...l, has_key: true, state: 'active', saved_at: '2026-12-10T09:00:00+00:00' }
            : { ...l, has_key: false, state: 'none', saved_at: null },
      )
      lines = lines.filter((l) => l.allowed || l.has_key)
      return reply(200, payload())
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {/* Comme dans la page : la section vit dans le formulaire de la personnalisation. */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          onSubmit()
        }}
      >
        <PersonalKeysSection />
      </form>
    </QueryClientProvider>,
  )
  return { calls, onSubmit }
}

const writes = (calls: Call[]) => calls.filter((c) => c.method !== 'GET')

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Mes clés de modèles', () => {
  it('aucune connexion ne permet les clés personnelles : la section ne s’affiche pas', async () => {
    const { calls } = setup([])
    await waitFor(() => expect(calls.length).toBe(1))
    expect(screen.queryByRole('region', { name: 'Mes clés de modèles' })).not.toBeInTheDocument()
  })

  it('enregistrer sa clé : elle part au serveur, le champ se vide, la page dit qu’une clé est enregistrée sans la montrer', async () => {
    const { calls, onSubmit } = setup([line()])
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    expect(within(group).getByText('https://api.mammouth.ai/v1')).toBeInTheDocument()
    expect(within(group).getByText('Aucune clé enregistrée')).toBeInTheDocument()
    const input = within(group).getByLabelText('Votre clé')
    expect(input).toHaveAttribute('type', 'password')
    await user.type(input, KEY)
    await user.click(within(group).getByRole('button', { name: 'Enregistrer la clé' }))

    expect(await within(group).findByText('Clé enregistrée')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${MINE}/c1`, method: 'PUT', body: { key: KEY } }])
    expect(within(group).getByLabelText('Remplacer votre clé')).toHaveValue('')
    expect(document.body.innerHTML).not.toContain(KEY)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('Entrée dans le champ enregistre la clé sans envoyer le formulaire de la page', async () => {
    const { calls, onSubmit } = setup([line()])
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    await user.type(within(group).getByLabelText('Votre clé'), `${KEY}{Enter}`)
    expect(await within(group).findByText('Clé enregistrée')).toBeInTheDocument()
    expect(writes(calls)).toHaveLength(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('« Tester » avec la clé saisie, puis avec la clé enregistrée : les modèles de la clé s’affichent', async () => {
    const { calls } = setup([line({ has_key: true, state: 'active', saved_at: '2026-12-10T09:00:00+00:00' })])
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    await user.click(within(group).getByRole('button', { name: 'Tester' }))
    expect(await within(group).findByText('gemini-2.5-pro')).toBeInTheDocument()
    await user.type(within(group).getByLabelText('Remplacer votre clé'), KEY)
    await user.click(within(group).getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(writes(calls)).toHaveLength(2))
    expect(writes(calls)).toEqual([
      { path: `${MINE}/c1/models`, method: 'POST', body: {} },
      { path: `${MINE}/c1/models`, method: 'POST', body: { key: KEY } },
    ])
  })

  it('« Tester » sans clé saisie ni enregistrée est impossible', async () => {
    setup([line()])
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    expect(within(group).getByRole('button', { name: 'Tester' })).toBeDisabled()
  })

  it('clé refusée par le fournisseur : « Tester » le dit', async () => {
    setup([line()], () => reply(502, { error: 'companion_connection_key_refused', error_args: { status: 401 } }))
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    await user.type(within(group).getByLabelText('Votre clé'), KEY)
    await user.click(within(group).getByRole('button', { name: 'Tester' }))
    expect(await within(group).findByText('La clé est refusée (statut 401) : vérifiez-la.')).toBeInTheDocument()
  })

  it('permission retirée : la page le dit, ni saisie ni test, mais la clé peut être supprimée après confirmation', async () => {
    const { calls } = setup([line({ allowed: false, has_key: true, state: 'withdrawn', saved_at: '2026-12-10T09:00:00+00:00' })])
    const user = userEvent.setup()
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    expect(within(group).getByText('Clé enregistrée, mais inutilisée')).toBeInTheDocument()
    expect(within(group).getByText(/ne permet plus les clés personnelles/)).toBeInTheDocument()
    expect(within(group).queryByLabelText(/votre clé/)).not.toBeInTheDocument()
    expect(within(group).queryByRole('button', { name: 'Tester' })).not.toBeInTheDocument()

    await user.click(within(group).getByRole('button', { name: 'Supprimer la clé' }))
    expect(writes(calls)).toEqual([])
    await user.click(within(group).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Mammouth' })).not.toBeInTheDocument())
    expect(writes(calls)).toEqual([{ path: `${MINE}/c1`, method: 'DELETE', body: undefined }])
  })

  it('adresse changée par l’administrateur : la page demande de ressaisir la clé', async () => {
    setup([line({ has_key: true, state: 'address_changed', saved_at: '2026-12-10T09:00:00+00:00' })])
    const group = await screen.findByRole('group', { name: 'Mammouth' })
    expect(within(group).getByText('Clé à ressaisir')).toBeInTheDocument()
    expect(within(group).getByText(/L’adresse de la connexion a changé/)).toBeInTheDocument()
    expect(within(group).getByLabelText('Remplacer votre clé')).toBeInTheDocument()
  })
})
