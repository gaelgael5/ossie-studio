import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { GraphqlView } from '../apiClient'
import { ContratPage } from './ContratPage'

// Lecture facile d'un contrat GraphQL sur la fiche (ticket docflow 9a218c2b). Exemple abstrait
// et inventé : « Contrat GraphQL de test ». La vue est celle que le serveur calcule
// (`graphql_view`) pour ce schéma SDL :
//   type Query { "Liste les elements." elements(filtre: String): [Element!]! }
//   type Mutation { creerElement(entree: ElementEntree!): Element }
//   "Un element **simple**." type Element { identifiant: ID! libelle: String statut: Statut origine: Inconnu }
//   enum Statut { ACTIF INACTIF }
//   input ElementEntree { libelle: String! }

const BASE = '/api/spaces/s1/branches/b1/contrats'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const SCHEMA = {
  key: 'element-cree', name: 'Élément créé', operation: 'Mutation.creerElement', format: 'json-schema', recognition: '',
  versions: [{ name: '1.0', file: 'schemas/element-cree/1.0.json', url: '', fetched_at: '', available: true }],
  next_version: '1.1', problems: [], flows: [],
}
const DETAIL = {
  key: 'CTR-GQL-TEST', name: 'Contrat GraphQL de test', format: 'graphql', path: 'contrats/tests.ctr-gql-test.contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: ['Query.elements', 'Mutation.creerElement'], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: '1.0', origin: 'deposited', file: 'versions/1.0.graphql', source: '', path: '', available: true, problems: [] }],
  document_list: [], schemas: [SCHEMA], schema_formats: ['json-schema'],
}
const VIEW: GraphqlView = {
  "kind": "graphql",
  "roots": [
    {
      "root": "query",
      "type_name": "Query",
      "anchor": "gql-root-query",
      "description": "",
      "operations": [
        {
          "name": "elements",
          "type": {
            "before": "[",
            "name": "Element",
            "after": "!]!",
            "anchor": "gql-type-Element",
            "undescribed": false
          },
          "required": true,
          "description": "<p>Liste les elements.</p>\n",
          "arguments": [
            {
              "name": "filtre",
              "type": {
                "before": "",
                "name": "String",
                "after": "",
                "anchor": "",
                "undescribed": false
              },
              "required": false,
              "description": ""
            }
          ],
          "label": "Query.elements"
        }
      ]
    },
    {
      "root": "mutation",
      "type_name": "Mutation",
      "anchor": "gql-root-mutation",
      "description": "",
      "operations": [
        {
          "name": "creerElement",
          "type": {
            "before": "",
            "name": "Element",
            "after": "",
            "anchor": "gql-type-Element",
            "undescribed": false
          },
          "required": false,
          "description": "",
          "arguments": [
            {
              "name": "entree",
              "type": {
                "before": "",
                "name": "ElementEntree",
                "after": "!",
                "anchor": "gql-type-ElementEntree",
                "undescribed": false
              },
              "required": true,
              "description": ""
            }
          ],
          "label": "Mutation.creerElement"
        }
      ]
    }
  ],
  "types": [
    {
      "name": "Element",
      "kind": "object",
      "anchor": "gql-type-Element",
      "description": "<p>Un element <strong>simple</strong>.</p>\n",
      "fields": [
        {
          "name": "identifiant",
          "type": {
            "before": "",
            "name": "ID",
            "after": "!",
            "anchor": "",
            "undescribed": false
          },
          "required": true,
          "description": "",
          "arguments": []
        },
        {
          "name": "libelle",
          "type": {
            "before": "",
            "name": "String",
            "after": "",
            "anchor": "",
            "undescribed": false
          },
          "required": false,
          "description": "",
          "arguments": []
        },
        {
          "name": "statut",
          "type": {
            "before": "",
            "name": "Statut",
            "after": "",
            "anchor": "gql-type-Statut",
            "undescribed": false
          },
          "required": false,
          "description": "",
          "arguments": []
        },
        {
          "name": "origine",
          "type": {
            "before": "",
            "name": "Inconnu",
            "after": "",
            "anchor": "",
            "undescribed": true
          },
          "required": false,
          "description": "",
          "arguments": []
        }
      ],
      "values": [],
      "members": [],
      "interfaces": []
    },
    {
      "name": "ElementEntree",
      "kind": "input",
      "anchor": "gql-type-ElementEntree",
      "description": "",
      "fields": [
        {
          "name": "libelle",
          "type": {
            "before": "",
            "name": "String",
            "after": "!",
            "anchor": "",
            "undescribed": false
          },
          "required": true,
          "description": "",
          "arguments": []
        }
      ],
      "values": [],
      "members": [],
      "interfaces": []
    },
    {
      "name": "Statut",
      "kind": "enum",
      "anchor": "gql-type-Statut",
      "description": "",
      "fields": [],
      "values": [
        "ACTIF",
        "INACTIF"
      ],
      "members": [],
      "interfaces": []
    }
  ]
}
const VERSION = `${BASE}/CTR-GQL-TEST/versions/1.0`
const TEXT = 'type Query { elements(filtre: String): [Element!]! }'

