import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoSequencePage } from './CartoSequencePage'
import { openDetail } from './detailPickerTesting'
import { isPlantUml } from './SequenceDialogs'

// Écran Séquences de la cartographie (epic « Cartographie — diagrammes de séquence »),
// sur le modèle de l'écran Décisions : liste et vignettes, créer, vérifier puis importer un
// fichier Mermaid ou PlantUML (converti dans le navigateur), rattacher / détacher,
// supprimer, lecture seule sans le droit de modifier. L'éditeur lui-même est couvert par
// CartoSequenceOpen.test.tsx.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le composant urban-sequence est servi par le backend : sa conversion PlantUML est simulée.
const { fromPlantUml } = vi.hoisted(() => ({ fromPlantUml: vi.fn() }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml }),
}))

// L'éditeur de la page, réduit à ce qu'Ossie lui demande à l'ouverture.
class FakeSequence extends HTMLElement {
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  opened: unknown = null
  setSource(source: unknown) {
    this.opened = source
  }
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

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const DATES = { created_at: '2026-11-30T10:00:00+00:00', created_by: 'camille.d', updated_at: '2026-11-30T10:00:00+00:00', updated_by: 'camille.d' }
const MERMAID = 'sequenceDiagram\n  participant client as Client\n  client->>boutique: commande\n'
const ANNEX = 'version: 1\nnom: Passage de commande\ndetaille: interaction/INT-COMMANDE\n'

function sequence(key: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    path: `cartographie/sequences/${key.toLowerCase()}.mmd`,
    annex_path: `cartographie/sequences/${key.toLowerCase()}.extend.yaml`,
    errors: 0,
    readable: true,
    detail_of: null,
    participants_linked: 2,
    messages_linked: 1,
    participants_count: 3,
    messages_count: 4,
    preview: null,
    dates: DATES,
    state: null,
    ...extra,
  }
}

// L'aperçu de « Passage de commande » : un acteur, deux participants ; une réponse en
// pointillé ; un message vers un participant hors de l'aperçu (non dessiné) ; tronqué.
const PREVIEW = {
  participants: [
    { id: 'client', label: 'Client', type: 'actor' },
    { id: 'boutique', label: 'Boutique', type: 'participant' },
    { id: 'banque', label: 'Banque', type: 'participant' },
  ],
  messages: [
    { from: 'client', to: 'boutique', arrow: 'solid-arrow' },
    { from: 'boutique', to: 'banque', arrow: 'solid-async' },
    { from: 'boutique', to: 'client', arrow: 'dotted-arrow' },
    { from: 'client', to: 'conseiller', arrow: 'solid' },
  ],
  more: true,
}

const SEQUENCES = [
  sequence('SEQ-COMMANDE', 'Passage de commande', {
    detail_of: { key: 'INT-COMMANDE', ref: 'interaction/INT-COMMANDE', name: 'Commande en ligne', exists: true },
    messages_linked: 3,
    // Les objets liés au diagramme entier (ticket d5c307a2).
    references_count: 2,
    preview: PREVIEW,
  }),
  sequence('SEQ-PAIEMENT', 'Paiement', {
    errors: 1,
    participants_linked: 1,
    messages_linked: 0,
    participants_count: 1,
    messages_count: 0,
    state: 'created',
    dates: null,
  }),
]
const DETAILS: Record<string, Record<string, unknown>> = {
  'SEQ-COMMANDE': { ...SEQUENCES[0], problems: [], content: MERMAID, annex: ANNEX },
  'SEQ-PAIEMENT': {
    ...SEQUENCES[1],
    problems: [{ path: 'cartographie/sequences/seq-paiement.extend.yaml', code: 'sequence_object_unknown', detail: 'application/APP-X', field: 'items.client.objet' }],
    content: 'sequenceDiagram\n',
    annex: null,
  },
}
const OBJECTS = [
  { key: 'INT-COMMANDE', name: 'Commande en ligne', archimate: 'BusinessInteraction', details: ['sequence'], type: 'interaction' },
  { key: 'INT-PAIEMENT', name: 'Paiement carte', archimate: 'ApplicationInteraction', details: ['sequence'], type: 'interaction' },
  { key: 'DEC-REMISE', name: 'Remise', archimate: 'BusinessProcess', details: ['dmn'], type: 'decision' },
].map((o) => ({ ...o, ref: `${o.type}/${o.key}`, type_title: 'T', excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }))

