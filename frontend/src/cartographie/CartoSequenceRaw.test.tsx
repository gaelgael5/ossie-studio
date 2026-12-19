import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoSequencePage } from './CartoSequencePage'

// Import d'une séquence « depuis raw » (ticket docflow 4ddec033) : la fenêtre de sélection
// des diagrammes de séquence collectés (recherche, filtre par source), le diagramme choisi
// qui suit le chemin d'un fichier importé (conversion PlantUML et ses avertissements,
// vérification, clé proposée), l'origine notée à l'import et affichée sur la séquence,
// l'absence de diagramme, les droits.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
const { fromPlantUml } = vi.hoisted(() => ({ fromPlantUml: vi.fn() }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml }),
}))

class FakeSequence extends HTMLElement {
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  setSource() {}
  getSource() {
    return { mermaid: '', extend: { version: 1, items: {} } }
  }
  getModel() {
    return { autonumber: false, participants: [], items: [] }
  }
  getSelection() {
    return []
  }
}

beforeAll(() => {
  customElements.define('urban-sequence', FakeSequence)
})

const SPACE = '/api/spaces/s1/branches/b1'
const BASE = `${SPACE}/cartographie`
const MERMAID = 'sequenceDiagram\n  participant C as Client\n  participant API as API Commandes\n  C->>API: POST /commandes\n'
const PLANTUML = '@startuml\nskinparam monochrome true\nactor Client\nClient -> Boutique : commande\n@enduml\n'

function diagram(source: string, path: string, extra: Record<string, unknown> = {}) {
  const parts = path.split('/')
  return {
    source,
    path,
    origin: parts.slice(0, -1).join('/'),
    block: Number(parts[parts.length - 1].split('.')[0]),
    format: path.endsWith('.puml') ? 'plantuml' : 'mermaid',
    kind: 'sequence',
    title: '',
    elements: [],
    participants: [],
    error: '',
    ...extra,
  }
}

const DIAGRAMS = [
  diagram('app', 'docs/commande.mmd/1.mmd', { title: 'Commande', participants: ['Client', 'API Commandes'] }),
  diagram('app', 'docs/archi/flux.puml/2.puml', { participants: ['Client', 'Boutique', 'Banque'] }),
  diagram('erp', 'specs/facturation.mmd/1.mmd', { title: 'Facturation', participants: ['ERP', 'Banque'] }),
  // Un flowchart que le serveur aurait laissé passer : jamais proposé.
  diagram('app', 'docs/flux.mmd/1.mmd', { title: 'Flux de validation', kind: 'flowchart' }),
]

const TEXTS: Record<string, { text: string; format: string }> = {
  'app/docs/commande.mmd/1.mmd': { text: MERMAID, format: 'mermaid' },
  'app/docs/archi/flux.puml/2.puml': { text: PLANTUML, format: 'plantuml' },
}

