import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { act } from 'react'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { RawExplorer } from './RawExplorer'
import { setCurrentWorkspace } from '../apiClient'

// BlockNote ne tourne pas dans jsdom : la doublure montre le Markdown reçu.
vi.mock('../components/MarkdownEditor', () => ({
  default: ({ initial, label }: { initial: string; label: string }) => (
    <pre aria-label={`document ${label}`}>{initial}</pre>
  ),
}))

// Swagger UI (onglet « Swagger » d'un contrat OpenAPI) : la doublure montre le texte reçu ;
// la vraie vue est éprouvée dans contrats/SwaggerView.test.tsx.
vi.mock('../contrats/SwaggerView', () => ({
  default: ({ spec }: { spec: string }) => <pre aria-label="Vue Swagger">{spec}</pre>,
}))

// Diagramme de classes (ticket 3e4c5040) : le composant `<urban-class>` est remplacé par un
// élément qui note ce qu'on lui donne.
vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))
class FakeClass extends HTMLElement {
  readonly = false
  schemaResolver: unknown = null
  delegates = {}
  sources: unknown[] = []
  setSource(source: unknown) {
    this.sources.push(source)
  }
}
beforeAll(() => {
  if (!customElements.get('urban-class')) customElements.define('urban-class', FakeClass)
})
const CLASS_DIAGRAM = {
  mermaid: 'classDiagram\n  class Order\n  class Customer\n  Order --> "1" Customer : customer\n',
  extend: {
    version: 1,
    items: {
      Order: { contenu: 'reference', reference: { cle: 'app/order.schema.yaml', type: 'raw', nom: 'Order' } },
      Customer: { contenu: 'reference', reference: { cle: 'app/customer.schema.yaml', type: 'raw', nom: 'Customer' } },
    },
  },
  center: 'Order',
  depth: 1,
  truncated: false,
  classes: [
    { id: 'Order', slug: 'app', file: 'order.schema.yaml', title: 'Order', external: false, folder: 'src/Domain' },
    { id: 'Customer', slug: 'app', file: 'customer.schema.yaml', title: 'Customer', external: false, folder: 'src/Domain/Sub' },
  ],
}

const SOURCES = {
  sources: [
    {
      slug: 'app',
      label: 'Application',
      type: 'git',
      collected: true,
      objects: 2,
      documents: 0,
      last_collect: null,
    },
    {
      slug: 'neuve',
      label: 'Neuve',
      type: 'git',
      collected: false,
      objects: 0,
      documents: 0,
      last_collect: null,
    },
  ],
}

const TREE = {
  ...SOURCES.sources[0],
  mode: 'origin',
  folders: [
    { path: '', items: 1, files: 2 },
    { path: 'src', items: 1, files: 2 },
    { path: 'src/Domain', items: 2, files: 2 },
  ],
}

const OBJ = {
  kind: 'class',
  fields: 3,
  origin: 'src/Domain/Order.cs',
  parser: 'csharp',
  excluded_by: '',
  tags: [] as unknown[],
}

const SERVICE_TAG = { tag: 'technique/service', rule: 'ctrl', rule_name: 'Contrôleurs', reason: 'inherits', value: 'ControllerBase', via: '', via_title: '' }

function folderBody(path: string) {
  // Dossier mixte (tickets 1bd5ae5b, 915c76d2) : un schéma, un contrat, un document.
  if (path === 'mixte')
    return {
      path,
      folders: [],
      objects: [
        { ...OBJ, file: 'order.schema.yaml', title: 'Order', badges: [], visibility: 'public', visibility_source: '' },
        { ...OBJ, file: 'pet.schema.yaml', title: 'Pet', parser: 'openapi', badges: [], visibility: '', visibility_source: '' },
      ],
      documents: [{ path: 'mixte/guide.md', title: 'Guide', sections: 2 }],
      // Ticket e79d008f : la copie intégrale du contrat, nom en dur.
      contracts: [
        { path: 'mixte/contrat.full.openapi.yaml', source: 'mixte/pets.yaml', title: 'API Animaux', version: '1.0', operations: 2 },
      ],
    }
  // Contrats Avro (ticket a4aa2865) : un schéma par type nommé, la copie intégrale.
  if (path === 'avro')
    return {
      path,
      folders: [],
      objects: [
        { ...OBJ, file: 'order.schema.yaml', title: 'Order', badges: [], visibility: 'public', visibility_source: '' },
        { ...OBJ, file: 'avro-commande.schema.yaml', title: 'Commande', kind: 'record', parser: 'avro', badges: [], visibility: '', visibility_source: '' },
      ],
      documents: [],
      contracts: [
        { path: 'avro/contrat.full.avro.avsc', source: 'avro/commande.avsc', title: 'com.acme.Commande', version: '', operations: 0, format: 'avro' },
      ],
    }
  if (path === '') return { path, folders: [{ path: 'src', items: 1, files: 2 }], objects: [], documents: [] }
  if (path === 'src')
    return { path, folders: [{ path: 'src/Domain', items: 2, files: 2 }], objects: [], documents: [] }
  return {
    path,
    folders: [],
    objects: [
      {
        ...OBJ,
        file: 'order.schema.yaml',
        title: 'Order',
        badges: ['retained'],
        visibility: 'public',
        visibility_source: '',
        tags: [SERVICE_TAG, { ...SERVICE_TAG, tag: 'technique/dto' }, { ...SERVICE_TAG, tag: 'donnees/contact' }],
        referenced_by: 3,
        namespace: 'App.Domain.Orders',
      },
      {
        ...OBJ,
        file: 'status.schema.yaml',
        title: 'Status',
        kind: 'enum',
        badges: STATUS_EXCLUDED.value ? ['excluded'] : STATUS_NEW.value ? ['new'] : [],
        visibility: 'internal',
        visibility_source: 'package-private',
      },
    ],
    documents: [],
  }
}

// Doublure de la recherche combinée : filtre comme le serveur (portée = sources
// demandées, dossier et sous-dossiers ; critères en ET ; facettes de la portée).
type SearchObj = {
  file: string
  title: string
  kind: string
  badges: string[]
  visibility: string
  tags: { tag: string }[]
  source: string
  folder: string
}
function searchBody(u: URL) {
  const sources = u.searchParams.getAll('source')
  const path = u.searchParams.get('path') ?? ''
  const all = [
    ...(folderBody('src/Domain').objects as unknown as SearchObj[]).map((o) => ({
      ...o,
      source: 'app',
      folder: 'src/Domain',
    })),
    { ...OBJ, file: 'client.schema.yaml', title: 'Client', badges: [], visibility: 'public', visibility_source: '', tags: [SERVICE_TAG], source: 'crm', folder: 'Ventes' },
  ] as SearchObj[]
  const scope = all.filter(
    (o) => sources.includes(o.source) && (!path || o.folder === path || o.folder.startsWith(`${path}/`)),
  )
  const q = (u.searchParams.get('q') ?? '').toLowerCase()
  const tag = u.searchParams.get('tag') ?? ''
  const vis = u.searchParams.getAll('visibility')
  const kind = u.searchParams.get('kind') ?? ''
  const badge = u.searchParams.get('badge') ?? ''
  const hide = u.searchParams.get('hide_excluded') === 'true'
  const changed = u.searchParams.get('changed') === 'true'
  const isChanged = (o: SearchObj) => o.badges.includes('new') || o.badges.includes('modified')
  const active = !!(q || tag || vis.length || kind || badge || hide || changed)
  const results = active
    ? scope.filter(
        (o) =>
          (!q || o.title.toLowerCase().includes(q) || o.file.includes(q)) &&
          (!tag || o.tags.some((x) => x.tag === tag)) &&
          (!vis.length || vis.includes(o.visibility)) &&
          (!kind || o.kind === kind) &&
          (!badge || o.badges.includes(badge)) &&
          (!changed || isChanged(o)) &&
          !(hide && o.badges.includes('excluded')),
      )
    : []
  const uniq = (xs: string[]) => [...new Set(xs.filter(Boolean))].sort()
  // Compteurs de l'arbre : toute la source (sans `path`), cumulés vers les parents.
  const tree_counts: Record<string, Record<string, number>> = {}
  if (active) for (const slug of sources) tree_counts[slug] = {}
  if (active)
    for (const o of all.filter((x) => sources.includes(x.source))) {
      const matches =
        (!q || o.title.toLowerCase().includes(q) || o.file.includes(q)) &&
        (!tag || o.tags.some((x) => x.tag === tag)) &&
        (!vis.length || vis.includes(o.visibility)) &&
        (!kind || o.kind === kind) &&
        (!badge || o.badges.includes(badge)) &&
        (!changed || isChanged(o))
      if (!matches) continue
      const counts = (tree_counts[o.source] ??= {})
      const parts = o.folder.split('/')
      for (let i = 0; i <= parts.length; i++) {
        const key = parts.slice(0, i).join('/')
        counts[key] = (counts[key] ?? 0) + 1
      }
    }
  // Contrats complets : trouvés par chaque mot du texte dans leur nom d'origine ou leur titre.
  const words = q.split(/\s+/).filter(Boolean)
  const haystack = `${ACME_CONTRACT.source} ${ACME_CONTRACT.title}`.toLowerCase()
  const contracts = words.length && words.every((w) => haystack.includes(w)) ? [ACME_CONTRACT] : []
  return {
    results,
    contracts,
    tree_counts,
    truncated: false,
    facets: {
      tags: uniq(scope.flatMap((o) => o.tags.map((x) => x.tag))),
      visibilities: uniq(scope.map((o) => o.visibility)),
      kinds: uniq(scope.map((o) => o.kind)),
      badges: uniq(scope.flatMap((o) => o.badges)),
    },
  }
}

const ACME_CONTRACT = {
  path: 'api/openapi_acme_bookshop_reviews_v0.3.contrat.full.openapi.yaml',
  source: 'docs/specs/openapi_acme_bookshop_reviews_v0.3.yaml',
  title: 'Acme bookshop reader feedback API',
  version: '0.3',
  operations: 4,
  format: 'openapi',
  in_source: 'crm',
}

const DECLARED = {
  sources: [
    {
      slug: 'app',
      ok: true,
      label: 'Application',
      type: 'git',
      connection: { slug: 'forge', label: 'Forge' },
      parameters: { repository: 'org/app', branch: 'main', parsers: ['csharp'], exclusions: ['tests'] },
    },
  ],
}

const GRAPH = {
  center: 'app/order.schema.yaml',
  depth: 1,
  truncated: false,
  nodes: [
    { id: 'app/order.schema.yaml', slug: 'app', file: 'order.schema.yaml', title: 'Order', kind: 'class', visibility: 'public', folder: 'src/Domain', description: 'Une commande.', fields: ['id', 'customer'], external: false, level: 0 },
    { id: 'app/customer.schema.yaml', slug: 'app', file: 'customer.schema.yaml', title: 'Customer', kind: 'class', visibility: 'public', folder: 'src/Domain/Sub', description: 'Le client.', fields: [], external: false, level: 1 },
    { id: 'app/invoice.schema.yaml', slug: 'app', file: 'invoice.schema.yaml', title: 'Invoice', kind: 'class', visibility: '', folder: 'src', description: '', fields: [], external: false, level: -1 },
    { id: '/ext:Money', slug: '', file: '', title: 'Money', kind: '', visibility: '', folder: '', description: '', fields: [], external: true, level: 1 },
  ],
  edges: [
    { from: 'app/order.schema.yaml', to: 'app/customer.schema.yaml', field: 'customer', kind: 'field', cardinality: '1', direction: 'outgoing' },
    { from: 'app/order.schema.yaml', to: '/ext:Money', field: 'money', kind: 'field', cardinality: '0..1', direction: 'outgoing' },
    { from: 'app/invoice.schema.yaml', to: 'app/order.schema.yaml', field: 'order', kind: 'field', cardinality: '0..1', direction: 'incoming' },
  ],
}

