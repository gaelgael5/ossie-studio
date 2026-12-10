import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'

// Ticket 91d29a37 : schémas complémentaires sous chaque opération, sur la fiche du contrat.

const BASE = '/api/spaces/s1/branches/b1/contrats'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const SCHEMA = {
  key: 'commande-creee', name: 'Commande créée', operation: 'POST /messages', format: 'json-schema',
  recognition: 'typeEvenement = COMMANDE_CREEE',
  versions: [{ name: '1.0', file: 'schemas/commande-creee/1.0.json', url: '', fetched_at: '', available: true }],
  next_version: '1.1', problems: [],
  flows: [{ ref: 'flux/REL-ENVOIE', name: 'Envoie la commande', path: 'p', operation: 'POST /messages', schema: 'commande-creee', version: '', broken: '' }],
}
const GONE = {
  ...SCHEMA, key: 'ancien', name: 'Ancien message', operation: 'POST /anciens', versions: [], flows: [], next_version: 'v1',
  problems: [{ path: 'p', code: 'contract_schema_operation_unknown', detail: 'ancien · POST /anciens', field: 'schemas[1]' }],
}
const DETAIL = {
  key: 'CTR-A', name: 'API A', format: 'openapi', path: 'contrats/ctr-a/contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: ['GET /etat', 'POST /messages'], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: 'v1', origin: 'deposited', file: 'versions/v1.yaml', source: '', path: '', available: true, problems: [] }],
  document_list: [], schemas: [SCHEMA, GONE], schema_formats: ['json-schema', 'avro', 'xsd', 'protobuf'],
}
const DOCUMENT = {
  title: 'Commande créée', type: 'object', required: ['id'],
  properties: { id: { type: 'string', description: 'Identifiant de la commande' }, lignes: { type: 'array', items: { type: 'object', properties: { sku: { type: 'string' } } } } },
}
const READABLE = {
  openapi: '3.0.3', title: 'A', version: '1', description: '', servers: [], objects: [], schemas: {},
  operations: [
    { method: 'POST', path: '/messages', summary: 'Envoyer', description: '', operation_id: '', tags: [], deprecated: false, parameters: [], body: null, responses: [] },
  ],
}

type Reply = { status?: number; body: unknown }

