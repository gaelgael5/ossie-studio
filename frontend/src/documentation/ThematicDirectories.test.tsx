import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BackLink } from '../navigation/origin'
import { useThemesRefresh } from '../themes/dialogs'
import { DocumentationPage } from './DocumentationPage'

// Répertoires thématiques (ticket 5c0bd047) : les thèmes dans l'arborescence de la
// Documentation, un répertoire par thème, organisé comme l'écran du thème, avec **tous**
// ses éléments ; un document s'affiche ici, un autre élément s'ouvre dans son écran, d'où
// le retour ramène ici, vue retrouvée.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <div aria-label={`lecture ${label}`}>{initial}</div>
  },
}))

const API = '/api/spaces/s1/branches/b1'
const TREE = `${API}/documentation`

function doc(id: string, nature: 'local' | 'raw_copy' | 'link', title: string, extra: Record<string, unknown> = {}) {
  const cut = id.lastIndexOf('/')
  const file = `documentation/${id}${nature === 'link' ? '.link.yaml' : '.md'}`
  return {
    id,
    directory: cut < 0 ? '' : id.slice(0, cut),
    slug: id.slice(cut + 1),
    nature,
    title,
    path: file,
    files: [file],
    readonly: nature === 'raw_copy',
    problems: [],
    state: null as string | null,
    ...extra,
  }
}

const DIRECTORIES = [{ id: 'architecture', parent: '', slug: 'architecture', title: 'Architecture', state: null }]
// « Principes » est modifié dans le brouillon : son badge suit le document partout.
const PRINCIPES = doc('architecture/principes', 'local', 'Principes', { state: 'modified' })
const GUIDE = doc('architecture/guide-crm', 'raw_copy', 'Guide du CRM', {
  origin: { source: 'crm', path: 'guide.md', state: 'current' },
})
const WIKI = doc('wiki', 'link', 'Wiki', { url: 'https://wiki.example.org/accueil' })
const DOCUMENTS = [PRINCIPES, GUIDE, WIKI]
const TEXTS: Record<string, string> = { 'architecture/principes': '# Principes\n\nUn texte.\n' }

const CONTRACTS = [
  {
    key: 'CTR-COMMANDES',
    name: 'Commandes',
    documents: [{ key: 'authentification', subject: 'S’authentifier', nature: 'local', source: '', path: '', available: true }],
  },
]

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
  elements: Element[]
  documents: LocalDoc[]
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
const VUE: Element = { type: 'carto_modele', id: 'vue-client', title: 'Vue client', exists: true }
const COMMANDE: Element = { type: 'sequence', id: 'SEQ-COMMANDE', title: 'Passer une commande', exists: true }
const FACTURER: Element = { type: 'processus', id: 'PRC-FACTURER', title: 'Facturer', exists: true }
const REMISE: Element = { type: 'decision', id: 'DEC-REMISE', title: 'Accorder une remise', exists: true }
const REF_PRINCIPES: Element = { type: 'documentation', id: 'architecture/principes', title: 'Principes', exists: true, nature: 'local' }
const REF_WIKI: Element = {
  type: 'documentation',
  id: 'wiki',
  title: 'Wiki',
  exists: true,
  nature: 'link',
  url: 'https://wiki.example.org/accueil',
}
const CASSEE: Element = { type: 'carto_objet', id: 'application/APP-DISPARUE', title: '', exists: false }
const CACHEE: Element = { type: 'documentation', id: 'secret/plan', title: '', exists: null }
const INCONNUE: Element = { type: 'inconnu', id: 'x/y', title: '', exists: false }
const NOTES: LocalDoc = { slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: 'created' }

function theme(slug: string, label: string, extra: Partial<Theme> = {}): Theme {
  return { slug, label, elements: [], documents: [], ...extra }
}

/** Un thème qui a de tout — dans l'ordre où le serveur le rend —, et un thème vide. */
const PARCOURS = theme('parcours-client', 'Parcours client', {
  elements: [CRM, VUE, COMMANDE, FACTURER, REMISE, REF_PRINCIPES, REF_WIKI],
  documents: [NOTES],
})
const THEMES = [PARCOURS, theme('zone-vide', 'Zone vide')]

