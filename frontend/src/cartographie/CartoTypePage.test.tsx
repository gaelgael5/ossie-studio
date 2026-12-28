import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { stringify } from 'yaml'
import { CartoTypePage } from './CartoTypePage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// L'éditeur JSLT (Web Component) : un simple champ de saisie (ticket 3846b80d).
vi.mock('../imports/JsltEditor', () => ({
  default: ({ value, onChange, ariaLabel, readOnly }: { value: string; onChange: (v: string) => void; ariaLabel: string; readOnly: boolean }) => (
    <textarea aria-label={ariaLabel} value={value} readOnly={readOnly} onChange={(e) => onChange(e.target.value)} />
  ),
}))

// L'éditeur visuel (JSONJoy) et Monaco sont remplacés par un double, comme dans
// les tests des Référentiels : un champ pour le YAML et un bouton qui simule une
// modification faite dans l'éditeur visuel.
const visualChange = { current: (m: Record<string, unknown>) => m }
vi.mock('../referentiels/SchemaEditor', () => ({
  default: ({
    text,
    parsed,
    readOnly,
    onVisual,
    onYaml,
    before,
    after,
    visualTitle,
    inspector,
    onPick,
  }: {
    text: string
    parsed: { ok: boolean; model?: Record<string, unknown> }
    readOnly: boolean
    onVisual: (s: Record<string, unknown>) => void
    onYaml: (t: string) => void
    before?: React.ReactNode
    after?: React.ReactNode
    visualTitle?: string
    inspector?: React.ReactNode
    onPick?: (name: string) => void
  }) => (
    <div>
      <h2>{visualTitle}</h2>
      {before}
      <textarea aria-label="YAML" value={text} readOnly={readOnly} onChange={(e) => onYaml(e.target.value)} />
      {parsed.ok ? (
        <button type="button" onClick={() => onVisual(visualChange.current(parsed.model!))}>
          visuel
        </button>
      ) : null}
      {/* La sélection dans la liste (jsonjoy-builder) : un bouton par propriété ajoutée. */}
      {parsed.ok && onPick
        ? Object.keys((parsed.model!.properties ?? {}) as Record<string, unknown>).map((name) => (
            <button key={name} type="button" onClick={() => onPick(name)}>
              {`choisir ${name}`}
            </button>
          ))
        : null}
      {after}
      <div data-testid="inspecteur">{inspector}</div>
    </div>
  ),
}))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'business', label: 'Métier' }],
  base: [
    { name: 'cle', type: 'string', required: true },
    { name: 'nom', type: 'string', required: true },
    { name: 'documentation', type: 'string', required: false },
  ],
  types: [
    { name: 'BusinessProcess', kind: 'element', layer: 'business', label: 'Processus métier', definition: 'Déf.', icon: ICON, attributes: [], relations: [] },
    { name: 'Flow', kind: 'relation', layer: 'relationship', label: 'Flux', definition: 'Déf.', icon: ICON, attributes: [], relations: [] },
  ],
}
const SEQUENCE_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="currentColor"/></svg>'
const SEQUENCE_ICONS = {
  path: 'cartographie/sequences/icones',
  max_bytes: 51200,
  problems: [],
  icons: [
    { name: 'personne', origin: 'ossie', overrides: false, path: null, svg: SEQUENCE_ICON, types: [], state: null },
    { name: 'serveur-acme', origin: 'espace', overrides: false, path: 'cartographie/sequences/icones/serveur-acme.svg', svg: SEQUENCE_ICON, types: [], state: null },
  ],
}
const CANAL = { type: 'string', enum: ['site', 'magasin'], description: 'Canal de la vente' }
function documentOf(properties: Record<string, unknown> = {}, title = 'Processus de vente') {
  const doc: Record<string, unknown> = { title, 'x-archimate': 'BusinessProcess', type: 'object' }
  if (Object.keys(properties).length > 0) doc.properties = properties
  return doc
}
type Cats = { categories: { slug: string; label: string }[]; properties: Record<string, string> }
function detailOf(
  options: { properties?: Record<string, unknown>; usage?: Record<string, number>; objects?: number; categories?: Cats } = {},
) {
  const document = documentOf(options.properties)
  return {
    slug: 'processus-de-vente',
    title: 'Processus de vente',
    archimate: 'BusinessProcess',
    path: 'cartographie/types/processus-de-vente.schema.yaml',
    document,
    yaml: stringify(document),
    objects: options.objects ?? 23,
    usage: options.usage ?? {},
    state: null,
    problems: [] as { path: string; code: string; detail: string; field: string }[],
    relations: [
      { relation: 'flux', title: 'Flux', archimate: 'Flow', archimate_targets: ['processus-de-vente', 'application'] },
      { relation: 'composition', title: 'Composition', archimate: 'Composition', archimate_targets: [] },
    ],
    space_types: [
      { slug: 'application', title: 'Application', archimate: 'ApplicationComponent' },
      { slug: 'processus-de-vente', title: 'Processus de vente', archimate: 'BusinessProcess' },
    ],
    categories: options.categories ?? { categories: [], properties: {} },
    extend_path: 'cartographie/types/processus-de-vente.extend.yaml',
  }
}

// La fiche d'un objet (ticket 83c2cf15) : schéma de son type et catégories.
const OBJECT_SCHEMA = {
  type: 'object',
  required: ['type_d_application'],
  properties: {
    type_d_application: { type: 'string', enum: ['web', 'mobile', 'batch'] },
    technologie: { type: 'string', enum: ['java', 'python', 'go', 'rust', 'node', 'php'] },
    criticite: { type: 'integer', minimum: 1, maximum: 5 },
    perimetres: { type: 'array', items: { type: 'string' } },
    statut_archive: { type: 'boolean' },
    editeur: { type: 'string' },
  },
}
const OBJECT_A = {
  key: 'PRC-A',
  ref: 'processus-de-vente/PRC-A',
  type: 'processus-de-vente',
  name: 'Vente A',
  documentation: 'La vente en ligne.',
  properties: { type_d_application: 'web', technologie: 'java', criticite: 4, perimetres: ['FR', 'BE'], statut_archive: false, editeur: 'Acme' },
  schema: OBJECT_SCHEMA,
  categories: {
    categories: [
      { slug: 'classification', label: 'Classification' },
      { slug: 'technique', label: 'Technique' },
    ],
    properties: { criticite: 'classification', type_d_application: 'classification', technologie: 'technique' },
  },
  yaml: 'cle: PRC-A\nnom: Vente A\n',
}

// Le glossaire de l'espace : le réglage « Définition » d'une propriété (ticket 0a62d480).
const GLOSSARY = [
  {
    key: 'client-actif',
    term: 'Client actif',
    synonyms: ['client en activité'],
    domain: '',
    owner: '',
    excerpt: 'A commandé dans les douze derniers mois.',
    path: 'definitions/client-actif.yaml',
    problems: [],
    state: null,
  },
  { key: 'commande', term: 'Commande', synonyms: [], domain: '', owner: '', excerpt: '', path: 'definitions/commande.yaml', problems: [], state: null },
]

// Le client du dernier écran monté : un test y relit le type comme après une écriture faite ailleurs.
let queryClient: QueryClient

