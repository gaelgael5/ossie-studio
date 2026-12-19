import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { referentielImports } from '../apiClient'
import { UnsavedProvider, useSaveDirty } from '../referentiels/unsaved'

// Format « API REST » de l'onglet Imports (ticket cca4fc61, epic « Imports par API ») :
// contrat et connexion, requête JSON, équivalent curl, « Tester » vers l'aperçu. L'appel
// part du serveur : ici, aucun appel ne vise l'API elle-même, seulement nos routes.
// Depuis le ticket 06e4a2f2, l'import cite une connexion d'API de l'espace (adresse de
// base, authentification, secret) et sa requête n'en porte que le chemin : ni secret, ni
// adresse complète, ni réglage d'authentification ne partent de l'écran.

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
const CONTRACTS = '/api/spaces/s1/branches/b1/contrats-imports'
const SPACE_ME = '/api/spaces/s1/me'
const CONNECTIONS = '/api/spaces/s1/connections'
const REQUEST = {
  method: 'GET',
  path: '/pays',
  query: [['limit', '20']],
  headers: [['Accept', 'application/json']],
  options: { timeout_ms: 30000 },
}

/** Une connexion d'API de l'espace, telle que la liste les rend. */
function apiConnection(slug: string, label: string, baseUrl: string, mode: string, auth: Record<string, unknown> = {}) {
  return {
    id: `id-${slug}`,
    label,
    slug,
    base_url: baseUrl,
    auth_mode: mode,
    auth,
    has_secret: mode !== 'none',
    last_status: 'valid',
    last_error_code: null,
    last_checked_at: null,
    used_by_imports: 0,
  }
}

const APIS = [
  apiConnection('api-pays', 'API Pays', 'https://api.example.org/v1', 'bearer'),
  apiConnection('api-basic', 'API Basic', 'https://api.example.org/v1', 'basic'),
  apiConnection('cle-pays', 'Clé pays', 'https://api.example.org/v1', 'apikey', { name: 'X-API-Key', location: 'header' }),
  apiConnection('cle-param', 'Clé en paramètre', 'https://api.example.org/v1', 'apikey', { name: 'api_key', location: 'query' }),
  apiConnection('client-pays', 'Client pays', 'https://api.example.org/v1', 'oauth2', {
    token_url: 'https://auth.example.org/oauth/token',
    client_auth: 'basic',
  }),
  apiConnection('api-racine', 'API racine', 'https://api.example.org', 'bearer'),
  apiConnection('autre-api', 'Autre API', 'https://autre.example.org/', 'bearer'),
]

/** La fiche d'un import telle que le serveur la rend : la connexion citée décrite d'après
 * l'espace (absente : `connection_missing`). */
function described(detail: Record<string, unknown>, apis = APIS): Record<string, unknown> {
  const found = apis.find((c) => c.slug === detail.connection)
  return {
    ...detail,
    connection_missing: !!detail.connection && !found,
    connection_label: found?.label ?? null,
    connection_base_url: found?.base_url ?? null,
    connection_auth_mode: found?.auth_mode ?? null,
    connection_auth: found?.auth ?? null,
  }
}

const DETAIL = {
  slug: 'pays-api',
  label: 'Pays depuis l’API',
  format: 'rest',
  separator: ';',
  encoding: 'utf-8',
  header: true,
  sheet: '',
  deletion: 'keep',
  contract: 'CTR-PAYS',
  last_import: null,
  template: '{"code": $.code}\n',
  example_name: 'pays-api.example.json',
  example_size: 0,
  paths: [],
  operation: 'GET /pays',
  request: REQUEST,
  connection: 'api-pays',
  legacy: [],
}
const RESPONSE = '[\n  {"code": "FR", "nom": "France"},\n  {"code": "DE", "nom": "Allemagne"}\n]'
const TESTED = {
  status: 200,
  reason: 'OK',
  duration_ms: 42,
  content_type: 'application/json',
  content: RESPONSE,
  count: 2,
  target: 'GET https://api.example.org/v1/pays',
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
  file: 'GET https://api.example.org/v1/pays',
  revision: 'draft:3',
  run_id: 7,
  last_import: '2026-12-03T10:00:00+00:00',
}

interface Call {
  method: string
  path: string
  body?: BodyInit | null
}

