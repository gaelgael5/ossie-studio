import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useNavigate, type NavigateFunction } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'
import { ContratsPage, suggestedContratKey } from './ContratsPage'
import { contratDocumentPath } from './paths'
import { writeDraftView } from '../draftView'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    default: function FakeEditor({
      initial,
      onReady,
      onChange,
      label,
    }: {
      initial: string
      onReady: (h: { getMarkdown: () => string }) => void
      onChange?: (markdown: string) => void
      label: string
    }) {
      const ref = useRef<HTMLTextAreaElement>(null)
      useEffect(() => {
        onReady({ getMarkdown: () => ref.current?.value ?? '' })
      }, [onReady])
      return <textarea ref={ref} aria-label={`éditeur ${label}`} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
    },
  }
})

// Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`) et
// celles de l'espace regardé (`/api/spaces/s1/me`). `caps` null : la réponse par défaut.
const SPACE = { union: [] as string[], caps: null as string[] | null }
afterEach(() => {
  SPACE.union = []
  SPACE.caps = null
})

const BASE = '/api/spaces/s1/branches/b1/contrats'

// Un lien suivi sans quitter la page (ticket G6) : la navigation et le cache du test.
const probe = { navigate: null as NavigateFunction | null, client: null as QueryClient | null }
function NavigateProbe() {
  probe.navigate = useNavigate()
  return null
}
function follow(to: string | number) {
  act(() => {
    void (typeof to === 'number' ? probe.navigate!(to) : probe.navigate!(to))
  })
}

function summary(key: string, name: string, format: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    format,
    domain: 'ventes',
    path: `contrats/ventes.${key.toLowerCase()}.contrat.yaml`,
    versions_deposited: 1,
    versions_raw: 0,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    ...extra,
  }
}

const LIST = [
  summary('CTR-COMMANDES', 'API Commandes', 'openapi', { versions_raw: 1, versions_signaled: 1, documents: 3, latest_version: 'v2', latest_version_ref: 'v2' }),
  summary('CTR-ARTICLES', 'Articles', 'graphql', { domain: 'catalogue', path: 'contrats/catalogue.ctr-articles.contrat.yaml' }),
  summary('CTR-SOAP', 'Service SOAP', 'wsdl', { owner: 'application/LIBRAIRIE' }),
]

// Un contrat de fichiers cité par des flux (ticket 9d0054a7) : le flux nomme le fichier.
const FILES_DETAIL = {
  ...summary('CTR-FICHIERS', 'Contrat de test', 'fichiers'),
  tags: [],
  tag_vocabulary: [],
  versions: [],
  document_list: [],
  operations: [],
  files: [{ key: 'fichier-b', name: 'FICHIER_B' }],
  flows: [
    { ref: 'flux/REL-TRANSPORTE', name: 'Transporte le fichier', path: 'p', operation: '', fichier: 'fichier-b', broken: '' },
    { ref: 'flux/REL-ANCIEN', name: 'Ancien flux', path: 'p', operation: '', fichier: 'fichier-z', broken: 'flow_file_unknown' },
  ],
}

const DETAIL = {
  ...summary('CTR-COMMANDES', 'API Commandes', 'openapi'),
  tags: [],
  tag_vocabulary: [],
  operations: ['POST /commandes'],
  // Relation Flux → contrats (ticket 38b57b11) : les flux qui le citent.
  flows: [
    { ref: 'flux/REL-ENVOIE', name: 'Envoie la commande', path: 'p', operation: 'POST /commandes', broken: '' },
    { ref: 'flux/REL-ANNULE', name: 'Annule', path: 'p', operation: 'DELETE /commandes', broken: 'flow_operation_unknown' },
  ],
  versions: [
    { name: 'v1', origin: 'deposited', file: 'versions/v1.yaml', source: '', path: '', available: true, problems: [] },
    {
      name: 'v2',
      origin: 'raw',
      file: '',
      source: 'depot-commandes',
      path: 'api/v2/openapi.yaml',
      available: false,
      problems: [{ path: 'p', code: 'contract_version_raw_missing', detail: 'api/v2/openapi.yaml', field: 'versions[1]' }],
    },
  ],
  document_list: [
    { key: 'authentification', subject: 'Authentification', version: '', origin: 'written', source: '', path: '', available: true, problems: [] },
    {
      key: 'readme',
      subject: 'README du dépôt',
      version: 'v2',
      origin: 'raw',
      source: 'depot-commandes',
      path: 'docs/README.md',
      available: true,
      problems: [],
    },
    // Un fichier joint (Gael, 24/12/2026) : gardé tel quel, il se télécharge.
    { key: 'tarifs', subject: 'Grille des tarifs', version: '', origin: 'file', source: '', path: '', file: 'tarifs 2027.csv', available: true, problems: [] },
  ],
}

const ANALYSIS_OK = {
  valid: true,
  error: null,
  format: 'openapi',
  detected_format: 'openapi',
  suggested_name: 'v3',
  replaces: false,
  taken_by_raw: false,
  title: 'API Commandes',
  declared_version: '3.0.0',
  operations: 2,
}

const RAW_ACME = {
  path: 'api/openapi_acme_v0.3/contrat.full.openapi.yaml',
  source: 'docs/specs/openapi_acme_v0.3.yaml',
  title: 'Acme bookshop reader feedback API',
  version: '0.3',
  operations: 4,
  format: 'openapi',
  in_source: 'shop-backend',
}