const CHECK = { valid: true, error: null, name: 'retour', suggested_key: 'SEQ-RETOUR' }

function setup(
  options: {
    capabilities?: string[]
    at?: string
    check?: Record<string, unknown>
    types?: Record<string, unknown>[]
    objects?: unknown[]
  } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  // Les séquences créées ou importées pendant le test, relues par leur page.
  const written: Record<string, Record<string, unknown>> = {}
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: options.types ?? [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: options.objects ?? OBJECTS }
      else if (path === `${BASE}/sequences` && method === 'GET') body = { sequences: SEQUENCES }
      else if (path === `${BASE}/sequences/verifier`) body = options.check ?? CHECK
      else if (path === `${BASE}/sequences/importer` || (path === `${BASE}/sequences` && method === 'POST')) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string; content?: string }
        written[req.key] = { ...sequence(req.key, req.name), state: 'created', dates: null, problems: [], content: req.content ?? 'sequenceDiagram\n', annex: null }
        body = { ...written[req.key], revision: 'draft:1' }
      } else if (path.endsWith('/renommer')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        body = { ...DETAILS[key], ...(JSON.parse(String(init?.body)) as { name: string }), revision: 'draft:2' }
      } else if (path.endsWith('/rattacher')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        body = { ...DETAILS[key], revision: 'draft:2' }
      } else if (path.endsWith('/contenu')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        const found = DETAILS[key] ?? written[key]
        body = { key, mermaid: found.content, extend: null, references: [] }
      } else if (path === `${BASE}/sequences/export/formats`) {
        body = { formats: { mermaid: { genres: ['sequenceDiagram'], versions: ['11', '10'] }, plantuml: { genres: ['sequence'], versions: ['1.2023+'] } } }
      } else if (path.includes('/export?')) {
        const format = new URLSearchParams(path.split('?')[1]).get('format')
        body =
          format === 'plantuml'
            ? { text: '@startuml\nC -> B : Payer\n@enduml\n', filename: 'seq-paiement.puml', nodes: 2, connections: 1, skipped: { activations: 1 } }
            : { text: 'sequenceDiagram\n', filename: 'seq-paiement.mmd', nodes: 2, connections: 1, skipped: {} }
      } else if (path.endsWith('/outils')) {
        body = { objets: [], flux: [] }
      } else if (path.startsWith(`${BASE}/sequences/`) && method === 'DELETE') {
        body = { deleted: decodeURIComponent(path.split('/').pop() ?? ''), revision: 'draft:3' }
      } else if (path.startsWith(`${BASE}/sequences/`)) {
        const key = decodeURIComponent(path.split('/').pop() ?? '')
        body = DETAILS[key] ?? written[key]
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/cartographie/sequences']}>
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
  window.localStorage.removeItem('ossie.carto.sequences.grouping')
})

function card(name: string): HTMLElement {
  return screen.getByRole('link', { name }).closest('article') as HTMLElement
}

