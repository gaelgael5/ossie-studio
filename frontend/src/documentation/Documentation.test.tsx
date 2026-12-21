import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, RouterProvider, Routes, createMemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DocumentationPage } from './DocumentationPage'

// Espace Documentation (epic 7609b4d5, ticket ecd59686) : arborescence, pictogrammes,
// filtres, documents locaux, liens externes, copies de raw en lecture seule, répertoires.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({
    initial,
    editable = true,
    onChange,
    onReady,
    label,
  }: {
    initial: string
    editable?: boolean
    onChange?: (markdown: string) => void
    onReady: (handle: { getMarkdown: () => string }) => void
    label: string
  }) {
    if (!editable) return <div aria-label={`lecture ${label}`}>{initial}</div>
    return (
      <textarea
        aria-label={`éditeur ${label}`}
        defaultValue={initial}
        ref={(el) => {
          if (el) onReady({ getMarkdown: () => el.value })
        }}
        onChange={(e) => onChange?.(e.target.value)}
      />
    )
  },
}))

// Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`) et
// celles de l'espace regardé (`/api/spaces/s1/me`). `caps` null : la réponse par défaut.
const SPACE = { union: [] as string[], caps: null as string[] | null }
afterEach(() => {
  SPACE.union = []
  SPACE.caps = null
})

const BASE = '/api/spaces/s1/branches/b1/documentation'
const CONTRATS = '/api/spaces/s1/branches/b1/contrats'

interface Dir {
  id: string
  parent: string
  slug: string
  title: string
  state: string | null
}

interface Doc {
  id: string
  directory: string
  slug: string
  nature: 'local' | 'raw_copy' | 'link'
  title: string
  path: string
  files: string[]
  readonly: boolean
  problems: unknown[]
  state: string | null
  url?: string
  origin?: { source: string; path: string; state: string }
}

function dir(id: string, title: string, extra: Partial<Dir> = {}): Dir {
  const cut = id.lastIndexOf('/')
  return { id, parent: cut < 0 ? '' : id.slice(0, cut), slug: id.slice(cut + 1), title, state: null, ...extra }
}

function doc(id: string, nature: Doc['nature'], title: string, extra: Record<string, unknown> = {}): Doc {
  const cut = id.lastIndexOf('/')
  const file = `documentation/${id}${nature === 'link' ? '.link.yaml' : '.md'}`
  return {
    id,
    directory: cut < 0 ? '' : id.slice(0, cut),
    slug: id.slice(cut + 1),
    nature,
    title,
    path: file,
    files: nature === 'raw_copy' ? [file, `documentation/${id}.extend.yaml`] : [file],
    readonly: nature === 'raw_copy',
    problems: [],
    state: null,
    ...extra,
  }
}

const DIRECTORIES = [dir('architecture', 'Architecture'), dir('vide', 'Vide')]
const PRINCIPES = doc('architecture/principes', 'local', 'Principes')
const COPIE = doc('architecture/guide-crm', 'raw_copy', 'Guide du CRM', {
  origin: { source: 'crm', path: 'guide.md', state: 'current' },
})
const WIKI = doc('wiki', 'link', 'Wiki', { url: 'https://wiki.example.org/accueil' })
const DOCUMENTS = [PRINCIPES, COPIE, WIKI]
const TEXTS: Record<string, string> = {
  'architecture/principes': '# Principes\n\nUn texte.\n',
  'architecture/guide-crm': '# Guide du CRM\n\nCopié.\n',
}

interface Options {
  capabilities?: string[]
  at?: string
  directories?: unknown[]
  documents?: unknown[]
  problems?: unknown[]
  /** Les contrats documentés (répertoire virtuel, ticket cdebc9cc). */
  contracts?: unknown[]
  refuse?: { status: number; error: string; error_args: Record<string, unknown> }
  /** Un historique sous un routeur de données : la garde de sortie y est montée, et
   *  `router` permet « Précédent » et « Suivant » (ticket 0820f4ac). */
  history?: { entries: string[]; index: number }
}

