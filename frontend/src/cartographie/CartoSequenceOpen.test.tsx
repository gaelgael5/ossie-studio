import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoSequencePage } from './CartoSequencePage'
import { describeWorkStretch } from './workStretchTesting'
import { DiagramReader } from './DiagramReader'
import { referenceFrom } from './SequenceInspector'
import { foundReferences, withCurrentNames, withReference } from './SequenceLinks'
import { participantAlias } from './urbanSequence'
import type { SequenceItem, SequenceParticipant, SequencePatch, SequenceTextEditor } from './urbanSequence'

// L'éditeur d'une séquence (composant urban-sequence) dans sa page : ouverture,
// enregistrement, lecture seule, boîte à outils d'Ossie, panneau de propriétés d'Ossie à la
// place de la fenêtre intégrée, description Markdown, objets liés au diagramme (ticket
// d5c307a2), message tracé et liens des items par `reference` (ticket 481c0dc1).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le vrai composant est servi par le backend : ici, un élément de remplacement qui garde
// ce qu'Ossie lui passe.
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))
// BlockNote ne tourne pas dans jsdom : un champ texte qui garde le contrat (`onChange`).
vi.mock('../components/MarkdownEditor', () => ({
  default: ({ initial, label, onChange }: { initial: string; label: string; onChange?: (markdown: string) => void }) => (
    <textarea aria-label={label} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
  ),
}))

const MERMAID = 'sequenceDiagram\n  actor client as Client\n  participant boutique as Boutique\n  %% @m-1a2b\n  client->>boutique: commande\n'
// Les liens des participants et des messages : la clé du composant `reference` (ticket 481c0dc1).
const CLIENT = { cle: 'ACT-CLIENT', type: 'acteur', nom: 'Client final' }
const FLX_COMMANDE = { cle: 'FLX-COMMANDE', type: 'flux', nom: 'Commande passée' }
const BOUTIQUE = { cle: 'APP-BOUTIQUE', type: 'application', nom: 'Boutique' }
const PANIER = { cle: 'OBJ-PANIER', type: 'document-metier', nom: 'Panier' }
const COMMANDE = { cle: 'INT-COMMANDE', type: 'interaction', nom: 'Commande en ligne' }
const EXTEND = {
  version: 1,
  nom: 'Passage de commande',
  detaille: 'interaction/INT-COMMANDE',
  items: { client: { reference: CLIENT }, 'm-1a2b': { reference: FLX_COMMANDE } },
}
const SAVED_MERMAID = `${MERMAID}  boutique-->>client: confirmation\n`
const SAVED_ITEMS = { client: { reference: CLIENT }, 'm-1a2b': { reference: FLX_COMMANDE } }

const CLICHE = '3f6d2a1e-7b4c-4e8a-9d21-5c0b8e7a6f13'
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T

class FakeSequence extends HTMLElement {
  static last: FakeSequence | null = null
  readonly = false
  toolbox: 'default' | 'none' = 'default'
  view: 'diagram' | 'source' = 'diagram'
  delegates: { textEditor?: SequenceTextEditor } = {}
  /** Ce qui est lu à l'ajout à la page. */
  atConnect: { readonly: boolean; toolbox: string } | null = null
  opened: { mermaid: string; extend?: unknown } | null = null
  participants: SequenceParticipant[] = []
  items: SequenceItem[] = []
  selected: string[] = []
  calls: [string, ...unknown[]][] = []
  applied: [string, SequencePatch][] = []
  selectPrevented: boolean | null = null
  /** L'entrée d'annexe du diagramme entier (`diagram`, urban-sequence 1.0.0). */
  diagram: Record<string, unknown> = {}
  connectedCallback() {
    FakeSequence.last = this
    this.atConnect = { readonly: this.readonly, toolbox: this.toolbox }
  }
  /** Les lignes Mermaid des messages tracés au dessin (`drawMessage`). */
  drawn: string[] = []
  /** Faux : une version du composant sans `setReferenceStyles` (ticket e64d1d6b, critère 5). */
  static withStyles = true
  /** Ce qui a été donné, dans l'ordre : `styles` (setReferenceStyles) et `source` (setSource). */
  steps: string[] = []
  referenceStyles: Record<string, unknown>[] = []
  setReferenceStyles?: (styles: Record<string, unknown>) => void
  constructor() {
    super()
    if (FakeSequence.withStyles)
      this.setReferenceStyles = (styles) => {
        this.steps.push('styles')
        this.referenceStyles.push(styles)
      }
  }
  setSource(source: { mermaid: string; extend?: unknown }) {
    this.steps.push('source')
    this.opened = source
    const extend = source.extend as { diagram?: Record<string, unknown>; items?: Record<string, Record<string, unknown>> } | null | undefined
    this.diagram = extend?.diagram ? clone(extend.diagram) : {}
    // Comme le composant : l'entrée d'annexe de chaque item (description, `reference`…).
    const entry = (id: string) => clone(extend?.items?.[id] ?? {})
    this.participants = [
      { kind: 'participant', id: 'client', type: 'actor', label: 'Client', extend: entry('client') },
      { kind: 'participant', id: 'boutique', type: 'participant', label: 'Boutique', extend: entry('boutique') },
    ]
    this.items = [
      { kind: 'message', id: 'm-1a2b', from: 'client', to: 'boutique', arrow: 'solid-arrow', label: 'commande', number: null, extend: entry('m-1a2b') },
    ]
  }
  getSource() {
    // `origine` : une séquence importée depuis raw (ticket 4ddec033), clé gardée par le serveur.
    const origine = { source: 'app', chemin: 'docs/commande.mmd/1.mmd' }
    // Comme le composant : l'entrée `diagram` est absente tant qu'elle est vide, de même que
    // l'entrée d'un item.
    const diagram = Object.keys(this.diagram).length > 0 ? { diagram: this.diagram } : {}
    const items = Object.fromEntries(
      [...this.participants, ...this.items].filter((i) => Object.keys(i.extend).length > 0).map((i) => [i.id, clone(i.extend)]),
    )
    return {
      mermaid: SAVED_MERMAID + this.drawn.join(''),
      // `cliches` : les pointeurs des clichés exposés (ticket f67dbc4b), rendus tels que reçus.
      extend: { version: 1 as const, nom: 'Passage de commande', detaille: 'interaction/INT-COMMANDE', origine, cliches: [CLICHE], ...diagram, items },
    }
  }
  /** Un message tracé à la souris d'un participant à un autre : comme le composant, il est
   *  ajouté, la modification émise, puis il est sélectionné (événement de sélection). */
  drawMessage(from: string, to: string, id = 'm-7f3a') {
    this.items.push({ kind: 'message', id, from, to, arrow: 'solid-arrow', label: '', number: null, extend: {} })
    this.drawn.push(`  %% @${id}\n  ${from}->>${to}: \n`)
    this.changed()
    this.emitSelect([id])
  }
  getModel() {
    return { autonumber: false, participants: [...this.participants], items: [...this.items], extend: { ...this.diagram } }
  }
  /** Fusion clé à clé dans l'entrée du diagramme, `null` retire la clé ; émet le changement. */
  updateDiagram(patch: { extend: Record<string, unknown> }) {
    this.calls.push(['updateDiagram', patch])
    const next = { ...this.diagram }
    for (const [k, v] of Object.entries(patch.extend)) {
      if (v === null) delete next[k]
      else next[k] = v
    }
    this.diagram = next
    this.changed()
  }
  find(id: string): SequenceItem | undefined {
    return [...this.participants, ...this.items].find((i) => i.id === id)
  }
  getSelection() {
    return this.selected.map((id) => this.find(id)).filter((i): i is SequenceItem => i !== undefined)
  }
  select(ids: string[]) {
    this.selected = ids
  }
  insertParticipant(options: { id: string; label?: string; type?: 'participant' | 'actor' }) {
    this.calls.push(['insertParticipant', options])
    this.participants.push({ kind: 'participant', id: options.id, label: options.label ?? options.id, type: options.type ?? 'participant', extend: {} })
    this.changed()
    this.emitSelect([options.id])
  }
  insertMessage(options: { from: string; to: string; label?: string; arrow?: string; after?: string }) {
    this.calls.push(['insertMessage', options])
    const id = `m-new${this.items.length}`
    this.items.push({ kind: 'message', id, from: options.from, to: options.to, arrow: 'solid-arrow', label: options.label ?? '', number: null, extend: {} })
    this.changed()
    this.emitSelect([id])
  }
  insertNote(options: { position: 'left' | 'right' | 'over'; participants: string[]; text?: string; after?: string }) {
    this.calls.push(['insertNote', options])
    const id = `n-new${this.items.length}`
    this.items.push({ kind: 'note', id, position: options.position, participants: options.participants, text: options.text ?? '', extend: {} })
    this.changed()
    this.emitSelect([id])
  }
  wrap(ids: string[], type: string, label?: string) {
    this.calls.push(['wrap', ids, type, label])
    if (ids.includes('m-loin')) throw Object.assign(new Error('sélection non continue'), { code: 'SELECTION_NOT_CONTIGUOUS' })
    const block: SequenceItem = { kind: 'block', id: 'b-new', type: type as 'loop', branches: [{ label: label ?? '', children: ids }], extend: {} }
    this.items.push(block)
    // Comme le composant : la sélection passe sur le bloc, sans événement de sélection.
    this.selected = ['b-new']
    this.changed()
  }
  unwrap(id: string) {
    this.calls.push(['unwrap', id])
  }
  addBranch(id: string, label?: string) {
    this.calls.push(['addBranch', id, label])
  }
  moveUp() {}
  moveDown() {}
  remove(ids?: string[]) {
    if (!ids) return super.remove()
    this.calls.push(['remove', ids])
    this.items = this.items.filter((i) => !ids.includes(i.id))
    this.participants = this.participants.filter((p) => !ids.includes(p.id))
    this.selected = this.selected.filter((id) => !ids.includes(id))
    this.changed()
  }
  update(id: string, patch: SequencePatch) {
    this.calls.push(['update', id, patch])
    const item = this.find(id) as unknown as Record<string, unknown> | undefined
    if (!item) throw Object.assign(new Error('inconnu'), { code: 'UNKNOWN_ID' })
    const { extend, ...rest } = patch
    Object.assign(item, rest)
    const entry = item.extend as Record<string, unknown>
    for (const [k, v] of Object.entries(extend ?? {})) {
      if (v === null) delete entry[k]
      else entry[k] = v
    }
    this.changed()
  }
  /** Un clic dans le dessin : l'événement annulable, avec `apply`. */
  emitSelect(ids: string[]) {
    this.selected = ids
    const event = new CustomEvent('urban-sequence-select', {
      cancelable: true,
      detail: {
        items: this.getSelection(),
        apply: (id: string, patch: SequencePatch) => {
          this.applied.push([id, patch])
          this.update(id, patch)
        },
      },
    })
    this.dispatchEvent(event)
    this.selectPrevented = event.defaultPrevented
  }
  changed() {
    this.dispatchEvent(new CustomEvent('urban-sequence-change', { detail: this.getSource() }))
  }
}

