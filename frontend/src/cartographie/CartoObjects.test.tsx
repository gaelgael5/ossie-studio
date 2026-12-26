import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useParams } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoObjectPage } from './CartoObjectPage'
import { CartoTypePage } from './CartoTypePage'

// L'éditeur JSLT (Web Component) : un simple champ de saisie (ticket 12892431).
vi.mock('../imports/JsltEditor', () => ({
  default: ({ value, onChange, ariaLabel, readOnly }: { value: string; onChange: (v: string) => void; ariaLabel: string; readOnly: boolean }) => (
    <textarea aria-label={ariaLabel} value={value} readOnly={readOnly} onChange={(e) => onChange(e.target.value)} />
  ),
}))
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// L'éditeur des propriétés d'un type (jsonjoy-builder, Monaco), dans la fenêtre
// « Modifier le type » (ticket dc564209) : un bouton qui ajoute une propriété.
vi.mock('../referentiels/SchemaEditor', () => ({
  default: ({ parsed, onVisual }: { parsed: { ok: boolean; model?: Record<string, unknown> }; onVisual: (s: Record<string, unknown>) => void }) =>
    parsed.ok ? (
      <button
        type="button"
        onClick={() =>
          onVisual({ ...parsed.model, properties: { ...((parsed.model!.properties ?? {}) as object), Process: { type: 'string' } } })
        }
      >
        ajouter Process
      </button>
    ) : null,
}))
// BlockNote est remplacé par un champ texte, comme dans les tests de la Curation.
vi.mock('../components/MarkdownEditor', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    default: function FakeEditor({ initial, onReady, onChange, label }: { initial: string; onReady: (h: { getMarkdown: () => string }) => void; onChange?: (md: string) => void; label: string }) {
      const ref = useRef<HTMLTextAreaElement>(null)
      useEffect(() => {
        onReady({ getMarkdown: () => ref.current?.value ?? '' })
      }, [onReady])
      return <textarea ref={ref} aria-label={`éditeur ${label}`} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
    },
  }
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const THEMES = '/api/spaces/s1/branches/b1/themes/'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const el = (name: string, label: string) => ({ name, kind: 'element', layer: 'business', label, definition: '', icon: ICON, attributes: [], relations: [], verbs: { out: '', in: '' } })
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'business', label: 'Métier' }],
  base: [],
  types: [
    el('ApplicationComponent', 'Composant applicatif'),
    el('BusinessProcess', 'Processus métier'),
    el('BusinessObject', 'Objet métier'),
    {
      ...el('Access', 'Accès'),
      kind: 'relation',
      layer: '',
      verbs: { out: 'accède à', in: 'accédé par' },
      attributes: [{ name: 'acces', label: 'Sens', type: 'string', values: [{ value: 'Write', label: 'écriture' }, { value: 'Read', label: 'lecture' }], unset: 'non précisé' }],
    },
    { ...el('Triggering', 'Déclenchement'), kind: 'relation', layer: '', verbs: { out: 'déclenche', in: 'déclenché par' } },
  ],
}
const TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: 'p', properties: 7, objects: 1, state: null },
  { slug: 'processus-de-vente', title: 'Processus de vente', archimate: 'BusinessProcess', path: 'p', properties: 0, objects: 2, state: null },
  { slug: 'document-metier', title: 'Document métier', archimate: 'BusinessObject', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'acces', title: 'Accès', archimate: 'Access', path: 'p', properties: 0, objects: 1, state: null },
]
const DATES = { created_at: '2026-11-18T10:00:00+00:00', created_by: 'camille.d', updated_at: '2026-11-24T10:00:00+00:00', updated_by: 'alex.r' }
function summary(key: string, type: string, type_title: string, archimate: string, name: string, extra: Record<string, unknown> = {}) {
  // Le document de détail effectif (ticket 2b16e67b) : un processus métier se détaille en BPMN.
  const details = archimate === 'BusinessProcess' ? ['bpmn'] : []
  return { key, type, ref: `${type}/${key}`, type_title, archimate, details, name, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: `cartographie/objets/${type}/${key.toLowerCase()}.yaml`, dates: DATES, state: null, ...extra }
}
// Créé par l'import « Applications » (marque « importé », ticket 3a6ab906).
const IMPORT_APPS = { slug: 'applications', label: 'Applications', type: 'application' }
const OBJECTS = [
  summary('PRC-PRISE-COMMANDE', 'processus-de-vente', 'Processus de vente', 'BusinessProcess', 'Prise de commande', { relations: 1 }),
  summary('PRC-PAIEMENT', 'processus-de-vente', 'Processus de vente', 'BusinessProcess', 'Paiement en ligne'),
  summary('OBJ-COMMANDE', 'document-metier', 'Document métier', 'BusinessObject', 'Commande', { relations: 1 }),
  summary('APP-BOUTIQUE', 'application', 'Application', 'ApplicationComponent', 'Boutique en ligne', { imported_by: [IMPORT_APPS] }),
  summary('REL-ECRIT-COMMANDE', 'acces', 'Accès', 'Access', 'Écrit la commande', { is_relation: true, source: 'processus-de-vente/PRC-PRISE-COMMANDE', target: 'document-metier/OBJ-COMMANDE' }),
]
const APP_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['criticite'],
  properties: {
    criticite: { type: 'string', enum: ['haute', 'basse'] },
    responsable: { type: 'string' },
    version: { type: 'string' },
    protocole: { type: 'string' },
    duree: { type: 'integer' },
    kpi: { type: 'string' },
    irritants: { type: 'string' },
  },
}
function appDetail(properties: Record<string, unknown>, schema: Record<string, unknown> = APP_SCHEMA) {
  return {
    key: 'APP-BOUTIQUE', type: 'application', ref: 'application/APP-BOUTIQUE', type_title: 'Application', archimate: 'ApplicationComponent',
    name: 'Boutique en ligne', documentation: 'Site de vente.\n', properties, source: null, target: null,
    path: 'cartographie/objets/application/app-boutique.yaml', schema,
    relations: { outgoing: [], incoming: [] }, dates: DATES, state: null, problems: [],
    imported_by: [IMPORT_APPS],
  }
}
const PRISE = {
  key: 'PRC-PRISE-COMMANDE', type: 'processus-de-vente', ref: 'processus-de-vente/PRC-PRISE-COMMANDE', type_title: 'Processus de vente', archimate: 'BusinessProcess', details: ['bpmn'],
  name: 'Prise de commande', documentation: '', properties: {}, source: null, target: null,
  path: 'cartographie/objets/processus-de-vente/prc-prise-commande.yaml',
  schema: { type: 'object', properties: {}, additionalProperties: false },
  relations: {
    outgoing: [{ key: 'REL-ECRIT-COMMANDE', ref: 'acces/REL-ECRIT-COMMANDE', name: 'Écrit la commande', type: 'acces', type_title: 'Accès', archimate: 'Access', properties: { acces: 'Write' }, documentation: 'Flux **d’écriture**', other: { key: 'OBJ-COMMANDE', ref: 'document-metier/OBJ-COMMANDE', name: 'Commande', type_title: 'Document métier', exists: true, documentation: '**Pièce** de vente' } }],
    incoming: [],
  },
  dates: DATES, state: null, problems: [], processes: ['PRC-PRISE-COMMANDE-DETAIL'],
}

type Call = { method: string; path: string; body?: string }