function setup(
  options: {
    capabilities?: string[]
    at?: string
    analysis?: Record<string, unknown>
    shareable?: boolean
    // Domaines sans contrat en plus de Catalogue et Ventes ; `refuseDelete` : le serveur
    // refuse leur suppression (un contrat y a été rangé entre-temps).
    emptyDomains?: { slug: string; label: string }[]
    refuseDelete?: boolean
    // Des contrats en plus de la liste de départ (contrat de messages, ticket 49e90b62).
    extra?: ReturnType<typeof summary>[]
    // Les premiers enregistrements du texte d'un document échouent (ticket C12).
    failWrites?: number
    // Le serveur refuse le remplacement d'un fichier joint (ticket E8).
    refuseAttachment?: boolean
  } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['contrats:read', 'contrats:write']
  // État des contrats (domaine compris) : un changement de domaine est relu par la liste.
  const contracts = [...LIST, ...(options.extra ?? [])].map((c) => ({ ...c }))
  let emptyDomains = options.emptyDomains ?? []
  let failWrites = options.failWrites ?? 0
  const domains = () =>
    [{ slug: 'catalogue', label: 'Catalogue' }, ...emptyDomains, { slug: 'ventes', label: 'Ventes' }].map((d) => ({
      ...d,
      contracts: contracts.filter((c) => c.domain === d.slug).length,
    }))
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (method === 'PUT' && path.endsWith('/texte') && failWrites > 0) {
        failWrites -= 1
        const refused = { error: 'internal_error' }
        return Promise.resolve({ ok: false, status: 500, text: () => Promise.resolve(JSON.stringify(refused)) })
      }
      if (method === 'PUT' && path.endsWith('/fichier') && options.refuseAttachment) {
        const refused = { error: 'contract_attachment_too_large' }
        return Promise.resolve({ ok: false, status: 413, text: () => Promise.resolve(JSON.stringify(refused)) })
      }
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: SPACE.union }
      else if (path === '/api/spaces/s1/me' && SPACE.caps) body = { capabilities: SPACE.caps }
      else if (path === BASE && method === 'GET') {
        body = { contracts, problems: [], formats: ['openapi', 'graphql', 'wsdl'], domains: domains() }
      } else if (path === `${BASE}/domaines` && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { label: string }
        body = { domain: { slug: req.label.toLowerCase().replace(/\s+/g, '-'), label: req.label, contracts: 0 }, revision: 'r' }
      } else if (path.startsWith(`${BASE}/domaines/`) && method === 'DELETE') {
        const slug = decodeURIComponent(path.split('/').pop() ?? '')
        if (options.refuseDelete) {
          const refused = { error: 'contract_domain_not_empty', error_args: { detail: slug } }
          return Promise.resolve({ ok: false, status: 409, text: () => Promise.resolve(JSON.stringify(refused)) })
        }
        emptyDomains = emptyDomains.filter((d) => d.slug !== slug)
        return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      } else if (path === `${BASE}/CTR-COMMANDES/domaine` && method === 'PUT') {
        const req = JSON.parse(String(init?.body)) as { domain: string }
        contracts.find((c) => c.key === 'CTR-COMMANDES')!.domain = req.domain
        body = { ...DETAIL, domain: req.domain, domain_label: 'Catalogue', path: `contrats/${req.domain}.ctr-commandes.contrat.yaml` }
      }
      else if (path === BASE && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string; format: string }
        body = { ...summary(req.key, req.name, req.format), tags: [], tag_vocabulary: [], versions: [], document_list: [], state: 'created' }
      } else if (path.includes('/raw-explorer/search')) {
        const q = new URL(path, 'http://t').searchParams.get('q') ?? ''
        body = { results: [], contracts: q.includes('acme') ? [RAW_ACME] : [], tree_counts: {}, truncated: false, facets: { tags: [], visibilities: [], kinds: [], badges: [] } }
      } else if (path.startsWith(`${BASE}/exposer/nom-propose`)) body = { name: 'v0-3', format: 'openapi' }
      else if (path === `${BASE}/exposer` && method === 'POST') body = DETAIL
      else if (path === `${BASE}/CTR-COMMANDES/versions/analyser`) body = options.analysis ?? ANALYSIS_OK
      else if (path === `${BASE}/CTR-COMMANDES/versions/v2` && method === 'GET') {
        body = { name: 'v2', format: 'openapi', file: 'f', text: 'openapi: 3.1.0\n', readable: null }
      }
      // Supprimer un contrat (menu « … » d'une vignette, 17/12/2026) : la liste ne l'a plus.
      else if (/^\/api\/spaces\/s1\/branches\/b1\/contrats\/CTR-[A-Z]+$/.test(path) && method === 'DELETE') {
        const key = path.split('/').pop()
        contracts.splice(contracts.findIndex((c) => c.key === key), 1)
        return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      }
      else if (path === `${BASE}/CTR-COMMANDES/versions/v1` && method === 'GET') {
        body = { name: 'v1', format: 'openapi', file: 'f', text: 'openapi: 3.1.0\n', readable: null }
      } else if (path === `${BASE}/CTR-COMMANDES/documents/readme`) {
        body = { key: 'readme', subject: 'README du dépôt', version: 'v2', origin: 'raw', source: 'depot-commandes', path: 'docs/README.md', editable: false, available: true, text: '# Dépôt\n' }
      } else if (path === `${BASE}/CTR-COMMANDES/documents/tarifs` && method === 'GET') {
        body = { key: 'tarifs', subject: 'Grille des tarifs', version: '', origin: 'file', source: '', path: '', file: 'tarifs 2027.csv', size: 2048, editable: false, available: true, text: null }
      } else if (path === `${BASE}/CTR-COMMANDES/documents/authentification`) {
        body = { key: 'authentification', subject: 'Authentification', version: '', origin: 'written', source: '', path: '', editable: true, available: true, text: '' }
      } else if (path === `${BASE}/CTR-COMMANDES/documents/inconnu`) {
        const missing = { error: 'contract_document_not_found', error_args: { detail: 'inconnu' } }
        return Promise.resolve({ ok: false, status: 404, text: () => Promise.resolve(JSON.stringify(missing)) })
      } else if (path === `${BASE}/CTR-COMMANDES/diffusion`) body = { published: true, can_share: false, link: null }
      else if (path.startsWith(`${BASE}/CTR-COMMANDES`)) body = { ...DETAIL, shareable: options.shareable ?? false }
      else if (path === `${BASE}/CTR-FICHIERS`) body = FILES_DETAIL
      // Fiche d'un contrat qui vient d'être créé : vide.
      else if (path.startsWith(`${BASE}/CTR-`)) {
        body = { ...summary(path.split('/').pop() ?? '', 'Nouveau', 'wsdl'), tags: [], tag_vocabulary: [], versions: [], document_list: [], operations: [], flows: [] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  probe.client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={probe.client}>
      <MemoryRouter initialEntries={[options.at ?? '/contrats']}>
        <NavigateProbe />
        <Routes>
          <Route path="/contrats" element={<ContratsPage />} />
          <Route path="/contrats/domaines/:domain" element={<ContratsPage />} />
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.sessionStorage.clear()
})

function card(name: string): HTMLElement {
  return screen.getByRole('link', { name }).closest('article') as HTMLElement
}