interface Options {
  at?: string
  themes?: Theme[]
  capabilities?: string[]
}

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

/** Une écriture sur un thème, faite pendant que la Documentation est ouverte (« Ajouter
 *  dans un thème »…) : toutes passent par `useThemesRefresh`. */
function ThemeWrite() {
  const refresh = useThemesRefresh()
  return (
    <button type="button" onClick={() => void refresh()}>
      écriture sur un thème
    </button>
  )
}

function setup(options: Options = {}) {
  const calls: string[] = []
  // Ce que le serveur sait des thèmes : un test le change pour dire « un élément est ajouté ».
  const server = { themes: options.themes ?? THEMES }
  const capabilities = options.capabilities ?? ['documentation:read', 'documentation:write', 'themes:read', 'cartographie:read']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${path}`)
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === TREE) {
        body = { directories: DIRECTORIES, documents: DOCUMENTS, problems: [], contracts: CONTRACTS, themes: server.themes }
      } else if (path.startsWith(`${TREE}/documents/`)) {
        const id = decodeURIComponent(path.slice(`${TREE}/documents/`.length))
        const found = DOCUMENTS.find((d) => d.id === id)
        if (found) body = { ...found, text: TEXTS[id] ?? '' }
        else {
          status = 404
          body = { error: 'documentation_not_found', error_args: { id }, detail: 'x' }
        }
      } else if (path === `${API}/themes/parcours-client/documents/notes`) {
        body = { ...NOTES, text: '# Notes de cadrage\n\nLe texte des notes.\n' }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/documentation']}>
        <Routes>
          <Route
            path="/documentation"
            element={
              <>
                <DocumentationPage />
                <ThemeWrite />
                <Where />
              </>
            }
          />
          {/* Un autre écran — celui d'un objet, d'un modèle, d'un thème : il suffit de savoir
              qu'on y est, et qu'il a son bouton de retour (ticket 0a5b6031). */}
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
  return { calls, server }
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent
const tree = () => screen.findByRole('tree', { name: 'Arborescence de la documentation' })
const item = async (name: RegExp | string) => within(await tree()).getByRole('treeitem', { name })
/** Une ligne dans le répertoire d'un thème (un document y porte le même nom qu'à sa place). */
const inTheme = async (name: RegExp | string, themeLabel = /^Parcours client/) =>
  within(await item(themeLabel)).getByRole('treeitem', { name })
/** Les lignes d'un niveau, sous une ligne : leur nom, dans l'ordre de l'écran. */
const names = (under: HTMLElement, level: number) =>
  within(under)
    .getAllByRole('treeitem')
    .filter((el) => el.getAttribute('aria-level') === String(level))
    .map((el) => el.getAttribute('aria-label'))
const search = () => screen.findByRole('searchbox', { name: /Rechercher un document/ })
const VIRTUAL = ' (répertoire virtuel)'
const CRM_ROW = '/documentation?doc=%40themes%2Fparcours-client%2Fcarto_objet%2Fapplication%2FAPP-CRM'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Documentation — répertoires thématiques (ticket 5c0bd047)', () => {
  it('un répertoire « Thèmes », un répertoire par thème, organisé comme l’écran du thème, avec tous ses éléments', async () => {
    setup()
    // Les vrais répertoires, puis les répertoires virtuels, puis les documents de la racine.
    expect(names(await item(/^Documentation/), 2)).toEqual([
      'Architecture',
      `Contrats${VIRTUAL}`,
      `Thèmes${VIRTUAL}`,
      'Wiki (Lien externe)',
    ])
    // Un répertoire par thème, même vide.
    expect(names(await item(/^Thèmes/), 3)).toEqual([`Parcours client${VIRTUAL}`, `Zone vide${VIRTUAL}`])
    expect(await item(/^Zone vide/)).not.toHaveAttribute('aria-expanded')
    // Dedans : un répertoire par type, dans l'ordre de l'écran du thème — pas l'ordre des noms.
    const parcours = await item(/^Parcours client/)
    expect(names(parcours, 4)).toEqual(
      ['Objets de cartographie', 'Modèles', 'Séquences', 'Processus', 'Décisions', 'Documents'].map((title) => title + VIRTUAL),
    )
    // Tous les éléments : objet, modèle, séquence, processus, décision, documents référencés,
    // document local au thème (rangé avec les documents).
    expect(names(parcours, 5)).toEqual([
      'CRM (Objet de la cartographie)',
      'Vue client (Modèle)',
      'Passer une commande (Séquence)',
      'Facturer (Processus)',
      'Accorder une remise (Décision)',
      'Notes de cadrage (Document local au thème)',
      'Principes (Document local)',
      'Wiki (Lien externe)',
    ])
    // Le compte des documents de l'espace : trois vrais, un de contrat, un local au thème —
    // une référence n'est pas un document de plus.
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('5 documents')
  })

  it('chaque élément porte la même signalétique qu’ailleurs : pictogramme de son type, état dans le brouillon', async () => {
    setup()
    const icon = async (row: string, name: string) => within(await inTheme(row)).getByRole('img', { name })
    expect(await icon('CRM (Objet de la cartographie)', 'Objet de la cartographie')).toBeInTheDocument()
    expect(await icon('Vue client (Modèle)', 'Modèle')).toBeInTheDocument()
    expect(await icon('Passer une commande (Séquence)', 'Séquence')).toBeInTheDocument()
    expect(await icon('Facturer (Processus)', 'Processus')).toBeInTheDocument()
    expect(await icon('Accorder une remise (Décision)', 'Décision')).toBeInTheDocument()
    expect(await icon('Principes (Document local)', 'Document local')).toBeInTheDocument()
    expect(await icon('Wiki (Lien externe)', 'Lien externe')).toBeInTheDocument()
    expect(await icon('Notes de cadrage (Document local au thème)', 'Document local au thème')).toBeInTheDocument()
    // L'état d'un document référencé est celui de l'original ; un document local a le sien.
    expect(within(await inTheme('Principes (Document local)')).getByText('non publié')).toBeInTheDocument()
    expect(within(await inTheme('Notes de cadrage (Document local au thème)')).getByText('nouveau')).toBeInTheDocument()
    // Un lien externe référencé s'ouvre comme à sa place : dans un nouvel onglet.
    expect(within(await inTheme('Wiki (Lien externe)')).getByRole('link', { name: 'Wiki' })).toHaveAttribute(
      'href',
      'https://wiki.example.org/accueil',
    )
  })

  it('aucun thème, ou pas le droit de les lire : pas de répertoire « Thèmes »', async () => {
    setup({ themes: [] })
    await item(/^Architecture/)
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Thèmes/ })).not.toBeInTheDocument()
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('4 documents')
  })

  it('un élément ajouté à un thème apparaît dans l’arborescence de la Documentation, sans autre action', async () => {
    const { server } = setup({ themes: [theme('parcours-client', 'Parcours client', { elements: [CRM] })] })
    expect(names(await item(/^Parcours client/), 5)).toEqual(['CRM (Objet de la cartographie)'])
    // Un modèle est ajouté au thème pendant que la Documentation est ouverte : l'écriture
    // fait relire l'arborescence, rien d'autre à faire.
    server.themes = [theme('parcours-client', 'Parcours client', { elements: [CRM, VUE] })]
    await userEvent.click(screen.getByRole('button', { name: 'écriture sur un thème' }))
    expect(await inTheme('Vue client (Modèle)')).toBeInTheDocument()
    expect(names(await item(/^Parcours client/), 4)).toEqual([`Objets de cartographie${VIRTUAL}`, `Modèles${VIRTUAL}`])
    // Aucun fichier sous `documentation/` : le compte des documents n'a pas bougé.
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('4 documents')
  })

  it('un élément ajouté depuis l’écran du thème est là au retour dans la Documentation, sans recharger', async () => {
    const { server } = setup({
      themes: [theme('parcours-client', 'Parcours client', { elements: [CRM] })],
      at: '/documentation?dir=@themes/parcours-client',
    })
    await userEvent.click(await screen.findByRole('link', { name: 'Ouvrir le thème' }))
    expect(address()).toBe(`/themes/parcours-client?retour=${encodeURIComponent('/documentation?dir=@themes/parcours-client')}`)
    // Sur l'écran du thème, on ajoute une séquence et un document local.
    server.themes = [theme('parcours-client', 'Parcours client', { elements: [CRM, COMMANDE], documents: [NOTES] })]
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(await inTheme('Passer une commande (Séquence)')).toBeInTheDocument()
    expect(await inTheme('Notes de cadrage (Document local au thème)')).toBeInTheDocument()
    // Le répertoire du thème, resté choisi, les compte.
    const list = await screen.findByRole('table', { name: 'Contenu de « Parcours client »' })
    await waitFor(() => expect(within(list).getAllByRole('row')).toHaveLength(4))
    expect(within(list).getAllByText('Répertoire virtuel · 1 élément')).toHaveLength(3)
  })

  it('Documentation › thème › objet de cartographie › retour : même thème, même dépliage, mêmes filtres', async () => {
    setup()
    // Un filtre, un répertoire replié, un objet du thème choisi.
    await userEvent.type(await search(), 'crm')
    const architecture = await item(/^Architecture/)
    act(() => architecture.focus())
    await userEvent.keyboard('{ArrowLeft}')
    await waitFor(async () => expect(await item(/^Architecture/)).toHaveAttribute('aria-expanded', 'false'))
    await userEvent.click(within(await inTheme('CRM (Objet de la cartographie)')).getByText('CRM'))
    const origin = address()
    expect(origin).toBe(`/documentation?q=crm&replie=architecture&doc=${CRM_ROW.slice(CRM_ROW.indexOf('=') + 1)}`)
    // L'objet ne s'affiche pas ici : un lien l'ouvre dans son écran, qui sait d'où l'on vient.
    const pane = await screen.findByRole('region', { name: 'CRM' })
    expect(within(pane).getByText(/Objet de la cartographie · Application/)).toBeInTheDocument()
    await userEvent.click(within(pane).getByRole('link', { name: 'Ouvrir l’objet' }))
    expect(address()).toBe(`/cartographie/objets/application/APP-CRM?retour=${encodeURIComponent(origin!)}`)
    // Le retour de l'écran de l'objet ramène à la Documentation, sur ce thème, vue retrouvée.
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(origin)
    expect(await search()).toHaveValue('crm')
    expect(await item(/^Architecture/)).toHaveAttribute('aria-expanded', 'false')
    expect(await item(/^Parcours client/)).toHaveAttribute('aria-expanded', 'true')
    expect(await inTheme('CRM (Objet de la cartographie)')).toHaveAttribute('aria-selected', 'true')
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Vue client/ })).not.toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'CRM' })).toBeInTheDocument()
  })

  it('après un rechargement de la page sur l’objet, le retour ramène au même thème, même vue', async () => {
    const origin = `${CRM_ROW}&replie=%40themes%2Fparcours-client%2Fcarto_modele%2Carchitecture`
    setup({ at: `/cartographie/objets/application/APP-CRM?retour=${encodeURIComponent(origin)}` })
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(origin)
    expect(await inTheme('CRM (Objet de la cartographie)')).toHaveAttribute('aria-selected', 'true')
    expect(await item(/^Architecture/)).toHaveAttribute('aria-expanded', 'false')
    expect(await inTheme(/^Modèles/)).toHaveAttribute('aria-expanded', 'false')
    expect(await inTheme(/^Séquences/)).toHaveAttribute('aria-expanded', 'true')
  })

  it('chaque type d’élément s’ouvre dans son propre écran, avec le retour ; Entrée choisit la ligne', async () => {
    setup()
    const opens = async (row: string, title: string, link: string, to: string) => {
      const line = await inTheme(row)
      act(() => line.focus())
      await userEvent.keyboard('{Enter}')
      const pane = await screen.findByRole('region', { name: title })
      expect(within(pane).getByRole('link', { name: link })).toHaveAttribute('href', `${to}?retour=${encodeURIComponent(address()!)}`)
      // Le thème lui-même s'ouvre aussi d'ici.
      expect(within(pane).getByRole('link', { name: 'Ouvrir le thème' })).toHaveAttribute(
        'href',
        `/themes/parcours-client?retour=${encodeURIComponent(address()!)}`,
      )
      expect(within(pane).getByText(/Thème « Parcours client »/)).toBeInTheDocument()
    }
    await opens('Vue client (Modèle)', 'Vue client', 'Ouvrir le modèle', '/cartographie/modeles/vue-client')
    expect(address()).toBe('/documentation?doc=%40themes%2Fparcours-client%2Fcarto_modele%2Fvue-client')
    await opens('Passer une commande (Séquence)', 'Passer une commande', 'Ouvrir la séquence', '/cartographie/sequences/SEQ-COMMANDE')
    await opens('Facturer (Processus)', 'Facturer', 'Ouvrir le processus', '/cartographie/processus/PRC-FACTURER')
    await opens('Accorder une remise (Décision)', 'Accorder une remise', 'Ouvrir la décision', '/cartographie/decisions/DEC-REMISE')
  })

  it('une référence cassée apparaît comme telle, sans erreur', async () => {
    const { calls } = setup({ themes: [theme('parcours-client', 'Parcours client', { elements: [CRM, CASSEE, CACHEE, INCONNUE] })] })
    // Dans l'arborescence : son identité, son état, pas de pictogramme parlant.
    const broken = await inTheme('application/APP-DISPARUE (référence cassée)')
    expect(within(broken).getByText('référence cassée')).toBeInTheDocument()
    expect(within(broken).queryByRole('img')).not.toBeInTheDocument()
    // Une référence qu'on n'a pas le droit de lire : « non visible », sans rien dire de plus.
    const hidden = await inTheme('secret/plan (non visible)')
    expect(within(hidden).getByText('non visible')).toBeInTheDocument()
    // Une référence d'un type inconnu se range à part, comme sur l'écran du thème.
    expect(names(await item(/^Parcours client/), 4)).toEqual(
      ['Objets de cartographie', 'Documents', 'Autres références'].map((title) => title + VIRTUAL),
    )
    expect(names(await inTheme(/^Autres références/), 5)).toEqual(['x/y (référence cassée)'])
    // La choisir la montre telle quelle : aucun lien vers l'élément, aucune lecture, aucune erreur.
    await userEvent.click(within(broken).getByText('application/APP-DISPARUE'))
    const pane = await screen.findByRole('region', { name: 'application/APP-DISPARUE' })
    expect(within(pane).getByText('référence cassée')).toBeInTheDocument()
    expect(within(pane).getByText(/L’élément n’existe plus à cet emplacement/)).toBeInTheDocument()
    expect(within(pane).getByText('carto_objet · application/APP-DISPARUE')).toBeInTheDocument()
    expect(within(pane).getAllByRole('link').map((link) => link.textContent)).toEqual(['Ouvrir le thème'])
    await userEvent.click(within(await inTheme('secret/plan (non visible)')).getByText('secret/plan'))
    const veiled = await screen.findByRole('region', { name: 'secret/plan' })
    expect(within(veiled).getByText(/Vous n’avez pas le droit de lire cet élément/)).toBeInTheDocument()
    expect(within(veiled).getAllByRole('link').map((link) => link.textContent)).toEqual(['Ouvrir le thème'])
    await userEvent.click(within(await inTheme('x/y (référence cassée)')).getByText('x/y'))
    expect(await screen.findByRole('region', { name: 'x/y' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    // Seules lectures permises : la session, l'arbre, et les droits dans l'espace (ticket 86c29891).
    const reads = new Set(['GET /api/session', `GET ${TREE}`, 'GET /api/spaces/s1/me'])
    expect(calls.filter((call) => !reads.has(call))).toEqual([])
    // Dans la liste du répertoire aussi.
    await userEvent.click(within(await inTheme(/^Objets de cartographie/)).getByText('Objets de cartographie'))
    const list = await screen.findByRole('table', { name: 'Contenu de « Objets de cartographie »' })
    expect(within(list).getByText('référence cassée')).toBeInTheDocument()
    expect(within(list).getByText('Objet de la cartographie', { selector: 'td' })).toBeInTheDocument()
  })

  it('une ligne de thème retirée entre-temps ramène au répertoire le plus proche, sans erreur', async () => {
    setup({ at: '/documentation?doc=@themes/parcours-client/carto_objet/application/APP-PARTIE' })
    expect(await screen.findByText(/« @themes\/parcours-client\/carto_objet\/application\/APP-PARTIE » n’existe plus/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Objets de cartographie' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('un document référencé s’ouvre dans la Documentation, à son emplacement dans le thème, avec ses actions', async () => {
    const { calls } = setup()
    await userEvent.click(within(await inTheme('Principes (Document local)')).getByText('Principes'))
    expect(address()).toBe('/documentation?doc=%40themes%2Fparcours-client%2Fdocumentation%2Farchitecture%2Fprincipes')
    // Le vrai document, lu par l'API de la Documentation.
    expect(await screen.findByLabelText('lecture Principes')).toHaveTextContent('Un texte.')
    expect(calls).toContain(`GET ${TREE}/documents/architecture/principes`)
    // La ligne du thème reste choisie ; le fil dit où l'on est, dans le thème.
    expect(await inTheme('Principes (Document local)')).toHaveAttribute('aria-selected', 'true')
    expect(within(await item(/^Architecture/)).getByRole('treeitem', { name: /^Principes/ })).toHaveAttribute('aria-selected', 'false')
    const trail = screen.getByRole('navigation', { name: 'Emplacement' })
    expect(within(trail).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Documentation',
      'Thèmes',
      'Parcours client',
      'Documents',
    ])
    expect(screen.getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
    // Le fil ramène au répertoire du thème.
    await userEvent.click(within(trail).getByRole('button', { name: 'Parcours client' }))
    expect(address()).toBe('/documentation?dir=%40themes%2Fparcours-client')
  })

  it('un document local au thème se lit ici, et mène au thème avec le retour', async () => {
    const { calls } = setup()
    await userEvent.click(within(await inTheme('Notes de cadrage (Document local au thème)')).getByText('Notes de cadrage'))
    expect(address()).toBe('/documentation?doc=%40themes%2Fparcours-client%2Fdocumentation%2F%40local%2Fnotes')
    const pane = await screen.findByRole('region', { name: 'Notes de cadrage' })
    expect(await within(pane).findByLabelText('lecture Notes de cadrage')).toHaveTextContent('Le texte des notes.')
    expect(calls).toContain(`GET ${API}/themes/parcours-client/documents/notes`)
    expect(within(pane).getByText('themes/parcours-client/notes.md')).toBeInTheDocument()
    expect(within(pane).getByText('nouveau')).toBeInTheDocument()
    // Il vit dans le thème : on ne le modifie, ne le déplace ni ne le supprime d'ici.
    expect(within(pane).queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(within(pane).queryByRole('button', { name: 'Déplacer' })).not.toBeInTheDocument()
    expect(within(pane).queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    expect(within(pane).getByRole('link', { name: 'Ouvrir le thème' })).toHaveAttribute(
      'href',
      `/themes/parcours-client?doc=notes&retour=${encodeURIComponent(address()!)}`,
    )
  })

  it('dans un répertoire thématique on ne crée, ne renomme ni ne supprime rien ; il mène au thème, avec le retour', async () => {
    const view = '/documentation?dir=@themes/parcours-client&nature=local&replie=architecture'
    setup({ at: view })
    expect(await screen.findByRole('heading', { level: 2, name: 'Parcours client' })).toBeInTheDocument()
    expect(screen.getByText(/les éléments de ce thème, montrés ici sans être copiés ni déplacés/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Renommer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    // Un nouveau document se range à la racine, jamais dans le répertoire thématique.
    await userEvent.click(screen.getByRole('button', { name: '+ Document' }))
    const dialog = screen.getByRole('dialog')
    const directory = within(dialog).getByLabelText('Répertoire')
    expect(directory).toHaveValue('')
    expect(within(directory).getAllByRole('option').map((o) => o.textContent)).toEqual(['Racine de la documentation', 'Architecture'])
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    // Le thème s'ouvre d'ici ; son retour ramène à cette vue, filtre et dépliage compris.
    await userEvent.click(screen.getByRole('link', { name: 'Ouvrir le thème' }))
    expect(address()).toBe(`/themes/parcours-client?retour=${encodeURIComponent(view)}`)
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(view)
    expect(await screen.findByRole('button', { name: 'Locaux' })).toHaveAttribute('aria-pressed', 'true')
    expect(await item(/^Architecture/)).toHaveAttribute('aria-expanded', 'false')
    expect(await item(/^Parcours client/)).toHaveAttribute('aria-selected', 'true')
  })

  it('le répertoire « Thèmes » et celui d’un thème listent leur contenu, compté en éléments', async () => {
    setup({ at: '/documentation?dir=@themes' })
    expect(await screen.findByRole('heading', { level: 2, name: 'Thèmes' })).toBeInTheDocument()
    expect(screen.getByText(/les thèmes de l’espace, un répertoire par thème/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Ouvrir le thème' })).not.toBeInTheDocument()
    const themes = screen.getByRole('table', { name: 'Contenu de « Thèmes »' })
    expect(within(themes).getByText('Répertoire virtuel · 8 éléments')).toBeInTheDocument()
    expect(within(themes).getByText('Répertoire virtuel · 0 élément')).toBeInTheDocument()
    await userEvent.click(within(themes).getByText('Parcours client'))
    expect(address()).toBe('/documentation?dir=%40themes%2Fparcours-client')
    const types = await screen.findByRole('table', { name: 'Contenu de « Parcours client »' })
    expect(within(types).getByText('Répertoire virtuel · 3 éléments')).toBeInTheDocument()
    // Un répertoire par type : sa liste montre ses éléments, chacun dit ce qu'il est.
    await userEvent.click(within(types).getByText('Documents'))
    const documents = await screen.findByRole('table', { name: 'Contenu de « Documents »' })
    const cells = within(documents)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell'))
    expect(cells.map(([, kind]) => kind.textContent)).toEqual(['Document local au thème', 'Document local', 'Lien externe'])
    expect(within(cells[0][0]).getByText('nouveau')).toBeInTheDocument()
    expect(within(cells[1][0]).getByText('non publié')).toBeInTheDocument()
    // Un type de répertoire mène aussi au thème.
    expect(screen.getByRole('link', { name: 'Ouvrir le thème' })).toBeInTheDocument()
  })

  it('un filtre de nature ne retient que les documents ; le texte cherché s’applique à tous les éléments', async () => {
    setup()
    await inTheme('CRM (Objet de la cartographie)')
    // « Locaux » : le document référencé et le document local au thème restent ; l'objet,
    // le modèle, le lien s'effacent.
    await userEvent.click(screen.getByRole('button', { name: 'Locaux' }))
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^CRM/ })).not.toBeInTheDocument())
    expect(names(await item(/^Parcours client/), 5)).toEqual(['Notes de cadrage (Document local au thème)', 'Principes (Document local)'])
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Zone vide/ })).not.toBeInTheDocument()
    expect(screen.getByText('3 sur 5 documents')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Locaux' }))
    // Le texte : le nom du type d'un objet, l'identité d'un élément, le label du thème.
    await userEvent.type(await search(), 'application')
    await waitFor(async () => expect(names(await item(/^Parcours client/), 5)).toEqual(['CRM (Objet de la cartographie)']))
    await userEvent.clear(await search())
    await userEvent.type(await search(), 'seq-commande')
    await waitFor(async () => expect(names(await item(/^Parcours client/), 5)).toEqual(['Passer une commande (Séquence)']))
    // Seuls des éléments de thème répondent : on les voit, le compte dit qu'aucun n'est un document.
    expect(screen.getByText('0 sur 5 documents')).toBeInTheDocument()
    expect(screen.queryByText('Aucun document ne correspond aux filtres.')).not.toBeInTheDocument()
    await userEvent.clear(await search())
    await userEvent.type(await search(), 'parcours')
    await waitFor(async () => expect(names(await item(/^Parcours client/), 5)).toHaveLength(8))
  })
})
