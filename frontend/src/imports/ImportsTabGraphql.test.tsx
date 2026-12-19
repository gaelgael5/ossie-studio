import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { referentielImports } from '../apiClient'
import { UnsavedProvider, useSaveDirty } from '../referentiels/unsaved'

// Format « GraphQL » de l'onglet Imports (ticket 28032759, epic « Imports par API ») :
// contrat GraphQL et champ de Query, connexion d'API de l'espace et chemin (ticket
// 06e4a2f2), requête et variables vérifiées par rapport au contrat, équivalent curl,
// « Tester » vers l'aperçu. L'appel part du serveur : ici, aucun appel ne vise l'API
// elle-même, seulement nos routes. Rien de ce qui part ne porte de secret, de réglage
// d'authentification ni d'adresse complète.

function TopSave() {
  const all = useSaveDirty(['import'])
  return (
    <button type="button" disabled={!all.dirty || !all.saveable} onClick={() => void all.save()}>
      Enregistrer en haut
    </button>
  )
}

vi.mock('./TemplateEditor', () => ({
  TemplateEditor: ({ value, onChange, onRun }: { value: string; onChange: (v: string) => void; onRun?: () => void }) => (
    <div>
      <textarea aria-label="Template JSLT" value={value} onChange={(e) => onChange(e.target.value)} />
      <button type="button" onClick={() => onRun?.()}>
        Ctrl+F5
      </button>
    </div>
  ),
}))

const BASE = '/api/spaces/s1/branches/b1/referentiels/pays/imports'
const ONE = `${BASE}/pays-gql`
const CONTRACTS = '/api/spaces/s1/branches/b1/contrats-imports'
const QUERY = 'query {\n  pays {\n    code\n    nom\n  }\n}\n'
const REQUEST = { path: '/graphql', query: QUERY, variables: {}, options: { timeout_ms: 30000 } }
// Les connexions d'API de l'espace (ticket 06e4a2f2) : l'adresse de base, le mode et ses
// réglages non secrets ; le secret ne se relit jamais.
const CONNECTION = {
  has_secret: true,
  last_status: 'valid',
  last_error_code: null,
  last_checked_at: null,
  used_by_imports: 0,
}
const APIS = [
  { ...CONNECTION, id: 'c1', label: 'API pays', slug: 'api-pays', base_url: 'https://api.example.org', auth_mode: 'bearer', auth: {} },
  {
    ...CONNECTION,
    id: 'c2',
    label: 'Client pays',
    slug: 'client-pays',
    base_url: 'https://api.example.org',
    auth_mode: 'oauth2',
    auth: { token_url: 'https://auth.example.org/oauth/token', scope: 'pays:lire', client_auth: 'basic' },
  },
  {
    ...CONNECTION,
    id: 'c3',
    label: 'Clé pays',
    slug: 'cle-pays',
    base_url: 'https://api.example.org/v2',
    auth_mode: 'apikey',
    auth: { name: 'api_key', location: 'query' },
  },
  { ...CONNECTION, id: 'c4', label: 'Racine', slug: 'api-racine', base_url: 'https://api.example.org/graphql', auth_mode: 'bearer', auth: {} },
]
/** Ce que la fiche de l'import dit de la connexion citée (relue dans l'espace). */
function connectionOf(slug: string): Record<string, unknown> {
  const found = APIS.find((c) => c.slug === slug)
  if (!found)
    return {
      connection: slug,
      connection_missing: slug !== '',
      connection_label: null,
      connection_base_url: null,
      connection_auth_mode: null,
      connection_auth: null,
    }
  return {
    connection: slug,
    connection_missing: false,
    connection_label: found.label,
    connection_base_url: found.base_url,
    connection_auth_mode: found.auth_mode,
    connection_auth: found.auth,
  }
}
const UN_PAYS = 'query($code: String!) {\n  unPays(code: $code) {\n    code\n    nom\n  }\n}\n'
const DETAIL = {
  slug: 'pays-gql',
  label: 'Pays depuis GraphQL',
  format: 'graphql',
  separator: ';',
  encoding: 'utf-8',
  header: true,
  sheet: '',
  deletion: 'keep',
  contract: 'CTR-GQL',
  last_import: null,
  template: '{"code": $.code}\n',
  example_name: 'pays-gql.exemple.json',
  example_size: 0,
  paths: [],
  operation: 'pays',
  request: REQUEST,
  ...connectionOf('api-pays'),
  legacy: [],
}
// Ce que « Tester » rend : le contenu de `data` (champ unique `pays` déballé).
const RESPONSE = '[\n  {"code": "FR", "nom": "France"},\n  {"code": "DE", "nom": "Allemagne"}\n]'
const TESTED = {
  status: 200,
  reason: 'OK',
  duration_ms: 42,
  content_type: 'application/json',
  content: RESPONSE,
  count: 2,
  target: 'POST https://api.example.org/graphql',
}
const PREVIEW = {
  columns: ['code', 'nom'],
  rows: [
    { code: 'FR', nom: 'France' },
    { code: 'DE', nom: 'Allemagne' },
  ],
  count: 2,
  paths: [{ path: '$.code', kind: 'string', description: '' }],
}
const DONE = {
  ok: true,
  template_problems: [],
  lines: 2,
  new: 2,
  modified: 0,
  unchanged: 0,
  errors: 0,
  error_details: [],
  differences: [],
  deleted: 0,
  kept: 0,
  kept_in_use: 0,
  deletion: 'keep',
  file: 'POST https://api.example.org/graphql',
  revision: 'draft:3',
  run_id: 7,
  last_import: '2026-12-03T10:00:00+00:00',
}

