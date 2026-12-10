import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionsPage } from './CompanionsPage'

// Ticket 4c851115 : connexions de modèles, section du back-office des compagnons.

const CONNECTIONS = '/api/admin/companion-connections'
const MODELS = `${CONNECTIONS}/models`
const LIMITS = { label: 80, url: 500, key: 4096, model: 200, models: 500, header: 100 }
const KEY = 'sk-ant-api03-CLE-SECRETE'

type Connection = {
  id: string
  label: string
  protocol: 'anthropic' | 'openai'
  base_url: string
  has_key: boolean
  personal_keys: boolean
  models: string[]
  identity_header: string
  portal_url: string
  created_at: string
  updated_at: string
  rules?: { role_id: string | null; role_label: string | null }[]
}

type Body = Record<string, unknown>

function connection(patch: Partial<Connection> = {}): Connection {
  return {
    id: 'c1',
    label: 'Claude direct',
    protocol: 'anthropic',
    base_url: 'https://api.anthropic.com',
    has_key: true,
    personal_keys: false,
    models: [],
    identity_header: '',
    portal_url: '',
    created_at: '2026-12-07T09:00:00+00:00',
    updated_at: '2026-12-07T09:00:00+00:00',
    ...patch,
  }
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

const ANNOUNCED = [
  { id: 'claude-haiku-5-5', display_name: 'Claude Haiku 5.5' },
  { id: 'claude-opus-5-5', display_name: 'Claude Opus 5.5' },
  { id: 'claude-sonnet-5-5', display_name: 'Claude Sonnet 5.5' },
]

/** Un faux serveur qui tient les connexions ; `probe` dit ce que rend « Tester ». */
function setup(
  initial: Connection[] = [],
  {
    capabilities = ['companions:read', 'companions:write'],
    probe = () => reply(200, { models: ANNOUNCED }),
  }: { capabilities?: string[]; probe?: (body: Body) => ReturnType<typeof reply> } = {},
) {
  const server: { connections: Connection[] } = { connections: [...initial] }
  const calls: { path: string; method: string; body?: Body }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Body) : undefined
      calls.push({ path, method, body })
      if (path === '/api/session') return reply(200, { user: { email: 'a@b.c', capabilities }, capabilities })
      if (path === '/api/admin/companions') return reply(200, { companions: [], secrets: [], secret_category: 'github_oauth' })
      if (path === MODELS) return probe(body ?? {})
      if (!path.startsWith(CONNECTIONS)) return reply(200, {})
      const id = path.slice(CONNECTIONS.length + 1)
      const found = server.connections.find((c) => c.id === id)
      if (id && !found) return reply(404, { error: 'companion_connection_not_found', error_args: {} })
      if (method === 'GET')
        return reply(200, { connections: server.connections, protocols: ['anthropic', 'openai'], limits: LIMITS })
      if (method === 'DELETE') {
        server.connections = server.connections.filter((c) => c.id !== id)
        return reply(200, { ok: true })
      }
      const { key, remove_key, ...fields } = body ?? {}
      const hasKey = typeof key === 'string' ? true : remove_key ? false : (found?.has_key ?? false)
      if (!hasKey && !fields.personal_keys)
        return reply(400, {
          error: 'invalid_request',
          error_args: { fields: ['companion_connection_key_or_personal_required'] },
        })
      const saved = connection({
        ...found,
        ...(fields as Partial<Connection>),
        id: found?.id ?? `c${server.connections.length + 1}`,
        has_key: hasKey,
      })
      server.connections = found ? server.connections.map((c) => (c.id === id ? saved : c)) : [...server.connections, saved]
      return reply(found ? 200 : 201, saved)
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, server }
}

type Call = { path: string; method: string; body?: Body }
const writes = (calls: Call[]) =>
  calls.filter((c) => c.path.startsWith(CONNECTIONS) && c.path !== MODELS && c.method !== 'GET')
const probes = (calls: Call[]) => calls.filter((c) => c.path === MODELS)