describe('Cartographie — écran Séquences', () => {
  it('les séquences en vignettes : objet détaillé, non rattachée, éléments comptés et reliés, erreurs, état, dates', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    expect(screen.getByRole('heading', { level: 1, name: 'Séquences' })).toBeInTheDocument()
    expect(screen.getByText('2 séquences')).toBeInTheDocument()
    const commande = card('Passage de commande')
    expect(within(commande).getByText('SEQ-COMMANDE')).toBeInTheDocument()
    expect(within(commande).getByRole('link', { name: 'Commande en ligne' })).toHaveAttribute(
      'href',
      '/cartographie/objets/interaction/INT-COMMANDE',
    )
    expect(within(commande).getByText('3 participants')).toBeInTheDocument()
    expect(within(commande).getByText('4 messages')).toBeInTheDocument()
    expect(within(commande).getByText('2 participants reliés')).toBeInTheDocument()
    expect(within(commande).getByText('3 messages reliés')).toBeInTheDocument()
    expect(within(commande).getByText('2 objets liés')).toBeInTheDocument()
    expect(within(commande).getByText(/^créé le /)).toBeInTheDocument()
    const paiement = card('Paiement')
    expect(within(paiement).getByText('Non rattachée à un objet de la cartographie')).toBeInTheDocument()
    expect(within(paiement).getByText('1 problème à corriger')).toBeInTheDocument()
    expect(within(paiement).getByText('1 participant')).toBeInTheDocument()
    expect(within(paiement).getByText('0 message')).toBeInTheDocument()
    expect(within(paiement).getByText('1 participant relié')).toBeInTheDocument()
    expect(within(paiement).getByText('0 message relié')).toBeInTheDocument()
    expect(within(paiement).getByText('0 objet lié')).toBeInTheDocument()
    expect(within(paiement).getByText('nouveau')).toBeInTheDocument()
    expect(within(paiement).getByText('non publié')).toBeInTheDocument()
    expect(within(paiement).getByRole('button', { name: 'Rattacher…' })).toBeInTheDocument()
  })

  it('la vignette dessine participants, lignes de vie et messages (pointillé pour une réponse), « … » si tronquée', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const thumb = card('Passage de commande').querySelector('.carto-model-thumb svg') as SVGSVGElement
    expect(thumb.querySelectorAll('.carto-seq-preview-box')).toHaveLength(2)
    expect(thumb.querySelectorAll('.carto-seq-preview-actor')).toHaveLength(1)
    expect(thumb.querySelectorAll('.carto-seq-preview-life')).toHaveLength(3)
    // Le message vers « conseiller », hors de l'aperçu, n'est pas dessiné.
    expect(thumb.querySelectorAll('line.carto-seq-preview-message')).toHaveLength(3)
    expect(thumb.querySelectorAll('line.carto-seq-preview-dotted')).toHaveLength(1)
    expect(thumb.querySelectorAll('.carto-seq-preview-head')).toHaveLength(2)
    const texts = [...thumb.querySelectorAll('text')].map((t) => t.textContent)
    expect(texts).toEqual(['Client', 'Boutique', 'Banque', '…'])
    // Une séquence sans aperçu (illisible) : la vignette reste, vide.
    const empty = card('Paiement').querySelector('.carto-model-thumb svg') as SVGSVGElement
    expect(empty.childElementCount).toBe(0)
  })

  it('filtre « Non rattachées » et recherche', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Non rattachées' }))
    expect(screen.queryByRole('link', { name: 'Passage de commande' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Paiement' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Toutes' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher une séquence…' }), 'commande')
    expect(screen.getByRole('link', { name: 'Passage de commande' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Paiement' })).not.toBeInTheDocument()
  })

  it('« Regrouper : Par objet rattaché » : l’objet cible d’une relation sous sa source, par libellé ; le filtre cherche aussi dans la source', async () => {
    const shop = { ...OBJECTS[0], key: 'APP-BOUTIQUE', ref: 'application/APP-BOUTIQUE', type: 'application', name: 'Boutique en ligne', type_title: 'Application' }
    const serves = { ...OBJECTS[0], key: 'R-1', ref: 'relation/R-1', type: 'relation', name: '', is_relation: true, source: shop.ref, target: 'interaction/INT-COMMANDE' }
    setup({ objects: [...OBJECTS, shop, serves] })
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Regrouper' }), 'object')
    const top = await screen.findByRole('link', { name: 'Boutique en ligne' })
    const shopGroup = top.closest('details') as HTMLElement
    // La boutique contient « Commande en ligne », qui porte la séquence.
    const inner = within(shopGroup).getByText('Commande en ligne', { selector: '.carto-object-group-label' }).closest('details') as HTMLElement
    expect(inner.parentElement?.closest('details')).toBe(shopGroup)
    expect(within(inner).getByRole('link', { name: 'Passage de commande' })).toBeInTheDocument()
    // Une séquence sans objet : « Non rattachées ».
    const loose = screen.getByText('Non rattachées', { selector: '.carto-object-group-label' }).closest('details') as HTMLElement
    expect(within(loose).getByRole('link', { name: 'Paiement' })).toBeInTheDocument()
    // Le choix est gardé.
    expect(window.localStorage.getItem('ossie.carto.sequences.grouping')).toBe('object')

    // Chercher le nom de l'objet source trouve la séquence de l'objet qu'il contient.
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher une séquence…' }), 'boutique')
    expect(screen.getByRole('link', { name: 'Passage de commande' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Paiement' })).not.toBeInTheDocument()
  })

  it('créer une séquence : la clé SEQ-<NOM> suit le nom ; seuls les objets détaillés en séquence sont proposés', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouvelle séquence' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR-PRODUIT')
    expect(within(dialog).getByText('Rangée dans cartographie/sequences/seq-retour-produit.mmd')).toBeInTheDocument()
    const detail = await openDetail(user, dialog, 'Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    await user.click(within(detail).getByRole('option', { name: 'Paiement carte (INT-PAIEMENT)' }))
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Retour produit' })
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/sequences`)
    expect(JSON.parse(String(post?.body))).toEqual({
      key: 'SEQ-RETOUR-PRODUIT',
      name: 'Retour produit',
      detail_of: 'interaction/INT-PAIEMENT',
    })
  })

  it('une clé saisie n’est plus recalculée ; une clé déjà prise est refusée', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouvelle séquence' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Clé'), 'seq-commande')
    expect(within(dialog).getByText('Une séquence porte déjà cette clé.')).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Nom'), 'Autre')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-COMMANDE')
    expect(within(dialog).getByRole('button', { name: 'Créer et ouvrir' })).toBeDisabled()
  })

  it('importer un fichier Mermaid : vérifier, puis importer et ouvrir', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid ou PlantUML' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid ou PlantUML' })
    const content = 'sequenceDiagram\n  a->>b: retour\n'
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml'), new File([content], 'retour.mmd'))
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    const checked = calls.find((c) => c.path === `${BASE}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body))).toEqual({ content, filename: 'retour.mmd' })
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('retour')
    const detail = await openDetail(user, dialog, 'Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(fromPlantUml).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'retour' })
    const imported = calls.find((c) => c.path === `${BASE}/sequences/importer`)
    expect(JSON.parse(String(imported?.body))).toEqual({ key: 'SEQ-RETOUR', name: 'retour', detail_of: null, content })
  })

  it('importer un fichier PlantUML : converti dans le navigateur, avertissements montrés avant, puis vérifié et importé', async () => {
    const mermaid = 'sequenceDiagram\n  a->>b: retour\n'
    fromPlantUml.mockReset()
    fromPlantUml.mockReturnValue({ mermaid, warnings: [{ code: 'PLANTUML_UNSUPPORTED', message: 'skinparam ignoré', line: 2 }] })
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid ou PlantUML' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid ou PlantUML' })
    const plantuml = '@startuml\nskinparam monochrome true\na -> b : retour\n@enduml\n'
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml'), new File([plantuml], 'retour.puml'))
    expect(await within(dialog).findByText('Diagramme de séquence PlantUML converti en Mermaid')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith(plantuml)
    expect(within(dialog).getByText('1 construction PlantUML non convertie, ignorée :')).toBeInTheDocument()
    const warnings = within(dialog).getByRole('list', { name: 'Constructions PlantUML non converties' })
    expect(within(warnings).getByText('ligne 2 : skinparam ignoré')).toBeInTheDocument()
    expect(within(dialog).getByText(/Le fichier PlantUML n’est pas gardé/)).toBeInTheDocument()
    // Le Mermaid obtenu est vérifié par le serveur, comme un fichier Mermaid.
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    const checked = calls.find((c) => c.path === `${BASE}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body))).toEqual({ content: mermaid, filename: 'retour.puml' })
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'retour' })
    const imported = calls.find((c) => c.path === `${BASE}/sequences/importer`)
    expect(JSON.parse(String(imported?.body))).toEqual({ key: 'SEQ-RETOUR', name: 'retour', detail_of: null, content: mermaid })
  })

  it('un PlantUML illisible : la ligne et le motif sont dits, rien n’est vérifié ni importé', async () => {
    fromPlantUml.mockReset()
    fromPlantUml.mockImplementation(() => {
      throw Object.assign(new Error('pas un diagramme de séquence'), { code: 'PLANTUML_PARSE_ERROR', line: 1 })
    })
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid ou PlantUML' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid ou PlantUML' })
    await user.upload(
      within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml'),
      new File(['@startuml\nclass A\n@enduml\n'], 'classes.txt'),
    )
    expect(await within(dialog).findByText('PlantUML illisible (ligne 1) : pas un diagramme de séquence')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    expect(calls.some((c) => c.path === `${BASE}/sequences/verifier`)).toBe(false)
  })

  it('un fichier PlantUML se reconnaît à son extension, ou à sa ligne @startuml', () => {
    expect(isPlantUml('a.puml', '')).toBe(true)
    expect(isPlantUml('a.PLANTUML', '')).toBe(true)
    expect(isPlantUml('a.txt', "' commentaire\n@startuml\n")).toBe(true)
    expect(isPlantUml('a.txt', 'sequenceDiagram\n')).toBe(false)
    expect(isPlantUml('a.mmd', '@startuml\n')).toBe(false)
  })

  it('un fichier qui n’est pas un sequenceDiagram : l’erreur est dite, rien ne s’importe', async () => {
    const calls = setup({ check: { valid: false, error: { code: 'sequence_not_mermaid' } } })
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid ou PlantUML' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid ou PlantUML' })
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .mmd, .puml ou .plantuml'), new File(['flowchart LR'], 'flux.mmd'))
    expect(
      await within(dialog).findByText('Fichier refusé : Le fichier n’est pas un diagramme de séquence Mermaid (sequenceDiagram).'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByLabelText('Clé')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    expect(calls.some((c) => c.path === `${BASE}/sequences/importer`)).toBe(false)
  })

  it('renommer depuis le menu « … » de la vignette : le nom seul part (Gael, 20/12/2026)', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Paiement' })
    const user = userEvent.setup()
    await user.click(within(card('Paiement')).getByRole('button', { name: 'Actions de la séquence' }))
    await user.click(screen.getByRole('menuitem', { name: 'Renommer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Renommer « Paiement »' })
    const confirm = within(dialog).getByRole('button', { name: 'Renommer' })
    expect(confirm).toBeDisabled() // même nom : rien à faire
    await user.clear(within(dialog).getByLabelText('Nom'))
    expect(confirm).toBeDisabled() // nom vide
    await user.type(within(dialog).getByLabelText('Nom'), 'Paiement en ligne{Enter}')
    const path = `${BASE}/sequences/SEQ-PAIEMENT/renommer`
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === path)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === path)?.body))).toEqual({ name: 'Paiement en ligne' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('supprimer depuis la vignette, après confirmation', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Paiement' })
    const user = userEvent.setup()
    const paiement = card('Paiement')
    await user.click(within(paiement).getByRole('button', { name: 'Actions de la séquence' }))
    await user.click(within(paiement).getByRole('menuitem', { name: 'Supprimer la séquence' }))
    await user.click(within(paiement).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/sequences/SEQ-PAIEMENT`)).toBe(true),
    )
  })

  it('sans le droit de modifier : vignettes visibles, ni création, ni import, ni rattachement, ni suppression', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Passage de commande' })
    expect(screen.queryByRole('button', { name: '⇪ Importer un fichier Mermaid ou PlantUML' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouvelle séquence' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
    // « … » ne porte plus que « Exporter… » (ticket d4cf683f) : l'export n'écrit rien.
    const user = userEvent.setup()
    const paiement = card('Paiement')
    await user.click(within(paiement).getByRole('button', { name: 'Actions de la séquence' }))
    expect(within(paiement).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…'])
  })

  it('« Exporter… » : Mermaid puis PlantUML, avec ce qui est rendu au plus proche (ticket d4cf683f)', async () => {
    const calls = setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Paiement' })
    const user = userEvent.setup()
    const paiement = card('Paiement')
    await user.click(within(paiement).getByRole('button', { name: 'Actions de la séquence' }))
    await user.click(within(paiement).getByRole('menuitem', { name: 'Exporter…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Exporter la séquence « Paiement »' })
    expect(await within(dialog).findByRole('button', { name: /seq-paiement\.mmd/ })).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'plantuml')
    expect(await within(dialog).findByText(/Non exporté ou rendu au plus proche : 1 activation\./)).toBeInTheDocument()
    expect(within(dialog).getByRole('option', { name: 'Séquence' })).toBeInTheDocument()
    expect(calls.some((c) => c.path.startsWith(`${BASE}/sequences/SEQ-PAIEMENT/export?format=plantuml&genre=sequence`))).toBe(true)
  })

  it('« … » propose « Ajouter dans un thème » avec le seul droit d’écrire les thèmes (ticket c3b4d25d)', async () => {
    const calls = setup({ capabilities: ['cartographie:read', 'themes:write'] })
    await screen.findByRole('link', { name: 'Paiement' })
    const user = userEvent.setup()
    const paiement = card('Paiement')
    await user.click(within(paiement).getByRole('button', { name: 'Actions de la séquence' }))
    // Pas de « Supprimer » sans le droit de modifier la cartographie.
    expect(within(paiement).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…', 'Ajouter dans un thème'])
    await user.click(within(paiement).getByRole('menuitem', { name: 'Ajouter dans un thème' }))
    expect(await screen.findByRole('dialog', { name: 'Ajouter « Paiement » dans un thème' })).toBeInTheDocument()
    await waitFor(() =>
      expect(
        calls.some((c) => c.path === '/api/spaces/s1/branches/b1/themes/-/appartenances?type=sequence&id=SEQ-PAIEMENT'),
      ).toBe(true),
    )
  })
})

describe('Cartographie — séquences : les types qui les acceptent (ticket 2e089666)', () => {
  const TYPES = [
    ['interaction-metier', 'Interaction métier', 'BusinessInteraction', ['sequence']],
    ['processus', 'Processus métier', 'BusinessProcess', ['bpmn', 'dmn']],
    ['interaction-applicative', 'Interaction applicative', 'ApplicationInteraction', ['sequence']],
    ['acteur', 'Acteur métier', 'BusinessActor', []],
  ].map(([slug, title, archimate, details]) => ({ slug, title, archimate, details, path: 'p', properties: 0, objects: 0, state: null }))
  it('la ligne « Se rattache à : » n’est plus affichée, ni en tête ni sur les vignettes (Gael, 19/12/2026)', async () => {
    setup({ types: TYPES })
    await screen.findByRole('link', { name: 'Passage de commande' })
    // L'objet rattaché reste visible sur la vignette.
    expect(within(card('Passage de commande')).getByRole('link', { name: 'Commande en ligne' })).toBeInTheDocument()
    expect(screen.queryByText(/Se rattache à/)).not.toBeInTheDocument()
  })

  it('aucun type n’accepte les séquences : le dire, avec un lien vers la liste des types', async () => {
    setup({ types: TYPES.filter((ty) => !ty.details.includes('sequence')) })
    await screen.findByRole('link', { name: 'Passage de commande' })
    const notes = await screen.findAllByText(/Aucun type n’accepte les diagrammes de séquence/)
    const line = notes.find((n) => !n.closest('article')) as HTMLElement
    expect(within(line).getByRole('link', { name: 'Voir les types' })).toHaveAttribute('href', '/cartographie/types')
  })

  it('sur la page d’une séquence : pas de ligne « Se rattache à : »', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE', types: TYPES })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(screen.queryByText(/Se rattache à/)).not.toBeInTheDocument()
  })
})

describe('Cartographie — page d’une séquence', () => {
  it('en-tête, objet détaillé, éditeur, fichiers et dates', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Séquences' })).toHaveAttribute('href', '/cartographie/sequences')
    expect(screen.getByText('SEQ-COMMANDE')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Commande en ligne' })).toHaveAttribute('href', '/cartographie/objets/interaction/INT-COMMANDE')
    // L'éditeur reçoit le Mermaid rangé.
    const region = await screen.findByRole('region', { name: 'Éditeur de la séquence' })
    await waitFor(() => expect((region.querySelector('urban-sequence') as FakeSequence | null)?.opened).toEqual({ mermaid: MERMAID, extend: null }))
    const files = screen.getByRole('region', { name: 'La séquence' })
    expect(within(files).getByText('cartographie/sequences/seq-commande.mmd')).toBeInTheDocument()
    expect(within(files).getByText('cartographie/sequences/seq-commande.extend.yaml')).toBeInTheDocument()
    // Créée et modifiée : dates de publication et auteur.
    expect(within(files).getAllByText(/ par camille\.d$/, { selector: 'dd' })).toHaveLength(2)
    expect(screen.queryByRole('region', { name: 'Problèmes' })).not.toBeInTheDocument()
  })

  it('les problèmes trouvés à la lecture ; une séquence sans annexe le dit', async () => {
    setup({ at: '/cartographie/sequences/SEQ-PAIEMENT' })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    const problems = screen.getByRole('region', { name: 'Problèmes' })
    expect(within(problems).getByText('objet cité par un participant introuvable (application/APP-X)')).toBeInTheDocument()
    expect(within(problems).getByText('· items.client.objet')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'La séquence' })).getByText('· Pas d’annexe.')).toBeInTheDocument()
    expect(screen.getByText('Non rattachée à un objet de la cartographie')).toBeInTheDocument()
    expect(screen.getByText('nouveau')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'La séquence' })).getByText('pas encore publié : seulement dans votre brouillon')).toBeInTheDocument()
  })

  it('rattacher : la fenêtre ne propose que les objets détaillés en séquence', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-PAIEMENT' })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Rattacher…' }))
    const dialog = screen.getByRole('dialog', { name: 'Rattacher « Paiement »' })
    expect(within(dialog).getByRole('button', { name: 'Rattacher' })).toBeDisabled()
    await waitFor(() => expect(within(dialog).getByLabelText('Objet détaillé')).toBeEnabled())
    const detail = await openDetail(user, dialog, 'Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    await user.click(within(detail).getByRole('option', { name: 'Paiement carte (INT-PAIEMENT)' }))
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const attach = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/sequences/SEQ-PAIEMENT/rattacher`)
    expect(JSON.parse(String(attach?.body))).toEqual({ detail_of: 'interaction/INT-PAIEMENT' })
  })

  it('rattacher sans type qui se détaille en séquence : la fenêtre dit comment en créer un (Gael, 02/12)', async () => {
    setup({ at: '/cartographie/sequences/SEQ-PAIEMENT', objects: [] })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rattacher…' }))
    const dialog = screen.getByRole('dialog', { name: 'Rattacher « Paiement »' })
    expect(await within(dialog).findByText(/Aucun type de votre cartographie ne se détaille en séquence/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Interaction applicative » \(ou « Interaction métier »\), document de détail « Séquence »/)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'Aller aux types' })).toHaveAttribute('href', '/cartographie/types')
    // Pas de liste morte.
    expect(within(dialog).queryByLabelText('Objet détaillé')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Rattacher' })).toBeDisabled()
  })

  it('rattacher avec un type mais sans objet : la fenêtre nomme le type où créer l’objet', async () => {
    const types = [{ slug: 'interaction', title: 'Interaction applicative', archimate: 'ApplicationInteraction', details: 'sequence', path: 'p', properties: 0, objects: 0, state: null }]
    setup({ at: '/cartographie/sequences/SEQ-PAIEMENT', objects: [], types })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rattacher…' }))
    const dialog = screen.getByRole('dialog', { name: 'Rattacher « Paiement »' })
    expect(await within(dialog).findByText(/Aucun objet à rattacher : créez l’objet de l’interaction dans le type/)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'Interaction applicative' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/cartographie\/types\/interaction\?retour=/),
    )
  })

  it('détacher : le rattachement est retiré (detail_of: null)', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(screen.getByRole('button', { name: 'Changer l’objet détaillé…' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Détacher' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/sequences/SEQ-COMMANDE/rattacher`)).toBe(true),
    )
    const detach = calls.find((c) => c.path === `${BASE}/sequences/SEQ-COMMANDE/rattacher`)
    expect(JSON.parse(String(detach?.body))).toEqual({ detail_of: null })
  })

  it('supprimer, après confirmation, ramène à la liste', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer la séquence' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Séquences' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/sequences/SEQ-COMMANDE`)).toBe(true)
  })

  it('sans le droit de modifier : badge « lecture seule », aucune action d’écriture', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE', capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(await screen.findByText('lecture seule')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Éditeur de la séquence' })).toBeInTheDocument()
    for (const name of ['Rattacher…', 'Changer l’objet détaillé…', 'Détacher', 'Supprimer la séquence']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('écran de la séquence : la pastille du domaine près du titre (ticket 6de133fd)', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    const chip = await screen.findByRole('button', { name: 'Sans domaine' })
    expect(chip.closest('.carto-type-head')).not.toBeNull()
  })
})
