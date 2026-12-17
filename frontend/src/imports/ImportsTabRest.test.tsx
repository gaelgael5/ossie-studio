import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { referentielImports } from '../apiClient'
import { UnsavedProvider, useSaveDirty } from '../referentiels/unsaved'

// Format « API REST » de l'onglet Imports (ticket cca4fc61, epic « Imports par API ») :
// contrat et secret, requête JSON, équivalent curl, « Tester » vers l'aperçu. L'appel
// part du serveur : ici, aucun appel ne vise l'API elle-même, seulement nos routes.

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
const REQUEST = {
  method: 'GET',
  url: 'https://api.exemple.fr/v1/pays',
  query: [['limit', '20']],
  headers: [['Accept', 'application/json']],
  options: { timeout_ms: 30000 },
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
  example_name: 'pays-api.exemple.json',
  example_size: 0,
  paths: [],
  operation: 'GET /pays',
  request: REQUEST,
  secret: 'jeton-pays',
  secret_missing: false,
  secret_category: 'api_token',
  secret_categories: { api_token: 'bearer', api_basic: 'basic', api_key: 'apikey', api_oauth2_client: 'oauth2' },
}
const RESPONSE = '[\n  {"code": "FR", "nom": "France"},\n  {"code": "DE", "nom": "Allemagne"}\n]'
const TESTED = {
  status: 200,
  reason: 'OK',
  duration_ms: 42,
  content_type: 'application/json',
  content: RESPONSE,
  count: 2,
  target: 'GET https://api.exemple.fr/v1/pays',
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
  file: 'GET https://api.exemple.fr/v1/pays',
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
    /** Les capacités de la personne ; par défaut, elle administre les secrets. */
    capabilities?: string[]
    /** Administrateur de l'instance, seul à créer un secret sans propriétaire qu'il pourra
     * choisir (faille H11) ; par défaut, oui. */
    admin?: boolean
    /** Les secrets qu'elle peut choisir en plus de ceux de l'administrateur (ticket 8b109524). */
    choices?: Record<string, unknown>[]
  } = {},
) {
  let detail: Record<string, unknown> = { ...DETAIL, ...options.detail }
  const created: { slug: string; label: string; category: string; mine: boolean }[] = []
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      let status = 200
      if (path === '/api/session')
        body = { capabilities: options.capabilities ?? ['secrets:read', 'secrets:write'], is_admin: options.admin ?? true }
      else if ((path === '/api/secrets' || path === '/api/me/secrets') && method === 'POST') {
        const sent = JSON.parse(String(init?.body))
        created.push({ slug: sent.slug, label: sent.label, category: sent.category, mine: path === '/api/me/secrets' })
        body = { slug: sent.slug }
      } else if (path === '/api/me/secrets/choices?usage=person')
        body = {
          secrets: [
            { slug: 'jeton-pays', label: 'Jeton pays', category: 'api_token', updated_at: '', used_by: 0 },
            { slug: 'forge', label: 'Forge', category: 'github', updated_at: '', used_by: 0 },
            { slug: 'cle-pays', label: 'Clé pays', category: 'api_key', updated_at: '', used_by: 0 },
            { slug: 'client-pays', label: 'Client pays', category: 'api_oauth2_client', updated_at: '', used_by: 0 },
            ...(options.choices ?? []),
            ...created.map((s) => ({ ...s, updated_at: '' })),
          ],
          categories: {
            api_token: 'Jeton d’API (Bearer)',
            api_basic: 'Identifiant et mot de passe d’API (Basic)',
            api_key: 'Clé d’API (en-tête ou paramètre)',
            api_oauth2_client: 'Client OAuth2 (client credentials)',
            github: 'GitHub',
          },
          category_inputs: {
            api_token: 'masked',
            api_basic: 'user_token',
            api_key: 'masked',
            api_oauth2_client: 'user_token',
            github: 'masked',
          },
        }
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
          operations: [
            { id: 'GET /pays', method: 'GET', path: '/pays', summary: 'Liste des pays', operation_id: 'listPays', request: REQUEST },
            {
              id: 'GET /regions',
              method: 'GET',
              path: '/regions',
              summary: '',
              operation_id: 'listRegions',
              request: { ...REQUEST, url: 'https://api.exemple.fr/v1/regions', query: [] },
            },
          ],
        }
      else if (path === BASE && method === 'GET') body = { imports: [detail] }
      else if (path === BASE) body = { ...DETAIL, ...JSON.parse(String(init?.body)) }
      else if (path === `${BASE}/pays-api/rest/tester`) {
        status = options.tester?.status ?? 200
        body = options.tester?.body ?? TESTED
      } else if (path === `${BASE}/pays-api/rest`) {
        detail = { ...detail, ...JSON.parse(String(init?.body)) }
        body = detail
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
// Remplacer toute la requête (le JSON contient des accolades, que `type` interprète).
const setRequest = (text: string) => fireEvent.change(requestBox(), { target: { value: text } })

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

  it('contrat (OpenAPI seulement), secret (catégories d’API seulement), requête et curl, le secret en ***', async () => {
    setup()
    expect(await screen.findByRole('tab', { name: '1. API REST' })).toBeInTheDocument()
    expect(screen.getAllByText('API REST').length).toBeGreaterThan(0)
    const contract = await screen.findByRole('combobox', { name: 'Contrat' })
    await waitFor(() => expect(within(contract).getByRole('option', { name: 'API pays (CTR-PAYS)' })).toBeInTheDocument())
    expect(within(contract).queryByRole('option', { name: /CTR-GQL/ })).toBeNull()
    expect(contract).toHaveValue('CTR-PAYS')
    const secret = screen.getByRole('combobox', { name: 'Secret' })
    await waitFor(() => expect(within(secret).getByRole('option', { name: 'Jeton pays (jeton-pays)' })).toBeInTheDocument())
    expect(within(secret).queryByRole('option', { name: /forge/ })).toBeNull()
    expect(secret).toHaveValue('jeton-pays')
    expect(JSON.parse(requestBox().value)).toEqual(REQUEST)
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=20'")
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
  })

  it('changer l’URL dans le JSON met le curl à jour aussitôt', async () => {
    setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, url: 'https://autre.exemple.fr/v2/pays' }))
    expect(curlBlock()).toHaveTextContent("curl 'https://autre.exemple.fr/v2/pays?limit=20'")
    expect(curlBlock()).not.toHaveTextContent('api.exemple.fr/v1')
  })

  it('JSON mal formé : « Tester » désactivé, erreur sous le champ, rien ne part', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest('{"url": "https://api.exemple.fr/v1/pays",')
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

  it('choisir une opération préremplit la requête', async () => {
    setup()
    const user = userEvent.setup()
    const operation = await screen.findByRole('combobox', { name: 'Opération du contrat' })
    await waitFor(() => expect(within(operation).getByRole('option', { name: 'GET /regions' })).toBeInTheDocument())
    await user.selectOptions(operation, 'GET /regions')
    expect(JSON.parse(requestBox().value).url).toBe('https://api.exemple.fr/v1/regions')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/regions'")
  })

  it('« Tester » : le serveur appelle, la réponse remplit l’aperçu ; « Enregistrer » garde requête et exemple', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    setRequest(JSON.stringify({ ...REQUEST, url: 'https://api.exemple.fr/v2/pays' }))
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByText(/Statut 200 OK · 42 ms · 2 éléments/)).toBeInTheDocument()
    const tester = calls.find((c) => c.path === `${BASE}/pays-api/rest/tester`)!
    expect(tester.method).toBe('POST')
    // La requête affichée et la RÉFÉRENCE du secret, jamais une valeur.
    expect(JSON.parse(String(tester.body))).toEqual({
      contract: 'CTR-PAYS',
      operation: 'GET /pays',
      secret: 'jeton-pays',
      request: { ...REQUEST, url: 'https://api.exemple.fr/v2/pays' },
    })
    // L'aperçu lit la réponse (fichier d'exemple en attente).
    await waitFor(() =>
      expect(calls.some((c) => c.path === `${BASE}/pays-api/apercu` && String(c.body).includes('"example"'))).toBe(true),
    )
    const sent = JSON.parse(String(calls.filter((c) => c.path === `${BASE}/pays-api/apercu`).pop()!.body))
    expect(new TextDecoder().decode(Uint8Array.from(atob(sent.example), (ch) => ch.charCodeAt(0)))).toBe(RESPONSE)
    await user.click(screen.getByRole('tab', { name: '2. Aperçu' }))
    expect(await screen.findByText('Allemagne')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === `${BASE}/pays-api/rest`)!.body)).request.url).toBe(
      'https://api.exemple.fr/v2/pays',
    )
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/exemple`)).toBe(true))
    // Relue après l'enregistrement, la requête n'est plus « à enregistrer ».
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    expect(JSON.parse(requestBox().value).url).toBe('https://api.exemple.fr/v2/pays')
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

  it('secret supprimé ou plus accessible : averti, « Tester » désactivé ; l’import refusé par le serveur est dit', async () => {
    setup({
      detail: { secret: 'disparu', secret_missing: true, secret_category: null },
      run: { status: 409, body: { error: 'import_rest_secret_missing', error_args: { secret: 'disparu' } } },
    })
    const user = userEvent.setup()
    expect(await screen.findByText(/Le secret « disparu » n’existe plus ou ne vous est pas accessible/)).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Secret' })).toHaveValue('disparu')
    expect(screen.getByRole('option', { name: 'disparu (indisponible)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(
      await screen.findByText(
        'Le secret « disparu » n’existe plus ou ne vous est pas accessible : aucun appel n’est parti, rien n’est importé.',
      ),
    ).toBeInTheDocument()
  })

  it('partage du secret jamais réglé : dit à part, « Tester » désactivé (décision de Gael, ticket 1491e6ba)', async () => {
    setup({
      detail: { secret: 'ancien', secret_missing: false, secret_unshared: true, secret_category: null },
      run: { status: 409, body: { error: 'import_rest_secret_unshared', error_args: { secret: 'ancien' } } },
    })
    const user = userEvent.setup()
    expect(await screen.findByText(/Le partage du secret « ancien » n’a jamais été réglé/)).toBeInTheDocument()
    expect(screen.queryByText(/n’existe plus ou ne vous est pas accessible/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    expect(await screen.findByText(/Demandez à l’administrateur des secrets de régler son partage \(page Secrets\) ; aucun appel/)).toBeInTheDocument()
  })

  it('import : « Importer depuis l’API », sans fichier, avec la requête affichée', async () => {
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
    expect(JSON.parse(String(form.get('rest')))).toMatchObject({ secret: 'jeton-pays', request: { query: [['limit', '50']] } })
  })

  it('créer un secret sur place puis le sélectionner ; sa valeur n’apparaît nulle part', async () => {
    const calls = setup({ detail: { secret: '', secret_category: null } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    expect(curlBlock()).not.toHaveTextContent('Authorization')
    await user.click(await screen.findByRole('button', { name: 'Nouveau secret' }))
    const fieldset = screen.getByRole('group', { name: 'Nouveau secret' })
    await user.type(within(fieldset).getByLabelText('Libellé'), 'Jeton régions')
    await user.selectOptions(within(fieldset).getByLabelText('Type de secret'), 'api_token')
    await user.type(within(fieldset).getByLabelText('Jeton'), 'tres-secret-123')
    await user.click(within(fieldset).getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Secret' })).toHaveValue('jeton-regions'))
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/secrets')!
    expect(JSON.parse(String(post.body))).toMatchObject({ slug: 'jeton-regions', category: 'api_token', value: 'tres-secret-123' })
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(document.body.textContent).not.toContain('tres-secret-123')
    // Basic : identifiant et mot de passe.
    await user.click(screen.getByRole('button', { name: 'Nouveau secret' }))
    await user.selectOptions(within(screen.getByRole('group', { name: 'Nouveau secret' })).getByLabelText('Type de secret'), 'api_basic')
    expect(within(screen.getByRole('group', { name: 'Nouveau secret' })).getByLabelText('Identifiant')).toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: 'Nouveau secret' })).getByLabelText('Mot de passe')).toBeInTheDocument()
  })
})

// Propriétaire et partage des secrets (ticket 8b109524) : l'import est fait au nom de la
// personne. Elle y choisit ses secrets et les secrets partagés ; « + » lui crée un secret à
// elle, sans capacité.
describe('Imports par API — les secrets de la personne (ticket 8b109524)', () => {
  // Le délégué des secrets (`secrets:write`) n'est pas l'administrateur de l'instance : il ne
  // pourrait pas choisir un secret sans propriétaire, « + » lui crée donc le sien (faille H11).
  it.each([[[] as string[]], [['secrets:read', 'secrets:write']]])(
    'sans être administrateur (capacités %j) : ses secrets et les secrets partagés au choix ; « + » crée un secret à elle',
    async (capabilities) => {
    const calls = setup({
      capabilities,
      admin: false,
      detail: { secret: '', secret_category: null },
      choices: [
        { slug: 'jeton-ana', label: 'Mon jeton', category: 'api_token', updated_at: '', mine: true, shared: false },
        { slug: 'commun', label: 'Jeton commun', category: 'api_token', updated_at: '', mine: false, shared: true },
      ],
    })
    const user = userEvent.setup()
    expect(await screen.findByRole('option', { name: 'Mon jeton (jeton-ana) — à moi' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Jeton commun (commun) — partagé' })).toBeInTheDocument()
    // Les secrets de l'administrateur gardent leur nom seul.
    expect(screen.getByRole('option', { name: 'Jeton pays (jeton-pays)' })).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/api/secrets')).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Nouveau secret' }))
    const fieldset = screen.getByRole('group', { name: 'Nouveau secret' })
    await user.type(within(fieldset).getByLabelText('Libellé'), 'Jeton régions')
    await user.type(within(fieldset).getByLabelText('Jeton'), 'tres-secret-123')
    await user.click(within(fieldset).getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Secret' })).toHaveValue('jeton-regions'))
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/me/secrets')!
    expect(JSON.parse(String(post.body))).toMatchObject({ slug: 'jeton-regions', category: 'api_token', value: 'tres-secret-123' })
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/secrets')).toBe(false)
    expect(await screen.findByRole('option', { name: 'Jeton régions (jeton-regions) — à moi' })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('tres-secret-123')
    },
  )
})

// Pagination des réponses (ticket 1d19915c) : le réglage se fait sous la requête, le curl
// est celui de la première page avec une ligne qui dit le mode, « Tester » n'appelle que la
// première page et dit si une page suivante a été trouvée. Le serveur lit toutes les pages.
describe('Imports par API — pagination (ticket 1d19915c)', () => {
  const modeSelect = () => screen.getByRole('combobox', { name: 'Mode de pagination' })
  const box = (name: string) => screen.getByRole('textbox', { name })
  const NEXT = 'https://api.exemple.fr/v1/pays?limit=2&page=2'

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
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=2&page=1'")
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
      secret: 'jeton-pays',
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
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=20'")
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
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=20'")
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

// Clé d'API et client OAuth2 (ticket 9f2bbf44) : créés sur place comme les autres secrets ;
// leurs réglages NON secrets (nom et emplacement de la clé ; adresse du jeton, portée,
// audience, envoi de l'identifiant) se font sous le secret, partent à « Tester » et à
// l'import, et s'enregistrent dans la déclaration. Aucune valeur secrète n'y figure.
describe('Imports par API — clé d’API et client OAuth2 (ticket 9f2bbf44)', () => {
  const testerBody = (calls: Call[]) =>
    JSON.parse(String(calls.filter((c) => c.path === `${BASE}/pays-api/rest/tester`).pop()!.body))
  const savedBody = (calls: Call[]) =>
    JSON.parse(String(calls.filter((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`).pop()!.body))
  const newSecret = () => screen.getByRole('group', { name: 'Nouveau secret' })
  // Ce qui part vers le serveur, hors de la création du secret elle-même.
  const sentElsewhere = (calls: Call[]) =>
    calls
      .filter((c) => !(c.method === 'POST' && c.path === '/api/secrets'))
      .map((c) => (c.body instanceof FormData ? JSON.stringify([...c.body.entries()]) : String(c.body ?? '')))
      .join(' ')

  it('clé d’API créée sur place : nom exigé, en-tête puis paramètre, envoyés à « Tester » et enregistrés ; la valeur nulle part', async () => {
    const calls = setup({ detail: { secret: '', secret_category: null } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(await screen.findByRole('button', { name: 'Nouveau secret' }))
    await user.type(within(newSecret()).getByLabelText('Libellé'), 'Clé régions')
    await user.selectOptions(within(newSecret()).getByLabelText('Type de secret'), 'api_key')
    expect(within(newSecret()).getByRole('option', { name: 'Clé d’API (en-tête ou paramètre)' })).toBeInTheDocument()
    expect(within(newSecret()).queryByLabelText('Identifiant')).toBeNull()
    await user.type(within(newSecret()).getByLabelText('Clé d’API'), 'cle-tres-secrete')
    await user.click(within(newSecret()).getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Secret' })).toHaveValue('cle-regions'))
    const post = JSON.parse(String(calls.find((c) => c.method === 'POST' && c.path === '/api/secrets')!.body))
    expect(post).toMatchObject({ slug: 'cle-regions', category: 'api_key', value: 'cle-tres-secrete' })
    expect(post.username).toBeUndefined()

    // Le nom de la clé est exigé : « Tester » attend.
    const settings = screen.getByRole('group', { name: 'Clé d’API : où l’envoyer' })
    expect(within(settings).getByText('Nom de l’en-tête : obligatoire pour ce secret.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.type(within(settings).getByLabelText('Nom de l’en-tête'), 'X-API-Key')
    expect(curlBlock()).toHaveTextContent("-H 'X-API-Key: ***'")
    expect(curlBlock()).not.toHaveTextContent('Authorization')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/rest/tester`)).toBe(true))
    expect(testerBody(calls)).toMatchObject({ secret: 'cle-regions', auth: { name: 'X-API-Key', location: 'header' } })

    // En paramètre de l'adresse : ?api_key=*** dans le curl.
    await user.selectOptions(within(settings).getByLabelText('Emplacement'), 'query')
    await user.clear(within(settings).getByLabelText('Nom du paramètre'))
    await user.type(within(settings).getByLabelText('Nom du paramètre'), 'api_key')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=20&api_key=***'")
    expect(curlBlock()).not.toHaveTextContent('X-API-Key')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(savedBody(calls)).toMatchObject({ secret: 'cle-regions', auth: { name: 'api_key', location: 'query' } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    expect(document.body.textContent).not.toContain('cle-tres-secrete')
    expect(sentElsewhere(calls)).not.toContain('cle-tres-secrete')
  })

  it('client OAuth2 créé sur place : identifiant et secret du client ; adresse du jeton exigée, réglages envoyés et enregistrés', async () => {
    const calls = setup({ detail: { secret: '', secret_category: null } })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    await user.click(await screen.findByRole('button', { name: 'Nouveau secret' }))
    await user.type(within(newSecret()).getByLabelText('Libellé'), 'Client régions')
    await user.selectOptions(within(newSecret()).getByLabelText('Type de secret'), 'api_oauth2_client')
    await user.type(within(newSecret()).getByLabelText('Identifiant du client'), 'client-regions-id')
    await user.type(within(newSecret()).getByLabelText('Secret du client'), 'secret-du-client')
    await user.click(within(newSecret()).getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Secret' })).toHaveValue('client-regions'))
    expect(JSON.parse(String(calls.find((c) => c.method === 'POST' && c.path === '/api/secrets')!.body))).toMatchObject({
      slug: 'client-regions',
      category: 'api_oauth2_client',
      username: 'client-regions-id',
      value: 'secret-du-client',
    })

    const settings = screen.getByRole('group', { name: 'Client OAuth2 : obtention du jeton' })
    expect(within(settings).getByText('Adresse du jeton : obligatoire pour ce secret.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    await user.type(within(settings).getByLabelText('Adresse du jeton'), 'https://auth.exemple.fr/oauth/token')
    await user.type(within(settings).getByLabelText('Portée (scope)'), 'pays:lire')
    await user.type(within(settings).getByLabelText('Audience'), 'https://api.exemple.fr')
    await user.selectOptions(within(settings).getByLabelText('Envoi de l’identifiant du client'), 'body')
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(curlBlock()).toHaveTextContent(
      '# Le jeton Bearer est obtenu par le serveur auprès de https://auth.exemple.fr/oauth/token (client credentials).',
    )
    const expected = {
      token_url: 'https://auth.exemple.fr/oauth/token',
      scope: 'pays:lire',
      audience: 'https://api.exemple.fr',
      client_auth: 'body',
    }
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/rest/tester`)).toBe(true))
    expect(testerBody(calls)).toMatchObject({ secret: 'client-regions', auth: expected })
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(savedBody(calls).auth).toEqual(expected)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    for (const secret of ['client-regions-id', 'secret-du-client']) {
      expect(document.body.textContent).not.toContain(secret)
      expect(sentElsewhere(calls)).not.toContain(secret)
    }
  })

  it('réglages enregistrés relus tels quels ; changés, l’import envoie ceux affichés ; un jeton Bearer n’en garde aucun', async () => {
    const calls = setup({
      detail: { secret: 'cle-pays', secret_category: 'api_key', auth: { name: 'api_key', location: 'query' } },
    })
    const user = userEvent.setup()
    await screen.findByLabelText('Équivalent curl')
    const settings = await screen.findByRole('group', { name: 'Clé d’API : où l’envoyer' })
    expect(within(settings).getByLabelText('Nom du paramètre')).toHaveValue('api_key')
    expect(within(settings).getByLabelText('Emplacement')).toHaveValue('query')
    expect(curlBlock()).toHaveTextContent("curl 'https://api.exemple.fr/v1/pays?limit=20&api_key=***'")
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.clear(within(settings).getByLabelText('Nom du paramètre'))
    await user.type(within(settings).getByLabelText('Nom du paramètre'), 'cle')
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    await user.click(screen.getByRole('button', { name: 'Importer depuis l’API' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/pays-api/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${BASE}/pays-api/import`)!.body as FormData
    expect(JSON.parse(String(form.get('rest')))).toMatchObject({ secret: 'cle-pays', auth: { name: 'cle', location: 'query' } })

    // Un jeton Bearer : plus de réglages, ni affichés, ni envoyés.
    await user.click(screen.getByRole('tab', { name: '1. API REST' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Secret' }), 'jeton-pays')
    expect(screen.queryByRole('group', { name: 'Clé d’API : où l’envoyer' })).toBeNull()
    expect(curlBlock()).toHaveTextContent("-H 'Authorization: Bearer ***'")
    expect(curlBlock()).not.toHaveTextContent('api_key')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/pays-api/rest`)).toBe(true))
    expect(savedBody(calls)).toMatchObject({ secret: 'jeton-pays' })
    expect(savedBody(calls).auth).toBeUndefined()
  })

  it('réglage mal formé : erreur sous le champ, ni « Tester », ni essai, ni import, ni enregistrement', async () => {
    const calls = setup({
      detail: { secret: 'cle-pays', secret_category: 'api_key', auth: { name: 'X-API-Key', location: 'header' } },
    })
    const user = userEvent.setup()
    const settings = await screen.findByRole('group', { name: 'Clé d’API : où l’envoyer' })
    await user.type(within(settings).getByLabelText('Nom de l’en-tête'), ' bis')
    expect(within(settings).getByText('Nom de l’en-tête : valeur refusée.')).toBeInTheDocument()
    expect(within(settings).getByLabelText('Nom de l’en-tête')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('button', { name: 'Tester' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: /Template JSLT/ }))
    expect(screen.getByRole('button', { name: 'Importer depuis l’API' })).toBeDisabled()
    expect(screen.getByText('Les réglages du secret sont à corriger (onglet de l’appel) : ni essai ni import.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(calls.some((c) => c.path.endsWith('/rest/tester') || c.path.endsWith('/essai') || c.path.endsWith('/import'))).toBe(false)
  })

  it('jeton OAuth2 refusé : le refus traduit, rien n’est importé', async () => {
    setup({
      detail: {
        secret: 'client-pays',
        secret_category: 'api_oauth2_client',
        auth: { token_url: 'https://auth.exemple.fr/oauth/token', client_auth: 'basic' },
      },
      tester: {
        status: 502,
        body: {
          error: 'import_api_oauth2_token_http_error',
          error_args: { secret: 'client-pays', host: 'auth.exemple.fr', http_status: 401, error: 'invalid_client' },
        },
      },
    })
    const user = userEvent.setup()
    await screen.findByRole('group', { name: 'Client OAuth2 : obtention du jeton' })
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(
      await screen.findByText(
        'Le point d’accès du jeton OAuth2 (auth.exemple.fr) a refusé le client (statut 401, erreur « invalid_client ») : aucun appel à l’API n’est parti, rien n’est importé.',
      ),
    ).toBeInTheDocument()
  })
})
