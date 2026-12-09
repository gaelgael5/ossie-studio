import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, RouterProvider, Routes, createMemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ThemePage } from './ThemePage'

// « Créer » dans l'écran d'un thème, et les documents locaux au thème (epic « Thèmes »,
// ticket 628de858). Un élément créé depuis un thème passe par la création habituelle de sa
// catégorie (il est rangé à sa place), puis le thème reçoit sa référence ; un document
// local au thème est rangé dans le répertoire du thème et se rédige dans le thème.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// BlockNote est remplacé par un champ texte, comme dans les tests de la Documentation.
vi.mock('../components/MarkdownEditor', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    default: function FakeEditor({
      initial,
      onReady,
      onChange,
      label,
      editable,
    }: {
      initial: string
      onReady?: (h: { getMarkdown: () => string }) => void
      onChange?: () => void
      label: string
      editable?: boolean
    }) {
      const ref = useRef<HTMLTextAreaElement>(null)
      useEffect(() => {
        onReady?.({ getMarkdown: () => ref.current?.value ?? '' })
      }, [onReady])
      return editable ? (
        <textarea ref={ref} aria-label={`éditeur ${label}`} defaultValue={initial} onChange={() => onChange?.()} />
      ) : (
        <div aria-label={`lecture ${label}`}>{initial}</div>
      )
    },
  }
})

const SPACE = '/api/spaces/s1/branches/b1'
const THEME = `${SPACE}/themes/parcours-client`
const CARTO = `${SPACE}/cartographie`
const ALL = ['themes:read', 'themes:write', 'cartographie:read', 'cartographie:write', 'documentation:read', 'documentation:write']

interface Element {
  type: string
  id: string
  title: string
  exists: boolean
  [extra: string]: unknown
}
interface LocalDoc {
  slug: string
  title: string
  path: string
  state: string | null
}
type Call = { method: string; path: string; body?: string }
type Refusal = { status: number; error: string; error_args?: Record<string, unknown> }

interface Options {
  capabilities?: string[]
  elements?: Element[]
  documents?: LocalDoc[]
  /** Le refus d'une écriture, par adresse ; `once` : seulement la première fois. */
  refuse?: Record<string, Refusal & { once?: boolean }>
  /** Un historique sous un routeur de données : la garde de sortie y est montée, et
   *  `router` permet « Précédent » et « Suivant » (ticket 633ea4ea). */
  history?: { entries: string[]; index: number }
}