interface Call {
  method: string
  path: string
  body?: BodyInit | null
}

// La vérification simulée : un champ « inconnu » n'existe pas dans le contrat ; une
// requête qui commence par « query { » sans fermer est mal formée (refus 400).
function verify(body: { request?: { query?: string } }): { status: number; body: unknown } {
  const query = body.request?.query ?? ''
  if (query.includes('mutation'))
    return { status: 400, body: { error: 'import_graphql_query_only', error_args: { field: 'query', operation: 'mutation' } } }
  if (query.includes('inconnu'))
    return {
      status: 200,
      body: {
        checked: true,
        errors: [{ message: "Cannot query field 'inconnu' on type 'Pays'.", path: null, line: 4, column: 5 }],
      },
    }
  return { status: 200, body: { checked: true, errors: [] } }
}

function setup(
  options: {
    detail?: Record<string, unknown>
    tester?: { status: number; body: unknown }
    run?: { status: number; body: unknown }
    /** Les capacités de la personne sur l'espace ; par défaut, elle y déclare des sources. */
    capabilities?: string[]
  } = {},
) {
  let detail: Record<string, unknown> = { ...DETAIL, ...options.detail }
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      let status = 200
      if (path === '/api/session') body = { capabilities: [], is_admin: false }
      else if (path === '/api/spaces/s1/me') body = { capabilities: options.capabilities ?? ['sources:declare'] }
      else if (path === '/api/spaces/s1/connections') body = { can_manage: false, forges: [], databases: [], apis: APIS }
      else if (path === CONTRACTS)
        body = {
          contracts: [
            { key: 'CTR-PAYS', name: 'API pays', format: 'openapi', path: '', versions: [], uses: [], use_count: 0, problems: [], state: null },
            { key: 'CTR-GQL', name: 'Graphe pays', format: 'graphql', path: '', versions: [], uses: [], use_count: 1, problems: [], state: null },
          ],
          problems: [],
          formats: ['openapi', 'graphql'],
        }
      else if (path === `${CONTRACTS}/CTR-GQL/operations`)
        body = {
          key: 'CTR-GQL',
          operations: [
            { id: 'pays', name: 'pays', type: '[Pays!]!', summary: 'Tous les pays', request: { query: QUERY, variables: {} } },
            { id: 'unPays', name: 'unPays', type: 'Pays', summary: '', request: { query: UN_PAYS, variables: { code: 'exemple' } } },
          ],
        }
      else if (path === BASE && method === 'GET') body = { imports: [detail] }
      else if (path === BASE) body = { ...DETAIL, ...JSON.parse(String(init?.body)) }
      else if (path === `${ONE}/graphql/verification`) ({ status, body } = verify(JSON.parse(String(init?.body))))
      else if (path === `${ONE}/graphql/tester`) {
        status = options.tester?.status ?? 200
        body = options.tester?.body ?? TESTED
      } else if (path === `${ONE}/graphql`) {
        // Le serveur réécrit la déclaration au nouveau format : connexion et chemin seuls.
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        const rest = Object.fromEntries(Object.entries(detail).filter(([key]) => key !== 'secret' && key !== 'auth'))
        detail = { ...rest, ...sent, ...connectionOf(String(sent.connection ?? '')), legacy: [] }
        body = detail
      } else if (path === `${ONE}/apercu`) body = PREVIEW
      else if (path === `${ONE}/exemple`) {
        detail = { ...detail, example_size: RESPONSE.length, example_name: 'reponse.json' }
        body = detail
      } else if (path === `${ONE}/import` || path === `${ONE}/essai`) {
        status = options.run?.status ?? 200
        body = options.run?.body ?? DONE
      } else if (path.startsWith(ONE)) body = detail
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(JSON.stringify(body)),
        blob: () => Promise.resolve(new Blob([JSON.stringify(body)])),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UnsavedProvider>
          <TopSave />
          <ImportsTab spaceId="s1" branchId="b1" name="pays" imports={referentielImports('s1', 'b1', 'pays')} readOnly={false} />
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

const queryBox = () => screen.getByRole('textbox', { name: 'Requête GraphQL' }) as HTMLTextAreaElement
const variablesBox = () => screen.getByRole('textbox', { name: 'Variables (JSON)' }) as HTMLTextAreaElement
const pathBox = () => screen.getByRole('textbox', { name: 'Chemin du point d’accès' }) as HTMLInputElement
const connectionSelect = () => screen.getByRole('combobox', { name: 'Connexion d’API' }) as HTMLSelectElement
const curlBlock = () => screen.getByLabelText('Équivalent curl')
const setQuery = (text: string) => fireEvent.change(queryBox(), { target: { value: text } })
const sentBody = (call: Call) => JSON.parse(String(call.body)) as Record<string, unknown>
const OUTSIDE = 'Le chemin sort de l’adresse de base de la connexion (autre hôte, adresse complète ou « .. ») : refusé, aucun appel n’est parti.'

/** Les appels vers l'import qui portent un secret, des réglages d'authentification ou une
 * adresse complète (ticket 06e4a2f2 : la connexion seule les porte) ; vide attendu. */
function leaks(calls: Call[]): string[] {
  return calls
    .filter((c) => c.path.startsWith(ONE) && c.body)
    .filter((c) => {
      const text = c.body instanceof FormData ? String(c.body.get('rest') ?? '') : String(c.body)
      return /"(secret|auth|url)"\s*:/.test(text)
    })
    .map((c) => `${c.method} ${c.path}`)
}

describe('Imports — format « GraphQL » (ticket 28032759)', () => {
  it('« GraphQL » se choisit à la création d’un import', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un import' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Pays GQL')
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'GraphQL')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(sentBody(calls.find((c) => c.method === 'POST' && c.path === BASE)!).format).toBe('graphql')
  })

  it('contrat (GraphQL seulement), connexion de l’espace, chemin, requête, variables ; curl POST, le secret en ***', async () => {
    setup()
    expect(await screen.findByRole('tab', { name: '1. GraphQL' })).toBeInTheDocument()
    const contract = await screen.findByRole('combobox', { name: 'Contrat' })
    await waitFor(() => expect(within(contract).getByRole('option', { name: 'Graphe pays (CTR-GQL)' })).toBeInTheDocument())
    expect(within(contract).queryByRole('option', { name: /CTR-PAYS/ })).toBeNull()
    expect(contract).toHaveValue('CTR-GQL')
    // Plus de secret à choisir : une connexion d'API de l'espace.
    expect(screen.queryByRole('combobox', { name: 'Secret' })).toBeNull()
    await waitFor(() => expect(within(connectionSelect()).getByRole('option', { name: 'Clé pays (cle-pays)' })).toBeInTheDocument())
    expect(connectionSelect()).toHaveValue('api-pays')
    expect(connectionSelect()).toBeEnabled()
    expect(screen.getByText('Adresse de base : https://api.example.org')).toBeInTheDocument()
    expect(pathBox()).toHaveValue('/graphql')
    expect(screen.getByText('Sous https://api.example.org, commençant par / ; vide : cette adresse même.')).toBeInTheDocument()
    expect(queryBox()).toHaveValue(QUERY)
    expect(JSON.parse(variablesBox().value)).toEqual({})
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(curlBlock()).toHaveTextContent('"query":')
    // La requête enregistrée est vérifiée par rapport au contrat, sans appel.
    expect(await screen.findByText('Requête conforme au contrat.')).toBeInTheDocument()
  })

  it('choisir un champ de Query préremplit requête et variables ; le chemin reste, le curl suit', async () => {
    setup()
    const user = userEvent.setup()
    const field = await screen.findByRole('combobox', { name: 'Champ de Query' })
    await waitFor(() => expect(within(field).getByRole('option', { name: 'unPays: Pays' })).toBeInTheDocument())
    expect(within(field).getByRole('option', { name: 'pays: [Pays!]! — Tous les pays' })).toBeInTheDocument()
    await user.selectOptions(field, 'unPays')
    expect(queryBox()).toHaveValue(UN_PAYS)
    expect(JSON.parse(variablesBox().value)).toEqual({ code: 'exemple' })
    expect(pathBox()).toHaveValue('/graphql')
    expect(curlBlock()).toHaveTextContent('unPays(code: $code)')
    expect(curlBlock()).toHaveTextContent('"variables":{"code":"exemple"}')
    // Changer le chemin change le curl aussitôt, toujours sous l'adresse de la connexion.
    fireEvent.change(pathBox(), { target: { value: '/v2/graphql' } })
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/v2/graphql'")
  })

  it('requête invalide par rapport au contrat : erreurs sous la requête, rien ne part avant correction', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    setQuery('query {\n  pays {\n    code\n    inconnu\n  }\n}\n')
    expect(await screen.findByText("Ligne 4, colonne 5 : Cannot query field 'inconnu' on type 'Pays'.")).toBeInTheDocument()
    expect(queryBox()).toHaveAttribute('aria-invalid', 'true')
    const check = calls.filter((c) => c.path === `${ONE}/graphql/verification`).pop()!
    expect(sentBody(check)).toMatchObject({
      contract: 'CTR-GQL',
      connection: 'api-pays',
      request: { path: '/graphql', query: expect.stringContaining('inconnu') },
    })
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    // Elle s'enregistre (le contrat peut changer), mais ni essai ni import.
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('La requête GraphQL est à corriger (onglet « GraphQL ») : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(calls.some((c) => c.path.endsWith('/graphql/tester') || c.path.endsWith('/essai') || c.path.endsWith('/import'))).toBe(
      false,
    )
  })

  it('requête refusée par le serveur (mutation) ou variables mal formées : ni « Tester » ni enregistrement', async () => {
    const calls = setup()
    await screen.findByText('Requête conforme au contrat.')
    setQuery('mutation {\n  supprimer\n}\n')
    expect(
      await screen.findByText('Seules les opérations « query » sont acceptées (« mutation » refusée) : un import ne fait que lire.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    setQuery(QUERY)
    fireEvent.change(variablesBox(), { target: { value: '{"code":' } })
    expect(variablesBox()).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText(/JSON mal formé/)).toBeInTheDocument()
    expect(screen.getByText('Corrigez le chemin, la requête ou les variables pour voir l’équivalent curl.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    expect(calls.some((c) => c.path.endsWith('/graphql/tester'))).toBe(false)
  })

  it('« Tester » : le serveur appelle, `data` remplit l’aperçu ; « Enregistrer » garde requête et exemple', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    fireEvent.change(variablesBox(), { target: { value: '{"limite": 2}' } })
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK · 42 ms · 2 éléments/)).toBeInTheDocument()
    const tester = calls.find((c) => c.path === `${ONE}/graphql/tester`)!
    expect(tester.method).toBe('POST')
    // La requête affichée et la connexion de l'espace (son slug), jamais un secret.
    expect(sentBody(tester)).toEqual({
      contract: 'CTR-GQL',
      operation: 'pays',
      connection: 'api-pays',
      request: { ...REQUEST, variables: { limite: 2 } },
    })
    await waitFor(() => expect(calls.some((c) => c.path === `${ONE}/apercu` && String(c.body).includes('"example"'))).toBe(true))
    const sent = sentBody(calls.filter((c) => c.path === `${ONE}/apercu`).pop()!)
    expect(new TextDecoder().decode(Uint8Array.from(atob(String(sent.example)), (ch) => ch.charCodeAt(0)))).toBe(RESPONSE)
    await user.click(screen.getByRole('tab', { name: '2. Aperçu' }))
    expect(await screen.findByText('Allemagne')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql`)!)).toMatchObject({
      connection: 'api-pays',
      request: { path: '/graphql', variables: { limite: 2 } },
    })
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/exemple`)).toBe(true))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    expect(leaks(calls)).toEqual([])
  })

  it('réponse avec `errors` : erreurs affichées, l’aperçu garde son contenu, rien n’est importé', async () => {
    const calls = setup({
      detail: { example_size: 120 },
      tester: {
        status: 502,
        body: {
          error: 'import_graphql_errors',
          error_args: { http_status: 200, count: 1, detail: '[pays.1.nom] Nom indisponible', errors: [] },
        },
      },
      run: {
        status: 502,
        body: {
          error: 'import_graphql_errors',
          error_args: { http_status: 200, count: 1, detail: '[pays.1.nom] Nom indisponible', errors: [] },
        },
      },
    })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    const message = 'L’API GraphQL a répondu des erreurs (1, statut 200) : rien n’est importé. [pays.1.nom] Nom indisponible'
    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(calls.filter((c) => c.path === `${ONE}/apercu`).every((c) => !String(c.body ?? '').includes('"example"'))).toBe(true)
    expect(screen.getByText('Exemple enregistré : la dernière réponse gardée (120 octets).')).toBeInTheDocument()
    // L'import refait l'appel côté serveur ; le refus est dit.
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(await screen.findByText(message)).toBeInTheDocument()
  })

  it('import : « Importer depuis l’API », sans fichier, avec la requête affichée', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    fireEvent.change(variablesBox(), { target: { value: '{"limite": 50}' } })
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.queryByRole('button', { name: 'Importer un fichier…' })).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${ONE}/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${ONE}/import`)!.body as FormData
    expect(form.get('file')).toBeNull()
    expect(JSON.parse(String(form.get('rest')))).toMatchObject({
      connection: 'api-pays',
      request: { path: '/graphql', variables: { limite: 50 } },
    })
    expect(leaks(calls)).toEqual([])
  })

  it('chemin vide : l’adresse de base de la connexion même', async () => {
    const calls = setup({ detail: { ...connectionOf('api-racine'), request: { ...REQUEST, path: '' } } })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    expect(pathBox()).toHaveValue('')
    expect(screen.getByText('Sous https://api.example.org/graphql, commençant par / ; vide : cette adresse même.')).toBeInTheDocument()
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    expect(curlBlock()).not.toHaveTextContent('/graphql/graphql')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${ONE}/graphql/tester`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql/tester`)!)).toMatchObject({
      connection: 'api-racine',
      request: { path: '' },
    })
    expect(leaks(calls)).toEqual([])
  })

  it.each(['//autre.example.org/graphql', 'https://autre.example.org/graphql', '/../graphql', '/%2e%2e/graphql'])(
    'chemin « %s » hors de l’adresse de base : refusé sous le champ, rien ne part',
    async (path) => {
      const calls = setup()
      const user = userEvent.setup()
      await screen.findByText('Requête conforme au contrat.')
      fireEvent.change(pathBox(), { target: { value: path } })
      expect(screen.getByText(OUTSIDE)).toBeInTheDocument()
      expect(pathBox()).toHaveAttribute('aria-invalid', 'true')
      expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
      // Aucun curl vers une autre destination.
      expect(screen.queryByLabelText('Équivalent curl')).toBeNull()
      expect(screen.getByText('Corrigez le chemin, la requête ou les variables pour voir l’équivalent curl.')).toBeInTheDocument()
      await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
      expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
      await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
      expect(
        calls.some(
          (c) =>
            c.path.endsWith('/graphql/tester') ||
            c.path.endsWith('/essai') ||
            c.path.endsWith('/import') ||
            (c.method === 'PUT' && c.path === `${ONE}/graphql`),
        ),
      ).toBe(false)
      // Le chemin refusé n'est même pas soumis à la vérification par rapport au contrat.
      expect(calls.filter((c) => c.path === `${ONE}/graphql/verification`).every((c) => !String(c.body).includes(path))).toBe(
        true,
      )
    },
  )

  it('sans connexion : le curl attend, « Tester », l’essai et l’import aussi ; choisir une connexion débloque', async () => {
    const calls = setup({ detail: connectionOf('') })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    expect(connectionSelect()).toHaveValue('')
    expect(screen.queryByText(/^Adresse de base :/)).toBeNull()
    expect(screen.getByText('Choisissez une connexion d’API pour voir l’équivalent curl.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Équivalent curl')).toBeNull()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('Aucune connexion d’API choisie (onglet de l’appel) : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '1. GraphQL' }))
    await waitFor(() => expect(within(connectionSelect()).getByRole('option', { name: 'API pays (api-pays)' })).toBeInTheDocument())
    await user.selectOptions(connectionSelect(), 'api-pays')
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tester' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${ONE}/graphql/tester`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql/tester`)!).connection).toBe('api-pays')
  })

  it('connexion absente de l’espace : averti, rien ne part', async () => {
    const calls = setup({ detail: connectionOf('api-disparue') })
    await screen.findByText('Requête conforme au contrat.')
    expect(
      screen.getByText(
        'La connexion « api-disparue » n’est pas une connexion d’API de cet espace : ni l’essai ni l’import ne partent. Choisissez une connexion de l’espace.',
      ),
    ).toBeInTheDocument()
    expect(within(connectionSelect()).getByRole('option', { name: 'api-disparue (absente de l’espace)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(calls.some((c) => c.path.endsWith('/graphql/tester'))).toBe(false)
  })

  it('sans droit de déclarer : la connexion enregistrée sert, sans pouvoir en choisir une autre', async () => {
    const calls = setup({ capabilities: ['imports:run'] })
    await screen.findByText('Requête conforme au contrat.')
    expect(connectionSelect()).toHaveValue('api-pays')
    expect(connectionSelect()).toBeDisabled()
    expect(within(connectionSelect()).getByRole('option', { name: 'API pays (api-pays)' })).toBeInTheDocument()
    expect(within(connectionSelect()).queryByRole('option', { name: /cle-pays/ })).toBeNull()
    expect(
      screen.getByText(
        'La connexion enregistrée sert à l’appel. Seuls ceux qui déclarent des sources dans l’espace ou l’administrent en choisissent une autre.',
      ),
    ).toBeInTheDocument()
    // Le curl vient de la fiche de l'import : adresse de base et mode de la connexion.
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(screen.getByRole('button', { name: 'Tester' })).toBeEnabled()
    // Les connexions de l'espace ne sont pas demandées.
    expect(calls.some((c) => c.path === '/api/spaces/s1/connections')).toBe(false)
  })

  it('ancien format (secret et adresse complète) : averti, chemin proposé, rien n’est converti sans « Enregistrer »', async () => {
    const legacy = {
      ...connectionOf(''),
      secret: 'jeton-pays',
      legacy: ['secret', 'request.url'],
      request: { url: 'https://api.example.org/v1/graphql', query: QUERY, variables: {}, options: { timeout_ms: 30000 } },
    }
    const calls = setup({ detail: legacy })
    const user = userEvent.setup()
    expect(
      await screen.findByText(
        'Cet import est à l’ancien format (secret, request.url dans la déclaration) : il est refusé tant qu’il n’est pas enregistré avec une connexion d’API de l’espace. Le chemin de l’ancienne adresse est proposé ci-dessous ; choisissez la connexion, vérifiez le chemin, puis enregistrez.',
      ),
    ).toBeInTheDocument()
    // Le chemin de l'ancienne adresse est proposé, la connexion reste à choisir.
    expect(pathBox()).toHaveValue('/v1/graphql')
    expect(connectionSelect()).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(false)
    await waitFor(() => expect(within(connectionSelect()).getByRole('option', { name: 'API pays (api-pays)' })).toBeInTheDocument())
    await user.selectOptions(connectionSelect(), 'api-pays')
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/v1/graphql'")
    expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(true))
    expect(sentBody(calls.find((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)!)).toEqual({
      contract: 'CTR-GQL',
      operation: 'pays',
      connection: 'api-pays',
      request: { path: '/v1/graphql', query: QUERY, variables: {}, options: { timeout_ms: 30000 } },
    })
    // Relue, la déclaration est au nouveau format : plus d'avertissement.
    await waitFor(() => expect(screen.queryByText(/Cet import est à l’ancien format/)).toBeNull())
    expect(pathBox()).toHaveValue('/v1/graphql')
    expect(leaks(calls)).toEqual([])
  })
})

// Pagination des réponses (ticket 1d19915c) : une connexion Relay ; le serveur suit
// `pageInfo.endCursor` dans la variable désignée. « Tester » n'appelle que la première page.
describe('Imports par API — pagination GraphQL Relay (ticket 1d19915c)', () => {
  const RELAY_QUERY = 'query($after: String) {\n  pays(first: 2, after: $after) {\n    nodes { code nom }\n    pageInfo { hasNextPage endCursor }\n  }\n}\n'
  const modeSelect = () => screen.getByRole('combobox', { name: 'Mode de pagination' })
  const box = (name: string) => screen.getByRole('textbox', { name })

  it('Relay seulement ; chemins à régler ; la ligne du mode dans le curl ; « Tester » envoie le réglage, la vérification non', async () => {
    const calls = setup({
      detail: { request: { ...REQUEST, query: RELAY_QUERY } },
      tester: { status: 200, body: { ...TESTED, pagination: 'relay', next: 'Y3Vyc2V1cjI=' } },
    })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    expect(within(modeSelect()).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucune', 'Connexion Relay (pageInfo)'])
    await user.selectOptions(modeSelect(), 'relay')
    // Les chemins sont requis : rien ne part tant qu'ils manquent.
    expect(screen.getByRole('alert')).toHaveTextContent('Réglage de pagination à corriger : Chemin des éléments, Chemin de pageInfo.')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    fireEvent.change(box('Chemin des éléments'), { target: { value: 'pays.nodes' } })
    fireEvent.change(box('Chemin de pageInfo'), { target: { value: 'pays.pageInfo' } })
    expect(box('Variable du curseur')).toHaveValue('after')
    expect(curlBlock()).toHaveTextContent(
      '# Pagination : connexion Relay, « pays.pageInfo.endCursor » passé dans $after ; le serveur lit les pages suivantes (100 au plus).',
    )
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(
      await screen.findByText('Page suivante trouvée : Y3Vyc2V1cjI=. L’essai et l’import liront toutes les pages.'),
    ).toBeInTheDocument()
    const doc = { mode: 'relay', items: 'pays.nodes', page_info: 'pays.pageInfo', variable: 'after', max_pages: 100 }
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql/tester`)!).pagination).toEqual(doc)
    expect(calls.filter((c) => c.path === `${ONE}/graphql/verification`).every((c) => !('pagination' in sentBody(c)))).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql`)!).pagination).toEqual(doc)
  })

  it('chemin des éléments en mode « Aucune » (décision du 3 décembre) : visible, lu dans data, envoyé et enregistré', async () => {
    const calls = setup({ tester: { status: 200, body: { ...TESTED, count: 3, pagination: 'none', next: null } } })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    expect(modeSelect()).toHaveValue('none')
    const items = box('Chemin des éléments')
    expect(items).toHaveValue('')
    expect(items).toHaveAttribute('placeholder', 'pays.nodes')
    expect(screen.getByText(/Le tableau de data dont chaque élément est un enregistrement/)).toBeInTheDocument()
    fireEvent.change(items, { target: { value: 'pays.nodes' } })
    expect(curlBlock()).not.toHaveTextContent('Pagination')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK · 42 ms · 3 éléments/)).toBeInTheDocument()
    expect(screen.queryByText('Une seule page.')).toBeNull()
    const doc = { mode: 'none', items: 'pays.nodes' }
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql/tester`)!).pagination).toEqual(doc)
    expect(calls.filter((c) => c.path === `${ONE}/graphql/verification`).every((c) => !('pagination' in sentBody(c)))).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql`)!).pagination).toEqual(doc)
  })

  it('variable du curseur au nom invalide : refusée sous le réglage, rien ne part', async () => {
    setup({ detail: { pagination: { mode: 'relay', items: 'pays.nodes', page_info: 'pays.pageInfo', variable: 'after', max_pages: 10 } } })
    await screen.findByText('Requête conforme au contrat.')
    expect(modeSelect()).toHaveValue('relay')
    fireEvent.change(box('Variable du curseur'), { target: { value: '$after' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Réglage de pagination à corriger : Variable du curseur.')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
  })
})

// Clé d'API et client OAuth2 (ticket 9f2bbf44) : depuis le ticket 06e4a2f2, leurs réglages
// non secrets appartiennent à la connexion d'API de l'espace ; l'import ne les porte plus,
// l'écran les lit pour le curl.
describe('Imports par API — clé d’API et client OAuth2 en GraphQL (ticket 9f2bbf44)', () => {
  it('connexion OAuth2 : curl Bearer et sa ligne ; choisir une clé d’API en paramètre : l’enregistrement n’envoie que la connexion', async () => {
    const calls = setup({ detail: connectionOf('client-pays') })
    const user = userEvent.setup()
    await screen.findByText('Requête conforme au contrat.')
    // Les réglages se règlent dans la connexion, pas dans l'import.
    expect(screen.queryByRole('group', { name: 'Client OAuth2 : obtention du jeton' })).toBeNull()
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/graphql'")
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(curlBlock()).toHaveTextContent(
      '# Le jeton Bearer est obtenu par le serveur auprès de https://auth.example.org/oauth/token (client credentials).',
    )
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()

    // Une clé d'API en paramètre, sous une autre adresse de base.
    await waitFor(() => expect(within(connectionSelect()).getByRole('option', { name: 'Clé pays (cle-pays)' })).toBeInTheDocument())
    await user.selectOptions(connectionSelect(), 'cle-pays')
    expect(screen.queryByRole('group', { name: 'Clé d’API : où l’envoyer' })).toBeNull()
    expect(curlBlock()).toHaveTextContent("curl -X POST 'https://api.example.org/v2/graphql?api_key=***'")
    expect(curlBlock()).not.toHaveTextContent('Authorization')
    expect(curlBlock()).not.toHaveTextContent('auth.example.org')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tester' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${ONE}/graphql/tester`)).toBe(true))
    expect(sentBody(calls.find((c) => c.path === `${ONE}/graphql/tester`)!).connection).toBe('cle-pays')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)).toBe(true))
    // La requête enregistrée est inchangée : seule la connexion change.
    expect(sentBody(calls.find((c) => c.method === 'PUT' && c.path === `${ONE}/graphql`)!)).toEqual({
      contract: 'CTR-GQL',
      operation: 'pays',
      connection: 'cle-pays',
      request: REQUEST,
    })
    expect(leaks(calls)).toEqual([])
  })
})
