import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DocumentationDocument } from '../apiClient'
import { DocumentPane } from '../documentation/DocumentPane'
import { UnsavedProvider } from '../referentiels/unsaved'
import { AddToThemesEntry } from './AddToThemesDialog'
import { ThemePage } from './ThemePage'

// « Ajouter dans un thème » depuis un élément (ticket c3b4d25d) : l'entrée, la fenêtre aux
// cases à cocher (plusieurs thèmes à la fois), le retrait en décochant, la création d'un
// thème depuis la fenêtre, les droits.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <div aria-label={`lecture ${label}`}>{initial}</div>
  },
}))

const BASE = '/api/spaces/s1/branches/b1/themes'
const MEMBERSHIPS = `${BASE}/-/appartenances`

interface Reference {
  type: string
  id: string
}

interface Theme {
  slug: string
  label: string
  description: string
  references: Reference[]
}

const CRM: Reference = { type: 'carto_objet', id: 'application/APP-CRM' }
const GUIDE: Reference = { type: 'documentation', id: 'architecture/guide' }
const TITLES: Record<string, string> = { 'application/APP-CRM': 'CRM', 'architecture/guide': 'Guide' }

function theme(slug: string, label: string, references: Reference[] = [], description = ''): Theme {
  return { slug, label, description, references }
}

const same = (a: Reference, b: Reference) => a.type === b.type && a.id === b.id

interface Options {
  capabilities?: string[]
  themes?: Theme[]
  /** Le refus de l'ajout de l'élément au thème tout juste créé. */
  refuseAdd?: { status: number; error: string; error_args: Record<string, unknown> }
}

interface Call {
  method: string
  path: string
  body?: string
}

