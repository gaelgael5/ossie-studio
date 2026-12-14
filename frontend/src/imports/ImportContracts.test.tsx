import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportContractPicker } from './ImportContractDialog'
import { ImportContractsPage } from './ImportContractsPage'

// Contrats d'import (ticket 7b164d3f) : la page « Connecteurs Imports » du menu Réglages
// et la fenêtre de dépôt réutilisable depuis l'onglet Imports.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats-imports'

function item(key: string, name: string, format: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    format,
    path: `contrats-imports/${key.toLowerCase()}/contrat.yaml`,
    versions: [{ name: 'v1', file: 'versions/v1.yaml', available: true }],
    uses: [],
    use_count: 0,
    problems: [],
    state: null,
    ...extra,
  }
}

const USES = [
  { target: 'referentiel', owner: 'pays', slug: 'depuis-api', label: 'Pays depuis l’API' },
  { target: 'cartographie', owner: 'application', slug: 'catalogue', label: 'Catalogue' },
]

const LIST = [
  item('CTR-COMMANDES', 'API Commandes', 'openapi', {
    versions: [
      { name: 'v1', file: 'versions/v1.yaml', available: true },
      { name: 'v2', file: 'versions/v2.json', available: true },
    ],
    uses: USES,
    use_count: 2,
  }),
  item('CTR-ARTICLES', 'Articles', 'graphql', { state: 'created' }),
]

const ANALYSIS_OK = {
  valid: true,
  error: null,
  format: 'openapi',
  spec: 'swagger',
  openapi: '2.0',
  contract_format: null,
  suggested_name: 'v1',
  replaces: false,
  title: 'API Clients',
  declared_version: '1.2.0',
  operations: 3,
}

const ANALYSIS_REFUSED = {
  valid: false,
  error: { code: 'import_contract_unrecognized', detail: '' },
  format: null,
  contract_format: null,
  suggested_name: '',
  replaces: false,
}

interface Options {
  capabilities?: string[]
  analysis?: Record<string, unknown>
}