let router: ReturnType<typeof createMemoryRouter> | null = null

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function setup(options: Options = {}) {
  const calls: Call[] = []
  const refuse = { ...(options.refuse ?? {}) }
  let elements = options.elements ?? []
  let documents = options.documents ?? []
  const texts: Record<string, string> = {
    notes: '# Notes de cadrage\n\nPremier jet.\n',
    atelier: '# Atelier\n\nCompte rendu.\n',
  }
  const theme = () => ({
    slug: 'parcours-client',
    label: 'Parcours client',
    description: '',
    path: 'themes/parcours-client/manifest.yaml',
    state: null,
    elements,
    documents,
    problems: [],
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const sent = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      const refusal = method === 'GET' ? undefined : refuse[path]
      if (refusal) {
        if (refusal.once) delete refuse[path]
        status = refusal.status
        body = { error: refusal.error, error_args: refusal.error_args ?? {}, detail: refusal.error }
      } else if (path === '/api/session') body = { authenticated: true, capabilities: options.capabilities ?? ALL }
      else if (path === THEME) body = theme()
      else if (path === `${THEME}/references`) {
        const added = (sent.references as { type: string; id: string }[]).map((ref) => ({
          ...ref,
          title: `Titre de ${ref.id}`,
          exists: true,
          ...(ref.type === 'documentation' ? { nature: 'local' } : {}),
        }))
        elements = [...elements, ...added]
        body = { ...theme(), revision: 'r1' }
      } else if (path === `${THEME}/documents`) {
        const created = {
          slug: String(sent.slug),
          title: String(sent.title),
          path: `themes/parcours-client/${String(sent.slug)}.md`,
          state: 'created',
        }
        documents = [...documents, created]
        texts[created.slug] = `# ${created.title}\n`
        status = 201
        body = { ...created, text: texts[created.slug], revision: 'r1' }
      } else if (path.startsWith(`${THEME}/documents/`)) {
        const slug = decodeURIComponent(path.slice(`${THEME}/documents/`.length))
        if (method === 'PUT') {
          texts[slug] = String(sent.text)
          documents = documents.map((doc) => (doc.slug === slug ? { ...doc, state: doc.state ?? 'modified' } : doc))
        }
        body = { ...documents.find((doc) => doc.slug === slug)!, text: texts[slug], revision: 'r2' }
      } else if (path === `${CARTO}/objets`) body = { readonly: false, objects: [] }
      else if (path === `${CARTO}/sequences` && method === 'POST') {
        status = 201
        body = { key: sent.key, name: sent.name, revision: 'r1' }
      } else if (path === `${CARTO}/sequences`) body = { sequences: [] }
      else if (path === `${SPACE}/documentation/documents`) {
        status = 201
        const id = [sent.directory, sent.slug].filter(Boolean).join('/')
        body = { id, slug: sent.slug, title: sent.title, nature: sent.nature, directory: sent.directory, revision: 'r1' }
      } else if (path === `${SPACE}/documentation`) body = { directories: [], documents: [], problems: [] }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(JSON.stringify(body)),
      })
    }),
  )
  if (options.history) {
    const page = (
      <>
        <ThemePage />
        <Where />
      </>
    )
    router = createMemoryRouter([{ path: '/themes/:slug', element: page }], {
      initialEntries: options.history.entries,
      initialIndex: options.history.index,
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    return calls
  }
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/themes/parcours-client']}>
        <Routes>
          <Route
            path="/themes/:slug"
            element={
              <>
                <ThemePage />
                <Where />
              </>
            }
          />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent
const written = (calls: Call[]) => calls.filter((call) => call.method !== 'GET').map((call) => `${call.method} ${call.path}`)
const bodyOf = (calls: Call[], method: string, path: string) =>
  JSON.parse(String(calls.find((call) => call.method === method && call.path === path)?.body)) as unknown

/** Ouvre « Créer » et choisit une catégorie. */
async function choose(kind: string) {
  const user = userEvent.setup()
  await user.click((await screen.findAllByRole('button', { name: /^Créer/ }))[0])
  await user.click(within(screen.getByRole('menu', { name: 'Créer' })).getByRole('menuitem', { name: kind }))
  return user
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Thèmes — créer un élément depuis un thème (ticket 628de858)', () => {
  it('« Créer » propose chaque catégorie, selon ce que la personne peut écrire', async () => {
    setup()
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: /^Créer/ }))[0])
    expect(within(screen.getByRole('menu', { name: 'Créer' })).getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Objet de la cartographie',
      'Modèle',
      'Séquence',
      'Processus',
      'Décision',
      'Document',
      'Lien externe',
      'Document local au thème',
    ])
  })

  it('sans écrire la cartographie ni la Documentation : seul le document local au thème se crée', async () => {
    setup({ capabilities: ['themes:read', 'themes:write', 'cartographie:read', 'documentation:read'] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: /^Créer/ }))[0])
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Document local au thème'])
  })

  it('en lecture seule, rien ne se crée', async () => {
    setup({ capabilities: ['themes:read', 'cartographie:write', 'documentation:write'] })
    expect(await screen.findByRole('heading', { level: 1, name: 'Parcours client' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Créer/ })).not.toBeInTheDocument()
  })

  it('critère 1 — une séquence créée depuis le thème est enregistrée à sa place, puis apparaît dans le thème', async () => {
    const calls = setup()
    const user = await choose('Séquence')
    // La fenêtre est celle de l'écran Séquences : mêmes champs, mêmes règles.
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR-PRODUIT')
    expect(within(dialog).getByText('Rangée dans cartographie/sequences/seq-retour-produit.mmd')).toBeInTheDocument()
    // Depuis un thème l'élément ne s'ouvre pas : le bouton dit « Créer », pas « Créer et ouvrir ».
    expect(within(dialog).queryByRole('button', { name: 'Créer et ouvrir' })).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    // On reste dans le thème, où la séquence apparaît dans son répertoire.
    const directory = await screen.findByRole('region', { name: 'Séquences' })
    expect(within(directory).getByText('Titre de SEQ-RETOUR-PRODUIT')).toBeInTheDocument()
    expect(address()).toBe('/themes/parcours-client')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(written(calls)).toEqual([`POST ${CARTO}/sequences`, `POST ${THEME}/references`])
    expect(bodyOf(calls, 'POST', `${CARTO}/sequences`)).toEqual({ key: 'SEQ-RETOUR-PRODUIT', name: 'Retour produit', detail_of: null })
    expect(bodyOf(calls, 'POST', `${THEME}/references`)).toEqual({ references: [{ type: 'sequence', id: 'SEQ-RETOUR-PRODUIT' }] })
  })

  it('critère 1 — un document créé depuis le thème est rangé dans la Documentation, et référencé par le thème', async () => {
    const calls = setup()
    const user = await choose('Document')
    const dialog = await screen.findByRole('dialog', { name: 'Nouveau document' })
    await user.type(within(dialog).getByLabelText('Titre'), 'Guide d’accueil')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    const directory = await screen.findByRole('region', { name: 'Documents' })
    expect(within(directory).getByText('Titre de guide-d-accueil')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(written(calls)).toEqual([`POST ${SPACE}/documentation/documents`, `POST ${THEME}/references`])
    expect(bodyOf(calls, 'POST', `${SPACE}/documentation/documents`)).toMatchObject({ directory: '', slug: 'guide-d-accueil', nature: 'local' })
    expect(bodyOf(calls, 'POST', `${THEME}/references`)).toEqual({ references: [{ type: 'documentation', id: 'guide-d-accueil' }] })
  })

  it('un objet de la cartographie se crée dans son écran, qui sait de quel thème on vient et y ramène', async () => {
    const calls = setup()
    await choose('Objet de la cartographie')
    expect(address()).toBe('/cartographie/objets/nouveau?theme=parcours-client&retour=%2Fthemes%2Fparcours-client')
    expect(written(calls)).toEqual([])
  })

  it('critère 3 — abandonner la création ne laisse ni élément ni référence', async () => {
    const calls = setup()
    const user = await choose('Séquence')
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await choose('Document local au thème')
    await user.type(within(await screen.findByRole('dialog', { name: 'Nouveau document local au thème' })).getByLabelText('Titre'), 'Notes')
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(written(calls)).toEqual([])
    expect(screen.getByText(/Ce thème est vide/)).toBeInTheDocument()
  })

  it('critère 4 — l’enregistrement refusé : l’erreur est dite, aucune référence n’est ajoutée au thème', async () => {
    const calls = setup({
      refuse: { [`${CARTO}/sequences`]: { status: 409, error: 'carto_sequence_exists', error_args: { key: 'SEQ-RETOUR-PRODUIT' } } },
    })
    const user = await choose('Séquence')
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    // La fenêtre reste ouverte et dit le refus ; le thème n'a rien reçu.
    expect(await within(dialog).findByRole('alert')).toBeInTheDocument()
    expect(written(calls)).toEqual([`POST ${CARTO}/sequences`])
    expect(screen.queryByRole('region', { name: 'Séquences' })).not.toBeInTheDocument()
  })

  it('l’élément est créé mais le thème refuse sa référence : c’est dit, et l’ajout se relance', async () => {
    const calls = setup({
      refuse: { [`${THEME}/references`]: { status: 409, error: 'draft_conflict', once: true } },
    })
    const user = await choose('Séquence')
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    const alert = await screen.findByText('L’élément est créé à son emplacement habituel, mais il n’a pas pu être ajouté au thème.')
    expect(screen.queryByRole('region', { name: 'Séquences' })).not.toBeInTheDocument()
    await user.click(within(alert.closest('[role="alert"]') as HTMLElement).getByRole('button', { name: 'Ajouter au thème' }))
    expect(within(await screen.findByRole('region', { name: 'Séquences' })).getByText('Titre de SEQ-RETOUR-PRODUIT')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText(/n’a pas pu être ajouté au thème/)).not.toBeInTheDocument())
    // L'élément n'est créé qu'une fois ; seule la référence est renvoyée.
    expect(written(calls)).toEqual([`POST ${CARTO}/sequences`, `POST ${THEME}/references`, `POST ${THEME}/references`])
  })
})