beforeAll(() => {
  customElements.define('urban-sequence', FakeSequence)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg viewBox="0 0 16 16"></svg>'
const SUMMARY = {
  key: 'SEQ-COMMANDE',
  name: 'Passage de commande',
  path: 'cartographie/sequences/seq-commande.mmd',
  annex_path: 'cartographie/sequences/seq-commande.extend.yaml',
  errors: 0,
  readable: true,
  detail_of: { key: 'INT-COMMANDE', ref: 'interaction/INT-COMMANDE', name: 'Commande en ligne', exists: true },
  participants_linked: 1,
  messages_linked: 1,
  participants_count: 2,
  messages_count: 1,
  preview: null,
  dates: null,
  state: null,
}
const DETAIL = { ...SUMMARY, problems: [], content: MERMAID, annex: 'version: 1\n' }
const REFERENCES = [
  { ref: 'acteur/ACT-CLIENT', cle: 'ACT-CLIENT', nom: 'Client final', type: 'acteur' },
  { ref: 'flux/FLX-COMMANDE', cle: 'FLX-COMMANDE', nom: 'Commande passée', type: 'flux' },
]
// Les liens des items trouvés par le serveur (`item_references` de `…/contenu`).
const ITEM_REFERENCES = [
  { item: 'client', ...CLIENT, ref: 'acteur/ACT-CLIENT' },
  { item: 'm-1a2b', ...FLX_COMMANDE, ref: 'flux/FLX-COMMANDE' },
]
const flow = (key: string, name: string) => ({
  ref: `flux/${key}`, key, name, type: 'flux', source: 'acteur/ACT-CLIENT', target: 'application/APP-BOUTIQUE', source_name: 'Client final', target_name: 'Boutique',
})
const TOOLS = {
  objets: [
    { ref: 'application/APP-BOUTIQUE', key: 'APP-BOUTIQUE', name: 'Boutique', type: 'application', type_label: 'Application', archimate: 'ApplicationComponent', icon: ICON },
    { ref: 'acteur/ACT-CLIENT', key: 'ACT-CLIENT', name: 'Client final', type: 'acteur', type_label: 'Acteur', archimate: 'BusinessActor', icon: ICON },
    { ref: 'document-metier/OBJ-PANIER', key: 'OBJ-PANIER', name: 'Panier', type: 'document-metier', type_label: 'Document métier', archimate: 'BusinessObject', icon: ICON },
  ],
  flux: [
    flow('FLX-COMMANDE', 'Commande passée'),
    flow('FLX-PAIEMENT', 'Paiement'),
    flow('FLX-LIVRAISON', 'Livraison'),
    flow('FLX-RETOUR', 'Retour'),
    flow('FLX-FACTURE', 'Facture'),
  ],
}

type Call = { method: string; path: string; body?: string }

function setup(
  options: {
    capabilities?: string[]
    saveRefused?: boolean
    /** Remplace ce que rend `…/contenu` (annexe, objets liés trouvés). */
    content?: Record<string, unknown>
    /** Remplace les problèmes trouvés à la lecture. */
    problems?: unknown[]
    /** Remplace la boîte à outils (`…/outils`). */
    tools?: typeof TOOLS
    /** La liste des clichés de la séquence (ticket f67dbc4b). */
    snapshots?: Record<string, unknown>
    /** Le style du type `flux` dans la liste des types (ticket e64d1d6b) ; absent : aucun. */
    fluxStyle?: Record<string, unknown> | null
  } = {},
) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  FakeSequence.last = null
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (path === `${BASE}/sequences/SEQ-COMMANDE` && method === 'PUT') {
        if (options.saveRefused) {
          status = 400
          body = {
            error: 'carto_sequence_invalid',
            error_args: {
              key: 'SEQ-COMMANDE',
              problems: [
                { code: 'sequence_flow_unknown', detail: 'flux/FLX-ABSENT', field: 'm-1a2b' },
                { code: 'sequence_flow_not_flow', detail: 'application/APP-BOUTIQUE', field: 'm-7f3a' },
              ],
            },
          }
        } else body = { ...SUMMARY, revision: 'draft:2' }
      } else if (path === `${BASE}/sequences/SEQ-COMMANDE`) body = { ...DETAIL, problems: options.problems ?? DETAIL.problems }
      else if (path === `${BASE}/sequences/SEQ-COMMANDE/contenu`)
        body = { key: 'SEQ-COMMANDE', mermaid: MERMAID, extend: EXTEND, references: REFERENCES, item_references: ITEM_REFERENCES, ...options.content }
      else if (path === `${BASE}/sequences/SEQ-COMMANDE/outils`) body = options.tools ?? TOOLS
      else if (path.startsWith('/api/spaces/s1/branches/b1/cliches?')) body = options.snapshots ?? {}
      else if (path === `${BASE}/types`)
        body = {
          readonly: false,
          types: [
            { slug: 'acteur', title: 'Acteur', archimate: 'BusinessActor', style: null, path: 'a', properties: 0, objects: 1, state: null },
            { slug: 'flux', title: 'Flux', archimate: 'Flow', style: options.fluxStyle ?? null, path: 'f', properties: 0, objects: 5, state: null },
          ],
        }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/sequences/SEQ-COMMANDE']}>
        <Routes>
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

async function editor(): Promise<FakeSequence> {
  await waitFor(() => expect(FakeSequence.last?.opened ?? null).not.toBeNull())
  return FakeSequence.last!
}

/** L'éditeur ouvert et la boîte à outils remplie et utilisable, le groupe « Document métier »
 * ouvert (les groupes de types sont repliés par défaut). */
async function readyEditor(): Promise<FakeSequence> {
  const element = await editor()
  const group = await screen.findByRole('button', { name: 'Document métier : 1 objet' })
  if (group.getAttribute('aria-expanded') !== 'true') fireEvent.click(group)
  await waitFor(() => expect(screen.getByRole('button', { name: 'Ajouter Panier comme participant' })).toBeEnabled())
  return element
}

const inspector = () => screen.getByRole('complementary', { name: 'Propriétés' })

describe('Cartographie — ouvrir et enregistrer une séquence', () => {
  it('le composant reçoit le Mermaid et l’annexe tels qu’ils sont rangés ; boîte à outils intégrée masquée', async () => {
    setup()
    const element = await editor()
    expect(element.opened).toEqual({ mermaid: MERMAID, extend: EXTEND })
    expect(element.atConnect).toEqual({ readonly: false, toolbox: 'none' })
    expect(typeof element.delegates.textEditor).toBe('function')
    expect(screen.getByRole('heading', { level: 1, name: 'Passage de commande' })).toBeInTheDocument()
    // Sans sélection, le panneau montre la séquence et ses fichiers.
    const summary = within(inspector()).getByRole('region', { name: 'La séquence' })
    expect(within(summary).getByText('2 participants')).toBeInTheDocument()
    expect(within(summary).getByText('cartographie/sequences/seq-commande.mmd')).toBeInTheDocument()
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })

  it('le sélecteur passe du dessin au texte Mermaid', async () => {
    setup()
    const element = await editor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Source Mermaid' }))
    await waitFor(() => expect(element.view).toBe('source'))
    await user.click(screen.getByRole('button', { name: 'Dessin' }))
    await waitFor(() => expect(element.view).toBe('diagram'))
  })

  it('enregistrer : ce que rend getSource() part au serveur, sans le nom, le rattachement, l’origine ni les clichés', async () => {
    const calls = setup()
    const element = await readyEditor()
    act(() => element.changed())
    expect(await screen.findByText('modifié, non enregistré')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/sequences/SEQ-COMMANDE`)
    // Le serveur garde le nom, le rattachement, l'origine (import depuis raw) et les pointeurs
    // des clichés (ticket f67dbc4b) de l'annexe actuelle.
    expect(JSON.parse(put.body!)).toEqual({ mermaid: SAVED_MERMAID, extend: { version: 1, items: SAVED_ITEMS } })
    await waitFor(() => expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument())
  })

  it('Ctrl+S enregistre', async () => {
    const calls = setup()
    const element = await readyEditor()
    act(() => element.changed())
    await screen.findByText('modifié, non enregistré')
    const user = userEvent.setup()
    await user.keyboard('{Control>}s{/Control}')
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/sequences/SEQ-COMMANDE`)).toBe(true))
  })

  it('enregistrer refusé : les problèmes sont nommés, la modification reste', async () => {
    setup({ saveRefused: true })
    const element = await readyEditor()
    act(() => element.changed())
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Cette séquence n’est pas valide ; rien n’a été écrit.')).toBeInTheDocument()
    expect(screen.getByText('relation Flux citée par un message introuvable (flux/FLX-ABSENT)')).toBeInTheDocument()
    // Un message lié à un objet qui n'est pas une relation Flux (critère 7 du ticket 481c0dc1).
    expect(screen.getByText('un message ne porte qu’une relation Flux (application/APP-BOUTIQUE)')).toBeInTheDocument()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })
})