function setup(
  options: {
    detail?: Record<string, unknown>
    tester?: { status: number; body: unknown }
    run?: { status: number; body: unknown }
    /** Refus de l'enregistrement de l'appel (PUT `/rest`). */
    save?: { status: number; body: unknown }
    /** Les capacités de la personne dans l'espace ; par défaut, elle y déclare des sources. */
    spaceCapabilities?: string[]
    /** Les connexions d'API de l'espace. */
    apis?: ReturnType<typeof apiConnection>[]
  } = {},
) {
  const apis = options.apis ?? APIS
  let detail: Record<string, unknown> = described({ ...DETAIL, ...options.detail }, apis)
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      let status = 200
      if (path === '/api/session') body = { capabilities: [], is_admin: false }
      else if (path === SPACE_ME) body = { capabilities: options.spaceCapabilities ?? ['sources:declare'] }
      else if (path === CONNECTIONS) body = { can_manage: false, forges: [], databases: [], apis }
      else if (path === CONTRACTS)
        body = {
          contracts: [
            { key: 'CTR-PAYS', name: 'API pays', format: 'openapi', path: '', versions: [], uses: [], use_count: 1, problems: [], state: null },
            { key: 'CTR-GQL', name: 'Graphe', format: 'graphql', path: '', versions: [], uses: [], use_count: 0, problems: [], state: null },
          ],
          problems: [],
          formats: ['openapi', 'graphql'],
        }
      else if (path === `${CONTRACTS}/CTR-PAYS/operations`)
        body = {
          key: 'CTR-PAYS',
          // L'adresse complète du contrat (`url`), et sa requête au chemin complet.
          operations: [
            {
              id: 'GET /pays',
              method: 'GET',
              path: '/pays',
              summary: 'Liste des pays',
              operation_id: 'listPays',
              url: 'https://api.example.org/v1/pays',
              request: { ...REQUEST, path: '/v1/pays' },
            },
            {
              id: 'GET /regions',
              method: 'GET',
              path: '/regions',
              summary: '',
              operation_id: 'listRegions',
              url: 'https://api.example.org/v1/regions',
              request: { ...REQUEST, path: '/v1/regions', query: [] },
            },
            {
              id: 'GET /villes',
              method: 'GET',
              path: '/villes',
              summary: '',
              operation_id: 'listVilles',
              url: 'https://autre.example.org/v1/villes',
              request: { ...REQUEST, path: '/v1/villes', query: [] },
            },
          ],
        }
      else if (path === BASE && method === 'GET') body = { imports: [detail] }
      else if (path === BASE) body = { ...DETAIL, ...JSON.parse(String(init?.body)) }
      else if (path === `${BASE}/pays-api/rest/tester`) {
        status = options.tester?.status ?? 200
        body = options.tester?.body ?? TESTED
      } else if (path === `${BASE}/pays-api/rest`) {
        if (options.save) {
          status = options.save.status
          body = options.save.body
        } else {
          // Enregistrée avec une connexion, la déclaration n'est plus à l'ancien format.
          detail = described({ ...detail, ...JSON.parse(String(init?.body)), legacy: [] }, apis)
          body = detail
        }
      } else if (path === `${BASE}/pays-api/apercu`) body = PREVIEW
      else if (path === `${BASE}/pays-api/exemple`) {
        detail = { ...detail, example_size: RESPONSE.length, example_name: 'reponse.json' }
        body = detail
      } else if (path === `${BASE}/pays-api/import` || path === `${BASE}/pays-api/essai`) {
        status = options.run?.status ?? 200
        body = options.run?.body ?? DONE
      }
      else if (path.startsWith(`${BASE}/pays-api`)) body = detail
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

const requestBox = () => screen.getByRole('textbox', { name: 'Requête JSON' }) as HTMLTextAreaElement
const curlBlock = () => screen.getByLabelText('Équivalent curl')
const connectionSelect = () => screen.getByRole('combobox', { name: 'Connexion d’API' }) as HTMLSelectElement
// Remplacer toute la requête (le JSON contient des accolades, que `type` interprète).
const setRequest = (text: string) => fireEvent.change(requestBox(), { target: { value: text } })
/** La liste des connexions de l'espace est arrivée (elle attend les capacités). */
const listed = () => waitFor(() => expect(within(connectionSelect()).getByRole('option', { name: 'Autre API (autre-api)' })).toBeInTheDocument())
const NO_CURL = 'Choisissez une connexion d’API pour voir l’équivalent curl.'

/** Le corps JSON d'un appel (le dernier vers `path`). */
function sent(calls: Call[], path: string): Record<string, unknown> {
  return JSON.parse(String(calls.filter((c) => c.path === path).pop()!.body))
}

/** Ce qui part ne porte jamais de secret, de réglage d'authentification ni d'adresse
 * complète : la connexion les tient, côté serveur. */
function expectConnectionOnly(body: Record<string, unknown>) {
  expect(body).not.toHaveProperty('secret')
  expect(body).not.toHaveProperty('auth')
  expect(body.request).not.toHaveProperty('url')
}

describe('Imports — format « API REST » (ticket cca4fc61)', () => {
  it('« API REST » se choisit à la création d’un import', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un import' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Pays API')
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'API REST')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === 'POST' && c.path === BASE)!.body)).format).toBe('rest')
  })

  it('contrat (OpenAPI seulement), connexion d’API de l’espace, requête et curl, le secret en ***', async () => {
    const calls = setup()
    expect(await screen.findByRole('tab', { name: '1. API REST' })).toBeInTheDocument()
    expect(screen.getAllByText('API REST').length).toBeGreaterThan(0)
    const contract = await screen.findByRole('combobox', { name: 'Contrat' })
    await waitFor(() => expect(within(contract).getByRole('option', { name: 'API pays (CTR-PAYS)' })).toBeInTheDocument())
    expect(within(contract).queryByRole('option', { name: /CTR-GQL/ })).toBeNull()
    expect(contract).toHaveValue('CTR-PAYS')
    await listed()
    expect(connectionSelect()).toHaveValue('api-pays')
    expect(connectionSelect()).toBeEnabled()
    expect(screen.getByText('Adresse de base : https://api.example.org/v1')).toBeInTheDocument()
    // Plus de secret à choisir ni à créer sur l'écran de l'import.
    expect(screen.queryByRole('combobox', { name: 'Secret' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Nouveau secret' })).toBeNull()
    expect(calls.some((c) => c.path.startsWith('/api/me/secrets') || c.path === '/api/secrets')).toBe(false)
    expect(JSON.parse(requestBox().value)).toEqual(REQUEST)
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
  })

  it('changer le chemin dans le JSON met le curl à jour aussitôt, toujours sous la base', async () => {
    setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, path: '/regions' }))
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/regions?limit=20'")
    expect(curlBlock()).not.toHaveTextContent('/v1/pays')
    // Sans chemin : l'adresse de base même.
    setRequest(JSON.stringify({ ...REQUEST, path: '' }))
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1?limit=20'")
  })

  it('JSON mal formé : « Tester » désactivé, erreur sous le champ, rien ne part', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest('{"path": "/pays",')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(requestBox()).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('alert')).toHaveTextContent('JSON mal formé')
    expect(screen.getByText('Corrigez la requête JSON pour voir l’équivalent curl.')).toBeInTheDocument()
    // Un en-tête Authorization écrit en clair est refusé, comme par le serveur.
    setRequest(JSON.stringify({ ...REQUEST, headers: [['Authorization', 'Bearer abc']] }))
    expect(screen.getByRole('alert')).toHaveTextContent('L’en-tête « Authorization » est refusé')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    // Ni essai ni import, ni enregistrement.
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('La requête JSON est mal formée (onglet « API REST ») : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(calls.some((c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/essai'))).toBe(false)
  })

  // Critère 3 du ticket 06e4a2f2 : l'adresse appelée est toujours base + chemin ; un chemin
  // qui en sort est refusé avant tout appel, encodé ou non.
  it.each([
    '//autre.example.org/x',
    'https://autre.example.org/x',
    '/../x',
    '/v1/../../x',
    '/%2e%2e/x',
    '/%252e%252e/x',
  ])('chemin « %s » hors de la base : erreur sous le champ, ni « Tester », ni essai, ni import, ni enregistrement', async (path) => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, path }))
    expect(requestBox()).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Le chemin sort de l’adresse de base de la connexion (autre hôte, adresse complète ou « .. ») : refusé, aucun appel n’est parti.',
    )
    expect(screen.getByText('Corrigez la requête JSON pour voir l’équivalent curl.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(
      calls.some(
        (c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/essai') || c.path.endsWith('/import') || c.path.endsWith('/rest'),
      ),
    ).toBe(false)
  })

  it('chemin mal formé ou adresse complète de l’ancien format : refusés sous le champ', async () => {
    setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, path: '/pays?actif=1' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Chemin refusé : il commence par /')
    setRequest(JSON.stringify({ ...REQUEST, path: 'pays' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Chemin refusé : il commence par /')
    // `url` n'est plus une clé de la requête : l'adresse vient de la connexion.
    setRequest(JSON.stringify({ ...REQUEST, url: 'https://api.example.org/v1/pays' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Requête JSON invalide : le champ « url » ne convient pas.')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
  })

  it('choisir une opération préremplit la requête, son chemin rapporté à la base de la connexion', async () => {
    setup()
    const user = userEvent.setup()
    const operation = await screen.findByRole('combobox', { name: 'Opération du contrat' })
    await waitFor(() => expect(within(operation).getByRole('option', { name: 'GET /regions' })).toBeInTheDocument())
    await listed()
    await user.selectOptions(operation, 'GET /regions')
    // Le contrat décrit https://api.example.org/v1/regions ; la base est …/v1.
    expect(JSON.parse(requestBox().value)).toEqual({ ...REQUEST, path: '/regions', query: [] })
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/regions'")
    expect(screen.queryByText(/n’est pas sous l’adresse de base/)).toBeNull()
    // Une adresse du contrat hors de la base : le chemin du contrat tel quel, et l'avertissement.
    await user.selectOptions(operation, 'GET /villes')
    expect(JSON.parse(requestBox().value).path).toBe('/v1/villes')
    expect(
      screen.getByText(
        'L’adresse du contrat (https://autre.example.org/v1/villes) n’est pas sous l’adresse de base de la connexion (https://api.example.org/v1) : vérifiez le chemin de la requête.',
      ),
    ).toBeInTheDocument()
    await user.selectOptions(operation, 'GET /regions')
    expect(screen.queryByText(/n’est pas sous l’adresse de base/)).toBeNull()
    // Une connexion à la racine de l'hôte : le chemin complet du contrat.
    await user.selectOptions(connectionSelect(), 'api-racine')
    await user.selectOptions(operation, 'GET /pays')
    expect(JSON.parse(requestBox().value).path).toBe('/v1/pays')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
  })

  it('« Tester » : le serveur appelle, la réponse remplit l’aperçu ; « Enregistrer » garde requête et exemple', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, path: '/v2/pays' }))
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK · 42 ms · 2 éléments/)).toBeInTheDocument()
    const tester = calls.find((c) => c.path === `${BASE}/pays-api/rest/tester`)!
    expect(tester.method).toBe('POST')
    // La requête affichée et le SLUG de la connexion : ni secret, ni adresse, ni réglage.
    expect(JSON.parse(String(tester.body))).toEqual({
      contract: 'CTR-PAYS',
      operation: 'GET /pays',
      connection: 'api-pays',
      request: { ...REQUEST, path: '/v2/pays' },
    })
    // L'aperçu lit la réponse (fichier d'exemple en attente).
    await waitFor(() =>
      expect(calls.some((c) => c.path === `${BASE}/pays-api/apercu` && String(c.body).includes('"example"'))).toBe(true),
    )
    const preview = JSON.parse(String(calls.filter((c) => c.path === `${BASE}/pays-api/apercu`).pop()!.body))
    expect(new TextDecoder().decode(Uint8Array.from(atob(preview.example), (ch) => ch.charCodeAt(0)))).toBe(RESPONSE)
    await user.click(screen.getByRole('tab', { name: '2. Aperçu' }))
    expect(await screen.findByText('Allemagne')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    const saved = sent(calls, `${BASE}/pays-api/rest`)
    expect(saved).toMatchObject({ connection: 'api-pays', request: { path: '/v2/pays' } })
    expectConnectionOnly(saved)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/exemple`)).toBe(true))
    // Relue après l'enregistrement, la requête n'est plus « à enregistrer ».
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    expect(JSON.parse(requestBox().value).path).toBe('/v2/pays')
  })

  it('échec de l’appel : message avec le statut, l’aperçu garde son contenu', async () => {
    const calls = setup({
      detail: { example_size: 120 },
      tester: {
        status: 502,
        body: { error: 'import_rest_status', error_args: { http_status: 503, reason: 'Service Unavailable', duration_ms: 12, excerpt: 'maintenance' } },
      },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/apercu`)).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/L’API a répondu 503 Service Unavailable \(12 ms\) : rien n’est importé/)).toBeInTheDocument()
    // Aucun aperçu relu avec une réponse : seul celui de l'exemple enregistré.
    expect(calls.filter((c) => c.path === `${BASE}/pays-api/apercu`).every((c) => !String(c.body ?? '').includes('"example"'))).toBe(
      true,
    )
    expect(screen.getByText('Exemple enregistré : la dernière réponse gardée (120 octets).')).toBeInTheDocument()
  })

  // Critère 6 du ticket 06e4a2f2 : une connexion qui n'est pas de l'espace (fichier publié
  // hors d'Ossie, connexion supprimée) ; le serveur refuse avant de lire le secret.
  it('connexion absente de l’espace : averti, « Tester », essai et import désactivés ; une autre la répare', async () => {
    const calls = setup({ detail: { connection: 'disparue' } })
    const user = userEvent.setup()
    expect(
      await screen.findByText(
        'La connexion « disparue » n’est pas une connexion d’API de cet espace : ni l’essai ni l’import ne partent. Choisissez une connexion de l’espace.',
      ),
    ).toBeInTheDocument()
    expect(connectionSelect()).toHaveValue('disparue')
    expect(within(connectionSelect()).getByRole('option', { name: 'disparue (absente de l’espace)' })).toBeInTheDocument()
    expect(screen.queryByText(/^Adresse de base/)).toBeNull()
    expect(screen.getByText(NO_CURL)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(
      screen.getByText(
        'La connexion de l’import n’est pas une connexion d’API de cet espace (onglet de l’appel) : ni essai ni import.',
      ),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/import') || c.path.endsWith('/essai'))).toBe(
      false,
    )
    // Choisir une connexion de l'espace répare l'import : à enregistrer.
    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    await listed()
    await user.selectOptions(connectionSelect(), 'api-pays')
    expect(screen.queryByText(/n’est pas une connexion d’API de cet espace/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(sent(calls, `${BASE}/pays-api/rest`).connection).toBe('api-pays')
  })

  it('connexion supprimée entre-temps : le refus du serveur est dit, rien n’est importé', async () => {
    setup({
      run: { status: 409, body: { error: 'import_api_connection_not_in_space', error_args: { connection: 'api-pays' } } },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(
      await screen.findByText(
        'La connexion « api-pays » n’est pas une connexion d’API de cet espace : aucun appel n’est parti. Un import ne cite qu’une connexion de son espace.',
      ),
    ).toBeInTheDocument()
  })

  it('sans connexion : pas de curl, « Tester » désactivé, ni essai ni import ; choisie, elle part à l’enregistrement', async () => {
    const calls = setup({ detail: { connection: '' } })
    const user = userEvent.setup()
    await listed()
    expect(connectionSelect()).toHaveValue('')
    expect(within(connectionSelect()).getByRole('option', { name: '— Choisir une connexion —' })).toBeInTheDocument()
    expect(screen.getByText(NO_CURL)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('Aucune connexion d’API choisie (onglet de l’appel) : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(calls.some((c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/essai') || c.path.endsWith('/import'))).toBe(false)

    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    await user.selectOptions(connectionSelect(), 'api-pays')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
    expect(screen.getByRole('button', { name: 'Tester' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    const saved = sent(calls, `${BASE}/pays-api/rest`)
    expect(saved).toEqual({ contract: 'CTR-PAYS', operation: 'GET /pays', connection: 'api-pays', request: REQUEST })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
  })

  it('import : « Importer depuis l’API », sans fichier, avec la requête et la connexion affichées', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, query: [['limit', '50']] }))
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.queryByRole('button', { name: 'Importer un fichier…' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${BASE}/pays-api/import`)!.body as FormData
    expect(form.get('file')).toBeNull()
    const rest = JSON.parse(String(form.get('rest')))
    expect(rest).toMatchObject({ connection: 'api-pays', request: { path: '/pays', query: [['limit', '50']] } })
    expectConnectionOnly(rest)
  })

  // Critère 1 du ticket 06e4a2f2 : qui déclare des sources dans l'espace, ou l'administre,
  // choisit parmi ses connexions d'API ; changer de connexion change la base et
  // l'authentification du curl, et part comme slug seulement.
  it.each([[['sources:declare']], [['spaces:admin']]])(
    'capacités %j : les connexions d’API de l’espace au choix ; une autre connexion part comme slug, à « Tester » et à l’enregistrement',
    async (spaceCapabilities) => {
      const calls = setup({ spaceCapabilities })
      const user = userEvent.setup()
      await listed()
      const names = within(connectionSelect())
        .getAllByRole('option')
        .map((o) => o.textContent)
      expect(names).toEqual([
        '— Choisir une connexion —',
        'API Pays (api-pays)',
        'API Basic (api-basic)',
        'Clé pays (cle-pays)',
        'Clé en paramètre (cle-param)',
        'Client pays (client-pays)',
        'API racine (api-racine)',
        'Autre API (autre-api)',
      ])
      expect(
        screen.getByText('Une connexion d’API de cet espace : son adresse de base, son authentification et son secret. L’appel part toujours du serveur.'),
      ).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
      await user.selectOptions(connectionSelect(), 'autre-api')
      expect(screen.getByText('Adresse de base : https://autre.example.org/')).toBeInTheDocument()
      expect(curlBlock()).toHaveTextContent("curl 'https://autre.example.org/pays?limit=20'")
      expect(curlBlock()).not.toHaveTextContent('api.example.org')
      expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
      await user.click(screen.getByRole('button', { name: 'Tester' }))
      await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/rest/tester`)).toBe(true))
      const tested = sent(calls, `${BASE}/pays-api/rest/tester`)
      expect(Object.keys(tested).sort()).toEqual(['connection', 'contract', 'operation', 'request'])
      expect(tested.connection).toBe('autre-api')
      expectConnectionOnly(tested)
      await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
      await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
      const saved = sent(calls, `${BASE}/pays-api/rest`)
      expect(saved).toMatchObject({ connection: 'autre-api', request: REQUEST })
      expectConnectionOnly(saved)
      await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
      expect(connectionSelect()).toHaveValue('autre-api')
    },
  )

  it('l’enregistrement refusé par le serveur (choix de connexion interdit) est dit, l’import reste à enregistrer', async () => {
    setup({
      save: { status: 403, body: { error: 'import_api_connection_choice_forbidden' } },
    })
    const user = userEvent.setup()
    await listed()
    await user.selectOptions(connectionSelect(), 'autre-api')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    expect(
      await screen.findByText('Choisir la connexion d’un import demande de déclarer des sources dans l’espace, ou de l’administrer.'),
    ).toBeInTheDocument()
    expect(connectionSelect()).toHaveValue('autre-api')
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
  })
})