afterEach(() => vi.unstubAllGlobals())

describe('Connexions de modèles', () => {
  it('on crée une connexion Anthropic : « Tester » liste les modèles, on en coche deux', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    const section = await screen.findByRole('region', { name: 'Connexions de modèles' })
    expect(await within(section).findByText('Aucune connexion pour l’instant.')).toBeInTheDocument()

    await user.click(within(section).getByRole('button', { name: 'Nouvelle connexion' }))
    await user.type(screen.getByLabelText('Libellé'), 'Claude direct')
    await user.type(screen.getByLabelText('Adresse'), 'https://api.anthropic.com')
    await user.type(screen.getByLabelText('Clé commune'), KEY)
    await user.click(screen.getByRole('button', { name: 'Tester' }))

    expect(await screen.findByText('3 modèles annoncés : cochez ceux à autoriser.')).toBeInTheDocument()
    expect(probes(calls)[0].body).toEqual({ protocol: 'anthropic', base_url: 'https://api.anthropic.com', key: KEY })
    await user.click(screen.getByRole('checkbox', { name: /claude-opus-5-5/ }))
    await user.click(screen.getByRole('checkbox', { name: /claude-sonnet-5-5/ }))
    await user.click(screen.getByRole('button', { name: 'Créer la connexion' }))

    expect(await screen.findByText('Connexion « Claude direct » créée.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      {
        path: CONNECTIONS,
        method: 'POST',
        body: {
          label: 'Claude direct',
          protocol: 'anthropic',
          base_url: 'https://api.anthropic.com',
          personal_keys: false,
          models: ['claude-opus-5-5', 'claude-sonnet-5-5'],
          identity_header: '',
          portal_url: '',
          key: KEY,
        },
      },
    ])
    const row = await within(section).findByRole('row', { name: /Claude direct/ })
    expect(within(row).getByText('2 modèles')).toBeInTheDocument()
    expect(within(row).getByText('Clé commune enregistrée')).toBeInTheDocument()
    // La clé ne s'affiche nulle part.
    expect(document.body.textContent).not.toContain(KEY)
  })

  it('la recherche filtre la liste des modèles annoncés', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouvelle connexion' }))
    await user.type(screen.getByLabelText('Adresse'), 'http://litellm:4000')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await user.type(await screen.findByRole('searchbox', { name: 'Rechercher un modèle' }), 'sonnet')
    expect(screen.getByRole('checkbox', { name: /claude-sonnet-5-5/ })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /claude-opus-5-5/ })).not.toBeInTheDocument()
    // Le nom affiché par le fournisseur compte aussi.
    await user.clear(screen.getByRole('searchbox', { name: 'Rechercher un modèle' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle' }), 'Haiku 5.5')
    expect(screen.getByRole('checkbox', { name: /claude-haiku-5-5/ })).toBeInTheDocument()
  })

  it('clé refusée : un message nommé ; on enregistre tout de même, modèles saisis à la main', async () => {
    const { calls } = setup([], {
      probe: () => reply(502, { error: 'companion_connection_key_refused', error_args: { status: 401 } }),
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouvelle connexion' }))
    await user.type(screen.getByLabelText('Libellé'), 'Passerelle')
    await user.selectOptions(screen.getByLabelText('Protocole'), 'openai')
    await user.type(screen.getByLabelText('Adresse'), 'http://litellm:4000/v1')
    await user.click(screen.getByLabelText('Clés personnelles permises'))
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText('La clé est refusée (statut 401) : vérifiez-la.')).toBeInTheDocument()

    await user.type(screen.getByLabelText('Nom d’un modèle'), 'claude-opus-5-5{Enter}')
    await user.type(screen.getByLabelText('Nom d’un modèle'), 'gpt-5')
    await user.click(screen.getByRole('button', { name: 'Ajouter' }))
    await user.click(screen.getByRole('button', { name: 'Retirer gpt-5' }))
    await user.click(screen.getByRole('button', { name: 'Créer la connexion' }))

    expect(await screen.findByText('Connexion « Passerelle » créée.')).toBeInTheDocument()
    expect(writes(calls)[0].body).toMatchObject({
      protocol: 'openai',
      base_url: 'http://litellm:4000/v1',
      personal_keys: true,
      models: ['claude-opus-5-5'],
    })
    expect(writes(calls)[0].body).not.toHaveProperty('key')
  })

  it('ni clé commune ni clés personnelles : refus avec un message nommé', async () => {
    const { server } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouvelle connexion' }))
    await user.type(screen.getByLabelText('Libellé'), 'Vide')
    await user.type(screen.getByLabelText('Adresse'), 'https://api.anthropic.com')
    await user.click(screen.getByRole('button', { name: 'Créer la connexion' }))
    expect(
      await screen.findByText(
        'Une connexion a besoin d’une clé commune, ou des clés personnelles permises : sinon personne ne pourrait s’en servir.',
      ),
    ).toBeInTheDocument()
    expect(server.connections).toEqual([])
  })

  it('modifier sans ressaisir la clé la garde ; « Tester » se sert alors de la clé enregistrée', async () => {
    const { calls } = setup([connection({ models: ['claude-opus-5-5'] })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Claude direct/ })
    await user.click(within(row).getByRole('button', { name: 'Modifier' }))
    const keyInput = screen.getByLabelText('Clé commune')
    expect(keyInput).toHaveValue('')
    expect(keyInput).toHaveAttribute('placeholder', 'Laisser vide pour garder la clé enregistrée')
    expect(screen.getByRole('list', { name: 'Modèles retenus' })).toHaveTextContent('claude-opus-5-5')

    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await screen.findByText('3 modèles annoncés : cochez ceux à autoriser.')
    expect(probes(calls)[0].body).toEqual({
      protocol: 'anthropic',
      base_url: 'https://api.anthropic.com',
      connection_id: 'c1',
    })
    await user.clear(screen.getByLabelText('Libellé'))
    await user.type(screen.getByLabelText('Libellé'), 'Claude')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Connexion « Claude » enregistrée.')).toBeInTheDocument()
    const [update] = writes(calls)
    expect(update.method).toBe('PUT')
    expect(update.body).not.toHaveProperty('key')
    expect(update.body).not.toHaveProperty('remove_key')
  })

  it('changer l’adresse en gardant la clé avertit qu’il faut la ressaisir', async () => {
    setup([connection()])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Modifier' }))
    const warning = 'Vous avez changé l’adresse : ressaisissez la clé commune. Elle n’est envoyée qu’à l’adresse pour laquelle elle a été saisie.'
    expect(screen.queryByText(warning)).not.toBeInTheDocument()
    await user.clear(screen.getByLabelText('Adresse'))
    await user.type(screen.getByLabelText('Adresse'), 'https://autre.exemple.fr')
    expect(screen.getByText(warning)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Clé commune'), KEY)
    expect(screen.queryByText(warning)).not.toBeInTheDocument()
  })

  it('retirer la clé commune envoie remove_key', async () => {
    const { calls } = setup([connection({ personal_keys: true })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Modifier' }))
    await user.click(screen.getByLabelText('Retirer la clé commune'))
    expect(screen.getByLabelText('Clé commune')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await screen.findByText('Connexion « Claude direct » enregistrée.')
    expect(writes(calls)[0].body).toMatchObject({ remove_key: true })
    const row = await screen.findByRole('row', { name: /Claude direct/ })
    expect(within(row).getByText('Pas de clé commune')).toBeInTheDocument()
  })

  it('supprimer demande une confirmation et dit que la clé part avec la connexion', async () => {
    const { calls, server } = setup([connection(), connection({ id: 'c2', label: 'Mammouth', has_key: false, personal_keys: true })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Claude direct/ })
    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Supprimer la connexion' })
    expect(within(dialog).getByText('Supprimer la connexion « Claude direct » ?')).toBeInTheDocument()
    expect(within(dialog).getByText('Sa clé commune sera supprimée du magasin de secrets.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByText('Connexion « Claude direct » supprimée.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${CONNECTIONS}/c1`, method: 'DELETE', body: undefined }])
    await waitFor(() => expect(screen.queryByRole('row', { name: /Claude direct/ })).not.toBeInTheDocument())
    expect(server.connections.map((c) => c.label)).toEqual(['Mammouth'])
  })

  it('supprimer une connexion citée par des règles de choix les nomme dans la confirmation (ticket ecde63ad)', async () => {
    const rules = [
      { role_id: null, role_label: null },
      { role_id: 'r1', role_label: 'Architecte' },
    ]
    setup([connection({ rules }), connection({ id: 'c2', label: 'Mammouth', has_key: false, personal_keys: true })])
    const user = userEvent.setup()
    await user.click(within(await screen.findByRole('row', { name: /Claude direct/ })).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Supprimer la connexion' })
    expect(dialog).toHaveTextContent('Elle sera retirée des règles de choix qui la citent : Pour tout le monde, Architecte.')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await user.click(within(screen.getByRole('row', { name: /Mammouth/ })).getByRole('button', { name: 'Supprimer' }))
    expect(screen.getByRole('alertdialog', { name: 'Supprimer la connexion' })).not.toHaveTextContent(/règles de choix/)
  })

  it('le lien vers la console de la passerelle s’affiche à côté de la connexion', async () => {
    setup([connection({ portal_url: 'https://litellm.exemple.fr/ui', models: ['a'] })])
    const link = await screen.findByRole('link', { name: 'Console de la passerelle' })
    expect(link).toHaveAttribute('href', 'https://litellm.exemple.fr/ui')
    expect(link).toHaveAttribute('target', '_blank')
    expect(screen.getByText('1 modèle')).toBeInTheDocument()
  })

  it('en lecture seule : on voit, sans créer, modifier, supprimer ni tester', async () => {
    const { calls } = setup([connection({ models: ['claude-opus-5-5'] })], { capabilities: ['companions:read'] })
    const user = userEvent.setup()
    const section = await screen.findByRole('region', { name: 'Connexions de modèles' })
    const row = await within(section).findByRole('row', { name: /Claude direct/ })
    expect(within(section).queryByRole('button', { name: 'Nouvelle connexion' })).not.toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    await user.click(within(row).getByRole('button', { name: 'Voir' }))
    expect(screen.getByLabelText('Libellé')).toBeDisabled()
    expect(screen.queryByLabelText('Clé commune')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Tester' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer claude-opus-5-5' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    expect(writes(calls)).toEqual([])
    expect(probes(calls)).toEqual([])
  })
})

// Ticket 61153ea5, comme 223f2395 pour le compagnon : pendant une composition (japonais,
// chinois, coréen), Entrée valide la proposition de caractères, pas le champ.
describe('Connexions : Entrée pendant une composition (IME) n’ajoute pas de modèle (ticket 61153ea5)', () => {
  it.each([
    ['composition en cours (Chrome, Edge)', { key: 'Enter', keyCode: 229, isComposing: true }],
    ['validation de composition sous Safari (code 229, isComposing faux)', { key: 'Enter', keyCode: 229 }],
  ] as const)('%s : rien n’est ajouté ; l’Entrée suivante ajoute le modèle', async (_name, keyEvent) => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouvelle connexion' }))
    const field = screen.getByLabelText('Nom d’un modèle')
    await user.type(field, 'モデル')
    // L'action par défaut (valider la proposition de caractères) n'est pas empêchée.
    expect(fireEvent.keyDown(field, keyEvent)).toBe(true)
    expect(screen.queryByRole('list', { name: 'Modèles retenus' })).not.toBeInTheDocument()
    expect(field).toHaveValue('モデル')
    await user.type(field, '{Enter}')
    expect(screen.getByRole('list', { name: 'Modèles retenus' })).toHaveTextContent('モデル')
  })
})