describe('Thèmes — document local au thème (ticket 628de858)', () => {
  it('critère 2 — créé dans le répertoire du thème, avec son pictogramme, il s’ouvre dans l’éditeur', async () => {
    const calls = setup()
    const user = await choose('Document local au thème')
    const dialog = await screen.findByRole('dialog', { name: 'Nouveau document local au thème' })
    // Où il sera rangé est dit : dans le thème, pas dans la Documentation.
    expect(within(dialog).getByText(/themes\/parcours-client\//)).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Titre'), 'Notes d’atelier')
    expect(within(dialog).getByLabelText('Nom dans le dépôt (slug)')).toHaveValue('notes-d-atelier')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    // Il est dans le thème, avec le pictogramme « local au thème »…
    const directory = await screen.findByRole('region', { name: 'Documents' })
    const line = within(directory).getByRole('listitem')
    expect(within(line).getByRole('img', { name: 'Document local au thème' })).toBeInTheDocument()
    expect(within(line).getByText('nouveau')).toBeInTheDocument()
    // … et ouvert dans l'éditeur, prêt à être rédigé.
    const pane = await screen.findByRole('region', { name: 'Notes d’atelier' })
    expect(await within(pane).findByRole('textbox', { name: 'éditeur Texte de « Notes d’atelier »' })).toHaveValue('# Notes d’atelier\n')
    expect(within(pane).getByText('themes/parcours-client/notes-d-atelier.md')).toBeInTheDocument()
    expect(address()).toBe('/themes/parcours-client?doc=notes-d-atelier')
    expect(written(calls)).toEqual([`POST ${THEME}/documents`])
    expect(bodyOf(calls, 'POST', `${THEME}/documents`)).toEqual({ slug: 'notes-d-atelier', title: 'Notes d’atelier' })
    // Le rédiger et l'enregistrer : le texte est écrit dans le thème.
    const editor = within(pane).getByRole('textbox', { name: 'éditeur Texte de « Notes d’atelier »' })
    await user.type(editor, 'Relu.')
    await user.click(within(pane).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(pane).findByLabelText('lecture Notes d’atelier')).toHaveTextContent('Relu.')
    expect(bodyOf(calls, 'PUT', `${THEME}/documents/notes-d-atelier`)).toEqual({ text: '# Notes d’atelier\nRelu.' })
  })

  it('un nom déjà pris par un document du thème est refusé à la saisie', async () => {
    const calls = setup({
      documents: [{ slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: null }],
    })
    const user = await choose('Document local au thème')
    const dialog = await screen.findByRole('dialog', { name: 'Nouveau document local au thème' })
    await user.type(within(dialog).getByLabelText('Titre'), 'Notes')
    expect(within(dialog).getByText('Ce nom est déjà pris par un document de ce thème.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Créer' })).toBeDisabled()
    expect(written(calls)).toEqual([])
  })

  it('un document local existant se lit, puis se modifie ; Annuler ne l’écrit pas', async () => {
    const calls = setup({
      documents: [{ slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: null }],
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Notes de cadrage' }))
    const pane = await screen.findByRole('region', { name: 'Notes de cadrage' })
    // Ouvert en lecture d'abord.
    expect(await within(pane).findByLabelText('lecture Notes de cadrage')).toHaveTextContent('Premier jet.')
    await user.click(within(pane).getByRole('button', { name: 'Modifier' }))
    await user.type(await within(pane).findByRole('textbox', { name: 'éditeur Texte de « Notes de cadrage »' }), 'Abandonné.')
    await user.click(within(pane).getByRole('button', { name: 'Annuler' }))
    expect(await within(pane).findByLabelText('lecture Notes de cadrage')).toHaveTextContent('Premier jet.')
    expect(written(calls)).toEqual([])
    await user.click(within(pane).getByRole('button', { name: 'Modifier' }))
    await user.type(await within(pane).findByRole('textbox', { name: 'éditeur Texte de « Notes de cadrage »' }), 'Relu.')
    await user.click(within(pane).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(pane).findByLabelText('lecture Notes de cadrage')).toHaveTextContent('Relu.')
    expect(written(calls)).toEqual([`PUT ${THEME}/documents/notes`])
  })

  it('sans le droit d’écrire les thèmes, un document local se lit sans « Modifier »', async () => {
    setup({
      capabilities: ['themes:read'],
      documents: [{ slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: null }],
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Notes de cadrage' }))
    const pane = await screen.findByRole('region', { name: 'Notes de cadrage' })
    expect(await within(pane).findByLabelText('lecture Notes de cadrage')).toBeInTheDocument()
    expect(within(pane).queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
  })
})

describe('Thèmes — « Précédent » pendant la rédaction d’un document (ticket 633ea4ea)', () => {
  // Deux documents locaux : on rédige « Atelier », on revient vers « Notes » par l'historique.
  const DOCS: LocalDoc[] = [
    { slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: null },
    { slug: 'atelier', title: 'Atelier', path: 'themes/parcours-client/atelier.md', state: null },
  ]
  const A = '/themes/parcours-client?doc=notes'
  const B = '/themes/parcours-client?doc=atelier'

  function history(entries: string[], index = entries.length - 1) {
    const calls = setup({ documents: DOCS, history: { entries, index } })
    return { calls, r: router! }
  }
  const editor = () => screen.findByRole('textbox', { name: 'éditeur Texte de « Atelier »' })
  async function write() {
    const pane = await screen.findByRole('region', { name: 'Atelier' })
    await userEvent.click(await within(pane).findByRole('button', { name: 'Modifier' }))
    await userEvent.type(await editor(), ' Ajout.')
  }
  const go = (r: ReturnType<typeof createMemoryRouter>, to: number | string) =>
    act(async () => {
      await (typeof to === 'number' ? r.navigate(to) : r.navigate(to))
    })
  const guardDialog = () => screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
  const location = (r: ReturnType<typeof createMemoryRouter>) => r.state.location.pathname + r.state.location.search

  it('texte modifié, « Précédent » : la question est posée ; « Rester » garde le texte et l’adresse', async () => {
    const { r } = history([A, B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Rester' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await editor()).toHaveValue('# Atelier\n\nCompte rendu.\n Ajout.')
    await waitFor(() => expect(location(r)).toBe(B))
  })

  it('« Continuer sans enregistrer » : l’autre document s’affiche, rien n’est écrit', async () => {
    const { calls, r } = history([A, B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(await screen.findByRole('region', { name: 'Notes de cadrage' })).toBeInTheDocument()
    expect(location(r)).toBe(A)
    expect(written(calls)).toEqual([])
  })

  it('« Enregistrer et continuer » : le texte est enregistré, puis l’autre document s’affiche', async () => {
    const { calls, r } = history([A, B])
    await write()
    await go(r, -1)
    await userEvent.click(within(await guardDialog()).getByRole('button', { name: 'Enregistrer et continuer' }))
    expect(await screen.findByRole('region', { name: 'Notes de cadrage' })).toBeInTheDocument()
    expect(written(calls)).toEqual([`PUT ${THEME}/documents/atelier`])
    expect(bodyOf(calls, 'PUT', `${THEME}/documents/atelier`)).toEqual({ text: '# Atelier\n\nCompte rendu.\n Ajout.' })
    expect(location(r)).toBe(A)
  })

  it('sans modification, « Précédent » ne demande rien', async () => {
    const { r } = history([A, B])
    await screen.findByRole('region', { name: 'Atelier' })
    await go(r, -1)
    expect(await screen.findByRole('region', { name: 'Notes de cadrage' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('texte modifié, un autre paramètre de l’adresse change (filtre) : rien n’est demandé', async () => {
    const { r } = history([B])
    await write()
    await go(r, `${B}&q=atelier`)
    await waitFor(() => expect(location(r)).toBe(`${B}&q=atelier`))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await editor()).toHaveValue('# Atelier\n\nCompte rendu.\n Ajout.')
  })
})