// Qui lance l'import sans pouvoir choisir sa connexion (ticket 06e4a2f2, décision de Gael du
// 17/12/2026 : on partage une connexion avec ceux qui créent des sources). L'import se lance
// avec la connexion enregistrée, que la fiche décrit ; le secret n'est jamais vu.
describe('Imports par API — la connexion enregistrée, sans droit de choisir (ticket 06e4a2f2)', () => {
  it.each([[[] as string[]], [['sources:read', 'referentiels:write']]])(
    'capacités %j : la liste n’est pas demandée, la connexion enregistrée est montrée, « Tester » marche',
    async (spaceCapabilities) => {
      const calls = setup({ spaceCapabilities })
      const user = userEvent.setup()
      await waitFor(() => expect(calls.some((c) => c.path === SPACE_ME)).toBe(true))
      expect(await screen.findByText('Adresse de base : https://api.example.org/v1')).toBeInTheDocument()
      expect(connectionSelect()).toHaveValue('api-pays')
      expect(connectionSelect()).toBeDisabled()
      expect(within(connectionSelect()).getByRole('option', { name: 'API Pays (api-pays)' })).toBeInTheDocument()
      expect(
        screen.getByText(
          'La connexion enregistrée sert à l’appel. Seuls ceux qui déclarent des sources dans l’espace ou l’administrent en choisissent une autre.',
        ),
      ).toBeInTheDocument()
      expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
      expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
      await user.click(screen.getByRole('button', { name: 'Tester' }))
      expect(await screen.findByText(/Statut 200 OK/)).toBeInTheDocument()
      expect(sent(calls, `${BASE}/pays-api/rest/tester`).connection).toBe('api-pays')
      expect(calls.some((c) => c.path === CONNECTIONS)).toBe(false)
    },
  )

  it('l’authentification de la connexion enregistrée vient de la fiche : clé d’API en paramètre', async () => {
    const calls = setup({ spaceCapabilities: [], detail: { connection: 'cle-param' } })
    expect(await screen.findByText('Adresse de base : https://api.example.org/v1')).toBeInTheDocument()
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20&api_key=***'")
    expect(curlBlock()).not.toHaveTextContent('Authorization')
    expect(calls.some((c) => c.path === CONNECTIONS)).toBe(false)
  })

  it('espace sans connexion d’API : dit à qui peut choisir', async () => {
    setup({ apis: [], detail: { connection: '' } })
    expect(
      await screen.findByText(
        'Cet espace n’a pas encore de connexion d’API : un administrateur de l’espace en crée une (page de l’espace, Connexions de l’espace).',
      ),
    ).toBeInTheDocument()
    expect(within(connectionSelect()).getAllByRole('option')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
  })
})

// L'ancien format (secret, adresse complète ou réglages d'authentification dans la
// déclaration, ticket 06e4a2f2, critère 7) : refusé par le serveur, jamais converti en
// silence. L'écran propose la conversion (chemin de l'adresse, paramètres dans `query`) ;
// elle ne part qu'avec « Enregistrer », une connexion choisie.
describe('Imports par API — ancien format (ticket 06e4a2f2)', () => {
  const LEGACY = {
    connection: '',
    legacy: ['secret', 'request.url'],
    request: {
      method: 'GET',
      url: 'https://api.example.org/v1/pays?actif=1',
      query: [['limit', '20']],
      headers: [['Accept', 'application/json']],
      options: { timeout_ms: 30000 },
    },
  }

  it('averti ; la requête proposée en chemin, rien ne part sans « Enregistrer » ; enregistrée avec une connexion', async () => {
    const calls = setup({ detail: LEGACY })
    const user = userEvent.setup()
    expect(
      await screen.findByText(
        'Cet import est à l’ancien format (secret, request.url dans la déclaration) : il est refusé tant qu’il n’est pas enregistré avec une connexion d’API de l’espace. Le chemin de l’ancienne adresse est proposé ci-dessous ; choisissez la connexion, vérifiez le chemin, puis enregistrez.',
      ),
    ).toBeInTheDocument()
    // Le chemin de l'adresse ; ses paramètres d'abord, puis ceux de query.
    expect(JSON.parse(requestBox().value)).toEqual({
      method: 'GET',
      path: '/v1/pays',
      query: [
        ['actif', '1'],
        ['limit', '20'],
      ],
      headers: [['Accept', 'application/json']],
      options: { timeout_ms: 30000 },
    })
    // Proposée, pas convertie : sans connexion, rien ne part et rien ne s'enregistre (le
    // serveur demande une connexion).
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    expect(screen.getByText(NO_CURL)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('Aucune connexion d’API choisie (onglet de l’appel) : ni essai ni import.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT' || c.path.endsWith('/rest/tester') || c.path.endsWith('/import'))).toBe(false)

    // La connexion choisie (base …/v1) : le chemin proposé lui est rapporté (`/pays`, pas
    // `/v1/v1/pays`), tant qu'il n'a pas été changé à la main ; puis « Enregistrer ».
    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    await listed()
    await user.selectOptions(connectionSelect(), 'api-pays')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?actif=1&limit=20'")
    expect(JSON.parse(requestBox().value).path).toBe('/pays')
    // Changé à la main, il n'est plus récrit par le choix d'une connexion.
    setRequest(JSON.stringify({ ...JSON.parse(requestBox().value), path: '/pays/europe' }))
    await user.selectOptions(connectionSelect(), '')
    expect(JSON.parse(requestBox().value).path).toBe('/pays/europe')
    await user.selectOptions(connectionSelect(), 'api-pays')
    const fixed = { ...JSON.parse(requestBox().value), path: '/pays' }
    setRequest(JSON.stringify(fixed))
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?actif=1&limit=20'")
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    const saved = sent(calls, `${BASE}/pays-api/rest`)
    expect(saved).toEqual({ contract: 'CTR-PAYS', operation: 'GET /pays', connection: 'api-pays', request: fixed })
    expectConnectionOnly(saved)
    // Relu au nouveau format : plus d'avertissement, plus rien « à enregistrer ».
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    expect(screen.queryByText(/ancien format/)).toBeNull()
    expect(JSON.parse(requestBox().value).path).toBe('/pays')
  })

  it('le refus du serveur nomme l’ancien format et dit quoi faire', async () => {
    // Un fichier écrit hors d'Ossie : une connexion, mais encore un secret.
    setup({
      detail: { legacy: ['secret'] },
      run: { status: 409, body: { error: 'import_api_legacy_format', error_args: { slug: 'pays-api', keys: 'secret' } } },
    })
    const user = userEvent.setup()
    expect(await screen.findByText(/Cet import est à l’ancien format \(secret dans la déclaration\)/)).toBeInTheDocument()
    // Rien à proposer dans la requête : l'import est tout de même « à enregistrer », seul
    // l'enregistrement avec la connexion le convertit.
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(
      await screen.findByText(
        'L’import « pays-api » est à l’ancien format (secret dans la déclaration) : il est refusé, rien n’est converti sans vous. Choisissez une connexion d’API de l’espace dans l’onglet de l’appel et enregistrez la requête.',
      ),
    ).toBeInTheDocument()
  })
})

// Pagination des réponses (ticket 1d19915c) : le réglage se fait sous la requête, le curl
// est celui de la première page avec une ligne qui dit le mode, « Tester » n'appelle que la
// première page et dit si une page suivante a été trouvée. Le serveur lit toutes les pages.
describe('Imports par API — pagination (ticket 1d19915c)', () => {
  const modeSelect = () => screen.getByRole('combobox', { name: 'Mode de pagination' })
  const box = (name: string) => screen.getByRole('textbox', { name })
  const NEXT = 'https://api.example.org/v1/pays?limit=2&page=2'

  it('numéro de page : curl de la première page avec la ligne du mode ; « Tester » envoie le réglage et dit la page suivante', async () => {
    const calls = setup({ tester: { status: 200, body: { ...TESTED, pagination: 'page', next: NEXT } } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    expect(modeSelect()).toHaveValue('none')
    expect(within(modeSelect()).getByRole('option', { name: 'En-tête Link (rel="next")' })).toBeInTheDocument()
    expect(within(modeSelect()).queryByRole('option', { name: /Relay/ })).toBeNull()
    expect(curlBlock()).not.toHaveTextContent('Pagination')
    await user.selectOptions(modeSelect(), 'page')
    expect(box('Paramètre du numéro de page')).toHaveValue('page')
    fireEvent.change(box('Paramètre de taille'), { target: { value: 'limit' } })
    fireEvent.change(box('Taille de page'), { target: { value: '2' } })
    expect(curlBlock()).toHaveTextContent(
      '# Pagination : numéro de page « page » à partir de 1, limit=2 ; le serveur lit les pages suivantes (100 au plus).',
    )
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=2&page=1'")
    // La requête JSON reste celle tapée : le serveur pose les paramètres de chaque page.
    expect(JSON.parse(requestBox().value)).toEqual(REQUEST)
    const doc = { mode: 'page', items: '', param: 'page', first: 1, size_param: 'limit', size: 2, max_pages: 100 }
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(
      await screen.findByText(`Page suivante trouvée : ${NEXT}. L’essai et l’import liront toutes les pages.`),
    ).toBeInTheDocument()
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest/tester`)!.body))).toEqual({
      contract: 'CTR-PAYS',
      operation: 'GET /pays',
      connection: 'api-pays',
      request: REQUEST,
      pagination: doc,
    })
    // « Enregistrer » garde le réglage ; relu, il n'est plus « à enregistrer ».
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest`)!.body)).pagination).toEqual(doc)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    expect(modeSelect()).toHaveValue('page')
  })

  it('réglage enregistré (Link) relu tel quel ; « Tester » dit « Une seule page. » ; l’import envoie le réglage affiché', async () => {
    const saved = { mode: 'link', items: 'data', max_pages: 20 }
    const calls = setup({ detail: { pagination: saved }, tester: { status: 200, body: { ...TESTED, pagination: 'link', next: null } } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    expect(modeSelect()).toHaveValue('link')
    expect(box('Chemin des éléments')).toHaveValue('data')
    expect(box('Nombre maximal de pages')).toHaveValue('20')
    expect(curlBlock()).toHaveTextContent(
      '# Pagination : adresse rel="next" de l’en-tête Link ; le serveur lit les pages suivantes (20 au plus).',
    )
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
    // Relu tel qu'enregistré : rien « à enregistrer ».
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText('Une seule page.')).toBeInTheDocument()
    // Le réglage affiché, pas encore enregistré, part avec l'import.
    fireEvent.change(box('Nombre maximal de pages'), { target: { value: '30' } })
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${BASE}/pays-api/import`)!.body as FormData
    expect(JSON.parse(String(form.get('rest'))).pagination).toEqual({ ...saved, max_pages: 30 })
  })

  it('« Aucune » : rien ne s’ajoute, ni au curl ni à ce qui part, ni sous « Tester »', async () => {
    const calls = setup({ detail: { pagination: { mode: 'page', items: '', param: 'page', first: 1, max_pages: 100 } } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.selectOptions(modeSelect(), 'none')
    expect(curlBlock()).not.toHaveTextContent('Pagination')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20'")
    // Le chemin des éléments reste visible (décision du 3 décembre), vide ici.
    expect(box('Chemin des éléments')).toHaveValue('')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK/)).toBeInTheDocument()
    expect(screen.queryByText('Une seule page.')).toBeNull()
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest/tester`)!.body))).not.toHaveProperty('pagination')
  })

  it('chemin des éléments en mode « Aucune » (décision du 3 décembre) : visible, envoyé à « Tester » et à l’import, enregistré, relu', async () => {
    const calls = setup({ tester: { status: 200, body: { ...TESTED, count: 3, pagination: 'none', next: null } } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    expect(modeSelect()).toHaveValue('none')
    const items = box('Chemin des éléments')
    expect(items).toHaveValue('')
    expect(items).toHaveAttribute('placeholder', 'items')
    expect(screen.getByText(/Le tableau dont chaque élément est un enregistrement/)).toBeInTheDocument()
    fireEvent.change(items, { target: { value: 'items' } })
    // Ni ligne de pagination dans le curl, ni « Une seule page. » sous « Tester ».
    expect(curlBlock()).not.toHaveTextContent('Pagination')
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK/)).toBeInTheDocument()
    expect(screen.queryByText('Une seule page.')).toBeNull()
    const doc = { mode: 'none', items: 'items' }
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest/tester`)!.body)).pagination).toEqual(doc)
    // L'import (sans enregistrer) envoie le chemin affiché.
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${BASE}/pays-api/import`)!.body as FormData
    expect(JSON.parse(String(form.get('rest'))).pagination).toEqual(doc)
    // « Enregistrer » garde le chemin ; relu, il n'est plus « à enregistrer ».
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest`)!.body)).pagination).toEqual(doc)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    await user.click(screen.getByRole('tab', { name: /API REST|Appel/ }))
    expect(modeSelect()).toHaveValue('none')
    expect(box('Chemin des éléments')).toHaveValue('items')
  })

  it('chemin des éléments enregistré en mode « Aucune » : relu tel quel ; mal formé, rien ne part', async () => {
    const calls = setup({ detail: { pagination: { mode: 'none', items: 'data.results' } } })
    await screen.findByLabelText('Équivalent curl')
    expect(modeSelect()).toHaveValue('none')
    expect(box('Chemin des éléments')).toHaveValue('data.results')
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    fireEvent.change(box('Chemin des éléments'), { target: { value: 'data..results' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Réglage de pagination à corriger : Chemin des éléments.')
    expect(box('Chemin des éléments')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    expect(calls.some((c) => c.path.endsWith('/rest/tester'))).toBe(false)
  })

  it('réglage mal formé : erreur sous le réglage, ni « Tester », ni essai, ni import, ni enregistrement', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.selectOptions(modeSelect(), 'offset')
    fireEvent.change(box('Taille de page'), { target: { value: '0' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Réglage de pagination à corriger : Taille de page.')
    expect(box('Taille de page')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('Le réglage de pagination est à corriger (onglet de l’appel) : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(calls.some((c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/essai') || c.path.endsWith('/import'))).toBe(false)
  })

  it('page en erreur au milieu : le numéro de la page et la cause ; l’aperçu garde son contenu', async () => {
    const calls = setup({
      detail: { example_size: 120, pagination: { mode: 'link', items: '', max_pages: 100 } },
      run: {
        status: 502,
        body: {
          error: 'import_api_page_failed',
          error_args: {
            page: 3,
            page_error: 'import_rest_status',
            http_status: 500,
            reason: 'Internal Server Error',
            duration_ms: 5,
            excerpt: 'panne',
          },
        },
      },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(await screen.findByText(/^Page 3 : L’API a répondu 500 Internal Server Error \(5 ms\) : rien n’est importé/)).toBeInTheDocument()
    expect(calls.filter((c) => c.path === `${BASE}/pays-api/apercu`).every((c) => !String(c.body ?? '').includes('"example"'))).toBe(
      true,
    )
  })
})

// Authentification de la connexion (ticket 9f2bbf44, puis 06e4a2f2) : Bearer, Basic, clé
// d'API (en-tête ou paramètre) et client OAuth2 ; leurs réglages NON secrets appartiennent
// à la connexion et se règlent dans son formulaire (connexions de l'espace). L'écran de
// l'import les montre dans le curl, la valeur toujours ***, et n'en envoie aucun.
describe('Imports par API — authentification de la connexion (tickets 9f2bbf44, 06e4a2f2)', () => {
  it('Basic : Authorization: Basic *** ; aucun réglage à faire sur l’import', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await listed()
    await user.selectOptions(connectionSelect(), 'api-basic')
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Basic ***'")
    expect(screen.queryByRole('group', { name: 'Clé d’API : où l’envoyer' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Client OAuth2 : obtention du jeton' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/rest/tester`)).toBe(true))
    expectConnectionOnly(sent(calls, `${BASE}/pays-api/rest/tester`))
  })

  it('clé d’API en en-tête, puis en paramètre : le curl suit la connexion ; seul son slug part', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await listed()
    await user.selectOptions(connectionSelect(), 'cle-pays')
    expect(curlBlock()).toHaveTextContent("-H 'X-API-Key: ***'")
    expect(curlBlock()).not.toHaveTextContent('Authorization')
    expect(screen.queryByRole('group', { name: 'Clé d’API : où l’envoyer' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/rest/tester`)).toBe(true))
    const tested = sent(calls, `${BASE}/pays-api/rest/tester`)
    expect(tested.connection).toBe('cle-pays')
    expectConnectionOnly(tested)

    await user.selectOptions(connectionSelect(), 'cle-param')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?limit=20&api_key=***'")
    expect(curlBlock()).not.toHaveTextContent('X-API-Key')
    // Déjà écrit dans la requête : pas doublé (règle d'urban-http).
    setRequest(JSON.stringify({ ...REQUEST, query: [['api_key', 'public']] }))
    expect(curlBlock()).toHaveTextContent("curl 'https://api.example.org/v1/pays?api_key=public'")
    expect(curlBlock()).not.toHaveTextContent('***')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    const saved = sent(calls, `${BASE}/pays-api/rest`)
    expect(saved.connection).toBe('cle-param')
    expectConnectionOnly(saved)
  })

  it('client OAuth2 : Authorization: Bearer *** et la ligne de l’adresse du jeton de la connexion', async () => {
    setup({ detail: { connection: 'client-pays' } })
    expect(await screen.findByText('Adresse de base : https://api.example.org/v1')).toBeInTheDocument()
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(curlBlock()).toHaveTextContent(
      '# Le jeton Bearer est obtenu par le serveur auprès de https://auth.example.org/oauth/token (client credentials).',
    )
    expect(screen.queryByRole('group', { name: 'Client OAuth2 : obtention du jeton' })).toBeNull()
  })

  it('réglage exigé absent de la connexion : le refus du serveur le dit, rien n’est appelé', async () => {
    setup({
      detail: { connection: 'cle-pays' },
      tester: {
        status: 422,
        body: { error: 'import_api_auth_incomplete', error_args: { connection: 'cle-pays', category: 'api_key', field: 'auth.name' } },
      },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(
      await screen.findByText(
        'La connexion d’API « cle-pays » (catégorie api_key) n’a pas le réglage « auth.name » : un administrateur de l’espace la corrige ; aucun appel n’est parti, rien n’est importé.',
      ),
    ).toBeInTheDocument()
  })

  it('secret de la connexion introuvable : le refus du serveur le dit', async () => {
    setup({
      run: { status: 409, body: { error: 'import_api_connection_secret_missing', error_args: { connection: 'api-pays' } } },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(
      await screen.findByText(
        'Le secret de la connexion d’API « api-pays » est introuvable : un administrateur de l’espace le saisit de nouveau ; aucun appel n’est parti.',
      ),
    ).toBeInTheDocument()
  })

  it('jeton OAuth2 refusé : le refus traduit, rien n’est importé', async () => {
    setup({
      detail: { connection: 'client-pays' },
      tester: {
        status: 502,
        body: {
          error: 'import_api_oauth2_token_http_error',
          error_args: { host: 'auth.example.org', http_status: 401, error: 'invalid_client' },
        },
      },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(
      await screen.findByText(
        'Le point d’accès du jeton OAuth2 (auth.example.org) a refusé le client (statut 401, erreur « invalid_client ») : aucun appel à l’API n’est parti, rien n’est importé.',
      ),
    ).toBeInTheDocument()
  })
})
