import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { App } from '../App'
import { readRecents, rememberRecent } from '../search/globalSearch'

// L'accueil dans l'application entière (barre, espace de travail, bienvenue) : ce qui attend
// la personne et les étapes de départ (Gael, 30/12/2026). Seul le serveur est simulé.

const LEA = 'lea@example.org'
const ALL_RIGHTS = [
  'spaces:read', 'spaces:branch', 'spaces:publish', 'definitions:read', 'definitions:write', 'remarks:use',
]

interface SpaceWorld {
  name: string
  base: boolean
  published: boolean
  credential: string
  changes: number
  caps: string[]
}
interface World {
  global: string[]
  spaces: Record<string, SpaceWorld>
  unread: number
  welcome: boolean
  /** Chemins qui répondent en erreur, ou jamais. */
  broken: string[]
  pending: string[]
}

const space = (over: Partial<SpaceWorld> = {}): SpaceWorld => ({
  name: 'Librairie', base: true, published: true, credential: 'valide', changes: 0, caps: ALL_RIGHTS, ...over,
})
const world = (over: Partial<World> = {}): World => ({
  global: [], spaces: { s1: space() }, unread: 0, welcome: false, broken: [], pending: [], ...over,
})

function answer(w: World, path: string): unknown {
  const union = [...new Set(Object.values(w.spaces).flatMap((s) => s.caps))]
  if (path === '/api/session')
    return { bootstrap_required: false, authenticated: true, user: { email: LEA, role: 'user' }, capabilities: w.global, space_capabilities: union, is_admin: false }
  if (path === '/api/me/bienvenue') return { show: w.welcome, domain: null, spaces: [] }
  if (path === '/api/me/remarks/unread') return { count: w.unread }
  if (path === '/api/spaces')
    return { spaces: Object.entries(w.spaces).map(([id, s]) => ({ id, name: s.name, slug: id, repo_url: '', my_rights: [] })) }
  const url = new URL(path, 'http://localhost')
  if (url.pathname === '/api/me/credentials')
    return { id: 'k', connection_id: 'c', forge: 'github', url: '', status: w.spaces[url.searchParams.get('space_id') ?? '']?.credential ?? 'a_saisir', forge_login: null, error_code: null, checked_at: null }
  const match = /^\/api\/spaces\/(\w+)(\/.*)$/.exec(url.pathname)
  const s = match ? w.spaces[match[1]] : undefined
  if (!match || !s) return undefined
  if (match[2] === '/me') return { capabilities: s.caps }
  if (match[2] === '/published') return { published: s.published }
  if (match[2] === '/branches')
    return { branches: s.base ? [{ id: `${match[1]}-b`, label: 'Base', slug: 'base', kind: 'base', git_ref: 'main' }] : [], viewed_branch_id: null }
  if (match[2] === `/branches/${match[1]}-b/draft`)
    return { count: s.changes, revision: 1, changed_upstream_count: 0, objects: [], commit_message: '', limits: {} }
  return undefined
}

function serve(w: World) {
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    const path = String(input)
    const hit = (list: string[]) => list.some((p) => path.split('?')[0].endsWith(p))
    if (hit(w.pending)) return new Promise(() => {})
    const body = hit(w.broken) ? { error: 'internal_error' } : answer(w, path)
    const status = hit(w.broken) ? 500 : body === undefined ? 404 : 200
    return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body ?? { error: 'not_found' })) })
  }))
}