const DETAIL = {
  file: 'order.schema.yaml',
  title: 'Order',
  qualified_name: 'app.order',
  namespace: 'App.Domain',
  kind: 'class',
  badges: ['retained'],
  excluded_by: '',
  tags: [
    SERVICE_TAG,
    {
      ...SERVICE_TAG,
      tag: 'technique/entite',
      reason: '',
      value: '',
      via: 'app/customer.schema.yaml',
      via_title: 'Customer',
      via_target: { slug: 'app', file: 'customer.schema.yaml', title: 'Customer', folder: 'src/Domain/Sub' },
    },
  ],
  removed_tags: [{ ...SERVICE_TAG, tag: 'donnees/personnelles', reason: 'field', value: 'Email' }],
  removed_classes: [{ object: 'app/order.schema.yaml', field: 'customer', scheme: 'gdpr', rule: 'ids', title: 'Order' }],
  tag_dependents: { 'technique/service': 2, 'technique/entite': 0 },
  description: 'Une commande du client.',
  enum: [],
  fields: [
    {
      name: 'id', type: { label: 'integer' }, required: true, description: '', annotations: ['[Key]'], exposed: true,
      classification: [{ scheme: 'gdpr', values: ['DP'], rule: 'ids', rule_name: 'Identifiants' }],
    },
    {
      name: 'customer',
      type: { label: 'Customer', target: { slug: 'app', file: 'customer.schema.yaml', title: 'Customer', folder: 'src/Domain/Sub' } },
      required: false,
      description: '',
      annotations: [],
      exposed: false,
    },
    { name: 'money', type: { label: 'Money', external: true }, required: false, description: '', annotations: [], exposed: false },
  ],
  exposure: { retained: true, exposed: 1, hidden: 2, missing: ['ancien'] },
  references: [
    {
      field: 'customer',
      kind: 'field',
      label: 'customer.schema.yaml',
      target: { slug: 'app', file: 'customer.schema.yaml', title: 'Customer', folder: 'src/Domain/Sub' },
    },
  ],
  annotations: [],
  origin: { file: 'src/Domain/Order.cs', line: null, checksum: 'abc', parser: 'csharp', branch: 'main', raw_path: 'sources/app/raw/order.schema.yaml' },
  documents: [{ path: 'docs/guide.md', title: 'Guide' }],
  incoming: [
    { field: 'order', kind: 'field', cardinality: '0..1', target: { slug: 'app', file: 'invoice.schema.yaml', title: 'Invoice', folder: 'src' } },
    { field: '', kind: 'inherits', cardinality: '', target: { slug: 'app', file: 'specialorder.schema.yaml', title: 'SpecialOrder', folder: 'src/Domain' } },
    { field: 'order_id', kind: 'foreign_key', cardinality: '1', target: { slug: 'db', file: 'dbo.invoice_line.schema.yaml', title: 'invoice_line', folder: 'erp/dbo' } },
  ],
  json: '{"title": "Order"}',
  forge_url: 'https://github.com/org/app/blob/main/src/Domain/Order.cs',
}

const CONTRACT = {
  path: 'mixte/contrat.full.openapi.yaml',
  source: 'mixte/pets.yaml',
  title: 'API Animaux',
  version: '1.0',
  operations: 2,
  yaml: 'openapi: 3.0.3\ninfo:\n  title: API Animaux\n',
  readable: {
    openapi: '3.0.3',
    title: 'API Animaux',
    version: '1.0',
    description: 'Les animaux de la boutique.',
    servers: ['https://api.exemple.fr'],
    operations: [
      {
        method: 'GET',
        path: '/pets/{id}',
        summary: 'Un animal',
        description: '',
        operation_id: 'getPet',
        tags: [],
        deprecated: false,
        parameters: [{ name: 'id', in: 'path', required: true, description: '', schema: { kind: 'type', type: 'string' } }],
        body: null,
        responses: [
          { code: '200', description: 'l’animal', media: 'application/json', schema: { kind: 'ref', name: 'Pet', file: 'pet.schema.yaml' } },
          { code: '404', description: '' },
        ],
      },
      {
        method: 'DELETE',
        path: '/pets/{id}',
        summary: '',
        description: '',
        operation_id: 'deletePet',
        tags: [],
        deprecated: false,
        parameters: [],
        body: null,
        responses: [],
      },
    ],
    // Owner n'est dans aucun graphe : seul objet restant dans la liste du bas (ticket 2ae63415).
    objects: [
      { name: 'Owner', file: '' },
      { name: 'Pet', file: 'pet.schema.yaml' },
    ],
    schemas: {
      Owner: {
        name: 'Owner',
        file: '',
        description: 'Le maître.',
        shape: { kind: 'object', fields: [] },
        extends: [],
        properties: [],
      },
      Pet: {
        name: 'Pet',
        file: 'pet.schema.yaml',
        description: 'Un animal de la boutique.',
        shape: { kind: 'object', fields: ['name'] },
        extends: [],
        properties: [
          { name: 'name', required: true, description: 'Le petit nom.', schema: { kind: 'type', type: 'string' } },
        ],
      },
    },
  },
}

const SESSION_CAPS = { value: [] as string[] }
// Les droits de la personne dans l'espace regardé (`/api/spaces/{id}/me`, ticket 86c29891).
const SPACE_CAPS = { value: [] as string[] }
const DESCENDANTS = { value: [] as { slug: string; file: string; title: string; retained: boolean }[] }
const STATUS_EXCLUDED = { value: false }
const STATUS_NEW = { value: false }
const REVIEW = {
  head_sha: 'bbbbbbb',
  objects: [
    {
      path: 'order.schema.yaml',
      title: 'Order',
      status: 'retained-touched',
      fields: [
        { name: 'id', change: 'changed', type: 'string', lost_enrichment: [] },
        { name: 'ancien', change: 'disappeared', type: 'string', lost_enrichment: ['x-businessName'] },
      ],
    },
  ],
}
const DETAIL_OVERRIDE = { value: {} as Record<string, unknown> }
// Changements à la dernière collecte, raw en base (ticket e9016242).
const UNCHANGED = {
  file: 'order.schema.yaml',
  state: 'unchanged',
  collected_at: '2026-12-01T10:30:00+00:00',
  changes: [] as { code: string; field?: string }[],
}
const COLLECT = { value: UNCHANGED }

// Le schéma autonome que rend la route de « Copier le schéma » (ticket ef6b04ca).
const STANDALONE_TEXT = 'title: Order\n$defs:\n  Customer:\n    title: Customer\n'

function mockApi(sources = SOURCES, declared: unknown = DECLARED) {
  const calls: string[] = []
  const bodies: { url: string; method: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push(url)
      bodies.push({ url, method: init?.method ?? 'GET', body: init?.body as string | undefined })
      const u = new URL(url, 'http://test')
      let body: unknown = {}
      if (init?.method === 'PUT') body = { slug: 'app', ok: true }
      else if (u.pathname === '/api/session') body = { authenticated: true, capabilities: SESSION_CAPS.value }
      else if (/^\/api\/spaces\/[^/]+\/me$/.test(u.pathname)) body = { capabilities: SPACE_CAPS.value }
      else if (u.pathname.includes('/governance/tag-removals')) body = { ok: true }
      else if (u.pathname.endsWith('/curation/enrichment'))
        body = {
          title: 'Order',
          object: { name: '', business_name: 'Commande', description: '', concept: '', tags: [], readonly: {} },
          fields: [{ name: 'id', business_name: '', description: '', concept: '', tags: [], readonly: {} }],
        }
      else if (u.pathname.endsWith('/curation/review')) body = REVIEW
      else if (u.pathname.endsWith('/curation/refresh')) body = { ok: true, commit: 'abc', refreshed: ['order.schema.yaml'] }
      else if (u.pathname.includes('/curation/')) body = { ok: true, commit: 'abc' }
      else if (u.pathname.endsWith('/sources')) body = declared
      else if (u.pathname.endsWith('/raw-explorer')) body = sources
      else if (u.pathname.endsWith('/tree'))
        body =
          u.searchParams.get('family') === 'markdown'
            ? // Compteurs du seul type demandé : aucun document sous src.
              { ...TREE, mode: u.searchParams.get('mode'), folders: [{ path: '', items: 1, files: 1 }, { path: 'src', items: 1, files: 0 }, { path: 'src/Domain', items: 2, files: 0 }, { path: 'docs', items: 1, files: 1 }] }
            : { ...TREE, mode: u.searchParams.get('mode') }
      else if (u.pathname.endsWith('/folder')) body = folderBody(u.searchParams.get('path') ?? '')
      else if (u.pathname.endsWith('/graph')) body = GRAPH
      else if (u.pathname.endsWith('/class-diagram')) body = CLASS_DIAGRAM
      else if (u.pathname.endsWith('/incoming')) body = { incoming: DETAIL.incoming }
      else if (u.pathname.endsWith('/descendants')) body = { descendants: DESCENDANTS.value }
      else if (u.pathname.endsWith('/curation/retain-many')) body = { ok: true, commit: 'abc', retained: [] }
      else if (u.pathname.endsWith('/contract')) body = CONTRACT
      else if (u.pathname.endsWith('/document/content'))
        body = { path: 'docs/guide.md', title: 'Guide', markdown: '# Guide\n\n<!-- note interne -->\n\n## Commandes\n\nUne Order se crée.' }
      else if (u.pathname.endsWith('/object/changes')) body = COLLECT.value
      else if (u.pathname.endsWith('/object/standalone'))
        body = { file: u.searchParams.get('file'), text: STANDALONE_TEXT }
      else if (u.pathname.endsWith('/object')) body = { ...DETAIL, ...DETAIL_OVERRIDE.value }
      else if (u.pathname.endsWith('/document'))
        body = { path: 'docs/guide.md', title: 'Guide', sections: 2, mentions: ['Order'], objects: [] }
      else if (u.pathname.endsWith('/raw-explorer/search')) body = searchBody(u)
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return Object.assign(calls, { bodies })
}

function Location() {
  const loc = useLocation()
  return <output data-testid="loc">{loc.search}</output>
}

/** Le bouton « précédent » du navigateur. */
function Back() {
  const navigate = useNavigate()
  return (
    <button type="button" onClick={() => navigate(-1)}>
      précédent du navigateur
    </button>
  )
}

function renderExplorer(entry = '/sources?tab=raw') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entry]}>
        <RawExplorer spaceId="s1" branchId="b1" spaceName="Espace" />
        <Location />
        <Back />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  localStorage.clear()
  SESSION_CAPS.value = []
  SPACE_CAPS.value = []
  DESCENDANTS.value = []
  STATUS_EXCLUDED.value = false
  STATUS_NEW.value = false
  DETAIL_OVERRIDE.value = {}
  COLLECT.value = UNCHANGED
  setCurrentWorkspace('s1', 'b1')
})
afterEach(() => vi.unstubAllGlobals())