function setup(options: { capabilities?: string[]; diagrams?: unknown[]; check?: Record<string, unknown> } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write', 'sources:read']
  const written: Record<string, Record<string, unknown>> = {}
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      const url = new URL(path, 'http://test')
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (path === `${BASE}/sequences` && method === 'GET') body = { sequences: [] }
      else if (url.pathname === `${SPACE}/raw-explorer/diagrams`) {
        const diagrams = options.diagrams ?? DIAGRAMS
        body = { diagrams, total: diagrams.length }
      } else if (url.pathname.endsWith('/diagram') && url.pathname.startsWith(`${SPACE}/raw-explorer/`)) {
        const source = url.pathname.split('/').slice(-2)[0]
        const found = TEXTS[`${source}/${url.searchParams.get('path')}`]
        body = { ...diagram(source, url.searchParams.get('path') ?? ''), ...found }
      } else if (path === `${BASE}/sequences/verifier`) {
        const req = JSON.parse(String(init?.body)) as { name?: string }
        body = options.check ?? { valid: true, error: null, name: req.name ?? 'x', suggested_key: 'SEQ-COMMANDE' }
      } else if (path === `${BASE}/sequences/importer`) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string; content: string; origin?: unknown }
        written[req.key] = {
          key: req.key,
          name: req.name,
          path: `cartographie/sequences/${req.key.toLowerCase()}.mmd`,
          annex_path: `cartographie/sequences/${req.key.toLowerCase()}.extend.yaml`,
          errors: 0,
          readable: true,
          detail_of: null,
          origin: req.origin ?? null,
          participants_linked: 0,
          messages_linked: 0,
          participants_count: 2,
          messages_count: 1,
          preview: null,
          dates: null,
          state: 'created',
          problems: [],
          content: req.content,
          annex: 'version: 1\n',
        }
        body = { ...written[req.key], revision: 'draft:1' }
      } else if (path.endsWith('/contenu')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        body = { key, mermaid: written[key]?.content ?? '', extend: null, references: [] }
      } else if (path.endsWith('/outils')) {
        body = { objets: [], flux: [] }
      } else if (path.startsWith(`${BASE}/sequences/`)) {
        body = written[decodeURIComponent(path.split('/').pop() ?? '')]
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/sequences']}>
        <Routes>
          <Route path="/cartographie/sequences" element={<CartographiePage />} />
          <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const IMPORT_BUTTON = '⇪ Importer un fichier Mermaid ou PlantUML'
const IMPORT_TITLE = 'Importer un diagramme Mermaid ou PlantUML'
const PICKER_TITLE = 'Choisir un diagramme de séquence dans raw'

/** Ouvre l'import, choisit « Depuis raw » : la fenêtre de sélection s'ouvre. */
async function openPicker(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
  await screen.findByRole('heading', { level: 1, name: 'Séquences' })
  await user.click(await screen.findByRole('button', { name: IMPORT_BUTTON }))
  const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
  await user.click(within(dialog).getByRole('button', { name: 'Depuis raw' }))
  return screen.getByRole('dialog', { name: PICKER_TITLE })
}

/** Les diagrammes proposés (la liste, pas les options du filtre par source). */
function options(picker: HTMLElement): string[] {
  const list = within(picker).queryByRole('listbox')
  if (!list) return []
  return within(list)
    .queryAllByRole('option')
    .map((o) => o.querySelector('strong')?.textContent ?? '')
}

describe('Séquences — importer un diagramme collecté dans raw (ticket 4ddec033)', () => {
  it('la fenêtre liste les diagrammes de séquence de raw : titre, source, chemin, format, participants ; jamais un flowchart', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const picker = await openPicker(user)
    await waitFor(() => expect(options(picker)).toEqual(['Commande', 'flux.puml #2', 'Facturation']))
    const asked = calls.find((c) => c.path.startsWith(`${SPACE}/raw-explorer/diagrams`))
    expect(new URL(asked!.path, 'http://test').searchParams.get('kind')).toBe('sequence')
    expect(within(picker).getByText('3 diagrammes de séquence collectés')).toBeInTheDocument()
    const commande = within(picker).getByRole('option', { name: /Commande/ })
    expect(within(commande).getByText('app / docs/commande.mmd')).toBeInTheDocument()
    expect(within(commande).getByText('Mermaid')).toBeInTheDocument()
    expect(within(commande).getByText('2 participants')).toBeInTheDocument()
    const flux = within(picker).getByRole('option', { name: /flux\.puml #2/ })
    expect(within(flux).getByText('app / docs/archi/flux.puml #2')).toBeInTheDocument()
    expect(within(flux).getByText('PlantUML')).toBeInTheDocument()
    expect(within(flux).getByText('3 participants')).toBeInTheDocument()
    expect(within(picker).queryByText('Flux de validation')).not.toBeInTheDocument()
  })

  it('recherche par titre, chemin ou nom de participant ; filtre par source', async () => {
    setup()
    const user = userEvent.setup()
    const picker = await openPicker(user)
    await waitFor(() => expect(options(picker)).toHaveLength(3))
    const search = within(picker).getByRole('searchbox', { name: 'Rechercher par titre, chemin ou participant…' })
    await user.type(search, 'factur')
    expect(options(picker)).toEqual(['Facturation'])
    await user.clear(search)
    await user.type(search, 'docs/archi')
    expect(options(picker)).toEqual(['flux.puml #2'])
    await user.clear(search)
    await user.type(search, 'banque')
    expect(options(picker)).toEqual(['flux.puml #2', 'Facturation'])
    await user.selectOptions(within(picker).getByRole('combobox', { name: 'Source' }), 'erp')
    expect(options(picker)).toEqual(['Facturation'])
    await user.clear(search)
    expect(options(picker)).toEqual(['Facturation'])
    await user.type(search, 'introuvable')
    expect(within(picker).getByText('Aucun diagramme ne correspond à la recherche.')).toBeInTheDocument()
  })

  it('un .mmd de raw : vérifié comme un fichier, clé proposée, importé avec son origine ; la séquence l’affiche', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const picker = await openPicker(user)
    await user.click(await within(picker).findByRole('option', { name: /Commande/ }))
    const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(within(dialog).getByText('app / docs/commande.mmd')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Depuis raw' })).toHaveAttribute('aria-pressed', 'true')
    const checked = calls.find((c) => c.path === `${BASE}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body))).toEqual({ content: MERMAID, filename: 'docs/commande.mmd/1.mmd', name: 'Commande' })
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-COMMANDE')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('Commande')
    expect(within(dialog).getByText('Repris du titre du diagramme ; modifiable.')).toBeInTheDocument()
    expect(within(dialog).getByText(/L’import fait une copie/)).toBeInTheDocument()
    expect(fromPlantUml).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Commande' })
    const imported = calls.find((c) => c.path === `${BASE}/sequences/importer`)
    // Le diagramme de raw tel quel (une copie), et son origine.
    expect(JSON.parse(String(imported?.body))).toEqual({
      key: 'SEQ-COMMANDE',
      name: 'Commande',
      detail_of: null,
      content: MERMAID,
      origin: { source: 'app', path: 'docs/commande.mmd/1.mmd' },
    })
    const origin = await screen.findByText(/Importée depuis raw : app \/ docs\/commande\.mmd\/1\.mmd/)
    expect(within(origin).getByRole('link', { name: 'voir dans raw' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=app&open=docs%2Fcommande.mmd%2F1.mmd',
    )
  })

  it('un PlantUML de raw : converti, les avertissements montrés avant d’enregistrer', async () => {
    const mermaid = 'sequenceDiagram\n  actor Client\n  Client->>Boutique: commande\n'
    fromPlantUml.mockReset()
    fromPlantUml.mockReturnValue({ mermaid, warnings: [{ code: 'PLANTUML_UNSUPPORTED', message: 'skinparam ignoré', line: 2 }] })
    const calls = setup()
    const user = userEvent.setup()
    const picker = await openPicker(user)
    await user.click(await within(picker).findByRole('option', { name: /flux\.puml #2/ }))
    const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
    expect(await within(dialog).findByText('Diagramme de séquence PlantUML converti en Mermaid')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith(PLANTUML)
    const warnings = within(dialog).getByRole('list', { name: 'Constructions PlantUML non converties' })
    expect(within(warnings).getByText('ligne 2 : skinparam ignoré')).toBeInTheDocument()
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    // Sans titre : le nom proposé est celui du fichier d'origine sans extension, tirets
    // changés en espaces (Gael, 19/12/2026), avec son rang.
    const checked = calls.find((c) => c.path === `${BASE}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body))).toEqual({ content: mermaid, filename: 'docs/archi/flux.puml/2.puml', name: 'flux #2' })
    // Rien n'est enregistré tant qu'on n'a pas importé.
    expect(calls.some((c) => c.path === `${BASE}/sequences/importer`)).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/sequences/importer`)).toBe(true))
    const imported = calls.find((c) => c.path === `${BASE}/sequences/importer`)
    expect(JSON.parse(String(imported?.body))).toMatchObject({
      content: mermaid,
      origin: { source: 'app', path: 'docs/archi/flux.puml/2.puml' },
    })
  })

  it('aucun diagramme de séquence dans raw : la fenêtre le dit et renvoie vers l’import d’un fichier', async () => {
    setup({ diagrams: [diagram('app', 'docs/flux.mmd/1.mmd', { kind: 'flowchart' })] })
    const user = userEvent.setup()
    const picker = await openPicker(user)
    expect(await within(picker).findByText(/Aucun diagramme de séquence n’a été collecté dans raw/)).toBeInTheDocument()
    await user.click(within(picker).getByRole('button', { name: 'Importer un fichier' }))
    const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
    expect(within(dialog).getByRole('button', { name: 'Depuis un fichier' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml')).toBeInTheDocument()
  })

  it('fermer la sélection sans choisir : retour à la fenêtre d’import, rien n’est lu', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const picker = await openPicker(user)
    await user.click(within(picker).getByRole('button', { name: 'Annuler' }))
    const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
    expect(within(dialog).getByRole('button', { name: /Choisir un diagramme de séquence dans raw…/ })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    expect(calls.some((c) => c.path.includes('/diagram?'))).toBe(false)
  })

  it('sans « Cartographie : modifier » : ni import, ni choix « depuis raw »', async () => {
    setup({ capabilities: ['cartographie:read', 'sources:read'] })
    await screen.findByRole('heading', { level: 1, name: 'Séquences' })
    await screen.findByText('Aucun diagramme de séquence dans cet espace.')
    expect(screen.queryByRole('button', { name: IMPORT_BUTTON })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Depuis raw' })).not.toBeInTheDocument()
  })

  it('sans le droit de lire raw : l’import d’un fichier seul, sans choix « depuis raw »', async () => {
    setup({ capabilities: ['cartographie:read', 'cartographie:write'] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: IMPORT_BUTTON }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid ou PlantUML' })
    expect(within(dialog).queryByRole('button', { name: 'Depuis raw' })).not.toBeInTheDocument()
    expect(within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml')).toBeInTheDocument()
  })
})