function setup(replies: Record<string, Reply> = {}, capabilities = ['contrats:read', 'contrats:write']) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let reply: Reply = { body: DETAIL }
      if (path === '/api/session') reply = { body: { authenticated: true, capabilities } }
      else if (replies[`${method} ${path}`]) reply = replies[`${method} ${path}`]!
      const status = reply.status ?? 200
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(reply.body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-A']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

async function section(): Promise<HTMLElement> {
  return screen.findByRole('region', { name: 'Schémas complémentaires' })
}

describe('Schémas complémentaires sur la fiche du contrat (ticket 91d29a37)', () => {
  it('regroupés par opération : versions, reconnaissance, signalement, flux qui le citent', async () => {
    setup()
    const zone = await section()
    expect(within(zone).getByRole('heading', { name: 'POST /messages' })).toBeInTheDocument()
    const block = within(zone).getByRole('article', { name: 'Commande créée' })
    expect(within(block).getByText('1 version')).toBeInTheDocument()
    expect(within(block).getByText('Reconnaissance : typeEvenement = COMMANDE_CREEE')).toBeInTheDocument()
    expect(within(block).getByRole('link', { name: 'Envoie la commande' })).toBeInTheDocument()
    // L'opération disparue vient après, et son schéma est signalé, pas supprimé.
    expect(within(zone).getByRole('heading', { name: 'POST /anciens' })).toBeInTheDocument()
    expect(within(zone).getByText(/L’opération n’existe dans aucune version du contrat/)).toBeInTheDocument()
    // Ticket 93a2df79 : seul un contrat de fichiers a son PDF aujourd'hui.
    expect(screen.queryByRole('link', { name: /PDF/ })).toBeNull()
  })

  it('ajouter un schéma : seules les opérations du contrat sont proposées, JSON Schema par défaut', async () => {
    const calls = setup()
    await userEvent.click(within(await section()).getByRole('button', { name: '+ Ajouter un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un schéma complémentaire' })
    const operation = within(dialog).getByRole('combobox', { name: 'Opération' })
    expect(within(operation).getAllByRole('option').map((o) => o.textContent)).toEqual(['GET /etat', 'POST /messages'])
    await userEvent.selectOptions(operation, 'POST /messages')
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Clé/ }), 'Commande-Annulee')
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Nom' }), 'Commande annulée')
    expect(within(dialog).getByRole('combobox', { name: 'Format' })).toHaveValue('json-schema')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter le schéma' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)!
    expect(JSON.parse(post.body!)).toEqual({
      key: 'commande-annulee', name: 'Commande annulée', operation: 'POST /messages', format: 'json-schema', recognition: '',
    })
  })

  it('ajouter un schéma : la clé se déduit du nom, jusqu’à ce qu’on la tape soi-même', async () => {
    const calls = setup()
    await userEvent.click(within(await section()).getByRole('button', { name: '+ Ajouter un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un schéma complémentaire' })
    const key = within(dialog).getByRole('textbox', { name: /Clé/ })
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Nom' }), 'Commande annulée (v2)')
    expect(key).toHaveValue('commande-annulee-v2')
    // Clé retouchée à la main : le nom ne la change plus.
    await userEvent.clear(key)
    await userEvent.type(key, 'Annulation ')
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Nom' }), ' bis')
    expect(key).toHaveValue('annulation-')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter le schéma' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)!
    // Le tiret laissé en fin de saisie est retiré à l'envoi.
    expect(JSON.parse(post.body!)).toMatchObject({ key: 'annulation', name: 'Commande annulée (v2) bis' })
  })

  it('contrat sans version (non téléchargeable, 08/12/2026) : l’opération se saisit', async () => {
    const bare = { ...DETAIL, versions: [], versions_deposited: 0, operations: [], schemas: [] }
    const calls = setup({ [`GET ${BASE}/CTR-A`]: { body: bare } })
    await userEvent.click(within(await section()).getByRole('button', { name: '+ Ajouter un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un schéma complémentaire' })
    expect(within(dialog).queryByRole('combobox', { name: 'Opération' })).not.toBeInTheDocument()
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Opération/ }), ' POST /parcels ')
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Clé/ }), 'colis')
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Nom' }), 'Colis')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter le schéma' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/CTR-A/schemas`)!
    expect(JSON.parse(post.body!).operation).toBe('POST /parcels')
  })

  it('déposer une version : nom proposé, dépôt ; un JSON Schema invalide est refusé avec le message', async () => {
    const calls = setup({
      [`PUT ${BASE}/CTR-A/schemas/commande-creee/versions/1.1`]: {
        status: 422,
        body: { error: 'contract_schema_content_invalid', error_args: { detail: 'commande-creee · 1.1 : 12 is not valid' } },
      },
    })
    const block = within(await section()).getByRole('article', { name: 'Commande créée' })
    await userEvent.click(within(block).getByRole('button', { name: 'Déposer une version' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle version de « Commande créée »' })
    expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('1.1')
    fireEvent.drop(within(dialog).getByRole('button', { name: /Déposez le fichier du contrat ici/ }), {
      dataTransfer: { files: [new File(['{"type": 12}'], 'commande.json')], items: [] },
    })
    await within(dialog).findByText('commande.json')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Déposer' }))
    expect(await within(dialog).findByText(/Ce fichier ne correspond pas au format du schéma/)).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!)).toEqual({ filename: 'commande.json', content: '{"type": 12}', replace: false })
  })

  it('afficher une version JSON Schema : arbre des propriétés, types, obligatoires, descriptions', async () => {
    setup({
      [`GET ${BASE}/CTR-A/schemas/commande-creee/versions/1.0`]: {
        body: { schema: 'commande-creee', name: '1.0', format: 'json-schema', file: 'f', text: JSON.stringify(DOCUMENT), document: DOCUMENT },
      },
    })
    const block = within(await section()).getByRole('article', { name: 'Commande créée' })
    await userEvent.click(within(block).getByRole('button', { name: 'Afficher' }))
    const view = await screen.findByRole('region', { name: 'Schéma commande-creee — version 1.0' })
    // À gauche l'arborescence, à droite le détail de ce qu'on a cliqué (Gael, 10/12/2026).
    const tree = await within(view).findByRole('tree', { name: 'Arborescence du schéma' })
    const detail = within(view).getByRole('complementary', { name: 'Détail de la propriété choisie' })
    const id = within(tree).getByRole('treeitem', { name: /^id/ })
    expect(within(id).getByLabelText('obligatoire')).toBeInTheDocument()
    expect(within(detail).getByRole('heading', { name: 'Commande créée' })).toBeInTheDocument()
    await userEvent.click(within(id).getByText('id'))
    expect(id).toHaveAttribute('aria-selected', 'true')
    expect(within(detail).getByRole('heading', { name: 'id' })).toBeInTheDocument()
    expect(within(detail).getByText('Identifiant de la commande')).toBeInTheDocument()
    // Les lignes se déplient : leurs éléments portent `sku`.
    const lignes = within(tree).getByRole('treeitem', { name: /^lignes/ })
    expect(within(lignes).getByText('object[]')).toBeInTheDocument()
    expect(within(tree).queryByText('sku')).toBeNull()
    await userEvent.click(within(lignes).getByText('lignes'))
    await userEvent.keyboard('{ArrowRight}')
    expect(within(tree).getByText('sku')).toBeInTheDocument()
    await userEvent.keyboard('{ArrowRight}')
    expect(within(detail).getByRole('heading', { name: 'sku' })).toBeInTheDocument()
    expect(within(detail).getByText('Commande créée › lignes › sku')).toBeInTheDocument()
  })

  it('la lecture facile OpenAPI indique l’opération qui a des schémas, avec un lien', async () => {
    setup({ [`GET ${BASE}/CTR-A/versions/v1`]: { body: { name: 'v1', format: 'openapi', file: 'f', text: 'x', readable: READABLE } } })
    await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
    expect(await screen.findByText('1 schéma')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Voir le schéma complémentaire' })).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : lecture seule', async () => {
    setup({}, ['contrats:read'])
    const zone = await section()
    expect(within(zone).queryByRole('button', { name: '+ Ajouter un schéma' })).not.toBeInTheDocument()
    expect(within(zone).queryByRole('button', { name: 'Déposer une version' })).not.toBeInTheDocument()
    expect(within(zone).queryByRole('button', { name: 'Retirer' })).not.toBeInTheDocument()
    expect(within(zone).getAllByRole('button', { name: 'Afficher' }).length).toBeGreaterThan(0)
  })
})

describe('Schémas complémentaires : la version affichée suit le brouillon (ticket 41590598)', () => {
  const VERSION = `GET ${BASE}/CTR-A/schemas/commande-creee/versions/1.0`
  const text = (content: string) => ({ body: { schema: 'commande-creee', name: '1.0', format: 'avro', file: 'f', text: content, document: null } })

  async function showVersion(replies: Record<string, Reply>) {
    const calls = setup(replies)
    const block = within(await section()).getByRole('article', { name: 'Commande créée' })
    await userEvent.click(within(block).getByRole('button', { name: 'Afficher' }))
    const view = await screen.findByRole('region', { name: 'Schéma commande-creee — version 1.0' })
    expect(await within(view).findByText(/ancien contenu/)).toBeInTheDocument()
    return { calls, block, view }
  }

  it('« Remplacer » la version affichée par un fichier : le nouveau contenu s’affiche sans autre geste', async () => {
    const replies: Record<string, Reply> = { [VERSION]: text('ancien contenu') }
    const { block, view } = await showVersion(replies)
    await userEvent.click(within(block).getByRole('button', { name: 'Remplacer' }))
    const dialog = screen.getByRole('dialog', { name: 'Remplacer la version 1.0' })
    fireEvent.drop(within(dialog).getByRole('button', { name: /Déposez le fichier du contrat ici/ }), {
      dataTransfer: { files: [new File(['nouveau'], 'commande.avsc')], items: [] },
    })
    await within(dialog).findByText('commande.avsc')
    await userEvent.click(within(dialog).getByRole('checkbox'))
    replies[VERSION] = text('nouveau contenu')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remplacer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await within(view).findByText(/nouveau contenu/)).toBeInTheDocument()
  })

  it('remplacement par « Ajouter par URL » sous le même nom : le nouveau contenu s’affiche', async () => {
    const replies: Record<string, Reply> = { [VERSION]: text('ancien contenu') }
    const { block, view } = await showVersion(replies)
    await userEvent.click(within(block).getByRole('button', { name: 'Ajouter par URL' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle version de « Commande créée »' })
    await userEvent.type(within(dialog).getByLabelText('URL du schéma'), 'https://exemple.org/commande.avsc')
    const name = within(dialog).getByLabelText('Nom de la version')
    await userEvent.clear(name)
    await userEvent.type(name, '1.0')
    await userEvent.click(within(dialog).getByRole('checkbox'))
    replies[VERSION] = text('nouveau contenu')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remplacer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await within(view).findByText(/nouveau contenu/)).toBeInTheDocument()
  })

  it('retrait du schéma entier pendant qu’une de ses versions est affichée : la vue disparaît', async () => {
    const { calls, block } = await showVersion({ [VERSION]: text('ancien contenu') })
    await userEvent.click(within(block).getAllByRole('button', { name: 'Retirer' })[0]!)
    await userEvent.click(within(block).getByRole('button', { name: 'Confirmer le retrait' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/CTR-A/schemas/commande-creee`)).toBe(true))
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Schéma commande-creee — version 1.0' })).not.toBeInTheDocument(),
    )
  })
})