describe('Cartographie — exposer une séquence sur un site tiers (ticket f67dbc4b)', () => {
  const LIST = { genre: 'sequences', key: 'SEQ-COMMANDE', published: true, fingerprint: 'a'.repeat(64), draft_changed: false }

  it('avec le droit d’exposer : le bouton et la liste des clichés de la séquence', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: true, items: [] } })
    await editor()
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Clichés exposés (0)' })).toBeInTheDocument()
    const listed = calls.find((c) => c.path.includes('/cliches?'))!
    expect(new URLSearchParams(listed.path.split('?')[1]).get('genre')).toBe('sequences')
    expect(new URLSearchParams(listed.path.split('?')[1]).get('cle')).toBe('SEQ-COMMANDE')
  })

  it('sans le droit, sans cliché : ni bouton ni liste', async () => {
    const calls = setup({ snapshots: { ...LIST, can_expose: false, items: [] } })
    await editor()
    await waitFor(() => expect(calls.some((c) => c.path.includes('/cliches?'))).toBe(true))
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Clichés exposés/ })).not.toBeInTheDocument()
  })
})

describe('Cartographie — séquence en lecture seule', () => {
  const READER = ['cartographie:read']

  it('l’éditeur s’ouvre en lecture seule ; ni boîte à outils, ni enregistrement, ni action d’écriture', async () => {
    const calls = setup({ capabilities: READER })
    const element = await editor()
    expect(element.atConnect).toEqual({ readonly: true, toolbox: 'none' })
    expect(screen.getByText('lecture seule')).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Boîte à outils' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/outils'))).toBe(false)
    for (const name of ['Enregistrer', 'Rattacher…', 'Changer l’objet détaillé…', 'Détacher', 'Supprimer la séquence']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('une sélection montre ses propriétés sans rien de modifiable, noms à jour', async () => {
    setup({ capabilities: READER })
    const element = await editor()
    // Les liens (`reference`) arrivent au composant : ses marqueurs restent visibles (critère 9).
    expect((element.opened?.extend as typeof EXTEND).items).toEqual({ client: { reference: CLIENT }, 'm-1a2b': { reference: FLX_COMMANDE } })
    act(() => element.emitSelect(['m-1a2b']))
    expect(element.selectPrevented).toBe(true)
    const panel = await within(inspector()).findByRole('region', { name: 'Propriétés de m-1a2b' })
    expect(within(panel).getByText('Commande passée')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Supprimer l’élément' })).not.toBeInTheDocument()
    expect(within(panel).getByText('Pas de description.')).toBeInTheDocument()
    act(() => element.changed())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
  })
})

describe('Cartographie — boîte à outils d’une séquence', () => {
  it('tous les objets de l’espace, rangés par type en groupes repliés ; la recherche ouvre les groupes trouvés', async () => {
    setup()
    await editor()
    const objects = within(screen.getByRole('complementary', { name: 'Boîte à outils' })).getByRole('region', { name: 'Objets de la cartographie' })
    // Un groupe par type, dans l'ordre des libellés de type, tous repliés.
    const heads = await within(objects).findAllByRole('button', { expanded: false })
    expect(heads.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Acteur : 1 objet',
      'Application : 1 objet',
      'Document métier : 1 objet',
    ])
    expect(within(objects).queryByRole('button', { name: /comme participant/ })).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(objects).getByRole('button', { name: 'Acteur : 1 objet' }))
    expect(within(objects).getByRole('button', { name: 'Acteur : 1 objet' })).toHaveAttribute('aria-expanded', 'true')
    expect(within(within(objects).getByRole('button', { name: 'Ajouter Client final comme participant' })).getByText('déjà dans le diagramme')).toBeInTheDocument()
    await user.click(within(objects).getByRole('button', { name: 'Acteur : 1 objet' }))
    expect(within(objects).queryByRole('button', { name: /comme participant/ })).not.toBeInTheDocument()
    await user.type(within(objects).getByRole('searchbox', { name: 'Rechercher un objet…' }), 'document')
    expect(within(objects).getByRole('button', { name: 'Document métier : 1 objet' })).toHaveAttribute('aria-expanded', 'true')
    expect(within(objects).queryByRole('button', { name: 'Acteur : 1 objet' })).not.toBeInTheDocument()
    expect(within(objects).getAllByRole('button', { name: /comme participant/ }).map((b) => b.getAttribute('aria-label'))).toEqual([
      'Ajouter Panier comme participant',
    ])
  })

  it('la page sépare boîte à outils, diagramme et propriétés par deux barres redimensionnables', async () => {
    setup()
    await editor()
    expect(screen.getByTestId('split-carto-sequence-toolbox')).toBeInTheDocument()
    expect(screen.getByTestId('split-carto-sequence-inspector')).toBeInTheDocument()
  })

  it('un clic sur un objet ajoute un participant qui le représente (insertParticipant puis extend.reference)', async () => {
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ajouter Panier comme participant' }))
    // La référence { cle, type, nom } du composant, posée dès la création (critère 4).
    expect(element.calls).toEqual([
      ['insertParticipant', { id: 'OBJ_PANIER', label: 'Panier', type: 'participant' }],
      ['update', 'OBJ_PANIER', { extend: { reference: PANIER } }],
    ])
    expect(element.participants.at(-1)?.extend).toEqual({ reference: PANIER })
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    // Le participant ajouté est sélectionné : le panneau le montre, avec son objet.
    const panel = within(inspector()).getByRole('region', { name: 'Propriétés de OBJ_PANIER' })
    expect(within(panel).getByRole('link', { name: 'Ouvrir la fiche de Panier' })).toHaveAttribute('href', '/cartographie/objets/document-metier/OBJ-PANIER')
  })

  it('l’alias Mermaid se tire de la clé, sans doublon ni mot réservé', () => {
    expect(participantAlias('OBJ-PANIER', new Set())).toBe('OBJ_PANIER')
    expect(participantAlias('OBJ-PANIER', new Set(['OBJ_PANIER']))).toBe('OBJ_PANIER_2')
    expect(participantAlias('2024-APP', new Set())).toBe('P_2024_APP')
    expect(participantAlias('END', new Set())).toBe('END_')
  })

  it('un message entre les deux participants sélectionnés', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['boutique', 'client']))
    const user = userEvent.setup()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Émetteur du message' })).toHaveValue('boutique'))
    expect(screen.getByRole('combobox', { name: 'Destinataire du message' })).toHaveValue('client')
    await user.click(screen.getByRole('button', { name: '+ Message' }))
    expect(element.calls).toEqual([['insertMessage', { from: 'boutique', to: 'client', label: 'message', arrow: 'solid-arrow', after: undefined }]])
  })

  it('une note sur le participant sélectionné, un participant libre', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['client']))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Note' }))
    expect(element.calls[0]).toEqual(['insertNote', { position: 'right', participants: ['client'], text: 'note', after: undefined }])
    await user.click(screen.getByRole('button', { name: '+ Acteur' }))
    expect(element.calls[1]).toEqual(['insertParticipant', { id: 'P1', label: 'Acteur 1', type: 'actor' }])
  })

  it('encadrer la sélection dans une boucle : le panneau montre le bloc', async () => {
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    expect(screen.getByRole('button', { name: 'Boucle' })).toBeDisabled()
    act(() => element.emitSelect(['m-1a2b']))
    await user.click(screen.getByRole('button', { name: 'Boucle' }))
    expect(element.calls).toEqual([['wrap', ['m-1a2b'], 'loop', '']])
    expect(within(inspector()).getByRole('region', { name: 'Propriétés de b-new' })).toBeInTheDocument()
  })

  it('une sélection qui ne se suit pas : le refus du composant est dit', async () => {
    setup()
    const element = await readyEditor()
    element.items.push({ kind: 'message', id: 'm-loin', from: 'boutique', to: 'client', arrow: 'dotted-arrow', label: 'loin', number: null, extend: {} })
    act(() => element.emitSelect(['m-1a2b', 'm-loin']))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Parallèle' }))
    expect(await screen.findByText('Seuls des éléments qui se suivent s’encadrent dans un bloc.')).toBeInTheDocument()
  })
})