/** Le faux serveur : les thèmes et ce qu'ils référencent, gardés d'un rendu à l'autre. */
function server(options: Options = {}) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['themes:read', 'themes:write', 'cartographie:read', 'documentation:read']
  let themes = options.themes ?? []
  const detail = (found: Theme) => ({
    slug: found.slug,
    label: found.label,
    description: found.description,
    path: `themes/${found.slug}/manifest.yaml`,
    state: null,
    elements: found.references.map((ref) => ({ ...ref, title: TITLES[ref.id] ?? ref.id, exists: true })),
    documents: [],
    problems: [],
  })
  const memberships = (reference: Reference) => ({
    themes: [...themes]
      .sort((a, b) => a.label.localeCompare(b.label))
      .map((found) => ({
        slug: found.slug,
        label: found.label,
        description: found.description,
        contains: found.references.some((ref) => same(ref, reference)),
      })),
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      const [route, search = ''] = path.split('?')
      const sent = () => JSON.parse(String(init?.body)) as Record<string, unknown>
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (route === MEMBERSHIPS && method === 'GET') {
        const params = new URLSearchParams(search)
        body = memberships({ type: params.get('type') ?? '', id: params.get('id') ?? '' })
      } else if (route === MEMBERSHIPS && method === 'PUT') {
        const req = sent() as unknown as Reference & { themes: string[] }
        const reference = { type: req.type, id: req.id }
        themes = themes.map((found) => {
          const without = found.references.filter((ref) => !same(ref, reference))
          return { ...found, references: req.themes.includes(found.slug) ? [...without, reference] : without }
        })
        body = { ...memberships(reference), revision: 'draft:2' }
      } else if (route === BASE && method === 'POST') {
        const req = sent() as { slug: string; label: string; description: string }
        const created = theme(req.slug, req.label, [], req.description)
        themes = [...themes, created]
        status = 201
        body = { ...detail(created), revision: 'draft:1' }
      } else if (route.startsWith(`${BASE}/`)) {
        const [slug, action] = route.slice(BASE.length + 1).split('/').map(decodeURIComponent)
        const found = themes.find((candidate) => candidate.slug === slug)
        if (!found) {
          status = 404
          body = { error: 'theme_not_found', error_args: { slug }, detail: 'x' }
        } else if (action === 'references' && method === 'POST' && options.refuseAdd) {
          status = options.refuseAdd.status
          body = { error: options.refuseAdd.error, error_args: options.refuseAdd.error_args, detail: 'x' }
        } else if (action === 'references' && method === 'POST') {
          const req = sent() as { references: Reference[] }
          const next = { ...found, references: [...found.references, ...req.references] }
          themes = themes.map((candidate) => (candidate.slug === slug ? next : candidate))
          body = { ...detail(next), revision: 'draft:2' }
        } else body = detail(found)
      } else if (route.startsWith('/api/spaces/s1/branches/b1/documentation/documents/')) {
        body = { id: 'architecture/guide', title: 'Guide', nature: 'local', text: '# Guide\n' }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function show(at: string, element: React.ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/themes/:slug" element={<ThemePage />} />
          <Route path="*" element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** L'écran d'un élément : sa barre d'actions, avec l'entrée. */
function showEntry(reference: Reference = CRM, title = 'CRM') {
  return show('/element', <AddToThemesEntry spaceId="s1" branchId="b1" reference={reference} title={title} />)
}

const THREE = () => [theme('ventes', 'Ventes'), theme('parcours-client', 'Parcours client'), theme('finance', 'Finance')]
const written = (calls: Call[]) => calls.filter((call) => call.method !== 'GET')
const entry = () => screen.findByRole('button', { name: 'Ajouter dans un thème' })
const box = (dialog: HTMLElement, label: RegExp) => within(dialog).getByRole('checkbox', { name: label })

async function open(title = 'CRM') {
  await userEvent.click(await entry())
  return screen.findByRole('dialog', { name: `Ajouter « ${title} » dans un thème` })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('« Ajouter dans un thème » depuis un élément (ticket c3b4d25d)', () => {
  it('critère 1 : un élément ajouté à trois thèmes apparaît dans chacun des trois', async () => {
    const calls = server({ themes: THREE() })
    const view = showEntry()
    const dialog = await open()
    // Tous les thèmes, par label ; aucun ne contient encore l'élément.
    const boxes = await within(dialog).findAllByRole('checkbox')
    expect(boxes).toHaveLength(3)
    for (const checkbox of boxes) expect(checkbox).not.toBeChecked()
    // Rien de coché : rien à valider.
    expect(within(dialog).getByRole('button', { name: 'Aucun changement' })).toBeDisabled()
    // Plusieurs à la fois : le bouton dit ce qui va changer.
    await userEvent.click(box(dialog, /Ventes/))
    expect(within(dialog).getByRole('button', { name: 'Ajouter à 1 thème' })).toBeEnabled()
    await userEvent.click(box(dialog, /Parcours client/))
    await userEvent.click(box(dialog, /Finance/))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 3 thèmes' }))
    // Une seule écriture, pour les trois thèmes ; la fenêtre se ferme.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(written(calls)).toEqual([
      {
        method: 'PUT',
        path: MEMBERSHIPS,
        body: JSON.stringify({ ...CRM, themes: ['finance', 'parcours-client', 'ventes'] }),
      },
    ])
    // L'élément apparaît dans chacun des trois thèmes.
    view.unmount()
    for (const slug of ['ventes', 'parcours-client', 'finance']) {
      const page = show(`/themes/${slug}`, null)
      const objects = await screen.findByRole('region', { name: 'Objets de cartographie' })
      expect(within(objects).getByRole('link', { name: /CRM/ })).toBeInTheDocument()
      page.unmount()
    }
  })

  it('critère 2 : rouvrir la fenêtre sur le même élément montre les trois thèmes cochés', async () => {
    server({ themes: [...THREE(), theme('archives', 'Archives')] })
    showEntry()
    let dialog = await open()
    await within(dialog).findAllByRole('checkbox')
    for (const label of [/Ventes/, /Parcours client/, /Finance/]) await userEvent.click(box(dialog, label))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 3 thèmes' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    // Rouverte : les trois thèmes sont cochés, le quatrième non, et il n'y a rien à valider.
    dialog = await open()
    await waitFor(() => expect(box(dialog, /Ventes/)).toBeChecked())
    expect(box(dialog, /Parcours client/)).toBeChecked()
    expect(box(dialog, /Finance/)).toBeChecked()
    expect(box(dialog, /Archives/)).not.toBeChecked()
    expect(within(dialog).getByRole('button', { name: 'Aucun changement' })).toBeDisabled()
    // Rien en attente : le bouton ne dit pas « Annuler », il ferme.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('décocher un thème en retire l’élément, sans supprimer l’original', async () => {
    const calls = server({ themes: [theme('ventes', 'Ventes', [CRM, GUIDE]), theme('finance', 'Finance', [CRM]), theme('archives', 'Archives')] })
    showEntry()
    const dialog = await open()
    await waitFor(() => expect(box(dialog, /Ventes/)).toBeChecked())
    // « Ventes » décoché, « Archives » coché : ajouté ici, retiré là, d'un seul geste.
    await userEvent.click(box(dialog, /Ventes/))
    expect(within(dialog).getByRole('button', { name: 'Retirer de 1 thème' })).toBeEnabled()
    expect(within(dialog).getByText('L’original n’est pas supprimé : il reste à sa place, et dans les autres thèmes.')).toBeInTheDocument()
    await userEvent.click(box(dialog, /Archives/))
    expect(within(dialog).getByText('à retirer')).toBeInTheDocument()
    expect(within(dialog).getByText('à ajouter')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 1 thème, retirer de 1 thème' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(written(calls)).toEqual([
      { method: 'PUT', path: MEMBERSHIPS, body: JSON.stringify({ ...CRM, themes: ['archives', 'finance'] }) },
    ])
    // Recocher puis décocher revient à l'état de départ : rien à valider.
    const again = await open()
    await waitFor(() => expect(box(again, /Archives/)).toBeChecked())
    await userEvent.click(box(again, /Finance/))
    await userEvent.click(box(again, /Finance/))
    expect(within(again).getByRole('button', { name: 'Aucun changement' })).toBeDisabled()
  })

  it('la recherche filtre les thèmes sans perdre ce qui est coché', async () => {
    const calls = server({ themes: [theme('ventes', 'Ventes', [], 'Vendre et facturer.'), theme('finance', 'Finance'), theme('parcours-client', 'Parcours client')] })
    showEntry()
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('checkbox', { name: /Finance/ }))
    const search = within(dialog).getByRole('searchbox', { name: 'Rechercher un thème' })
    // Sur le label, le slug et la description, sans casse ni accents.
    await userEvent.type(search, 'FACTURER')
    expect(within(dialog).getAllByRole('checkbox')).toHaveLength(1)
    await userEvent.click(box(dialog, /Ventes/))
    await userEvent.clear(search)
    await userEvent.type(search, 'introuvable')
    expect(within(dialog).getByText('Aucun thème ne correspond à la recherche.')).toBeInTheDocument()
    // Entrée dans la recherche ne valide pas.
    await userEvent.type(search, '{Enter}')
    expect(written(calls)).toEqual([])
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 2 thèmes' }))
    await waitFor(() => expect(written(calls)).toHaveLength(1))
    expect(JSON.parse(written(calls)[0].body ?? '{}')).toEqual({ ...CRM, themes: ['finance', 'ventes'] })
  })

  it('critère 3 : sans aucun thème dans l’espace, la fenêtre propose d’en créer un', async () => {
    const calls = server({ themes: [] })
    showEntry()
    const dialog = await open()
    // Pas de liste à cocher : la fenêtre s'ouvre sur la création.
    expect(await within(dialog).findByText(/Cet espace n’a encore aucun thème/)).toBeInTheDocument()
    expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument()
    const create = within(dialog).getByRole('button', { name: 'Créer le thème et y ajouter l’élément' })
    expect(create).toBeDisabled()
    // Le label préremplit le slug ; la description est libre.
    await userEvent.type(within(dialog).getByLabelText('Label'), 'Parcours client')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('parcours-client')
    await userEvent.type(within(dialog).getByLabelText('Description'), 'De la commande à la facture.')
    await userEvent.click(create)
    // Le thème créé reçoit directement l'élément : il est dans la liste, coché.
    await waitFor(() => expect(box(dialog, /Parcours client/)).toBeChecked())
    expect(within(dialog).getByRole('status')).toHaveTextContent('Le thème « Parcours client » est créé : « CRM » y est rangé.')
    expect(written(calls)).toEqual([
      {
        method: 'POST',
        path: BASE,
        body: JSON.stringify({ slug: 'parcours-client', label: 'Parcours client', description: 'De la commande à la facture.' }),
      },
      { method: 'POST', path: `${BASE}/parcours-client/references`, body: JSON.stringify({ references: [CRM] }) },
    ])
    // Rien d'autre en attente : on ferme.
    expect(within(dialog).getByRole('button', { name: 'Aucun changement' })).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('un nouveau thème se crée depuis la liste, sans perdre ce qui est coché', async () => {
    const calls = server({ themes: THREE() })
    showEntry()
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('checkbox', { name: /Ventes/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Nouveau thème' }))
    expect(within(dialog).getByText('Le nouveau thème reçoit directement « CRM ».')).toBeInTheDocument()
    // Annuler la création ramène à la liste, où « Ventes » est toujours coché.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(box(dialog, /Ventes/)).toBeChecked()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Nouveau thème' }))
    await userEvent.type(within(dialog).getByLabelText('Label'), 'Archives 2026')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le thème et y ajouter l’élément' }))
    await waitFor(() => expect(box(dialog, /Archives 2026/)).toBeChecked())
    // « Ventes » attend toujours la validation.
    expect(box(dialog, /Ventes/)).toBeChecked()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 1 thème' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(written(calls).map((call) => `${call.method} ${call.path}`)).toEqual([
      `POST ${BASE}`,
      `POST ${BASE}/archives-2026/references`,
      `PUT ${MEMBERSHIPS}`,
    ])
    expect(JSON.parse(written(calls)[2].body ?? '{}')).toEqual({ ...CRM, themes: ['archives-2026', 'ventes'] })
  })

  it('le thème créé mais qui n’a pas pu recevoir l’élément est montré décoché, avec le refus', async () => {
    server({
      themes: [],
      refuseAdd: { status: 422, error: 'theme_reference_unknown', error_args: { slug: 'ventes', type: 'carto_objet', id: 'application/APP-CRM' } },
    })
    showEntry()
    const dialog = await open()
    await userEvent.type(await within(dialog).findByLabelText('Label'), 'Ventes')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le thème et y ajouter l’élément' }))
    await waitFor(() => expect(box(dialog, /Ventes/)).not.toBeChecked())
    expect(
      within(dialog).getByText('L’élément « application/APP-CRM » n’existe pas (ou plus) : il ne peut pas être ajouté au thème.'),
    ).toBeInTheDocument()
  })

  it('critère 4 : sans droit d’écriture sur les thèmes, l’entrée n’est pas montrée', async () => {
    const calls = server({ themes: THREE(), capabilities: ['themes:read', 'cartographie:read', 'cartographie:write'] })
    show(
      '/element',
      <>
        <h1>CRM</h1>
        <AddToThemesEntry spaceId="s1" branchId="b1" reference={CRM} title="CRM" />
      </>,
    )
    await screen.findByRole('heading', { name: 'CRM' })
    await waitFor(() => expect(calls.some((call) => call.path === '/api/session')).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Ajouter dans un thème' })).not.toBeInTheDocument())
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

// Le volet d'un document de la Documentation : l'entrée est dans sa barre d'actions.
const DOCUMENT: DocumentationDocument = {
  id: 'architecture/guide',
  directory: 'architecture',
  slug: 'guide',
  nature: 'local',
  title: 'Guide',
  path: 'documentation/architecture/guide.md',
  files: ['documentation/architecture/guide.md'],
  readonly: false,
  state: null,
  problems: [],
}

function showDocument(document: DocumentationDocument, editable = false) {
  const nothing = () => undefined
  return show(
    '/documentation',
    <UnsavedProvider>
      <DocumentPane
        spaceId="s1"
        branchId="b1"
        document={document}
        directories={[]}
        editable={editable}
        startEditing={false}
        onOpenDirectory={nothing}
        onEditLink={nothing}
        onMove={nothing}
        onDelete={nothing}
      />
    </UnsavedProvider>,
  )
}

describe('« Ajouter dans un thème » sur un document de la Documentation (ticket c3b4d25d)', () => {
  it('un document se range dans plusieurs thèmes, même sans le droit d’écrire la Documentation', async () => {
    const calls = server({ themes: THREE(), capabilities: ['themes:read', 'themes:write', 'documentation:read'] })
    showDocument(DOCUMENT)
    const dialog = await open('Guide')
    await userEvent.click(await within(dialog).findByRole('checkbox', { name: /Ventes/ }))
    await userEvent.click(box(dialog, /Finance/))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter à 2 thèmes' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    // L'identité du document : son chemin sans `.md`.
    expect(written(calls)).toEqual([
      { method: 'PUT', path: MEMBERSHIPS, body: JSON.stringify({ ...GUIDE, themes: ['finance', 'ventes'] }) },
    ])
    // Pas le droit d'écrire la Documentation : ni « Déplacer » ni « Supprimer ».
    expect(screen.queryByRole('button', { name: 'Déplacer' })).not.toBeInTheDocument()
  })

  it('critère 4 : sans droit d’écriture sur les thèmes, le document n’a pas l’entrée', async () => {
    server({ themes: THREE(), capabilities: ['themes:read', 'documentation:read', 'documentation:write'] })
    showDocument(DOCUMENT, true)
    expect(await screen.findByRole('button', { name: 'Déplacer' })).toBeInTheDocument()
    await screen.findByLabelText('Guide', { selector: 'section' })
    expect(screen.queryByRole('button', { name: 'Ajouter dans un thème' })).not.toBeInTheDocument()
  })

  it('le document d’un répertoire virtuel (un contrat) n’a pas l’entrée', async () => {
    server({ themes: THREE() })
    showDocument({ ...DOCUMENT, id: '@contrats/CTR-CRM/guide', directory: '@contrats/CTR-CRM' })
    await screen.findByRole('heading', { name: 'Guide' })
    await waitFor(() => expect(screen.queryByText('Chargement…')).not.toBeInTheDocument())
    expect(screen.queryByRole('button', { name: 'Ajouter dans un thème' })).not.toBeInTheDocument()
  })
})