let router: ReturnType<typeof createMemoryRouter> | null = null

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function setup(options: Options = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['documentation:read', 'documentation:write']
  let directories = (options.directories ?? DIRECTORIES) as Dir[]
  let documents = (options.documents ?? DOCUMENTS) as Doc[]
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
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: SPACE.union }
      else if (path === '/api/spaces/s1/me' && SPACE.caps) body = { capabilities: SPACE.caps }
      else if (path === BASE) body = { directories, documents, problems: options.problems ?? [], contracts: options.contracts ?? [] }
      else if (path.startsWith(`${CONTRATS}/`)) {
        // Le document d'un contrat, lu par l'API de l'espace Contrats.
        const [contract, , key] = path.slice(CONTRATS.length + 1).split('/')
        const written = key === 'authentification'
        body = {
          key,
          subject: written ? 'S’authentifier' : 'Guide',
          version: '',
          origin: written ? 'written' : 'raw',
          source: written ? '' : 'crm',
          path: written ? '' : 'guides/crm.md',
          editable: written,
          available: true,
          text: `# Texte de ${contract}/${key}\n`,
        }
      }
      else if (path === `${BASE}/documents` && method === 'POST') {
        if (options.refuse) refused()
        else {
          const req = JSON.parse(String(init?.body)) as { directory: string; slug: string; nature: 'local' | 'link'; title: string; url?: string }
          const id = req.directory ? `${req.directory}/${req.slug}` : req.slug
          const created = doc(id, req.nature, req.title, { state: 'created', ...(req.nature === 'link' ? { url: req.url } : {}) })
          documents = [...documents, created]
          TEXTS[id] = `# ${req.title}\n`
          status = 201
          body = { ...created, text: req.nature === 'link' ? '' : TEXTS[id], revision: 'r1' }
        }
      } else if (path === `${BASE}/deplacements` && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { id: string; directory: string }
        const moved = documents.find((d) => d.id === req.id)!
        const id = req.directory ? `${req.directory}/${moved.slug}` : moved.slug
        const next = { ...moved, id, directory: req.directory }
        documents = documents.map((d) => (d.id === req.id ? next : d))
        body = { ...next, text: '', revision: 'r1' }
      } else if (path === `${BASE}/rafraichissements` && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { id: string }
        const copy = documents.find((d) => d.id === req.id)!
        const next = { ...copy, state: 'modified', origin: { ...copy.origin!, state: 'current' } }
        documents = documents.map((d) => (d.id === req.id ? next : d))
        TEXTS[req.id] = '# Guide du CRM\n\nVersion 2.\n'
        body = { ...next, text: TEXTS[req.id], revision: 'r1' }
      } else if (path.startsWith(`${BASE}/documents/`)) {
        const id = decodeURIComponent(path.slice(`${BASE}/documents/`.length))
        const found = documents.find((d) => d.id === id)
        if (method === 'DELETE') {
          documents = documents.filter((d) => d.id !== id)
          status = 204
          body = ''
        } else if (method === 'PUT') {
          if (options.refuse) refused()
          else {
            const req = JSON.parse(String(init?.body)) as { text?: string; title?: string; url?: string }
            if (req.text !== undefined) TEXTS[id] = req.text
            const next = { ...found!, state: 'modified', ...(req.title ? { title: req.title } : {}), ...(req.url ? { url: req.url } : {}) }
            documents = documents.map((d) => (d.id === id ? next : d))
            body = { ...next, text: TEXTS[id] ?? '', revision: 'r1' }
          }
        } else if (found) body = { ...found, text: TEXTS[id] ?? '' }
        else {
          status = 404
          body = { error: 'documentation_not_found', error_args: { id }, detail: 'x' }
        }
      } else if (path === `${BASE}/repertoires` && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { parent: string; slug: string; title: string }
        const created = dir(req.parent ? `${req.parent}/${req.slug}` : req.slug, req.title, { state: 'created' })
        directories = [...directories, created]
        status = 201
        body = { ...created, revision: 'r1' }
      } else if (path.startsWith(`${BASE}/repertoires/`)) {
        const id = decodeURIComponent(path.slice(`${BASE}/repertoires/`.length).split('?')[0])
        if (method === 'DELETE') {
          directories = directories.filter((d) => d.id !== id && !d.id.startsWith(`${id}/`))
          documents = documents.filter((d) => d.directory !== id && !d.directory.startsWith(`${id}/`))
          status = 204
          body = ''
        } else {
          const req = JSON.parse(String(init?.body)) as { title: string }
          directories = directories.map((d) => (d.id === id ? { ...d, title: req.title } : d))
          body = { ...directories.find((d) => d.id === id)!, revision: 'r1' }
        }
      }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(body === '' ? '' : JSON.stringify(body)),
      })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (options.history) {
    const page = (
      <>
        <DocumentationPage />
        <Where />
      </>
    )
    router = createMemoryRouter([{ path: '/documentation', element: page }], {
      initialEntries: options.history.entries,
      initialIndex: options.history.index,
    })
    render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    return calls
  }
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[options.at ?? '/documentation']}>
        <Routes>
          <Route
            path="/documentation"
            element={
              <>
                <DocumentationPage />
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

const tree = () => screen.findByRole('tree', { name: 'Arborescence de la documentation' })
const item = async (name: RegExp) => within(await tree()).getByRole('treeitem', { name })
const address = () => screen.getByRole('status', { name: 'adresse' }).textContent

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Espace Documentation — arborescence (ticket ecd59686)', () => {
  it('un espace sans documentation invite à créer un document ou un répertoire', async () => {
    setup({ directories: [], documents: [] })
    expect(await screen.findByText(/n’a pas encore de documentation\. Créez/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Document' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Lien externe' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Répertoire' })).toBeInTheDocument()
    expect(screen.queryByRole('tree')).not.toBeInTheDocument()
  })

  it('les répertoires et les documents, un pictogramme distinct par nature, dans l’arbre et dans la liste', async () => {
    setup()
    const principes = await item(/^Principes/)
    expect(within(principes).getByRole('img', { name: 'Document local' })).toBeInTheDocument()
    expect(within(await item(/^Guide du CRM/)).getByRole('img', { name: 'Copie d’un document de source' })).toBeInTheDocument()
    expect(within(await item(/^Wiki/)).getByRole('img', { name: 'Lien externe' })).toBeInTheDocument()
    // Répertoires d'abord, puis les documents de la racine.
    const root = await item(/^Documentation/)
    const firstLevel = within(root).getAllByRole('treeitem').filter((el) => el.getAttribute('aria-level') === '2')
    expect(firstLevel.map((el) => el.getAttribute('aria-label'))).toEqual(['Architecture', 'Vide', 'Wiki (Lien externe)'])
    // La liste de la racine, à droite : mêmes pictogrammes.
    const list = screen.getByRole('table', { name: 'Contenu de « Documentation »' })
    expect(within(list).getByRole('img', { name: 'Lien externe' })).toBeInTheDocument()
    expect(within(list).getByText('Répertoire · 2 documents')).toBeInTheDocument()
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('3 documents')
  })

  it('les fichiers que rien ne reconnaît sont signalés, jamais cachés', async () => {
    setup({ problems: [{ path: 'documentation/Notes.txt', code: 'documentation_file_unknown', args: { name: 'Notes.txt' } }] })
    const problems = await screen.findByRole('list', { name: 'Fichiers que la documentation ne reconnaît pas' })
    expect(within(problems).getByText(/Notes\.txt » n’est pas un document/)).toBeInTheDocument()
  })

  it('un filtre ne montre que les documents correspondants ; sans résultat, un état vide explicite', async () => {
    setup()
    await item(/^Principes/)
    await userEvent.click(screen.getByRole('button', { name: 'Copies' }))
    expect(screen.getByRole('button', { name: 'Copies' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Principes/ })).not.toBeInTheDocument())
    expect(await item(/^Guide du CRM/)).toBeInTheDocument()
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Wiki/ })).not.toBeInTheDocument()
    expect(screen.getByText('1 sur 3 documents')).toBeInTheDocument()
    expect(address()).toBe('/documentation?nature=raw_copy')
    // Un texte qui ne correspond à rien.
    await userEvent.type(screen.getByRole('searchbox', { name: /Rechercher un document/ }), 'introuvable')
    expect(await screen.findByText('Aucun document ne correspond aux filtres.')).toBeInTheDocument()
    expect(screen.queryByRole('tree')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Effacer les filtres' }))
    expect(await item(/^Principes/)).toBeInTheDocument()
    expect(address()).toBe('/documentation')
  })

  it('la vue se lit dans l’URL : document ouvert, filtre, répertoire replié', async () => {
    setup({ at: '/documentation?doc=architecture/principes&nature=local&replie=vide' })
    expect(await screen.findByRole('heading', { level: 2, name: 'Principes' })).toBeInTheDocument()
    expect(await item(/^Principes/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Locaux' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Guide du CRM/ })).not.toBeInTheDocument()
  })

  it('un document qui n’existe plus ramène au répertoire le plus proche, avec un mot', async () => {
    setup({ at: '/documentation?doc=architecture/disparu' })
    expect(await screen.findByText(/« architecture\/disparu » n’existe plus/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Architecture' })).toBeInTheDocument()
  })

  it('replier un répertoire cache son contenu et se retient dans l’URL ; le clavier parcourt l’arbre', async () => {
    setup()
    const architecture = await item(/^Architecture/)
    architecture.focus()
    await userEvent.keyboard('{ArrowLeft}')
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Principes/ })).not.toBeInTheDocument())
    expect(address()).toBe('/documentation?replie=architecture')
    await userEvent.keyboard('{ArrowRight}')
    expect(await item(/^Principes/)).toBeInTheDocument()
    await userEvent.keyboard('{ArrowDown}{ArrowDown}{Enter}')
    expect(await screen.findByRole('heading', { level: 2, name: 'Principes' })).toBeInTheDocument()
    expect(address()).toBe('/documentation?doc=architecture%2Fprincipes')
  })
})

