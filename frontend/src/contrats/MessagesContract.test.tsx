import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ContratMessagesContent, ContratMessagesSpec } from '../apiClient'
import { ContratPage } from './ContratPage'

// Fiche d'un contrat de messages (MOM, ticket 49e90b62). L'exemple est inventé : une
// boutique en ligne qui publie ses commandes passées et ses expéditions.

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }),
}))

const BASE = '/api/spaces/s1/branches/b1/contrats/CTR-BOUTIQUE'
const MOM = `${BASE}/messages/versions`
const SCHEMA = '{\n  "type": "object",\n  "properties": {"numero": {"type": "string"}}\n}\n'

const SPEC: ContratMessagesSpec = {
  technology: 'kafka',
  channels: [
    {
      name: 'commandes.passees',
      description: 'Les commandes payées.',
      envelope: {
        topic: 'boutique.commandes',
        key: 'Numéro de la commande',
        headers: [
          {
            name: 'correlation-id',
            description: 'Identifiant de suivi',
            required: true,
          },
        ],
      },
      messages: [
        {
          name: 'CommandePassee',
          description: 'Une commande vient d’être payée.',
          payload: {
            format: 'json-schema',
            schema: SCHEMA,
            document: {
              type: 'object',
              properties: { numero: { type: 'string' } },
            },
          },
        },
      ],
    },
    {
      name: 'expeditions',
      envelope: { topic: 'boutique.expeditions' },
      messages: [],
    },
  ],
}

function content(spec: ContratMessagesSpec = SPEC, extra: Partial<ContratMessagesContent> = {}): ContratMessagesContent {
  return {
    version: 'v1',
    frozen: false,
    note: '',
    updated_at: '2026-12-17T10:00:00Z',
    spec,
    problems: [],
    technologies: ['kafka', 'rabbitmq', 'mqtt', 'other'],
    envelope_fields: {
      kafka: ['topic', 'key', 'headers'],
      rabbitmq: ['exchange', 'exchange_type', 'routing_key', 'queue', 'headers'],
      mqtt: ['topic', 'qos', 'retain'],
      other: ['headers'],
    },
    exchange_types: ['direct', 'topic', 'fanout', 'headers'],
    qos_levels: [0, 1, 2],
    payload_formats: ['json-schema'],
    ...extra,
  }
}

function detail(versions: string[]) {
  return {
    key: 'CTR-BOUTIQUE',
    name: 'Boutique en ligne',
    format: 'messages',
    domain: 'boutique',
    path: 'contrats/boutique.ctr-boutique.contrat.yaml',
    versions_deposited: 0,
    versions_raw: 0,
    versions_written: versions.length,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    tags: [],
    tag_vocabulary: [],
    operations: [],
    flows: [],
    document_list: [],
    next_version: versions.length ? `v${versions.length + 1}` : 'v1',
    versions: versions.map((name) => ({
      name,
      origin: 'written',
      file: '',
      source: '',
      path: '',
      note: '',
      updated_at: '',
      available: true,
      problems: [],
    })),
  }
}

type Call = { method: string; path: string; body: unknown }