describe('Cartographie — panneau de propriétés d’une séquence', () => {
  it('la fenêtre intégrée est empêchée ; un message montre ses propriétés', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['m-1a2b']))
    expect(element.selectPrevented).toBe(true)
    const panel = within(inspector()).getByRole('region', { name: 'Propriétés de m-1a2b' })
    expect(within(panel).getByRole('button', { name: 'Modifier Libellé' })).toHaveTextContent('commande')
    expect(within(panel).getByRole('button', { name: 'Modifier Relation Flux' })).toHaveTextContent('Commande passée (Client final → Boutique)')
    expect(within(panel).getByRole('link', { name: 'Ouvrir la relation Flux Commande passée' })).toHaveAttribute(
      'href',
      '/cartographie/objets/flux/FLX-COMMANDE',
    )
  })

  it('choisir une autre relation Flux : apply(id, { extend: { reference } }), lien vers sa fiche', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['m-1a2b']))
    const user = userEvent.setup()
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-1a2b' })
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), 'flux/FLX-PAIEMENT')
    expect(element.applied).toEqual([['m-1a2b', { extend: { reference: { cle: 'FLX-PAIEMENT', type: 'flux', nom: 'Paiement' } } }]])
    expect(await within(panel()).findByRole('link', { name: 'Ouvrir la relation Flux Paiement' })).toHaveAttribute(
      'href',
      '/cartographie/objets/flux/FLX-PAIEMENT',
    )
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })

  it('retirer la relation Flux et changer la flèche', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['m-1a2b']))
    const user = userEvent.setup()
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-1a2b' })
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), '')
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Flèche' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Flèche' }), 'dotted-arrow')
    expect(element.applied).toEqual([
      ['m-1a2b', { extend: { reference: null } }],
      ['m-1a2b', { arrow: 'dotted-arrow' }],
    ])
    expect(element.find('m-1a2b')?.extend).toEqual({})
  })

  it('un participant : libellé, type, objet lié', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['boutique']))
    const user = userEvent.setup()
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de boutique' })
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Type' }))
    await user.click(within(panel()).getByRole('radio', { name: 'Acteur' }))
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' }))
    // Filtre en tête, objets rangés par type (Gael, 04/12/2026) : le groupe s'ouvre au clic,
    // une saisie ouvre ceux où elle trouve.
    const group = within(panel()).getByRole('button', { name: /^Application/ })
    expect(group).toHaveAttribute('aria-expanded', 'false')
    await user.type(within(panel()).getByLabelText('Filtrer : Objet de la cartographie'), 'bout')
    expect(within(panel()).getByRole('button', { name: /^Application/ })).toHaveAttribute('aria-expanded', 'true')
    await user.click(within(panel()).getByRole('option', { name: 'Boutique' }))
    expect(element.applied).toEqual([
      ['boutique', { type: 'actor' }],
      ['boutique', { extend: { reference: BOUTIQUE } }],
    ])
    expect(within(panel()).getByRole('link', { name: 'Ouvrir la fiche de Boutique' })).toHaveAttribute(
      'href',
      '/cartographie/objets/application/APP-BOUTIQUE',
    )
  })

  it('la description Markdown se rédige avec l’éditeur du dépôt et part par apply', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['client']))
    const user = userEvent.setup()
    const area = await within(inspector()).findByRole('textbox', { name: 'Description de client' })
    await user.type(area, 'Le client')
    expect(element.applied.at(-1)).toEqual(['client', { extend: { description: 'Le client' } }])
  })

  it('le délégué textEditor monte l’éditeur dans le conteneur du composant et rend son démontage', async () => {
    setup()
    const element = await readyEditor()
    const container = document.createElement('div')
    document.body.append(container)
    const onChange = vi.fn()
    let dispose: (() => void) | undefined
    act(() => {
      dispose = element.delegates.textEditor?.(container, { value: 'Texte', onChange, item: element.participants[0] })
    })
    const area = await within(container).findByRole('textbox', { name: 'Description de client' })
    expect(area).toHaveValue('Texte')
    const user = userEvent.setup()
    await user.type(area, '!')
    expect(onChange).toHaveBeenLastCalledWith('Texte!')
    act(() => dispose?.())
    expect(container.childElementCount).toBe(0)
    container.remove()
  })

  it('supprimer l’élément, après confirmation', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['m-1a2b']))
    const user = userEvent.setup()
    await user.click(within(inspector()).getByRole('button', { name: 'Supprimer l’élément' }))
    expect(element.calls).toEqual([])
    await user.click(within(inspector()).getByRole('button', { name: 'Confirmer la suppression' }))
    expect(element.calls).toEqual([['remove', ['m-1a2b']]])
    expect(within(inspector()).getByRole('region', { name: 'La séquence' })).toBeInTheDocument()
  })
})