describe('Espace Documentation — documents (ticket ecd59686)', () => {
  it('un document local se crée dans le répertoire regardé, s’ouvre dans l’éditeur, puis s’enregistre', async () => {
    const calls = setup({ at: '/documentation?dir=architecture' })
    await item(/^Principes/)
    await userEvent.click(screen.getByRole('button', { name: '+ Document' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau document' })
    await userEvent.type(within(dialog).getByLabelText('Titre'), 'Guide d’accueil')
    expect(within(dialog).getByLabelText('Nom dans le dépôt (slug)')).toHaveValue('guide-d-accueil')
    expect(within(dialog).getByLabelText('Répertoire')).toHaveValue('architecture')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer' }))
    const editor = await screen.findByRole('textbox', { name: 'éditeur Texte de « Guide d’accueil »' })
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      directory: 'architecture',
      slug: 'guide-d-accueil',
      nature: 'local',
      title: 'Guide d’accueil',
    })
    expect(address()).toBe('/documentation?doc=architecture%2Fguide-d-accueil')
    await userEvent.type(editor, 'Bonjour.')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('textbox', { name: /éditeur/ })).not.toBeInTheDocument())
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/documents/architecture/guide-d-accueil`)
    expect(JSON.parse(put.body!)).toEqual({ text: '# Guide d’accueil\nBonjour.' })
    expect(await screen.findByLabelText('lecture Guide d’accueil')).toHaveTextContent('Bonjour.')
  })

  it('quitter un texte modifié sans l’enregistrer demande quoi faire', async () => {
    setup({ at: '/documentation?doc=architecture/principes' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    await userEvent.type(await screen.findByRole('textbox', { name: /éditeur/ }), ' Ajout.')
    await userEvent.click(within(await item(/^Guide du CRM/)).getByText('Guide du CRM'))
    const guard = await screen.findByRole('dialog', { name: /non enregistrées/i })
    await userEvent.click(within(guard).getByRole('button', { name: /Rester/ }))
    expect(screen.getByRole('textbox', { name: /éditeur/ })).toBeInTheDocument()
    expect(address()).toBe('/documentation?doc=architecture/principes')
  })

  it('une copie de raw se lit et ne propose aucune action d’édition', async () => {
    setup({ at: '/documentation?doc=architecture/guide-crm' })
    expect(await screen.findByLabelText('lecture Guide du CRM')).toHaveTextContent('Copié.')
    expect(screen.getByText(/Copie du document « guide\.md » de la source « crm »/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    // Elle se range et se retire comme les autres documents.
    expect(screen.getByRole('button', { name: 'Déplacer' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Supprimer' })).toBeInTheDocument()
  })

  it('un lien externe : le clic ouvre le site dans un nouvel onglet et choisit le lien', async () => {
    setup()
    const link = within(await item(/^Wiki/)).getByRole('link', { name: 'Wiki' })
    expect(link).toHaveAttribute('href', 'https://wiki.example.org/accueil')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    await userEvent.click(link)
    expect(await screen.findByRole('heading', { level: 2, name: 'Wiki' })).toBeInTheDocument()
    const open = screen.getByRole('link', { name: 'Ouvrir le site' })
    expect(open).toHaveAttribute('href', 'https://wiki.example.org/accueil')
    expect(open).toHaveAttribute('target', '_blank')
    expect(screen.getByText(/Ossie garde le lien, pas le contenu du site/)).toBeInTheDocument()
  })

  it('un lien dont l’URL est vide ou invalide n’est pas enregistré, avec un message', async () => {
    const calls = setup({
      refuse: { status: 422, error: 'documentation_link_url_invalid', error_args: { id: 'portail', url: '' } },
    })
    await item(/^Principes/)
    await userEvent.click(screen.getByRole('button', { name: '+ Lien externe' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau lien externe' })
    await userEvent.type(within(dialog).getByLabelText('Titre'), 'Portail')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer' }))
    expect(await within(dialog).findByText(/L’adresse du lien n’est pas valable/)).toBeInTheDocument()
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      directory: '',
      slug: 'portail',
      nature: 'link',
      title: 'Portail',
      url: '',
    })
    // La fenêtre reste ouverte, rien n'a été ajouté.
    expect(screen.getByRole('dialog', { name: 'Nouveau lien externe' })).toBeInTheDocument()
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Portail/ })).not.toBeInTheDocument()
  })

  it('un lien se modifie : son titre et son adresse', async () => {
    const calls = setup({ at: '/documentation?doc=wiki' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier le lien' })
    const url = within(dialog).getByLabelText('Adresse (URL)')
    await userEvent.clear(url)
    await userEvent.type(url, 'https://wiki.example.org/v2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({ title: 'Wiki', url: 'https://wiki.example.org/v2' })
    expect(await screen.findByRole('link', { name: 'Ouvrir le site' })).toHaveAttribute('href', 'https://wiki.example.org/v2')
  })

  it('déplacer un document le range dans un autre répertoire et le garde ouvert', async () => {
    const calls = setup({ at: '/documentation?doc=architecture/principes' })
    await userEvent.click(await screen.findByRole('button', { name: 'Déplacer' }))
    const dialog = screen.getByRole('dialog', { name: 'Déplacer « Principes »' })
    const target = within(dialog).getByLabelText('Vers le répertoire')
    // Le répertoire actuel n'est pas proposé.
    expect(within(target).getAllByRole('option').map((o) => o.textContent)).toEqual(['Racine de la documentation', 'Vide'])
    await userEvent.selectOptions(target, 'vide')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Déplacer' }))
    await waitFor(() => expect(address()).toBe('/documentation?doc=vide%2Fprincipes'))
    expect(JSON.parse(calls.find((c) => c.path === `${BASE}/deplacements`)!.body!)).toEqual({
      id: 'architecture/principes',
      directory: 'vide',
    })
  })

  it('supprimer un document demande confirmation, puis montre son répertoire', async () => {
    const calls = setup({ at: '/documentation?doc=architecture/principes' })
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('dialog', { name: 'Supprimer le document' })
    expect(within(dialog).getByText(/Supprimer le document « Principes » \?/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(address()).toBe('/documentation?dir=architecture'))
    expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/documents/architecture/principes`)).toBe(true)
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Principes/ })).not.toBeInTheDocument())
  })
})