describe('Espace Contrats — liste (ticket 872a2cd7)', () => {
  it('les contrats en vignettes : clé, format, versions, documents, versions signalées', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    expect(screen.getByRole('heading', { level: 1, name: 'Ventes' })).toBeInTheDocument()
    const commandes = card('API Commandes')
    expect(within(commandes).getByText('CTR-COMMANDES')).toBeInTheDocument()
    expect(within(commandes).getByText('OpenAPI')).toBeInTheDocument()
    // Les compteurs non nuls, sur une ligne en pied de vignette (07/12/2026).
    expect(within(commandes).getByText('1 version déposée · 1 version exposée depuis raw · 3 documents')).toBeInTheDocument()
    expect(within(commandes).getByText('1 version signalée')).toBeInTheDocument()
    // La dernière version, sur la vignette (08/12/2026).
    expect(within(commandes).getByLabelText('Dernière version : v2')).toHaveTextContent('v2')
  })

  // Gael, 19/12/2026 : « une vue en liste activable par un bouton et un bouton répartir par owner ».
  it('vue en liste et répartition par propriétaire, retenues', async () => {
    window.localStorage.removeItem('ossie.contrats.layout')
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.click(screen.getByRole('button', { name: 'Liste' }))
    const table = screen.getByRole('table')
    expect(within(table).getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    expect(within(table).getByText('CTR-SOAP')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Par propriétaire' }))
    const owned = screen.getByRole('region', { name: /LIBRAIRIE/ })
    expect(within(owned).getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    const none = screen.getByRole('region', { name: 'Sans propriétaire' })
    expect(within(none).getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    // Le groupe sans propriétaire vient en dernier.
    const regions = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))
    expect(regions.at(-1)).toBe('Sans propriétaire')
    expect(JSON.parse(window.localStorage.getItem('ossie.contrats.layout') ?? '{}')).toEqual({ view: 'list', byOwner: true })
    window.localStorage.removeItem('ossie.contrats.layout')
  })

  it('filtre par format et par recherche (dans un domaine)', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.click(screen.getByRole('button', { name: 'WSDL' }))
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Tous' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }), 'commandes')
    expect(screen.getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Service SOAP' })).not.toBeInTheDocument()
  })

  it('le filtre revient après la fiche, par le fil d’Ariane (17/12/2026)', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    const box = () => screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' })
    await userEvent.type(box(), 'soap')
    await userEvent.click(screen.getByRole('button', { name: 'WSDL' }))
    await userEvent.click(screen.getByRole('link', { name: 'Service SOAP' }))
    await userEvent.click(await screen.findByRole('link', { name: 'ventes' }))
    await screen.findByRole('link', { name: 'Service SOAP' })
    expect(box()).toHaveValue('soap')
    expect(screen.getByRole('button', { name: 'WSDL' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
  })

  it('opérateurs et / ou / non dans la recherche (ticket 8e48b01c)', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    const box = screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' })
    await userEvent.type(box, 'commandes | soap')
    expect(screen.getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    await userEvent.clear(box)
    await userEvent.type(box, 'ctr & !soap')
    expect(screen.getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Service SOAP' })).not.toBeInTheDocument()
  })

  it('recherche par propriétaire (17/12/2026)', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }), 'librairie')
    expect(screen.getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
  })

  it('racine filtrée : arborescence des domaines et des contrats qui correspondent', async () => {
    setup()
    await screen.findByRole('link', { name: 'Ventes' })
    await userEvent.click(screen.getByRole('button', { name: 'GraphQL' }))
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Articles' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Tous' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }), 'soap')
    expect(screen.getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Articles' })).not.toBeInTheDocument()
    // Le domaine en en-tête, ses contrats correspondants dessous ; l'autre domaine disparaît.
    expect(within(screen.getByRole('region', { name: 'Ventes' })).getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Catalogue' })).not.toBeInTheDocument()
    // Le libellé d'un domaine correspond : le domaine et ses contrats.
    await userEvent.clear(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }), 'catal')
    expect(within(screen.getByRole('region', { name: 'Catalogue' })).getByRole('link', { name: 'Articles' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ventes' })).not.toBeInTheDocument()
    // Recherche vidée : retour aux vignettes de domaines.
    await userEvent.clear(screen.getByRole('searchbox', { name: 'Rechercher un contrat (nom, clé, propriétaire)' }))
    expect(screen.getByRole('link', { name: 'Ventes' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Articles' })).not.toBeInTheDocument()
  })

  it('créer un contrat dans le domaine ouvert : clé proposée depuis le nom, format choisi', async () => {
    const calls = setup({ at: '/contrats/domaines/ventes-en-ligne' })
    // Le premier est celui du haut à droite ; la vignette en fin de grille est le second.
    await userEvent.click((await screen.findAllByRole('button', { name: '+ Nouveau contrat' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau contrat' })
    // Le domaine est celui qu'on a ouvert (07/12/2026) : plus à saisir.
    expect(within(dialog).queryByLabelText('Domaine')).not.toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'API Facturation')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('CTR-API-FACTURATION')
    await userEvent.selectOptions(within(dialog).getByLabelText('Format'), 'wsdl')
    const create = within(dialog).getByRole('button', { name: 'Créer le contrat' })
    await userEvent.click(create)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(JSON.parse(post.body!)).toEqual({
      key: 'CTR-API-FACTURATION',
      name: 'API Facturation',
      format: 'wsdl',
      domain: 'ventes-en-ligne',
    })
  })

  it('créer un contrat au format Avro (ticket a4aa2865)', async () => {
    const calls = setup({ at: '/contrats/domaines/evenements' })
    // Le premier est celui du haut à droite ; la vignette en fin de grille est le second.
    await userEvent.click((await screen.findAllByRole('button', { name: '+ Nouveau contrat' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau contrat' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Évènements commandes')
    const format = within(dialog).getByLabelText('Format')
    expect(within(format).getByRole('option', { name: 'Avro' })).toBeInTheDocument()
    await userEvent.selectOptions(format, 'avro')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le contrat' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(JSON.parse(post.body!)).toMatchObject({ name: 'Évènements commandes', format: 'avro', domain: 'evenements' })
  })

  it('filtre « Messages (MOM) » et technologie sur la vignette (ticket 49e90b62)', async () => {
    const mom = summary('CTR-BOUTIQUE', 'Boutique en ligne', 'messages', { versions_deposited: 0, versions_written: 1, technology: 'kafka' })
    setup({ at: '/contrats/domaines/ventes', extra: [mom] })
    await screen.findByRole('link', { name: 'Boutique en ligne' })
    expect(within(card('Boutique en ligne')).getByText('Messages (MOM)')).toBeInTheDocument()
    expect(within(card('Boutique en ligne')).getByText('Kafka')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Messages (MOM)' }))
    expect(screen.getByRole('link', { name: 'Boutique en ligne' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Service SOAP' })).not.toBeInTheDocument()
  })

  it('créer un contrat au format Messages (MOM) (ticket 49e90b62)', async () => {
    const calls = setup({ at: '/contrats/domaines/ventes' })
    await userEvent.click((await screen.findAllByRole('button', { name: '+ Nouveau contrat' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau contrat' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Boutique en ligne')
    await userEvent.selectOptions(within(dialog).getByLabelText('Format'), 'Messages (MOM)')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le contrat' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(JSON.parse(post.body!)).toMatchObject({ name: 'Boutique en ligne', format: 'messages', domain: 'ventes' })
  })

  it('créer un contrat au format Fichiers (ticket c568a195)', async () => {
    const calls = setup({ at: '/contrats/domaines/ventes' })
    // Le premier est celui du haut à droite ; la vignette en fin de grille est le second.
    await userEvent.click((await screen.findAllByRole('button', { name: '+ Nouveau contrat' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau contrat' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Contrat de test')
    await userEvent.selectOptions(within(dialog).getByLabelText('Format'), 'Fichiers')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le contrat' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(JSON.parse(post.body!)).toMatchObject({ name: 'Contrat de test', format: 'fichiers', domain: 'ventes' })
  })

  describe('droits de l’espace courant (ticket 86c29891)', () => {
    const READ = ['contrats:read']
    const UNION = ['contrats:read', 'contrats:write']

    it('écrire ailleurs ne donne pas « + Nouveau contrat » ici', async () => {
      // Contributrice sur un autre espace (union de la session), lectrice sur celui-ci.
      SPACE.union = UNION
      SPACE.caps = READ
      setup({ capabilities: ['contrats:read'], at: '/contrats/domaines/ventes' })
      await screen.findByRole('link', { name: 'API Commandes' })
      expect(screen.queryByRole('button', { name: '+ Nouveau contrat' })).not.toBeInTheDocument()
    })

    it('écrire ici donne « + Nouveau contrat »', async () => {
      SPACE.union = UNION
      SPACE.caps = UNION
      setup({ capabilities: ['contrats:read'], at: '/contrats/domaines/ventes' })
      expect(await screen.findAllByRole('button', { name: '+ Nouveau contrat' })).toHaveLength(2)
    })
  })

  it('sans « Contrats : modifier », pas de création', async () => {
    setup({ capabilities: ['contrats:read'], at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    expect(screen.queryByRole('button', { name: '+ Nouveau contrat' })).not.toBeInTheDocument()
  })

  it('menu « … » : afficher la dernière version ouvre la fiche sur elle (17/12/2026)', async () => {
    const calls = setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.click(within(card('API Commandes')).getByRole('button', { name: 'Actions sur «\u00a0API Commandes\u00a0»' }))
    const menu = screen.getByRole('menu', { name: 'Actions sur «\u00a0API Commandes\u00a0»' })
    expect(within(menu).getAllByRole('menuitem').map((i) => i.textContent)).toEqual([
      'Afficher la dernière version',
      'Supprimer le contrat',
    ])
    await userEvent.click(within(menu).getByRole('menuitem', { name: 'Afficher la dernière version' }))
    expect(await screen.findByRole('region', { name: 'Version v2' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'GET' && c.path === `${BASE}/CTR-COMMANDES/versions/v2`)).toBe(true)
  })

  it('menu « … » : Échap ou un clic ailleurs le referment', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    const button = within(card('API Commandes')).getByRole('button', { name: 'Actions sur «\u00a0API Commandes\u00a0»' })
    await userEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    await userEvent.click(button)
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('menu « … » : supprimer après confirmation ; la vignette disparaît', async () => {
    const calls = setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.click(within(card('API Commandes')).getByRole('button', { name: 'Actions sur «\u00a0API Commandes\u00a0»' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Supprimer le contrat' }))
    const confirm = screen.getByRole('group', { name: 'Actions sur «\u00a0API Commandes\u00a0»' })
    expect(within(confirm).getByText(/Supprimer « API Commandes » et ses fichiers déposés/)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Supprimer le contrat' }))
    await waitFor(() => expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument())
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([`${BASE}/CTR-COMMANDES`])
    // Les autres contrats du domaine restent.
    expect(screen.getByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
  })

  it('menu « … » sans « Contrats : modifier » : pas de suppression ; pas de menu sans version', async () => {
    setup({ capabilities: ['contrats:read'], at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    await userEvent.click(within(card('API Commandes')).getByRole('button', { name: 'Actions sur «\u00a0API Commandes\u00a0»' }))
    expect(screen.getAllByRole('menuitem').map((i) => i.textContent)).toEqual(['Afficher la dernière version'])
    expect(within(card('Service SOAP')).queryByRole('button', { name: /Actions sur/ })).not.toBeInTheDocument()
  })

  it('clé proposée', () => {
    expect(suggestedContratKey('Écritures comptables')).toBe('CTR-ECRITURES-COMPTABLES')
    expect(suggestedContratKey('  ')).toBe('')
  })

  it('clé proposée : règle unique des slugs (bug e5f34151)', () => {
    expect(suggestedContratKey('Cœur')).toBe('CTR-COEUR')
    expect(suggestedContratKey('Cœur de métier')).toBe('CTR-COEUR-DE-METIER')
    expect(suggestedContratKey('Ex æquo')).toBe('CTR-EX-AEQUO')
    // L'apostrophe, droite ou typographique, sépare.
    expect(suggestedContratKey("Main d'œuvre")).toBe('CTR-MAIN-D-OEUVRE')
    expect(suggestedContratKey('Main d’œuvre')).toBe('CTR-MAIN-D-OEUVRE')
    // Nom vide ou sans caractère exploitable : pas de clé, pas de préfixe seul.
    expect(suggestedContratKey('')).toBe('')
    expect(suggestedContratKey('???')).toBe('')
    expect(suggestedContratKey('’’')).toBe('')
    // Le nom est coupé à la longueur d'un slug, le préfixe s'y ajoute.
    expect(suggestedContratKey('a'.repeat(200))).toBe(`CTR-${'A'.repeat(64)}`)
  })
})

describe('Espace Contrats — fiche (ticket 872a2cd7)', () => {
  it('versions avec leur origine ; une version marquée disparue est signalée', async () => {
    setup({ at: '/contrats/CTR-COMMANDES' })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const versions = screen.getByRole('region', { name: 'Versions' })
    const v2 = within(versions).getByText('v2').closest('tr') as HTMLElement
    expect(v2).toHaveTextContent('depot-commandes')
    expect(v2).toHaveTextContent('api/v2/openapi.yaml')
    expect(v2).toHaveTextContent('a disparu de raw')
    // Plus de bouton « Afficher » : la ligne s'ouvre au clic, sauf une version disparue.
    expect(within(versions).queryByRole('button', { name: 'Afficher' })).toBeNull()
    expect(v2).not.toHaveClass('row-clickable')
    const v1 = within(versions).getByText('v1').closest('tr') as HTMLElement
    expect(within(v1).getByRole('link', { name: 'Télécharger' })).toHaveAttribute('href', `${BASE}/CTR-COMMANDES/versions/v1/telecharger`)
    expect(v1).toHaveClass('row-clickable')
    // Un clic sur Télécharger ne fait que télécharger.
    within(v1).getByRole('link', { name: 'Télécharger' }).addEventListener('click', (e) => e.preventDefault())
    await userEvent.click(within(v1).getByRole('link', { name: 'Télécharger' }))
    expect(screen.queryByRole('region', { name: 'Version v1' })).toBeNull()
    v1.focus()
    await userEvent.keyboard('{Enter}')
    expect(v1).toHaveAttribute('aria-expanded', 'true')
    const shown = await screen.findByRole('region', { name: 'Version v1' })
    // La version ouverte se télécharge aussi depuis sa vue.
    expect(await within(shown).findByRole('link', { name: 'Télécharger' })).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/versions/v1/telecharger`,
    )
  })

  it('en vue « Publiée » choisie page ouverte, « Télécharger » demande la version publiée (ticket E4)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const versions = screen.getByRole('region', { name: 'Versions' })
    const v1 = within(versions).getByText('v1').closest('tr') as HTMLElement
    writeDraftView('b1', 'published')
    await userEvent.click(within(v1).getByRole('link', { name: 'Télécharger' }))
    await waitFor(() =>
      expect(calls.map((c) => c.path)).toContain(`${BASE}/CTR-COMMANDES/versions/v1/telecharger?view=published`),
    )
    expect(calls.map((c) => c.path)).not.toContain(`${BASE}/CTR-COMMANDES/versions/v1/telecharger`)
    window.localStorage.clear()
  })

  it('déposer une version : analyse, nom proposé, dépôt', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Déposer une version' }))
    const dialog = screen.getByRole('dialog', { name: 'Déposer une version' })
    const file = new File(['openapi: 3.0.0\n'], 'openapi.yaml', { type: 'text/yaml' })
    fireEvent.change(within(dialog).getByLabelText('Fichier'), { target: { files: [file] } })
    expect(await within(dialog).findByText(/Contrat OpenAPI reconnu/)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('v3')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Déposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/CTR-COMMANDES/versions/v3`)
    expect(JSON.parse(put.body!)).toEqual({ filename: 'openapi.yaml', content: 'openapi: 3.0.0\n', replace: false })
  })

  it('choisir une version dans les raws : recherche par mots-clés du format, nom proposé, exposition', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Choisir dans les raws' }))
    const dialog = screen.getByRole('dialog', { name: 'Choisir un contrat dans les raws' })
    expect(within(dialog).getByRole('button', { name: 'Ajouter la version' })).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText(/Rechercher par mots-clés/), 'acme')
    await userEvent.click(await within(dialog).findByRole('option', { name: /Acme bookshop reader feedback API · 0.3/ }))
    const search = new URL(calls.find((c) => c.path.includes('/raw-explorer/search'))!.path, 'http://t')
    expect(search.searchParams.get('family')).toBe('openapi')
    expect(await within(dialog).findByDisplayValue('v0-3')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter la version' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/exposer`)).toBe(true))
    const post = calls.find((c) => c.path === `${BASE}/exposer`)!
    expect(JSON.parse(post.body!)).toEqual({
      key: 'CTR-COMMANDES',
      name: '',
      create: false,
      version: 'v0-3',
      source: 'shop-backend',
      path: 'docs/specs/openapi_acme_v0.3.yaml',
    })
  })

  it('un fichier d’un autre format est refusé avec le message', async () => {
    setup({
      at: '/contrats/CTR-COMMANDES',
      analysis: {
        ...ANALYSIS_OK,
        valid: false,
        detected_format: 'wsdl',
        error: { code: 'contract_version_format_mismatch', detail: 'wsdl' },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Déposer une version' }))
    const dialog = screen.getByRole('dialog', { name: 'Déposer une version' })
    const file = new File(['<definitions/>'], 'service.wsdl', { type: 'text/xml' })
    fireEvent.change(within(dialog).getByLabelText('Fichier'), { target: { files: [file] } })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('pas du format du contrat')
    expect(within(dialog).getByRole('button', { name: 'Déposer' })).toBeDisabled()
  })

  it('documents : rédigé (Rédiger) et marqué depuis raw (lecture seule)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const documents = screen.getByRole('region', { name: 'Documents' })
    const readme = within(documents).getByText('readme').closest('tr') as HTMLElement
    await userEvent.click(readme)
    const shown = await screen.findByRole('region', { name: 'README du dépôt' })
    expect(within(shown).getByText('Lecture seule (depuis raw)')).toBeInTheDocument()
    // Le document se télécharge en Markdown, sous sa clé.
    const created: Blob[] = []
    URL.createObjectURL = vi.fn((blob: Blob) => {
      created.push(blob)
      return 'blob:readme'
    })
    URL.revokeObjectURL = vi.fn()
    await userEvent.click(await within(shown).findByRole('button', { name: 'Télécharger' }))
    expect(await created[0]?.text()).toBe('# Dépôt\n')
    // Et en PDF, mis en pages par le serveur (Gael, 24/12/2026).
    expect(within(shown).getByRole('link', { name: 'Télécharger le document README du dépôt en PDF' })).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/documents/readme/pdf`,
    )
    expect(within(shown).queryByRole('button', { name: 'Rédiger' })).not.toBeInTheDocument()

    const auth = within(documents).getByText('authentification').closest('tr') as HTMLElement
    await userEvent.click(auth)
    const written = await screen.findByRole('region', { name: 'Authentification' })
    await userEvent.click(within(written).getByRole('button', { name: 'Rédiger' }))
    const editor = await screen.findByLabelText('éditeur Authentification')
    await userEvent.type(editor, 'Un jeton est requis.')
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Authentification' })).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/texte'))).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/texte'))!
    expect(JSON.parse(put.body!)).toEqual({ text: 'Un jeton est requis.' })
  })

  it('enregistrement refusé : le message est dans la fenêtre, qui garde le texte (ticket C12)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES?document=authentification', failWrites: 1 })
    const written = await screen.findByRole('region', { name: 'Authentification' })
    await userEvent.click(within(written).getByRole('button', { name: 'Rédiger' }))
    const editor = await screen.findByLabelText('éditeur Authentification')
    await userEvent.type(editor, 'Un jeton est requis.')
    const dialog = screen.getByRole('dialog', { name: 'Authentification' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).not.toBeEmptyDOMElement()
    expect(screen.getByRole('dialog', { name: 'Authentification' })).toBeInTheDocument()
    expect(screen.getByLabelText('éditeur Authentification')).toHaveValue('Un jeton est requis.')
    // Un second essai renvoie le texte ; réussi, la fenêtre se ferme et le message disparaît.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Authentification' })).toBeNull())
    expect(calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/texte')).map((c) => JSON.parse(c.body!))).toEqual([
      { text: 'Un jeton est requis.' },
      { text: 'Un jeton est requis.' },
    ])
    expect(within(written).queryByRole('alert')).toBeNull()
  })

  it('fermer la fenêtre de rédaction : confirmation si le texte a changé (ticket C12)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    const written = await screen.findByRole('region', { name: 'Authentification' })
    // Texte non modifié : Annuler ferme tout de suite.
    await userEvent.click(within(written).getByRole('button', { name: 'Rédiger' }))
    await screen.findByLabelText('éditeur Authentification')
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Authentification' })).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()

    await userEvent.click(within(written).getByRole('button', { name: 'Rédiger' }))
    await userEvent.type(await screen.findByLabelText('éditeur Authentification'), 'Brouillon long.')
    // La garde de sortie retient aussi la fermeture de l'onglet du navigateur.
    const leaving = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(leaving)
    expect(leaving.defaultPrevented).toBe(true)
    for (const name of ['Fermer', 'Annuler']) {
      await userEvent.click(within(screen.getByRole('dialog', { name: 'Authentification' })).getByRole('button', { name }))
      const confirm = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
      await userEvent.click(within(confirm).getByRole('button', { name: 'Rester' }))
      expect(screen.getByLabelText('éditeur Authentification')).toHaveValue('Brouillon long.')
    }
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Authentification' })).getByRole('button', { name: 'Fermer' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/texte'))).toBe(false)

    // « Enregistrer et quitter » enregistre le texte, puis ferme.
    await userEvent.click(within(written).getByRole('button', { name: 'Rédiger' }))
    await userEvent.type(await screen.findByLabelText('éditeur Authentification'), 'Texte gardé.')
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Authentification' })).getByRole('button', { name: 'Annuler' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/texte'))!
    expect(JSON.parse(put.body!)).toEqual({ text: 'Texte gardé.' })
  })

  it('`?document=<clé>` ouvre ce document (« Employé dans » d’une définition, ticket c56a976a)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    const written = await screen.findByRole('region', { name: 'Authentification' })
    expect(within(written).getByRole('button', { name: 'Rédiger' })).toBeInTheDocument()
    expect(contratDocumentPath('CTR-COMMANDES', 'authentification')).toBe('/contrats/CTR-COMMANDES?document=authentification')
  })

  it('un lien vers un autre document du contrat ouvert l’affiche (ticket G6)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    await screen.findByRole('region', { name: 'Authentification' })
    follow(contratDocumentPath('CTR-COMMANDES', 'readme'))
    expect(await screen.findByRole('region', { name: 'README du dépôt' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Authentification' })).toBeNull()
    // « Précédent » du navigateur : la page suit l'adresse.
    follow(-1)
    expect(await screen.findByRole('region', { name: 'Authentification' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'README du dépôt' })).toBeNull()
  })

  it('un lien vers une autre version du contrat ouvert l’ouvre et l’amène à l’écran (ticket G6)', async () => {
    const scrolled: string[] = []
    Element.prototype.scrollIntoView = vi.fn(function (this: Element) {
      scrolled.push(this.getAttribute('aria-label') ?? '')
    })
    setup({ at: '/contrats/CTR-COMMANDES?version=v1' })
    await screen.findByRole('region', { name: 'Version v1' })
    follow('/contrats/CTR-COMMANDES?version=v2')
    expect(await screen.findByRole('region', { name: 'Version v2' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Version v1' })).toBeNull()
    await waitFor(() => expect(scrolled).toEqual(['Version v1', 'Version v2']))
  })

  it('un document choisi dans la liste reste affiché après une relecture (ticket G6)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    await screen.findByRole('region', { name: 'Authentification' })
    const documents = screen.getByRole('region', { name: 'Documents' })
    await userEvent.click(within(documents).getByText('readme').closest('tr') as HTMLElement)
    await screen.findByRole('region', { name: 'README du dépôt' })
    await act(() => probe.client!.invalidateQueries())
    expect(screen.getByRole('region', { name: 'README du dépôt' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Authentification' })).toBeNull()
  })

  it('le même lien suivi une seconde fois rouvre le document masqué à la main (ticket G6)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    await screen.findByRole('region', { name: 'Authentification' })
    const documents = screen.getByRole('region', { name: 'Documents' })
    // Un second clic sur la ligne affichée masque le document.
    await userEvent.click(within(documents).getByText('authentification').closest('tr') as HTMLElement)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Authentification' })).toBeNull())
    follow(contratDocumentPath('CTR-COMMANDES', 'authentification'))
    expect(await screen.findByRole('region', { name: 'Authentification' })).toBeInTheDocument()
  })

  it('un lien vers un document qui n’existe pas : la page le dit, sans exception (ticket G6)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=authentification' })
    await screen.findByRole('region', { name: 'Authentification' })
    follow(contratDocumentPath('CTR-COMMANDES', 'inconnu'))
    const missing = await screen.findByRole('region', { name: 'inconnu' })
    expect(await within(missing).findByText('Document « inconnu » introuvable.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'API Commandes' })).toBeInTheDocument()
  })

  it('le message « dépasse 10 Mo » d’un document ne suit pas sous le document suivant, ni au retour (ticket E8)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=tarifs' })
    const shown = await screen.findByRole('region', { name: 'Grille des tarifs' })
    const big = new File(['x'], 'catalogue.zip')
    Object.defineProperty(big, 'size', { value: 12 * 1024 * 1024 })
    fireEvent.change(within(shown).getByLabelText('Fichier'), { target: { files: [big] } })
    const message = 'Le fichier « catalogue.zip » dépasse 10 Mo : il ne peut pas être joint.'
    expect(await within(shown).findByText(message)).toBeInTheDocument()
    const documents = screen.getByRole('region', { name: 'Documents' })
    await userEvent.click(within(documents).getByText('authentification').closest('tr') as HTMLElement)
    await screen.findByRole('region', { name: 'Authentification' })
    expect(screen.queryByText(message)).toBeNull()
    await userEvent.click(within(documents).getByText('tarifs').closest('tr') as HTMLElement)
    expect(await screen.findByRole('region', { name: 'Grille des tarifs' })).toBeInTheDocument()
    expect(screen.queryByText(message)).toBeNull()
  })

  it('le refus du serveur sur un remplacement de fichier reste sur son document seulement (ticket E8)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES?document=tarifs', refuseAttachment: true })
    const shown = await screen.findByRole('region', { name: 'Grille des tarifs' })
    fireEvent.change(within(shown).getByLabelText('Fichier'), { target: { files: [new File(['a;b\n'], 'tarifs 2028.csv')] } })
    const refused = 'Le fichier dépasse 10 Mo : il ne peut pas être joint au contrat.'
    // Tant que la personne est sur le document, le refus reste visible.
    expect(await within(shown).findByText(refused)).toBeInTheDocument()
    const documents = screen.getByRole('region', { name: 'Documents' })
    await userEvent.click(within(documents).getByText('authentification').closest('tr') as HTMLElement)
    await screen.findByRole('region', { name: 'Authentification' })
    expect(screen.queryByText(refused)).toBeNull()
  })

  it('ajouter un document : clé, sujet, version facultative', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un document' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un document' })
    await userEvent.type(within(dialog).getByLabelText('Clé'), 'quotas')
    await userEvent.type(within(dialog).getByLabelText('Sujet'), 'Limites d’appel')
    await userEvent.selectOptions(within(dialog).getByLabelText('Version concernée'), 'v1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter un document' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/documents'))).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/documents'))!
    expect(JSON.parse(post.body!)).toEqual({ key: 'quotas', subject: 'Limites d’appel', version: 'v1' })
  })

  it('un fichier joint : téléchargé tel quel, remplacé, sans PDF ni Rédiger (Gael, 24/12/2026)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const documents = screen.getByRole('region', { name: 'Documents' })
    const row = within(documents).getByText('tarifs').closest('tr') as HTMLElement
    expect(within(row).getByText('tarifs 2027.csv')).toBeInTheDocument()
    await userEvent.click(row)
    const shown = await screen.findByRole('region', { name: 'Grille des tarifs' })
    expect(await within(shown).findByText('tarifs 2027.csv · 2 Ko')).toBeInTheDocument()
    expect(within(shown).getByText('Fichier joint')).toBeInTheDocument()
    expect(within(shown).getByRole('link', { name: 'Télécharger le fichier tarifs 2027.csv' })).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/documents/tarifs/fichier`,
    )
    expect(within(shown).queryByRole('link', { name: /en PDF/ })).not.toBeInTheDocument()
    expect(within(shown).queryByRole('button', { name: 'Rédiger' })).not.toBeInTheDocument()
    expect(within(shown).queryByText('Lecture seule (depuis raw)')).not.toBeInTheDocument()

    // Plus de 10 Mo : refusé avant l'envoi.
    const input = within(shown).getByLabelText('Fichier')
    const big = new File(['x'], 'enorme.bin')
    Object.defineProperty(big, 'size', { value: 10 * 1024 * 1024 + 1 })
    fireEvent.change(input, { target: { files: [big] } })
    expect(await within(shown).findByText('Le fichier « enorme.bin » dépasse 10 Mo : il ne peut pas être joint.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/fichier'))).toBe(false)

    // Remplacer : le nouveau fichier part en multipart, sous son nom.
    fireEvent.change(input, { target: { files: [new File(['titre;prix\n'], 'tarifs 2028.csv')] } })
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/documents/tarifs/fichier'))).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/fichier'))!
    const form = put.body as unknown as FormData
    expect((form.get('file') as File).name).toBe('tarifs 2028.csv')
  })

  it('joindre un fichier : nature « Fichier joint », sujet proposé depuis le nom', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un document' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un document' })
    const add = within(dialog).getByRole('button', { name: 'Ajouter un document' })
    await userEvent.click(within(dialog).getByLabelText('Fichier joint'))
    await userEvent.type(within(dialog).getByLabelText('Clé'), 'catalogue')
    // Sans fichier, rien ne part.
    expect(add).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Fichier'), {
      target: { files: [new File(['%PDF-1.4'], 'Catalogue imprimable.pdf', { type: 'application/pdf' })] },
    })
    expect(within(dialog).getByLabelText('Sujet')).toHaveValue('Catalogue imprimable')
    await userEvent.click(add)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/fichiers-joints'))).toBe(true))
    const form = calls.find((c) => c.path.endsWith('/fichiers-joints'))!.body as unknown as FormData
    expect([form.get('document'), form.get('subject'), form.get('version')]).toEqual(['catalogue', 'Catalogue imprimable', ''])
    expect((form.get('file') as File).name).toBe('Catalogue imprimable.pdf')
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/documents'))).toBe(false)
  })

  it('un fichier choisi puis « Document rédigé », puis « Fichier joint » : le champ vide n’envoie rien (ticket E8)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un document' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un document' })
    const add = within(dialog).getByRole('button', { name: 'Ajouter un document' })
    await userEvent.click(within(dialog).getByLabelText('Fichier joint'))
    await userEvent.type(within(dialog).getByLabelText('Clé'), 'tarifs-2026')
    fireEvent.change(within(dialog).getByLabelText('Fichier'), {
      target: { files: [new File(['%PDF-1.4'], 'tarifs-2026.pdf', { type: 'application/pdf' })] },
    })
    await userEvent.click(within(dialog).getByLabelText('Document rédigé'))
    await userEvent.click(within(dialog).getByLabelText('Fichier joint'))
    expect(within(dialog).getByLabelText('Fichier')).toHaveValue('')
    expect(add).toBeDisabled()
    await userEvent.click(add)
    expect(calls.some((c) => c.method === 'POST' && (c.path.endsWith('/fichiers-joints') || c.path.endsWith('/documents')))).toBe(false)
  })

  it('un fichier choisi puis « Document rédigé » : un document rédigé est créé, sans fichier (ticket E8)', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter un document' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un document' })
    await userEvent.click(within(dialog).getByLabelText('Fichier joint'))
    await userEvent.type(within(dialog).getByLabelText('Clé'), 'tarifs-2026')
    fireEvent.change(within(dialog).getByLabelText('Fichier'), {
      target: { files: [new File(['%PDF-1.4'], 'tarifs-2026.pdf', { type: 'application/pdf' })] },
    })
    await userEvent.click(within(dialog).getByLabelText('Document rédigé'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter un document' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/documents'))).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/documents'))!
    expect(JSON.parse(post.body!)).toEqual({ key: 'tarifs-2026', subject: 'tarifs-2026', version: '' })
    expect(calls.some((c) => c.path.endsWith('/fichiers-joints'))).toBe(false)
  })

  it('liste les flux qui citent le contrat ; une référence cassée est signalée (ticket 38b57b11)', async () => {
    setup({ at: '/contrats/CTR-COMMANDES' })
    const flows = await screen.findByRole('region', { name: 'Objets de la cartographie qui l’utilisent' })
    expect(within(flows).getByRole('link', { name: 'Envoie la commande' })).toHaveAttribute(
      'href',
      '/cartographie/objets/flux/REL-ENVOIE',
    )
    expect(within(flows).getByText(/n’existe dans aucune version du contrat/)).toBeInTheDocument()
  })

  it('un contrat de fichiers : chaque flux nomme le fichier cité ; un fichier disparu est signalé (ticket 9d0054a7)', async () => {
    setup({ at: '/contrats/CTR-FICHIERS' })
    const flows = await screen.findByRole('region', { name: 'Objets de la cartographie qui l’utilisent' })
    const transporte = within(flows).getByRole('link', { name: 'Transporte le fichier' }).closest('li') as HTMLElement
    expect(within(transporte).getByText('FICHIER_B')).toBeInTheDocument()
    expect(within(flows).getByText(/le fichier « fichier-z » n’existe dans aucune version du contrat/)).toBeInTheDocument()
  })

  // Contrat OpenAPI diffusable (ticket 4fe25600) : un lien « PDF » par version lisible, pour
  // toute personne qui lit le contrat ; aucun pour une version signalée ou indisponible.
  it('un lien PDF par version lisible quand le format a son rendu', async () => {
    setup({ at: '/contrats/CTR-COMMANDES', capabilities: ['contrats:read'], shareable: true })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const versions = screen.getByRole('region', { name: 'Versions' })
    expect(within(versions).getByRole('link', { name: 'Télécharger le PDF de la version v1' })).toHaveAttribute(
      'href',
      `${BASE}/CTR-COMMANDES/versions/v1/pdf`,
    )
    expect(within(versions).queryByRole('link', { name: 'Télécharger le PDF de la version v2' })).toBeNull()
  })

  it('sans rendu pour le format : aucun lien PDF', async () => {
    setup({ at: '/contrats/CTR-COMMANDES', shareable: false })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const versions = screen.getByRole('region', { name: 'Versions' })
    expect(within(versions).queryByRole('link', { name: /PDF/ })).toBeNull()
  })

  it('sans « Contrats : modifier » : lecture seule', async () => {
    setup({ at: '/contrats/CTR-COMMANDES', capabilities: ['contrats:read'] })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    expect(screen.queryByRole('button', { name: 'Déposer une version' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter un document' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer le contrat' })).not.toBeInTheDocument()
  })
})

// Domaines des contrats (Gael, 07/12/2026) : propres aux contrats, obligatoires, affichés
// sur la vignette et la fiche, filtrés en pastilles, changés depuis la fiche avec confirmation.
describe('Espace Contrats — domaines (07/12/2026)', () => {
  it('racine : les domaines en vignettes ; on entre dans un domaine et on y retrouve ses contrats', async () => {
    setup()
    const ventes = await screen.findByRole('link', { name: 'Ventes' })
    expect(card('Ventes')).toHaveTextContent('2 contrats')
    expect(card('Catalogue')).toHaveTextContent('1 contrat')
    // Pas de contrat ni de « + Nouveau contrat » à la racine.
    expect(screen.queryByRole('link', { name: 'Articles' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouveau contrat' })).not.toBeInTheDocument()
    await userEvent.click(ventes)
    expect(await screen.findByRole('heading', { level: 1, name: 'Ventes' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Articles' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: '+ Nouveau contrat' })).toHaveLength(2)
  })

  it('« + Nouveau domaine » en haut à droite : libellé, slug, puis le domaine s’ouvre', async () => {
    const calls = setup()
    await userEvent.click(await screen.findByRole('button', { name: '+ Nouveau domaine' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau domaine' })
    await userEvent.type(within(dialog).getByLabelText('Libellé du domaine'), 'Paiement client')
    expect(within(dialog).getByText(/Domaine « paiement-client »/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le domaine' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/domaines`)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.path === `${BASE}/domaines`)!.body!)).toEqual({ label: 'Paiement client' })
    expect(await screen.findByRole('heading', { level: 1, name: 'paiement-client' })).toBeInTheDocument()
  })

  it('un domaine vide se supprime après confirmation, puis retour à la liste des domaines (15/12/2026)', async () => {
    const calls = setup({ at: '/contrats/domaines/papeterie', emptyDomains: [{ slug: 'papeterie', label: 'Papeterie' }] })
    await screen.findByRole('heading', { level: 1, name: 'Papeterie' })
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    // Rien ne part avant la confirmation.
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(screen.getByText('Supprimer ce domaine vide et ses liens ?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/domaines/papeterie`)).toBe(true))
    expect(await screen.findByRole('heading', { level: 1, name: 'Contrats' })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Papeterie' })).not.toBeInTheDocument())
    expect(screen.getByRole('link', { name: 'Ventes' })).toBeInTheDocument()
  })

  it('confirmation annulable ; refus du serveur affiché, le domaine reste ouvert', async () => {
    const calls = setup({ at: '/contrats/domaines/papeterie', emptyDomains: [{ slug: 'papeterie', label: 'Papeterie' }], refuseDelete: true })
    await screen.findByRole('heading', { level: 1, name: 'Papeterie' })
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByText('Supprimer ce domaine vide et ses liens ?')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    expect(await screen.findByText(/Le domaine « papeterie » contient encore des contrats/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Papeterie' })).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
  })

  it('pas de « Supprimer le domaine » pour un domaine qui range des contrats', async () => {
    setup({ at: '/contrats/domaines/ventes' })
    await screen.findByRole('link', { name: 'API Commandes' })
    expect(screen.queryByRole('button', { name: 'Supprimer le domaine' })).not.toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : un domaine vide ne se supprime pas', async () => {
    setup({ at: '/contrats/domaines/papeterie', emptyDomains: [{ slug: 'papeterie', label: 'Papeterie' }], capabilities: ['contrats:read'] })
    await screen.findByRole('heading', { level: 1, name: 'Papeterie' })
    await screen.findByText('0 contrat')
    expect(screen.queryByRole('button', { name: 'Supprimer le domaine' })).not.toBeInTheDocument()
  })

  it('fiche : le domaine en liste déroulante, changé à l’enregistrement ; l’ancien domaine ne le liste plus', async () => {
    const calls = setup({ at: '/contrats/CTR-COMMANDES' })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const section = screen.getByRole('region', { name: 'Domaine' })
    const select = within(section).getByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Catalogue', 'Ventes']))
    expect(select).toHaveValue('ventes')
    await userEvent.selectOptions(select, 'catalogue')
    // Rien ne part à la sélection : à l'enregistrement seulement.
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await userEvent.click(within(section).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/domaine'))).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({ domain: 'catalogue' })
    await waitFor(() => expect(within(section).queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument())
    // Retour à l'ancien domaine : le contrat n'y est plus ; il est dans le nouveau.
    await userEvent.click(screen.getByRole('link', { name: 'Contrats' }))
    await userEvent.click(await screen.findByRole('link', { name: 'Ventes' }))
    expect(await screen.findByRole('link', { name: 'Service SOAP' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'API Commandes' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Contrats' }))
    await userEvent.click(await screen.findByRole('link', { name: 'Catalogue' }))
    expect(await screen.findByRole('link', { name: 'API Commandes' })).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : domaine affiché, pas de changement', async () => {
    setup({ at: '/contrats/CTR-COMMANDES', capabilities: ['contrats:read'] })
    await screen.findByRole('heading', { level: 1, name: 'API Commandes' })
    const section = screen.getByRole('region', { name: 'Domaine' })
    expect(within(section).getByRole('combobox', { name: 'Domaine' })).toBeDisabled()
    expect(within(section).queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })
})