function setup(
  options: {
    capabilities?: string[]
    detail?: ReturnType<typeof detailOf> & {
      constraints?: { property: string; kind: string; target: string; editable?: boolean }[]
      proprietes?: Record<string, Record<string, unknown>>
      details?: string[]
      detail_documents?: { standard: string; key: string; name: string; detail_of: string }[]
    }
    object?: Record<string, unknown>
    /** Refus du serveur à l'enregistrement du type. */
    putError?: Record<string, unknown>
    /** Le type tel que le serveur le rend après l'enregistrement (puis le relit). */
    putResult?: ReturnType<typeof detailOf>
    /** Le type tel que le serveur le rend après « Corriger » (ticket c945c778). */
    repaired?: ReturnType<typeof detailOf>
    /** Un autre catalogue ArchiMate (ticket 2e089666 : les standards de détail permis). */
    catalog?: Record<string, unknown>
    /** Le type servi, changeable par le test : une écriture faite ailleurs (ticket 042e28a1). */
    served?: { current: ReturnType<typeof detailOf> }
    /** Bug C10 : l'enregistrement du type attend `held.release()` ; le type servi devient alors
     *  celui qui a été envoyé. */
    held?: { release?: () => void }
  } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  const detail = options.detail ?? detailOf()
  // Ticket 18f04aa8 : après « Corriger », le type relu n'a plus ses écarts caducs.
  let repaired = false
  let iconsCreated = false
  let afterPut: ReturnType<typeof detailOf> | null = null
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = options.catalog ?? CATALOG
      // Le glossaire (ticket 0a62d480).
      else if (path === '/api/spaces/s1/branches/b1/definitions') body = { definitions: GLOSSARY, problems: [], domains: [], total: 1 }
      else if (path === `${BASE}/types/processus-de-vente` && method === 'GET' && options.served) body = afterPut ?? options.served.current
      else if (path === `${BASE}/types/processus-de-vente` && method === 'GET') body = afterPut ?? (repaired ? (options.repaired ?? { ...detail, problems: [] }) : detail)
      else if (path === `${BASE}/types/processus-de-vente/relations/correction` && method === 'POST') {
        repaired = true
        body = { ...(options.repaired ?? { ...detail, problems: [] }), fixed: detail.problems, revision: 'draft:6' }
      }
      else if (path === `${BASE}/types/processus-de-vente` && method === 'PUT' && options.held) {
        const held = options.held
        const schema = (JSON.parse(String(init?.body)) as { schema: Record<string, unknown> }).schema
        const next = { ...(options.served?.current ?? detail), document: schema, yaml: stringify(schema) } as ReturnType<typeof detailOf>
        return new Promise((resolve) => {
          held.release = () => {
            if (options.served) options.served.current = next
            resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ ...next, revision: 'draft:2' })) })
          }
        })
      }
      else if (path === `${BASE}/types/processus-de-vente` && method === 'PUT' && options.putError)
        return Promise.resolve({ ok: false, status: 409, text: () => Promise.resolve(JSON.stringify(options.putError)) })
      else if (path === `${BASE}/types/processus-de-vente` && method === 'PUT' && options.putResult) {
        afterPut = options.putResult
        body = { ...options.putResult, revision: 'draft:2' }
      } else if (path === `${BASE}/types/processus-de-vente` && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)) as { schema: Record<string, unknown>; categories?: Cats }
        const schema = sent.schema
        body = { ...detail, document: schema, yaml: stringify(schema), categories: sent.categories ?? detail.categories, revision: 'draft:2' }
      } else if (path === `${BASE}/types/processus-de-vente` && method === 'DELETE') body = { deleted: 'processus-de-vente', revision: 'draft:3' }
      else if (path === `${BASE}/types/processus-de-vente/contraintes/cibles`)
        body = {
          referentiels: [
            { name: 'pays', title: 'Pays', key: [{ name: 'code', type: 'string', title: 'Code' }], error: null },
            { name: 'niveaux', title: 'Niveaux', key: [{ name: 'n', type: 'integer', title: 'N' }], error: null },
          ],
          types: [
            { slug: 'application', title: 'Application' },
            { slug: 'processus-de-vente', title: 'Processus de vente' },
          ],
          domains: [{ name: 'ventes', label: 'Ventes' }],
        }
      // Affichage par valeur et référentiel d'icônes (ticket 65cacaec).
      else if (path === `${BASE}/types/processus-de-vente/affichage` && method === 'GET')
        body = {
          slug: 'processus-de-vente',
          rules: [{ property: 'canal', value: 'web', icon: 'valide', color: '#2e7d32' }],
          icons: iconsCreated ? [{ code: 'valide', label: 'Validé', svg: 'M5 12l5 5 9-10' }, { code: 'refus', label: 'Refus', svg: 'M6 6l12 12' }] : null,
          properties: [{ property: 'canal', referentiel: 'canaux', values: [{ value: 'boutique', hint: 'Boutique' }, { value: 'web', hint: 'Site' }] }],
        }
      else if (path === `${BASE}/icones` && method === 'POST') {
        iconsCreated = true
        body = { created: true, referentiel: 'icones', revision: 'draft:8' }
      } else if (path === `${BASE}/types/processus-de-vente/affichage/canal` && method === 'PUT') body = { slug: 'processus-de-vente', rules: [], icons: [], properties: [], revision: 'draft:9' }
      // Exhaustivité d'une propriété et création d'un référentiel (ticket f16cdab5).
      else if (path === `${BASE}/types/processus-de-vente/proprietes/canal/valeurs`)
        body = { property: 'canal', objects: 4, empty: 1, other: 0, values: [{ value: 'web', count: 2 }, { value: 'boutique', count: 1 }] }
      else if (path === BASE.replace('/cartographie', '/referentiels') && method === 'POST')
        body = { name: 'canaux', title: 'Canaux', model: { title: 'Canaux', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: { type: 'string' } } } }
      else if (path === BASE.replace('/cartographie', '/referentiels/canaux/valeurs') && method === 'PUT') body = { values: [], count: 1, revision: 'draft:7' }
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      // Catalogue d'icônes des séquences (feature 2299a04a).
      else if (path === `${BASE}/icones-sequences`) body = SEQUENCE_ICONS
      else if (path === `${BASE}/types/processus-de-vente/imports`) body = { imports: [] }
      else if (path === `${BASE}/objets`)
        body = {
          readonly: false,
          objects: [
            { key: 'PRC-B', type: 'processus-de-vente', ref: 'processus-de-vente/PRC-B', name: 'Vente B' },
            { key: 'APP-X', type: 'application', ref: 'application/APP-X', name: 'Autre type' },
            { key: 'PRC-A', type: 'processus-de-vente', ref: 'processus-de-vente/PRC-A', name: 'Vente A' },
          ],
        }
      else if (path === `${BASE}/objets/processus-de-vente/PRC-A` && method === 'DELETE') body = { deleted: 'PRC-A', revision: 'draft:4' }
      else if (path === `${BASE}/objets/suppression` && method === 'POST') {
        // Ticket b37d0fbe : PRC-B est relié, il reste.
        const refs = (JSON.parse(String(init?.body)) as { refs: string[] }).refs
        body = {
          deleted: refs.filter((r) => r !== 'processus-de-vente/PRC-B'),
          kept: refs.includes('processus-de-vente/PRC-B') ? [{ ref: 'processus-de-vente/PRC-B', reason: 'in_use', by: ['flux/F-1'] }] : [],
          revision: 'draft:5',
        }
      }
      else if (path === `${BASE}/objets/processus-de-vente/PRC-B` && method === 'DELETE')
        return Promise.resolve({
          ok: false,
          status: 409,
          text: () => Promise.resolve(JSON.stringify({ detail: { code: 'object_in_use', key: 'PRC-B' } })),
        })
      else if (path === `${BASE}/objets/processus-de-vente/PRC-A`) body = options.object ?? OBJECT_A
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/cartographie/types/processus-de-vente']}>
        <Routes>
          <Route path="/cartographie/types" element={<p>liste des types</p>} />
          <Route path="/cartographie/types/:slug" element={<CartoTypePage />} />
          <Route path="/cartographie/objets/:type/:key" element={<p>fiche de l’objet</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

function lastCategories(calls: { method: string; path: string; body?: string }[]) {
  const put = calls.filter((c) => c.method === 'PUT').at(-1)
  return put ? (JSON.parse(put.body!).categories as Cats) : null
}

function lastPut(calls: { method: string; path: string; body?: string }[]) {
  const put = calls.filter((c) => c.method === 'PUT').at(-1)
  return put ? (JSON.parse(put.body!).schema as Record<string, unknown>) : null
}

/** L'écran s'ouvre sur l'onglet « Résumé » (ticket e2b9d7de). */
async function openProperties() {
  await userEvent.setup().click(screen.getByRole('tab', { name: 'Propriétés' }))
}

afterEach(() => {
  vi.unstubAllGlobals()
  visualChange.current = (m) => m
})

describe('Cartographie — personnaliser un type (ticket 5c39d4df)', () => {
  it('s’ouvre sur « Résumé » avec le bandeau ArchiMate ; Supprimer est à droite d’Enregistrer (ticket e2b9d7de)', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    expect(screen.getAllByRole('tab').map((b) => b.textContent)).toEqual(['Résumé', 'Propriétés', 'Relations', 'Imports', 'Producteurs de contenu'])
    expect(screen.getByRole('tab', { name: 'Résumé' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Type ArchiMate' })).toHaveTextContent('Processus métier')
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    const remove = screen.getByRole('button', { name: 'Supprimer le type' })
    expect(save.closest('.page-actions')).toBe(remove.closest('.page-actions'))
    expect(save.compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await openProperties()
    expect(screen.queryByRole('region', { name: 'Type ArchiMate' })).not.toBeInTheDocument()
    const added = screen.getByText('Ajoutées sur ce type')
    const base = screen.getByText('Propriétés de base ArchiMate · lecture seule')
    expect(added.compareDocumentPosition(base) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('en-tête, type ArchiMate figé et propriétés de base en lecture seule (critère 2)', async () => {
    setup()
    expect(await screen.findByRole('heading', { name: 'Processus de vente' })).toBeInTheDocument()
    await openProperties()
    expect(screen.getAllByText('Métier').length).toBeGreaterThan(0)
    expect(screen.getByText(/repose sur Processus métier \(ArchiMate\)/)).toBeInTheDocument()
    expect(screen.getByText(/repose sur/)).toHaveTextContent('cartographie/types/processus-de-vente.schema.yaml · 23 objets')
    expect(screen.getByRole('link', { name: '← Retour aux types' })).toHaveAttribute('href', '/cartographie/types')
    const base = screen.getByText('Propriétés de base ArchiMate · lecture seule').closest('.panel') as HTMLElement
    for (const name of ['cle', 'nom', 'documentation']) expect(within(base).getByText(name)).toBeInTheDocument()
    expect(within(base).queryByText('source')).not.toBeInTheDocument()
    expect(within(base).queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('type de relation : source et cible parmi les propriétés de base (bug c5cf543c)', async () => {
    const flow = detailOf()
    setup({ detail: { ...flow, archimate: 'Flow', document: { ...flow.document, 'x-archimate': 'Flow' } } })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const base = screen.getByText('Propriétés de base ArchiMate · lecture seule').closest('.panel') as HTMLElement
    expect(within(base).getByText('source').closest('tr')).toHaveTextContent('clé de l’objet de départ')
    expect(within(base).getByText('cible').closest('tr')).toHaveTextContent('clé de l’objet d’arrivée')
  })

  it('ajouter canal (énumération) : le YAML et l’enregistrement le portent (critère 1)', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    visualChange.current = (m) => ({ ...m, properties: { canal: CANAL } })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).toContain('canal:')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...documentOf(), properties: { canal: CANAL } })
  })

  it('changer le libellé par le crayon, pas le slug ni le type ArchiMate (critère 3, ticket 96f508e9 ; ticket 1ad51345)', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    expect(screen.queryByLabelText('Libellé')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
    const input = screen.getByLabelText('Libellé')
    expect(input).toHaveValue('Processus de vente')
    expect(input).toHaveFocus()
    await user.clear(input)
    await user.type(input, 'Vente{enter}')
    expect(screen.queryByLabelText('Libellé')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Vente' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual(documentOf({}, 'Vente'))
    expect(calls.find((c) => c.method === 'PUT')!.path).toBe(`${BASE}/types/processus-de-vente`)
  })

  it('description du type dans le Résumé : saisie, enregistrée dans le schéma, retirée vide (Gael, 13/12/2026)', async () => {
    const detail = detailOf()
    const described = { ...detail, document: { ...detail.document, description: 'Les ventes.' }, description: 'Les ventes.' }
    const calls = setup({ detail: { ...described, yaml: stringify(described.document) } })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    const field = () => within(screen.getByRole('region', { name: 'Description' })).getByRole('textbox')
    expect(field()).toHaveValue('Les ventes.')
    await user.clear(field())
    await user.type(field(), 'Les processus de vente.')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...detail.document, description: 'Les processus de vente.' })
    // Vidée : la clé est retirée du schéma.
    await user.clear(field())
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).toEqual(detail.document))
  })

  it('description du type en lecture seule : le texte, sans champ', async () => {
    const detail = detailOf()
    const described = { ...detail, document: { ...detail.document, description: 'Les ventes.' }, description: 'Les ventes.' }
    setup({ capabilities: ['cartographie:read'], detail: { ...described, yaml: stringify(described.document) } })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const section = screen.getByRole('region', { name: 'Description' })
    expect(within(section).getByText('Les ventes.')).toBeInTheDocument()
    expect(within(section).queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('libellé : la perte du focus valide, Échap annule, un libellé vide est refusé (ticket 1ad51345)', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
    await user.clear(screen.getByLabelText('Libellé'))
    await user.type(screen.getByLabelText('Libellé'), 'Abandon{escape}')
    expect(screen.queryByLabelText('Libellé')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Processus de vente' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
    await user.clear(screen.getByLabelText('Libellé'))
    await user.type(screen.getByLabelText('Libellé'), 'Ventes')
    await user.click(screen.getByRole('heading', { name: /Propriétés/ }).parentElement ?? document.body)
    expect(screen.queryByLabelText('Libellé')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Ventes' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
    await user.clear(screen.getByLabelText('Libellé'))
    await user.keyboard('{enter}')
    expect(screen.getByRole('heading', { name: 'processus-de-vente' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('retirer canal utilisé par 23 objets : confirmation sur place, puis valeurs retirées (bug dbbb3d31)', async () => {
    const calls = setup({ detail: detailOf({ properties: { canal: CANAL }, usage: { canal: 23 } }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    visualChange.current = (m) => ({ ...m, properties: {} })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    // Enregistrer reste actif ; il demande d'abord la confirmation.
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const confirm = screen.getByRole('group', { name: 'Retirer des propriétés renseignées' })
    expect(confirm).toHaveTextContent('La propriété canal est renseignée dans 23 objets : leurs valeurs seront retirées.')
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    // Annuler : rien n'est envoyé.
    await user.click(within(confirm).getByRole('button', { name: 'Annuler' }))
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await user.click(screen.getByRole('button', { name: 'Retirer les valeurs et enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!).drop_removed).toBe(true)
  })

  it('changer x-archimate dans le YAML : refusé avant l’envoi', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    const yaml = screen.getByLabelText('YAML')
    await user.clear(yaml)
    await user.type(yaml, 'title: Processus de vente{enter}x-archimate: BusinessEvent{enter}type: object')
    expect(screen.getByRole('alert')).toHaveTextContent('Le type ArchiMate d’un type est figé')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('une définition ($defs) ajoutée dans l’éditeur visuel : signalée avant l’envoi', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    visualChange.current = (m) => ({ ...m, $defs: { adresse: { type: 'string' } } })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(screen.getByRole('alert')).toHaveTextContent('retirez $defs')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('supprimer : refusé tant qu’il a des objets, sinon retour à la liste', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    expect(screen.getByRole('button', { name: 'Supprimer le type' })).toBeDisabled()
    expect(screen.getByText('Refusé tant que le type a 23 objets.')).toBeInTheDocument()
  })

  it('supprimer un type sans objet', async () => {
    const calls = setup({ detail: detailOf({ objects: 0 }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer le type' }))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    expect(await screen.findByText('liste des types')).toBeInTheDocument()
  })

  it('sans le droit de modifier : rien n’est modifiable', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    for (const name of ['Enregistrer', 'Renommer', 'Supprimer le type']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByLabelText('Libellé')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier le libellé' })).not.toBeInTheDocument()
  })
})

describe('Cartographie — aller sur Imports avec une définition non enregistrée (bugs f1a6758d, 9cf80cdb)', () => {
  const modify = async () => {
    await openProperties()
    visualChange.current = (m) => ({ ...m, properties: { canal: CANAL } })
    await userEvent.setup().click(screen.getByRole('button', { name: 'visuel' }))
  }

  it('sans modification : Imports s’ouvre sans fenêtre', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Imports' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Imports' })).toHaveAttribute('aria-selected', 'true')
  })

  it('Rester : la fenêtre se ferme, l’onglet et la modification restent', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Imports' }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Propriétés' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('Enregistrer et continuer : la définition est enregistrée, puis Imports s’ouvre', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Imports' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et continuer' }))
    await waitFor(() => expect(lastPut(calls)).toEqual({ ...documentOf(), properties: { canal: CANAL } }))
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Imports' })).toHaveAttribute('aria-selected', 'true'))
  })

  it('Continuer sans enregistrer : la modification est abandonnée, Imports s’ouvre', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Imports' }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(screen.getByRole('tab', { name: 'Imports' })).toHaveAttribute('aria-selected', 'true')
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await user.click(screen.getByRole('tab', { name: 'Propriétés' }))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })
})

describe('Cartographie — onglet « Producteurs de contenu » (epic bc81f597, ticket 28c8d16b)', () => {
  it('après les onglets existants ; en sortir avec un gabarit non enregistré le demande', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Producteurs de contenu' }))
    await user.click(await screen.findByRole('button', { name: '+ Ajouter un gabarit' }))
    await user.type(screen.getByRole('textbox', { name: 'Nom du gabarit' }), 'indexation')
    await user.click(screen.getByRole('button', { name: 'Ajouter' }))
    await user.click(screen.getByRole('tab', { name: 'Résumé' }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('tab', { name: 'Producteurs de contenu' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'indexation' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })
})

describe('Cartographie — relations permises d’un type (ticket 2643fd8f)', () => {
  it('décocher une cible d’ArchiMate écrit l’écart ; elle reste visible, désactivée', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    const target = screen.getByRole('checkbox', { name: 'Flux vers Application' })
    expect(target).toBeChecked()
    // Composition : aucune cible d'ArchiMate, donc proposée dans « + Ajouter une relation ».
    expect(screen.queryByRole('checkbox', { name: /Composition/ })).not.toBeInTheDocument()
    await user.click(target)
    expect(screen.getByRole('checkbox', { name: 'Flux vers Application' })).not.toBeChecked()
    expect(screen.getByText('désactivée')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-relations']).toEqual({ desactivees: [{ relation: 'flux', cibles: ['application'] }] })
  })

  it('un type avec un document de détail (x-details) s’enregistre depuis « Relations » (bug 62320c92)', async () => {
    const base = detailOf()
    const document = { ...base.document, 'x-details': 'bpmn' }
    const calls = setup({ detail: { ...base, document, yaml: stringify(document) } })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    await user.click(screen.getByRole('checkbox', { name: 'Flux vers Application' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-details']).toBe('bpmn')
  })

  it('une clé inconnue bloque l’enregistrement, et le motif se voit depuis « Relations » (bug 62320c92)', async () => {
    const base = detailOf()
    const document = { ...base.document, 'x-inconnue': 1 }
    setup({ detail: { ...base, document, yaml: stringify(document) } })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    await user.click(screen.getByRole('checkbox', { name: 'Flux vers Application' }))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(screen.getByRole('alert')).toHaveTextContent('x-inconnue')
  })

  it('cliquer une cible ouvre ses champs calculés ; la règle du couple part avec le type (ticket 692dcd89)', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    await user.click(screen.getByRole('button', { name: 'Champs calculés de Flux vers Application' }))
    const panel = await screen.findByRole('complementary', { name: 'Champs calculés : Flux → Application' })
    // Le clic n'a pas décoché la cible.
    expect(screen.getByRole('checkbox', { name: 'Flux vers Application' })).toBeChecked()
    await user.click(await within(panel).findByRole('checkbox', { name: 'Calculer nom' }))
    await user.type(await within(panel).findByRole('textbox', { name: 'Template JSLT de nom' }), '$.cible.nom')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!)
    expect(put.relation_computed).toEqual([
      { relation: 'flux', target: 'application', property: 'nom', template: '$.cible.nom', mode: 'chaque_enregistrement' },
    ])
  })

  it('ajouter une relation et une cible hors ArchiMate', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Ajouter une relation' }), 'composition')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Ajouter une cible à Composition' }), 'application')
    expect(screen.getByText('hors ArchiMate')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-relations']).toEqual({ ajoutees: [{ relation: 'composition', cibles: ['application'] }] })
  })

  it('décocher toute la relation désactive toutes ses cibles ; recocher efface l’écart', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    const whole = screen.getByRole('checkbox', { name: 'Activer ou désactiver toute la relation Flux' })
    await user.click(whole)
    expect(screen.getByRole('checkbox', { name: 'Flux vers Application' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Flux vers Processus de vente' })).not.toBeChecked()
    await user.click(whole)
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : les vues et les
  // présentations s'enregistrent par leur propre bouton ; quitter l'onglet les démonte.
  it('quitter « Relations » avec des vues non enregistrées le demande ; « Rester » les garde', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Relations' }))
    await user.click(screen.getByRole('button', { name: '+ Ajouter une vue' }))
    await user.click(screen.getByRole('tab', { name: 'Résumé' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(within(dialog).getByText('Vues des relations')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('tab', { name: 'Relations' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Enregistrer les vues' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('sans le droit de modifier : l’onglet est en lecture seule', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Relations' }))
    expect(screen.getByRole('checkbox', { name: 'Flux vers Application' })).toBeDisabled()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  })
})

describe('Cartographie — imports d’un type (ticket 49952be0)', () => {
  it('l’onglet Imports liste les imports du type, à son adresse', async () => {
    const calls = setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Imports' }))
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}/types/processus-de-vente/imports`)).toBe(true))
    expect(await screen.findByText('Aucun import déclaré.')).toBeInTheDocument()
  })

  it('« Résumé » liste les objets du type (clé, nom) ; la ligne cliquée montre son YAML (ticket 7dc220a4)', async () => {
    setup()
    const table = await screen.findByRole('table', { name: 'Objets de ce type' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => [...r.querySelectorAll('td:not(.carto-check)')].slice(0, 2).map((c) => c.textContent).join(' '))).toEqual([
      'PRC-A Vente A',
      'PRC-B Vente B',
    ])
    expect(screen.getByText('Cliquez sur une ligne pour afficher l’objet.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(rows[0])
    // La fiche de l'objet (epic « Property grid ») ; son YAML reste à un clic.
    await user.click(await screen.findByRole('button', { name: 'YAML' }))
    expect(await screen.findByLabelText('Fichier YAML de PRC-A')).toHaveTextContent('cle: PRC-A nom: Vente A')
    expect(rows[0]).toHaveClass('selected')
  })

  it('« Résumé » : le filtre porte sur la clé et le nom, sans casse ni accents (ticket b531abe2)', async () => {
    setup()
    const table = await screen.findByRole('table', { name: 'Objets de ce type' })
    const user = userEvent.setup()
    const search = screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' })
    const keys = () => within(table).queryAllByRole('row').slice(1).map((r) => r.querySelector('td:not(.carto-check)')?.textContent)
    await user.type(search, 'prc-b')
    expect(keys()).toEqual(['PRC-B'])
    expect(screen.getByRole('heading', { name: '1 objet sur 2' })).toBeInTheDocument()
    await user.clear(search)
    await user.type(search, 'VÉNTE A')
    expect(keys()).toEqual(['PRC-A'])
    await user.clear(search)
    await user.type(search, 'zzz')
    expect(screen.getByText('Aucun objet ne correspond à la recherche.')).toBeInTheDocument()
    await user.clear(search)
    expect(keys()).toEqual(['PRC-A', 'PRC-B'])
  })

  it('le crayon ouvre la fiche de l’objet sans sélectionner la ligne (ticket 61a24b85)', async () => {
    setup()
    await screen.findByRole('table', { name: 'Objets de ce type' })
    await userEvent.setup().click(screen.getByRole('link', { name: 'Ouvrir la fiche de PRC-A' }))
    expect(await screen.findByText('fiche de l’objet')).toBeInTheDocument()
  })

  it('la corbeille demande confirmation puis supprime l’objet (ticket 61a24b85)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const table = await screen.findByRole('table', { name: 'Objets de ce type' })
    await user.click(within(table).getAllByRole('row')[1])
    await screen.findByRole('button', { name: 'YAML' })
    await user.click(screen.getByRole('button', { name: 'Supprimer PRC-A' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/objets/processus-de-vente/PRC-A`)).toBe(true))
    expect(await screen.findByText('Cliquez sur une ligne pour afficher l’objet.')).toBeInTheDocument()
  })

  it('la corbeille : un refus du serveur s’affiche, la liste reste (ticket 61a24b85)', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Objets de ce type' })
    await user.click(screen.getByRole('button', { name: 'Supprimer PRC-B' }))
    await user.click(within(screen.getByRole('table', { name: 'Objets de ce type' })).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('button', { name: 'Confirmer la suppression' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Supprimer PRC-B' }))
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Objets de ce type' })).toBeInTheDocument()
  })

  it('« Résumé » : cases, « Tout sélectionner » sur les lignes affichées, suppression en masse (ticket b37d0fbe)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const table = await screen.findByRole('table', { name: 'Objets de ce type' })
    const bulk = () => screen.getByRole('button', { name: /^Supprimer \(\d+\)$/ })
    expect(bulk()).toBeDisabled()
    // Le filtre ne garde que PRC-A : « Tout sélectionner » ne coche que lui.
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' }), 'prc-a')
    await user.click(within(table).getByRole('checkbox', { name: 'Tout sélectionner' }))
    expect(bulk()).toHaveTextContent('Supprimer (1)')
    await user.clear(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' }))
    const all = within(table).getByRole('checkbox', { name: 'Tout sélectionner' }) as HTMLInputElement
    expect(all.indeterminate).toBe(true)
    await user.click(within(table).getByRole('checkbox', { name: 'Sélectionner PRC-B' }))
    expect(all).toBeChecked()
    // Cocher ne choisit pas la fiche de droite.
    expect(screen.getByText('Cliquez sur une ligne pour afficher l’objet.')).toBeInTheDocument()
    await user.click(bulk())
    expect(calls.some((c) => c.path === `${BASE}/objets/suppression`)).toBe(false)
    await user.click(within(screen.getByRole('group', { name: 'Supprimer (2)' })).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/objets/suppression`)).toBe(true))
    const sent = JSON.parse(String(calls.find((c) => c.path === `${BASE}/objets/suppression`)!.body))
    expect(sent.refs.sort()).toEqual(['processus-de-vente/PRC-A', 'processus-de-vente/PRC-B'])
    expect(await screen.findByText(/1 objet supprimé/)).toBeInTheDocument()
    expect(screen.getByText(/1 objet gardé/)).toBeInTheDocument()
    expect(screen.getByText(/utilisé par une relation : flux\/F-1/)).toBeInTheDocument()
  })

  it('« Supprimer les n objets du type » : tout le type, même filtré, avec la même confirmation (Gael, 13/12/2026)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Objets de ce type' })
    // Un filtre actif ne réduit pas « toutes les instances ».
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par clé…' }), 'prc-a')
    await user.click(screen.getByRole('button', { name: 'Supprimer les 2 objets du type' }))
    const confirm = screen.getByRole('group', { name: 'Supprimer (2)' })
    expect(confirm).toHaveTextContent('Supprimer 2 objets ?')
    expect(calls.some((c) => c.path === `${BASE}/objets/suppression`)).toBe(false)
    await user.click(within(confirm).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/objets/suppression`)).toBe(true))
    const sent = JSON.parse(String(calls.find((c) => c.path === `${BASE}/objets/suppression`)!.body))
    expect(sent.refs.sort()).toEqual(['processus-de-vente/PRC-A', 'processus-de-vente/PRC-B'])
  })

  it('en lecture seule : le crayon, pas de corbeille (ticket 61a24b85)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('table', { name: 'Objets de ce type' })
    expect(screen.getByRole('link', { name: 'Ouvrir la fiche de PRC-A' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer PRC-A' })).not.toBeInTheDocument()
    // Ticket b37d0fbe : ni cases ni suppression en masse.
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Supprimer \(/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /objets du type/ })).not.toBeInTheDocument()
  })

})

describe('Cartographie — catégories des propriétés d’un type (ticket fc3d76ee)', () => {
  const PROPS = { criticite: { type: 'string' }, referent: { type: 'string' }, cout: { type: 'integer' } }
  const TWO: Cats = {
    categories: [
      { slug: 'classification', label: 'Classification' },
      { slug: 'responsables', label: 'Responsables' },
    ],
    properties: { criticite: 'classification', cout: 'classification', referent: 'responsables' },
  }

  it('catégorie créée dans l’encart, rangée depuis l’Inspecteur, envoyée avec le type (critère 1 ; ticket 539b65b0)', async () => {
    const calls = setup({ detail: detailOf({ properties: PROPS }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    const panel = screen.getByRole('region', { name: 'Catégories' })
    expect(within(panel).getByText('Aucune catégorie.')).toBeInTheDocument()
    // Ticket 539b65b0 : plus de liste par propriété dans l'encart, l'Inspecteur range.
    expect(within(panel).queryByLabelText('Catégorie de criticite')).not.toBeInTheDocument()
    expect(within(panel).queryByRole('combobox')).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: '+ Nouvelle catégorie' }))
    await user.type(within(panel).getByLabelText('Libellé'), 'Classification')
    expect(within(panel).getByLabelText('Slug')).toHaveValue('classification')
    await user.click(within(panel).getByRole('button', { name: 'Créer' }))
    await user.click(screen.getByRole('button', { name: 'choisir criticite' }))
    const inspector = screen.getByTestId('inspecteur')
    await user.selectOptions(within(inspector).getByRole('combobox', { name: 'Catégorie' }), 'Classification')
    expect(within(panel).getByTestId('carto-category-classification')).toHaveTextContent('1 propriété')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastCategories(calls)).not.toBeNull())
    expect(lastCategories(calls)).toEqual({
      categories: [{ slug: 'classification', label: 'Classification' }],
      properties: { criticite: 'classification' },
    })
    // Le schéma envoyé est celui du type, sans annotation de catégorie.
    expect(JSON.stringify(lastPut(calls))).not.toContain('classification')
  })

  it('renommer garde le slug, réordonner, supprimer une catégorie utilisée annonce le nombre (critères 2 à 4)', async () => {
    const calls = setup({ detail: detailOf({ properties: PROPS, categories: TWO }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    const panel = screen.getByRole('region', { name: 'Catégories' })
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(within(panel).getByRole('button', { name: 'Renommer « Classification »' }))
    const input = within(panel).getByLabelText('Libellé de la catégorie classification')
    await user.clear(input)
    await user.type(input, 'Classement{Enter}')
    await user.click(within(panel).getByRole('button', { name: 'Descendre « Classement »' }))
    await user.click(within(panel).getByRole('button', { name: 'Supprimer « Responsables »' }))
    expect(within(panel).getByText('Supprimer « Responsables » ? Sa propriété passera « Sans catégorie ».')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Supprimer' }))
    expect(within(panel).queryByTestId('carto-category-responsables')).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Supprimer « Classement »' }))
    expect(within(panel).getByText('Supprimer « Classement » ? Ses 2 propriétés passeront « Sans catégorie ».')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Annuler' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastCategories(calls)).not.toBeNull())
    expect(lastCategories(calls)).toEqual({
      categories: [{ slug: 'classification', label: 'Classement' }],
      properties: { criticite: 'classification', cout: 'classification' },
    })
  })

  it('une propriété renommée garde sa catégorie, une propriété retirée la perd ; Annuler rétablit (critère 5)', async () => {
    const calls = setup({ detail: detailOf({ properties: PROPS, categories: TWO, usage: {} }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    visualChange.current = (m) => ({ ...m, properties: { niveau: { type: 'string' }, referent: { type: 'string' }, cout: { type: 'integer' } } })
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    expect(within(screen.getByTestId('inspecteur')).getByRole('combobox', { name: 'Catégorie' })).toHaveValue('classification')
    visualChange.current = (m) => ({ ...m, properties: { niveau: { type: 'string' }, referent: { type: 'string' } } })
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastCategories(calls)).not.toBeNull())
    expect(lastCategories(calls)!.properties).toEqual({ niveau: 'classification', referent: 'responsables' })
  })

  it('Annuler rétablit les catégories enregistrées', async () => {
    setup({ detail: detailOf({ properties: PROPS, categories: TWO }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir referent' }))
    const category = () => within(screen.getByTestId('inspecteur')).getByRole('combobox', { name: 'Catégorie' })
    await user.selectOptions(category(), 'Sans catégorie')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
    await user.click(screen.getAllByRole('button', { name: 'Annuler' })[0])
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'choisir referent' }))
    expect(category()).toHaveValue('responsables')
  })

  it('sans le droit de modifier : catégories visibles, non modifiables (critère 9)', async () => {
    setup({ capabilities: ['cartographie:read'], detail: detailOf({ properties: PROPS, categories: TWO }) })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    const panel = screen.getByRole('region', { name: 'Catégories' })
    expect(within(panel).getByTestId('carto-category-classification')).toHaveTextContent('Classification')
    expect(within(panel).queryByRole('combobox')).not.toBeInTheDocument()
    expect(within(panel).queryByRole('button')).not.toBeInTheDocument()
    expect(within(panel).getAllByText('Responsables').length).toBeGreaterThan(0)
  })
})

describe('Cartographie — fiche d’un objet, onglet Résumé (ticket 83c2cf15, JSON Forms)', () => {
  async function openSheet(options: Parameters<typeof setup>[0] = {}) {
    const calls = setup(options)
    const table = await screen.findByRole('table', { name: 'Objets de ce type' })
    const user = userEvent.setup()
    await user.click(within(table).getAllByRole('row')[1])
    const sheet = await screen.findByRole('region', { name: 'Fiche de Vente A' })
    return { calls, user, sheet }
  }

  it('sections dans l’ordre des catégories, « Sans catégorie » en dernier ; lecture d’abord (critères 1, 2)', async () => {
    const { sheet } = await openSheet()
    const sections = within(sheet).getAllByRole('region').map((r) => r.getAttribute('aria-label'))
    expect(sections).toEqual(['Classification', 'Technique', 'Sans catégorie'])
    const sans = within(sheet).getByRole('region', { name: 'Sans catégorie' })
    expect(within(sans).getByText('editeur')).toBeInTheDocument()
    // Lecture : aucun champ ouvert ; booléen « Non », échelle « 4 / 5 ».
    expect(within(sheet).queryByRole('textbox')).not.toBeInTheDocument()
    expect(within(sheet).getByTestId('pg-row-statut_archive')).toHaveTextContent('Non')
    expect(within(sheet).getByTestId('pg-row-criticite')).toHaveTextContent('4 / 5')
    expect(within(sheet).getByText('La vente en ligne.')).toBeInTheDocument()
  })

  it('sans catégories : une seule liste, sans section ni erreur (critère 2)', async () => {
    const { sheet } = await openSheet({ object: { ...OBJECT_A, categories: { categories: [], properties: {} } } })
    expect(within(sheet).queryAllByRole('region')).toEqual([])
    expect(within(sheet).getByTestId('pg-row-editeur')).toHaveTextContent('Acme')
  })

  it('contrôle déduit du schéma : segmenté, liste, échelle, pastilles, interrupteur (critère 3)', async () => {
    const { user, sheet } = await openSheet()
    await user.click(within(sheet).getByRole('button', { name: 'Modifier type_d_application' }))
    expect(within(sheet).getByRole('radiogroup', { name: 'type_d_application' })).toBeInTheDocument()
    await user.click(within(sheet).getByRole('radio', { name: 'mobile' }))
    await user.click(within(sheet).getByRole('button', { name: 'Modifier technologie' }))
    await user.selectOptions(within(sheet).getByRole('combobox', { name: 'technologie' }), 'go')
    await user.click(within(sheet).getByRole('button', { name: 'Modifier criticite' }))
    await user.click(within(sheet).getByRole('radio', { name: '2' }))
    await user.click(within(sheet).getByRole('button', { name: 'Modifier perimetres' }))
    await user.click(within(sheet).getByRole('button', { name: 'Retirer BE' }))
    await user.type(within(sheet).getByRole('textbox', { name: 'Ajouter à perimetres' }), 'LU{Enter}')
    await user.click(within(sheet).getByRole('button', { name: 'Modifier statut_archive' }))
    await user.click(within(sheet).getByRole('switch', { name: 'statut_archive' }))
    expect(await within(sheet).findByText('5 modifications')).toBeInTheDocument()
    expect(sheet.querySelectorAll('.pg-row.modified')).toHaveLength(5)
  })

  it('deux modifications : deux traits, compteur ; Annuler les retire ; Enregistrer écrit les propriétés (critères 4, 6)', async () => {
    const { calls, user, sheet } = await openSheet()
    await user.click(within(sheet).getByRole('button', { name: 'Modifier editeur' }))
    await user.type(within(sheet).getByRole('textbox', { name: 'editeur' }), ' SA')
    await user.click(within(sheet).getByRole('button', { name: 'Modifier criticite' }))
    await user.click(within(sheet).getByRole('radio', { name: '5' }))
    expect(await within(sheet).findByText('2 modifications')).toBeInTheDocument()
    expect(sheet.querySelectorAll('.pg-row.modified')).toHaveLength(2)
    await user.click(within(sheet).getByRole('button', { name: 'Annuler' }))
    await waitFor(() => expect(sheet.querySelectorAll('.pg-row.modified')).toHaveLength(0))
    await user.click(within(sheet).getByRole('button', { name: 'Modifier criticite' }))
    await user.click(within(sheet).getByRole('radio', { name: '5' }))
    await user.click(await within(sheet).findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/PRC-A'))).toBe(true))
    const sent = JSON.parse(calls.find((c) => c.method === 'PUT' && c.path.endsWith('/PRC-A'))!.body!)
    expect(sent).toEqual({ name: 'Vente A', documentation: 'La vente en ligne.', properties: { ...OBJECT_A.properties, criticite: 5 } })
  })

  it('obligatoire vide : message sous le champ, « 1 erreur », Enregistrer refusé (critère 5)', async () => {
    const { user, sheet } = await openSheet({ object: { ...OBJECT_A, properties: { ...OBJECT_A.properties, type_d_application: undefined } } })
    await waitFor(() => expect(within(sheet).getByTestId('pg-row-type_d_application')).toHaveTextContent('requis'))
    expect(await within(sheet).findByText('1 erreur')).toBeInTheDocument()
    await user.click(within(sheet).getByRole('button', { name: 'Modifier editeur' }))
    await user.type(within(sheet).getByRole('textbox', { name: 'editeur' }), '!')
    expect(await within(sheet).findByText('1 modification · 1 erreur')).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(within(sheet).getByRole('button', { name: 'Modifier type_d_application' }))
    await user.click(within(sheet).getByRole('radio', { name: 'batch' }))
    await waitFor(() => expect(within(sheet).getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
  })

  it('Échap referme le champ sans modifier ; Tab et Entrée ouvrent (critère 9)', async () => {
    const { user, sheet } = await openSheet()
    const value = within(sheet).getByRole('button', { name: 'Modifier editeur' })
    value.focus()
    await user.keyboard('{Enter}')
    const input = within(sheet).getByRole('textbox', { name: 'editeur' })
    expect(input).toHaveFocus()
    await user.type(input, 'XYZ')
    await user.keyboard('{Escape}')
    expect(within(sheet).queryByRole('textbox', { name: 'editeur' })).not.toBeInTheDocument()
    expect(within(sheet).getByTestId('pg-row-editeur')).toHaveTextContent('Acme')
    expect(sheet.querySelectorAll('.pg-row.modified')).toHaveLength(0)
  })

  it('sans le droit de modifier : fiche en lecture, aucun champ ne s’ouvre (critère 8)', async () => {
    const { sheet } = await openSheet({ capabilities: ['cartographie:read'] })
    expect(within(sheet).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(within(sheet).getByTestId('pg-row-editeur')).toHaveTextContent('Acme')
  })
})

describe('Cartographie — Inspecteur de l’onglet Propriétés (tickets 053d7451, cfb09a1b)', () => {
  const PROPS = {
    date_de_debut: { type: 'string', format: 'date', description: 'Début du processus' },
    niveau: { type: 'integer', minimum: 1 },
    canal: { type: 'string', enum: ['site', 'magasin', 'telephone'] },
  }
  const CATS: Cats = {
    categories: [
      { slug: 'planning', label: 'Planning' },
      { slug: 'vente', label: 'Vente' },
    ],
    properties: { date_de_debut: 'planning' },
  }
  const inspector = () => screen.getByTestId('inspecteur')
  const row = (key: string) => within(inspector()).getByTestId(`pg-row-${key}`)
  const rows = () =>
    within(inspector())
      .queryAllByTestId(/^pg-row-/)
      .map((el) => el.getAttribute('data-testid')!.replace('pg-row-', ''))

  async function open(options: Parameters<typeof setup>[0] = {}) {
    const calls = setup({ detail: detailOf({ properties: PROPS, categories: CATS }), ...options })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await openProperties()
    return calls
  }

  it('« Masquer dans les fiches » : coché puis envoyé avec le type ; une propriété obligatoire ne se masque pas (ticket cfb749d4)', async () => {
    const base = detailOf({ properties: PROPS, categories: CATS })
    const document = { ...base.document, required: ['niveau'] }
    const calls = await open({ detail: { ...base, document, yaml: stringify(document) } })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    expect(within(inspector()).getByRole('checkbox', { name: 'Masquer dans les fiches' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(within(inspector()).getByRole('checkbox', { name: 'Masquer dans les fiches' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!).hidden).toEqual(['canal'])
  })

  it('« Définition du glossaire » : choisie par un synonyme, envoyée avec le type, puis retirée (ticket 0a62d480)', async () => {
    const calls = await open({ capabilities: ['cartographie:read', 'cartographie:write', 'definitions:read'] })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    const field = within(inspector()).getByLabelText('Définition du glossaire')
    const box = field.closest('.field') as HTMLElement
    await waitFor(() => expect(field).not.toHaveAttribute('aria-busy', 'true'))
    expect(field).toHaveTextContent('Aucune')
    await user.click(field)
    await user.type(within(box).getByRole('combobox'), 'activité')
    expect(within(box).queryByRole('option', { name: 'Commande' })).not.toBeInTheDocument()
    await user.click(within(box).getByRole('option', { name: 'Client actif (client en activité)' }))
    expect(within(box).getByRole('link', { name: 'Voir la définition « Client actif »' })).toHaveAttribute(
      'href',
      '/definitions/client-actif',
    )
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!).proprietes).toEqual({
      canal: { definition: 'client-actif' },
    })
  })

  it('« Définition du glossaire » : retirer le renvoi garde les autres réglages (ticket 0a62d480)', async () => {
    const base = detailOf({ properties: PROPS, categories: CATS })
    const calls = await open({
      capabilities: ['cartographie:read', 'cartographie:write', 'definitions:read'],
      detail: { ...base, proprietes: { canal: { definition: 'client-actif', autre: 'gardé' } } },
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    const field = within(inspector()).getByLabelText('Définition du glossaire')
    const box = field.closest('.field') as HTMLElement
    await waitFor(() => expect(field).toHaveTextContent('Client actif (client en activité)'))
    await user.click(field)
    await user.click(within(box).getByRole('option', { name: 'Aucune' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!).proprietes).toEqual({
      canal: { autre: 'gardé' },
    })
  })

  it('« Définition du glossaire » sans `definitions:read` : la clé seule, sans appel au glossaire (ticket 0a62d480)', async () => {
    const base = detailOf({ properties: PROPS, categories: CATS })
    const calls = await open({ detail: { ...base, proprietes: { canal: { definition: 'client-actif' } } } })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    expect(within(inspector()).getByText('client-actif')).toBeInTheDocument()
    expect(within(inspector()).queryByLabelText('Définition du glossaire')).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/definitions'))).toBe(false)
  })

  it('« Jauge à traits » : échelle complétée dans l’Inspecteur, puis contrôle envoyé avec le type (ticket 2cdb871a)', async () => {
    const calls = await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    await user.click(within(inspector()).getByRole('radio', { name: 'Jauge à traits' }))
    // Minimum seul : le maximum manque, la saisie reste dans le panneau.
    expect(within(inspector()).getByText('Une jauge demande un minimum et un maximum entiers.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Maximum' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Maximum' }), '5{Enter}')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const sent = JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!)
    expect(sent.schema.properties.niveau).toEqual({ type: 'integer', minimum: 1, maximum: 5 })
    expect(sent.proprietes).toEqual({ niveau: { controle: { type: 'jauge', coloration: 'risque' } } })
  })

  it('« Contrainte » : un type de la cartographie, puis un référentiel en deux listes ; envoyée avec le type (ticket 1a0b1abb)', async () => {
    const calls = await open({
      detail: { ...detailOf({ properties: PROPS, categories: CATS }), constraints: [{ property: 'niveau', kind: 'referentiel', target: 'a+b', editable: false }] },
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    const first = await within(inspector()).findByRole('combobox', { name: 'Contrainte' })
    await waitFor(() => expect(first).toBeEnabled())
    await user.selectOptions(first, 'Application')
    expect(row('constraint')).toHaveClass('modified')
    expect(within(inspector()).getByText('La valeur est la clé d’un objet de ce type.')).toBeInTheDocument()
    // Référentiel : la deuxième liste, une clé d'un autre type désactivée.
    await user.selectOptions(first, 'Référentiel…')
    const second = within(inspector()).getByRole('combobox', { name: 'Référentiel de la contrainte' })
    expect(within(second).getByRole('option', { name: /Niveaux/ })).toBeDisabled()
    await user.selectOptions(second, 'Pays')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!)
    // Le lien à clé composée n'est pas envoyé : le serveur le garde.
    expect(put.constraints).toEqual([{ property: 'canal', kind: 'referentiel', target: 'pays' }])
    // Lien à clé composée : montré en lecture.
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    expect(within(inspector()).getByText(/Lien à clé composée vers « a\+b »/)).toBeInTheDocument()
  })

  it('« Voir l’exhaustivité » : valeurs saisies, cases, création d’un référentiel et contrainte pré-remplie (ticket f16cdab5)', async () => {
    const calls = await open({ capabilities: ['cartographie:read', 'cartographie:write', 'referentiels:write'] })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(await within(inspector()).findByRole('button', { name: 'Voir l’exhaustivité de la propriété' }))
    const dialog = await screen.findByRole('dialog', { name: /Exhaustivité de/ })
    expect(await within(dialog).findByText(/4 objets du type · 2 valeur\(s\) distincte\(s\) · 1 objet sans valeur/)).toBeInTheDocument()
    expect(within(dialog).getByRole('row', { name: /web 2/ })).toBeInTheDocument()
    await user.click(within(dialog).getByRole('checkbox', { name: 'Retenir boutique' }))
    const label = within(dialog).getByLabelText('Libellé du référentiel')
    await user.clear(label)
    await user.type(label, 'Canaux')
    await user.click(within(dialog).getByRole('button', { name: 'Créer le référentiel (1 valeur)' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /Exhaustivité de/ })).not.toBeInTheDocument())
    const created = calls.find((c) => c.method === 'POST' && c.path.endsWith('/referentiels'))!
    expect(JSON.parse(created.body!)).toEqual({ label: 'Canaux', slug: 'canaux' })
    const values = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/referentiels/canaux/valeurs'))!
    expect(JSON.parse(values.body!)).toEqual({ values: [{ code: 'web' }] })
    expect(row('constraint')).toHaveClass('modified')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/types/processus-de-vente'))).toBe(true))
    const put = JSON.parse(calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/types/processus-de-vente')).at(-1)!.body!)
    expect(put.constraints).toEqual([{ property: 'canal', kind: 'referentiel', target: 'canaux' }])
  })

  it('exhaustivité sans le droit d’écrire les référentiels : la synthèse se lit, pas de création (ticket f16cdab5)', async () => {
    await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(await within(inspector()).findByRole('button', { name: 'Voir l’exhaustivité de la propriété' }))
    const dialog = await screen.findByRole('dialog', { name: /Exhaustivité de/ })
    expect(await within(dialog).findByRole('row', { name: /boutique 1/ })).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /Créer le référentiel/ })).toBeNull()
  })

  it('« Personnaliser l’affichage » : création du référentiel d’icônes, puis une icône et une couleur par valeur, enregistrées avec le type (tickets 65cacaec, 1341837e)', async () => {
    const calls = await open({
      capabilities: ['cartographie:read', 'cartographie:write', 'referentiels:write'],
      detail: {
        ...detailOf({ properties: PROPS, categories: CATS }),
        constraints: [{ property: 'canal', kind: 'referentiel', target: 'canaux', editable: true }],
        // La règle déjà réglée (ancienne section `affichage` comprise, rendue par le serveur).
        proprietes: { canal: { affichage: { valeurs: { web: { icone: 'valide', couleur: '#2e7d32' } } } } },
      },
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(await within(inspector()).findByRole('button', { name: 'Personnaliser l’affichage' }))
    const dialog = await screen.findByRole('dialog', { name: 'Affichage de « canal »' })
    expect(await within(dialog).findByText('Le référentiel d’icônes n’existe pas encore dans cet espace.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Icône de web' })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Créer le référentiel d’icônes' }))
    const icon = await within(dialog).findByRole('button', { name: 'Icône de boutique' })
    await waitFor(() => expect(icon).toBeEnabled())
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/cartographie/icones'))).toBe(true)
    // La règle enregistrée se retrouve ; on en ajoute une sur « boutique ».
    expect(within(dialog).getByRole('button', { name: 'Icône de web' })).toHaveTextContent('Validé')
    // Le menu montre les icônes dessinées (Gael : « Il faut les icones dans le menu »).
    await user.click(icon)
    const menu = within(dialog).getByRole('listbox', { name: 'Icône de boutique' })
    expect(within(menu).getByRole('option', { name: 'Refus' }).querySelector('svg path')).toHaveAttribute('d', 'M6 6l12 12')
    await user.click(within(menu).getByRole('option', { name: 'Refus' }))
    expect(within(dialog).queryByRole('listbox')).toBeNull()
    fireEvent.input(within(dialog).getByLabelText('Couleur de boutique'), { target: { value: '#c62828' } })
    expect(within(dialog).getAllByRole('img', { name: 'Refus' })[0]).toHaveAttribute('fill', '#c62828')
    // « Appliquer » : le réglage va dans le type en mémoire, envoyé par « Enregistrer ».
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(screen.queryByRole('dialog', { name: 'Affichage de « canal »' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT' && c.path.includes('/affichage'))).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const sent = JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!)
    expect(sent.proprietes.canal.affichage).toEqual({
      valeurs: {
        web: { icone: 'valide', couleur: '#2e7d32' },
        boutique: { icone: 'refus', couleur: '#c62828' },
      },
    })
  })

  it('« Personnaliser l’affichage » : absent pour un texte sans énumération ni contrainte « Référentiel » enregistrée, présent pour une énumération (tickets 65cacaec, 1341837e)', async () => {
    await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir date_de_debut' }))
    await within(inspector()).findByRole('button', { name: 'Voir l’exhaustivité de la propriété' })
    expect(within(inspector()).queryByRole('button', { name: 'Personnaliser l’affichage' })).toBeNull()
    // `canal` porte une énumération : une ligne par valeur, dans l'ordre de l'énumération.
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(await within(inspector()).findByRole('button', { name: 'Personnaliser l’affichage' }))
    const dialog = await screen.findByRole('dialog', { name: 'Affichage de « canal »' })
    expect(within(dialog).getAllByRole('row').slice(1).map((r) => r.querySelector('.mono')?.textContent)).toEqual(['site', 'magasin', 'telephone'])
  })

  it('« Champ calculé » : case, template JSLT et mode ; envoyé avec le type ; aussi sur « nom » (ticket 3846b80d)', async () => {
    const calls = await open({ detail: { ...detailOf({ properties: PROPS, categories: CATS }) } })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.click(await within(inspector()).findByRole('checkbox', { name: 'Calculer cette valeur' }))
    const editor = await within(inspector()).findByRole('textbox', { name: 'Template JSLT du champ calculé' })
    await user.type(editor, '$.nom')
    await user.selectOptions(within(inspector()).getByRole('combobox', { name: 'Recalcul' }), 'une_fois')
    expect(row('computed')).toHaveClass('modified')
    // Propriété de base : la ligne « nom » ouvre son seul calcul.
    await user.click(screen.getByText('nom', { selector: 'td' }))
    await user.click(await within(inspector()).findByRole('checkbox', { name: 'Calculer cette valeur' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Template JSLT du champ calculé' }), '$.cle')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = JSON.parse(calls.filter((c) => c.method === 'PUT').at(-1)!.body!)
    expect(put.computed).toEqual(
      expect.arrayContaining([
        { property: 'canal', template: '$.nom', mode: 'une_fois' },
        { property: 'nom', template: '$.cle', mode: 'chaque_enregistrement' },
      ]),
    )
  })

  it('sans propriété choisie : un message invite à en choisir une', async () => {
    await open()
    expect(within(inspector()).getByText('Choisissez une propriété dans la liste pour voir ses réglages.')).toBeInTheDocument()
  })

  it('un texte : seulement catégorie, libellé, aide (ticket 77e13556), valeur par défaut, plusieurs lignes, affichage (ticket 95fec2d9) et contrôle (critère 1)', async () => {
    await open()
    await userEvent.setup().click(screen.getByRole('button', { name: 'choisir date_de_debut' }))
    expect(within(inspector()).getByRole('heading', { name: /date_de_debut/ })).toHaveTextContent('Texte')
    expect(rows()).toEqual(['category', 'constraint', 'computed', 'title', 'description', 'default', 'x-multiline', 'x-indexed', 'display', 'control', 'condition'])
    expect(within(inspector()).getByRole('combobox', { name: 'Catégorie' })).toHaveValue('planning')
    expect(row('control')).toHaveTextContent('Date (auto)')
    // Libellés en français, aide sous le libellé ; ni recherche, ni sections repliables.
    expect(row('title')).toHaveTextContent('Libellé affiché de la propriété.')
    expect(within(inspector()).queryByRole('searchbox')).not.toBeInTheDocument()
    expect(within(inspector()).queryByRole('button', { name: /Définition|Contraintes/ })).not.toBeInTheDocument()
    // Le contrôle d'un texte se choisit (tickets 06e46d8b, 39c5e8f0, 04b3b489) : automatique,
    // lien, e-mail ou gabarit, pas de jauge.
    await userEvent.setup().click(within(inspector()).getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    // Une date : la date relative en plus (ticket e16e6698), cinq choix dans une liste.
    expect(within(row('control')).getAllByRole('option').map((o) => o.textContent).filter((t) => t !== '—')).toEqual([
      'Date (auto)',
      'Lien (URL)',
      'E-mail',
      'Lien par gabarit',
      'Date relative',
    ])
  })

  it('un nombre : pas de « Plusieurs lignes » ; une liste : pas de valeur par défaut (critère 2)', async () => {
    const props = { ...PROPS, mots: { type: 'array', items: { type: 'string' } } }
    await open({ detail: detailOf({ properties: props, categories: CATS }) })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    expect(within(inspector()).getByRole('heading', { name: /niveau/ })).toHaveTextContent('Nombre entier')
    // Un entier : son unité (ticket 8c442f92).
    expect(rows()).toEqual(['category', 'constraint', 'computed', 'title', 'description', 'default', 'x-indexed', 'control', 'unite', 'unitePosition', 'condition'])
    await user.click(screen.getByRole('button', { name: 'choisir mots' }))
    expect(rows()).toEqual(['category', 'constraint', 'computed', 'title', 'description', 'x-indexed', 'control', 'condition'])
  })

  it('choisir une catégorie, puis « Sans catégorie » : seul le fichier d’extension change (critère 3)', async () => {
    const calls = await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.selectOptions(within(inspector()).getByRole('combobox', { name: 'Catégorie' }), 'Vente')
    expect(row('category').className).toContain('modified')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual(documentOf(PROPS))
    expect(lastCategories(calls)?.properties).toEqual({ date_de_debut: 'planning', canal: 'vente' })
    await user.click(screen.getByRole('button', { name: 'choisir date_de_debut' }))
    await user.selectOptions(within(inspector()).getByRole('combobox', { name: 'Catégorie' }), 'Sans catégorie')
    expect(within(inspector()).getByRole('combobox', { name: 'Catégorie' })).toHaveValue('')
  })

  it('« Nouvelle catégorie… » : créée, la propriété y est rangée ; un identifiant pris est refusé (critère 4)', async () => {
    const calls = await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    await user.selectOptions(within(inspector()).getByRole('combobox', { name: 'Catégorie' }), '+ Nouvelle catégorie…')
    const form = within(inspector()).getByRole('group', { name: 'Nouvelle catégorie' })
    await user.type(within(form).getByLabelText('Libellé'), 'Planning')
    expect(form).toHaveTextContent('Une catégorie porte déjà le slug « planning ».')
    expect(within(form).getByRole('button', { name: 'Créer' })).toBeDisabled()
    await user.clear(within(form).getByLabelText('Libellé'))
    await user.type(within(form).getByLabelText('Libellé'), 'Canaux')
    await user.click(within(form).getByRole('button', { name: 'Créer' }))
    expect(within(inspector()).getByRole('combobox', { name: 'Catégorie' })).toHaveValue('canaux')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastCategories(calls)).not.toBeNull())
    expect(lastCategories(calls)?.categories).toEqual([...CATS.categories, { slug: 'canaux', label: 'Canaux' }])
    expect(lastCategories(calls)?.properties).toEqual({ date_de_debut: 'planning', canal: 'canaux' })
  })

  it('libellé et valeur par défaut : le YAML les montre aussitôt, trait « modifié », Enregistrer les envoie (critère 5)', async () => {
    const calls = await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Libellé' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Libellé' }), 'Niveau de priorité{Enter}')
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Valeur par défaut' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Valeur par défaut' }), '3{Enter}')
    const yaml = (screen.getByLabelText('YAML') as HTMLTextAreaElement).value
    expect(yaml).toContain('title: Niveau de priorité')
    expect(yaml).toContain('default: 3')
    expect(row('title').className).toContain('modified')
    expect(within(inspector()).getByText('Niveau de priorité', { selector: '.pg-head-doc' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect((lastPut(calls)!.properties as Record<string, unknown>).niveau).toEqual({
      type: 'integer',
      minimum: 1,
      title: 'Niveau de priorité',
      default: 3,
    })
  })

  it('une valeur par défaut hors des règles : refusée sous le champ, rien n’est écrit, Enregistrer refusé (critère 5)', async () => {
    await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Valeur par défaut' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Valeur par défaut' }), '0{Enter}')
    expect(row('default')).toHaveTextContent('Valeur par défaut hors des règles de la propriété.')
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).not.toContain('default')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('un mot-clé écrit à la main : « Autres réglages », en lecture seule, gardé à l’enregistrement (critère 6)', async () => {
    const props = { ...PROPS, canal: { ...PROPS.canal, examples: ['site'] } }
    const calls = await open({ detail: detailOf({ properties: props, categories: CATS }) })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    const other = within(inspector()).getByRole('region', { name: 'Autres réglages, à modifier dans le YAML' })
    expect(within(other).getByTestId('pg-row-extra:examples')).toHaveTextContent('examples')
    expect(within(other).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    await user.click(within(inspector()).getByRole('button', { name: 'Modifier Libellé' }))
    await user.type(within(inspector()).getByRole('textbox', { name: 'Libellé' }), 'Canal{Enter}')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect((lastPut(calls)!.properties as Record<string, unknown>).canal).toEqual({
      ...props.canal,
      title: 'Canal',
    })
  })

  it('modifier le YAML à la main : l’Inspecteur suit', async () => {
    await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    const edited = documentOf({ ...PROPS, canal: { ...PROPS.canal, title: 'Canal de vente' } })
    const textarea = screen.getByLabelText('YAML')
    await user.clear(textarea)
    await user.click(textarea)
    await user.paste(stringify(edited))
    expect(row('title')).toHaveTextContent('Canal de vente')
  })

  it('une valeur d’énumération retirée à gauche et utilisée : refus du serveur affiché dans l’Inspecteur', async () => {
    await open({
      putError: {
        error: 'carto_type_objects_invalid',
        error_args: {
          objects: 1,
          problems: [{ path: 'cartographie/objets/processus-de-vente/PRC-A.yaml', code: 'property_invalid', field: 'canal', detail: "'telephone' is not one of" }],
        },
      },
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir canal' }))
    visualChange.current = (m) => {
      const props = m.properties as Record<string, unknown>
      return { ...m, properties: { ...props, canal: { type: 'string', enum: ['site', 'magasin'] } } }
    }
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const alert = await within(inspector()).findByRole('alert')
    expect(alert).toHaveTextContent('PRC-A')
    expect(alert).toHaveTextContent('valeur invalide pour le nouveau schéma')
  })

  it('une propriété renommée dans la liste reste montrée dans l’Inspecteur', async () => {
    await open()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'choisir niveau' }))
    visualChange.current = (m) => {
      const props = m.properties as Record<string, unknown>
      return { ...m, properties: { date_de_debut: props.date_de_debut, priorite: props.niveau, canal: props.canal } }
    }
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(within(inspector()).getByRole('heading', { name: /priorite/ })).toBeInTheDocument()
  })

  it('sans le droit « Cartographie : modifier » : Inspecteur en lecture (critère 7)', async () => {
    await open({ capabilities: ['cartographie:read'] })
    await userEvent.setup().click(screen.getByRole('button', { name: 'choisir niveau' }))
    expect(within(inspector()).getByRole('combobox', { name: 'Catégorie' })).toBeDisabled()
    expect(within(inspector()).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(within(inspector()).queryByRole('option', { name: '+ Nouvelle catégorie…' })).not.toBeInTheDocument()
  })
})

describe('Cartographie — écarts de relations caducs (ticket 18f04aa8)', () => {
  const stale = { path: 'cartographie/types/processus-de-vente.schema.yaml', code: 'relations_relation_unknown', detail: 'composition', field: 'x-relations/desactivees/composition' }

  it('le message devient un bouton « Corriger » ; le clic corrige le fichier et le message disparaît', async () => {
    const calls = setup({ detail: { ...detailOf(), problems: [stale] } })
    const user = userEvent.setup()
    expect(await screen.findByText(/type de relation absent de l’espace — « composition »/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Corriger : retirer cet écart du fichier du type' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/relations/correction'))).toBe(true))
    await waitFor(() => expect(screen.queryByText(/« composition »/)).not.toBeInTheDocument())
  })

  // Ticket c945c778 : « Corriger » est cliqué justement quand un enregistrement vient d'être
  // refusé, donc avec des modifications en attente ; il ne doit pas les effacer.
  describe('avec des modifications non enregistrées (ticket c945c778)', () => {
    // Un écart caduc (composition) et un écart encore valable (flux), qui doit rester.
    const relations = (...entries: { relation: string; cibles: string[] }[]) => ({ desactivees: entries })
    const FLUX = { relation: 'flux', cibles: ['application'] }
    const withStale = { ...documentOf(), 'x-relations': relations({ relation: 'composition', cibles: ['application'] }, FLUX) }
    const fixed = { ...documentOf(), 'x-relations': relations(FLUX) }
    const before = { ...detailOf(), document: withStale, yaml: stringify(withStale), problems: [stale] }
    const after = { ...detailOf(), document: fixed, yaml: stringify(fixed) }

    async function renamed(calls: ReturnType<typeof setup>) {
      const user = userEvent.setup()
      await screen.findByRole('heading', { name: 'Processus de vente' })
      await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
      const input = screen.getByLabelText('Libellé')
      await user.clear(input)
      await user.type(input, 'Vente{enter}')
      await user.click(screen.getByRole('button', { name: 'Corriger : retirer cet écart du fichier du type' }))
      await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/relations/correction'))).toBe(true))
      await waitFor(() => expect(screen.queryByText(/« composition »/)).not.toBeInTheDocument())
      return user
    }

    it('le libellé modifié survit à la relecture du type corrigé, « Enregistrer » reste actif (critère 1)', async () => {
      const calls = setup({ detail: before, repaired: after })
      await renamed(calls)
      expect(screen.getByRole('heading', { name: 'Vente' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
    })

    it('l’enregistrement qui suit part avec la modification et sans l’écart retiré, l’autre écart gardé (critère 3)', async () => {
      const calls = setup({ detail: before, repaired: after })
      const user = await renamed(calls)
      await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
      await waitFor(() => expect(lastPut(calls)).not.toBeNull())
      expect(lastPut(calls)).toEqual({ ...fixed, title: 'Vente' })
    })

    it('type non modifié : la correction relue remplace le document comme avant (critère 2)', async () => {
      const calls = setup({ detail: before, repaired: after })
      const user = userEvent.setup()
      await screen.findByRole('heading', { name: 'Processus de vente' })
      await user.click(screen.getByRole('button', { name: 'Corriger : retirer cet écart du fichier du type' }))
      await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/relations/correction'))).toBe(true))
      await waitFor(() => expect(screen.queryByText(/« composition »/)).not.toBeInTheDocument())
      expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    })
  })

  it('sans le droit de modifier : le message seul, sans bouton', async () => {
    setup({ capabilities: ['cartographie:read'], detail: { ...detailOf(), problems: [stale] } })
    expect(await screen.findByText(/« composition »/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Corriger/ })).not.toBeInTheDocument()
  })
})

describe('Cartographie — diagrammes associables d’un type (ticket 2e089666)', () => {
  afterEach(() => vi.unstubAllGlobals())

  const DETAIL_CATALOG = {
    ...CATALOG,
    types: [
      { ...CATALOG.types[0], details: ['bpmn', 'dmn'] },
      { name: 'BusinessActor', kind: 'element', layer: 'business', label: 'Acteur métier', definition: 'Déf.', icon: ICON, attributes: [], relations: [], details: [] },
      CATALOG.types[1],
    ],
  }
  const PROCESSES = ['BPMN-VENTE', 'BPMN-RETOUR', 'BPMN-AVOIR'].map((key, i) => ({
    standard: 'bpmn',
    key,
    name: ['Vente en ligne', 'Retour client', 'Avoir'][i],
    detail_of: `processus-de-vente/PRC-${i}`,
  }))
  /** Un processus métier qui accepte BPMN, avec trois processus rattachés. */
  function bpmnType(declared: unknown = 'bpmn', details = ['bpmn'], documents = PROCESSES) {
    const base = detailOf()
    const document = { ...base.document, 'x-details': declared }
    return { ...base, document, yaml: stringify(document), details, detail_documents: documents }
  }
  const block = async () => screen.findByRole('region', { name: 'Diagrammes associables' })

  it('« BPMN — 3 diagrammes rattachés » ; ajouter DMN puis enregistrer : le type accepte les deux (critère 1)', async () => {
    const calls = setup({ catalog: DETAIL_CATALOG, detail: bpmnType() })
    const section = await block()
    expect(within(section).getByText('BPMN — 3 diagrammes rattachés')).toBeInTheDocument()
    // Seuls les genres permis par le type ArchiMate, pas déjà acceptés : DMN.
    const choice = within(section).getByLabelText('Genre de diagramme à ajouter')
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual(['DMN (décision)'])
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Ajouter' }))
    expect(within(section).getByText('DMN — 0 diagramme rattaché')).toBeInTheDocument()
    expect(within(section).queryByLabelText('Genre de diagramme à ajouter')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-details']).toEqual(['bpmn', 'dmn'])
  })

  it('retirer BPMN, qui a des processus rattachés : refusé, avec un lien vers chacun (critère 2)', async () => {
    setup({ catalog: DETAIL_CATALOG, detail: bpmnType() })
    const section = await block()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Retirer BPMN' }))
    const alert = within(section).getByRole('alert')
    expect(alert).toHaveTextContent('BPMN ne peut pas être retiré : 3 diagrammes sont rattachés')
    expect(within(alert).getByRole('link', { name: 'Vente en ligne' })).toHaveAttribute('href', '/cartographie/processus/BPMN-VENTE')
    expect(within(alert).getAllByRole('link')).toHaveLength(3)
    // Rien n'a changé : BPMN reste, il n'y a rien à enregistrer.
    expect(within(section).getByText('BPMN — 3 diagrammes rattachés')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('retirer un genre sans diagramme rattaché : accepté, la valeur seule reste écrite seule (critère 3)', async () => {
    const calls = setup({ catalog: DETAIL_CATALOG, detail: bpmnType(['bpmn', 'dmn'], ['bpmn', 'dmn']) })
    const section = await block()
    expect(within(section).getByText('DMN — 0 diagramme rattaché')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Retirer DMN' }))
    expect(within(section).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(section).queryByText(/^DMN —/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-details']).toBe('bpmn')
  })

  it('retirer le dernier genre écrit une liste vide (une clé absente garderait le fichier)', async () => {
    const calls = setup({ catalog: DETAIL_CATALOG, detail: bpmnType('bpmn', ['bpmn'], []) })
    const section = await block()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Retirer BPMN' }))
    expect(within(section).getByText('Ce type n’accepte encore aucun diagramme.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-details']).toEqual([])
  })

  it('Acteur métier : aucun genre proposé, « Aucun diagramme associable pour ce type ArchiMate » (critère 4)', async () => {
    const base = detailOf()
    const document = { ...base.document, title: 'Acteur métier', 'x-archimate': 'BusinessActor' }
    setup({
      catalog: DETAIL_CATALOG,
      detail: { ...base, title: 'Acteur métier', archimate: 'BusinessActor', document, yaml: stringify(document), details: [], detail_documents: [] },
    })
    const section = await block()
    expect(within(section).getByText('Aucun diagramme associable pour ce type ArchiMate')).toBeInTheDocument()
    expect(within(section).queryByLabelText('Genre de diagramme à ajouter')).not.toBeInTheDocument()
    expect(within(section).queryByRole('button')).not.toBeInTheDocument()
  })

  it('ancien processus métier sans x-details : le bloc montre BPMN, lu par le serveur (critère 6)', async () => {
    const base = detailOf()
    const calls = setup({ catalog: DETAIL_CATALOG, detail: { ...base, details: ['bpmn'], detail_documents: PROCESSES.slice(0, 1) } })
    const section = await block()
    expect(within(section).getByText('BPMN — 1 diagramme rattaché')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Ajouter' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)!['x-details']).toEqual(['bpmn', 'dmn'])
  })

  it('sans « Cartographie : modifier » : le bloc est en lecture seule (critère 7)', async () => {
    setup({ capabilities: ['cartographie:read'], catalog: DETAIL_CATALOG, detail: bpmnType() })
    const section = await block()
    expect(within(section).getByText('BPMN — 3 diagrammes rattachés')).toBeInTheDocument()
    expect(within(section).queryByRole('button')).not.toBeInTheDocument()
    expect(within(section).queryByLabelText('Genre de diagramme à ajouter')).not.toBeInTheDocument()
  })

  it('refus du serveur (carto_type_details_in_use) : le message et un lien vers chaque document', async () => {
    setup({
      catalog: DETAIL_CATALOG,
      detail: bpmnType(['bpmn', 'dmn'], ['bpmn', 'dmn'], []),
      putError: {
        error: 'carto_type_details_in_use',
        error_args: { slug: 'processus-de-vente', documents: [{ standard: 'dmn', key: 'DMN-REMISE', name: 'Remise', detail_of: 'processus-de-vente/PRC-0' }] },
      },
    })
    const section = await block()
    const user = userEvent.setup()
    await user.click(within(section).getByRole('button', { name: 'Retirer DMN' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/Ce genre de diagramme ne peut pas être retiré du type/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Remise' })).toHaveAttribute('href', '/cartographie/decisions/DMN-REMISE')
  })
})

describe('Cartographie — trigramme du type dans le Résumé (ticket 68e9dbd1)', () => {
  function withTrigram(trigram: string) {
    const base = detailOf()
    const document = { ...base.document, ...(trigram ? { 'x-trigram': trigram } : {}) }
    return {
      ...base,
      trigram,
      document,
      yaml: stringify(document),
      space_types: [
        { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', trigram: 'APP' },
        { slug: 'processus-de-vente', title: 'Processus de vente', archimate: 'BusinessProcess', trigram },
      ],
    }
  }

  it('type sans trigramme : le champ est signalé « à saisir », l’enregistrement d’autre chose reste possible, puis le trigramme s’écrit', async () => {
    const calls = setup({ detail: withTrigram('') })
    const user = userEvent.setup()
    const field = await screen.findByRole('textbox', { name: 'Trigramme' })
    expect(field).toHaveValue('')
    expect(screen.getByText('Ce type n’a pas encore de trigramme : à saisir.')).toBeInTheDocument()
    await user.type(field, 'app')
    expect(screen.getByText('Trigramme déjà porté par le type Application (application).')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.clear(field)
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled() // rien à enregistrer
    await user.type(field, 'pv1')
    expect(screen.getByText('Exactement trois lettres A-Z (ex. APP), sans chiffre ni accent.')).toBeInTheDocument()
    await user.clear(field)
    await user.type(field, 'prv')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...documentOf(), 'x-trigram': 'prv' })
  })

  it('type qui a un trigramme : affiché en lecture seule, sans champ de saisie (phase 2, ticket 590b2342)', async () => {
    setup({ detail: withTrigram('PRV') })
    const shown = await screen.findByLabelText('Trigramme', { selector: 'span' })
    expect(shown).toHaveTextContent('PRV')
    expect(screen.queryByRole('textbox', { name: 'Trigramme' })).not.toBeInTheDocument()
    expect(screen.getByText('Le trigramme d’un type ne change plus une fois enregistré.')).toBeInTheDocument()
    expect(screen.queryByText('Ce type n’a pas encore de trigramme : à saisir.')).not.toBeInTheDocument()
  })

  it('trigramme enregistré en doublon (écrit à la main) : il reste saisissable pour être corrigé', async () => {
    const detail = withTrigram('APP')
    setup({ detail })
    expect(await screen.findByRole('textbox', { name: 'Trigramme' })).toHaveValue('APP')
  })

  it('type sans trigramme : une fois enregistré, le trigramme passe en lecture seule', async () => {
    const calls = setup({ detail: withTrigram(''), putResult: withTrigram('PRV') })
    const user = userEvent.setup()
    await user.type(await screen.findByRole('textbox', { name: 'Trigramme' }), 'prv')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(await screen.findByLabelText('Trigramme', { selector: 'span' })).toHaveTextContent('PRV')
    expect(screen.queryByRole('textbox', { name: 'Trigramme' })).not.toBeInTheDocument()
  })

  it('refus du serveur : montré sous le champ', async () => {
    setup({
      detail: withTrigram(''),
      putError: {
        error: 'carto_type_invalid',
        error_args: { problems: [{ path: 'cartographie/types/processus-de-vente.schema.yaml', code: 'type_trigram_taken', field: 'x-trigram', detail: 'Vente (vente)' }] },
      },
    })
    const user = userEvent.setup()
    await user.type(await screen.findByRole('textbox', { name: 'Trigramme' }), 'ven')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect((await screen.findAllByText(/trigramme déjà porté par le type Vente \(vente\)/)).length).toBeGreaterThan(0)
  })

  it('lecture seule (sans droit d’écriture) : un type sans trigramme montre un champ non modifiable', async () => {
    setup({ detail: withTrigram(''), capabilities: ['cartographie:read'] })
    expect(await screen.findByRole('textbox', { name: 'Trigramme' })).toHaveAttribute('readonly')
  })
})

// Ticket 19e6b7fe : le style du trait d'un type de relation, `x-style` de son schéma, réglé
// dans le Résumé et enregistré avec le reste du type.
describe('Style du trait d’un type de relation (ticket 19e6b7fe)', () => {
  function relationOf(style?: unknown) {
    const base = detailOf()
    const document: Record<string, unknown> = { title: 'Flux', 'x-archimate': 'Flow', 'x-trigram': 'FLX', type: 'object' }
    if (style !== undefined) document['x-style'] = style
    return { ...base, title: 'Flux', archimate: 'Flow', trigram: 'FLX', document, yaml: stringify(document) }
  }
  const zone = async () => screen.findByRole('region', { name: 'Style du trait' })

  it('choisir « Plein », une couleur et 2 px puis enregistrer : le schéma envoyé porte x-style', async () => {
    const calls = setup({ detail: relationOf() })
    const user = userEvent.setup()
    const area = await zone()
    expect(within(area).getByLabelText('Motif')).toHaveValue('')
    expect(within(area).getByText('Couleur de la notation')).toBeInTheDocument()
    await user.selectOptions(within(area).getByLabelText('Motif'), 'plein')
    await user.click(within(area).getByRole('checkbox'))
    fireEvent.input(within(area).getByLabelText('Couleur choisie', { selector: 'input[type="color"]' }), { target: { value: '#1f6feb' } })
    await user.selectOptions(within(area).getByLabelText('Épaisseur'), '2')
    const line = within(area).getByTestId('carto-relation-style-line')
    expect(line).toHaveAttribute('stroke', '#1f6feb')
    expect(line).toHaveAttribute('stroke-width', '2')
    expect(line).not.toHaveAttribute('stroke-dasharray')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...relationOf().document, 'x-style': { motif: 'plein', couleur: '#1f6feb', epaisseur: 2 } })
  })

  it('relit le réglage à l’ouverture ; revenir à la notation retire la clé', async () => {
    const calls = setup({ detail: relationOf({ motif: 'tirets', couleur: '#c0392b', epaisseur: 3 }) })
    const user = userEvent.setup()
    const area = await zone()
    expect(within(area).getByLabelText('Motif')).toHaveValue('tirets')
    expect(within(area).getByLabelText('Couleur choisie', { selector: 'input[type="color"]' })).toHaveValue('#c0392b')
    expect(within(area).getByLabelText('Épaisseur')).toHaveValue('3')
    expect(within(area).getByTestId('carto-relation-style-line')).toHaveAttribute('stroke-dasharray', '8 5')
    await user.selectOptions(within(area).getByLabelText('Motif'), '')
    await user.click(within(area).getByRole('checkbox'))
    await user.selectOptions(within(area).getByLabelText('Épaisseur'), '')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual(relationOf().document)
    expect(lastPut(calls)).not.toHaveProperty('x-style')
  })

  it('valeur écrite à la main invalide : seuls les champs valides sont montrés, et le problème est signalé', async () => {
    const detail = {
      ...relationOf({ motif: 'vague', epaisseur: 4 }),
      problems: [{ path: 'cartographie/types/processus-de-vente.schema.yaml', code: 'type_style_invalid', detail: 'vague', field: 'x-style/motif' }],
    }
    setup({ detail })
    const area = await zone()
    expect(within(area).getByLabelText('Motif')).toHaveValue('')
    expect(within(area).getByLabelText('Épaisseur')).toHaveValue('4')
    expect(screen.getByText(/style du trait invalide \(vague\).*x-style\/motif/)).toBeInTheDocument()
  })

  it('type d’élément : pas de zone « Style du trait »', async () => {
    setup()
    expect(await screen.findByRole('region', { name: 'Description' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Style du trait' })).not.toBeInTheDocument()
  })

  it('lecture seule (sans droit d’écriture) : la zone se montre sans pouvoir être modifiée', async () => {
    setup({ detail: relationOf({ motif: 'pointilles' }), capabilities: ['cartographie:read'] })
    const area = await zone()
    expect(within(area).getByLabelText('Motif')).toHaveValue('pointilles')
    expect(within(area).getByLabelText('Motif')).toBeDisabled()
    expect(within(area).getByRole('checkbox')).toBeDisabled()
    expect(within(area).getByLabelText('Épaisseur')).toBeDisabled()
  })
})

// Ticket 09a64d56 : « Voir comme un objet dans les recherches », `x-as-object` du schéma d'un
// type de relation, coché dans le Résumé et enregistré avec le reste du type.
describe('Type de relation vu comme un objet (ticket 09a64d56)', () => {
  function relationOf(asObject?: boolean) {
    const base = detailOf()
    const document: Record<string, unknown> = { title: 'Flux', 'x-archimate': 'Flow', 'x-trigram': 'FLX', type: 'object' }
    if (asObject !== undefined) document['x-as-object'] = asObject
    return { ...base, title: 'Flux', archimate: 'Flow', trigram: 'FLX', as_object: asObject === true, document, yaml: stringify(document) }
  }
  const box = async () => screen.findByRole('checkbox', { name: 'Voir comme un objet dans les recherches' })

  it('cocher puis enregistrer écrit la clé ; décocher puis enregistrer la retire', async () => {
    const calls = setup({ detail: relationOf() })
    const user = userEvent.setup()
    const checkbox = await box()
    expect(checkbox).not.toBeChecked()
    await user.click(checkbox)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...relationOf().document, 'x-as-object': true })
  })

  it('relit la case cochée à l’ouverture ; décocher retire la clé du schéma envoyé', async () => {
    const calls = setup({ detail: relationOf(true) })
    const user = userEvent.setup()
    const checkbox = await box()
    expect(checkbox).toBeChecked()
    await user.click(checkbox)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual(relationOf().document)
    expect(lastPut(calls)).not.toHaveProperty('x-as-object')
  })

  it('type d’élément : pas de case', async () => {
    setup()
    expect(await screen.findByRole('region', { name: 'Description' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Voir comme un objet dans les recherches' })).not.toBeInTheDocument()
  })

  it('lecture seule (sans droit d’écriture) : la case se montre sans pouvoir être modifiée', async () => {
    setup({ detail: relationOf(true), capabilities: ['cartographie:read'] })
    const checkbox = await box()
    expect(checkbox).toBeChecked()
    expect(checkbox).toBeDisabled()
  })

  it('valeur non booléenne écrite à la main : le problème du type est signalé', async () => {
    const detail = {
      ...relationOf(),
      problems: [{ path: 'cartographie/types/processus-de-vente.schema.yaml', code: 'type_as_object_invalid', detail: 'oui', field: 'x-as-object' }],
    }
    setup({ detail })
    expect(await screen.findByText(/vu comme un objet \(x-as-object\) : un booléen est attendu, reçu oui/)).toBeInTheDocument()
  })
})

// Feature 2299a04a : « Icône dans les séquences », `x-sequence-icon` du schéma du type, choisie
// parmi les aperçus du catalogue et enregistrée avec le reste du type.
describe('Icône d’un type dans les séquences (feature 2299a04a)', () => {
  function withIcon(icon?: string) {
    const base = detailOf()
    const document: Record<string, unknown> = { ...base.document }
    if (icon) document['x-sequence-icon'] = icon
    return { ...base, sequence_icon: icon ?? null, document, yaml: stringify(document) }
  }

  it('associer l’icône de l’espace « serveur-acme », puis « Aucune » retire la clé (critère 5)', async () => {
    const calls = setup({ detail: withIcon() })
    const user = userEvent.setup()
    const field = await screen.findByRole('radiogroup', { name: 'Icône dans les séquences' })
    expect(within(field).getByRole('radio', { name: 'Aucune' })).toBeChecked()
    await user.click(within(field).getByRole('radio', { name: 'serveur-acme' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...withIcon().document, 'x-sequence-icon': 'serveur-acme' })
  })

  it('relit l’icône du type ; « Aucune » la retire du schéma envoyé', async () => {
    const calls = setup({ detail: withIcon('serveur-acme') })
    const user = userEvent.setup()
    const field = await screen.findByRole('radiogroup', { name: 'Icône dans les séquences' })
    expect(within(field).getByRole('radio', { name: 'serveur-acme' })).toBeChecked()
    await user.click(within(field).getByRole('radio', { name: 'Aucune' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).not.toHaveProperty('x-sequence-icon')
  })

  it('sans le droit de modifier les types : le champ se montre sans pouvoir être modifié (critère 6)', async () => {
    setup({ detail: withIcon('personne'), capabilities: ['cartographie:read'] })
    const field = await screen.findByRole('radiogroup', { name: 'Icône dans les séquences' })
    expect(within(field).getByRole('radio', { name: 'personne' })).toBeChecked()
    for (const radio of within(field).getAllByRole('radio')) expect(radio).toBeDisabled()
  })
})

// Ticket de0043eb : « Associable aux sources », `x-source-owner` du schéma d'un composant ou
// service applicatif, coché dans le Résumé et enregistré avec le reste du type.
describe('Type associable aux sources (ticket de0043eb)', () => {
  function componentOf(sourceOwner?: boolean) {
    const base = detailOf()
    const document: Record<string, unknown> = { title: 'Application', 'x-archimate': 'ApplicationComponent', 'x-trigram': 'APP', type: 'object' }
    if (sourceOwner !== undefined) document['x-source-owner'] = sourceOwner
    return {
      ...base,
      title: 'Application',
      archimate: 'ApplicationComponent',
      trigram: 'APP',
      source_owner: sourceOwner === true,
      source_owner_allowed: true,
      document,
      yaml: stringify(document),
    }
  }
  const box = async () => screen.findByRole('checkbox', { name: 'Associable aux sources' })

  it('cocher écrit la clé ; décocher la retire', async () => {
    const calls = setup({ detail: componentOf() })
    const user = userEvent.setup()
    const checkbox = await box()
    expect(checkbox).not.toBeChecked()
    await user.click(checkbox)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual({ ...componentOf().document, 'x-source-owner': true })
  })

  it('relit la case cochée ; décocher retire la clé du schéma envoyé', async () => {
    const calls = setup({ detail: componentOf(true) })
    const user = userEvent.setup()
    const checkbox = await box()
    expect(checkbox).toBeChecked()
    await user.click(checkbox)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).not.toHaveProperty('x-source-owner')
  })

  it('autre élément ArchiMate : pas de case, la clé posée à la main est signalée', async () => {
    const detail = {
      ...detailOf(),
      problems: [{ path: 'cartographie/types/processus-de-vente.schema.yaml', code: 'type_source_owner_not_allowed', detail: 'BusinessProcess', field: 'x-source-owner' }],
    }
    setup({ detail })
    expect(await screen.findByText(/associable aux sources \(x-source-owner\) sur un type qui n’est ni un composant ni un service applicatif \(BusinessProcess\)/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Associable aux sources' })).not.toBeInTheDocument()
  })

  it('sans le droit de modifier les types : la case se montre sans pouvoir être modifiée', async () => {
    setup({ detail: componentOf(true), capabilities: ['cartographie:read'] })
    const checkbox = await box()
    expect(checkbox).toBeChecked()
    expect(checkbox).toBeDisabled()
  })
})

// Ticket 042e28a1 : le compagnon (ou un autre onglet) écrit sur le type pendant qu'il est
// modifié ; l'écran relit le type. La relecture remplaçait les modifications en silence.
describe('écriture faite ailleurs pendant une modification (ticket 042e28a1)', () => {
  const elsewhere = { ...detailOf(), document: documentOf({}, 'Processus ailleurs'), yaml: stringify(documentOf({}, 'Processus ailleurs')) }

  async function rename(user: ReturnType<typeof userEvent.setup>, label: string) {
    await user.click(screen.getByRole('button', { name: 'Modifier le libellé' }))
    const input = screen.getByLabelText('Libellé')
    await user.clear(input)
    await user.type(input, `${label}{enter}`)
  }

  async function writtenElsewhere(served: { current: ReturnType<typeof detailOf> }) {
    served.current = elsewhere
    await act(() => queryClient.invalidateQueries({ queryKey: ['carto-type'] }))
  }

  it('type modifié : le texte en cours reste, un message propose de recharger, « Enregistrer » reste actif (critère 1)', async () => {
    const served = { current: detailOf() }
    const calls = setup({ served })
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await rename(user, 'Vente')
    await writtenElsewhere(served)
    expect(await screen.findByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Vente' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).toEqual({ ...documentOf(), title: 'Vente' }))
  })

  it('« Recharger » abandonne les modifications et montre la version écrite ailleurs', async () => {
    const served = { current: detailOf() }
    setup({ served })
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await rename(user, 'Vente')
    await writtenElsewhere(served)
    await user.click(await screen.findByRole('button', { name: 'Recharger' }))
    expect(screen.getByRole('heading', { name: 'Processus ailleurs' })).toBeInTheDocument()
    expect(screen.queryByText(/Ce type a été modifié ailleurs/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  // Bug C10 (cause commune n° 4, ticket 83b95514) : la relecture qui suit notre propre
  // enregistrement remplaçait aussi ce qui avait été tapé pendant l'envoi.
  it('une modification faite pendant l’envoi de « Enregistrer » reste après la relecture (bug C10)', async () => {
    const served = { current: detailOf() }
    const held: { release?: () => void } = {}
    const calls = setup({ served, held })
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await rename(user, 'Vente')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(held.release).toBeDefined())
    await rename(user, 'Vente en ligne')
    await act(async () => held.release!())
    await waitFor(() => expect(lastPut(calls)).toEqual({ ...documentOf(), title: 'Vente' }))
    await waitFor(() => expect(served.current.document).toMatchObject({ title: 'Vente' }))
    // La relecture de ce qui vient d'être enregistré est passée.
    await act(() => queryClient.invalidateQueries({ queryKey: ['carto-type'] }))
    expect(screen.getByRole('heading', { name: 'Vente en ligne' })).toBeInTheDocument()
    expect(screen.queryByText(/Ce type a été modifié ailleurs/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled()
  })

  it('type non modifié : la relecture remplace le document, sans message (critère 2)', async () => {
    const served = { current: detailOf() }
    setup({ served })
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await writtenElsewhere(served)
    expect(await screen.findByRole('heading', { name: 'Processus ailleurs' })).toBeInTheDocument()
    expect(screen.queryByText(/Ce type a été modifié ailleurs/)).not.toBeInTheDocument()
  })

  it('identifiant généré modifié : la relecture le garde, avec le même message (reste de la Réalisation)', async () => {
    const DEFAULT_PRV = 'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("prv"), 5, "0")])))'
    const base = detailOf()
    const document = { ...base.document, 'x-trigram': 'PRV' }
    const served = { current: { ...base, trigram: 'PRV', document, yaml: stringify(document) } as ReturnType<typeof detailOf> }
    setup({ served })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Calculer la clé des nouveaux objets par une règle' }))
    expect(await screen.findByRole('textbox', { name: 'Formule de la clé' })).toHaveValue(DEFAULT_PRV)
    // Ailleurs, une autre règle est enregistrée sur le type.
    served.current = { ...served.current, identifiant: { actif: true, formule: '"AUTRE"' } } as ReturnType<typeof detailOf>
    await act(() => queryClient.invalidateQueries({ queryKey: ['carto-type'] }))
    expect(await screen.findByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Formule de la clé' })).toHaveValue(DEFAULT_PRV)
    await user.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(screen.getByRole('textbox', { name: 'Formule de la clé' })).toHaveValue('"AUTRE"')
  })

  it('après un enregistrement de l’écran : la relecture remplace le texte, sans message (critère 3)', async () => {
    const calls = setup({ putResult: elsewhere })
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Processus de vente' })
    await rename(user, 'Vente')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(await screen.findByRole('heading', { name: 'Processus ailleurs' })).toBeInTheDocument()
    expect(screen.queryByText(/Ce type a été modifié ailleurs/)).not.toBeInTheDocument()
  })
})

describe('Identifiant généré dans le Résumé (ticket 7734ac1c)', () => {
  const ACTIVE = 'Calculer la clé des nouveaux objets par une règle'
  const DEFAULT_PRV = 'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("prv"), 5, "0")])))'
  function withTrigram() {
    const base = detailOf()
    const document = { ...base.document, 'x-trigram': 'PRV' }
    return { ...base, trigram: 'PRV', document, yaml: stringify(document) }
  }
  function lastBody(calls: { method: string; path: string; body?: string }[]) {
    const put = calls.filter((c) => c.method === 'PUT').at(-1)
    return put ? (JSON.parse(put.body!) as Record<string, unknown>) : null
  }

  it('critère 1 : activer la case préremplit la formule par défaut ; « Enregistrer » l’envoie avec le type', async () => {
    const calls = setup({ detail: withTrigram() })
    const user = userEvent.setup()
    const box = await screen.findByRole('checkbox', { name: ACTIVE })
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(box)
    expect(await screen.findByRole('textbox', { name: 'Formule de la clé' })).toHaveValue(DEFAULT_PRV)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastBody(calls)).not.toBeNull())
    expect(lastBody(calls)!.identifiant).toEqual({ actif: true, formule: DEFAULT_PRV })
  })

  it('un enregistrement qui ne touche pas la règle ne l’envoie pas (le serveur garde celle du fichier)', async () => {
    const calls = setup({ detail: { ...withTrigram(), identifiant: { actif: true, formule: DEFAULT_PRV } } as ReturnType<typeof detailOf> })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Modifier le libellé' }))
    const input = screen.getByLabelText('Libellé')
    await user.clear(input)
    await user.type(input, 'Vente{enter}')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(lastBody(calls)).not.toBeNull())
    expect(lastBody(calls)).not.toHaveProperty('identifiant')
  })

  it('critère 4 : formule refusée à l’enregistrement, le message s’affiche sous le champ', async () => {
    setup({
      detail: withTrigram(),
      putError: {
        error: 'carto_type_invalid',
        error_args: {
          problems: [
            { path: 'cartographie/types/processus-de-vente.extend.yaml', code: 'key_rule_function_unknown', detail: 'inconnue', field: 'formule' },
          ],
        },
      },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: ACTIVE }))
    const editor = await screen.findByRole('textbox', { name: 'Formule de la clé' })
    await user.clear(editor)
    await user.type(editor, 'inconnue(1)')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const region = screen.getByRole('region', { name: 'Identifiant généré' })
    expect(await within(region).findByRole('alert')).toHaveTextContent('fonction inconnue : inconnue')
  })

  it('critère 7 : sans le droit de modifier, le réglage se lit sans case à cocher', async () => {
    setup({ capabilities: ['cartographie:read'], detail: { ...withTrigram(), identifiant: { actif: false, formule: DEFAULT_PRV } } as ReturnType<typeof detailOf> })
    const region = await screen.findByRole('region', { name: 'Identifiant généré' })
    expect(within(region).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(region).getByText(`${ACTIVE} : Non`)).toBeInTheDocument()
    expect(within(region).getByRole('textbox', { name: 'Formule de la clé' })).toHaveAttribute('readonly')
  })
})