describe('Espace Documentation — répertoires (ticket ecd59686)', () => {
  it('créer un répertoire dans le répertoire regardé', async () => {
    const calls = setup({ at: '/documentation?dir=architecture' })
    await item(/^Principes/)
    await userEvent.click(screen.getByRole('button', { name: '+ Répertoire' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau répertoire' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Guides métier')
    expect(within(dialog).getByLabelText('Dans le répertoire')).toHaveValue('architecture')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(address()).toBe('/documentation?dir=architecture%2Fguides-metier'))
    expect(JSON.parse(calls.find((c) => c.path === `${BASE}/repertoires`)!.body!)).toEqual({
      parent: 'architecture',
      slug: 'guides-metier',
      title: 'Guides métier',
    })
    expect(await screen.findByRole('heading', { level: 2, name: 'Guides métier' })).toBeInTheDocument()
    expect(screen.getByText('Ce répertoire est vide.')).toBeInTheDocument()
  })

  it('renommer un répertoire change son nom affiché', async () => {
    const calls = setup({ at: '/documentation?dir=architecture' })
    await userEvent.click(await screen.findByRole('button', { name: 'Renommer' }))
    const dialog = screen.getByRole('dialog', { name: 'Renommer le répertoire' })
    const name = within(dialog).getByLabelText('Nom')
    await userEvent.clear(name)
    await userEvent.type(name, 'Urbanisme')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Renommer' }))
    expect(await screen.findByRole('heading', { level: 2, name: 'Urbanisme' })).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/repertoires/architecture`)
    expect(JSON.parse(put.body!)).toEqual({ title: 'Urbanisme' })
  })

  it('supprimer un répertoire non vide dit ce qu’il emporte et demande confirmation', async () => {
    const calls = setup({ at: '/documentation?dir=architecture' })
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('dialog', { name: 'Supprimer le répertoire' })
    expect(within(dialog).getByText(/« Architecture » n’est pas vide/)).toBeInTheDocument()
    expect(within(dialog).getByText('2 documents')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le répertoire et son contenu' }))
    await waitFor(() => expect(address()).toBe('/documentation'))
    expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/repertoires/architecture?recursive=true`)).toBe(true)
  })

  it('un répertoire vide se supprime sur une simple confirmation', async () => {
    const calls = setup({ at: '/documentation?dir=vide' })
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('dialog', { name: 'Supprimer le répertoire' })
    expect(within(dialog).getByText(/Il est vide/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/repertoires/vide`)).toBe(true))
  })
})

describe('Espace Documentation — droits (ticket ecd59686)', () => {
  it('sans le droit d’écrire : on lit, rien ne se crée ni ne se modifie', async () => {
    setup({ capabilities: ['documentation:read'], at: '/documentation?doc=architecture/principes' })
    expect(await screen.findByLabelText('lecture Principes')).toBeInTheDocument()
    for (const name of ['+ Document', '+ Lien externe', '+ Répertoire', 'Modifier', 'Déplacer', 'Supprimer']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  describe('droits de l’espace courant (ticket 86c29891)', () => {
    const READ = ['documentation:read']
    const UNION = ['documentation:read', 'documentation:write']

    it('écrire ailleurs ne donne pas « + Document » ici', async () => {
      // Contributrice sur un autre espace (union de la session), lectrice sur celui-ci.
      SPACE.union = UNION
      SPACE.caps = READ
      setup({ capabilities: ['documentation:read'], directories: [], documents: [] })
      expect(await screen.findByText('Cet espace n’a pas encore de documentation.')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: '+ Document' })).not.toBeInTheDocument()
    })

    it('écrire ici donne « + Document »', async () => {
      SPACE.union = UNION
      SPACE.caps = UNION
      setup({ capabilities: ['documentation:read'], directories: [], documents: [] })
      expect(await screen.findByRole('button', { name: '+ Document' })).toBeInTheDocument()
    })
  })

  it('sans le droit d’écrire, un espace vide ne propose pas de créer', async () => {
    setup({ capabilities: ['documentation:read'], directories: [], documents: [] })
    expect(await screen.findByText('Cet espace n’a pas encore de documentation.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Document' })).not.toBeInTheDocument()
  })
})

describe('Espace Documentation — copie de raw et son original (ticket b390e4c0)', () => {
  const copy = (state: string) =>
    doc('architecture/guide-crm', 'raw_copy', 'Guide du CRM', { origin: { source: 'crm', path: 'guide.md', state } })

  it('tant que l’original n’a pas changé : ni indicateur ni bouton Rafraîchir', async () => {
    setup({ at: '/documentation?doc=architecture/guide-crm' })
    expect(await screen.findByLabelText('lecture Guide du CRM')).toBeInTheDocument()
    expect(screen.queryByText('L’original a changé depuis cette copie.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rafraîchir' })).not.toBeInTheDocument()
    expect(within(await item(/^Guide du CRM/)).queryByText('original modifié')).not.toBeInTheDocument()
  })

  it('l’original a changé : un indicateur et « Rafraîchir » ; après, le contenu est celui de l’original', async () => {
    TEXTS['architecture/guide-crm'] = '# Guide du CRM\n\nCopié.\n'
    const calls = setup({ at: '/documentation?doc=architecture/guide-crm', documents: [PRINCIPES, copy('changed'), WIKI] })
    expect(await screen.findByText('L’original a changé depuis cette copie.')).toBeInTheDocument()
    expect(within(await item(/^Guide du CRM/)).getByText('original modifié')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Rafraîchir' }))
    await waitFor(() => expect(screen.queryByText('L’original a changé depuis cette copie.')).not.toBeInTheDocument())
    expect(JSON.parse(calls.find((c) => c.path === `${BASE}/rafraichissements`)!.body!)).toEqual({ id: 'architecture/guide-crm' })
    expect(await screen.findByLabelText('lecture Guide du CRM')).toHaveTextContent('Version 2.')
    expect(screen.queryByRole('button', { name: 'Rafraîchir' })).not.toBeInTheDocument()
    expect(within(await item(/^Guide du CRM/)).queryByText('original modifié')).not.toBeInTheDocument()
  })

  it('l’original a disparu : la copie reste lisible, l’indicateur le dit, pas de Rafraîchir', async () => {
    setup({ at: '/documentation?doc=architecture/guide-crm', documents: [copy('missing')] })
    expect(await screen.findByText(/L’original n’existe plus dans la source « crm »/)).toBeInTheDocument()
    expect(await screen.findByLabelText('lecture Guide du CRM')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rafraîchir' })).not.toBeInTheDocument()
    expect(within(await item(/^Guide du CRM/)).getByText('original disparu')).toBeInTheDocument()
  })

  it('sans le droit d’écrire, l’indicateur reste mais pas le bouton', async () => {
    setup({
      capabilities: ['documentation:read'],
      at: '/documentation?doc=architecture/guide-crm',
      documents: [copy('changed')],
    })
    expect(await screen.findByText('L’original a changé depuis cette copie.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rafraîchir' })).not.toBeInTheDocument()
  })
})

describe('Espace Documentation — contrats documentés en répertoires virtuels (ticket cdebc9cc)', () => {
  const COMMANDES = {
    key: 'CTR-COMMANDES',
    name: 'Commandes',
    documents: [
      { key: 'authentification', subject: 'S’authentifier', nature: 'local', source: '', path: '', available: true },
      { key: 'guide', subject: 'Guide', nature: 'raw_copy', source: 'crm', path: 'guides/crm.md', available: true },
    ],
  }
  const CONTRACTS = [COMMANDES, { key: 'CTR-VIDE', name: 'Sans document', documents: [] }]

  it('un répertoire virtuel « Contrats », un sous-répertoire par contrat documenté, ses documents dedans', async () => {
    setup({ contracts: CONTRACTS })
    const root = await item(/^Documentation/)
    // Les vrais répertoires, puis le répertoire virtuel, puis les documents de la racine.
    const firstLevel = within(root).getAllByRole('treeitem').filter((el) => el.getAttribute('aria-level') === '2')
    expect(firstLevel.map((el) => el.getAttribute('aria-label'))).toEqual([
      'Architecture',
      'Vide',
      'Contrats (répertoire virtuel)',
      'Wiki (Lien externe)',
    ])
    // Un pictogramme à part pour le virtuel ; les documents gardent celui de leur nature.
    const contrats = await item(/^Contrats/)
    expect(within(contrats).getAllByRole('img', { name: 'Répertoire virtuel' })).toHaveLength(2)
    expect(within(await item(/^Architecture/)).queryByRole('img', { name: 'Répertoire virtuel' })).not.toBeInTheDocument()
    expect(within(await item(/^Commandes/)).getAllByRole('treeitem').map((el) => el.getAttribute('aria-label'))).toEqual([
      'Guide (Copie d’un document de source)',
      'S’authentifier (Document local)',
    ])
    // Un contrat sans document n'apparaît pas.
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /Sans document/ })).not.toBeInTheDocument()
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('5 documents')
  })

  it('aucun contrat documenté : pas de répertoire « Contrats »', async () => {
    setup({ contracts: [{ key: 'CTR-VIDE', name: 'Sans document', documents: [] }] })
    await item(/^Principes/)
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Contrats/ })).not.toBeInTheDocument()
  })

  it('un document de contrat s’affiche comme dans l’espace Contrats, sans déplacement ni suppression', async () => {
    const calls = setup({ contracts: CONTRACTS, capabilities: ['documentation:read', 'documentation:write', 'contrats:read', 'contrats:write'] })
    await userEvent.click(within(await item(/^S’authentifier/)).getByText('S’authentifier'))
    expect(address()).toBe('/documentation?doc=%40contrats%2FCTR-COMMANDES%2Fauthentification')
    expect(await screen.findByRole('heading', { level: 2, name: 'S’authentifier' })).toBeInTheDocument()
    expect(await screen.findByLabelText('lecture S’authentifier')).toHaveTextContent('Texte de CTR-COMMANDES/authentification')
    expect(calls.some((c) => c.path === `${CONTRATS}/CTR-COMMANDES/documents/authentification`)).toBe(true)
    expect(screen.getByText(/Document du contrat « Commandes »/)).toBeInTheDocument()
    // Le lien retient d'où l'on part (ticket 0a5b6031) : le retour ramènera ici.
    expect(screen.getByRole('link', { name: 'Ouvrir le contrat' })).toHaveAttribute(
      'href',
      `/contrats/CTR-COMMANDES?document=authentification&retour=${encodeURIComponent(address()!)}`,
    )
    // Rédigé dans le contrat : il se rédige ici comme là-bas ; il ne se range pas d'ici.
    expect(screen.getByRole('button', { name: 'Rédiger' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Déplacer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    // Aucune lecture ni écriture sous `documentation/` pour ce document.
    expect(calls.some((c) => c.path.startsWith(`${BASE}/documents/`))).toBe(false)
  })

  it('un document marqué depuis raw se lit seulement ; sans le droit d’écrire les contrats, rien ne se rédige', async () => {
    setup({ contracts: CONTRACTS, at: '/documentation?doc=@contrats/CTR-COMMANDES/guide' })
    expect(await screen.findByLabelText('lecture Guide')).toHaveTextContent('Texte de CTR-COMMANDES/guide')
    expect(screen.getByText('Lecture seule (depuis raw)')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rédiger' })).not.toBeInTheDocument()
    expect(await item(/^Guide \(/)).toHaveAttribute('aria-selected', 'true')
  })

  it('dans un répertoire virtuel on ne crée, ne renomme ni ne supprime rien', async () => {
    setup({ contracts: CONTRACTS, at: '/documentation?dir=@contrats/CTR-COMMANDES' })
    expect(await screen.findByRole('heading', { level: 2, name: 'Commandes' })).toBeInTheDocument()
    expect(screen.getByText(/les documents de ce contrat, montrés ici sans être copiés/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ouvrir le contrat' })).toHaveAttribute(
      'href',
      `/contrats/CTR-COMMANDES?retour=${encodeURIComponent('/documentation?dir=@contrats/CTR-COMMANDES')}`,
    )
    expect(screen.queryByRole('button', { name: 'Renommer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    const list = screen.getByRole('table', { name: 'Contenu de « Commandes »' })
    expect(within(list).getByText('S’authentifier')).toBeInTheDocument()
    // Un nouveau document se range à la racine, jamais dans le répertoire virtuel.
    await userEvent.click(screen.getByRole('button', { name: '+ Document' }))
    const dialog = screen.getByRole('dialog')
    const directory = within(dialog).getByLabelText('Répertoire')
    expect(directory).toHaveValue('')
    expect(within(directory).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Racine de la documentation',
      'Architecture',
      'Vide',
    ])
  })

  it('les filtres s’appliquent aussi aux documents des contrats', async () => {
    setup({ contracts: CONTRACTS })
    await item(/^S’authentifier/)
    await userEvent.click(screen.getByRole('button', { name: 'Copies' }))
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^S’authentifier/ })).not.toBeInTheDocument())
    expect(await item(/^Guide \(/)).toBeInTheDocument()
    expect(await item(/^Guide du CRM/)).toBeInTheDocument()
    expect(screen.getByText('2 sur 5 documents')).toBeInTheDocument()
    // Le nom du contrat se cherche aussi.
    await userEvent.click(screen.getByRole('button', { name: 'Copies' }))
    await userEvent.type(screen.getByRole('searchbox', { name: /Rechercher un document/ }), 'commandes')
    await waitFor(() => expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^Principes/ })).not.toBeInTheDocument())
    expect(await item(/^S’authentifier/)).toBeInTheDocument()
    expect(await item(/^Guide \(/)).toBeInTheDocument()
    expect(screen.getByText('2 sur 5 documents')).toBeInTheDocument()
  })

  it('un document de contrat retiré entre-temps ramène à son contrat, sinon au répertoire « Contrats »', async () => {
    setup({ contracts: CONTRACTS, at: '/documentation?doc=@contrats/CTR-COMMANDES/disparu' })
    expect(await screen.findByText(/« @contrats\/CTR-COMMANDES\/disparu » n’existe plus/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Commandes' })).toBeInTheDocument()
  })
})

describe('Espace Documentation — « Précédent » pendant une rédaction (ticket 0820f4ac)', () => {
  // Deux documents locaux : on rédige B, on revient vers A par l'historique du navigateur.
  const NOTES = doc('architecture/notes', 'local', 'Notes')
  const A = '/documentation?doc=architecture%2Fprincipes'
  const B = '/documentation?doc=architecture%2Fnotes'
  const NOTES_TEXT = '# Notes\n\nDes notes.\n'

  function history(entries: string[], index = entries.length - 1, options: Options = {}) {
    TEXTS['architecture/notes'] = NOTES_TEXT
    const calls = setup({ documents: [PRINCIPES, NOTES, COPIE, WIKI], history: { entries, index }, ...options })
    return { calls, router: router! }
  }
  const editor = () => screen.findByRole('textbox', { name: 'éditeur Texte de « Notes »' })
  async function write() {
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    await userEvent.type(await editor(), ' Ajout.')
  }
  const go = (r: ReturnType<typeof createMemoryRouter>, to: number | string) =>
    act(async () => {
      await (typeof to === 'number' ? r.navigate(to) : r.navigate(to))
    })
  const guardDialog = () => screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
  const shown = () => screen.getByRole('heading', { level: 2 }).textContent
  const location = (r: ReturnType<typeof createMemoryRouter>) => r.state.location.pathname + r.state.location.search

  it('texte modifié, « Précédent » : la question est posée ; « Rester » garde B en édition, texte et adresse, sans décaler l’historique (critère 1)', async () => {
    const { router: r } = history(['/documentation', A, B])
    await write()
    await go(r, -1)
    const guard = await guardDialog()
    expect(within(guard).getByText('Notes')).toBeInTheDocument()
    await userEvent.click(within(guard).getByRole('button', { name: 'Rester' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await editor()).toHaveValue(`${NOTES_TEXT} Ajout.`)
    expect(shown()).toBe('Notes')
    await waitFor(() => expect(location(r)).toBe(B))
    expect(address()).toBe(B)
    // Un second « Précédent » mène bien à A, pas à l'entrée d'avant.
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Continuer sans enregistrer' }))
    await waitFor(() => expect(shown()).toBe('Principes'))
    expect(location(r)).toBe(A)
  })

  it('« Continuer sans enregistrer » : A s’affiche, rien n’est écrit (critère 1)', async () => {
    const { calls, router: r } = history([A, B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Continuer sans enregistrer' }))
    await waitFor(() => expect(shown()).toBe('Principes'))
    expect(address()).toBe(A)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('« Enregistrer et continuer » : B est enregistré, puis A s’affiche (critère 1)', async () => {
    const { calls, router: r } = history([A, B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Enregistrer et continuer' }))
    await waitFor(() => expect(shown()).toBe('Principes'))
    const put = calls.find((c) => c.method === 'PUT')
    expect(decodeURIComponent(put!.path)).toBe(`${BASE}/documents/architecture/notes`)
    expect(JSON.parse(put!.body!)).toEqual({ text: `${NOTES_TEXT} Ajout.` })
    expect(address()).toBe(A)
  })

  it('« Enregistrer et continuer » refusé par le serveur : on reste sur B, en édition, avec l’erreur (critère 1)', async () => {
    const { router: r } = history([A, B], 1, {
      refuse: { status: 404, error: 'documentation_not_found', error_args: { id: 'architecture/notes' } },
    })
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Enregistrer et continuer' }))
    expect(await screen.findByText('Le document « architecture/notes » est introuvable.')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await editor()).toHaveValue(`${NOTES_TEXT} Ajout.`)
    expect(location(r)).toBe(B)
  })

  it('« Suivant », puis un lien vers un autre document : la même question (critère 2)', async () => {
    const { router: r } = history([B, A], 0)
    await write()
    await go(r, 1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Rester' }))
    await go(r, '/documentation?doc=wiki')
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Rester' }))
    expect(await editor()).toHaveValue(`${NOTES_TEXT} Ajout.`)
    expect(location(r)).toBe(B)
  })

  it('« Précédent » vers un répertoire pendant une rédaction : la question aussi (critère 2)', async () => {
    const { router: r } = history(['/documentation?dir=architecture', B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Rester' }))
    expect(await editor()).toHaveValue(`${NOTES_TEXT} Ajout.`)
    await waitFor(() => expect(location(r)).toBe(B))
  })

  it('sans modification (lecture, ou édition ouverte sans rien taper) : « Précédent » passe sans question (critère 3)', async () => {
    const { router: r } = history(['/documentation', A, B])
    await screen.findByRole('button', { name: 'Modifier' })
    await go(r, -1)
    await waitFor(() => expect(shown()).toBe('Principes'))
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    await screen.findByRole('textbox', { name: 'éditeur Texte de « Principes »' })
    await go(r, -1)
    await waitFor(() => expect(address()).toBe('/documentation'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('recherche, filtre de nature, répertoire replié pendant une rédaction : aucune question, l’éditeur reste (critère 4)', async () => {
    history([A, B])
    await write()
    const architecture = await item(/^Architecture/)
    architecture.focus()
    await userEvent.keyboard('{ArrowLeft}')
    await waitFor(() => expect(address()).toContain('replie=architecture'))
    await userEvent.type(screen.getByRole('searchbox', { name: /Rechercher un document/ }), 'no')
    await userEvent.click(within(screen.getByRole('group', { name: /nature/i })).getAllByRole('button')[0])
    await userEvent.click(within(screen.getByRole('group', { name: /nature/i })).getAllByRole('button')[0])
    await userEvent.clear(screen.getByRole('searchbox', { name: /Rechercher un document/ }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await editor()).toHaveValue(`${NOTES_TEXT} Ajout.`)
    expect(address()).toContain('doc=architecture%2Fnotes')
  })

  it('un clic dans l’arborescence pendant une rédaction : une seule question, puis le document choisi (critère 6)', async () => {
    const { router: r } = history([B])
    await write()
    await userEvent.click(within(await item(/^Principes/)).getByText('Principes'))
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Continuer sans enregistrer' }))
    await waitFor(() => expect(shown()).toBe('Principes'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(location(r)).toBe(A)
  })

  it('un clic dans l’arborescence, « Enregistrer et continuer » : une seule question, B enregistré, puis A (critère 6)', async () => {
    const { calls, router: r } = history([B])
    await write()
    await userEvent.click(within(await item(/^Principes/)).getByText('Principes'))
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Enregistrer et continuer' }))
    await waitFor(() => expect(shown()).toBe('Principes'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(1)
    expect(location(r)).toBe(A)
  })
})
