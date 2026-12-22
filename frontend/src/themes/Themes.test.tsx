import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BackLink } from '../navigation/origin'
import { ThemePage } from './ThemePage'
import { ThemesPage } from './ThemesPage'

// Menu « Thèmes » (epic « Thèmes », ticket eae7f3df) : la liste, la création, l'écran d'un
// thème (répertoires par type, pictogrammes), la fenêtre « Ajouter », « Retirer du thème »,
// la référence cassée, la vue portée par l'URL, les droits.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <div aria-label={`lecture ${label}`}>{initial}</div>
  },
}))

const BASE = '/api/spaces/s1/branches/b1/themes'

interface Element {
  type: string
  id: string
  title: string
  exists: boolean | null
  [extra: string]: unknown
}

interface LocalDoc {
  slug: string
  title: string
  path: string
  state: string | null
}

interface Theme {
  slug: string
  label: string
  description: string
  state: string | null
  elements: Element[]
  documents: LocalDoc[]
  problems: unknown[]
}

const CRM: Element = {
  type: 'carto_objet',
  id: 'application/APP-CRM',
  title: 'CRM',
  exists: true,
  object_type: 'application',
  object_type_title: 'Application',
  relation: false,
}
const ERP: Element = { ...CRM, id: 'application/APP-ERP', title: 'ERP' }
const VUE: Element = { type: 'carto_modele', id: 'vue-client', title: 'Vue client', exists: true }
const COMMANDE: Element = { type: 'sequence', id: 'SEQ-COMMANDE', title: 'Passer une commande', exists: true }
const FACTURER: Element = { type: 'processus', id: 'PRC-FACTURER', title: 'Facturer', exists: true }
const REMISE: Element = { type: 'decision', id: 'DEC-REMISE', title: 'Accorder une remise', exists: true }
const GUIDE: Element = { type: 'documentation', id: 'architecture/guide', title: 'Guide', exists: true, nature: 'local' }
const WIKI: Element = {
  type: 'documentation',
  id: 'wiki',
  title: 'Wiki',
  exists: true,
  nature: 'link',
  url: 'https://wiki.example.org/',
}
/** Tout ce qu'on peut ajouter, tel que la recherche le rend. */
const CATALOG = [CRM, ERP, VUE, COMMANDE, FACTURER, REMISE, GUIDE, WIKI]
const TYPES = ['carto_objet', 'carto_modele', 'sequence', 'processus', 'decision', 'documentation']

const CASSEE: Element = { type: 'carto_objet', id: 'application/APP-DISPARUE', title: '', exists: false }
const CACHEE: Element = { type: 'documentation', id: 'secret/plan', title: '', exists: null }
const NOTES: LocalDoc = { slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: null }

function theme(slug: string, label: string, extra: Partial<Theme> = {}): Theme {
  return { slug, label, description: '', state: null, elements: [], documents: [], problems: [], ...extra }
}

const PARCOURS = theme('parcours-client', 'Parcours client', {
  description: 'Ce que traverse un client, de la commande à la facture.',
  elements: [CRM, VUE, COMMANDE, FACTURER, REMISE, GUIDE, WIKI],
  documents: [NOTES],
})