function stub(options: Options = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const contracts = [...LIST]
  const capabilities = options.capabilities ?? ['referentiels:read', 'referentiels:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === BASE && method === 'GET') body = { contracts, problems: [], formats: ['openapi', 'graphql'] }
      else if (path === `${BASE}/analyser`) body = options.analysis ?? ANALYSIS_OK
      else if (path === BASE && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string }
        const created = item(req.key, req.name, 'openapi', { state: 'created' })
        contracts.push(created)
        body = created
      } else if (path === `${BASE}/CTR-COMMANDES` && method === 'DELETE') {
        status = 409
        body = {
          error: 'import_contract_in_use',
          error_args: { detail: 'CTR-COMMANDES', count: 2, names: 'Pays depuis l’API, Catalogue', uses: USES },
        }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function wrap(node: React.ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

function row(text: string): HTMLElement {
  return screen.getByText(text).closest('tr') as HTMLElement
}

async function pickFile(dialog: HTMLElement, name: string, content: string) {
  const file = new File([content], name, { type: 'text/plain' })
  fireEvent.change(within(dialog).getByLabelText('Fichier'), { target: { files: [file] } })
}

describe('Page « Connecteurs Imports »', () => {
  it('liste les contrats : nom, clé, format, versions téléchargeables, imports qui l’utilisent', async () => {
    stub()
    wrap(<ImportContractsPage />)
    expect(await screen.findByText('API Commandes')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Connecteurs Imports' })).toBeInTheDocument()
    const commandes = row('API Commandes')
    expect(within(commandes).getByText('CTR-COMMANDES')).toBeInTheDocument()
    expect(within(commandes).getByText('OpenAPI')).toBeInTheDocument()
    expect(within(commandes).getByTitle('Télécharger la version v2')).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/versions/v2/telecharger`,
    )
    expect(within(commandes).getByRole('link', { name: 'Télécharger' })).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/versions/v2/telecharger`,
    )
    expect(within(commandes).getByText('2 imports')).toBeInTheDocument()
    expect(within(commandes).getByRole('link', { name: 'Référentiel pays › Pays depuis l’API' })).toHaveAttribute(
      'href',
      '/referentiels/pays',
    )
    expect(within(commandes).getByRole('link', { name: 'Type application › Catalogue' })).toHaveAttribute(
      'href',
      '/cartographie/types/application',
    )
    const articles = row('Articles')
    expect(within(articles).getByText('GraphQL')).toBeInTheDocument()
    expect(within(articles).getByText('Aucun')).toBeInTheDocument()
    expect(within(articles).getByText('nouveau')).toBeInTheDocument()
  })

  it('ajouter par dépôt : analyse, nom et clé proposés, version préremplie', async () => {
    const calls = stub()
    wrap(<ImportContractsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un contrat' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat d’import' })
    await pickFile(dialog, 'swagger.yaml', 'swagger: "2.0"\n')
    expect(await within(dialog).findByText(/Contrat OpenAPI reconnu \(Swagger 2\.0\) — API Clients \(1\.2\.0\)/)).toBeInTheDocument()
    expect(within(dialog).getByText('3 opérations')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('API Clients')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('CTR-API-CLIENTS')
    expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Déposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(JSON.parse(post.body!)).toEqual({
      key: 'CTR-API-CLIENTS',
      name: 'API Clients',
      version: 'v1',
      filename: 'swagger.yaml',
      content: 'swagger: "2.0"\n',
    })
    expect(await screen.findByText('CTR-API-CLIENTS')).toBeInTheDocument()
  })

  it('ajouter en collant le contenu du contrat (08/12/2026)', async () => {
    const calls = stub()
    wrap(<ImportContractsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un contrat' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat d’import' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'ou coller le contenu du contrat' }))
    const area = within(dialog).getByLabelText('Contenu du contrat')
    // Un JSON collé : nommé « .json » pour l'analyse (le serveur le rangera en YAML).
    await userEvent.click(area)
    await userEvent.paste('{"openapi": "3.0.0"}')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Analyser le contenu collé' }))
    expect(await within(dialog).findByText(/Contrat OpenAPI reconnu/)).toBeInTheDocument()
    const analysed = calls.find((c) => c.path === `${BASE}/analyser`)!
    expect(JSON.parse(analysed.body!)).toMatchObject({ filename: 'contrat.json', content: '{"openapi": "3.0.0"}' })
  })

  it('un fichier ni OpenAPI ni GraphQL : refus avec le message, rien n’est envoyé', async () => {
    const calls = stub({ analysis: ANALYSIS_REFUSED })
    wrap(<ImportContractsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un contrat' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat d’import' })
    await pickFile(dialog, 'service.wsdl', '<definitions/>')
    expect(await within(dialog).findByText(/ni un contrat OpenAPI \(3\.x ou Swagger 2\.0\) ni un contrat GraphQL/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Déposer' })).toBeDisabled()
    expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(false)
  })

  it('supprimer un contrat utilisé par deux imports : refus, les deux imports nommés', async () => {
    stub()
    wrap(<ImportContractsPage />)
    await screen.findByText('API Commandes')
    const commandes = row('API Commandes')
    await userEvent.click(within(commandes).getByRole('button', { name: 'Supprimer' }))
    await userEvent.click(within(commandes).getByRole('button', { name: 'Confirmer la suppression' }))
    expect(await within(commandes).findByText(/utilisé par des imports \(2\) : Pays depuis l’API, Catalogue/)).toBeInTheDocument()
    expect(within(commandes).getByText('Imports qui l’utilisent :')).toBeInTheDocument()
    expect(within(commandes).getAllByRole('link', { name: 'Référentiel pays › Pays depuis l’API' })).toHaveLength(2)
  })

  it('sans le droit de modifier les imports : lecture seule', async () => {
    stub({ capabilities: ['cartographie:read'] })
    wrap(<ImportContractsPage />)
    await screen.findByText('API Commandes')
    expect(screen.getByText(/Lecture seule/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter un contrat' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remplacer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    expect(within(row('API Commandes')).getByRole('link', { name: 'Télécharger' })).toBeInTheDocument()
  })

  it('le droit de modifier la cartographie suffit pour écrire', async () => {
    stub({ capabilities: ['cartographie:read', 'cartographie:write'] })
    wrap(<ImportContractsPage />)
    expect(await screen.findByRole('button', { name: 'Ajouter un contrat' })).toBeInTheDocument()
  })
})

function PickerHost({ format }: { format?: 'openapi' | 'graphql' }) {
  const [value, setValue] = useState('')
  return (
    <>
      <ImportContractPicker spaceId="s1" branchId="b1" format={format} value={value} onChange={setValue} />
      <output aria-label="choisi">{value}</output>
    </>
  )
}

describe('Ajout depuis l’onglet Imports (liste des contrats + « Ajouter »)', () => {
  it('liste les contrats du format ; après le dépôt, le contrat est sélectionné', async () => {
    stub()
    wrap(<PickerHost format="openapi" />)
    const select = await screen.findByLabelText('Contrat')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'API Commandes (CTR-COMMANDES)' })).toBeInTheDocument())
    expect(within(select).queryByRole('option', { name: 'Articles (CTR-ARTICLES)' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat d’import' })
    await pickFile(dialog, 'swagger.yaml', 'swagger: "2.0"\n')
    await within(dialog).findByText(/Contrat OpenAPI reconnu/)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Déposer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByLabelText('choisi')).toHaveTextContent('CTR-API-CLIENTS')
    expect(screen.getByLabelText('Contrat')).toHaveValue('CTR-API-CLIENTS')
  })

  it('un contrat d’un autre format que celui attendu ne se dépose pas', async () => {
    stub({ analysis: { ...ANALYSIS_OK, format: 'graphql', spec: 'graphql', title: undefined, operations: undefined } })
    wrap(<PickerHost format="openapi" />)
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat d’import' })
    await pickFile(dialog, 'schema.graphql', 'type Query { a: Int }')
    expect(await within(dialog).findByText('Ce fichier est un contrat GraphQL : un contrat OpenAPI est attendu ici.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Déposer' })).toBeDisabled()
  })
})