let address = ''
function Address() {
  const { pathname, search, hash } = useLocation()
  address = `${pathname}${search}${hash}`
  return null
}
function open(w: World) {
  serve(w)
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/']}>
        <App />
        <Address />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const main = () => within(screen.getByRole('main'))
/** Les étapes telles qu'elles se lisent : nom, faite ou non, où mène le lien. */
const steps = () =>
  within(main().getByRole('region', { name: 'Étapes de départ' }))
    .getAllByRole('listitem')
    .map((li) => ({
      done: li.textContent?.includes('Étape faite') ?? false,
      name: li.querySelector('a, span:not([aria-hidden])')?.textContent,
      to: within(li).queryByRole('link')?.getAttribute('href') ?? null,
    }))
const step = (name: string, done: boolean, to: string | null) => ({ name, done, to })
const noSteps = () => expect(screen.queryByText('Étapes de départ')).toBeNull()
/** L'accueil d'un espace est arrivé au bout de ses lectures. */
const settled = async () => {
  await screen.findByText('Derniers éléments ouverts')
  await act(() => new Promise((r) => setTimeout(r, 30)))
}

beforeEach(async () => {
  window.localStorage.clear()
  await i18n.changeLanguage('fr')
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('accueil : ce qui m’attend', () => {
  it('mes modifications et mes remarques non lues, chacune avec son lien', async () => {
    open(world({ spaces: { s1: space({ changes: 12 }) }, unread: 3 }))
    expect(await screen.findByText('12 modifications à publier')).toBeInTheDocument()
    expect(main().getByRole('link', { name: 'Publier' })).toHaveAttribute('href', '/spaces/s1/branches/s1-b/publish')
    expect(await main().findByText('3 remarques non lues')).toBeInTheDocument()
    expect(main().getByRole('link', { name: 'Voir mes remarques' })).toHaveAttribute('href', '/mes-remarques')
  })

  it('au singulier, et en anglais', async () => {
    open(world({ spaces: { s1: space({ changes: 1 }) }, unread: 1 }))
    expect(await screen.findByText('1 modification à publier')).toBeInTheDocument()
    expect(await main().findByText('1 remarque non lue')).toBeInTheDocument()
    await act(() => i18n.changeLanguage('en'))
    expect(main().getByText('1 change to publish')).toBeInTheDocument()
    expect(main().getByText('Recently opened')).toBeInTheDocument()
  })

  it('rien qui attend : aucune ligne, jamais « 0 »', async () => {
    open(world())
    await settled()
    expect(main().queryByText(/à publier|non lue/)).toBeNull()
    expect(main().queryByText(/\b0\b/)).toBeNull()
  })

  it('sans le droit sur les remarques : ni ligne, ni lecture', async () => {
    open(world({ spaces: { s1: space({ changes: 2, caps: ['spaces:read'] }) }, unread: 5 }))
    await screen.findByText('2 modifications à publier')
    await settled()
    expect(main().queryByText(/non lue/)).toBeNull()
    expect(vi.mocked(fetch).mock.calls.map(([p]) => p)).not.toContain('/api/me/remarks/unread')
  })

  it('un compte illisible : sa ligne manque, l’autre reste', async () => {
    open(world({ spaces: { s1: space({ changes: 2 }) }, unread: 5, broken: ['/remarks/unread'] }))
    expect(await screen.findByText('2 modifications à publier')).toBeInTheDocument()
    await settled()
    expect(main().queryByText(/non lue/)).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('pendant le chargement : ni « 0 », ni étape, ni message de vide', async () => {
    open(world({ global: ['spaces:create', 'spaces:read'], pending: ['/api/spaces'] }))
    await screen.findByText(/Connecté en tant que/)
    await act(() => new Promise((r) => setTimeout(r, 30)))
    noSteps()
    expect(main().queryByText(/apparaîtront ici|aucun espace|à publier|\b0\b/)).toBeNull()
  })

  it('l’encart GitHub reste, en dernier ; ni la phrase périmée, ni bouton de réglage', async () => {
    open(world({ spaces: { s1: space({ changes: 1 }) } }))
    await screen.findByText('1 modification à publier')
    expect(main().queryByText(/couche sémantique/)).toBeNull()
    expect(main().getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
      '/spaces/s1/branches/s1-b/publish',
      'https://github.com/gaelgael5/ossie-studio/issues',
    ])
  })
})

describe('accueil : derniers éléments ouverts', () => {
  const PANIER = { kind: 'document' as const, name: 'Panier', url: '/definitions/panier', documentType: 'definition' }
  const LIVRE = { kind: 'document' as const, name: 'Livre', url: '/cartographie/objets/application/LIVRE', documentType: 'carto_objet', context: 'Application' }

  it('le plus récent d’abord, avec son type ; un clic ouvre sa fiche et le remet en tête', async () => {
    rememberRecent(LEA, 's1', PANIER)
    rememberRecent(LEA, 's1', LIVRE)
    open(world())
    const links = within(await screen.findByRole('region', { name: 'Derniers éléments ouverts' })).getAllByRole('link')
    expect(links.map((a) => a.textContent)).toEqual(['LivreObjet · Application', 'PanierDéfinition'])
    await userEvent.click(links[1])
    expect(address).toBe('/definitions/panier')
    expect(readRecents(LEA, 's1').map((r) => r.name)).toEqual(['Panier', 'Livre'])
  })

  it('la même liste que la fenêtre de recherche', async () => {
    rememberRecent(LEA, 's1', PANIER)
    rememberRecent(LEA, 's1', LIVRE)
    open(world())
    await screen.findByRole('region', { name: 'Derniers éléments ouverts' })
    await userEvent.keyboard('{Control>}k{/Control}')
    const rows = within(await screen.findByRole('dialog')).getAllByRole('option')
    expect(rows.map((r) => r.textContent)).toEqual(['LivreObjet · Application', 'PanierDéfinition'])
  })

  it('un élément ouvert dans une autre fenêtre apparaît sans recharger', async () => {
    open(world())
    expect(await screen.findByText('Vos derniers éléments ouverts apparaîtront ici.')).toBeInTheDocument()
    act(() => rememberRecent(LEA, 's1', PANIER))
    expect(screen.getByRole('link', { name: /Panier/ })).toBeInTheDocument()
    expect(screen.queryByText(/apparaîtront ici/)).toBeNull()
  })

  it('stockage du navigateur refusé : l’accueil sans les récents, sans erreur', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('refusé', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('refusé', 'SecurityError')
    })
    open(world({ spaces: { s1: space({ changes: 4 }) } }))
    expect(await screen.findByText('4 modifications à publier')).toBeInTheDocument()
    expect(screen.queryByText('Derniers éléments ouverts')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('accueil : étapes de départ', () => {
  const CREATOR = ['spaces:create', 'spaces:read']

  it('installation neuve, droit de créer : les quatre, un lien sur la première seulement', async () => {
    open(world({ global: CREATOR, spaces: {} }))
    await screen.findByText('Étapes de départ')
    expect(steps()).toEqual([
      step('Créer un espace', false, '/spaces?nouveau=1'),
      step('Choisir votre branche de base', false, null),
      step('Enregistrer votre jeton personnel', false, null),
      step('Créer un premier élément et le publier', false, null),
    ])
    expect(screen.queryByText('Derniers éléments ouverts')).toBeNull()
  })

  it.each([
    ['espace créé', { base: false, credential: 'a_saisir' }, 1, '/spaces/s1'],
    ['branche choisie', { base: true, credential: 'jamais_teste' }, 2, '/spaces/s1#mon-identifiant'],
    ['jeton enregistré', { base: true, credential: 'valide' }, 3, '/definitions/nouvelle'],
  ])('%s : les étapes faites sont cochées, la suivante a le lien', async (_name, over, next, to) => {
    open(world({ global: CREATOR, spaces: { s1: space({ published: false, ...over }) } }))
    await screen.findByText('Étapes de départ')
    expect(steps().map((s) => [s.done, s.to])).toEqual([0, 1, 2, 3].map((i) => [i < next, i === next ? to : null]))
  })

  it('une définition enregistrée, pas publiée : l’étape 4 reste à faire, au-dessus de « 1 modification à publier »', async () => {
    open(world({ global: CREATOR, spaces: { s1: space({ published: false, changes: 1 }) } }))
    const title = await screen.findByText('Étapes de départ')
    expect(steps()[3]).toEqual(step('Créer un premier élément et le publier', false, '/definitions/nouvelle'))
    const waiting = await screen.findByText('1 modification à publier')
    expect(title.compareDocumentPosition(waiting) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('espace déjà publié : pas d’étapes, et ni les branches ni le jeton ne sont relus pour elles', async () => {
    open(world({ global: CREATOR, spaces: { s1: space({ credential: 'a_saisir' }) } }))
    await settled()
    noSteps()
    expect(vi.mocked(fetch).mock.calls.map(([p]) => String(p)).filter((p) => p.includes('credentials'))).toEqual([])
  })

  it('publié depuis la dernière visite : les étapes ne reparaissent pas, même un instant', async () => {
    const w = world({ global: CREATOR, spaces: { s1: space({ published: false }) } })
    open(w)
    await screen.findByText('Étapes de départ')
    await userEvent.click(screen.getByRole('link', { name: 'Créer un premier élément et le publier' }))
    expect(address).toBe('/definitions/nouvelle')
    w.spaces.s1.published = true
    const seen: boolean[] = []
    const watch = new MutationObserver(() => seen.push(screen.queryByText('Étapes de départ') !== null))
    watch.observe(document.body, { childList: true, subtree: true })
    await userEvent.click(screen.getAllByRole('link', { name: /Ossie/ })[0])
    await settled()
    watch.disconnect()
    expect(address).toBe('/')
    expect(seen).not.toContain(true)
  })

  it('une étape sans le droit n’est pas montrée ; aucune : pas de bloc', async () => {
    open(world({ spaces: { s1: space({ published: false, caps: ['spaces:read', 'spaces:publish'], credential: 'a_saisir' }) } }))
    await screen.findByText('Étapes de départ')
    expect(steps()).toEqual([step('Enregistrer votre jeton personnel', false, '/spaces/s1#mon-identifiant')])
  })

  it('en lecture seule dans un espace jamais publié : pas de bloc', async () => {
    open(world({ spaces: { s1: space({ published: false, caps: ['spaces:read'] }) } }))
    await settled()
    noSteps()
  })

  it.each(['/published', '/branches', '/me/credentials', '/s1/me'])('%s illisible : pas d’étapes, le reste de l’accueil est là', async (path) => {
    open(world({ global: CREATOR, spaces: { s1: space({ published: false }) }, broken: [path] }))
    await settled()
    noSteps()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('changer d’espace dans la barre : étapes, compte et récents suivent', async () => {
    rememberRecent(LEA, 's2', { kind: 'document', name: 'Rayon', url: '/definitions/rayon', documentType: 'definition' })
    open(world({
      global: CREATOR,
      spaces: { s1: space({ published: false, changes: 1 }), s2: space({ name: 'Boutique', changes: 7 }) },
    }))
    await screen.findByText('Étapes de départ')
    await screen.findByText('1 modification à publier')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Espace' }), 's2')
    expect(await screen.findByText('7 modifications à publier')).toBeInTheDocument()
    expect(main().getByRole('link', { name: 'Publier' })).toHaveAttribute('href', '/spaces/s2/branches/s2-b/publish')
    expect(screen.getByRole('link', { name: /Rayon/ })).toBeInTheDocument()
    await waitFor(noSteps)
  })
})

describe('accueil : sans espace', () => {
  it('sans le droit d’en créer : le message, sans autre lien que l’encart', async () => {
    open(world({ spaces: {} }))
    expect(await screen.findByText(/encore accès à aucun espace : demandez l’accès/)).toBeInTheDocument()
    noSteps()
    expect(main().getAllByRole('link')).toHaveLength(1)
  })

  it('liste des espaces illisible : l’erreur, jamais « aucun espace »', async () => {
    open(world({ global: ['spaces:create', 'spaces:read'], spaces: {}, broken: ['/api/spaces'] }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    noSteps()
    expect(main().queryByText(/aucun espace/)).toBeNull()
  })

  it('première entrée : la page de bienvenue passe d’abord', async () => {
    open(world({ welcome: true }))
    expect(await screen.findByText('Bienvenue dans Ossie')).toBeInTheDocument()
    expect(screen.queryByText('Derniers éléments ouverts')).toBeNull()
  })
})