// --- Objets liés au diagramme entier (ticket d5c307a2, urban-sequence 1.0.0) ---

const WITH_INTERACTION = {
  ...TOOLS,
  objets: [
    ...TOOLS.objets,
    { ref: 'interaction/INT-COMMANDE', key: 'INT-COMMANDE', name: 'Commande en ligne', type: 'interaction', type_label: 'Interaction', archimate: 'ApplicationInteraction', icon: ICON },
  ],
}

/** L'annexe ouverte avec ces objets liés, et ce que le serveur en a trouvé. */
function linkedContent(references: unknown[], found: unknown[]) {
  return { extend: { ...EXTEND, diagram: { references } }, diagram_references: found }
}

const links = () => within(inspector()).getByRole('region', { name: 'Objets liés' })
const updates = (element: FakeSequence) => element.calls.filter((c) => c[0] === 'updateDiagram')

async function chooseObject(user: ReturnType<typeof userEvent.setup>, group: string, name: RegExp) {
  await user.click(within(links()).getByRole('button', { name: 'Ajouter' }))
  const dialog = screen.getByRole('dialog', { name: 'Lier un objet au diagramme' })
  await user.click(within(within(dialog).getByRole('region', { name: group })).getByRole('option', { name }))
  await user.click(within(dialog).getByRole('button', { name: 'Lier' }))
}

async function putBody(calls: Call[]): Promise<{ mermaid: string; extend: Record<string, unknown> }> {
  await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
  return JSON.parse(calls.find((c) => c.method === 'PUT')!.body!) as { mermaid: string; extend: Record<string, unknown> }
}

