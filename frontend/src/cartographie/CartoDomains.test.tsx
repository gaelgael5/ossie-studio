import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { Toaster } from '../components/Toast'
import { DomainChip, useCanPlace } from './PlaceInDomain'
import { useSession } from '../hooks'
import { useKindRightsReady } from '../kindRights'

// Domaines de la cartographie (epic f2143af8) : présentation par domaine des onglets Diagrammes,
// Séquences, Processus et Décisions (ticket c3980ec3), et rangement d'un élément depuis sa
// vignette et depuis la pastille de son écran (ticket 6de133fd). Un faux serveur garde les
// domaines et les rangements : un rangement se voit dans les listes relues.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const DATES = { created_at: '2026-12-01T10:00:00+00:00', created_by: 'camille.d', updated_at: '2026-12-02T10:00:00+00:00', updated_by: 'camille.d' }
const ATTACHED = { key: 'OBJ-X', ref: 't/OBJ-X', name: 'Objet X', exists: true }

function model(slug: string, name: string) {
  return {
    slug,
    id: `MOD-${slug.toUpperCase()}`,
    name,
    description: '',
    path: `cartographie/modeles/${slug}.modele.yaml`,
    graphic: `cartographie/modeles/${slug}.graphique.yaml`,
    rules: 'cartographie/regles/standard.rules.yaml',
    rules_name: 'standard',
    views: [{ id: 'VUE-1', name: 'Vue', viewpoint: '' }],
    elements: 0,
    relationships: 0,
    keys: [],
    refs: [],
    unused_documents: 0,
    errors: 0,
    preview: { boxes: [], links: [] },
    dates: DATES,
    state: null,
  }
}

function sequence(key: string, name: string, attached: boolean) {
  return {
    key,
    name,
    path: `cartographie/sequences/${key.toLowerCase()}.mmd`,
    annex_path: `cartographie/sequences/${key.toLowerCase()}.extend.yaml`,
    errors: 0,
    readable: true,
    detail_of: attached ? ATTACHED : null,
    participants_linked: 0,
    messages_linked: 0,
    participants_count: 0,
    messages_count: 0,
    preview: null,
    dates: DATES,
    state: null,
  }
}

function process(key: string, name: string, pools: string[]) {
  return {
    key,
    name,
    path: `cartographie/processus/${key.toLowerCase()}.bpmn`,
    errors: 0,
    readable: true,
    detail_of: null,
    participants: 1,
    lanes: 0,
    attached: 0,
    pools,
    preview: { boxes: [], links: [] },
    dates: DATES,
    state: null,
  }
}

function decision(key: string, name: string, attached: boolean) {
  return {
    key,
    name,
    path: `cartographie/decisions/${key.toLowerCase()}.dmn`,
    errors: 0,
    readable: true,
    version: '1.3',
    detail_of: attached ? ATTACHED : null,
    decisions: 1,
    inputs: 0,
    sources: 0,
    knowledge_models: 0,
    tables: 1,
    unattached_inputs: 0,
    preview: { boxes: [], links: [] },
    dates: DATES,
    state: null,
  }
}

type Kind = 'carto_modele' | 'sequence' | 'processus' | 'decision'
interface Call {
  method: string
  path: string
  body?: string
}

interface Options {
  at?: string
  capabilities?: string[]
  kindRights?: unknown
  /** Aucun domaine dans l'espace. */
  noDomain?: boolean
  /** Le rangement est refusé (403). */
  refusePlace?: boolean
  /** Des membres que « Ventes » cite et que la vue ne trouve pas : `genre:identifiant`. */
  gone?: string[]
}

/** Le faux serveur : « Ventes » (2 modèles, 1 séquence, 1 processus, 1 décision), « Alertes »
 * (1 modèle, 1 processus), et des éléments sans domaine. */