function setup(version: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = DETAIL
      if (path === '/api/session') body = { authenticated: true, capabilities: ['contrats:read'] }
      else if (path === VERSION) body = { name: '1.0', format: 'graphql', file: 'versions/1.0.graphql', text: TEXT, readable: null, ...version }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-GQL-TEST']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

async function open(): Promise<HTMLElement> {
  await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
  return screen.findByLabelText('Lecture facile du schéma GraphQL')
}

describe('Lecture facile d’un contrat GraphQL sur la fiche (ticket 9a218c2b)', () => {
  it('montre les opérations par racine et les types par sorte, l’onglet texte reste', async () => {
    setup({ view: VIEW, readable_error: null })
    const view = await open()
    expect(screen.getByRole('tab', { name: 'Lecture facile' })).toHaveAttribute('aria-selected', 'true')
    expect(within(view).getByText('Ce schéma propose 2 opérations : 1 requête et 1 mutation.')).toBeInTheDocument()

    const elements = within(view).getByRole('article', { name: 'Query.elements' })
    expect(within(elements).getByText('elements')).toBeInTheDocument()
    expect(within(elements).getByText('Liste les elements.')).toBeInTheDocument()
    expect(within(elements).getByText('filtre')).toBeInTheDocument()
    expect(within(elements).getByText('facultatif')).toBeInTheDocument()
    expect(within(elements).getByText((_, node) => node?.tagName === 'CODE' && node.textContent === '[Element!]!')).toBeInTheDocument()

    const creer = within(view).getByRole('article', { name: 'Mutation.creerElement' })
    expect(within(creer).getByText('obligatoire')).toBeInTheDocument()
    expect(within(creer).getByRole('link', { name: 'ElementEntree' })).toHaveAttribute('href', '#gql-type-ElementEntree')
    // Les schémas complémentaires de l'opération restent signalés sous elle.
    expect(within(creer).getByRole('button', { name: 'Voir le schéma complémentaire' })).toBeInTheDocument()

    const statut = within(view).getByRole('article', { name: 'Statut' })
    expect(within(statut).getByText('ACTIF')).toBeInTheDocument()
    expect(within(statut).getByText('INACTIF')).toBeInTheDocument()
    expect(within(view).getByRole('article', { name: 'ElementEntree' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(screen.queryByLabelText('Lecture facile du schéma GraphQL')).toBeNull()
    expect(await screen.findByText(/elements\(filtre: String\)/)).toBeInTheDocument()
  })

  it('un clic sur Element mène à sa description, dans la page', async () => {
    setup({ view: VIEW, readable_error: null })
    const view = await open()
    const link = within(within(view).getByRole('article', { name: 'Query.elements' })).getByRole('link', { name: 'Element' })
    expect(link).toHaveAttribute('href', '#gql-type-Element')
    const target = within(view).getByRole('article', { name: 'Element' })
    expect(target).toHaveAttribute('id', 'gql-type-Element')
    await userEvent.click(link)
    expect(target).toHaveFocus()
    expect(within(target).getByText('simple').tagName).toBe('STRONG')
  })

  it('un type cité mais pas décrit : son nom, sans lien, marqué « non décrit »', async () => {
    setup({ view: VIEW, readable_error: null })
    const element = within(await open()).getByRole('article', { name: 'Element' })
    const row = within(element).getByText('origine').closest('tr')!
    expect(within(row).getByText('Inconnu')).toBeInTheDocument()
    expect(within(row).queryByRole('link', { name: 'Inconnu' })).toBeNull()
    expect(within(row).getByText('non décrit')).toBeInTheDocument()
  })

  it('version illisible : l’onglet lecture facile le dit, l’onglet texte montre le fichier', async () => {
    setup({ view: null, readable_error: 'Syntax Error: Unexpected Name "typo".' })
    await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
    const banner = await screen.findByRole('status')
    expect(within(banner).getByText(/Ce fichier ne se lit pas/)).toBeInTheDocument()
    expect(within(banner).getByText('Détail : Syntax Error: Unexpected Name "typo".')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(await screen.findByText(/elements\(filtre: String\)/)).toBeInTheDocument()
  })
})