function setup(
  options: {
    capabilities?: string[]
    versions?: string[]
    spec?: ContratMessagesSpec
    refuse?: { error: string; detail: string }
    problems?: ContratMessagesContent['problems']
  } = {},
) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['contrats:read', 'contrats:write']
  const versions = options.versions ?? ['v1']
  const latest = versions[versions.length - 1]
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
      if (method !== 'GET') calls.push({ method, path, body })
      let answer: unknown = {}
      if (path === '/api/session') answer = { authenticated: true, capabilities }
      else if (method === 'GET' && path.startsWith(`${MOM}/`)) {
        const name = decodeURIComponent(path.slice(MOM.length + 1))
        answer = {
          ...content(options.spec, { problems: options.problems ?? [] }),
          version: name,
          frozen: name !== latest,
        }
      } else if (method !== 'GET' && options.refuse) {
        const refused = {
          error: options.refuse.error,
          error_args: { detail: options.refuse.detail },
        }
        return Promise.resolve({
          ok: false,
          status: 422,
          text: () => Promise.resolve(JSON.stringify(refused)),
        })
      } else if (path === MOM && method === 'POST')
        answer = {
          ...detail(['v1']),
          messages: content({ technology: 'kafka', channels: [] }),
        }
      else if (method !== 'GET') answer = { ...detail(versions), messages: content(options.spec) }
      else if (path === BASE) answer = detail(versions)
      return Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(JSON.stringify(answer)),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-BOUTIQUE']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Fiche d’un contrat de messages (ticket 49e90b62)', () => {
  it('sans version : la première se crée avec sa technologie', async () => {
    const calls = setup({ versions: [] })
    expect(await screen.findByText(/créez la première, avec sa technologie/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Déposer une version' })).toBeNull()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Technologie' }), 'MQTT')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la première version' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: MOM,
        body: { name: 'v1', technology: 'mqtt' },
      }),
    )
  })

  it('tout se lit : technologie, canaux, enveloppe, en-têtes, messages et schéma avec « Copier »', async () => {
    setup()
    const channel = await screen.findByRole('article', {
      name: 'Canal commandes.passees',
    })
    expect(screen.getByRole('combobox', { name: 'Technologie' })).toHaveValue('kafka')
    expect(within(channel).getByText('boutique.commandes')).toBeInTheDocument()
    expect(within(channel).getByText('Numéro de la commande')).toBeInTheDocument()
    expect(
      within(channel).getByRole('table', {
        name: 'En-têtes du canal commandes.passees',
      }),
    ).toHaveTextContent('correlation-idIdentifiant de suiviOui')
    const message = within(channel).getByLabelText('Message CommandePassee')
    expect(within(message).getByText('JSON Schema')).toBeInTheDocument()
    expect(within(message).getByRole('button', { name: 'Copier le schéma' })).toBeInTheDocument()
    // Lecture facile par défaut ; le texte brut, tel que saisi, à côté.
    await userEvent.click(within(message).getByRole('tab', { name: 'Texte brut' }))
    expect(message.textContent).toContain('"numero"')
    expect(screen.getByRole('article', { name: 'Canal expeditions' })).toBeInTheDocument()
  })

  it('un contrat sans canal est signalé', async () => {
    setup({
      spec: { technology: 'kafka', channels: [] },
      problems: [
        {
          code: 'contract_messages_no_channel',
          detail: 'v1',
          where: 'channels',
        },
      ],
    })
    expect(await screen.findByText(/n’a encore aucun canal : ajoutez-en un/)).toBeInTheDocument()
    expect(screen.getByText('Aucun canal pour l’instant.')).toBeInTheDocument()
  })

  it('ajouter un canal : nom, enveloppe Kafka et en-têtes', async () => {
    const calls = setup()
    await screen.findByRole('article', { name: 'Canal commandes.passees' })
    await userEvent.click(screen.getByRole('button', { name: '+ Nouveau canal' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau canal' })
    await userEvent.type(within(dialog).getByLabelText('Nom du canal'), 'retours')
    await userEvent.type(within(dialog).getByLabelText('Topic'), 'boutique.retours')
    // Kafka : ni exchange ni QoS dans la fenêtre.
    expect(within(dialog).queryByLabelText('Exchange')).toBeNull()
    expect(within(dialog).queryByLabelText('QoS')).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: '+ En-tête' }))
    await userEvent.type(within(dialog).getByLabelText('Nom de l’en-tête 1'), 'source')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${MOM}/v1/canaux`,
      body: {
        channel: {
          name: 'retours',
          description: '',
          envelope: {
            topic: 'boutique.retours',
            key: '',
            headers: [{ name: 'source', description: '', required: false }],
          },
        },
        previous: '',
      },
    })
  })

  it('ajouter un message : schéma collé, ou téléversé (le même texte va dans l’éditeur)', async () => {
    const calls = setup()
    const channel = await screen.findByRole('article', {
      name: 'Canal expeditions',
    })
    await userEvent.click(
      within(channel).getByRole('button', {
        name: 'Nouveau message dans le canal expeditions',
      }),
    )
    const dialog = screen.getByRole('dialog', {
      name: 'Nouveau message dans expeditions',
    })
    await userEvent.type(within(dialog).getByLabelText('Nom du message'), 'ExpeditionPartie')
    const yaml = 'type: object\nproperties:\n  envoi:\n    type: string\n'
    await userEvent.upload(
      within(dialog).getByLabelText('Téléverser un schéma (.json, .yaml, .yml)'),
      new File([yaml], 'envoi.yaml', { type: 'application/yaml' }),
    )
    expect(await within(dialog).findByText('Texte de envoi.yaml repris dans l’éditeur.')).toBeInTheDocument()
    expect(within(dialog).getByLabelText(/^Schéma du payload/)).toHaveValue(yaml)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${MOM}/v1/canaux/messages`,
      body: {
        channel: 'expeditions',
        message: {
          name: 'ExpeditionPartie',
          description: '',
          payload: { format: 'json-schema', schema: yaml },
        },
        previous: '',
      },
    })
  })

  it('un schéma collé invalide : le refus du serveur est dit dans la fenêtre', async () => {
    setup({
      refuse: {
        error: 'contract_messages_schema_not_object',
        detail: 'v1 · expeditions · ExpeditionPartie · list',
      },
    })
    const channel = await screen.findByRole('article', {
      name: 'Canal expeditions',
    })
    await userEvent.click(
      within(channel).getByRole('button', {
        name: 'Nouveau message dans le canal expeditions',
      }),
    )
    const dialog = screen.getByRole('dialog', {
      name: 'Nouveau message dans expeditions',
    })
    await userEvent.type(within(dialog).getByLabelText('Nom du message'), 'ExpeditionPartie')
    await userEvent.type(within(dialog).getByLabelText(/^Schéma du payload/), '- envoi')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByText(/Le schéma n’est pas un objet/)).toBeInTheDocument()
  })

  it('changer de technologie : les champs qui ne s’appliquent plus sont annoncés avant d’écrire', async () => {
    const calls = setup()
    await screen.findByRole('article', { name: 'Canal commandes.passees' })
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Technologie' }), 'MQTT')
    const dialog = screen.getByRole('dialog', { name: 'Passer en MQTT ?' })
    expect(within(dialog).getByText('Clé du message')).toBeInTheDocument()
    expect(within(dialog).getByText('En-têtes')).toBeInTheDocument()
    expect(within(dialog).queryByText('Topic')).toBeNull()
    expect(calls).toEqual([])
    await userEvent.click(
      within(dialog).getByRole('button', {
        name: 'Changer et retirer ces champs',
      }),
    )
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'PUT',
        path: `${MOM}/v1/technologie`,
        body: { technology: 'mqtt' },
      }),
    )
  })

  it('une ancienne version est figée : rien ne s’y modifie', async () => {
    setup({ versions: ['v1', 'v2'] })
    await screen.findByRole('article', { name: 'Canal commandes.passees' })
    await userEvent.click(screen.getByRole('button', { name: 'Afficher la version v1' }))
    expect(await screen.findByText(/Version v1 figée/)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('button', { name: '+ Nouveau canal' })).toBeNull())
    expect(
      screen.queryByRole('button', {
        name: 'Modifier le canal commandes.passees',
      }),
    ).toBeNull()
    expect(screen.queryByRole('combobox', { name: 'Technologie' })).toBeNull()
  })

  it('sans contrats:write : lecture seule', async () => {
    setup({ capabilities: ['contrats:read'] })
    const channel = await screen.findByRole('article', {
      name: 'Canal commandes.passees',
    })
    expect(within(channel).getByText('boutique.commandes')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouveau canal' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Nouvelle version' })).toBeNull()
    expect(
      within(channel).queryByRole('button', {
        name: 'Modifier le canal commandes.passees',
      }),
    ).toBeNull()
    expect(within(channel).getByRole('button', { name: 'Copier le schéma' })).toBeInTheDocument()
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : fermer une fenêtre de
// saisie modifiée par « Annuler » le demande.
describe('Contrat de messages : fermer une fenêtre avec une saisie en cours', () => {
  const guardDialog = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })

  it('canal saisi : « Annuler » le demande ; « Enregistrer et quitter » écrit puis ferme', async () => {
    const calls = setup()
    await screen.findByRole('article', { name: 'Canal commandes.passees' })
    await userEvent.click(screen.getByRole('button', { name: '+ Nouveau canal' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau canal' })
    await userEvent.type(within(dialog).getByLabelText('Nom du canal'), 'retours')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(within(guardDialog()!).getByText('Nouveau canal')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toMatchObject({ method: 'PUT', path: `${MOM}/v1/canaux` })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('message saisi : « Annuler » le demande ; « Quitter sans enregistrer » ferme sans écrire', async () => {
    const calls = setup()
    const channel = await screen.findByRole('article', { name: 'Canal expeditions' })
    await userEvent.click(within(channel).getByRole('button', { name: 'Nouveau message dans le canal expeditions' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau message dans expeditions' })
    await userEvent.type(within(dialog).getByLabelText('Nom du message'), 'ExpeditionPartie')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(guardDialog()).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls).toHaveLength(0)
  })

  it('fenêtre ouverte sans saisie : « Annuler » ferme tout de suite', async () => {
    setup()
    await screen.findByRole('article', { name: 'Canal commandes.passees' })
    await userEvent.click(screen.getByRole('button', { name: '+ Nouveau canal' }))
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Nouveau canal' })).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