interface Options {
  capabilities?: string[]
  /** Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`)… */
  union?: string[]
  /** … et celles de l'espace regardé (`/api/spaces/s1/me`) ; `'attente'` : jamais de réponse. */
  spaceCaps?: string[] | 'attente'
  at?: string
  themes?: Theme[]
  problems?: unknown[]
  /** Les thèmes qu'on ne sait pas lire : leur slug, et le code du refus. */
  unreadable?: Record<string, string>
  refuse?: { status: number; error: string; error_args: Record<string, unknown> }
}

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function setup(options: Options = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['themes:read', 'themes:write']
  let themes = options.themes ?? [PARCOURS]
  const unreadable = { ...(options.unreadable ?? {}) }
  const detail = (found: Theme) => ({ ...found, path: `themes/${found.slug}/manifest.yaml` })
  const put = (next: Theme) => {
    themes = themes.map((candidate) => (candidate.slug === next.slug ? next : candidate))
    return { ...detail(next), revision: 'r1' }
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      const refused = () => {
        status = options.refuse!.status
        body = { error: options.refuse!.error, error_args: options.refuse!.error_args, detail: options.refuse!.error }
      }
      const [route, search = ''] = path.split('?')
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: options.union ?? [] }
      else if (path === '/api/spaces/s1/me') {
        if (options.spaceCaps === 'attente') return new Promise(() => undefined)
        body = { capabilities: options.spaceCaps ?? [] }
      } else if (route === BASE && method === 'GET') {
        body = {
          themes: themes.map((found) => ({
            slug: found.slug,
            label: found.label,
            description: found.description,
            path: `themes/${found.slug}/manifest.yaml`,
            references: found.elements.length,
            documents: found.documents.length,
            state: found.state,
          })),
          problems: options.problems ?? [],
        }
      } else if (route === BASE && method === 'POST') {
        if (options.refuse) refused()
        else {
          const req = JSON.parse(String(init?.body)) as { slug: string; label: string; description: string }
          const created = theme(req.slug, req.label, { description: req.description, state: 'created' })
          themes = [...themes, created]
          status = 201
          body = { ...detail(created), revision: 'r1' }
        }
      } else if (route.startsWith(`${BASE}/`)) {
        const [slug, action, document] = route.slice(BASE.length + 1).split('/').map(decodeURIComponent)
        const found = themes.find((candidate) => candidate.slug === slug)
        if (unreadable[slug] && method === 'DELETE' && !action) {
          delete unreadable[slug]
          status = 204
          body = ''
        } else if (unreadable[slug]) {
          status = 422
          body = { error: unreadable[slug], error_args: { slug }, detail: 'x' }
        } else if (!found) {
          status = 404
          body = { error: 'theme_not_found', error_args: { slug }, detail: 'x' }
        } else if (!action && method === 'GET') body = detail(found)
        else if (!action && method === 'PUT') {
          if (options.refuse) refused()
          else body = put({ ...found, ...(JSON.parse(String(init?.body)) as Partial<Theme>), state: 'modified' })
        } else if (!action && method === 'DELETE') {
          themes = themes.filter((candidate) => candidate.slug !== slug)
          status = 204
          body = ''
        } else if (action === 'candidats') {
          const params = new URLSearchParams(search)
          const words = (params.get('q') ?? '').toLowerCase().split(' ').filter(Boolean)
          const wanted = params.getAll('type')
          const has = (el: Element) => found.elements.some((e) => e.type === el.type && e.id === el.id)
          body = {
            types: TYPES,
            groups: TYPES.filter((type) => wanted.length === 0 || wanted.includes(type)).map((type) => {
              const matching = CATALOG.filter(
                (el) => el.type === type && words.every((word) => `${el.title} ${el.id}`.toLowerCase().includes(word)),
              )
              return { type, total: matching.length, elements: matching.map((el) => ({ ...el, exists: undefined, in_theme: has(el) })) }
            }),
          }
        } else if (action === 'references' && method === 'POST') {
          if (options.refuse) refused()
          else {
            const req = JSON.parse(String(init?.body)) as { references: { type: string; id: string }[] }
            const added = req.references.map((ref) => CATALOG.find((el) => el.type === ref.type && el.id === ref.id)!)
            body = put({ ...found, elements: [...found.elements, ...added], state: found.state ?? 'modified' })
          }
        } else if (action === 'retraits' && method === 'POST') {
          const req = JSON.parse(String(init?.body)) as { type: string; id: string }
          body = put({
            ...found,
            elements: found.elements.filter((el) => !(el.type === req.type && el.id === req.id)),
            state: found.state ?? 'modified',
          })
        } else if (action === 'documents' && method === 'DELETE') {
          put({ ...found, documents: found.documents.filter((doc) => doc.slug !== document) })
          status = 204
          body = ''
        } else if (action === 'documents') {
          const doc = found.documents.find((candidate) => candidate.slug === document)
          if (doc) body = { ...doc, text: `# ${doc.title}\n\nLe texte de ${doc.slug}.\n` }
          else {
            status = 404
            body = { error: 'theme_document_not_found', error_args: { slug, document }, detail: 'x' }
          }
        }
      }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(body === '' ? '' : JSON.stringify(body)),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/themes']}>
        <Routes>
          <Route
            path="/themes"
            element={
              <>
                <ThemesPage />
                <Where />
              </>
            }
          />
          <Route
            path="/themes/:slug"
            element={
              <>
                <ThemePage />
                <Where />
              </>
            }
          />
          {/* L'écran propre d'un élément : il suffit de savoir qu'on y est, et qu'il a
              son bouton de retour (celui des écrans de la cartographie, ticket 0a5b6031). */}
          <Route
            path="*"
            element={
              <>
                <BackLink to="/cartographie">← Liste</BackLink>
                <Where />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent
const directory = (name: string) => screen.findByRole('region', { name })
/** La ligne d'un élément dans son répertoire. */
const row = async (dir: string, text: string | RegExp) => {
  const found = within(await directory(dir))
    .getAllByRole('listitem')
    .find((item) => within(item).queryByText(text))
  if (!found) throw new Error(`pas de ligne « ${String(text)} » dans « ${dir} »`)
  return found
}
const written = (calls: { method: string; path: string; body?: string }[]) => calls.filter((call) => call.method !== 'GET')

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Menu Thèmes — la liste et la création (ticket eae7f3df)', () => {
  it('la liste montre le label et la description de chaque thème, et se filtre par texte', async () => {
    setup({ themes: [PARCOURS, theme('facturation', 'Facturation', { description: 'Tout ce qui touche aux factures.', state: 'created' })] })
    const list = await screen.findByRole('list', { name: 'Thèmes' })
    expect(within(list).getByRole('heading', { name: 'Parcours client' })).toBeInTheDocument()
    expect(within(list).getByText('Ce que traverse un client, de la commande à la facture.')).toBeInTheDocument()
    expect(within(list).getByText('7 éléments')).toBeInTheDocument()
    expect(within(list).getByText('1 document local')).toBeInTheDocument()
    expect(within(list).getByRole('link', { name: 'Parcours client' })).toHaveAttribute('href', '/themes/parcours-client')
    expect(within(list).getByText('nouveau')).toBeInTheDocument()
    expect(screen.getByText('2 thèmes')).toBeInTheDocument()
    // Le filtre porte sur le label, la description et le slug ; il est dans l'adresse.
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filtrer les thèmes' }), 'factures')
    await waitFor(() => expect(within(list).queryByRole('heading', { name: 'Parcours client' })).not.toBeInTheDocument())
    expect(within(list).getByRole('heading', { name: 'Facturation' })).toBeInTheDocument()
    expect(screen.getByText('1 sur 2 thèmes')).toBeInTheDocument()
    expect(address()).toBe('/themes?q=factures')
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filtrer les thèmes' }), ' introuvable')
    expect(await screen.findByText('Aucun thème ne correspond au filtre.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Effacer le filtre' }))
    expect(within(list).getByRole('heading', { name: 'Parcours client' })).toBeInTheDocument()
    expect(address()).toBe('/themes')
  })

  it('critère 1 — créer « Parcours client » propose le slug parcours-client, et valider ouvre le thème', async () => {
    const calls = setup({ themes: [] })
    expect(await screen.findByText(/Aucun thème pour l’instant/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Nouveau thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau thème' })
    await userEvent.type(within(dialog).getByLabelText('Label'), 'Parcours client')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('parcours-client')
    await userEvent.type(within(dialog).getByLabelText('Description'), 'De la commande à la facture.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le thème' }))
    // Valider amène dans le thème.
    expect(await screen.findByRole('heading', { level: 1, name: 'Parcours client' })).toBeInTheDocument()
    expect(address()).toBe('/themes/parcours-client')
    const post = calls.find((call) => call.method === 'POST')!
    expect(post.path).toBe(BASE)
    expect(JSON.parse(post.body!)).toEqual({
      slug: 'parcours-client',
      label: 'Parcours client',
      description: 'De la commande à la facture.',
    })
  })

  it('le slug proposé se corrige avant de valider ; un refus du serveur reste dans la fenêtre', async () => {
    const calls = setup({ themes: [], refuse: { status: 409, error: 'theme_slug_taken', error_args: { slug: 'parcours' } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Nouveau thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau thème' })
    expect(within(dialog).getByRole('button', { name: 'Créer le thème' })).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText('Label'), 'Parcours client')
    await userEvent.clear(within(dialog).getByLabelText('Slug'))
    await userEvent.type(within(dialog).getByLabelText('Slug'), 'parcours')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le thème' }))
    expect(await within(dialog).findByRole('alert')).toBeInTheDocument()
    expect(JSON.parse(calls.find((call) => call.method === 'POST')!.body!).slug).toBe('parcours')
    expect(address()).toBe('/themes')
  })

  it('un thème qu’on ne sait pas lire est signalé dans la liste, et ne peut qu’être supprimé', async () => {
    const calls = setup({
      themes: [],
      problems: [{ path: 'themes/casse/manifest.yaml', code: 'theme_unreadable', args: { slug: 'casse' } }],
      unreadable: { casse: 'theme_unreadable' },
    })
    const problems = await screen.findByRole('list', { name: 'Problèmes de lecture des thèmes' })
    expect(within(problems).getByText('themes/casse/manifest.yaml')).toBeInTheDocument()
    await userEvent.click(within(problems).getByRole('link', { name: 'Ouvrir ce thème' }))
    expect(await screen.findByText(/Ce thème ne se lit pas/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer le thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Supprimer le thème' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le thème' }))
    await waitFor(() => expect(address()).toBe('/themes'))
    expect(written(calls).map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${BASE}/casse`])
  })
})

describe('Menu Thèmes — l’écran d’un thème (ticket eae7f3df)', () => {
  it('critère 2 — un thème vide montre un état vide avec le bouton Ajouter', async () => {
    setup({ themes: [theme('vide', 'Vide')], at: '/themes/vide' })
    expect(await screen.findByText(/Ce thème est vide\. Ajoutez-y/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Ajouter' })).toHaveLength(1)
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
    // Le bouton ouvre la fenêtre de recherche.
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter' }))
    expect(screen.getByRole('dialog', { name: 'Ajouter au thème « Vide »' })).toBeInTheDocument()
  })

  it('critère 3 — cocher trois éléments de types différents : chacun apparaît dans le répertoire de son type', async () => {
    const calls = setup({ themes: [theme('vide', 'Vide')], at: '/themes/vide' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter au thème « Vide »' })
    // Une seule recherche, tous types confondus, rangée par type.
    const results = within(dialog).getByRole('region', { name: 'Éléments trouvés' })
    expect(await within(results).findByRole('group', { name: /^Objets de cartographie/ })).toBeInTheDocument()
    expect(within(results).getAllByRole('group').map((group) => group.querySelector('legend')!.textContent)).toEqual([
      'Objets de cartographie 2',
      'Modèles 1',
      'Séquences 1',
      'Processus 1',
      'Décisions 1',
      'Documents 2',
    ])
    expect(within(dialog).getByRole('button', { name: 'Ajouter au thème' })).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /^CRM/ }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /^Vue client/ }))
    // Ce qui est coché le reste quand on cherche autre chose.
    await userEvent.type(within(dialog).getByRole('searchbox', { name: 'Rechercher dans tous les types' }), 'guide')
    await waitFor(() => expect(within(dialog).queryByRole('checkbox', { name: /^CRM/ })).not.toBeInTheDocument())
    expect(calls.some((call) => call.path === `${BASE}/vide/candidats?q=guide`)).toBe(true)
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /^Guide/ }))
    expect(within(dialog).getByText('3 éléments cochés')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter au thème' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const post = calls.find((call) => call.path === `${BASE}/vide/references`)!
    expect(JSON.parse(post.body!)).toEqual({
      references: [
        { type: 'carto_objet', id: 'application/APP-CRM' },
        { type: 'carto_modele', id: 'vue-client' },
        { type: 'documentation', id: 'architecture/guide' },
      ],
    })
    // Chacun dans le répertoire de son type.
    expect(within(await directory('Objets de cartographie')).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
    expect(within(await directory('Modèles')).getByRole('link', { name: 'Vue client' })).toBeInTheDocument()
    expect(within(await directory('Documents')).getByRole('link', { name: 'Guide' })).toBeInTheDocument()
    expect(screen.getAllByRole('region').map((region) => region.getAttribute('aria-label'))).toEqual([
      'Objets de cartographie',
      'Modèles',
      'Documents',
    ])
    expect(screen.getByText('3 éléments')).toBeInTheDocument()
  })

  it('dans la fenêtre Ajouter, ce qui est déjà dans le thème est coché et grisé ; on peut ne chercher qu’un type', async () => {
    const calls = setup({ at: '/themes/parcours-client' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter au thème « Parcours client »' })
    const crm = await within(dialog).findByRole('checkbox', { name: /^CRM/ })
    expect(crm).toBeChecked()
    expect(crm).toBeDisabled()
    expect(crm).toHaveAccessibleName(/déjà dans le thème/)
    const erp = within(dialog).getByRole('checkbox', { name: /^ERP/ })
    expect(erp).not.toBeChecked()
    expect(erp).toBeEnabled()
    expect(within(dialog).getByText('Aucun élément coché')).toBeInTheDocument()
    // Un seul type.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Modèles' }))
    await waitFor(() => expect(within(dialog).queryByRole('checkbox', { name: /^ERP/ })).not.toBeInTheDocument())
    expect(within(dialog).getByRole('checkbox', { name: /^Vue client/ })).toBeInTheDocument()
    expect(calls.some((call) => call.path === `${BASE}/parcours-client/candidats?type=carto_modele`)).toBe(true)
    // Annuler n'écrit rien.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(written(calls)).toEqual([])
  })

  it('les éléments sont rangés par type, chacun avec son pictogramme et un lien vers son écran propre', async () => {
    setup({ at: '/themes/parcours-client' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Parcours client' })).toBeInTheDocument()
    expect(screen.getByText('Ce que traverse un client, de la commande à la facture.')).toBeInTheDocument()
    expect(screen.getAllByRole('region').map((region) => region.getAttribute('aria-label'))).toEqual([
      'Objets de cartographie',
      'Modèles',
      'Séquences',
      'Processus',
      'Décisions',
      'Documents',
    ])
    const link = async (dir: string, name: string) => within(await directory(dir)).getByRole('link', { name })
    // Chaque lien retient d'où l'on vient : l'écran ouvert ramène au thème.
    const BACK = 'retour=%2Fthemes%2Fparcours-client'
    expect(await link('Objets de cartographie', 'CRM')).toHaveAttribute('href', `/cartographie/objets/application/APP-CRM?${BACK}`)
    expect(await link('Modèles', 'Vue client')).toHaveAttribute('href', `/cartographie/modeles/vue-client?${BACK}`)
    expect(await link('Séquences', 'Passer une commande')).toHaveAttribute('href', `/cartographie/sequences/SEQ-COMMANDE?${BACK}`)
    expect(await link('Processus', 'Facturer')).toHaveAttribute('href', `/cartographie/processus/PRC-FACTURER?${BACK}`)
    expect(await link('Décisions', 'Accorder une remise')).toHaveAttribute('href', `/cartographie/decisions/DEC-REMISE?${BACK}`)
    expect(await link('Documents', 'Guide')).toHaveAttribute('href', `/documentation?doc=architecture%2Fguide&${BACK}`)
    // La signalétique : un pictogramme par type, ceux de la Documentation pour les documents.
    expect(within(await row('Objets de cartographie', 'CRM')).getByRole('img', { name: 'Objet de la cartographie' })).toBeInTheDocument()
    expect(within(await row('Modèles', 'Vue client')).getByRole('img', { name: 'Modèle' })).toBeInTheDocument()
    expect(within(await row('Séquences', 'Passer une commande')).getByRole('img', { name: 'Séquence' })).toBeInTheDocument()
    expect(within(await row('Processus', 'Facturer')).getByRole('img', { name: 'Processus' })).toBeInTheDocument()
    expect(within(await row('Décisions', 'Accorder une remise')).getByRole('img', { name: 'Décision' })).toBeInTheDocument()
    expect(within(await row('Documents', 'Guide')).getByRole('img', { name: 'Document local' })).toBeInTheDocument()
    expect(within(await row('Documents', 'Wiki')).getByRole('img', { name: 'Lien externe' })).toBeInTheDocument()
    // Un clic ouvre l'écran propre de l'élément.
    await userEvent.click(await link('Séquences', 'Passer une commande'))
    expect(address()).toBe(`/cartographie/sequences/SEQ-COMMANDE?${BACK}`)
  })

  it('critère 4 — retirer un objet : la confirmation dit que l’original n’est pas supprimé, seule la référence part', async () => {
    const calls = setup({ at: '/themes/parcours-client' })
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer « CRM » du thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Retirer du thème' })
    expect(within(dialog).getByText('« CRM » est retiré du thème « Parcours client ».')).toBeInTheDocument()
    expect(within(dialog).getByText(/L’original n’est pas supprimé/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer du thème' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    // Une seule écriture : le retrait de la référence. Rien n'est supprimé.
    expect(written(calls).map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${BASE}/parcours-client/retraits`])
    expect(JSON.parse(written(calls)[0].body!)).toEqual({ type: 'carto_objet', id: 'application/APP-CRM' })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Objets de cartographie' })).not.toBeInTheDocument())
    expect(screen.getByRole('region', { name: 'Modèles' })).toBeInTheDocument()
  })

  it('critère 5 — une référence cassée est affichée comme telle, avec « Retirer du thème » pour seule action', async () => {
    const calls = setup({ themes: [theme('parcours-client', 'Parcours client', { elements: [CRM, CASSEE] })], at: '/themes/parcours-client' })
    const broken = await row('Objets de cartographie', 'application/APP-DISPARUE')
    expect(within(broken).getByText('référence cassée')).toBeInTheDocument()
    // Pas de lien : elle ne mène nulle part. Une seule action.
    expect(within(broken).queryByRole('link')).not.toBeInTheDocument()
    expect(within(broken).getAllByRole('button').map((button) => button.textContent)).toEqual(['Retirer du thème'])
    await userEvent.click(within(broken).getByRole('button', { name: 'Retirer « application/APP-DISPARUE » du thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Retirer du thème' })
    expect(within(dialog).getByText(/ne mène plus à rien/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer du thème' }))
    await waitFor(() => expect(screen.queryByText('référence cassée')).not.toBeInTheDocument())
    expect(JSON.parse(written(calls)[0].body!)).toEqual({ type: 'carto_objet', id: 'application/APP-DISPARUE' })
    expect(within(await directory('Objets de cartographie')).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
  })

  it('une référence d’un type inconnu se range à part, sans lien, et se retire', async () => {
    setup({
      themes: [theme('parcours-client', 'Parcours client', { elements: [{ type: 'inconnu', id: 'x/y', title: '', exists: false }] })],
      at: '/themes/parcours-client',
    })
    const other = await row('Autres références', 'x/y')
    expect(within(other).queryByRole('link')).not.toBeInTheDocument()
    expect(within(other).getByRole('button', { name: 'Retirer « x/y » du thème' })).toBeInTheDocument()
  })

  it('un document local au thème a son pictogramme, se lit dans le thème, et le retirer dit qu’il sera supprimé', async () => {
    const calls = setup({ at: '/themes/parcours-client' })
    const local = await row('Documents', 'Notes de cadrage')
    // Le pictogramme le distingue d'un document référencé.
    expect(within(local).getByRole('img', { name: 'Document local au thème' })).toBeInTheDocument()
    expect(within(await row('Documents', 'Guide')).queryByRole('img', { name: 'Document local au thème' })).not.toBeInTheDocument()
    // Il se lit ici ; son ouverture est dans l'adresse.
    await userEvent.click(within(local).getByRole('button', { name: 'Notes de cadrage' }))
    expect(address()).toBe('/themes/parcours-client?doc=notes')
    const pane = await screen.findByRole('region', { name: 'Notes de cadrage' })
    expect(await within(pane).findByText(/Le texte de notes\./)).toBeInTheDocument()
    await userEvent.click(within(pane).getByRole('button', { name: 'Retirer du thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Retirer du thème' })
    expect(within(dialog).getByText(/n’existe que dans ce thème/)).toBeInTheDocument()
    expect(within(dialog).getByText(/le document sera supprimé/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le document' }))
    await waitFor(() => expect(screen.queryByText('Notes de cadrage')).not.toBeInTheDocument())
    expect(written(calls).map((call) => `${call.method} ${call.path}`)).toEqual([
      `DELETE ${BASE}/parcours-client/documents/notes`,
    ])
    await waitFor(() => expect(address()).toBe('/themes/parcours-client'))
  })

  it('la vue est portée par l’adresse : filtre, répertoires repliés, sans toucher aux paramètres des autres', async () => {
    setup({ at: '/themes/parcours-client?retour=abc' })
    await directory('Modèles')
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filtrer les éléments du thème' }), 'client')
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Documents' })).not.toBeInTheDocument())
    expect(screen.getByText('1 sur 8 éléments')).toBeInTheDocument()
    expect(address()).toBe('/themes/parcours-client?retour=abc&q=client')
    // Replier un répertoire.
    const toggle = within(await directory('Modèles')).getByRole('button', { name: /^Modèles/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    await userEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(within(await directory('Modèles')).queryByRole('link')).not.toBeInTheDocument()
    expect(address()).toBe('/themes/parcours-client?retour=abc&q=client&replie=carto_modele')
    await userEvent.click(toggle)
    expect(address()).toBe('/themes/parcours-client?retour=abc&q=client')
  })

  it('thème › objet › retour : on revient sur le thème, même filtre et mêmes répertoires repliés (ticket 0a5b6031)', async () => {
    const view = '/themes/parcours-client?q=c&replie=carto_modele'
    setup({ at: view })
    const crm = within(await directory('Objets de cartographie')).getByRole('link', { name: 'CRM' })
    await userEvent.click(crm)
    expect(address()).toBe(`/cartographie/objets/application/APP-CRM?retour=${encodeURIComponent(view)}`)
    // L'écran de l'objet : son bouton de retour mène au thème, et le dit.
    await userEvent.click(screen.getByRole('link', { name: '← Thèmes' }))
    expect(address()).toBe(view)
    expect(await screen.findByRole('searchbox', { name: 'Filtrer les éléments du thème' })).toHaveValue('c')
    expect(within(await directory('Modèles')).getByRole('button', { name: /^Modèles/ })).toHaveAttribute('aria-expanded', 'false')
  })

  it('une adresse partagée retrouve la vue : filtre, répertoire replié, document local ouvert', async () => {
    setup({ at: '/themes/parcours-client?q=e&replie=carto_modele,sequence&doc=notes' })
    expect(await screen.findByRole('searchbox', { name: 'Filtrer les éléments du thème' })).toHaveValue('e')
    expect(within(await directory('Modèles')).getByRole('button', { name: /^Modèles/ })).toHaveAttribute('aria-expanded', 'false')
    expect(within(await directory('Séquences')).getByRole('button', { name: /^Séquences/ })).toHaveAttribute('aria-expanded', 'false')
    expect(within(await directory('Processus')).getByRole('button', { name: /^Processus/ })).toHaveAttribute('aria-expanded', 'true')
    expect(await screen.findByRole('region', { name: 'Notes de cadrage' })).toBeInTheDocument()
    // Un filtre sans résultat le dit, et s'efface.
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filtrer les éléments du thème' }), 'zzz')
    expect(await screen.findByText('Aucun élément du thème ne correspond au filtre.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Effacer le filtre' }))
    expect(address()).toBe('/themes/parcours-client?replie=carto_modele%2Csequence&doc=notes')
  })

  it('modifier le label et la description ; le slug ne change pas', async () => {
    const calls = setup({ at: '/themes/parcours-client' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier le thème' })
    expect(within(dialog).getByText('Le slug « parcours-client » ne change pas.')).toBeInTheDocument()
    await userEvent.clear(within(dialog).getByLabelText('Label'))
    await userEvent.type(within(dialog).getByLabelText('Label'), 'Parcours du client')
    await userEvent.clear(within(dialog).getByLabelText('Description'))
    await userEvent.type(within(dialog).getByLabelText('Description'), 'Nouvelle description.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Parcours du client' })).toBeInTheDocument()
    expect(screen.getByText('Nouvelle description.')).toBeInTheDocument()
    const putCall = written(calls)[0]
    expect(`${putCall.method} ${putCall.path}`).toBe(`PUT ${BASE}/parcours-client`)
    expect(JSON.parse(putCall.body!)).toEqual({ label: 'Parcours du client', description: 'Nouvelle description.' })
    expect(address()).toBe('/themes/parcours-client')
  })

  it('supprimer un thème : la confirmation dit que les originaux restent et que les documents locaux partent', async () => {
    const calls = setup({ at: '/themes/parcours-client' })
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer le thème' }))
    const dialog = screen.getByRole('dialog', { name: 'Supprimer le thème' })
    expect(within(dialog).getByText('Supprimer le thème « Parcours client » ?')).toBeInTheDocument()
    expect(within(dialog).getByText(/ne sont pas supprimés : ils restent à leur place/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Son document local sera supprimé avec lui/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le thème' }))
    await waitFor(() => expect(address()).toBe('/themes'))
    expect(written(calls).map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${BASE}/parcours-client`])
    expect(await screen.findByText(/Aucun thème pour l’instant/)).toBeInTheDocument()
  })

  it('un thème qui n’existe pas le dit', async () => {
    setup({ themes: [], at: '/themes/absent' })
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Thèmes' })).toHaveAttribute('href', '/themes')
    expect(screen.queryByRole('button', { name: 'Supprimer le thème' })).not.toBeInTheDocument()
  })
})

describe('Menu Thèmes — vignettes (04/12/2026)', () => {
  it('par défaut, les éléments sont des vignettes avec lien ; « Liste » revient à la liste, retenue dans l’URL', async () => {
    setup({ at: '/themes/parcours-client' })
    const tiles = within(await directory('Objets de cartographie')).getByRole('list')
    expect(tiles).toHaveClass('theme-tiles')
    expect(within(tiles).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Vignettes' })).toHaveAttribute('aria-checked', 'true')
    await userEvent.click(screen.getByRole('radio', { name: 'Liste' }))
    expect(address()).toContain('affichage=liste')
    expect(screen.getByRole('radio', { name: 'Liste' })).toHaveAttribute('aria-checked', 'true')
    const list = within(await directory('Objets de cartographie')).getByRole('list')
    expect(list).toHaveClass('theme-dir-list')
    expect(within(list).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
  })
})

describe('Menu Thèmes — les droits (ticket eae7f3df)', () => {
  it('sans le droit d’écrire : ni créer, ni ajouter, ni modifier, ni retirer', async () => {
    setup({ capabilities: ['themes:read'], at: '/themes/parcours-client' })
    expect(await directory('Objets de cartographie')).toBeInTheDocument()
    for (const name of ['Ajouter', 'Modifier', 'Supprimer le thème']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByRole('button', { name: /^Retirer/ })).not.toBeInTheDocument()
    // Les éléments restent des liens vers leur écran.
    expect(within(await directory('Objets de cartographie')).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
  })

  it('sans le droit d’écrire, la liste et un thème vide ne proposent rien à créer', async () => {
    setup({ capabilities: ['themes:read'], themes: [] })
    expect(await screen.findByText('Cet espace n’a pas encore de thème.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau thème' })).not.toBeInTheDocument()
  })

  it('écrire dans un autre espace ne donne pas « Nouveau thème » dans celui-ci (ticket 86c29891)', async () => {
    // Contributrice sur un autre espace (union), lectrice sur celui-ci.
    setup({ capabilities: [], union: ['themes:read', 'themes:write'], spaceCaps: ['themes:read'], themes: [] })
    expect(await screen.findByText('Cet espace n’a pas encore de thème.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau thème' })).not.toBeInTheDocument()
  })

  it('le droit d’écrire tenu dans CET espace donne « Nouveau thème » (ticket 86c29891)', async () => {
    setup({ capabilities: [], union: ['themes:read', 'themes:write'], spaceCaps: ['themes:read', 'themes:write'], themes: [] })
    expect(await screen.findByRole('button', { name: 'Nouveau thème' })).toBeInTheDocument()
  })

  it('tant que les droits de l’espace ne sont pas lus, aucun bouton d’écriture (ticket 86c29891)', async () => {
    setup({ capabilities: ['themes:read', 'themes:write'], spaceCaps: 'attente', themes: [] })
    expect(await screen.findByText('Cet espace n’a pas encore de thème.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau thème' })).not.toBeInTheDocument()
  })

  it('un élément que la personne n’a pas le droit de lire est montré sans titre ni lien', async () => {
    setup({ themes: [theme('parcours-client', 'Parcours client', { elements: [CRM, CACHEE] })], at: '/themes/parcours-client' })
    const hidden = await row('Documents', 'secret/plan')
    expect(within(hidden).getByText('non visible')).toBeInTheDocument()
    expect(within(hidden).queryByRole('link')).not.toBeInTheDocument()
    // Elle peut tout de même être retirée du thème.
    expect(within(hidden).getByRole('button', { name: 'Retirer « secret/plan » du thème' })).toBeInTheDocument()
  })
})