describe('RawExplorer', () => {
  it('ouvre la première source et descend dans les dossiers ; l’adresse suit', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer()
    await waitFor(() => expect(screen.getByTestId('loc').textContent).toContain('source=app'))
    await user.click(await screen.findByRole('button', { name: /^DIR\s*src/ }))
    await user.click(await screen.findByRole('button', { name: /^DIR\s*Domain/ }))
    expect(await screen.findByText('Order')).toBeInTheDocument()
    expect(screen.getByText('retenu', { selector: '.raw-badge' })).toBeInTheDocument()
    expect(screen.getByText('Objets')).toBeInTheDocument()
    expect(screen.getByTestId('loc').textContent).toContain('path=src%2FDomain')
  })

  it('un clic sélectionne l’objet (dans l’adresse)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await user.click(await screen.findByRole('button', { name: /^CLS\s*Order/ }))
    expect(screen.getByTestId('loc').textContent).toContain('sel=order.schema.yaml')
    expect(screen.getByRole('button', { name: /^CLS\s*Order/ })).toHaveAttribute('aria-pressed', 'true')
  })

  it('le mode choisi est conservé (adresse et rechargement)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app')
    await user.selectOptions(await screen.findByLabelText('Afficher par'), 'kind')
    await waitFor(() => expect(calls.some((c) => c.includes('mode=kind'))).toBe(true))
    expect(screen.getByTestId('loc').textContent).toContain('mode=kind')
    expect(localStorage.getItem('ossie.rawExplorer.mode')).toBe('kind')
  })

  it('la recherche remplace le contenu par les objets trouvés ; un clic ouvre leur dossier', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app')
    await user.type(await screen.findByLabelText('Rechercher un objet'), 'ord')
    expect(await screen.findByText(/1 objet\(s\) trouvé\(s\)/)).toBeInTheDocument()
    expect(screen.getByTestId('loc').textContent).toContain('q=ord')
    // Les dossiers de la racine ne s'affichent plus : seulement les résultats.
    expect(screen.queryByRole('button', { name: /^DIR\s*src/ })).not.toBeInTheDocument()
    await user.click(screen.getByText('Order'))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('path=src%2FDomain')
    expect(loc).toContain('sel=order.schema.yaml')
    // Les résultats restent affichés tant que la recherche n'est pas effacée.
    expect(screen.getByText(/1 objet\(s\) trouvé\(s\)/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Effacer les critères' }))
    expect(await screen.findByText('Status')).toBeInTheDocument()
  })

  // Ticket G5 (epic 0dcc66bc) : la recherche s'écrit dans l'adresse 300 ms après la dernière
  // frappe ; un clic fait pendant cette pause n'est plus défait.
  describe('clic pendant la pause de la recherche', () => {
    const loc = () => new URLSearchParams(screen.getByTestId('loc').textContent ?? '')
    const pause = () => new Promise((resolve) => setTimeout(resolve, 400))

    it('un dossier cliqué reste ouvert, avec la recherche ; « précédent » ramène à avant le clic', async () => {
      mockApi()
      renderExplorer('/sources?tab=raw&source=app&path=src')
      const domain = await screen.findByRole('button', { name: /^DIR\s*Domain/ })
      fireEvent.change(screen.getByLabelText('Rechercher un objet'), { target: { value: 'ord' } })
      fireEvent.click(domain)
      await act(pause)
      expect(loc().get('path')).toBe('src/Domain')
      expect(loc().get('q')).toBe('ord')
      fireEvent.click(screen.getByRole('button', { name: 'précédent du navigateur' }))
      await waitFor(() => expect(loc().get('path')).toBe('src'))
      expect(loc().get('q')).toBeNull()
      // Le champ suit l'adresse, sans réécrire la recherche.
      await waitFor(() => expect(screen.getByLabelText('Rechercher un objet')).toHaveValue(''))
      await act(pause)
      expect(loc().get('q')).toBeNull()
    })

    it('un objet sélectionné pendant la pause le reste', async () => {
      mockApi()
      renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
      const order = await screen.findByRole('button', { name: /^CLS\s*Order/ })
      fireEvent.change(screen.getByLabelText('Rechercher un objet'), { target: { value: 'ord' } })
      fireEvent.click(order)
      await act(pause)
      expect(loc().get('sel')).toBe('order.schema.yaml')
      expect(loc().get('q')).toBe('ord')
    })

    it('« précédent » pendant la pause : le champ suit l’adresse, rien n’est réécrit', async () => {
      mockApi()
      renderExplorer('/sources?tab=raw&source=app')
      fireEvent.click(await screen.findByRole('button', { name: /^DIR\s*src/ }))
      await waitFor(() => expect(loc().get('path')).toBe('src'))
      fireEvent.change(screen.getByLabelText('Rechercher un objet'), { target: { value: 'ord' } })
      fireEvent.click(screen.getByRole('button', { name: 'précédent du navigateur' }))
      await waitFor(() => expect(loc().get('path')).toBeNull())
      await act(pause)
      expect(loc().get('q')).toBeNull()
      expect(loc().get('path')).toBeNull()
    })
  })

  it('la recherche trouve un contrat complet par les mots de son nom d’origine et l’ouvre dans sa source', async () => {
    mockApi({ sources: [...SOURCES.sources, { ...SOURCES.sources[0], slug: 'crm', label: 'CRM' }] })
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app')
    await user.type(await screen.findByLabelText('Rechercher un objet'), 'acme reviews')
    expect(await screen.findByText('Acme bookshop reader feedback API · 0.3')).toBeInTheDocument()
    expect(screen.getByText(/et 1 contrat\(s\) complet\(s\)/)).toBeInTheDocument()
    await user.click(screen.getByText('Acme bookshop reader feedback API · 0.3'))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('source=crm')
    expect(loc).toContain('open=api%2Fopenapi_acme_bookshop_reviews_v0.3.contrat.full.openapi.yaml')
  })

  it('filtre par nature dans le dossier courant', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Order')
    await user.selectOptions(screen.getByLabelText('Nature'), 'enum')
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    expect(screen.getByText('Status')).toBeInTheDocument()
  })

  it('source jamais collectée : message explicite et lien vers la source', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=neuve')
    expect(await screen.findByText(/n’a jamais été collectée/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /collecter/ })).toHaveAttribute('href', '/sources/neuve')
  })

  it('espace sans source : message et lien vers les sources déclarées', async () => {
    mockApi({ sources: [] })
    renderExplorer()
    expect(await screen.findByText('Aucune source déclarée sur cette branche.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Déclarer une source/ })).toHaveAttribute('href', '/sources')
  })

  it('le mode Liste montre un tableau triable', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&view=list')
    await screen.findByText('Order')
    const rows = () => screen.getAllByRole('row').slice(1).map((r) => r.textContent ?? '')
    expect(rows()[0]).toContain('Order')
    await user.click(screen.getByRole('button', { name: 'Nom ▲' }))
    expect(rows()[0]).toContain('Status')
  })

  it('dossier sans objet direct (src) : les filtres proposent ce qu’il y a dessous, combinés', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src')
    await screen.findByRole('button', { name: /^DIR\s*Domain/ })
    const tag = await screen.findByRole('combobox', { name: 'Filtrer par tag de gouvernance' })
    await user.selectOptions(tag, 'technique/service')
    // La recherche est bornée au dossier où elle a été lancée, sous-dossiers compris.
    expect(await screen.findByText('Order')).toBeInTheDocument()
    expect(screen.queryByText('Status')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^DIR\s*Domain/ })).not.toBeInTheDocument()
    expect(screen.getByText('dans src')).toBeInTheDocument()
    let loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('ftag=technique%2Fservice')
    expect(loc).toContain('in=src')
    const last = () => new URL(calls.filter((c) => c.includes('/raw-explorer/search')).at(-1)!, 'http://t')
    expect(last().searchParams.get('path')).toBe('src')
    // Tag ET visibilité : Order est public, pas internal.
    await user.click(screen.getByRole('checkbox', { name: 'internal' }))
    expect(await screen.findByText('Aucun objet trouvé.')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'internal' }))
    expect(await screen.findByText('Order')).toBeInTheDocument()
    // Fermer la puce : toute la source.
    await user.click(screen.getByRole('button', { name: 'Chercher dans toute la source' }))
    await waitFor(() => expect(last().searchParams.get('path')).toBeNull())
    loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).not.toContain('in=')
    // Ouvrir un résultat ne réduit pas la recherche à son dossier.
    await user.click(screen.getByText('Order'))
    expect(screen.getByTestId('loc').textContent).toContain('path=src%2FDomain')
    expect(screen.queryByText('dans Domain')).not.toBeInTheDocument()
    // Effacer : retour à la vue du dossier.
    await user.click(screen.getByRole('button', { name: 'Effacer les critères' }))
    expect(await screen.findByText('Status')).toBeInTheDocument()
  })

  it('l’arbre suit les critères : compteurs mis à jour, dossiers sans objet trouvé masqués', async () => {
    mockApi({
      sources: [SOURCES.sources[0]],
    })
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Status')
    const tree = () => within(screen.getByRole('complementary', { name: 'Arbre des sources' }))
    expect(tree().getByRole('button', { name: /Application\s*2/ })).toBeInTheDocument()
    await user.type(screen.getByLabelText('Rechercher un objet'), 'zzz')
    // Aucun objet trouvé : les dossiers disparaissent, la source compte 0.
    await waitFor(() => expect(tree().queryByRole('button', { name: /src/ })).not.toBeInTheDocument())
    expect(tree().getByRole('button', { name: /Application\s*0/ })).toBeInTheDocument()
    await user.clear(screen.getByLabelText('Rechercher un objet'))
    await user.type(screen.getByLabelText('Rechercher un objet'), 'stat')
    expect(await tree().findByRole('button', { name: /Domain\s*1/ })).toBeInTheDocument()
    expect(tree().getByRole('button', { name: /Application\s*1/ })).toBeInTheDocument()
    // Critères effacés : l'arbre redevient complet.
    await user.click(screen.getByRole('button', { name: 'Effacer les critères' }))
    expect(await tree().findByRole('button', { name: /Domain\s*2/ })).toBeInTheDocument()
  })

  it('filtre « Objets modifiés » : absent quand rien n’a changé', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Status')
    expect(screen.queryByRole('checkbox', { name: 'Objets modifiés' })).not.toBeInTheDocument()
  })

  it('filtre « Objets modifiés » : seuls les nouveaux ou modifiés, dans l’adresse et l’arbre', async () => {
    STATUS_NEW.value = true
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src')
    await user.click(await screen.findByRole('checkbox', { name: 'Objets modifiés' }))
    expect(await screen.findByText('Status')).toBeInTheDocument()
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    expect(screen.getByTestId('loc').textContent).toContain('fchanged=1')
    const tree = within(screen.getByRole('complementary', { name: 'Arbre des sources' }))
    expect(await tree.findByRole('button', { name: /src\s*1/ })).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Objets modifiés' }))
    expect(await screen.findByRole('button', { name: /^DIR\s*Domain/ })).toBeInTheDocument()
    expect(screen.getByTestId('loc').textContent).not.toContain('fchanged')
  })

  it('filtre Source : plusieurs sources, chaque résultat dit la sienne et ouvre la bonne source', async () => {
    const calls = mockApi({
      sources: [
        ...SOURCES.sources,
        { ...SOURCES.sources[0], slug: 'crm', label: 'CRM' },
      ],
    })
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src')
    await user.click(await screen.findByLabelText('Sources'))
    await user.click(screen.getByRole('checkbox', { name: 'Toutes les sources' }))
    expect(screen.getByTestId('loc').textContent).toContain('fsrc=all')
    // La source seule ne lance pas de recherche ; le tag, si.
    await user.selectOptions(
      await screen.findByRole('combobox', { name: 'Filtrer par tag de gouvernance' }),
      'technique/service',
    )
    expect(await screen.findByText('Client')).toBeInTheDocument()
    expect(screen.getByText('Order')).toBeInTheDocument()
    expect(screen.getByText('dans 2 sources')).toBeInTheDocument()
    const last = new URL(calls.filter((c) => c.includes('/raw-explorer/search')).at(-1)!, 'http://t')
    expect(last.searchParams.getAll('source')).toEqual(['app', 'crm'])
    expect(last.searchParams.get('path')).toBeNull() // un chemin ne vaut pas pour plusieurs sources
    expect(screen.getByText('CRM', { selector: '.raw-tile-source' })).toBeInTheDocument()
    await user.click(screen.getByText('Client'))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('source=crm')
    expect(loc).toContain('path=Ventes')
    expect(loc).toContain('sel=client.schema.yaml')
  })

  // Ticket 1ba0e611 : le lien de la légende visait la vue `view=review`, supprimée ; il
  // ramenait aux vignettes de la racine. Il ouvre maintenant l'onglet « Changements ».
  it.each([
    ['aperçu latéral', '/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml'],
    ['fiche pleine page', '/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&open=order.schema.yaml'],
  ])('légende « champ(s) exposé(s) absent(s) » (%s) : « Voir les changements » ouvre l’onglet Changements', async (_where, entry) => {
    DETAIL_OVERRIDE.value = { exposure: { retained: true, exposed: 2, hidden: 0, missing: ['ancien_champ'] } }
    mockApi()
    const user = userEvent.setup()
    renderExplorer(entry)
    const legend = (await screen.findByText('1 champ(s) exposé(s) absent(s) du raw')).closest('p')!
    const before = screen.getByTestId('loc').textContent
    await user.click(within(legend).getByText('Voir les changements'))
    expect(screen.getByTestId('loc').textContent).toBe(before)
    expect(screen.getByRole('tab', { name: /^Changements/ })).toHaveAttribute('aria-selected', 'true')
  })

  // Copier le schéma pour en faire un contrat plutôt qu'un asset (Gael, 14/12/2026), même
  // sans droit d'écriture. Ticket ef6b04ca : le schéma rendu autonome (références raw
  // recopiées sous `$defs`), demandé au clic seulement, pas à l'ouverture de la fiche.
  it.each([
    ['aperçu latéral', '/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml'],
    ['fiche pleine page', '/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&open=order.schema.yaml'],
  ])('« Copier le schéma » (%s) : le schéma autonome, demandé au clic, part dans le presse-papiers', async (_where, entry) => {
    // Après `userEvent.setup()`, qui pose son propre presse-papiers.
    const user = userEvent.setup()
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    vi.stubGlobal('isSecureContext', true)
    const calls = mockApi()
    renderExplorer(entry)
    const [copy] = await screen.findAllByRole('button', { name: 'Copier le schéma' })
    const standalone = () => calls.filter((c) => c.includes('/object/standalone'))
    expect(standalone()).toEqual([])
    await user.click(copy)
    expect(writeText).toHaveBeenCalledWith(STANDALONE_TEXT)
    expect(standalone()).toEqual([
      expect.stringContaining('/raw-explorer/app/object/standalone?file=order.schema.yaml'),
    ])
    expect(await screen.findByText('✓ copié')).toBeInTheDocument()
  })

  it('un ancien lien `view=review` reçu de l’extérieur ouvre les vignettes (ticket 1ba0e611)', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&view=review')
    expect(await screen.findByText('Order')).toBeInTheDocument()
    expect(screen.getByText('Status')).toBeInTheDocument()
  })

  // Ticket 81530fc2 : les voisins de la fiche n'étaient que des noms de fichier, la fiche
  // suivante était demandée dans la source ouverte (« Cet objet n'existe plus »).
  it('recherche sur plusieurs sources : « Objet suivant › » ouvre le résultat dans sa source', async () => {
    const calls = mockApi({
      sources: [...SOURCES.sources, { ...SOURCES.sources[0], slug: 'crm', label: 'CRM' }],
    })
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&fsrc=all&ftag=technique%2Fservice&open=order.schema.yaml&sel=order.schema.yaml')
    // Le bouton est remplacé quand les résultats arrivent : toujours le relire.
    const next = () => screen.getByRole('button', { name: 'Objet suivant ›' })
    await waitFor(() => expect(next()).toBeEnabled())
    expect(screen.getByRole('button', { name: '‹ Objet précédent' })).toBeDisabled()
    await user.click(next())
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('source=crm')
    expect(loc).toContain('open=client.schema.yaml')
    await waitFor(() =>
      expect(calls.some((c) => c.includes('/raw-explorer/crm/object') && c.includes('client.schema.yaml'))).toBe(true),
    )
    // Dernier résultat : « suivant » grisé, « précédent » revient sur Order dans app.
    await waitFor(() => expect(next()).toBeDisabled())
    await user.click(screen.getByRole('button', { name: '‹ Objet précédent' }))
    const back = screen.getByTestId('loc').textContent ?? ''
    expect(back).toContain('source=app')
    expect(back).toContain('open=order.schema.yaml')
  })

  it('les filtres proposés sont ceux du dossier', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Order')
    const states = screen.getByLabelText('État') as HTMLSelectElement
    expect([...states.options].map((o) => o.textContent)).toEqual(['Tous les états', 'retenu'])
  })

  it('la largeur de l’arbre se règle et se retient', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app')
    const handle = await screen.findByRole('separator', { name: 'Largeur de l’arbre des sources' })
    handle.focus()
    await user.keyboard('{ArrowRight}')
    expect(handle).toHaveAttribute('aria-valuenow', '320')
    expect(localStorage.getItem('ossie.rawExplorer.treeWidth')).toBe('320')
  })

  it('aperçu : description, champs, référence cliquable, type externe, raccourcis', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    expect(await screen.findByText('Une commande du client.')).toBeInTheDocument()
    expect(screen.getByText('[Key]')).toBeInTheDocument()
    expect(screen.getAllByText('externe').length).toBeGreaterThan(0)
    // Sans curation:write, pas de bouton d'asset (lecture seule).
    expect(screen.queryByRole('button', { name: 'Créer un asset' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ouvrir dans la forge' })).toHaveAttribute(
      'href',
      'https://github.com/org/app/blob/main/src/Domain/Order.cs',
    )
    // Un clic sur la référence sélectionne la cible, dans son dossier.
    await user.click(screen.getAllByRole('button', { name: 'Customer' })[0])
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('path=src%2FDomain%2FSub')
    expect(loc).toContain('sel=customer.schema.yaml')
  })

  it('aperçu : onglet JSON, et plus d’onglet Historique lu dans Git (26d6e7a4)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(screen.getByRole('tab', { name: 'YAML' }))
    expect(screen.getByText('{"title": "Order"}')).toBeInTheDocument()
    // Décision de Gael : l'écart avec la collecte d'avant est l'onglet « Changements ».
    expect(screen.queryByRole('tab', { name: /Historique/ })).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /Changements/ })).toBeInTheDocument()
    expect(calls.some((c) => c.includes('/object/history'))).toBe(false)
  })

  it('aperçu repliable, sans sélection il résume le dossier', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    expect(await screen.findByText(/Sélectionnez une vignette/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Replier l’aperçu' }))
    expect(screen.queryByText(/Sélectionnez une vignette/)).not.toBeInTheDocument()
    expect(localStorage.getItem('ossie.rawExplorer.preview')).toBe('closed')
    await user.click(screen.getByRole('button', { name: '‹ Aperçu' }))
    expect(screen.getByText(/Sélectionnez une vignette/)).toBeInTheDocument()
  })

  it('exclure le dossier courant : confirmation puis écriture du manifeste', async () => {
    SPACE_CAPS.value = ['sources:declare']
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await user.click(await screen.findByRole('button', { name: 'Exclure ce répertoire de la source' }))
    expect(screen.getByText(/Exclure « src\/Domain » de la source/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Exclure' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.method === 'PUT')).toBe(true))
    const put = calls.bodies.find((b) => b.method === 'PUT')
    expect(JSON.parse(put?.body ?? '{}')).toEqual({
      label: 'Application',
      connection: 'forge',
      parameters: {
        repository: 'org/app',
        branch: 'main',
        parsers: ['csharp'],
        exclusions: ['tests', 'src/Domain'],
      },
    })
  })

  it('sans `sources:declare` dans l’espace, pas de barre « Exclure » (ticket 86c29891)', async () => {
    // L'union de la session (autre espace) ne suffit pas.
    SPACE_CAPS.value = ['sources:read']
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Order')
    expect(screen.queryByRole('button', { name: 'Exclure ce répertoire de la source' })).not.toBeInTheDocument()
  })

  it('un dossier déjà exclu est signalé, avec « Réinclure »', async () => {
    SPACE_CAPS.value = ['sources:declare']
    mockApi(SOURCES, {
      sources: [{ ...DECLARED.sources[0], parameters: { ...DECLARED.sources[0].parameters, exclusions: ['src'] } }],
    })
    renderExplorer('/sources?tab=raw&source=app&path=src')
    expect(await screen.findByText(/Répertoire exclu par la configuration/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Réinclure' })).toBeInTheDocument()
  })

  it('visibilité : badge avec mot-clé d’origine au survol, filtre à cases', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await screen.findByText('Order')
    const internal = screen.getByText('internal', { selector: '.raw-vis' })
    expect(internal).toHaveAttribute('title', 'package-private')
    expect(screen.getByText('public', { selector: '.raw-vis' })).not.toHaveAttribute('title')
    await user.click(screen.getByRole('checkbox', { name: 'internal' }))
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    expect(screen.getByText('Status')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'internal' }))
    expect(screen.getByText('Order')).toBeInTheDocument()
  })

  it('œil : exposé / non exposé, légende avec comptes et champs disparus', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    expect(screen.getAllByRole('img', { name: 'exposé dans le dataset' }).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('img', { name: 'non exposé' }).length).toBeGreaterThan(1)
    expect(screen.getByText(/exposé dans le dataset \(1\)/)).toBeInTheDocument()
    expect(screen.getByText(/non exposé \(2\)/)).toBeInTheDocument()
    expect(screen.getByText('1 champ(s) exposé(s) absent(s) du raw')).toBeInTheDocument()
  })

  it('graphe : bandeau raw, liens libellés, clic sélectionne, double-clic recentre', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&view=graph')
    expect(await screen.findByText(/références lues dans la source, non validées/)).toBeInTheDocument()
    expect(screen.getByText('customer · 1')).toBeInTheDocument()
    expect(screen.getByText('order · 0..1')).toBeInTheDocument()
    const graph = within(screen.getByRole('img', { name: /Graphe des références/ }))
    await user.hover(graph.getByRole('button', { name: 'Customer' }))
    expect(screen.getByText('Le client.')).toBeInTheDocument()
    await user.click(graph.getByRole('button', { name: 'Customer' }))
    let loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('sel=customer.schema.yaml')
    expect(loc).toContain('center=app%2Forder.schema.yaml') // sélection sans recentrer
    // Le tableau des liens : un objet (non externe) se clique aussi.
    const table = within(document.querySelector('.raw-graph-table') as HTMLElement)
    await user.click(table.getByRole('button', { name: 'Invoice' }))
    expect(screen.getByTestId('loc').textContent).toContain('sel=invoice.schema.yaml')
    expect(table.queryByRole('button', { name: 'Money' })).not.toBeInTheDocument()
    await user.dblClick(graph.getByRole('button', { name: 'Customer' }))
    loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).not.toContain('center=')
  })

  it('tags de gouvernance : badge, filtre et provenance dans l’aperçu', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    expect(await screen.findByText('Status')).toBeInTheDocument()
    const badge = screen.getByText('technique/service', { selector: '.raw-tag' })
    expect(badge.getAttribute('title')).toContain('règle « Contrôleurs » : hérite de ControllerBase')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filtrer par tag de gouvernance' }), 'technique/service')
    expect(screen.queryByText('Status')).not.toBeInTheDocument()
    expect(screen.getByText('Order')).toBeInTheDocument()
    await user.click(screen.getByText('Order'))
    expect(await screen.findByText('Tags de gouvernance (posés par règle)')).toBeInTheDocument()
    expect(screen.getByText('règle « Contrôleurs » : hérite de ControllerBase')).toBeInTheDocument()
    const tagsSection = screen.getByText('Tags de gouvernance (posés par règle)').closest('section')!
    await user.click(within(tagsSection).getByRole('button', { name: 'Customer' }))
    expect(screen.getByTestId('loc').textContent).toContain('sel=customer.schema.yaml')
  })

  it('onglet Technique : le fichier source ouvre la forge dans un nouvel onglet', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(screen.getByRole('tab', { name: /Technique/ }))
    const link = screen.getByRole('link', { name: 'src/Domain/Order.cs' })
    expect(link).toHaveAttribute('href', 'https://github.com/org/app/blob/main/src/Domain/Order.cs')
    expect(link).toHaveAttribute('target', '_blank')
    expect(screen.getByText('Espace de noms').nextSibling).toHaveTextContent('App.Domain')
    expect(screen.getByText('namespace App.Domain')).toBeInTheDocument()
  })

  it('retirer un tag : confirmation avec les dérivées touchées, puis remettre un tag retiré', async () => {
    SESSION_CAPS.value = ['governance:write']
    const calls = mockApi()
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    const section = (await screen.findByText('Tags de gouvernance (posés par règle)')).closest('section')!
    expect(within(section).getByText('donnees/personnelles')).toHaveClass('removed')
    const removeButtons = await within(section).findAllByRole('button', { name: 'retirer' })
    await user.click(removeButtons[0])
    expect(
      within(section).getByText(/2 classe\(s\) dérivée\(s\) qui le tiennent de celle-ci le perdront aussi/),
    ).toBeInTheDocument()
    await user.click(within(section).getByRole('button', { name: 'Retirer le tag' }))
    await waitFor(() =>
      expect(calls.bodies.some((b) => b.url.endsWith('/governance/tag-removals') && b.method === 'POST')).toBe(true),
    )
    const sent = calls.bodies.find((b) => b.url.endsWith('/governance/tag-removals'))!
    expect(sent.url).toBe('/api/spaces/s1/branches/b1/governance/tag-removals')
    expect(JSON.parse(sent.body!)).toEqual({ object: 'app/order.schema.yaml', tag: 'technique/service', title: 'Order' })
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
    await user.click(within(section).getByRole('button', { name: 'remettre' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/tag-removals/restore'))).toBe(true))
  })

  it('retirer une classification posée par règle, puis rétablir (ticket 77ce0d79)', async () => {
    SESSION_CAPS.value = ['governance:write']
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await user.click(await screen.findByRole('button', { name: 'Retirer la valeur posée par règle sur id (gdpr)' }))
    await waitFor(() =>
      expect(calls.bodies.some((b) => b.url.endsWith('/governance/classification-removals') && b.method === 'POST')).toBe(true),
    )
    const sent = calls.bodies.find((b) => b.url.endsWith('/governance/classification-removals'))!
    expect(sent.url).toBe('/api/spaces/s1/branches/b1/governance/classification-removals')
    expect(JSON.parse(sent.body!)).toEqual({ object: 'app/order.schema.yaml', field: 'id', title: 'Order', scheme: 'gdpr', rule: 'ids' })
    expect(screen.getByText('customer · gdpr : retirée, la règle ne la repose plus')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rétablir la classification gdpr de customer' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/classification-removals/restore'))).toBe(true))
  })

  it('sans droit de gouvernance : tags en lecture seule', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    const section = (await screen.findByText('Tags de gouvernance (posés par règle)')).closest('section')!
    expect(within(section).queryByRole('button', { name: 'retirer' })).not.toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: 'remettre' })).not.toBeInTheDocument()
  })

  it('asset depuis l’aperçu : créer, puis exposer ou masquer un champ d’un clic sur l’œil', async () => {
    SESSION_CAPS.value = ['curation:write']
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    // L'objet de test est déjà retenu (id exposé) : bouton « Retirer » et œil cliquable.
    await user.click(await screen.findByRole('button', { name: 'Exposer le champ customer' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/curation/retain'))).toBe(true))
    const retain = calls.bodies.find((b) => b.url.endsWith('/curation/retain'))!
    expect(JSON.parse(retain.body!)).toEqual({ path: 'order.schema.yaml', fields: ['id', 'customer'] })
    // Lien vers la page Curation de l'asset.
    expect(screen.getByRole('link', { name: 'Ouvrir dans la Curation' })).toHaveAttribute(
      'href',
      '/curation?source=app&path=order.schema.yaml',
    )
    // id est le dernier champ exposé : le masquer retire l'asset, après confirmation.
    await user.click(screen.getByRole('button', { name: 'Masquer le champ id' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Retirer l’asset' })
    expect(confirm).toHaveTextContent('C’est le dernier champ exposé')
    expect(confirm).toHaveTextContent('gouvernance (tags)')
    expect(calls.bodies.filter((b) => b.url.endsWith('/curation/retain')).length).toBe(1)
    await user.click(within(confirm).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(calls.bodies.some((b) => b.url.endsWith('/curation/remove'))).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Retirer l’asset' }))
    await user.click(screen.getByRole('button', { name: 'Retirer' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/curation/remove'))).toBe(true))
  })

  it('objet non retenu : un clic sur l’œil crée l’asset avec ce seul champ', async () => {
    SESSION_CAPS.value = ['curation:write']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(await screen.findByRole('button', { name: 'Exposer le champ customer' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/curation/retain'))).toBe(true))
    const sent = calls.bodies.find((b) => b.url.endsWith('/curation/retain'))!
    expect(JSON.parse(sent.body!)).toEqual({ path: 'order.schema.yaml', fields: ['customer'] })
  })

  it('enum : la fiche montre nom, valeur et description de chaque membre (ticket a972e813)', async () => {
    DETAIL_OVERRIDE.value = {
      title: 'LoanStatusEnum',
      kind: 'enum',
      fields: [],
      enum: ['Unknown', 'Borrowed'],
      enum_members: [{ name: 'Unknown', value: 0, description: 'Inconnu' }, { name: 'Borrowed', value: 1 }],
    }
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    const table = await screen.findByRole('table', { name: 'Valeurs de LoanStatusEnum' })
    const rows = within(table).getAllByRole('row').map((r) => r.textContent)
    expect(rows).toEqual(['NomValeurDescription', 'Unknown0Inconnu', 'Borrowed1—'])
  })

  it('enum collectée avant les membres : les noms seuls, comme avant (ticket a972e813)', async () => {
    DETAIL_OVERRIDE.value = { title: 'Ancienne', kind: 'enum', fields: [], enum: ['A', 'B'], enum_members: [] }
    mockApi()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    expect(await screen.findByText('A · B')).toBeInTheDocument()
    expect(screen.queryByRole('table', { name: 'Valeurs de Ancienne' })).not.toBeInTheDocument()
  })

  it('objet non retenu : « Créer un asset » retient tous les champs', async () => {
    SESSION_CAPS.value = ['curation:write']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    const calls = mockApi()
    // Ticket aa63e0f2 : relit le compteur du brouillon, et la Curation sous ses vraies clés.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(await screen.findByRole('button', { name: 'Créer un asset' }))
    await waitFor(() => expect(calls.bodies.some((b) => b.url.endsWith('/curation/retain'))).toBe(true))
    const sent = calls.bodies.find((b) => b.url.endsWith('/curation/retain'))!
    expect(JSON.parse(sent.body!)).toEqual({ path: 'order.schema.yaml', fields: null })
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    for (const key of ['draftChanges', 'curationAssets', 'curationAsset'])
      expect(invalidated).toHaveBeenCalledWith({ queryKey: [key] })
    invalidated.mockRestore()
  })

  // Ticket 490a4b3c : source collectée dans l'espace, déclarée dans le brouillon d'un autre.
  // Décision de Gael (ticket 15183a72) : retirer et remettre un tag ou une classification
  // posés par règle y est permis ; les autres gestes d'écriture restent absents.
  it('source d’un autre brouillon : marquée « non publiée », seuls les retraits de gouvernance', async () => {
    SESSION_CAPS.value = ['curation:write', 'governance:write', 'sources:collect']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    const undeclared = { ...SOURCES.sources[0], declared: false, collected_by: 'ana@example.org' }
    mockApi({ sources: [undeclared] }, { sources: [] })
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    expect(screen.getByText('non publiée')).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent(
      'Source collectée par ana@example.org, pas encore publiée : vous pouvez l’explorer et retirer ses tags ou classifications posés par règle.',
    )
    // Tags : retirer et remettre ; pas d'asset.
    const section = (await screen.findByText('Tags de gouvernance (posés par règle)')).closest('section')!
    expect((await within(section).findAllByRole('button', { name: 'retirer' })).length).toBeGreaterThan(0)
    expect(within(section).getByRole('button', { name: 'remettre' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Créer un asset' })).not.toBeInTheDocument()
    // Classifications posées par règle : retrait et rétablissement.
    expect(screen.getByText('customer · gdpr : retirée, la règle ne la repose plus')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retirer la valeur posée par règle sur id (gdpr)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rétablir la classification gdpr de customer' })).toBeInTheDocument()
  })

  it('source en attente (déclarée dans le brouillon d’un autre) : marquée « en attente », la curation est permise (ticket 15183a72)', async () => {
    SESSION_CAPS.value = ['curation:write', 'governance:write', 'sources:collect']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    const pending = { ...SOURCES.sources[0], declared: false, pending: true, collected_by: 'ana@example.org' }
    mockApi({ sources: [pending] }, { sources: [] })
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    expect(screen.getByText('en attente')).toBeInTheDocument()
    expect(screen.queryByText('non publiée')).not.toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent(
      'Source en attente : collectée par ana@example.org, déclarée dans le brouillon d’une autre personne et pas encore publiée.',
    )
    expect(await screen.findByRole('button', { name: 'Créer un asset' })).toBeInTheDocument()
  })

  it('source en attente : la mise en page du diagramme de classes reste fermée, le serveur ne l’écrit pas (ticket 15183a72)', async () => {
    for (const declared of [false, true]) {
      SESSION_CAPS.value = ['curation:write', 'governance:write', 'sources:collect']
      const source = { ...SOURCES.sources[0], declared, pending: !declared, collected_by: 'ana@example.org' }
      mockApi({ sources: [source] }, { sources: [] })
      const user = userEvent.setup()
      const { unmount } = renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&view=graph')
      await screen.findByText('customer · 1')
      await user.click(screen.getByRole('button', { name: 'Diagramme de classes' }))
      await waitFor(() => expect((document.querySelector('urban-class') as FakeClass | null)?.sources).toHaveLength(1))
      // Témoin : sur la source déclarée, le bouton est là.
      if (declared) expect(await screen.findByRole('button', { name: 'Enregistrer la mise en page' })).toBeInTheDocument()
      else expect(screen.queryByRole('button', { name: 'Enregistrer la mise en page' })).toBeNull()
      unmount()
    }
  })

  it('source déclarée, mêmes droits : les gestes d’écriture sont là (témoin du test précédent)', async () => {
    SESSION_CAPS.value = ['curation:write', 'governance:write', 'sources:collect']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    const declaredSource = { ...SOURCES.sources[0], declared: true, collected_by: 'ana@example.org' }
    mockApi({ sources: [declaredSource] })
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    expect(screen.queryByText('non publiée')).not.toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    const section = (await screen.findByText('Tags de gouvernance (posés par règle)')).closest('section')!
    expect((await within(section).findAllByRole('button', { name: 'retirer' })).length).toBeGreaterThan(0)
    expect(await screen.findByRole('button', { name: 'Créer un asset' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retirer la valeur posée par règle sur id (gdpr)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rétablir la classification gdpr de customer' })).toBeInTheDocument()
  })

  it('onglet Enrichissement : le panneau de la curation, sur l’asset de l’objet', async () => {
    SESSION_CAPS.value = ['curation:write']
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(screen.getByRole('tab', { name: 'Enrichissement' }))
    const names = await screen.findAllByRole('textbox', { name: 'Nom métier' })
    expect(names[0]).toHaveValue('Commande')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Enrichissement enregistré dans le brouillon.')).toBeInTheDocument()
    expect(calls.bodies.some((b) => b.url.endsWith('/curation/enrich') && b.method === 'PUT')).toBe(true)
  })

  it('onglet Changements : diff de l’objet par rapport au publié, décisions appliquées dans le brouillon', async () => {
    SESSION_CAPS.value = ['curation:review']
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    expect(await screen.findByRole('tab', { name: 'Changements (2)' })).toBeInTheDocument()
    // « Voir les changements » ouvre cet onglet.
    // Le bouton de tête ; celui de la légende des champs absents fait de même (ticket 1ba0e611).
    await user.click(screen.getAllByRole('button', { name: 'Voir les changements' })[0]!)
    expect(screen.getByText('Enrichissements perdus : x-businessName')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /changé\s*id/ }))
    await user.click(screen.getByRole('button', { name: 'Appliquer les décisions de cet objet' }))
    expect(await screen.findByText('Décisions appliquées dans le brouillon.')).toBeInTheDocument()
    const sent = calls.bodies.find((b) => b.url.endsWith('/curation/review/apply'))!
    expect(JSON.parse(sent.body!)).toEqual({
      head_sha: 'bbbbbbb',
      apply_fields: [{ path: 'order.schema.yaml', name: 'id' }],
      take_fields: [],
      remove_fields: [],
      remove_objects: [],
      retain_objects: [],
    })
    // Rien n'a changé à la dernière collecte : l'onglet le dit.
    expect(screen.getByText(/Aucun changement à la dernière collecte/)).toBeInTheDocument()
  })

  it('onglet Changements : ce que la dernière collecte a changé (ticket e9016242)', async () => {
    COLLECT.value = {
      ...UNCHANGED,
      state: 'modified',
      changes: [
        { code: 'field_added', field: 'total' },
        { code: 'field_removed', field: 'ancien' },
      ],
    }
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    // Deux changements de la collecte, deux de la revue de la curation.
    await user.click(await screen.findByRole('tab', { name: 'Changements (4)' }))
    expect(screen.getByRole('heading', { name: 'Depuis la collecte précédente' })).toBeInTheDocument()
    expect(screen.getByText(/^Modifié par la collecte du/)).toBeInTheDocument()
    expect(screen.getByText('champ ajouté : total')).toBeInTheDocument()
    expect(screen.getByText('champ retiré : ancien')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Revue de la curation' })).toBeInTheDocument()
    expect(calls.some((u) => u.includes('/raw-explorer/app/object/changes?file=order.schema.yaml'))).toBe(true)
  })

  it('« masquer les écartés » cache les objets écartés et se retient dans le navigateur', async () => {
    STATUS_EXCLUDED.value = true
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    expect(await screen.findByText('Status')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'masquer les écartés' }))
    expect(screen.queryByText('Status')).not.toBeInTheDocument()
    expect(screen.getByText('Order')).toBeInTheDocument()
    expect(localStorage.getItem('ossie.rawExplorer.hideExcluded')).toBe('yes')
  })

  it('onglet « Référencé par » : qui référence l’objet, par quel champ, et un clic l’ouvre', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(screen.getByRole('tab', { name: 'Référencé par (3)' }))
    const table = within(document.querySelector('.raw-referenced-by') as HTMLElement)
    expect(table.getByText('en hérite')).toBeInTheDocument()
    expect(table.getByText('clé étrangère')).toBeInTheDocument()
    expect(table.getByText('· db')).toBeInTheDocument() // autre source
    expect(table.getByText('order_id')).toBeInTheDocument()
    await user.click(table.getByRole('button', { name: 'Invoice' }))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('sel=invoice.schema.yaml')
    expect(loc).toContain('path=src')
  })

  it('vignette : compteur « référencé par », menu déroulant, un clic ouvre l’objet ; tags limités', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    const counter = await screen.findByRole('button', { name: 'Référencé par 3 objet(s)' })
    // Au repos, deux tags et « +1 » ; le troisième est dans les détails du survol.
    expect(screen.getByText('+1')).toBeInTheDocument()
    // Détails du survol : le namespace, pas le chemin du fichier.
    expect(screen.getByText('App.Domain.Orders', { selector: '.raw-tile-path' })).toBeInTheDocument()
    expect(calls.some((c) => c.includes('/incoming'))).toBe(false) // chargé à l'ouverture seulement
    await user.click(counter)
    const menu = within(await screen.findByRole('menu'))
    expect(menu.getByText('Référencé par (3)')).toBeInTheDocument()
    expect(menu.getByText('order · champ · 0..1')).toBeInTheDocument()
    expect(menu.getByText('order_id · clé étrangère · 1 · db')).toBeInTheDocument()
    // Le clic sur le compteur n'a pas sélectionné la vignette.
    expect(screen.getByTestId('loc').textContent).not.toContain('sel=')
    await user.click(menu.getByRole('menuitem', { name: /SpecialOrder/ }))
    expect(screen.getByTestId('loc').textContent).toContain('sel=specialorder.schema.yaml')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    // Echap ferme le menu.
    await user.click(screen.getByRole('button', { name: 'Référencé par 3 objet(s)' }))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('créer un asset avec ses enfants : menu, un commit par source, enfants déjà retenus ignorés', async () => {
    SESSION_CAPS.value = ['curation:write']
    DETAIL_OVERRIDE.value = { exposure: { retained: false, exposed: 0, hidden: 3, missing: [] } }
    DESCENDANTS.value = [
      { slug: 'app', file: 'customer.schema.yaml', title: 'Customer', retained: false },
      { slug: 'app', file: 'address.schema.yaml', title: 'Address', retained: true },
      { slug: 'lib', file: 'money.schema.yaml', title: 'Money', retained: false },
    ]
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml')
    await screen.findByText('Une commande du client.')
    await user.click(await screen.findByRole('button', { name: 'Créer un asset ▾' }))
    const menu = within(screen.getByRole('menu'))
    expect(menu.getByText('Customer, Money')).toBeInTheDocument()
    await user.click(menu.getByRole('menuitem', { name: /Ajouter avec ses enfants \(\+2 objet\(s\)\)/ }))
    await waitFor(() =>
      expect(calls.bodies.filter((b) => b.url.endsWith('/curation/retain-many')).length).toBe(2),
    )
    const sent = calls.bodies
      .filter((b) => b.url.endsWith('/curation/retain-many'))
      .map((b) => [b.url.split('/sources/')[1].split('/')[0], JSON.parse(b.body!).paths])
    expect(sent).toEqual([
      ['app', ['order.schema.yaml', 'customer.schema.yaml']],
      ['lib', ['money.schema.yaml']],
    ])
  })

  it('graphe : ouvrir un dossier de l’arbre revient à la vue précédente', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&view=list')
    await user.click(await screen.findByRole('button', { name: 'Graphe' }))
    await screen.findByText('order · 0..1')
    const tree = within(screen.getByRole('tree'))
    await user.click(await tree.findByRole('button', { name: /src/ }))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('view=list')
    expect(loc).not.toContain('back=')
    expect(loc).toContain('path=src')
  })

  it('diagramme de classes : à côté du graphe, même centre ; un clic ouvre l’objet sans recentrer', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&view=graph')
    await screen.findByText('customer · 1')
    await user.click(screen.getByRole('button', { name: 'Diagramme de classes' }))
    expect(screen.getByTestId('loc').textContent).toContain('rendu=classes')
    expect(screen.getByRole('button', { name: 'Diagramme de classes' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect((document.querySelector('urban-class') as FakeClass | null)?.sources).toHaveLength(1))
    expect(calls.some((c) => c.includes('/raw-explorer/app/class-diagram?mode=origin&depth=1&file=order.schema.yaml'))).toBe(true)
    const element = document.querySelector('urban-class') as FakeClass
    // Les boîtes se déplacent, rien n'est rangé (ticket 2edcc93e, critère 7).
    expect(element.readonly).toBe(false)
    act(() => {
      element.dispatchEvent(new CustomEvent('urban-class-select', { detail: { items: [{ kind: 'class', id: 'Customer' }] }, cancelable: true }))
    })
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('sel=customer.schema.yaml')
    expect(loc).toContain('path=src%2FDomain%2FSub')
    expect(loc).toContain('center=app%2Forder.schema.yaml')
    expect(loc).toContain('rendu=classes')
    // Retour au graphe des références.
    await user.click(screen.getByRole('button', { name: 'Graphe des références' }))
    expect(screen.getByTestId('loc').textContent).not.toContain('rendu=')
    expect(await screen.findByRole('img', { name: /Graphe des références/ })).toBeInTheDocument()
  })

  it('graphe : les filtres masquent une catégorie de liens sans recharger', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&sel=order.schema.yaml&view=graph')
    await screen.findByText('order · 0..1')
    const before = calls.filter((c) => c.includes('/graph')).length
    await user.click(screen.getByRole('checkbox', { name: 'entrantes' }))
    expect(screen.queryByText('order · 0..1')).not.toBeInTheDocument()
    expect(calls.filter((c) => c.includes('/graph')).length).toBe(before)
  })

  it('vue exclusive : double-clic, onglets comptés, documentation rendue, sans historique Git', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await user.dblClick(await screen.findByRole('button', { name: /^CLS\s*Order/ }))
    expect(screen.getByTestId('loc').textContent).toContain('open=order.schema.yaml')
    expect(await screen.findByRole('tab', { name: 'Champs (3)' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Références (4)' })).toBeInTheDocument()
    // Les tags de l'objet, comme sur la vignette : en tête de fiche et dans leur panneau
    // (Gael, 04/12/2026 : « dans la vignette l'objet est tagué, mais on ne voit pas le tag »).
    const head = document.querySelector('.raw-exclusive-head') as HTMLElement
    expect(within(head).getByText('technique/service')).toBeInTheDocument()
    expect(within(head).getByText('technique/entite')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Tags de gouvernance (posés par règle)' })).toBeInTheDocument()
    // Précédent désactivé sur le premier objet du dossier, suivant actif.
    expect(screen.getByRole('button', { name: '‹ Objet précédent' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Objet suivant ›' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: 'Documentation (1)' }))
    expect(await screen.findByText(/Cité dans : Commandes/)).toBeInTheDocument()
    // Rendu par l'éditeur visuel en lecture seule (ticket 1bd5ae5b), sans les
    // commentaires HTML.
    const shown = await screen.findByLabelText('document Guide')
    expect(shown.textContent).toContain('Une Order se crée.')
    expect(shown.textContent).not.toContain('note interne')
    // Ni onglet ni panneau « Historique », ni appel de sa route retirée (ticket 26d6e7a4).
    expect(screen.queryByRole('tab', { name: /Historique/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Historique' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.includes('/object/history'))).toBe(false)
    await user.click(screen.getByRole('button', { name: '← Retour aux vignettes' }))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).not.toContain('open=')
    expect(loc).toContain('sel=order.schema.yaml')
    expect(await screen.findByText('Objets')).toBeInTheDocument()
  })

  it('document : un seul clic l’ouvre (ticket 1bd5ae5b)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=mixte')
    await user.click(await screen.findByRole('button', { name: /^DOC\s*Guide/ }))
    expect(screen.getByTestId('loc').textContent).toContain('open=mixte%2Fguide.md')
  })

  it('filtre Type : schémas, contrats OpenAPI, documents markdown (ticket 915c76d2)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=mixte')
    await screen.findByRole('button', { name: /^DOC\s*Guide/ })
    const select = screen.getByRole('combobox', { name: 'Type' })
    await user.selectOptions(select, 'openapi')
    expect(screen.getByTestId('loc').textContent).toContain('ffamily=openapi')
    expect(screen.getByText('Pet')).toBeInTheDocument()
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    expect(screen.queryByText('Guide')).not.toBeInTheDocument()
    await user.selectOptions(select, 'markdown')
    expect(screen.getByText('Guide')).toBeInTheDocument()
    // L'arbre suit le filtre (bug d307159a) : seuls les dossiers qui ont des documents.
    const tree = screen.getByRole('tree')
    await waitFor(() => expect(within(tree).queryByText('Domain')).not.toBeInTheDocument())
    expect(within(tree).getByText('docs')).toBeInTheDocument()
    expect(screen.queryByText('Pet')).not.toBeInTheDocument()
    await user.selectOptions(select, 'schema')
    expect(screen.getByText('Order')).toBeInTheDocument()
    expect(screen.queryByText('Pet')).not.toBeInTheDocument()
    expect(screen.queryByText('Guide')).not.toBeInTheDocument()
  })

  it('filtre Type : contrats Avro, schémas et copie intégrale (ticket a4aa2865)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=avro')
    expect(await screen.findByRole('button', { name: /^AVRO\s*contrat\.full\.avro\.avsc/ })).toBeInTheDocument()
    const select = screen.getByRole('combobox', { name: 'Type' })
    expect(within(select).getByRole('option', { name: 'Contrats Avro' })).toBeInTheDocument()
    await user.selectOptions(select, 'avro')
    expect(screen.getByTestId('loc').textContent).toContain('ffamily=avro')
    expect(screen.getByText('Commande')).toBeInTheDocument()
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^AVRO\s*contrat\.full\.avro\.avsc/ })).toBeInTheDocument()
    await user.selectOptions(select, 'wsdl')
    expect(screen.queryByText('Commande')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^AVRO/ })).not.toBeInTheDocument()
  })

  it('contrat ouvert depuis « Exploration des contrats » : « Retour » y ramène, filtres compris (Gael, 15/12/2026)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer(
      '/sources?tab=raw&source=app&open=mixte%2Fcontrat.full.openapi.yaml&retour=%2Fexploration-contrats%3Fq%3Dpets%26origine%3Dfound',
    )
    expect(await screen.findByText('Cette API sait faire 2 choses.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '← Retour aux vignettes' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '← Retour à l’exploration des contrats' }))
    // Le montage de test garde l'explorateur dans la page (pas de routes), qui recompose son
    // adresse ; dans l'application, la page d'exploration le remplace.
    expect(screen.getByTestId('loc').textContent?.startsWith('?q=pets&origine=found')).toBe(true)
  })

  it('un retour qui ne mène pas à l’exploration des contrats est ignoré : retour aux vignettes', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&open=mixte%2Fcontrat.full.openapi.yaml&retour=https%3A%2F%2Fexample.com%2F')
    expect(await screen.findByText('Cette API sait faire 2 choses.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '← Retour aux vignettes' }))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('tab=raw')
    expect(loc).not.toContain('open=')
  })

  it('contrat OpenAPI complet : vignette au nom en dur, vue lisible, objets ouvrables (ticket e79d008f)', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=mixte')
    expect(await screen.findByText('Contrats complets')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^OAS\s*contrat\.full\.openapi\.yaml/ }))
    expect(screen.getByTestId('loc').textContent).toContain('open=mixte%2Fcontrat.full.openapi.yaml')
    expect(await screen.findByText('Cette API sait faire 2 choses.')).toBeInTheDocument()
    // Un verbe de tous les jours par méthode, et ce qu'on donne / reçoit.
    expect(screen.getAllByText('Lire').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Supprimer').length).toBeGreaterThan(0)
    // La première action est choisie : son détail et son graphe (ticket 82686dc0).
    expect(screen.getAllByText('Ce que tu donnes').length).toBe(1)
    expect(screen.getAllByText('Ça a marché').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Introuvable').length).toBeGreaterThan(0)
    expect(screen.getByRole('img', { name: 'Graphe de l’action /pets/{id}' })).toBeInTheDocument()
    // Clic sur le nœud de la méthode : le bloc du corps (ticket c62f94e9).
    expect(screen.getByText('Les autres objets du contrat')).toBeInTheDocument()
    // Pet est cliquable dans le graphe : il n'est plus listé en bas, Owner si.
    const others = screen.getByText('Les autres objets du contrat').closest('section') as HTMLElement
    expect(within(others).getByRole('button', { name: 'Owner' })).toBeInTheDocument()
    expect(within(others).queryByRole('button', { name: 'Pet' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Voir le corps de cette action' }))
    expect(screen.getByText(/^Le corps de la méthode/)).toBeInTheDocument()
    expect(screen.getByText(/n’envoie pas de paquet/)).toBeInTheDocument()
    // Le modèle s'ouvre sous le graphe ; la liste du bas reste (ticket 407d6b87).
    expect(screen.getByText('Les autres objets du contrat')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Fermer ce modèle' }))
    expect(screen.queryByText(/^Le corps de la méthode/)).not.toBeInTheDocument()
    // Pet n'a que des propriétés simples (ticket 407d6b87) : ni la réponse qui le
    // renvoie ni son nœud n'ouvrent de modèle ; ses propriétés sont à droite.
    const panel = screen.getByRole('complementary', { name: 'Propriétés de l’objet choisi' })
    await user.click(screen.getByRole('button', { name: 'Ça a marché' }))
    expect(screen.queryByText(/^Modèle :/)).not.toBeInTheDocument()
    expect(within(panel).getByText('Le petit nom.')).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Pet' })[0])
    expect(screen.queryByText(/^Modèle :/)).not.toBeInTheDocument()
    expect(within(panel).getByRole('heading', { name: 'Pet' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Introuvable' }))
    expect(screen.queryByText(/^Modèle :/)).not.toBeInTheDocument()
    // Réponse sans objet (ticket 9690c95c) : le panneau la montre quand même.
    expect(within(panel).getByText('Introuvable')).toBeInTheDocument()
    expect(within(panel).getByText(/Ne renvoie pas d’objet/)).toBeInTheDocument()
    expect(screen.getByText('Les autres objets du contrat')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ça a marché' }))
    expect(within(panel).getByText('Renvoie :')).toBeInTheDocument()
    // Clic sur une autre action : son détail remplace le précédent, l'adresse ne change pas.
    const before = screen.getByTestId('loc').textContent
    await user.click(screen.getByRole('button', { name: /Supprimer\s*DELETE/ }))
    expect(screen.getByText('Rien à donner.')).toBeInTheDocument()
    expect(screen.getByTestId('loc').textContent).toBe(before)
    // Le texte complet reste là.
    await user.click(screen.getByRole('tab', { name: 'Texte complet (YAML)' }))
    expect(screen.getByText(/title: API Animaux/)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Lecture facile' }))
    // La vue Swagger standard reçoit le texte complet du contrat.
    await user.click(screen.getByRole('tab', { name: 'Swagger' }))
    expect((await screen.findByLabelText('Vue Swagger')).textContent).toMatch(/title: API Animaux/)
    await user.click(screen.getByRole('tab', { name: 'Lecture facile' }))
    // Clic sur un objet : ses propriétés et leurs descriptions à droite.
    await user.click(screen.getAllByRole('button', { name: 'Pet' })[0])
    expect(await screen.findByText('Un animal de la boutique.')).toBeInTheDocument()
    expect(screen.getByText('Le petit nom.')).toBeInTheDocument()
    // L'objet découpé s'ouvre depuis le panneau.
    await user.click(screen.getByRole('button', { name: 'Ouvrir l’objet découpé' }))
    expect(screen.getByTestId('loc').textContent).toContain('open=pet.schema.yaml')
  })

  it('contrat complet : suit le filtre Type', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=mixte')
    await screen.findByText('Contrats complets')
    const select = screen.getByRole('combobox', { name: 'Type' })
    await user.selectOptions(select, 'openapi')
    expect(screen.getByText('Contrats complets')).toBeInTheDocument()
    await user.selectOptions(select, 'schema')
    expect(screen.queryByText('Contrats complets')).not.toBeInTheDocument()
  })

  it('vue exclusive : objet suivant dans l’ordre du dossier', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain&open=order.schema.yaml&sel=order.schema.yaml')
    await screen.findByRole('button', { name: 'Objet suivant ›' })
    // Les voisins viennent du contenu du dossier, chargé à part (et la barre est
    // re-rendue une fois l'objet chargé) : on reprend le bouton à jour.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Objet suivant ›' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Objet suivant ›' }))
    expect(screen.getByTestId('loc').textContent).toContain('open=status.schema.yaml')
  })
})

describe('RawExplorer — objets module et vue « Application » (ticket 0fa620be)', () => {
  const DOMAIN_MODULE = { file: 'module-src-domain.schema.yaml', title: 'Boutique.Domain', folder: 'src/Domain' }
  const APPLICATION = {
    modules: [
      {
        id: DOMAIN_MODULE.file,
        file: DOMAIN_MODULE.file,
        title: 'Boutique.Domain',
        language: 'csharp',
        nature: 'library',
        targets: ['net8.0'],
        project: 'src/Domain/Boutique.Domain.csproj',
        folder: 'src/Domain',
        dependencies: [],
        dependents: [],
        counts: { classes: 2, entry_points: 0, http: 0, methods: 3, functions: 0 },
      },
    ],
    contracts: [],
  }
  const MODULE_DETAIL = { ...APPLICATION.modules[0], dependents: [], entry_points: [], classes: [] }

  function withModules() {
    const calls = mockApi()
    const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<{ text: () => Promise<string> }>
    const reply = (body: unknown) =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = new URL(url, 'http://test')
        calls.push(url)
        if (u.pathname.endsWith('/application')) return reply(APPLICATION)
        if (u.pathname.endsWith('/module')) return reply(MODULE_DETAIL)
        if (u.pathname.endsWith('/tree')) {
          const body = JSON.parse(await (await base(url, init)).text())
          return reply({ ...body, modules: [DOMAIN_MODULE] })
        }
        return base(url, init)
      }),
    )
    return calls
  }

  it('sans module dans la source : le mode « Application » est grisé', async () => {
    mockApi()
    renderExplorer('/sources?tab=raw&source=app')
    // (La source de démonstration s'appelle aussi « Application » : on prend le bouton de vue.)
    await waitFor(() =>
      expect(
        screen.getAllByRole('button', { name: 'Application' }).find((b) => b.hasAttribute('aria-pressed')),
      ).toBeDisabled(),
    )
  })

  it('clic sur l’objet MOD du menu de gauche : vue « Application » centrée sur lui', async () => {
    withModules()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FDomain')
    await user.click(await screen.findByRole('button', { name: /^MOD\s*Boutique\.Domain/ }))
    await waitFor(() => expect(screen.getByTestId('loc').textContent).toContain('view=application'))
    expect(screen.getByTestId('loc').textContent).toContain(`module=${DOMAIN_MODULE.file}`)
    const block = await screen.findByRole('button', { name: 'Module Boutique.Domain' })
    expect(block).toHaveAttribute('aria-pressed', 'true')
    // L'aperçu de droite montre le module.
    await waitFor(() =>
      expect(screen.getAllByText('src/Domain/Boutique.Domain.csproj').some((e) => e.tagName === 'DD')).toBe(true),
    )
    // « n classes » : retour au menu de gauche, sur le dossier du module.
    await user.click(screen.getByRole('link', { name: /2 classe\(s\) de Boutique\.Domain/ }))
    await waitFor(() => expect(screen.getByTestId('loc').textContent).not.toContain('view=application'))
    expect(screen.getByTestId('loc').textContent).toContain('path=src%2FDomain')
  })
})

describe('RawExplorer — contrats OpenAPI auto-buildés et module choisi (tickets 4896fcb6, 15b74980)', () => {
  const API_FILE = 'module-src-boutique-api-boutique-api-csproj.schema.yaml'
  // Un contrat par contrôleur (ticket 15b74980) ; l'ancien contrat par module d'une source
  // collectée avant reste lisible.
  const CODE = 'boutique-api-controllers-commandescontroller.code.openapi.yaml'
  const STOCKS = 'boutique-api-controllers-stockscontroller.code.openapi.yaml'
  const OLD = 'module-src-boutique-api-boutique-api-csproj.code.openapi.yaml'
  const DEPOSITED = 'src/Boutique.Api/contrat.full.openapi.yaml'
  const module = (title: string, nature: string, deps: string[], dependents: string[], http: number) => ({
    id: `module-${title}.schema.yaml`,
    file: title === 'Boutique.Api' ? API_FILE : `module-${title}.schema.yaml`,
    title,
    language: 'csharp',
    nature,
    targets: ['net8.0'],
    project: `src/${title}/${title}.csproj`,
    folder: `src/${title}`,
    dependencies: deps.map((d) => ({ id: `module-${d}.schema.yaml`, project: `src/${d}/${d}.csproj` })),
    dependents: dependents.map((d) => `module-${d}.schema.yaml`),
    counts: { classes: 2, entry_points: http, http, methods: 3, functions: 0 },
    code_contracts:
      title === 'Boutique.Api'
        ? [
            { path: CODE, title: 'CommandesController' },
            { path: STOCKS, title: 'StocksController' },
          ]
        : http
          ? [{ path: `module-${title}.code.openapi.yaml`, title }]
          : [],
  })
  // Api et Admin dépendent de Domain ; Worker n'est relié à rien.
  const APPLICATION = {
    modules: [
      module('Boutique.Api', 'web', ['Boutique.Domain'], [], 2),
      module('Boutique.Admin', 'web', ['Boutique.Domain'], [], 1),
      module('Boutique.Domain', 'library', [], ['Boutique.Api', 'Boutique.Admin'], 0),
      module('Boutique.Worker', 'worker', [], [], 0),
    ],
    contracts: [{ path: DEPOSITED, title: 'API déposée', operations: 2, linked: 1 }],
  }
  const TREE_MODULES = APPLICATION.modules.map((m) => ({ file: m.file, title: m.title, folder: m.folder }))
  const CODE_TILE = {
    path: CODE,
    source: 'src/Boutique.Api/Controllers/CommandesController.cs',
    title: 'CommandesController',
    version: '',
    operations: null,
    format: 'openapi',
    origin: 'code',
    module: API_FILE,
    module_title: 'Boutique.Api',
    scope: 'class',
  }
  const OLD_TILE = {
    ...CODE_TILE,
    path: OLD,
    source: 'src/Boutique.Api/Boutique.Api.csproj',
    title: 'Boutique.Api',
    scope: 'module',
  }
  const DEPOSITED_TILE = {
    path: DEPOSITED,
    source: 'api/boutique.yaml',
    title: 'API déposée',
    version: '1',
    operations: 2,
    format: 'openapi',
    origin: '',
    module: '',
  }
  const CODE_DETAIL = {
    ...CONTRACT,
    ...CODE_TILE,
    operations: 2,
    yaml: 'openapi: 3.1.0\ninfo:\n  title: CommandesController\n  x-ossie-origin: code\n',
    readable: { ...CONTRACT.readable, title: 'CommandesController', description: '' },
  }
  const OLD_DETAIL = {
    ...CODE_DETAIL,
    ...OLD_TILE,
    operations: 2,
    readable: { ...CONTRACT.readable, title: 'Boutique.Api', description: '' },
  }

  function withCodeContracts() {
    const calls = mockApi()
    const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<{ text: () => Promise<string> }>
    const reply = (body: unknown) =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = new URL(url, 'http://test')
        calls.push(url)
        if (u.pathname.endsWith('/application')) return reply(APPLICATION)
        if (u.pathname.endsWith('/module')) {
          const m = APPLICATION.modules.find((x) => x.file === u.searchParams.get('file'))!
          return reply({ ...m, dependents: [], entry_points: [], classes: [] })
        }
        if (u.pathname.endsWith('/contract'))
          return reply(
            u.searchParams.get('path') === CODE
              ? CODE_DETAIL
              : u.searchParams.get('path') === OLD
                ? OLD_DETAIL
                : { ...CONTRACT, ...DEPOSITED_TILE },
          )
        if (u.pathname.endsWith('/folder') && u.searchParams.get('path') === 'src/Boutique.Api') {
          // Dossier de l'arborescence d'origine : inconnu des modes « nature » et « parseur ».
          if (u.searchParams.get('mode') !== 'origin')
            return Promise.resolve({
              ok: false,
              status: 404,
              text: () => Promise.resolve(JSON.stringify({ error: 'raw_explorer_folder_not_found' })),
            })
          return reply({
            path: 'src/Boutique.Api',
            folders: [],
            objects: [],
            documents: [],
            contracts: [CODE_TILE, OLD_TILE, DEPOSITED_TILE],
          })
        }
        if (u.pathname.endsWith('/tree')) {
          const body = JSON.parse(await (await base(url, init)).text())
          return reply({
            ...body,
            folders: [...body.folders, { path: 'src/Boutique.Api', items: 2, files: 2 }],
            modules: TREE_MODULES,
          })
        }
        return base(url, init)
      }),
    )
    return calls
  }
  // Ticket 15b74980 : la tuile d'un contrôleur est titrée de sa classe, sous-titrée de son module.
  const codeTile = () => screen.queryByRole('button', { name: /^OAS\s*CommandesController\s*Boutique\.Api/ })
  const oldTile = () => screen.queryByRole('button', { name: /^OAS\s*module-src-boutique-api.*\.code\.openapi\.yaml/ })
  const depositedTile = () => screen.queryByRole('button', { name: /^OAS\s*contrat\.full\.openapi\.yaml/ })
  const blocks = () =>
    screen
      .queryAllByRole('button', { name: /^Module / })
      .map((b) => b.getAttribute('aria-label'))
      .sort()

  it('le type « Contrats OpenAPI auto-buildés » ne montre que les contrats reconstruits', async () => {
    withCodeContracts()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FBoutique.Api')
    expect(await screen.findAllByText('Reconstruit depuis le code')).toHaveLength(2)
    expect(codeTile()).toBeInTheDocument()
    expect(depositedTile()).toBeInTheDocument()
    const select = screen.getByRole('combobox', { name: 'Type' })
    await user.selectOptions(select, within(select).getByRole('option', { name: 'Contrats OpenAPI auto-buildés' }))
    expect(screen.getByTestId('loc').textContent).toContain('ffamily=openapi-code')
    expect(codeTile()).toBeInTheDocument()
    expect(oldTile()).toBeInTheDocument()
    expect(depositedTile()).not.toBeInTheDocument()
    await user.selectOptions(select, 'openapi')
    expect(depositedTile()).toBeInTheDocument()
    expect(codeTile()).not.toBeInTheDocument()
    expect(oldTile()).not.toBeInTheDocument()
  })

  it('un contrat reconstruit s’ouvre comme un contrat OpenAPI, son contrôleur et son module nommés, avec « Exposer… » (ticket a3007ecb)', async () => {
    withCodeContracts()
    SESSION_CAPS.value = ['contrats:read', 'contrats:write']
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FBoutique.Api')
    await user.click((await screen.findAllByRole('button', { name: /^OAS\s*CommandesController/ }))[0])
    expect(screen.getByTestId('loc').textContent).toContain(`open=${CODE}`)
    expect(
      await screen.findByText(/reconstruit depuis le contrôleur CommandesController du module Boutique\.Api/),
    ).toBeInTheDocument()
    expect(screen.getByText('Cette API sait faire 2 choses.')).toBeInTheDocument()
    // Gael, 15/12/2026 : « les rendre exposables » (revient sur le ticket 4896fcb6).
    expect(await screen.findByRole('button', { name: 'Exposer…' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Swagger' }))
    expect((await screen.findByLabelText('Vue Swagger')).textContent).toMatch(/x-ossie-origin: code/)
    await user.click(screen.getByRole('tab', { name: 'Texte complet (YAML)' }))
    expect(screen.getByText(/x-ossie-origin: code/)).toBeInTheDocument()
  })

  it('un contrat par module d’une source collectée avant s’ouvre, nommé par son module', async () => {
    withCodeContracts()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FBoutique.Api')
    await user.click((await screen.findAllByRole('button', { name: /^OAS\s*module-src-boutique-api/ }))[0])
    expect(screen.getByTestId('loc').textContent).toContain(`open=${OLD}`)
    expect(await screen.findByText(/reconstruit depuis le code du module Boutique\.Api/)).toBeInTheDocument()
  })

  it('clic sur un bloc de module : choisi, aperçu ouvert même replié, liste de ses contrats reconstruits', async () => {
    withCodeContracts()
    localStorage.setItem('ossie.rawExplorer.preview', 'closed')
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&view=application')
    await user.click(await screen.findByRole('button', { name: 'Module Boutique.Api' }))
    const loc = screen.getByTestId('loc').textContent
    expect(loc).toContain(`module=${API_FILE}`)
    expect(loc).toContain('path=src%2FBoutique.Api')
    const list = await screen.findByRole('region', { name: 'Contrats reconstruits · 2' })
    expect(within(list).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'CommandesController',
      'StocksController',
    ])
    await user.click(within(list).getByRole('button', { name: 'CommandesController' }))
    expect(screen.getByTestId('loc').textContent).toContain(`open=${CODE}`)
    expect(
      await screen.findByText(/reconstruit depuis le contrôleur CommandesController du module Boutique\.Api/),
    ).toBeInTheDocument()
  })

  it('mode « nature » : le clic sur un bloc choisit le module sans quitter la vue Application', async () => {
    withCodeContracts()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&mode=kind&view=application')
    await user.click(await screen.findByRole('button', { name: 'Module Boutique.Api' }))
    expect(await screen.findByText('Module Boutique.Api et ses voisins directs')).toBeInTheDocument()
    // Le dossier du module n'existe qu'en arborescence d'origine : il n'est pas ouvert.
    await act(() => new Promise((r) => setTimeout(r, 50)))
    const loc = screen.getByTestId('loc').textContent
    expect(loc).toContain('view=application')
    expect(loc).toContain(`module=${API_FILE}`)
    expect(loc).not.toContain('path=')
  })

  it('module choisi dans l’arbre : lui et ses voisins directs seulement ; « Vue d’ensemble » remontre tout', async () => {
    withCodeContracts()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=src%2FBoutique.Api')
    await user.click(await screen.findByRole('button', { name: /^MOD\s*Boutique\.Api/ }))
    expect(await screen.findByText('Module Boutique.Api et ses voisins directs')).toBeInTheDocument()
    // Api dépend de Domain ; Admin (qui dépend aussi de Domain) et Worker ne sont pas ses voisins.
    expect(blocks()).toEqual(['Module Boutique.Api', 'Module Boutique.Domain'])
    expect(screen.getByRole('button', { name: 'Lien Boutique.Api → Boutique.Domain' })).toBeInTheDocument()
    // Le contrat déposé, relié au module qui a des routes, reste.
    expect(screen.getByText('1 / 2 opérations reliées au code')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Vue d’ensemble' }))
    expect(screen.getByTestId('loc').textContent).not.toContain('module=')
    await waitFor(() =>
      expect(blocks()).toEqual([
        'Module Boutique.Admin',
        'Module Boutique.Api',
        'Module Boutique.Domain',
        'Module Boutique.Worker',
      ]),
    )
    expect(screen.queryByText(/^Module .* et ses voisins directs$/)).not.toBeInTheDocument()
  })
})