function setup(options: Options = {}) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  const domains = options.noDomain
    ? []
    : [
        { slug: 'ventes', label: 'Ventes', description: 'Les flux du cycle de vie des commandes.' },
        { slug: 'alertes', label: 'Alertes', description: '' },
      ]
  const members = new Map<string, string>(
    options.noDomain
      ? []
      : [
          ['carto_modele:ecosysteme-boutique', 'ventes'],
          ['carto_modele:historique-commandes', 'ventes'],
          ['carto_modele:avis-client', 'alertes'],
          ['sequence:SEQ-PAIEMENT', 'ventes'],
          ['processus:PRC-PANIER', 'ventes'],
          ['processus:PRC-RELANCE', 'alertes'],
          ['decision:DMN-TARIF', 'ventes'],
        ],
  )
  const gone = [...(options.gone ?? [])]
  const models = [
    model('ecosysteme-boutique', 'Écosystème boutique'),
    model('historique-commandes', 'Historique des commandes'),
    model('avis-client', 'Avis client'),
    model('facturation', 'Facturation'),
  ]
  const sequences = [sequence('SEQ-PAIEMENT', 'Paiement de commande', true), sequence('SEQ-CONFIRMATION', 'Confirmation de commande', false)]
  const processes = [
    process('PRC-PANIER', 'Validation du panier', ['Boutique']),
    process('PRC-RELANCE', 'Relance client', ['Service client']),
    process('PRC-LIBRE', 'Processus libre', ['Boutique']),
  ]
  const decisions = [decision('DMN-TARIF', 'Tarif', true), decision('DMN-REMISE', 'Remise', false)]
  const withDomain = <T,>(type: Kind, id: (x: T) => string) => (x: T) => ({ ...x, domain: members.get(`${type}:${id(x)}`) ?? null })
  const domainList = () => ({
    domains: [...domains]
      .sort((a, b) => a.label.localeCompare(b.label))
      .map((d) => {
        const counts = { carto_modele: 0, sequence: 0, processus: 0, decision: 0 }
        for (const [k, slug] of members) if (slug === d.slug) counts[k.split(':')[0] as Kind] += 1
        return { ...d, path: `cartographie/domaines/${d.slug}.yaml`, counts }
      }),
    problems: gone.map((k) => {
      const [type, id] = k.split(':')
      return { path: 'cartographie/domaines/ventes.yaml', code: 'carto_domain_member_missing', args: { slug: 'ventes', type, id } }
    }),
  })
  const json = (status: number, body: unknown) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(body === undefined ? '' : JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body as string | undefined
      calls.push({ method, path, body })
      const req = body ? (JSON.parse(body) as Record<string, string | null>) : {}
      if (path === '/api/session') return json(200, { authenticated: true, capabilities })
      if (path === '/api/spaces/s1/kind-rights') return json(200, options.kindRights ?? {})
      if (path === `${BASE}/catalogue`) return json(200, { archimate: '3.2', layers: [], base: [], types: [], viewpoints: [] })
      if (path === `${BASE}/types`) return json(200, { readonly: false, types: [] })
      if (path === `${BASE}/objets`) return json(200, { readonly: false, objects: [] })
      if (path === `${BASE}/domaines` && method === 'GET') return json(200, domainList())
      if (path === `${BASE}/domaines` && method === 'POST') {
        if (domains.some((d) => d.slug === req.slug)) {
          return json(409, { error: 'carto_domain_slug_taken', error_args: { slug: req.slug } })
        }
        const created = { slug: String(req.slug), label: String(req.label), description: String(req.description ?? '') }
        domains.push(created)
        return json(201, { ...created, path: `cartographie/domaines/${created.slug}.yaml`, counts: {}, revision: 'draft:1' })
      }
      // Créer dans un domaine : le serveur crée et range dans la même écriture, ou refuse
      // tout (Gael, 19/12/2026).
      const created = (type: Kind, id: string, make: () => unknown) => {
        if (req.domain && options.refusePlace) return json(403, { error: 'forbidden' })
        if (req.domain) members.set(`${type}:${id}`, req.domain)
        return json(201, { ...(make() as object), revision: 'draft:4' })
      }
      if (path === `${BASE}/domaines/-/rattachement` && method === 'PUT') {
        if (options.refusePlace) return json(403, { error: 'forbidden' })
        const k = `${req.type}:${req.id}`
        if (req.domain) members.set(k, req.domain)
        else members.delete(k)
        if (!req.domain && gone.includes(k)) gone.splice(gone.indexOf(k), 1)
        return json(200, { ...domainList(), revision: 'draft:2' })
      }
      if (path.startsWith(`${BASE}/domaines/`) && method === 'PUT') {
        const slug = decodeURIComponent(path.slice(`${BASE}/domaines/`.length))
        const d = domains.find((x) => x.slug === slug)!
        Object.assign(d, req)
        return json(200, { ...d, revision: 'draft:3' })
      }
      if (path.startsWith(`${BASE}/domaines/`) && method === 'DELETE') {
        const slug = decodeURIComponent(path.slice(`${BASE}/domaines/`.length))
        domains.splice(
          domains.findIndex((x) => x.slug === slug),
          1,
        )
        for (const [k, v] of [...members]) if (v === slug) members.delete(k)
        return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      }
      if (path === `${BASE}/modeles` && method === 'GET') {
        return json(200, { readonly: false, models: models.map(withDomain('carto_modele', (m) => m.slug)), rules: ['standard'] })
      }
      if (path === `${BASE}/modeles` && method === 'POST') {
        return created('carto_modele', String(req.slug), () => {
          const made = model(String(req.slug), String(req.label))
          models.push(made)
          return made
        })
      }
      if (path === `${BASE}/sequences` && method === 'GET') return json(200, { sequences: sequences.map(withDomain('sequence', (s) => s.key)) })
      if (path === `${BASE}/sequences` && method === 'POST') {
        return created('sequence', String(req.key), () => {
          const made = sequence(String(req.key), String(req.name), false)
          sequences.push(made)
          return made
        })
      }
      if (path === `${BASE}/processus` && method === 'GET') {
        return json(200, { readonly: false, processes: processes.map(withDomain('processus', (p) => p.key)) })
      }
      if (path === `${BASE}/processus/verifier`) {
        return json(200, {
          valid: true,
          error: null,
          has_diagram: true,
          participants: 1,
          lanes: 0,
          elements: 1,
          flows: 0,
          attached: 0,
          name: 'Panier express',
          suggested_key: 'PRC-PANIER-EXPRESS',
          preview: { boxes: [], links: [] },
        })
      }
      if ((path === `${BASE}/processus` || path === `${BASE}/processus/importer`) && method === 'POST') {
        return created('processus', String(req.key), () => {
          const made = process(String(req.key), String(req.name), [])
          processes.push(made)
          return made
        })
      }
      if (path === `${BASE}/decisions` && method === 'GET') return json(200, { decisions: decisions.map(withDomain('decision', (d) => d.key)) })
      if (path === `${BASE}/decisions` && method === 'POST') {
        return created('decision', String(req.key), () => {
          const made = decision(String(req.key), String(req.name), false)
          decisions.push(made)
          return made
        })
      }
      return json(200, {})
    }),
  )
  return calls
}

