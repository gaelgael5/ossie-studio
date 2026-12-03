import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoSequencePage } from './CartoSequencePage'
import { participantAlias } from './urbanSequence'
import type { SequenceItem, SequenceParticipant, SequencePatch, SequenceTextEditor } from './urbanSequence'

// L'éditeur d'une séquence (composant urban-sequence) dans sa page : ouverture,
// enregistrement, lecture seule, boîte à outils d'Ossie, panneau de propriétés d'Ossie à la
// place de la fenêtre intégrée, description Markdown.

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
const EXTEND = {
  version: 1,
  nom: 'Passage de commande',
  detaille: 'interaction/INT-COMMANDE',
  items: { client: { objet: 'acteur/ACT-CLIENT' }, 'm-1a2b': { flux: 'flux/FLX-COMMANDE' } },
}
const SAVED_MERMAID = `${MERMAID}  boutique-->>client: confirmation\n`
const SAVED_ITEMS = { client: { objet: 'acteur/ACT-CLIENT' }, 'm-1a2b': { flux: 'flux/FLX-COMMANDE' } }
// Les marqueurs de lien (ticket 481c0dc1) : `link` calculé par Ossie, jamais enregistré.
const CLIENT_LINK = { ref: 'acteur/ACT-CLIENT', label: 'Client final · Acteur' }
const FLOW_LINK = { ref: 'flux/FLX-COMMANDE', label: 'Commande passée (Client final → Boutique)' }
// Ce que rend le composant : l'annexe avec les `link` calculés, et un `link` posé par un
// autre outil (référence différente de `objet`), qui est gardé.
const SOURCE_ITEMS = {
  client: { objet: 'acteur/ACT-CLIENT', link: CLIENT_LINK },
  'm-1a2b': { flux: 'flux/FLX-COMMANDE', link: FLOW_LINK },
  boutique: { link: { ref: 'ailleurs/X-1', label: 'Autre outil' } },
}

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
  connectedCallback() {
    FakeSequence.last = this
    this.atConnect = { readonly: this.readonly, toolbox: this.toolbox }
  }
  setSource(source: { mermaid: string; extend?: unknown }) {
    this.opened = source
    this.participants = [
      { kind: 'participant', id: 'client', type: 'actor', label: 'Client', extend: { objet: 'acteur/ACT-CLIENT' } },
      { kind: 'participant', id: 'boutique', type: 'participant', label: 'Boutique', extend: {} },
    ]
    this.items = [
      { kind: 'message', id: 'm-1a2b', from: 'client', to: 'boutique', arrow: 'solid-arrow', label: 'commande', number: null, extend: { flux: 'flux/FLX-COMMANDE' } },
    ]
  }
  getSource() {
    return { mermaid: SAVED_MERMAID, extend: { version: 1 as const, nom: 'Passage de commande', detaille: 'interaction/INT-COMMANDE', items: SOURCE_ITEMS } }
  }
  getModel() {
    return { autonumber: false, participants: [...this.participants], items: [...this.items] }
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
  /** Le geste de la 0.2.0 : tirer d'un participant à un autre insère le message, émet
   * une seule modification, puis le sélectionne (`urban-sequence-select`), comme un clic. */
  drawMessage(from: string, to: string) {
    const id = 'm-trace'
    this.items.push({ kind: 'message', id, from, to, arrow: 'solid-arrow', label: '', number: null, extend: {} })
    this.changed()
    this.emitSelect([id])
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
  { ref: 'acteur/ACT-CLIENT', cle: 'ACT-CLIENT', nom: 'Client final', type: 'acteur', type_label: 'Acteur' },
  {
    ref: 'flux/FLX-COMMANDE', cle: 'FLX-COMMANDE', nom: 'Commande passée', type: 'flux', type_label: 'Flux',
    source_name: 'Client final', target_name: 'Boutique',
  },
]
const flow = (key: string, name: string) => ({
  ref: `flux/${key}`, key, name, source: 'acteur/ACT-CLIENT', target: 'application/APP-BOUTIQUE', source_name: 'Client final', target_name: 'Boutique',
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

function setup(options: { capabilities?: string[]; saveRefused?: boolean } = {}) {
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
            error_args: { key: 'SEQ-COMMANDE', problems: [{ code: 'sequence_flow_unknown', detail: 'flux/FLX-ABSENT', field: 'm-1a2b' }] },
          }
        } else body = { ...SUMMARY, revision: 'draft:2' }
      } else if (path === `${BASE}/sequences/SEQ-COMMANDE`) body = DETAIL
      else if (path === `${BASE}/sequences/SEQ-COMMANDE/contenu`) body = { key: 'SEQ-COMMANDE', mermaid: MERMAID, extend: EXTEND, references: REFERENCES }
      else if (path === `${BASE}/sequences/SEQ-COMMANDE/outils`) body = TOOLS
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
    // L'annexe telle qu'elle est rangée, plus le `link` de chaque élément relié (marqueur).
    expect(element.opened).toEqual({
      mermaid: MERMAID,
      extend: { ...EXTEND, items: { client: { objet: 'acteur/ACT-CLIENT', link: CLIENT_LINK }, 'm-1a2b': { flux: 'flux/FLX-COMMANDE', link: FLOW_LINK } } },
    })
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

  it('enregistrer : ce que rend getSource() part au serveur, sans le nom ni le rattachement', async () => {
    const calls = setup()
    const element = await readyEditor()
    act(() => element.changed())
    expect(await screen.findByText('modifié, non enregistré')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/sequences/SEQ-COMMANDE`)
    // Le serveur garde le nom et le rattachement de l'annexe actuelle.
    // Les `link` calculés ne partent pas ; celui d'un autre outil reste.
    expect(JSON.parse(put.body!)).toEqual({
      mermaid: SAVED_MERMAID,
      extend: { version: 1, items: { ...SAVED_ITEMS, boutique: { link: { ref: 'ailleurs/X-1', label: 'Autre outil' } } } },
    })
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
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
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

  it('les marqueurs de lien restent visibles : le composant reçoit les `link` calculés', async () => {
    setup({ capabilities: READER })
    const element = await editor()
    const items = (element.opened?.extend as { items: Record<string, { link?: unknown }> }).items
    expect(items.client.link).toEqual(CLIENT_LINK)
    expect(items['m-1a2b'].link).toEqual(FLOW_LINK)
  })

  it('une sélection montre ses propriétés sans rien de modifiable, noms à jour', async () => {
    setup({ capabilities: READER })
    const element = await editor()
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

  it('un clic sur un objet ajoute un participant qui le représente (insertParticipant puis extend.objet)', async () => {
    setup()
    const element = await readyEditor()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ajouter Panier comme participant' }))
    expect(element.calls).toEqual([
      ['insertParticipant', { id: 'OBJ_PANIER', label: 'Panier', type: 'participant' }],
      [
        'update',
        'OBJ_PANIER',
        { extend: { objet: 'document-metier/OBJ-PANIER', link: { ref: 'document-metier/OBJ-PANIER', label: 'Panier · Document métier' } } },
      ],
    ])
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
  it('un message tracé au dessin est sélectionné : la grille le montre aussitôt, et se relie à une relation Flux', async () => {
    const calls = setup()
    const element = await readyEditor()
    act(() => element.drawMessage('boutique', 'client'))
    expect(element.selectPrevented).toBe(true)
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-trace' })
    expect(within(panel()).getByRole('button', { name: 'Modifier Libellé' })).toBeInTheDocument()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), 'flux/FLX-RETOUR')
    expect(element.applied).toEqual([
      ['m-trace', { extend: { flux: 'flux/FLX-RETOUR', link: { ref: 'flux/FLX-RETOUR', label: 'Retour (Client final → Boutique)' } } }],
    ])
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
  })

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

  it('choisir une autre relation Flux : apply(id, { extend: { flux } }), lien vers sa fiche', async () => {
    setup()
    const element = await readyEditor()
    act(() => element.emitSelect(['m-1a2b']))
    const user = userEvent.setup()
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de m-1a2b' })
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Relation Flux' }))
    await user.selectOptions(within(panel()).getByRole('combobox', { name: 'Relation Flux' }), 'flux/FLX-PAIEMENT')
    // Le marqueur suit : `link` posé avec la relation, libellé comme dans la grille.
    expect(element.applied).toEqual([
      ['m-1a2b', { extend: { flux: 'flux/FLX-PAIEMENT', link: { ref: 'flux/FLX-PAIEMENT', label: 'Paiement (Client final → Boutique)' } } }],
    ])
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
      ['m-1a2b', { extend: { flux: null, link: null } }],
      ['m-1a2b', { arrow: 'dotted-arrow' }],
    ])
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
    await user.click(within(panel()).getByRole('radio', { name: 'Boutique · Application' }))
    expect(element.applied).toEqual([
      ['boutique', { type: 'actor' }],
      ['boutique', { extend: { objet: 'application/APP-BOUTIQUE', link: { ref: 'application/APP-BOUTIQUE', label: 'Boutique · Application' } } }],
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