function setup(
  url: string,
  options: {
    capabilities?: string[]
    app?: Record<string, unknown>
    schema?: Record<string, unknown>
    categories?: { categories: { slug: string; label: string }[]; properties: Record<string, string> }
    computed?: { property: string; mode: string }[]
    /** Objets en plus dans la liste (ticket c5a78542 : un objet d'un type `x-details: dmn`). */
    extraObjects?: Record<string, unknown>[]
    /** Ce que le serveur refuse : créer l'objet, ou l'ajouter au thème (ticket 628de858). */
    refuse?: 'objet' | 'theme'
    /** Verrous (ticket 77515264) : APP-BOUTIQUE verrouillé, création bloquée sur « application ». */
    locked?: boolean
    /** Ce qui verrouille APP-BOUTIQUE (ticket fb3e6ee5) : fiche, type ou extrémité. */
    lock?: { object: boolean; type: boolean; ends: string[]; by: 'object' | 'type' | 'end' | null }
    creationBlocked?: boolean
    /** Droits par type de la personne sur l'espace (ticket e33f145d) ; absent : la session. */
    kindRights?: { defaults: Record<string, string[]>; kinds: Record<string, string[]> }
    /** Bug C10 : le cache de l'écran (pour forcer une relecture) et une écriture faite
     *  ailleurs sur APP-BOUTIQUE (`server.write`, posé par `setup`). */
    client?: QueryClient
    server?: { write?: (patch: Record<string, unknown>) => void }
  } = {},
) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  let app = {
    ...appDetail(options.app ?? { criticite: 'haute', responsable: 'Équipe Ventes', version: 'v2', protocole: 'REST' }, options.schema),
    categories: options.categories ?? { categories: [], properties: {} },
    computed: options.computed ?? [],
    locked: options.locked ?? false,
    lock: options.lock,
  }
  if (options.server) options.server.write = (patch) => (app = { ...app, ...patch })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      let status = 200
      const refused = (error: string) => {
        status = 409
        body = { error, error_args: {}, detail: error }
      }
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === '/api/spaces/s1/kind-rights') body = options.kindRights ?? {}
      else if (options.refuse === 'objet' && path === `${BASE}/objets` && method === 'POST') refused('draft_conflict')
      else if (options.refuse === 'theme' && path.startsWith(THEMES) && method === 'POST') refused('draft_conflict')
      else if (path === `${THEMES}parcours-client`) body = { slug: 'parcours-client', label: 'Parcours client' }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types`) body = { readonly: false, types: TYPES }
      else if (path === `${BASE}/types/application` && method === 'PUT') body = { saved: true }
      else if (path === `${BASE}/types/application`) {
        const document = { title: 'Application', 'x-archimate': 'ApplicationComponent', type: 'object', properties: { criticite: { type: 'string' } } }
        body = {
          object_schema: options.schema ?? APP_SCHEMA,
          categories: options.categories ?? { categories: [], properties: {} },
          verrous: { objets_importes: false, creation_bloquee: options.creationBlocked ?? false },
          slug: 'application',
          title: 'Application',
          archimate: 'ApplicationComponent',
          path: 'cartographie/types/application.schema.yaml',
          document,
          yaml: 'title: Application\nx-archimate: ApplicationComponent\ntype: object\nproperties:\n  criticite:\n    type: string\n',
          objects: 1,
          usage: {},
          state: null,
          problems: [],
          relations: [],
          space_types: [],
          extend_path: 'cartographie/types/application.extend.yaml',
        }
      }
      else if (path === `${BASE}/objets` && method === 'GET') body = { readonly: false, objects: [...OBJECTS, ...(options.extraObjects ?? [])] }
      else if (path === `${BASE}/modeles`) body = { readonly: false, models: [], rules: [] }
      else if (path === `${BASE}/processus`)
        body = {
          readonly: false,
          processes: [
            { key: 'PRC-PRISE-COMMANDE-DETAIL', name: 'Prise de commande (BPMN)', detail_of: { key: 'PRC-PRISE-COMMANDE', ref: 'processus-de-vente/PRC-PRISE-COMMANDE', name: 'Prise de commande', exists: true } },
            { key: 'PRC-RETOUR', name: 'Retour article', detail_of: null },
          ],
        }
      else if (path === `${BASE}/processus/PRC-RETOUR/rattacher`) body = {}
      else if (path === `${BASE}/objets` && method === 'POST') {
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        body = { ...appDetail(sent.properties as Record<string, unknown>), key: sent.key, ref: `${String(sent.type)}/${String(sent.key)}`, name: sent.name, state: 'created', dates: null, revision: 'draft:1' }
      } else if (path === `${BASE}/objets/application/APP-BOUTIQUE` && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)) as { name: string; documentation: string; properties: Record<string, unknown> }
        const kept = Object.fromEntries(Object.entries(sent.properties).filter(([, v]) => v !== '' && v !== undefined && v !== null))
        app = { ...app, name: sent.name, documentation: sent.documentation, properties: kept }
        body = { ...app, revision: 'draft:2' }
      } else if (path === `${BASE}/objets/application/APP-BOUTIQUE/verrou` && method === 'PUT') {
        const { locked } = JSON.parse(String(init?.body)) as { locked: boolean }
        const lock = { object: locked, type: false, ends: [], by: locked ? ('object' as const) : null }
        app = { ...app, locked, lock }
        body = { locked, lock, revision: 'draft:4' }
      } else if (path === `${BASE}/objets/application/APP-BOUTIQUE/tags`)
        body = { tags: [{ tag: 'metier/vente', known: true }], vocabulary: ['metier/vente', 'metier/achat'] }
      else if (path === `${BASE}/objets/application/APP-BOUTIQUE`) body = app
      else if (path === `${BASE}/objets/processus-de-vente/PRC-PRISE-COMMANDE`) body = PRISE
      else if (path === `${BASE}/objets/processus-de-vente/DEC-DETAILLEE`) body = { ...PRISE, key: 'DEC-DETAILLEE', ref: 'processus-de-vente/DEC-DETAILLEE', name: 'Remise détaillée', details: ['dmn'], relations: { outgoing: [], incoming: [] }, processes: [], decisions: ['DMN-REMISE'] }
      else if (path === `${BASE}/objets/processus-de-vente/INT-COMMANDE`) body = { ...PRISE, key: 'INT-COMMANDE', ref: 'processus-de-vente/INT-COMMANDE', name: 'Passage de commande', archimate: 'ApplicationInteraction', details: ['sequence'], relations: { outgoing: [], incoming: [] }, processes: [] }
      else if (path === `${BASE}/objets/processus-de-vente/INT-DETAILLEE`) body = { ...PRISE, key: 'INT-DETAILLEE', ref: 'processus-de-vente/INT-DETAILLEE', name: 'Commande détaillée', archimate: 'ApplicationInteraction', details: ['sequence'], relations: { outgoing: [], incoming: [] }, processes: [], sequences: ['SEQ-COMMANDE'], sequences_citing: [{ key: 'SEQ-PARCOURS', name: 'Parcours client' }] }
      else if (path === `${BASE}/objets/processus-de-vente/DEC-REMISE`) body = { ...PRISE, key: 'DEC-REMISE', ref: 'processus-de-vente/DEC-REMISE', name: 'Remise client', details: ['dmn'], relations: { outgoing: [], incoming: [] }, processes: [] }
      // Un type qui accepte BPMN et DMN (ticket 2e089666).
      else if (path === `${BASE}/objets/processus-de-vente/PRC-DOUBLE`) body = { ...PRISE, key: 'PRC-DOUBLE', ref: 'processus-de-vente/PRC-DOUBLE', name: 'Vente détaillée', details: ['bpmn', 'dmn'], relations: { outgoing: [], incoming: [] }, processes: ['BPMN-VENTE'], decisions: ['DMN-VENTE'] }
      else if (path === `${BASE}/objets/processus-de-vente/PRC-PAIEMENT` && method === 'DELETE') body = { deleted: 'PRC-PAIEMENT' }
      else if (path === `${BASE}/objets/processus-de-vente/PRC-PAIEMENT`) body = { ...PRISE, key: 'PRC-PAIEMENT', ref: 'processus-de-vente/PRC-PAIEMENT', name: 'Paiement en ligne', relations: { outgoing: [], incoming: [] }, processes: [], locked: options.locked ?? false, lock: options.lock }
      else if (path === `${BASE}/objets/processus-de-vente/OBJ-RETENU`) body = { ...PRISE, key: 'OBJ-RETENU', ref: 'processus-de-vente/OBJ-RETENU', name: 'Objet retenu', relations: { outgoing: [], incoming: [] }, models: [{ slug: 'boutique', name: 'Boutique — vue applicative' }] }
      // Ticket 10c96fa1 : deux modèles et deux séquences, avec et sans description.
      else if (path === `${BASE}/objets/processus-de-vente/OBJ-DECRIT`) body = { ...PRISE, key: 'OBJ-DECRIT', ref: 'processus-de-vente/OBJ-DECRIT', name: 'Objet décrit', relations: { outgoing: [], incoming: [] }, models: [{ slug: 'boutique', name: 'Boutique — vue applicative', description: 'Ce que la boutique expose.' }, { slug: 'caisse', name: 'Caisse', description: '' }], sequences_citing: [{ key: 'SEQ-ACHAT', name: 'Achat', description: 'Le parcours d’achat <b>complet</b>.' }, { key: 'SEQ-RETOUR', name: 'Retour', description: '' }] }
      // Ticket 000d3a27 : une séquence, un processus et une décision qui le détaillent, avec et
      // sans description (la description vient à côté des listes de clés).
      else if (path === `${BASE}/objets/processus-de-vente/OBJ-DETAILS`)
        body = {
          ...PRISE, key: 'OBJ-DETAILS', ref: 'processus-de-vente/OBJ-DETAILS', name: 'Objet détaillé', details: ['sequence', 'bpmn', 'dmn'],
          relations: { outgoing: [], incoming: [] },
          sequences: ['SEQ-DECRITE', 'SEQ-NUE'], processes: ['PRC-PRISE-COMMANDE-DETAIL', 'PRC-RETOUR'], decisions: ['DMN-DECRITE', 'DMN-NUE'],
          detail_descriptions: {
            sequences: { 'SEQ-DECRITE': 'Le passage en caisse <i>complet</i>.' },
            processes: { 'PRC-PRISE-COMMANDE-DETAIL': 'La commande au comptoir.' },
            decisions: { 'DMN-DECRITE': 'Dix pour cent aux lecteurs fidèles.' },
          },
        }
      else if (path === `${BASE}/sequences`) body = { sequences: [{ key: 'SEQ-DECRITE', name: 'Passage en caisse', detail_of: null }, { key: 'SEQ-NUE', name: 'Retour', detail_of: null }] }
      else if (path === `${BASE}/decisions`) body = { decisions: [{ key: 'DMN-DECRITE', name: 'Remise fidélité', detail_of: null }, { key: 'DMN-NUE', name: 'Frais de port', detail_of: null }] }
      else if (path.endsWith('/calculs') && method === 'GET')
        // Ticket 12892431 : la règle d'une relation précise et ce qui s'applique déjà.
        body = {
          ref: 'acces/REL-ECRIT-COMMANDE',
          properties: ['cle', 'nom', 'documentation', 'acces'],
          rules: [{ property: 'nom', template: '$.source.nom', mode: 'chaque_enregistrement', origin: 'couple' }],
        }
      else if (path.endsWith('/calculs') && method === 'PUT') body = { ...PRISE, revision: 'draft:3' }
      // Les définitions qui citent APP-BOUTIQUE (ticket 8b25f7c6).
      // Contrats dont l'objet est le propriétaire (onglet « Références », 15/12/2026).
      else if (path.startsWith('/api/spaces/s1/branches/b1/contrats/proprietaire?')) {
        const ref = new URL(path, 'http://t').searchParams.get('ref')
        const owned = { key: 'CTR-COMMANDES', name: 'API Commandes', format: 'openapi', domain: 'ventes', domain_label: 'Ventes' }
        body = { contracts: ref === 'processus-de-vente/OBJ-RETENU' ? [owned] : [] }
      } else if (path.startsWith('/api/spaces/s1/branches/b1/definitions?')) {
        const cited = path.endsWith('object=application%2FAPP-BOUTIQUE')
        const actif = { key: 'client-actif', term: 'Client actif', synonyms: [], domain: '', owner: '', excerpt: 'Un client qui commande.', path: 'definitions/client-actif.yaml', problems: [], state: null }
        body = { definitions: cited ? [actif] : [], problems: [], domains: [], total: 1 }
      }
      else if (path.startsWith(`${BASE}/objets/`)) {
        // Toute autre fiche (relation ouverte, objet créé) : une fiche sans relation.
        const [type, key] = path.split('/').slice(-2).map(decodeURIComponent)
        body = { ...PRISE, key, type, ref: `${type}/${key}`, name: `Fiche ${key}`, relations: { outgoing: [], incoming: [] } }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  function Shown() {
    const { key } = useParams()
    return <p>fiche {key}</p>
  }
  function Theme() {
    const { slug } = useParams()
    return <p>thème {slug}</p>
  }
  render(
    <QueryClientProvider client={options.client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/cartographie/objets" element={<CartographiePage />} />
          <Route path="/cartographie/objets/nouveau" element={<CartoObjectPage />} />
          <Route path="/cartographie/objets/:type/:key" element={<CartoObjectPage />} />
          <Route path="/cartographie/types/:slug" element={<CartoTypePage />} />
          <Route path="/autre/:key" element={<Shown />} />
          <Route path="/themes/:slug" element={<Theme />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const names = () => screen.getAllByRole('link').filter((a) => a.classList.contains('carto-card-cover')).map((a) => a.getAttribute('aria-label'))

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Ticket dc564209 (reprise du 30/11) : la fiche d'un objet s'ouvre en lecture ; « Modifier l'objet » la passe en édition. */
async function startEditing() {
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Modifier l’objet' }))
}

/** La fiche range séquences, modèles, processus et décisions dans l'onglet « Références »
 *  (Gael, 15/12/2026) : on l'ouvre avant de les chercher. */
function openReferences() {
  fireEvent.click(screen.getByRole('tab', { name: /^Références/ }))
}

describe('Cartographie — verrous du type (ticket 77515264) et de la fiche (ticket fb3e6ee5)', () => {
  const TYPE_NOTE = 'Objet importé, verrouillé par son type : seul son import le modifie.'
  const OBJECT_NOTE = 'Objet verrouillé sur sa fiche : levez le verrou pour le modifier.'

  it('objet importé verrouillé par son type : Modifier et Supprimer affichés, désactivés, raison au survol', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { locked: true, lock: { object: false, type: true, ends: [], by: 'type' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.getByRole('status')).toHaveTextContent(TYPE_NOTE)
    const edit = screen.getByRole('button', { name: 'Modifier l’objet' })
    expect(edit).toBeDisabled()
    expect(edit).toHaveAttribute('title', TYPE_NOTE)
    const remove = screen.getByRole('button', { name: /^Supprimer/ })
    expect(remove).toBeDisabled()
    expect(remove).toHaveAttribute('title', TYPE_NOTE)
  })

  it('verrou de fiche : modifier, supprimer, relier, tags et détail désactivés avec le message ; lever le verrou', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', {
      locked: true,
      lock: { object: true, type: false, ends: [], by: 'object' },
    })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    for (const name of ['Modifier l’objet', /^Supprimer/, /Relier/]) {
      const button = screen.getByRole('button', { name })
      expect(button).toBeDisabled()
      expect(button).toHaveAttribute('title', OBJECT_NOTE)
    }
    const removeTag = await screen.findByRole('button', { name: /metier\/vente/ })
    expect(removeTag).toBeDisabled()
    expect(removeTag).toHaveAttribute('title', OBJECT_NOTE)
    expect(screen.getByRole('combobox', { name: 'Tag à ajouter' })).toBeDisabled()
    const unlock = screen.getByRole('button', { name: /Déverrouiller/ })
    expect(unlock).toBeEnabled()
    await userEvent.setup().click(unlock)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Modifier l’objet' })).toBeEnabled())
    const sent = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/verrou'))
    expect(JSON.parse(sent?.body ?? '{}')).toEqual({ locked: false })
    expect(screen.getByRole('button', { name: /Relier/ })).not.toHaveAttribute('title')
  })

  it('un objet verrouillé se détaille quand même : « + Nouveau » et « Rattacher » actifs (Gael, 13/12/2026)', async () => {
    // « Le verrouillage de l'objet ne sert qu'à empêcher de modifier l'objet, pas à
    // empêcher de le référencer. »
    setup('/cartographie/objets/processus-de-vente/PRC-PAIEMENT', {
      locked: true,
      lock: { object: true, type: false, ends: [], by: 'object' },
    })
    await screen.findByRole('heading', { name: 'Paiement en ligne' })
    expect(screen.getByRole('button', { name: 'Modifier l’objet' })).toBeDisabled()
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail BPMN' })
    expect(within(section).getByRole('button', { name: '+ Nouveau' })).toBeEnabled()
    expect(within(section).getByRole('button', { name: /Rattacher/ })).toBeEnabled()
  })

  it('poser le verrou depuis une fiche libre', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE')
    await userEvent.setup().click(await screen.findByRole('button', { name: /^🔒 Verrouiller/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Modifier l’objet' })).toBeDisabled())
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/verrou') && c.body === '{"locked":true}')).toBe(true)
  })

  it('en lecture seule, un objet verrouillé ne montre aucun bouton (inchangé)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', {
      capabilities: ['cartographie:read'],
      locked: true,
      lock: { object: true, type: false, ends: [], by: 'object' },
    })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.queryByRole('button', { name: 'Modifier l’objet' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Supprimer/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Verrouiller|Déverrouiller/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Relier/ })).toBeNull()
  })

  it('« voir + modifier » sur Application seulement : modifier oui, supprimer non, même en lecteur (e33f145d)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', {
      capabilities: ['cartographie:read'],
      kindRights: {
        defaults: { 'cartographie-objet': ['view'], 'cartographie-relation': [] },
        kinds: { 'cartographie-objet:application': ['view', 'update'] },
      },
    })
    expect(await screen.findByRole('button', { name: 'Modifier l’objet' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Supprimer/ })).toBeNull()
    // Aucun type de relation ne peut être créé : pas de « Relier ».
    expect(screen.queryByRole('button', { name: /Relier/ })).toBeNull()
  })

  it('création bloquée sur le type : la fiche de création le dit et « Créer » reste inactif', async () => {
    setup('/cartographie/objets/nouveau', { creationBlocked: true })
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'application')
    expect(await screen.findByText(/La création d’objets est bloquée pour ce type/)).toBeInTheDocument()
    await user.type(screen.getByLabelText(/^Clé/), 'APP-NOUVELLE')
    await user.type(screen.getByLabelText(/^Nom/), 'Nouvelle application')
    expect(screen.getByRole('button', { name: 'Créer' })).toBeDisabled()
  })
})

describe('Cartographie — « Modifier l’objet » et « Modifier le type » (ticket dc564209, reprise du 30/11)', () => {
  it('la fiche s’ouvre en lecture ; « Modifier l’objet » passe la propertyGrid en édition ; Annuler repasse en lecture', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    // Créé par un import (ticket 3a6ab906) : « importé par », lien vers l'onglet Imports du type.
    // La page du type ramène à cette fiche (bug b2a1ef3b).
    expect(screen.getByRole('link', { name: 'Applications' })).toHaveAttribute(
      'href',
      '/cartographie/types/application?onglet=imports&retour=%2Fcartographie%2Fobjets%2Fapplication%2FAPP-BOUTIQUE',
    )
    const sheet = await screen.findByRole('group', { name: 'Propriétés · Application' })
    expect(within(sheet).queryByRole('button', { name: /^Modifier / })).toBeNull()
    expect(screen.getByLabelText(/^Nom/)).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
    // Le crayon est en tête, à côté de Supprimer, plus dans le bloc Propriétés (Gael, 01/12).
    const edit = screen.getByRole('button', { name: 'Modifier l’objet' })
    expect(sheet).not.toContainElement(edit)
    expect(edit.closest('.page-actions')).toContainElement(screen.getByRole('button', { name: /Supprimer/ }))
    const user = userEvent.setup()
    await user.click(edit)
    expect(within(sheet).getByRole('button', { name: 'Modifier criticite' })).toBeInTheDocument()
    expect(screen.getByLabelText(/^Nom/)).not.toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Modifier l’objet' })).toBeNull()
    await user.type(screen.getByLabelText(/^Nom/), ' bis')
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.getByLabelText(/^Nom/)).toHaveValue('Boutique en ligne')
    expect(screen.getByLabelText(/^Nom/)).toHaveAttribute('readonly')
    expect(screen.getByRole('button', { name: 'Modifier l’objet' })).toBeInTheDocument()
  })

  it('en lecture, le bloc Identité ne montre ni la clé ni le type ; en modification, les deux reviennent (ticket 4cf88d94)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.queryByLabelText(/^Clé/)).toBeNull()
    expect(screen.queryByLabelText(/^Type d’objet/)).toBeNull()
    await startEditing()
    expect(screen.getByLabelText(/^Clé/)).toHaveValue('APP-BOUTIQUE')
    expect(screen.getByLabelText(/^Type d’objet/)).toHaveValue('Application')
  })

  it('Enregistrer écrit l’objet et repasse en lecture', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const user = userEvent.setup()
    await user.clear(screen.getByLabelText(/^Nom/))
    await user.type(screen.getByLabelText(/^Nom/), 'Boutique')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    await screen.findByRole('heading', { name: 'Boutique' })
    expect(await screen.findByRole('button', { name: 'Modifier l’objet' })).toBeInTheDocument()
    expect(screen.getByLabelText(/^Nom/)).toHaveAttribute('readonly')
  })

  // Bug C10 (cause commune n° 4, ticket 83b95514) : une relecture ne remonte plus la fiche.
  describe('relecture pendant une modification (bug C10)', () => {
    const reread = async (client: QueryClient) => {
      await act(async () => {
        await client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'draft' })
      })
    }
    const fresh = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

    it('la saisie reste, la fiche reste en modification, un message le signale ; « Enregistrer » garde la documentation écrite ailleurs', async () => {
      const client = fresh()
      const server: { write?: (patch: Record<string, unknown>) => void } = {}
      const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' }, client, server })
      await screen.findByRole('heading', { name: 'Boutique en ligne' })
      await startEditing()
      const user = userEvent.setup()
      await user.clear(screen.getByLabelText(/^Nom/))
      await user.type(screen.getByLabelText(/^Nom/), 'Boutique en ligne — refonte 2027')
      server.write!({ documentation: 'Site de vente, refait ailleurs.\n' })
      await reread(client)
      await screen.findByText(/Cet objet a été modifié ailleurs/)
      expect(screen.getByLabelText(/^Nom/)).toHaveValue('Boutique en ligne — refonte 2027')
      expect(screen.queryByRole('button', { name: 'Modifier l’objet' })).toBeNull()
      expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
      // La documentation, non modifiée ici, suit la lecture.
      expect(screen.getByLabelText('éditeur Documentation')).toHaveValue('Site de vente, refait ailleurs.\n')
      expect(calls.some((c) => c.method === 'PUT')).toBe(false)
      await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
      await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
      const put = JSON.parse(String(calls.find((c) => c.method === 'PUT')!.body)) as { name: string; documentation: string }
      expect(put).toMatchObject({ name: 'Boutique en ligne — refonte 2027', documentation: 'Site de vente, refait ailleurs.\n' })
      await screen.findByRole('heading', { name: 'Boutique en ligne — refonte 2027' })
      expect(await screen.findByRole('button', { name: 'Modifier l’objet' })).toBeInTheDocument()
      expect(screen.queryByText(/Cet objet a été modifié ailleurs/)).toBeNull()
    })

    it('« Recharger » abandonne la saisie et montre la version du serveur', async () => {
      const client = fresh()
      const server: { write?: (patch: Record<string, unknown>) => void } = {}
      setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' }, client, server })
      await screen.findByRole('heading', { name: 'Boutique en ligne' })
      await startEditing()
      const user = userEvent.setup()
      await user.type(screen.getByLabelText(/^Nom/), ' (brouillon)')
      server.write!({ name: 'Boutique renommée ailleurs', properties: { criticite: 'basse' } })
      await reread(client)
      // Le champ modifié ici garde la saisie ; le serveur l'a aussi changé : le message le dit.
      expect(screen.getByLabelText(/^Nom/)).toHaveValue('Boutique en ligne (brouillon)')
      await user.click(await screen.findByRole('button', { name: 'Recharger' }))
      expect(screen.getByLabelText(/^Nom/)).toHaveValue('Boutique renommée ailleurs')
      expect(screen.queryByText(/Cet objet a été modifié ailleurs/)).toBeNull()
      expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    })

    it('fiche en lecture : la relecture montre les nouvelles valeurs, sans message', async () => {
      const client = fresh()
      const server: { write?: (patch: Record<string, unknown>) => void } = {}
      setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' }, client, server })
      await screen.findByRole('heading', { name: 'Boutique en ligne' })
      server.write!({ name: 'Boutique renommée ailleurs' })
      await reread(client)
      await screen.findByRole('heading', { name: 'Boutique renommée ailleurs' })
      expect(screen.queryByText(/Cet objet a été modifié ailleurs/)).toBeNull()
    })
  })

  it('« Modifier le type ↗ » mène à la fiche du type, sans fenêtre par-dessus', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.getByRole('link', { name: 'Modifier le type ↗' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/cartographie\/types\/application(\?|$)/),
    )
    expect(screen.queryByRole('button', { name: 'Modifier le type' })).toBeNull()
  })

  // Bug b2a1ef3b (Gael, 14/12/2026 : « Le bouton pour revenir ne propose pas de revenir vers
  // la page précédente ») : la page du type ouverte depuis une fiche ramène à cette fiche,
  // comme la fiche d'un flux ouverte depuis un objet.
  it('« Modifier le type ↗ » puis le retour ramène à la fiche de l’objet (bug b2a1ef3b)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('link', { name: 'Modifier le type ↗' }))
    const back = await screen.findByRole('link', { name: '← Boutique en ligne' })
    expect(screen.getByText('ouverte depuis la fiche de l’objet')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '← Retour aux types' })).toBeNull()
    await user.click(back)
    expect(await screen.findByRole('heading', { name: 'Boutique en ligne' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Modifier le type ↗' })).toBeInTheDocument()
  })

  it('la page d’un type ouverte directement garde « ← Retour aux types » (bug b2a1ef3b)', async () => {
    setup('/cartographie/types/application')
    expect(await screen.findByRole('link', { name: '← Retour aux types' })).toHaveAttribute('href', '/cartographie/types')
    expect(screen.queryByText('ouverte depuis la fiche de l’objet')).toBeNull()
  })

  it('ouverte depuis un autre écran (les séquences), la page d’un type y ramène, sans nom d’objet (bug b2a1ef3b)', async () => {
    setup('/cartographie/types/application?retour=%2Fcartographie%2Fsequences%3Fq%3Dpaiement')
    expect(await screen.findByRole('link', { name: '← Retour' })).toHaveAttribute('href', '/cartographie/sequences?q=paiement')
    expect(screen.queryByText('ouverte depuis la fiche de l’objet')).toBeNull()
  })
})

describe('Cartographie — onglet Objets (ticket 6f71bcba)', () => {
  it('vignettes hors relations, recherche combinable avec un type (critère 2)', async () => {
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Prise de commande' })
    expect(names()).toEqual(['Boutique en ligne', 'Commande', 'Paiement en ligne', 'Prise de commande'])
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' }), 'commande')
    expect(names()).toEqual(['Commande', 'Prise de commande'])
    await user.click(screen.getByRole('button', { name: /^Processus de vente/ }))
    expect(names()).toEqual(['Prise de commande'])
  })

  it('marque « importé » : badge sur la vignette, filtre Origine, « Importé par » sur la fiche (ticket 3a6ab906)', async () => {
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Prise de commande' })
    const badge = screen.getByText('importé')
    expect(badge).toHaveAttribute('title', 'Créé par l’import : Applications')
    const user = userEvent.setup()
    await user.selectOptions(screen.getByLabelText('Origine'), 'importes')
    expect(names()).toEqual(['Boutique en ligne'])
    await user.selectOptions(screen.getByLabelText('Origine'), 'main')
    expect(names()).toEqual(['Commande', 'Paiement en ligne', 'Prise de commande'])
  })

  it('tags gouvernés : badges sur la vignette et filtre par tag (ticket 77a27410)', async () => {
    setup('/cartographie/objets', {
      extraObjects: [summary('APP-CRM', 'application', 'Application', 'ApplicationComponent', 'CRM', { tags: ['donnees/personnelles'] })],
    })
    await screen.findByRole('link', { name: 'CRM' })
    expect(screen.getByText('donnees/personnelles', { selector: '.raw-tag' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByLabelText('Tag'), 'donnees/personnelles')
    expect(names()).toEqual(['CRM'])
    await user.selectOptions(screen.getByLabelText('Tag'), '')
    expect(names()).toContain('Commande')
  })

  it('plus de trigramme sur les objets : ni pastille, ni colonne de la liste (ticket cbd86bc0)', async () => {
    window.localStorage.clear()
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Boutique en ligne' })
    expect(document.querySelector('.carto-trigram')).toBeNull()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    const table = await screen.findByRole('table')
    expect(within(table).queryByRole('columnheader', { name: 'Trigramme' })).toBeNull()
    expect(within(table).getByRole('columnheader', { name: 'Clé' })).toBeInTheDocument()
    // La vue choisie est retenue d'un test à l'autre : les suivants attendent les vignettes.
    window.localStorage.clear()
  })

  it('pastille d’un type avec son compteur ; pastille des relations (critère 3)', async () => {
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Prise de commande' })
    const pill = screen.getByRole('button', { name: /^Processus de vente/ })
    expect(pill).toHaveTextContent('Processus de vente 2')
    const user = userEvent.setup()
    await user.click(pill)
    expect(names()).toEqual(['Paiement en ligne', 'Prise de commande'])
    await user.click(screen.getByRole('button', { name: /^Relations/ }))
    expect(names()).toEqual(['Écrit la commande'])
    expect(screen.getByText('4 objets · 1 relation')).toBeInTheDocument()
  })

  it('vue en liste, regroupée par type, triée Z → A ; retrouvée au retour (ticket 4a168989)', async () => {
    window.localStorage.clear()
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Prise de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Liste' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Regrouper' }), 'type')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Trier' }), 'name_desc')
    // Une table par type, types dans l'ordre alphabétique, objets triés Z → A dedans.
    const tables = screen.getAllByRole('table').map((tb) => tb.getAttribute('aria-label'))
    expect(tables).toEqual(['Objets de type Application', 'Objets de type Document métier', 'Objets de type Processus de vente'])
    const vente = screen.getByRole('table', { name: 'Objets de type Processus de vente' })
    expect(within(vente).getAllByRole('link').map((a) => a.textContent)).toEqual(['Prise de commande', 'Paiement en ligne'])
    expect(screen.getByRole('heading', { name: 'Processus de vente · 2' })).toBeInTheDocument()
    // En vrac : un seul tableau.
    await user.selectOptions(screen.getByRole('combobox', { name: 'Regrouper' }), 'none')
    expect(screen.getAllByRole('table')).toHaveLength(1)
    // Les choix sont gardés par le navigateur.
    expect(JSON.parse(window.localStorage.getItem('ossie.carto.objects.view')!)).toEqual({ display: 'list', grouping: 'none', sort: 'name_desc', columns: [], columnsByType: {}, filters: [] })
    window.localStorage.clear()
  })
})

describe('Cartographie — fiche d’un objet (ticket 6f71bcba)', () => {
  it('créer APP-BOUTIQUE de type Application (critère 1)', async () => {
    const calls = setup('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'application')
    await user.type(screen.getByLabelText(/^Clé/), 'APP-NOUVELLE')
    await user.type(screen.getByLabelText(/^Nom/), 'Nouvelle application')
    // Plus de trigramme sur les objets (ticket cbd86bc0) : le type le porte.
    expect(screen.queryByLabelText(/^Trigramme/)).toBeNull()
    // Fiche en lecture d'abord (epic « Property grid ») : un clic ouvre le champ.
    await user.click(await screen.findByRole('button', { name: 'Modifier criticite' }))
    await user.click(screen.getByRole('radio', { name: 'haute' }))
    // La fiche remonte ses erreurs de validation après les données (JSON Forms les
    // transmet avec 10 ms de délai) : « Créer » ne s'active qu'ensuite. Cliqué avant, le
    // clic tombait sur un bouton encore désactivé et rien n'était envoyé (bug d1833e5e).
    const create = screen.getByRole('button', { name: 'Créer' })
    await waitFor(() => expect(create).toBeEnabled())
    await user.click(create)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    // La fiche de l'objet créé s'ouvre.
    expect(await screen.findByRole('heading', { name: 'Fiche APP-NOUVELLE' })).toBeInTheDocument()
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      key: 'APP-NOUVELLE',
      type: 'application',
      name: 'Nouvelle application',
      documentation: '',
      properties: { criticite: 'haute' },
    })
  })

  it('plus de champ trigramme à la création ni sur la fiche ; rien d’envoyé (ticket cbd86bc0)', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.queryByLabelText(/^Trigramme/)).toBeNull()
    await startEditing()
    expect(screen.queryByLabelText(/^Trigramme/)).toBeNull()
    const user = userEvent.setup()
    await user.clear(screen.getByLabelText(/^Nom/))
    await user.type(screen.getByLabelText(/^Nom/), 'Boutique')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).not.toHaveProperty('trigram')
  })

  it('clé prise ou mal formée : refusée à la saisie (critère 4)', async () => {
    setup('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'application')
    await user.type(screen.getByLabelText(/^Nom/), 'X')
    const key = screen.getByLabelText(/^Clé/)
    await user.clear(key)
    await user.type(key, 'APP-BOUTIQUE')
    expect(screen.getByText('Cette clé est déjà prise dans ce type.')).toBeInTheDocument()
    await user.clear(key)
    await user.type(key, 'APP--X')
    expect(screen.getByText(/Majuscules, chiffres et tirets simples seulement/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Créer' })).toBeDisabled()
  })

  it('la clé se calcule depuis le nom, jusqu’à ce qu’on la saisisse (ticket 62a8c315)', async () => {
    setup('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    const name = await screen.findByLabelText(/^Nom/)
    const key = screen.getByLabelText(/^Clé/)
    await user.type(name, 'Été / Hiver')
    expect(key).toHaveValue('ETE-HIVER')
    // Déjà prise dans le type choisi : suffixe ; libre dans un autre type (ticket 421832ee).
    await user.clear(name)
    await user.type(name, 'App boutique')
    expect(key).toHaveValue('APP-BOUTIQUE')
    await user.selectOptions(screen.getByLabelText(/Type d’objet/), 'application')
    expect(key).toHaveValue('APP-BOUTIQUE-2')
    // Ni lettre ni chiffre : clé vide, à saisir.
    await user.clear(name)
    await user.type(name, '???')
    expect(key).toHaveValue('')
    expect(screen.getByText(/Clé requise/)).toBeInTheDocument()
    // Saisie à la main : le nom ne la change plus.
    await user.type(key, 'APP-MAIN')
    await user.type(name, ' Shop Backend')
    expect(key).toHaveValue('APP-MAIN')
  })

  it('la clé proposée suit la règle unique des slugs (bug e5f34151)', async () => {
    setup('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    const name = await screen.findByLabelText(/^Nom/)
    const key = screen.getByLabelText(/^Clé/)
    await user.type(name, 'Cœur de métier')
    expect(key).toHaveValue('COEUR-DE-METIER')
    await user.clear(name)
    await user.type(name, 'Main d’œuvre')
    expect(key).toHaveValue('MAIN-D-OEUVRE')
    // Aucun caractère exploitable : clé vide, à saisir.
    await user.clear(name)
    await user.type(name, '’’')
    expect(key).toHaveValue('')
  })

  it('propriété obligatoire vide : affichée, enregistrement refusé avec la propriété (critère 5)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { responsable: 'Équipe' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    // Message sous la propriété (validation du schéma du type, epic « Property grid »).
    const row = screen.getByRole('button', { name: 'Modifier criticite' }).closest('.pg-row')
    await waitFor(() => expect(row).toHaveTextContent('requis'))
    expect(screen.getByRole('alert')).toHaveTextContent('À renseigner avant d’enregistrer : criticite.')
    const user = userEvent.setup()
    await user.clear(screen.getByLabelText(/^Nom/))
    await user.type(screen.getByLabelText(/^Nom/), 'Boutique')
    expect(screen.getByText('1 modification · 1 erreur')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('7 propriétés, 3 renseignées : 3 champs, 4 repliées ; « + Renseigner » (critère 6)', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', { app: { criticite: 'haute', version: 'v2', protocole: 'REST' } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    for (const shown of ['criticite', 'version', 'protocole']) {
      expect(screen.getByRole('button', { name: `Modifier ${shown}` })).toBeInTheDocument()
    }
    expect(screen.queryByRole('button', { name: 'Modifier responsable' })).not.toBeInTheDocument()
    expect(screen.getByText('4 propriétés non renseignées')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: '+ Renseigner une propriété' }), 'responsable')
    await user.click(screen.getByRole('button', { name: 'Modifier responsable' }))
    const field = screen.getByRole('textbox', { name: 'responsable' })
    expect(screen.getByText('3 propriétés non renseignées')).toBeInTheDocument()
    // Enregistrée vide, elle repasse dans la zone repliée.
    await user.type(field, 'x')
    await user.clear(field)
    await user.keyboard('{Enter}')
    await user.clear(screen.getByLabelText(/^Nom/))
    await user.type(screen.getByLabelText(/^Nom/), 'Boutique')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    await screen.findByRole('heading', { name: 'Boutique' })
    expect(screen.queryByRole('button', { name: 'Modifier responsable' })).not.toBeInTheDocument()
    expect(screen.getByText('4 propriétés non renseignées')).toBeInTheDocument()
  })

  it('documentation avec une liste à puces relue identique (critère 7)', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const user = userEvent.setup()
    // Rédigée dans le champ (Gael, 07/12/2026), plus dans une fenêtre.
    const editor = await screen.findByLabelText('éditeur Documentation')
    const markdown = 'Étapes :\n\n- contrôle du stock ;\n- envoi du courriel.\n'
    await user.clear(editor)
    await user.click(editor)
    await user.paste(markdown)
    expect(screen.getByText('● modifiée')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).documentation).toBe(markdown)
  })

  it('relations en lecture seule : le groupe déplie, la baguette ouvre le panneau de règle, la ligne ouvre la relation (critère 8 ; ticket 12892431 ; ticket 4cf88d94)', async () => {
    const calls = setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    const row = await screen.findByRole('button', { name: 'Accès vers Commande : 1 relation' })
    expect(within(row).getByText('écriture')).toBeInTheDocument()
    expect(within(row).queryByRole('textbox')).not.toBeInTheDocument()
    const pickUser = userEvent.setup()
    await pickUser.click(row)
    await pickUser.click(screen.getByRole('button', { name: 'Règle de la relation vers Écrit la commande' }))
    const panel = await screen.findByRole('complementary', { name: 'Règle : Accès → Commande' })
    // Les liens vers l'objet cible et la relation sont repris dans le panneau.
    expect(within(panel).getByRole('link', { name: 'Ouvrir Commande' })).toHaveAttribute('href', '/cartographie/objets/document-metier/OBJ-COMMANDE')
    // La règle du couple est montrée comme héritée ; on pose une règle propre sur « acces ».
    expect(await within(panel).findByText(/celle du couple de types s’applique : \$\.source\.nom/)).toBeInTheDocument()
    await pickUser.click(within(panel).getByRole('checkbox', { name: 'Calculer acces' }))
    await pickUser.type(await within(panel).findByRole('textbox', { name: 'Template JSLT de acces' }), '"Read"')
    await pickUser.click(within(panel).getByRole('button', { name: 'Enregistrer la règle' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/calculs'))).toBe(true))
    const put = JSON.parse(calls.find((c) => c.method === 'PUT' && c.path.endsWith('/calculs'))!.body!)
    expect(put.computed).toEqual([{ property: 'acces', template: '"Read"', mode: 'chaque_enregistrement' }])
    await pickUser.click(within(panel).getByRole('button', { name: 'Fermer' }))
    // Un clic n'importe où sur la ligne ouvre la relation.
    const user = userEvent.setup()
    await user.click(screen.getByText('Écrit la commande', { selector: '.carto-relation-element-name' }))
    expect(await screen.findByRole('heading', { name: 'Fiche REL-ECRIT-COMMANDE' })).toBeInTheDocument()
  })

  it('le survol d’une relation montre sa description, sans ouvrir la relation (ticket 710c0d8c ; ticket 4cf88d94)', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Accès vers Commande : 1 relation' }))
    const line = screen.getByRole('button', { name: 'Ouvrir la relation Écrit la commande' })
    expect(screen.queryByRole('tooltip')).toBeNull()
    await user.hover(line)
    // La description de la relation, pas celle de l'objet lié (correction de Gael du 30/11) ;
    // le nom, déjà lu en entier sur la ligne, n'est pas répété (Gael, 15/12/2026).
    const tip = screen.getByRole('tooltip')
    expect(line).toHaveAttribute('aria-describedby', tip.id)
    expect(tip).toHaveTextContent(/^Flux \*\*d’écriture\*\*$/)
    expect(screen.queryByRole('heading', { name: 'Fiche REL-ECRIT-COMMANDE' })).not.toBeInTheDocument()
    await user.unhover(line)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('un diagramme par type de relation : clic sur une boîte ou une flèche, double-clic ouvre la fiche (ticket 7f35a574)', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Diagramme Accès · 1' }))
    const dialog = await screen.findByRole('dialog', { name: 'Relations « Accès » de Prise de commande' })
    // Au départ, le panneau de droite montre l'objet courant.
    expect(within(dialog).getByRole('complementary', { name: 'Description de Prise de commande' })).toBeInTheDocument()
    // Un clic sur une boîte : la description de l'objet.
    await user.click(within(dialog).getByRole('button', { name: 'Afficher Commande' }))
    const side = within(dialog).getByRole('complementary', { name: 'Description de Commande' })
    expect(await within(side).findByRole('textbox', { name: 'éditeur Description de Commande' })).toHaveValue('**Pièce** de vente')
    expect(within(side).getByRole('link', { name: 'Ouvrir la fiche' })).toHaveAttribute('href', '/cartographie/objets/document-metier/OBJ-COMMANDE')
    // Un clic sur la flèche : la description de la relation.
    const edge = within(dialog).getByRole('button', { name: 'Afficher la relation Écrit la commande' })
    expect(edge).toHaveTextContent('Écrit la commande')
    await user.click(edge)
    const relSide = within(dialog).getByRole('complementary', { name: 'Description de Écrit la commande' })
    expect(within(relSide).getByText('Prise de commande → Commande')).toBeInTheDocument()
    expect(await within(relSide).findByRole('textbox', { name: 'éditeur Description de Écrit la commande' })).toHaveValue('Flux **d’écriture**')
    // Échap ferme ; rouvert, un double-clic sur la flèche ouvre la fiche de la relation.
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Diagramme Accès · 1' }))
    await user.dblClick(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Afficher la relation Écrit la commande' }))
    expect(await screen.findByRole('heading', { name: 'Fiche REL-ECRIT-COMMANDE' })).toBeInTheDocument()
  })

  describe('ouverte depuis un thème (epic « Thèmes », ticket 628de858)', () => {
    const FROM_THEME = '/cartographie/objets/nouveau?theme=parcours-client&retour=%2Fthemes%2Fparcours-client'
    const REFERENCES = `${THEMES}parcours-client/references`
    const fill = async () => {
      const user = userEvent.setup()
      await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'application')
      await user.type(screen.getByLabelText(/^Clé/), 'APP-NOUVELLE')
      await user.type(screen.getByLabelText(/^Nom/), 'Nouvelle application')
      // La propriété obligatoire du type, sans quoi l'enregistrement est refusé à l'écran.
      await user.click(await screen.findByRole('button', { name: 'Modifier criticite' }))
      await user.click(screen.getByRole('radio', { name: 'haute' }))
      // La fiche est complète : « Créer » s'active. On l'attend avant de cliquer.
      await waitFor(() => expect(screen.getByRole('button', { name: 'Créer' })).toBeEnabled())
      return user
    }
    const posts = (calls: Call[]) => calls.filter((c) => c.method === 'POST').map((c) => c.path)
    // Deux écritures à la suite, puis un changement d'écran : plus long qu'une étape
    // ordinaire quand toute la suite tourne en parallèle.
    const SLOW = { timeout: 3000 }

    it('l’objet est créé à sa place, ajouté au thème, et l’on revient au thème (critère 1)', async () => {
      const calls = setup(FROM_THEME)
      // L'écran dit ce qui va se passer.
      expect(await screen.findByText(/sera ajouté au thème « Parcours client »/)).toBeInTheDocument()
      const user = await fill()
      await user.click(screen.getByRole('button', { name: 'Créer' }))
      // D'abord l'objet, à son emplacement habituel ; ensuite seulement sa référence.
      await waitFor(() => expect(posts(calls)).toEqual([`${BASE}/objets`, REFERENCES]), SLOW)
      expect(await screen.findByText('thème parcours-client', {}, SLOW)).toBeInTheDocument()
      expect(JSON.parse(calls.find((c) => c.path === REFERENCES)!.body!)).toEqual({
        references: [{ type: 'carto_objet', id: 'application/APP-NOUVELLE' }],
      })
    })

    it('Annuler ne crée ni objet ni référence, et ramène au thème (critère 3)', async () => {
      const calls = setup(FROM_THEME)
      const user = await fill()
      await user.click(screen.getByRole('button', { name: 'Annuler' }))
      expect(await screen.findByText('thème parcours-client')).toBeInTheDocument()
      expect(posts(calls)).toEqual([])
    })

    it('l’enregistrement refusé : aucune référence n’est ajoutée au thème (critère 4)', async () => {
      const calls = setup(FROM_THEME, { refuse: 'objet' })
      const user = await fill()
      await user.click(screen.getByRole('button', { name: 'Créer' }))
      await waitFor(() => expect(posts(calls)).toEqual([`${BASE}/objets`]))
      // On reste sur l'écran de création, avec ce qui a été saisi.
      expect(screen.getByLabelText(/^Clé/)).toHaveValue('APP-NOUVELLE')
      expect(screen.queryByText('thème parcours-client')).not.toBeInTheDocument()
      expect(posts(calls)).toEqual([`${BASE}/objets`])
    })

    it('l’objet est créé mais le thème refuse sa référence : sa fiche s’ouvre et le dit', async () => {
      const calls = setup(FROM_THEME, { refuse: 'theme' })
      const user = await fill()
      await user.click(screen.getByRole('button', { name: 'Créer' }))
      // Deux écritures puis la lecture de la fiche : chaque étape est attendue à part.
      await waitFor(() => expect(posts(calls)).toEqual([`${BASE}/objets`, REFERENCES]), SLOW)
      expect(await screen.findByRole('heading', { name: 'Fiche APP-NOUVELLE' }, SLOW)).toBeInTheDocument()
      expect(screen.getByRole('alert')).toHaveTextContent('n’a pas pu être ajouté au thème « Parcours client »')
      expect(posts(calls)).toEqual([`${BASE}/objets`, REFERENCES])
      // Le retour ramène au thème, d'où l'objet s'ajoute avec « Ajouter ».
      await user.click(screen.getByRole('link', { name: '← Thèmes' }))
      expect(await screen.findByText('thème parcours-client')).toBeInTheDocument()
    })

    it('hors d’un thème, rien ne change : pas de mention, pas de référence', async () => {
      const calls = setup('/cartographie/objets/nouveau')
      const user = await fill()
      expect(screen.queryByText(/sera ajouté au thème/)).not.toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Créer' }))
      expect(await screen.findByRole('heading', { name: 'Fiche APP-NOUVELLE' })).toBeInTheDocument()
      expect(posts(calls)).toEqual([`${BASE}/objets`])
    })
  })

  it('« Retour aux objets » ramène à la liste avec son filtre et sa recherche (bug 76a4d061)', async () => {
    setup('/cartographie/objets')
    await screen.findByRole('link', { name: 'Prise de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /^Processus de vente/ }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' }), 'prise')
    expect(names()).toEqual(['Prise de commande'])
    await user.click(screen.getByRole('link', { name: 'Prise de commande' }))
    await user.click(await screen.findByRole('link', { name: '← Retour aux objets' }))
    await screen.findByRole('searchbox', { name: 'Rechercher par nom ou par clé…' })
    expect(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' })).toHaveValue('prise')
    expect(names()).toEqual(['Prise de commande'])
    window.sessionStorage.clear()
  })

  it('supprimer : refusé si utilisé (relation nommée), sinon le fichier disparaît (critère 9)', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    await screen.findByRole('heading', { name: 'Prise de commande' })
    expect(screen.getByRole('button', { name: 'Supprimer' })).toBeDisabled()
    // Dernier bloc de la colonne, replié : la phrase se lit, la liste se déplie (Gael, 13/12/2026).
    const note = screen.getByRole('note')
    expect(note.tagName).toBe('DETAILS')
    expect(note).not.toHaveAttribute('open')
    expect(note.querySelector('summary')).toHaveTextContent('Suppression impossible : l’objet est utilisé par 1 relation')
    expect(note).toHaveTextContent('REL-ECRIT-COMMANDE')
    expect(note.nextElementSibling).toBeNull()
  })

  it('retenu par un modèle : le modèle est nommé, la suppression est refusée (ticket 5a05c7bb, critère 4)', async () => {
    setup('/cartographie/objets/processus-de-vente/OBJ-RETENU')
    await screen.findByRole('heading', { name: 'Objet retenu' })
    expect(screen.getByRole('button', { name: 'Supprimer' })).toBeDisabled()
    openReferences()
    const section = screen.getByRole('region', { name: 'Modèles' })
    expect(within(section).getByRole('link', { name: 'Boutique — vue applicative' })).toHaveAttribute('href', '/cartographie/modeles/boutique?objet=OBJ-RETENU')
    expect(within(section).getByRole('note')).toHaveTextContent('Retenu par le modèle Boutique — vue applicative')
  })

  it('onglets de la fiche (15/12/2026) : « Propriétés » d’abord, « Références » compte et range modèles et contrats possédés', async () => {
    const calls = setup('/cartographie/objets/processus-de-vente/OBJ-RETENU', {
      capabilities: ['cartographie:read', 'cartographie:write', 'contrats:read'],
    })
    await screen.findByRole('heading', { name: 'Objet retenu' })
    expect(screen.getByRole('tab', { name: 'Propriétés' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel', { name: 'Propriétés' })).toBeInTheDocument()
    // Les modèles ne sont plus dans la colonne de droite : dans l'onglet seulement.
    expect(screen.queryByRole('region', { name: 'Modèles' })).not.toBeInTheDocument()
    // Un modèle, un processus BPMN qui le détaille et un contrat possédé : trois références.
    const references = await screen.findByRole('tab', { name: 'Références · 3' })
    expect(calls.some((c) => c.path === '/api/spaces/s1/branches/b1/contrats/proprietaire?ref=processus-de-vente%2FOBJ-RETENU')).toBe(true)
    fireEvent.click(references)
    expect(references).toHaveAttribute('aria-selected', 'true')
    const panel = screen.getByRole('tabpanel', { name: 'Références' })
    expect(within(panel).getByRole('region', { name: 'Modèles' })).toBeInTheDocument()
    expect(within(panel).getByRole('region', { name: 'Détail BPMN' })).toBeInTheDocument()
    const contracts = within(panel).getByRole('region', { name: 'Contrats dont il est propriétaire' })
    expect(within(contracts).getByRole('link', { name: 'API Commandes' })).toHaveAttribute('href', '/contrats/CTR-COMMANDES')
    expect(contracts).toHaveTextContent('API Commandes · OpenAPI · Ventes')
    // Les propriétés et l'historique restent dans le premier onglet.
    expect(screen.queryByRole('tabpanel', { name: 'Propriétés' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'Propriétés' }))
    expect(screen.queryByRole('region', { name: 'Contrats dont il est propriétaire' })).not.toBeInTheDocument()
  })

  it('les modèles et les séquences montrent leur description à côté du nom, sans texte de remplacement (ticket 10c96fa1)', async () => {
    setup('/cartographie/objets/processus-de-vente/OBJ-DECRIT?onglet=references')
    await screen.findByRole('heading', { name: 'Objet décrit' })
    const models = screen.getByRole('region', { name: 'Modèles' })
    const [withDescription, without] = within(models).getAllByRole('listitem')
    expect(withDescription).toHaveTextContent('Boutique — vue applicative')
    expect(withDescription).toHaveTextContent('Ce que la boutique expose.')
    expect(within(withDescription).getByText('Ce que la boutique expose.')).toHaveAttribute('title', 'Ce que la boutique expose.')
    expect(without.textContent).toBe('Caisse')
    // Le message de refus de suppression reste fait des noms seuls.
    expect(models).toHaveTextContent('Boutique — vue applicative, Caisse')
    const sequences = screen.getByRole('region', { name: 'Séquences liées' })
    const [first, second] = within(sequences).getAllByRole('listitem')
    // Texte brut : aucun HTML interprété.
    expect(within(first).getByText('Le parcours d’achat <b>complet</b>.')).toBeInTheDocument()
    expect(first.querySelector('b')).toBeNull()
    expect(second.textContent).toBe('Retour')
  })

  it('séquences, processus et décisions qui le détaillent : la description à côté du nom, rien sans elle (ticket 000d3a27)', async () => {
    setup('/cartographie/objets/processus-de-vente/OBJ-DETAILS?onglet=references')
    await screen.findByRole('heading', { name: 'Objet détaillé' })
    const rows = async (section: string, described: string) => {
      const region = screen.getByRole('region', { name: section })
      await within(region).findByRole('link', { name: described })
      return within(region).getAllByRole('listitem')
    }
    const [sequence, bareSequence] = await rows('Détail séquence', 'Passage en caisse')
    // Texte brut, coupé sur deux lignes, le texte complet au survol.
    expect(within(sequence).getByText('Le passage en caisse <i>complet</i>.')).toHaveAttribute('title', 'Le passage en caisse <i>complet</i>.')
    expect(sequence.querySelector('i')).toBeNull()
    expect(bareSequence.textContent).toBe('Retour SEQ-NUE')
    const [process, bareProcess] = await rows('Détail BPMN', 'Prise de commande (BPMN)')
    expect(process).toHaveTextContent('La commande au comptoir.')
    expect(bareProcess.textContent).toBe('Retour article PRC-RETOUR')
    const [decision, bareDecision] = await rows('Détail DMN', 'Remise fidélité')
    expect(decision).toHaveTextContent('Dix pour cent aux lecteurs fidèles.')
    expect(bareDecision.textContent).toBe('Frais de port DMN-NUE')
  })

  it('« Références » ouvert par l’adresse (retour d’un modèle) ; « Modifier l’objet » revient aux propriétés', async () => {
    setup('/cartographie/objets/processus-de-vente/OBJ-RETENU?onglet=references')
    await screen.findByRole('heading', { name: 'Objet retenu' })
    expect(screen.getByRole('tab', { name: /^Références/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Modèles' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Modifier l’objet' }))
    expect(await screen.findByRole('tab', { name: 'Propriétés' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('region', { name: 'Modèles' })).not.toBeInTheDocument()
  })

  it('sans « Contrats : lire » : aucun contrat demandé ; sans référence, l’onglet le dit', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    fireEvent.click(screen.getByRole('tab', { name: 'Références · 0' }))
    expect(
      screen.getByText('Aucune séquence, aucun modèle, processus, décision ni contrat ne référence cet objet.'),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/contrats/'))).toBe(false)
  })

  it('supprimer un objet non utilisé', async () => {
    const calls = setup('/cartographie/objets/processus-de-vente/PRC-PAIEMENT')
    await screen.findByRole('heading', { name: 'Paiement en ligne' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    expect(await screen.findByRole('link', { name: 'Prise de commande' })).toBeInTheDocument()
  })

  it('la description d’une propriété s’affiche sous son champ', async () => {
    const schema = { ...APP_SCHEMA, properties: { ...APP_SCHEMA.properties, criticite: { type: 'string', enum: ['haute', 'basse'], description: 'Impact d’une panne sur les ventes' } } }
    setup('/cartographie/objets/application/APP-BOUTIQUE', { schema })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    // En lecture, l'icône ⓘ à côté du nom (ticket 77e13556) ; champ ouvert, sous lui.
    expect(screen.getByRole('button', { name: 'Aide : criticite' })).toHaveAccessibleDescription('Impact d’une panne sur les ventes')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier criticite' }))
    expect(screen.getByText('Impact d’une panne sur les ventes', { selector: '.pg-hint' })).toBeInTheDocument()
  })

  it('un tableau d’objets se déplie sur place, ses éléments en retrait', async () => {
    const schema = {
      type: 'object',
      additionalProperties: false,
      properties: {
        serveurs: {
          type: 'array',
          items: {
            type: 'object',
            properties: { nom: { type: 'string' }, ports: { type: 'array', items: { type: 'integer' }, description: 'Ports ouverts' } },
          },
        },
      },
    }
    setup('/cartographie/objets/application/APP-BOUTIQUE', { schema, app: { serveurs: [{ nom: 'web', ports: [80, 443] }] } })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const user = userEvent.setup()
    // Replié avec son nombre d'éléments (epic « Property grid ») ; déplié en retrait.
    await user.click(screen.getByRole('button', { name: /1 élément/ }))
    expect(screen.getByRole('button', { name: 'Modifier nom' })).toHaveTextContent('web')
    const ports = screen.getByRole('button', { name: 'Modifier ports' })
    expect(ports).toHaveTextContent('80')
    expect(ports).toHaveTextContent('443')
    expect(screen.getByRole('button', { name: 'Aide : ports' })).toHaveAccessibleDescription('Ports ouverts')
  })

  it('processus métier : ses BPMN listés, avec leur lien (ticket 7e061c3e)', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    await screen.findByRole('heading', { name: 'Prise de commande' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail BPMN' })
    expect(await within(section).findByRole('link', { name: 'Prise de commande (BPMN)' })).toHaveAttribute(
      'href',
      '/cartographie/processus/PRC-PRISE-COMMANDE-DETAIL',
    )
  })

  it('plusieurs BPMN : un processus métier qui en a déjà un peut en créer ou en rattacher un autre (Gael, 02/12)', async () => {
    const calls = setup('/cartographie/objets/processus-de-vente/PRC-PRISE-COMMANDE')
    await screen.findByRole('heading', { name: 'Prise de commande' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail BPMN' })
    await within(section).findByRole('link', { name: 'Prise de commande (BPMN)' })
    expect(within(section).getByRole('button', { name: '+ Nouveau' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Rattacher un existant…' }))
    const choice = within(section).getByRole('combobox', { name: 'Document à rattacher' })
    // Le BPMN déjà rattaché n'est pas reproposé.
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choisir un document…', 'Retour article (PRC-RETOUR)'])
    await user.selectOptions(choice, 'PRC-RETOUR')
    await user.click(within(section).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/processus/PRC-RETOUR/rattacher`)).toBe(true))
    const sent = calls.find((c) => c.path === `${BASE}/processus/PRC-RETOUR/rattacher`)
    expect(JSON.parse(String(sent?.body))).toEqual({ detail_of: 'processus-de-vente/PRC-PRISE-COMMANDE' })
  })

  it('la section de détail suit x-details : « Détail DMN », pas de BPMN (tickets 2b16e67b, c5a78542)', async () => {
    setup('/cartographie/objets/processus-de-vente/DEC-REMISE', {
      extraObjects: [summary('DEC-REMISE', 'processus-de-vente', 'Processus de vente', 'BusinessProcess', 'Remise client', { details: ['dmn'] })],
    })
    await screen.findByRole('heading', { name: 'Remise client' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail DMN' })
    expect(screen.queryByRole('region', { name: 'Détail BPMN' })).not.toBeInTheDocument()
    // Pas encore de décision : « Créer le détail DMN », objet détaillé déjà choisi.
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: '+ Nouveau' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle décision' })
    expect(within(dialog).getByLabelText('Objet détaillé')).toHaveTextContent('(DEC-REMISE)')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('DMN-REMISE-CLIENT')
  })

  it('la section de détail suit x-details : « Détail séquence » pour une interaction (ticket 53812186)', async () => {
    setup('/cartographie/objets/processus-de-vente/INT-COMMANDE', {
      extraObjects: [summary('INT-COMMANDE', 'processus-de-vente', 'Processus de vente', 'ApplicationInteraction', 'Passage de commande', { details: ['sequence'] })],
    })
    await screen.findByRole('heading', { name: 'Passage de commande' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail séquence' })
    expect(screen.queryByRole('region', { name: 'Détail BPMN' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Détail DMN' })).not.toBeInTheDocument()
    // Pas encore de séquence : « Créer le détail séquence », objet détaillé déjà choisi.
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: '+ Nouveau' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    expect(within(dialog).getByLabelText('Objet détaillé')).toHaveTextContent('(INT-COMMANDE)')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-PASSAGE-DE-COMMANDE')
  })

  it('un type qui accepte BPMN et DMN : la fiche montre « Détail BPMN » et « Détail DMN » (ticket 2e089666, critère 1)', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-DOUBLE', {
      extraObjects: [summary('PRC-DOUBLE', 'processus-de-vente', 'Processus de vente', 'BusinessProcess', 'Vente détaillée', { details: ['bpmn', 'dmn'] })],
    })
    await screen.findByRole('heading', { name: 'Vente détaillée' })
    openReferences()
    const bpmn = screen.getByRole('region', { name: 'Détail BPMN' })
    expect(await within(bpmn).findByRole('link', { name: 'BPMN-VENTE' })).toHaveAttribute('href', '/cartographie/processus/BPMN-VENTE')
    const dmn = screen.getByRole('region', { name: 'Détail DMN' })
    expect(await within(dmn).findByRole('link', { name: 'DMN-VENTE' })).toHaveAttribute('href', '/cartographie/decisions/DMN-VENTE')
    expect(screen.queryByRole('region', { name: 'Détail séquence' })).not.toBeInTheDocument()
  })

  it('une séquence existe : listée, avec son lien', async () => {
    setup('/cartographie/objets/processus-de-vente/INT-DETAILLEE')
    await screen.findByRole('heading', { name: 'Commande détaillée' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail séquence' })
    expect(await within(section).findByRole('link', { name: 'SEQ-COMMANDE' })).toHaveAttribute(
      'href',
      '/cartographie/sequences/SEQ-COMMANDE',
    )
  })

  it('les séquences dont le diagramme cite l’objet : section distincte du détail, avec un lien (ticket d5c307a2, critère 7)', async () => {
    setup('/cartographie/objets/processus-de-vente/INT-DETAILLEE')
    await screen.findByRole('heading', { name: 'Commande détaillée' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Séquences liées' })
    expect(within(section).getByRole('link', { name: 'Parcours client' })).toHaveAttribute(
      'href',
      '/cartographie/sequences/SEQ-PARCOURS',
    )
    // La séquence qui détaille l'objet sans le citer n'y est pas.
    expect(within(section).queryByRole('link', { name: 'SEQ-COMMANDE' })).not.toBeInTheDocument()
    expect(within(section).getAllByRole('link')).toHaveLength(1)
  })

  it('les définitions qui citent l’objet, avec `definitions:read` seulement (ticket 8b25f7c6)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { capabilities: ['cartographie:read', 'definitions:read'] })
    const section = await screen.findByRole('region', { name: 'Définitions' })
    expect(within(section).getByRole('link', { name: 'Client actif' })).toHaveAttribute('href', '/definitions/client-actif')
    vi.unstubAllGlobals()
    cleanup()
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', { capabilities: ['cartographie:read'] })
    await screen.findByRole('region', { name: 'Fichier' })
    expect(screen.queryByRole('region', { name: 'Définitions' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/definitions'))).toBe(false)
  })

  it('aucune séquence ne cite l’objet : pas de section « Séquences liées »', async () => {
    setup('/cartographie/objets/processus-de-vente/INT-COMMANDE')
    await screen.findByRole('heading', { name: 'Passage de commande' })
    openReferences()
    expect(screen.queryByRole('region', { name: 'Séquences liées' })).not.toBeInTheDocument()
  })

  it('« Détail séquence » en lecture : « Aucun détail séquence. », pas de création', async () => {
    setup('/cartographie/objets/processus-de-vente/INT-COMMANDE', { capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Passage de commande' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail séquence' })
    expect(within(section).getByText('Aucun détail séquence.')).toBeInTheDocument()
    expect(within(section).queryByRole('button')).not.toBeInTheDocument()
  })

  it('une décision existe : listée, avec son lien (ticket c5a78542, critère 3)', async () => {
    setup('/cartographie/objets/processus-de-vente/DEC-DETAILLEE')
    await screen.findByRole('heading', { name: 'Remise détaillée' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail DMN' })
    expect(await within(section).findByRole('link', { name: 'DMN-REMISE' })).toHaveAttribute(
      'href',
      '/cartographie/decisions/DMN-REMISE',
    )
  })

  it('« + Nouveau » propose le processus métier déjà choisi', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PAIEMENT')
    await screen.findByRole('heading', { name: 'Paiement en ligne' })
    const user = userEvent.setup()
    openReferences()
    await user.click(within(screen.getByRole('region', { name: 'Détail BPMN' })).getByRole('button', { name: '+ Nouveau' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau processus' })
    expect(within(dialog).getByLabelText('Détail du processus métier')).toHaveTextContent('(PRC-PAIEMENT)')
  })

  it('en lecture : « Aucun détail BPMN. », pas de création', async () => {
    setup('/cartographie/objets/processus-de-vente/PRC-PAIEMENT', { capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Paiement en ligne' })
    openReferences()
    const section = screen.getByRole('region', { name: 'Détail BPMN' })
    expect(within(section).getByText('Aucun détail BPMN.')).toBeInTheDocument()
    expect(within(section).queryByRole('button')).not.toBeInTheDocument()
  })

  it('une application n’a pas de section « Détail BPMN »', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    openReferences()
    expect(screen.queryByRole('region', { name: 'Détail BPMN' })).not.toBeInTheDocument()
  })

  it('sans le droit de modifier : fiche visible, rien de modifiable (critère 10)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    for (const name of ['Enregistrer', 'Supprimer', 'Agrandir']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.getByLabelText(/^Nom/)).toHaveAttribute('readonly')
    // Ticket dc564209 : sans le droit de modifier, le lien vers la page du type reste.
    expect(screen.getByRole('link', { name: 'Modifier le type ↗' })).toBeInTheDocument()
  })

  it('« Ajouter dans un thème » dans l’en-tête de la fiche, même sans le droit de modifier l’objet (ticket c3b4d25d)', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE', {
      capabilities: ['cartographie:read', 'themes:write'],
    })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Ajouter dans un thème' }))
    expect(await screen.findByRole('dialog', { name: 'Ajouter « Boutique en ligne » dans un thème' })).toBeInTheDocument()
    // La fenêtre s'ouvre sur l'objet : son type et sa clé.
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.path === '/api/spaces/s1/branches/b1/themes/-/appartenances?type=carto_objet&id=application%2FAPP-BOUTIQUE',
        ),
      ).toBe(true),
    )
    // Toujours rien pour modifier l'objet.
    expect(screen.queryByRole('button', { name: 'Modifier l’objet' })).not.toBeInTheDocument()
  })

  it('critère 4 (ticket c3b4d25d) : sans droit d’écriture sur les thèmes, la fiche n’a pas « Ajouter dans un thème »', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', {
      capabilities: ['cartographie:read', 'cartographie:write', 'themes:read'],
    })
    await screen.findByRole('button', { name: 'Modifier l’objet' })
    expect(screen.queryByRole('button', { name: 'Ajouter dans un thème' })).not.toBeInTheDocument()
  })

  it('« Ajouter dans un thème » est à côté de « Modifier l’objet », et s’efface pendant l’édition (ticket c3b4d25d)', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', {
      capabilities: ['cartographie:read', 'cartographie:write', 'themes:write'],
    })
    const user = userEvent.setup()
    expect(await screen.findByRole('button', { name: 'Ajouter dans un thème' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier l’objet' }))
    expect(screen.queryByRole('button', { name: 'Ajouter dans un thème' })).not.toBeInTheDocument()
  })
})

// --- Epic « Property grid » (ticket 83c2cf15) : fiche en lecture d'abord, JSON Forms -------

const SHEET_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['type_d_application'],
  properties: {
    type_d_application: { type: 'string', enum: ['web', 'mobile', 'batch'] },
    technologie: {
      type: 'string',
      enum: ['java', 'dotnet', 'python', 'go', 'node', 'php', 'ruby', 'rust', 'cobol', 'scala', 'kotlin', 'swift'],
    },
    criticite: { type: 'integer', minimum: 1, maximum: 5 },
    perimetres: { type: 'array', items: { type: 'string' } },
    statut_archive: { type: 'boolean' },
    couleur: { type: 'string', format: 'color' },
  },
}
const SHEET_VALUES = {
  type_d_application: 'web',
  technologie: 'java',
  criticite: 4,
  perimetres: ['France'],
  statut_archive: false,
  couleur: '#2f7d4f',
}
const SHEET_CATEGORIES = {
  categories: [
    { slug: 'metier', label: 'Métier' },
    { slug: 'technique', label: 'Technique' },
  ],
  properties: { criticite: 'metier', perimetres: 'metier', technologie: 'technique', type_d_application: 'technique' },
}

describe('Cartographie — fiche en lecture d’abord (epic « Property grid », ticket 83c2cf15)', () => {
  const open = (options: Parameters<typeof setup>[1] = {}) =>
    setup('/cartographie/objets/application/APP-BOUTIQUE', {
      schema: SHEET_SCHEMA,
      app: SHEET_VALUES,
      categories: SHEET_CATEGORIES,
      ...options,
    })

  it('sections dans l’ordre des catégories, « Sans catégorie » en dernier, pastille de couleur (critères 1 et 2)', async () => {
    open()
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const sheet = await screen.findByRole('group', { name: 'Propriétés · Application' })
    await waitFor(() =>
      expect(within(sheet).getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
        'Métier',
        'Technique',
        'Sans catégorie',
      ]),
    )
    expect(within(within(sheet).getByRole('region', { name: 'Sans catégorie' })).getByRole('button', { name: 'Modifier statut_archive' })).toHaveTextContent('Non')
    expect(document.querySelector('.page-title .pg-object-color')).toHaveStyle({ background: '#2f7d4f' })
    expect(within(sheet).queryByRole('textbox')).toBeNull()
  })

  it('un type sans catégorie : une seule liste, sans erreur (critère 2)', async () => {
    open({ categories: { categories: [], properties: {} } })
    const sheet = await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    expect(within(sheet).queryAllByRole('region')).toEqual([])
    expect(within(sheet).getByRole('button', { name: 'Modifier criticite' })).toHaveTextContent('4 / 5')
  })

  it('contrôle déduit du schéma pour chaque propriété (critère 3)', async () => {
    open()
    await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier type_d_application' }))
    expect(screen.getByRole('radiogroup', { name: 'type_d_application' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Modifier technologie' }))
    expect(screen.getByRole('combobox', { name: 'technologie' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    expect(screen.getByRole('radiogroup', { name: 'criticite' })).toHaveTextContent('4 / 5')
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Modifier perimetres' }))
    expect(screen.getByRole('textbox', { name: 'Ajouter à perimetres' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Modifier statut_archive' }))
    expect(screen.getByRole('switch', { name: 'statut_archive' })).toBeInTheDocument()
  })

  it('deux modifications : deux traits, compteur ; Annuler les retire ; Enregistrer écrit comme avant (critères 4 et 6)', async () => {
    const calls = open()
    await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier type_d_application' }))
    await user.click(screen.getByRole('radio', { name: 'mobile' }))
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    await user.click(screen.getByRole('radio', { name: '2' }))
    await waitFor(() => expect(screen.getByText('2 modifications')).toBeInTheDocument())
    expect(document.querySelectorAll('.pg-row.modified')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    await waitFor(() => expect(document.querySelectorAll('.pg-row.modified')).toHaveLength(0))
    expect(screen.queryByText(/modifications?$/)).toBeNull()
    // Annuler repasse la fiche en lecture (ticket dc564209) : on la rouvre en édition.
    await startEditing()
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    await user.click(screen.getByRole('radio', { name: '5' }))
    await waitFor(() => expect(screen.getByText('1 modification')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).properties).toEqual({ ...SHEET_VALUES, criticite: 5 })
  })

  it('obligatoire vidée : message sous le champ, compteur d’erreur, Enregistrer refusé (critère 5)', async () => {
    open({ app: { ...SHEET_VALUES, type_d_application: undefined } })
    await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    const row = screen.getByRole('button', { name: 'Modifier type_d_application' }).closest('.pg-row')
    await waitFor(() => expect(row).toHaveTextContent('requis'))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    await user.click(screen.getByRole('radio', { name: '3' }))
    await waitFor(() => expect(screen.getByText('1 modification · 1 erreur')).toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(screen.getByRole('alert')).toHaveTextContent('type_d_application')
  })

  it('sans le droit de modifier : fiche en lecture, aucun champ ne s’ouvre (critère 8)', async () => {
    open({ capabilities: ['cartographie:read'] })
    const sheet = await screen.findByRole('group', { name: 'Propriétés · Application' })
    expect(within(sheet).queryByRole('button', { name: /^Modifier / })).toBeNull()
    expect(within(sheet).getByText('4 / 5')).toBeInTheDocument()
  })

  it('champ calculé « à chaque enregistrement » : lecture seule, marqué « calculé » ; « une seule fois » modifiable (ticket 3846b80d)', async () => {
    open({
      computed: [
        { property: 'criticite', mode: 'chaque_enregistrement' },
        { property: 'perimetres', mode: 'une_fois' },
        { property: 'nom', mode: 'chaque_enregistrement' },
      ],
    })
    const sheet = await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    expect(within(sheet).queryByRole('button', { name: 'Modifier criticite' })).toBeNull()
    expect(within(sheet).getByText(/calculé/)).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: 'Modifier perimetres' })).toBeInTheDocument()
    expect(screen.getByLabelText(/^Nom/)).toHaveAttribute('readonly')
  })

  it('clavier : Tab parcourt les valeurs, Entrée ouvre, Échap referme sans modifier (critère 9)', async () => {
    open()
    await screen.findByRole('group', { name: 'Propriétés · Application' })
    await startEditing()
    const user = userEvent.setup()
    const first = screen.getByRole('button', { name: 'Modifier criticite' })
    first.focus()
    // Entre deux valeurs, l'horloge de l'historique de la ligne (ticket 81d9e8be).
    await user.tab()
    expect(screen.getByRole('button', { name: 'Historique de criticite' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Modifier perimetres' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await user.type(screen.getByRole('textbox', { name: 'Ajouter à perimetres' }), 'Belgique')
    await user.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Modifier perimetres' })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Modifier perimetres' })).toHaveTextContent('France')
    expect(screen.getByRole('button', { name: 'Modifier perimetres' })).not.toHaveTextContent('Belgique')
  })
})

// « Dupliquer » et « Nouveau » sur la fiche, vignette « Nouvel objet » d'une liste filtrée
// (Gael, 07/12/2026) : la fiche de création s'ouvre avec le type, et le contenu de l'objet
// pour une duplication.
describe('Cartographie — créer depuis une fiche ou une liste filtrée (07/12/2026)', () => {
  it('« Nouveau » : une fiche de création vide, du même type', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Nouveau' }))
    expect(await screen.findByLabelText(/Type d’objet/)).toHaveValue('application')
    expect(screen.getByLabelText(/^Nom/)).toHaveValue('')
  })

  it('« Dupliquer » : le contenu de l’objet, une clé neuve, créé tel quel', async () => {
    const calls = setup('/cartographie/objets/application/APP-BOUTIQUE')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Dupliquer' }))
    expect(await screen.findByLabelText(/Type d’objet/)).toHaveValue('application')
    expect(screen.getByLabelText(/^Nom/)).toHaveValue('Boutique en ligne (copie)')
    expect(screen.getByLabelText(/^Clé/)).toHaveValue('BOUTIQUE-EN-LIGNE-COPIE')
    const create = screen.getByRole('button', { name: 'Créer' })
    await waitFor(() => expect(create).toBeEnabled())
    await user.click(create)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      key: 'BOUTIQUE-EN-LIGNE-COPIE',
      type: 'application',
      name: 'Boutique en ligne (copie)',
      documentation: 'Site de vente.\n',
      properties: { criticite: 'haute', responsable: 'Équipe Ventes', version: 'v2', protocole: 'REST' },
    })
  })

  it('pas de « Dupliquer » ni de « Nouveau » sans le droit de créer', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE', { capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    expect(screen.queryByRole('link', { name: 'Dupliquer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Nouveau' })).not.toBeInTheDocument()
  })

  it('liste filtrée sur un type : la vignette le nomme et la création s’ouvre avec lui', async () => {
    setup('/cartographie/objets?type=application')
    // Le bouton du haut et la vignette : tous deux ouvrent la création avec ce type.
    const links = await screen.findAllByRole('link', { name: /Nouvel objet/ })
    for (const link of links) expect(link).toHaveAttribute('href', '/cartographie/objets/nouveau?type=application')
    const card = links.find((a) => a.classList.contains('carto-card-add'))!
    expect(card).toHaveTextContent('Application')
    expect(card).toHaveAttribute('href', '/cartographie/objets/nouveau?type=application')
    await userEvent.setup().click(card)
    expect(await screen.findByLabelText(/Type d’objet/)).toHaveValue('application')
  })
})

// Documentation rédigée dans le champ (Gael, 07/12/2026) : « Agrandir » agrandit la zone
// d'écriture, « Réduire » la ramène ; annuler l'édition rend le texte enregistré.
describe('Cartographie — documentation dans le champ (07/12/2026)', () => {
  it('Agrandir puis Réduire la zone d’écriture', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const user = userEvent.setup()
    const editor = await screen.findByLabelText('éditeur Documentation')
    const frame = editor.closest('.carto-doc-editor')!
    expect(frame).not.toHaveClass('carto-doc-editor-tall')
    await user.click(screen.getByRole('button', { name: 'Agrandir' }))
    expect(frame).toHaveClass('carto-doc-editor-tall')
    await user.click(screen.getByRole('button', { name: 'Réduire' }))
    expect(frame).not.toHaveClass('carto-doc-editor-tall')
  })

  it('annuler l’édition rend la documentation enregistrée', async () => {
    setup('/cartographie/objets/application/APP-BOUTIQUE')
    await screen.findByRole('heading', { name: 'Boutique en ligne' })
    await startEditing()
    const user = userEvent.setup()
    const editor = await screen.findByLabelText('éditeur Documentation')
    await user.type(editor, ' Ajout.')
    expect(screen.getByText('● modifiée')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByText('● modifiée')).not.toBeInTheDocument()
    await startEditing()
    expect(await screen.findByLabelText('éditeur Documentation')).toHaveValue('Site de vente.\n')
  })
})