function Where() {
  const location = useLocation()
  return <output data-testid="where">{`${location.pathname}${location.search}`}</output>
}

function renderPage(at: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          {['modeles', 'sequences', 'processus', 'decisions'].map((tab) => (
            <Route key={tab} path={`/cartographie/${tab}`} element={<CartographiePage />} />
          ))}
          {['modeles', 'sequences', 'processus', 'decisions'].map((tab) => (
            <Route key={`${tab}-item`} path={`/cartographie/${tab}/:id`} element={<p>{`écran ${tab}`}</p>} />
          ))}
        </Routes>
        <Where />
        <Toaster />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function start(options: Options & { at: string }) {
  const calls = setup(options)
  renderPage(options.at)
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

/** La vignette d'un domaine ou d'un élément : l'article de son lien de couverture. */
function card(name: string): HTMLElement {
  const links = screen.getAllByRole('link', { name }).filter((l) => l.classList.contains('carto-card-cover'))
  expect(links).toHaveLength(1)
  return links[0].closest('article') as HTMLElement
}

function queryCard(name: string): HTMLElement | null {
  const links = screen.queryAllByRole('link', { name }).filter((l) => l.classList.contains('carto-card-cover'))
  return links.length > 0 ? (links[0].closest('article') as HTMLElement) : null
}

/** Les créations demandées dans un domaine : `{ id, domain }` (la clé, ou le slug d'un modèle). */
function createdIn(calls: Call[]) {
  return calls
    .filter((c) => c.method === 'POST' && c.body && !c.path.endsWith('/verifier') && !c.path.endsWith('/domaines'))
    .map((c) => JSON.parse(c.body!) as Record<string, string>)
    .filter((b) => b.domain)
    .map((b) => ({ id: b.key ?? b.slug, domain: b.domain }))
}

function placements(calls: Call[]) {
  return calls.filter((c) => c.method === 'PUT' && c.path === `${BASE}/domaines/-/rattachement`).map((c) => JSON.parse(c.body!))
}

describe('Onglets de la cartographie présentés par domaine (ticket c3980ec3)', () => {
  it('racine : une vignette par domaine avec son nombre de modèles, « Sans domaine » et « + Nouveau domaine » (critère 1)', async () => {
    start({ at: '/cartographie/modeles' })
    await screen.findByRole('link', { name: 'Ventes' })
    expect(within(card('Ventes')).getByText('2 modèles')).toBeInTheDocument()
    expect(within(card('Alertes')).getByText('1 modèle')).toBeInTheDocument()
    expect(within(card('Sans domaine')).getByText('1 modèle')).toBeInTheDocument()
    expect(within(card('Ventes')).getByText('Les flux du cycle de vie des commandes.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Nouveau domaine' })).toBeInTheDocument()
    // Les modèles eux-mêmes attendent qu'on ouvre leur domaine.
    expect(queryCard('Écosystème boutique')).toBeNull()
    expect(queryCard('Facturation')).toBeNull()
  })

  it('ouvrir « Ventes » : ses 2 modèles ; « + Nouveau modèle » crée un modèle rangé dans « Ventes » (critère 2)', async () => {
    const calls = start({ at: '/cartographie/modeles' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Ventes' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/modeles?domaine=ventes')
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    expect(card('Historique des commandes')).toBeInTheDocument()
    expect(queryCard('Avis client')).toBeNull()
    expect(queryCard('Facturation')).toBeNull()
    expect(screen.getByRole('heading', { level: 2, name: 'Ventes' })).toBeInTheDocument()
    // Le fil d'Ariane ramène à la racine des domaines.
    expect(screen.getByRole('link', { name: 'Diagrammes' })).toHaveAttribute('href', '/cartographie/modeles')

    await user.click(screen.getByRole('button', { name: /^\+ Nouveau modèle Un nom/ }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau modèle' })
    expect(within(dialog).getByText('Il sera rangé dans le domaine « Ventes ».')).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Libellé'), 'Réassort')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/modeles/reassort'))
    // Une seule requête crée et range (Gael, 19/12/2026) : plus d'appel de rangement à part.
    expect(createdIn(calls)).toEqual([{ id: 'reassort', domain: 'ventes' }])
    expect(placements(calls)).toEqual([])
  })

  it('le bouton du haut, dans un domaine ouvert, crée aussi dans ce domaine', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=alertes' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Avis client' })
    await user.click(screen.getByRole('button', { name: '+ Nouveau modèle' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau modèle' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Relances')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(createdIn(calls)).toEqual([{ id: 'relances', domain: 'alertes' }]))
  })

  it('filtre à la racine : l’arbre domaine › modèles, seuls les domaines concernés (critère 3)', async () => {
    start({ at: '/cartographie/modeles' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'historique')
    const ventes = screen.getByRole('region', { name: 'Ventes' })
    expect(within(ventes).getByRole('link', { name: 'Historique des commandes' })).toBeInTheDocument()
    expect(within(ventes).queryByRole('link', { name: 'Écosystème boutique' })).not.toBeInTheDocument()
    expect(within(ventes).getByRole('link', { name: 'Ventes' })).toHaveAttribute('href', '/cartographie/modeles?domaine=ventes')
    expect(screen.queryByRole('region', { name: 'Alertes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sans domaine' })).not.toBeInTheDocument()
    // Un domaine dont le libellé correspond paraît, avec ses modèles.
    await user.clear(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'alertes')
    expect(within(screen.getByRole('region', { name: 'Alertes' })).getByRole('link', { name: 'Avis client' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ventes' })).not.toBeInTheDocument()
    // Les éléments sans domaine ont leur branche.
    await user.clear(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'factur')
    expect(within(screen.getByRole('region', { name: 'Sans domaine' })).getByRole('link', { name: 'Facturation' })).toBeInTheDocument()
    // Rien ne correspond : la phrase de l'onglet.
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'zzz')
    expect(screen.getByText('Aucun modèle ne correspond au filtre.')).toBeInTheDocument()
  })

  it('trouver un domaine par son libellé puis l’ouvrir : ses éléments, sans le filtre de la racine', async () => {
    start({ at: '/cartographie/modeles' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'ventes')
    await user.click(within(screen.getByRole('region', { name: 'Ventes' })).getByRole('link', { name: 'Ventes' }))
    await screen.findByRole('heading', { level: 2, name: 'Ventes' })
    expect(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' })).toHaveValue('')
    expect(card('Écosystème boutique')).toBeInTheDocument()
    expect(card('Historique des commandes')).toBeInTheDocument()
  })

  it('importer un processus depuis un domaine ouvert : il y est rangé', async () => {
    const calls = start({ at: '/cartographie/processus?domaine=ventes' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Validation du panier' })
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier BPMN' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier BPMN' })
    expect(within(dialog).getByText('Il sera rangé dans le domaine « Ventes ».')).toBeInTheDocument()
    const file = new File(['<bpmn:definitions/>'], 'panier-express.bpmn', { type: 'application/xml' })
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .bpmn'), file)
    await within(dialog).findByText('XML BPMN 2.0 valide')
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/processus/PRC-PANIER-EXPRESS'))
    expect(createdIn(calls)).toEqual([{ id: 'PRC-PANIER-EXPRESS', domain: 'ventes' }])
  })

  it('le tri n’est pas un filtre : la racine reste en vignettes de domaines', async () => {
    start({ at: '/cartographie/modeles' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Trier' }), 'name')
    expect(card('Ventes')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ventes' })).not.toBeInTheDocument()
  })

  it('« Sans domaine » ouvert : les éléments non rangés ; un filtre resserre les vignettes du domaine ouvert', async () => {
    start({ at: '/cartographie/processus' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Sans domaine' }))
    await screen.findByRole('link', { name: 'Processus libre' })
    expect(queryCard('Validation du panier')).toBeNull()
    await user.click(screen.getByRole('link', { name: 'Processus' }))
    await user.click(await screen.findByRole('link', { name: 'Ventes' }))
    await screen.findByRole('link', { name: 'Validation du panier' })
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un processus…' }), 'zzz')
    expect(queryCard('Validation du panier')).toBeNull()
    expect(screen.getByText('Aucun processus ne correspond au filtre.')).toBeInTheDocument()
  })

  it('Séquences : vignettes de domaines, arbre avec le filtre de rattachement, création dans le domaine (critère 4)', async () => {
    const calls = start({ at: '/cartographie/sequences' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    expect(within(card('Ventes')).getByText('1 séquence')).toBeInTheDocument()
    expect(within(card('Alertes')).getByText('0 séquence')).toBeInTheDocument()
    expect(within(card('Sans domaine')).getByText('1 séquence')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Non rattachées' }))
    expect(within(screen.getByRole('region', { name: 'Sans domaine' })).getByRole('link', { name: 'Confirmation de commande' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ventes' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Toutes' }))
    await user.click(screen.getByRole('link', { name: 'Ventes' }))
    await screen.findByRole('link', { name: 'Paiement de commande' })
    const add = screen.getByRole('link', { name: 'Paiement de commande' }).closest('.carto-grid') as HTMLElement
    await user.click(within(add).getByRole('button', { name: '+ Nouvelle séquence' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(createdIn(calls)).toEqual([{ id: 'SEQ-RETOUR', domain: 'ventes' }]))
  })

  it('Processus : vignettes de domaines, arbre avec le filtre de participant, création dans le domaine (critère 4)', async () => {
    const calls = start({ at: '/cartographie/processus' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    expect(within(card('Ventes')).getByText('1 processus')).toBeInTheDocument()
    expect(within(card('Alertes')).getByText('1 processus')).toBeInTheDocument()
    expect(within(card('Sans domaine')).getByText('1 processus')).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Participant' }), 'Service client')
    expect(within(screen.getByRole('region', { name: 'Alertes' })).getByRole('link', { name: 'Relance client' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ventes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sans domaine' })).not.toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Participant' }), '')
    await user.click(screen.getByRole('link', { name: 'Alertes' }))
    await screen.findByRole('link', { name: 'Relance client' })
    const grid = screen.getByRole('link', { name: 'Relance client' }).closest('.carto-grid') as HTMLElement
    await user.click(within(grid).getByRole('button', { name: '+ Nouveau processus' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau processus' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Rappel')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(createdIn(calls)).toEqual([{ id: 'PRC-RAPPEL', domain: 'alertes' }]))
  })

  it('Décisions : vignettes de domaines, arbre avec le filtre de rattachement, création dans le domaine (critère 4)', async () => {
    const calls = start({ at: '/cartographie/decisions' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    expect(within(card('Ventes')).getByText('1 décision')).toBeInTheDocument()
    expect(within(card('Sans domaine')).getByText('1 décision')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rattachées' }))
    expect(within(screen.getByRole('region', { name: 'Ventes' })).getByRole('link', { name: 'Tarif' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sans domaine' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Toutes' }))
    await user.click(screen.getByRole('link', { name: 'Ventes' }))
    await screen.findByRole('link', { name: 'Tarif' })
    const grid = screen.getByRole('link', { name: 'Tarif' }).closest('.carto-grid') as HTMLElement
    await user.click(within(grid).getByRole('button', { name: '+ Nouvelle décision' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle décision' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Franchise')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(createdIn(calls)).toEqual([{ id: 'DMN-FRANCHISE', domain: 'ventes' }]))
  })

  it('aucun domaine : les modèles directement, comme avant, plus « + Nouveau domaine » (critère 5)', async () => {
    start({ at: '/cartographie/modeles', noDomain: true })
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    expect(card('Facturation')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^\+ Nouveau modèle Un nom/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Nouveau domaine' })).toBeInTheDocument()
    expect(queryCard('Sans domaine')).toBeNull()
  })

  it('« + Nouveau domaine » : libellé, slug proposé, description ; on entre dans le domaine créé ; refus si le slug est pris', async () => {
    const calls = start({ at: '/cartographie/modeles' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Nouveau domaine' }))
    let dialog = screen.getByRole('dialog', { name: 'Nouveau domaine' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Gestion des retours')
    expect(within(dialog).getByLabelText('Identifiant')).toHaveValue('gestion-des-retours')
    await user.type(within(dialog).getByLabelText('Description'), 'Retours clients.')
    await user.click(within(dialog).getByRole('button', { name: 'Créer le domaine' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/modeles?domaine=gestion-des-retours'))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/domaines`)!
    expect(JSON.parse(post.body!)).toEqual({ slug: 'gestion-des-retours', label: 'Gestion des retours', description: 'Retours clients.' })
    expect(await screen.findByRole('heading', { level: 2, name: 'Gestion des retours' })).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'Diagrammes' }))
    await user.click(await screen.findByRole('button', { name: '+ Nouveau domaine' }))
    dialog = screen.getByRole('dialog', { name: 'Nouveau domaine' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Ventes')
    await user.click(within(dialog).getByRole('button', { name: 'Créer le domaine' }))
    expect(await within(dialog).findByText('Un domaine porte déjà le nom « ventes ». Choisissez-en un autre.')).toBeInTheDocument()
  })

  it('renommer et supprimer depuis le domaine ouvert ; la suppression dit combien d’éléments, tous genres, redeviennent sans domaine', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=ventes' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    const edit = screen.getByRole('dialog', { name: 'Renommer le domaine « Ventes »' })
    await user.clear(within(edit).getByLabelText('Libellé'))
    await user.type(within(edit).getByLabelText('Libellé'), 'Commandes')
    await user.click(within(edit).getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('heading', { level: 2, name: 'Commandes' })).toBeInTheDocument()
    expect(JSON.parse(calls.find((c) => c.method === 'PUT' && c.path === `${BASE}/domaines/ventes`)!.body!)).toEqual({
      label: 'Commandes',
      description: 'Les flux du cycle de vie des commandes.',
    })

    await user.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    const confirm = screen.getByRole('dialog', { name: 'Supprimer le domaine « Commandes »' })
    // 2 modèles, 1 séquence, 1 processus, 1 décision : supprimer depuis les Diagrammes les libère tous.
    expect(
      within(confirm).getByText('5 éléments (modèles, séquences, processus et décisions) redeviennent « sans domaine ». Aucun élément n’est supprimé.'),
    ).toBeInTheDocument()
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer le domaine' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/cartographie\/modeles$/))
    expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/domaines/ventes`)).toBe(true)
    // Les modèles de « Ventes » sont désormais sans domaine.
    await waitFor(() => expect(within(card('Sans domaine')).getByText('3 modèles')).toBeInTheDocument())
    expect(queryCard('Commandes')).toBeNull()
  })

  it('lecture seule : ni « + Nouveau domaine », ni renommer, ni supprimer, ni « + Nouveau » (critère 6)', async () => {
    start({ at: '/cartographie/modeles', capabilities: ['cartographie:read'] })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Ventes' })
    expect(screen.queryByRole('button', { name: '+ Nouveau domaine' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Ventes' }))
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    expect(screen.queryByRole('button', { name: 'Renommer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer le domaine' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Nouveau modèle/ })).not.toBeInTheDocument()
  })

  it('le droit de créer sans celui de ranger : pas de « + Nouveau » dans un domaine, mais dans « Sans domaine »', async () => {
    const kindRights = { defaults: { diagramme: ['view', 'create'] }, kinds: {} }
    start({ at: '/cartographie/modeles?domaine=ventes', kindRights })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    expect(screen.queryByRole('button', { name: /Nouveau modèle/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Diagrammes' }))
    await user.click(await screen.findByRole('link', { name: 'Sans domaine' }))
    await screen.findByRole('link', { name: 'Facturation' })
    expect(screen.getByRole('button', { name: /^\+ Nouveau modèle Un nom/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Nouveau modèle' })).toBeInTheDocument()
  })

  it('rangement refusé : rien n’est créé, la fenêtre reste ouverte et dit pourquoi', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=ventes', refusePlace: true })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    await user.click(screen.getByRole('button', { name: /^\+ Nouveau modèle Un nom/ }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau modèle' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Réassort')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    expect(await within(dialog).findByText('Accès refusé.')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/cartographie/modeles?domaine=ventes')
    expect(placements(calls)).toEqual([])
  })
})

/** Ouvre « Ranger dans un domaine… » depuis le menu « … » d'une vignette. */
async function openPlace(user: ReturnType<typeof userEvent.setup>, name: string, menu: string) {
  await user.click(within(card(name)).getByRole('button', { name: menu }))
  await user.click(within(card(name)).getByRole('menuitem', { name: 'Ranger dans un domaine…' }))
  return screen.getByRole('dialog', { name: `Ranger « ${name} » dans un domaine` })
}

describe('Membres introuvables d’un domaine (bug a6cbd7bb)', () => {
  const gone = ['carto_modele:ancien-modele', 'sequence:SEQ-ANCIENNE', 'decision:DMN-ANCIENNE']

  it('chaque onglet ne montre que les problèmes de sa sorte (critère 1)', async () => {
    start({ at: '/cartographie/sequences', gone })
    await screen.findByRole('link', { name: 'Ventes' })
    expect(screen.getByText(/la séquence SEQ-ANCIENNE/)).toBeInTheDocument()
    expect(screen.queryByText(/ancien-modele/)).not.toBeInTheDocument()
    cleanup()
    vi.unstubAllGlobals()
    start({ at: '/cartographie/modeles', gone })
    await screen.findByRole('link', { name: 'Ventes' })
    expect(screen.getByText(/le modèle ancien-modele/)).toBeInTheDocument()
    expect(screen.queryByText(/SEQ-ANCIENNE/)).not.toBeInTheDocument()
    expect(screen.queryByText(/DMN-ANCIENNE/)).not.toBeInTheDocument()
    cleanup()
    vi.unstubAllGlobals()
    start({ at: '/cartographie/decisions', gone })
    await screen.findByRole('link', { name: 'Ventes' })
    expect(screen.getByText(/la décision DMN-ANCIENNE/)).toBeInTheDocument()
    expect(screen.queryByText(/ancien-modele/)).not.toBeInTheDocument()
    expect(screen.queryByText(/SEQ-ANCIENNE/)).not.toBeInTheDocument()
    cleanup()
    vi.unstubAllGlobals()
    start({ at: '/cartographie/processus', gone })
    await screen.findByRole('link', { name: 'Ventes' })
    expect(screen.queryByText(/n’existe pas dans cette vue/)).not.toBeInTheDocument()
  })

  it('le message nomme le domaine par son libellé et ne conclut pas à une suppression ; « Retirer du domaine » le retire', async () => {
    const calls = start({ at: '/cartographie/sequences', gone })
    const user = userEvent.setup()
    const message = await screen.findByText(/SEQ-ANCIENNE/)
    expect(message.textContent).toContain('Le domaine « Ventes » contient la séquence SEQ-ANCIENNE')
    expect(message.textContent).toContain('autre branche')
    expect(message.textContent).not.toContain('cartographie/domaines/')
    await user.click(within(message.closest('li') as HTMLElement).getByRole('button', { name: 'Retirer du domaine' }))
    await waitFor(() => expect(placements(calls)).toEqual([{ type: 'sequence', id: 'SEQ-ANCIENNE', domain: null }]))
    await waitFor(() => expect(screen.queryByText(/SEQ-ANCIENNE/)).not.toBeInTheDocument())
  })

  it('sans le droit de ranger : le message, sans bouton', async () => {
    start({ at: '/cartographie/sequences', gone, capabilities: ['cartographie:read'] })
    await screen.findByText(/SEQ-ANCIENNE/)
    expect(screen.queryByRole('button', { name: 'Retirer du domaine' })).not.toBeInTheDocument()
  })
})

describe('Ranger un élément dans un domaine (ticket 6de133fd)', () => {
  it('carte « Facturation » → « Ranger dans un domaine… » → « Ventes » : la carte passe dans « Ventes » (critère 1)', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=-' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Facturation' })
    const dialog = await openPlace(user, 'Facturation', 'Actions du modèle')
    expect(within(dialog).getByRole('radio', { name: 'Aucun domaine' })).toBeChecked()
    expect(within(dialog).getByRole('button', { name: 'Ranger' })).toBeDisabled()
    await user.click(within(dialog).getByRole('radio', { name: /Ventes/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Ranger' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(placements(calls)).toEqual([{ type: 'carto_modele', id: 'facturation', domain: 'ventes' }])
    // La liste relue : la carte a quitté « Sans domaine », sans recharger la page.
    await waitFor(() => expect(queryCard('Facturation')).toBeNull())
    await user.click(screen.getByRole('link', { name: 'Diagrammes' }))
    expect(within(await screen.findByRole('link', { name: 'Ventes' }).then((l) => l.closest('article') as HTMLElement)).getByText('3 modèles')).toBeInTheDocument()
  })

  it('rangé ensuite dans « Alertes » : il quitte « Ventes » (critère 2)', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=ventes' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    const dialog = await openPlace(user, 'Écosystème boutique', 'Actions du modèle')
    const current = within(dialog).getByRole('radio', { name: /Ventes/ })
    expect(current).toBeChecked()
    expect(within(current.closest('label') as HTMLElement).getByText('actuel')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('radio', { name: /Alertes/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Ranger' }))
    await waitFor(() => expect(queryCard('Écosystème boutique')).toBeNull())
    expect(placements(calls)).toEqual([{ type: 'carto_modele', id: 'ecosysteme-boutique', domain: 'alertes' }])
  })

  it('« Aucun domaine » : la carte passe dans « Sans domaine » (critère 3)', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=ventes' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Historique des commandes' })
    const dialog = await openPlace(user, 'Historique des commandes', 'Actions du modèle')
    await user.click(within(dialog).getByRole('radio', { name: 'Aucun domaine' }))
    await user.click(within(dialog).getByRole('button', { name: 'Ranger' }))
    await waitFor(() => expect(queryCard('Historique des commandes')).toBeNull())
    expect(placements(calls)).toEqual([{ type: 'carto_modele', id: 'historique-commandes', domain: null }])
    await user.click(screen.getByRole('link', { name: 'Diagrammes' }))
    await waitFor(() => expect(within(card('Sans domaine')).getByText('2 modèles')).toBeInTheDocument())
  })

  it('« + Nouveau domaine » dans la fenêtre : le domaine est créé et l’élément y est rangé (critère 4)', async () => {
    const calls = start({ at: '/cartographie/modeles?domaine=-' })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Facturation' })
    const dialog = await openPlace(user, 'Facturation', 'Actions du modèle')
    await user.click(within(dialog).getByRole('button', { name: '+ Nouveau domaine' }))
    await user.type(within(dialog).getByLabelText('Libellé'), 'Finance')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ranger' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const post = calls.findIndex((c) => c.method === 'POST' && c.path === `${BASE}/domaines`)
    const put = calls.findIndex((c) => c.method === 'PUT' && c.path === `${BASE}/domaines/-/rattachement`)
    expect(post).toBeGreaterThanOrEqual(0)
    expect(put).toBeGreaterThan(post)
    expect(placements(calls)).toEqual([{ type: 'carto_modele', id: 'facturation', domain: 'finance' }])
    await waitFor(() => expect(queryCard('Facturation')).toBeNull())
  })

  it.each([
    ['/cartographie/sequences?domaine=-', 'Confirmation de commande', 'Actions de la séquence', { type: 'sequence', id: 'SEQ-CONFIRMATION' }],
    ['/cartographie/processus?domaine=-', 'Processus libre', 'Actions du processus', { type: 'processus', id: 'PRC-LIBRE' }],
    ['/cartographie/decisions?domaine=-', 'Remise', 'Actions de la décision', { type: 'decision', id: 'DMN-REMISE' }],
  ])('même chose depuis %s (critère 5)', async (at, name, menu, member) => {
    const calls = start({ at })
    const user = userEvent.setup()
    await screen.findByRole('link', { name })
    const dialog = await openPlace(user, name, menu)
    await user.click(within(dialog).getByRole('radio', { name: /Alertes/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Ranger' }))
    await waitFor(() => expect(queryCard(name)).toBeNull())
    expect(placements(calls)).toEqual([{ ...member, domain: 'alertes' }])
  })

  it('sans le droit de modifier le genre : pas d’entrée « Ranger dans un domaine… » (critère 6)', async () => {
    start({ at: '/cartographie/modeles?domaine=ventes', capabilities: ['cartographie:read'] })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    await user.click(within(card('Écosystème boutique')).getByRole('button', { name: 'Actions du modèle' }))
    expect(within(card('Écosystème boutique')).getByRole('menuitem', { name: 'Exporter…' })).toBeInTheDocument()
    expect(within(card('Écosystème boutique')).queryByRole('menuitem', { name: 'Ranger dans un domaine…' })).not.toBeInTheDocument()
  })

  it('le droit de modifier le genre sans « cartographie:write » ne suffit pas pour ranger (règle du serveur)', async () => {
    const kindRights = { defaults: { diagramme: ['view', 'create', 'update', 'delete'] }, kinds: {} }
    start({ at: '/cartographie/modeles?domaine=ventes', capabilities: ['cartographie:read'], kindRights })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Écosystème boutique' })
    await user.click(within(card('Écosystème boutique')).getByRole('button', { name: 'Actions du modèle' }))
    expect(within(card('Écosystème boutique')).queryByRole('menuitem', { name: 'Ranger dans un domaine…' })).not.toBeInTheDocument()
  })
})

function renderChip(member: { type: Kind; id: string }, title: string, canPlace: boolean) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DomainChip spaceId="s1" branchId="b1" member={member} title={title} canPlace={canPlace} />
    </QueryClientProvider>,
  )
}

describe('La pastille du domaine sur l’écran d’un élément (ticket 6de133fd)', () => {
  it('dit le domaine ; on le change depuis la pastille, qui suit le rangement (critères 1 et 2)', async () => {
    const calls = setup({})
    renderChip({ type: 'carto_modele', id: 'ecosysteme-boutique' }, 'Écosystème boutique', true)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Domaine : Ventes' }))
    const dialog = screen.getByRole('dialog', { name: 'Ranger « Écosystème boutique » dans un domaine' })
    await user.click(within(dialog).getByRole('radio', { name: /Alertes/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Ranger' }))
    expect(await screen.findByRole('button', { name: 'Domaine : Alertes' })).toBeInTheDocument()
    expect(placements(calls)).toEqual([{ type: 'carto_modele', id: 'ecosysteme-boutique', domain: 'alertes' }])
  })

  it.each([
    [{ type: 'sequence' as Kind, id: 'SEQ-CONFIRMATION' }, 'Sans domaine'],
    [{ type: 'processus' as Kind, id: 'PRC-RELANCE' }, 'Domaine : Alertes'],
    [{ type: 'decision' as Kind, id: 'DMN-TARIF' }, 'Domaine : Ventes'],
  ])('lit le domaine de %o dans la liste de son genre', async (member, text) => {
    setup({})
    renderChip(member, 'X', true)
    expect(await screen.findByRole('button', { name: text })).toBeInTheDocument()
  })

  it('sans le droit de ranger, la pastille se lit sans se changer (critère 6)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    renderChip({ type: 'carto_modele', id: 'historique-commandes' }, 'Historique des commandes', false)
    expect(await screen.findByText('Domaine : Ventes')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  // Le droit qu'un écran d'élément donne à sa pastille : celui du serveur (enabler c3d55735).
  function CanPlace() {
    // Lu seulement quand la session et les droits par genre sont là : avant, le repli
    // répond autre chose que la règle.
    const rightsRead = useKindRightsReady('s1')
    const session = useSession()
    const can = useCanPlace('s1', 'archimate')
    const ready = rightsRead && session.isSuccess
    return <output data-testid="can-place">{ready ? String(can) : 'pending'}</output>
  }
  function renderCanPlace() {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <CanPlace />
      </QueryClientProvider>,
    )
  }

  it('ranger demande « cartographie:write » ET le droit de modifier le genre (règle du serveur)', async () => {
    const updating = { defaults: { diagramme: ['view', 'create', 'update', 'delete'] }, kinds: {} }
    setup({ capabilities: ['cartographie:read'], kindRights: updating })
    renderCanPlace()
    await waitFor(() => expect(screen.getByTestId('can-place')).toHaveTextContent('false'))
    vi.unstubAllGlobals()
    cleanup()
    setup({ capabilities: ['cartographie:read', 'cartographie:write'], kindRights: { defaults: { diagramme: ['view'] }, kinds: {} } })
    renderCanPlace()
    await waitFor(() => expect(screen.getByTestId('can-place')).toHaveTextContent('false'))
    vi.unstubAllGlobals()
    cleanup()
    setup({ capabilities: ['cartographie:read', 'cartographie:write'], kindRights: updating })
    renderCanPlace()
    await waitFor(() => expect(screen.getByTestId('can-place')).toHaveTextContent('true'))
  })
})