describe('Cartographie — objets liés au diagramme d’une séquence', () => {
  it('ajouter deux objets de types différents puis enregistrer : diagram.references { cle, type, nom } part avec l’annexe (critère 1)', async () => {
    const calls = setup()
    const element = await readyEditor()
    expect(within(links()).getByText('Aucun objet lié.')).toBeInTheDocument()
    const user = userEvent.setup()
    await chooseObject(user, 'Application', /^Boutique/)
    await chooseObject(user, 'Document métier', /^Panier/)
    // Chaque changement passe par updateDiagram ; la page est marquée « modifiée ».
    expect(updates(element)).toEqual([
      ['updateDiagram', { extend: { references: [BOUTIQUE] } }],
      ['updateDiagram', { extend: { references: [BOUTIQUE, PANIER] } }],
    ])
    expect(await screen.findByText('modifié, non enregistré')).toBeInTheDocument()
    expect(within(links()).getByRole('heading', { name: 'Objets liés (2)' })).toBeInTheDocument()
    expect(within(links()).getByRole('link', { name: 'Boutique' })).toHaveAttribute('href', '/cartographie/objets/application/APP-BOUTIQUE')
    expect(within(links()).getByRole('link', { name: 'Panier' })).toHaveAttribute('href', '/cartographie/objets/document-metier/OBJ-PANIER')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    // `diagram` part avec l'annexe ; le nom, le rattachement et l'origine restent au serveur ; les items ne bougent pas.
    expect((await putBody(calls)).extend).toEqual({ version: 1, diagram: { references: [BOUTIQUE, PANIER] }, items: SAVED_ITEMS })
  })

  it('à l’ouverture, les noms à jour rendus par le serveur sont appliqués ; un objet introuvable est signalé, l’enregistrement reste possible (critères 2 et 6)', async () => {
    const calls = setup({
      content: linkedContent(
        [{ ...BOUTIQUE, nom: 'Ancien nom' }, { cle: 'APP-SUPPRIMEE', type: 'application', nom: 'Supprimée' }],
        [
          { ...BOUTIQUE, nom: 'Boutique en ligne', ref: 'application/APP-BOUTIQUE' },
          { cle: 'APP-SUPPRIMEE', type: 'application', nom: 'Supprimée', ref: null },
        ],
      ),
      problems: [{ path: 'cartographie/sequences/seq-commande.mmd', code: 'sequence_reference_unknown', detail: 'application/APP-SUPPRIMEE', field: 'diagram' }],
    })
    const element = await readyEditor()
    const opened = element.opened?.extend as { diagram: { references: unknown[] }; detaille: string }
    expect(opened.diagram.references).toEqual([
      { ...BOUTIQUE, nom: 'Boutique en ligne' },
      { cle: 'APP-SUPPRIMEE', type: 'application', nom: 'Supprimée' },
    ])
    expect(opened.detaille).toBe('interaction/INT-COMMANDE')
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(within(links()).getByRole('link', { name: 'Boutique en ligne' })).toHaveAttribute('href', '/cartographie/objets/application/APP-BOUTIQUE')
    expect(within(links()).queryByRole('link', { name: 'Supprimée' })).not.toBeInTheDocument()
    expect(within(links()).getByText('(introuvable)', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('objet lié au diagramme introuvable (application/APP-SUPPRIMEE)')).toBeInTheDocument()
    act(() => element.changed())
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Enregistrer' }))
    expect((await putBody(calls)).extend.diagram).toEqual({
      references: [{ ...BOUTIQUE, nom: 'Boutique en ligne' }, { cle: 'APP-SUPPRIMEE', type: 'application', nom: 'Supprimée' }],
    })
  })

  it('retirer un objet, puis le dernier : l’entrée diagram disparaît de l’annexe enregistrée (critère 3)', async () => {
    const calls = setup({
      content: linkedContent([BOUTIQUE, PANIER], [
        { ...BOUTIQUE, ref: 'application/APP-BOUTIQUE' },
        { ...PANIER, ref: 'document-metier/OBJ-PANIER' },
      ]),
    })
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(within(links()).getByRole('button', { name: 'Retirer Boutique' }))
    expect(within(links()).queryByRole('link', { name: 'Boutique' })).not.toBeInTheDocument()
    await user.click(within(links()).getByRole('button', { name: 'Retirer Panier' }))
    expect(updates(element)).toEqual([
      ['updateDiagram', { extend: { references: [PANIER] } }],
      // La liste vide : `null` retire la clé, le composant retire l'entrée vide.
      ['updateDiagram', { extend: { references: null } }],
    ])
    expect(within(links()).getByText('Aucun objet lié.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect((await putBody(calls)).extend).toEqual({ version: 1, items: SAVED_ITEMS })
  })

  it('un objet déjà lié ne s’ajoute pas (même retrouvé par sa clé seule) ; l’objet détaillé peut être lié (critères 4 et 5)', async () => {
    const calls = setup({
      tools: WITH_INTERACTION,
      // Écrit avec un type que l'objet n'a pas : le serveur l'a retrouvé par sa clé seule.
      content: linkedContent([{ ...BOUTIQUE, type: 'logiciel' }], [{ ...BOUTIQUE, type: 'logiciel', ref: 'application/APP-BOUTIQUE' }]),
    })
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(within(links()).getByRole('button', { name: 'Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Lier un objet au diagramme' })
    const boutique = within(within(dialog).getByRole('region', { name: 'Application' })).getByRole('option', { name: /^Boutique/ })
    expect(within(boutique).getByText('· déjà lié', { exact: false })).toBeInTheDocument()
    await user.click(boutique)
    await user.click(within(dialog).getByRole('button', { name: 'Lier' }))
    // Rien ne change : pas d'appel au composant, la page n'est pas « modifiée ».
    expect(updates(element)).toEqual([])
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(within(links()).getAllByRole('listitem')).toHaveLength(1)
    // L'objet détaillé (`detaille`) parmi les objets liés : sans erreur, `detaille` ne part pas.
    await chooseObject(user, 'Interaction', /^Commande en ligne/)
    expect(updates(element)).toEqual([['updateDiagram', { extend: { references: [{ ...BOUTIQUE, type: 'logiciel' }, COMMANDE] } }]])
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const put = await putBody(calls)
    expect(put.extend.diagram).toEqual({ references: [{ ...BOUTIQUE, type: 'logiciel' }, COMMANDE] })
    expect(put.extend).not.toHaveProperty('detaille')
  })

  it('en lecture seule : la liste est visible, ni « Ajouter » ni « Retirer » (critère 8)', async () => {
    setup({
      capabilities: ['cartographie:read'],
      content: linkedContent([BOUTIQUE], [{ ...BOUTIQUE, nom: 'Boutique en ligne', ref: 'application/APP-BOUTIQUE' }]),
    })
    await editor()
    const zone = await waitFor(() => links())
    expect(within(zone).getByRole('link', { name: 'Boutique en ligne' })).toBeInTheDocument()
    expect(within(zone).queryByRole('button')).not.toBeInTheDocument()
  })

  it('une référence écrite à la main sans type ou sans clé : signalée, l’ouverture se fait, « Retirer » la corrige (critère 9)', async () => {
    setup({
      content: linkedContent([{ cle: 'APP-ERP' }], []),
      problems: [{ path: 'cartographie/sequences/seq-commande.mmd', code: 'sequence_reference_invalid', detail: '1', field: 'diagram' }],
    })
    const element = await readyEditor()
    expect(screen.getByText('objet lié au diagramme n° 1 incomplet : une clé (cle) et un type sont attendus')).toBeInTheDocument()
    expect(within(links()).getByText('Référence n° 1 incomplète (clé ou type manquant)')).toBeInTheDocument()
    expect(within(links()).getByRole('heading', { name: 'Objets liés (0)' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(links()).getByRole('button', { name: 'Retirer Référence n° 1 incomplète (clé ou type manquant)' }))
    expect(updates(element)).toEqual([['updateDiagram', { extend: { references: null } }]])
  })
})

// --- Message tracé au dessin, liens des participants et des messages par `reference`
// (ticket 481c0dc1, urban-sequence 1.0.0) ---

const PAIEMENT = { cle: 'FLX-PAIEMENT', type: 'flux', nom: 'Paiement' }
const SEQUENCE_FILE = 'cartographie/sequences/seq-commande.mmd'

describe('Cartographie — liens des participants et des messages d’une séquence', () => {
  it('un message tracé au dessin est montré aussitôt ; lié à une relation Flux, sa reference part avec le Mermaid (critères 1 et 2)', async () => {
    const calls = setup()
    const element = await readyEditor()
    act(() => element.drawMessage('boutique', 'client'))
    // La sélection émise par le composant après le tracé : la grille montre le message.
    expect(element.selectPrevented).toBe(true)
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-7f3a' })
    expect(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' })).toHaveTextContent('—')
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), 'flux/FLX-PAIEMENT')
    expect(element.applied).toEqual([['m-7f3a', { extend: { reference: PAIEMENT } }]])
    // Le composant tient la référence : son marqueur apparaît sans recharger.
    expect(element.find('m-7f3a')?.extend).toEqual({ reference: PAIEMENT })
    expect(await within(panel()).findByRole('link', { name: 'Ouvrir la relation Flux Paiement' })).toHaveAttribute(
      'href',
      '/cartographie/objets/flux/FLX-PAIEMENT',
    )
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const put = await putBody(calls)
    expect(put.mermaid).toBe(`${SAVED_MERMAID}  %% @m-7f3a\n  boutique->>client: \n`)
    expect(put.extend.items).toEqual({ ...SAVED_ITEMS, 'm-7f3a': { reference: PAIEMENT } })
    // Une seule représentation du lien : ni `objet` ni `flux`.
    for (const entry of Object.values(put.extend.items as Record<string, object>)) {
      expect(Object.keys(entry)).toEqual(['reference'])
    }
  })

  it('délier un participant : reference retirée (null), le lien vers la fiche disparaît (critère 3)', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['client']))
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de client' })
    expect(within(panel()).getByRole('link', { name: 'Ouvrir la fiche de Client final' })).toHaveAttribute('href', '/cartographie/objets/acteur/ACT-CLIENT')
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' }))
    await user.click(within(panel()).getByRole('option', { name: 'Aucun objet' }))
    expect(element.applied).toEqual([['client', { extend: { reference: null } }]])
    expect(element.find('client')?.extend).toEqual({})
    expect(within(panel()).queryByRole('link', { name: /^Ouvrir la fiche/ })).not.toBeInTheDocument()
  })

  it('à l’ouverture, le nom à jour d’un objet renommé va au composant (info-bulle du marqueur) et à la grille (critère 8)', async () => {
    const RENAMED = { ...CLIENT, nom: 'Client particulier' }
    const FLOW_RENAMED = { ...FLX_COMMANDE, nom: 'Commande validée' }
    setup({
      content: {
        references: [{ ...RENAMED, ref: 'acteur/ACT-CLIENT' }, { ...FLOW_RENAMED, ref: 'flux/FLX-COMMANDE' }],
        item_references: [
          { item: 'client', ...RENAMED, ref: 'acteur/ACT-CLIENT' },
          { item: 'm-1a2b', ...FLOW_RENAMED, ref: 'flux/FLX-COMMANDE' },
        ],
      },
      tools: {
        objets: TOOLS.objets.map((o) => (o.key === CLIENT.cle ? { ...o, name: RENAMED.nom } : o)),
        flux: TOOLS.flux.map((f) => (f.key === FLX_COMMANDE.cle ? { ...f, name: FLOW_RENAMED.nom } : f)),
      },
    })
    const element = await readyEditor()
    expect((element.opened?.extend as typeof EXTEND).items).toEqual({ client: { reference: RENAMED }, 'm-1a2b': { reference: FLOW_RENAMED } })
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    act(() => element.emitSelect(['client']))
    expect(within(inspector()).getByRole('link', { name: 'Ouvrir la fiche de Client particulier' })).toBeInTheDocument()
    act(() => element.emitSelect(['m-1a2b']))
    expect(within(inspector()).getByRole('button', { name: 'Modifier Relation Flux' })).toHaveTextContent('Commande validée')
  })

  it('une référence vers un objet supprimé : la séquence s’ouvre, le problème est signalé, l’enregistrement reste possible (critère 6)', async () => {
    const GONE = { cle: 'ACT-SUPPRIME', type: 'acteur', nom: 'Ancien client' }
    const calls = setup({
      content: {
        extend: { ...EXTEND, items: { ...EXTEND.items, client: { reference: GONE } } },
        item_references: [{ item: 'client', ...GONE, ref: null }, ITEM_REFERENCES[1]],
      },
      problems: [{ path: SEQUENCE_FILE, code: 'sequence_object_unknown', detail: 'acteur/ACT-SUPPRIME', field: 'client' }],
    })
    const element = await readyEditor()
    expect(screen.getByText('objet cité par un participant introuvable (acteur/ACT-SUPPRIME)')).toBeInTheDocument()
    expect((element.opened?.extend as typeof EXTEND).items.client).toEqual({ reference: GONE })
    act(() => element.emitSelect(['client']))
    expect(within(inspector()).getByRole('button', { name: 'Modifier Objet de la cartographie' })).toHaveTextContent('acteur/ACT-SUPPRIME')
    act(() => element.changed())
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Enregistrer' }))
    expect((await putBody(calls)).extend.items).toEqual({ ...SAVED_ITEMS, client: { reference: GONE } })
  })

  it('une référence incomplète écrite à la main : signalée, montrée dans la grille, retirable', async () => {
    setup({
      content: { extend: { ...EXTEND, items: { ...EXTEND.items, client: { reference: { cle: 'ACT-CLIENT' } } } }, item_references: [ITEM_REFERENCES[1]] },
      problems: [{ path: SEQUENCE_FILE, code: 'sequence_item_reference_invalid', detail: 'client', field: 'client' }],
    })
    const element = await readyEditor()
    expect(screen.getByText('référence incomplète sur l’élément client : une clé (cle) et un type sont attendus')).toBeInTheDocument()
    act(() => element.emitSelect(['client']))
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de client' })
    expect(within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' })).toHaveTextContent('Référence incomplète (clé ou type manquant)')
    expect(within(panel()).queryByRole('link', { name: /^Ouvrir la fiche/ })).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' }))
    await user.click(within(panel()).getByRole('option', { name: 'Aucun objet' }))
    expect(element.applied).toEqual([['client', { extend: { reference: null } }]])
  })
})

describe('Liens des items : fonctions pures', () => {
  it('les noms à jour s’appliquent aussi aux liens des items (items.<id>.reference)', () => {
    const extend = { version: 1, items: { client: { reference: CLIENT, description: 'gardée' }, boutique: {} } }
    expect(withCurrentNames(extend, ITEM_REFERENCES)).toBe(extend)
    const renamed = withCurrentNames(extend, [{ ...CLIENT, nom: 'Client particulier', ref: 'acteur/ACT-CLIENT' }])
    expect(renamed).toEqual({ version: 1, items: { client: { reference: { ...CLIENT, nom: 'Client particulier' }, description: 'gardée' }, boutique: {} } })
    // Un objet introuvable garde le nom de l'annexe.
    expect(withCurrentNames(extend, [{ ...CLIENT, nom: 'Autre', ref: null }])).toBe(extend)
  })

  it('la référence d’un choix de la grille : d’après la boîte à outils, sinon l’objet trouvé, sinon la désignation', () => {
    const found = foundReferences([{ ...BOUTIQUE, type: 'logiciel', ref: 'application/APP-BOUTIQUE' }])
    expect(referenceFrom('document-metier/OBJ-PANIER', TOOLS, found)).toEqual(PANIER)
    expect(referenceFrom('flux/FLX-PAIEMENT', TOOLS, found)).toEqual(PAIEMENT)
    expect(referenceFrom('application/APP-BOUTIQUE', undefined, found)).toEqual({ ...BOUTIQUE, type: 'logiciel' })
    expect(referenceFrom('acteur/ACT-X', undefined, found)).toEqual({ cle: 'ACT-X', type: 'acteur' })
  })
})

describe('Objets liés : fonctions pures', () => {
  it('les noms à jour remplacent ceux de l’annexe ; la même annexe si rien ne change', () => {
    const extend = { version: 1, diagram: { references: [{ ...BOUTIQUE, autre: 'gardé' }, { cle: 'X' }] }, items: {} }
    expect(withCurrentNames(extend, [{ ...BOUTIQUE, ref: 'application/APP-BOUTIQUE' }])).toBe(extend)
    expect(withCurrentNames(extend, [])).toBe(extend)
    expect(withCurrentNames(null, [{ ...BOUTIQUE, ref: null }])).toBeNull()
    const renamed = withCurrentNames(extend, [{ ...BOUTIQUE, nom: 'Boutique en ligne', ref: 'application/APP-BOUTIQUE' }])
    expect(renamed).toEqual({ ...extend, diagram: { references: [{ ...BOUTIQUE, nom: 'Boutique en ligne', autre: 'gardé' }, { cle: 'X' }] } })
    // Un objet introuvable garde le nom de l'annexe.
    expect(withCurrentNames(extend, [{ ...BOUTIQUE, nom: 'Autre', ref: null }])).toBe(extend)
  })

  it('un objet déjà présent ne s’ajoute pas', () => {
    const found = foundReferences([])
    expect(withReference([BOUTIQUE], { ...BOUTIQUE, nom: 'Autre nom' }, found)).toBeNull()
    expect(withReference([{ cle: 'X' }], BOUTIQUE, found)).toEqual([{ cle: 'X' }, BOUTIQUE])
  })
})

// Ticket e64d1d6b : un message lié à une relation prend le style du type de cette relation.
// Ossie donne au composant la même table que pour les modèles ArchiMate (`setReferenceStyles`) ;
// le composant applique le style au message dont la `reference` a ce type, et le redessine
// quand on lie ou délie. Ici, la doublure garde les tables reçues.
describe('Séquence : style du trait des messages liés à une relation (ticket e64d1d6b)', () => {
  const PLEIN_ROUGE = { motif: 'plein', couleur: '#c0392b' }

  afterEach(() => {
    FakeSequence.withStyles = true
  })

  it('la table des types réglés est donnée au composant avant la source (critère 1)', async () => {
    setup({ fluxStyle: PLEIN_ROUGE })
    const element = await editor()
    await waitFor(() => expect(element.referenceStyles.at(-1)).toEqual({ flux: PLEIN_ROUGE }))
    // Le premier dessin : la table (vide tant que la liste des types n'est pas lue) avant la
    // source ; puis la table lue, sans recharger la source.
    expect(element.steps[0]).toBe('styles')
    expect(element.steps.filter((s) => s === 'source')).toHaveLength(1)
  })

  it('lier puis délier une relation dans le panneau : par le composant, la table reste en place (critère 2)', async () => {
    setup({ fluxStyle: PLEIN_ROUGE })
    const element = await readyEditor()
    await waitFor(() => expect(element.referenceStyles.at(-1)).toEqual({ flux: PLEIN_ROUGE }))
    const given = element.referenceStyles.length
    act(() => element.emitSelect(['m-1a2b']))
    const user = userEvent.setup()
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-1a2b' })
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), '')
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), 'flux/FLX-PAIEMENT')
    expect(element.applied).toEqual([
      ['m-1a2b', { extend: { reference: null } }],
      ['m-1a2b', { extend: { reference: { cle: 'FLX-PAIEMENT', type: 'flux', nom: 'Paiement' } } }],
    ])
    // Ni rechargement ni nouvelle table : le composant redessine le trait lui-même.
    expect(element.steps.filter((s) => s === 'source')).toHaveLength(1)
    expect(element.referenceStyles).toHaveLength(given)
  })

  it('« Enregistrer » n’écrit rien du style : même envoi avec ou sans réglage (critère 4)', async () => {
    const bodies: unknown[] = []
    for (const fluxStyle of [PLEIN_ROUGE, null]) {
      const calls = setup({ fluxStyle })
      const element = await readyEditor()
      await waitFor(() => expect(element.referenceStyles.length).toBeGreaterThan(0))
      act(() => element.changed())
      await userEvent.setup().click(screen.getByRole('button', { name: 'Enregistrer' }))
      await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
      bodies.push(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!))
      cleanup()
    }
    expect(bodies[0]).toEqual(bodies[1])
    expect(JSON.stringify(bodies[0])).not.toMatch(/#c0392b|"motif"/)
  })

  it('composant sans `setReferenceStyles` : la séquence s’ouvre quand même (critère 5)', async () => {
    FakeSequence.withStyles = false
    setup({ fluxStyle: PLEIN_ROUGE })
    const element = await readyEditor()
    expect(element.setReferenceStyles).toBeUndefined()
    expect(element.steps).toEqual(['source'])
  })

  it('lecteur (documentation, thèmes) : la même table est donnée au composant (critère 3)', async () => {
    setup({ fluxStyle: PLEIN_ROUGE })
    cleanup()
    FakeSequence.last = null
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <DiagramReader type="sequence" spaceId="s1" branchId="b1" id="SEQ-COMMANDE" />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const element = await editor()
    await waitFor(() => expect(element.referenceStyles.at(-1)).toEqual({ flux: PLEIN_ROUGE }))
    expect(element.readonly).toBe(true)
  })
})

describeWorkStretch('la page d’une séquence', 'Actions de la séquence', '← Séquences', () => setup(), editor)
