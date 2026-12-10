import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoObjectPage } from './CartoObjectPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({ default: () => <div /> }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const el = (name: string, label: string, extra: Record<string, unknown> = {}) => ({ name, kind: 'element', layer: 'business', label, definition: `Définition de ${label}.`, icon: ICON, attributes: [], relations: [], verbs: { out: '', in: '' }, ...extra })
const rel = (name: string, label: string, out: string, inn: string, extra: Record<string, unknown> = {}) => el(name, label, { kind: 'relation', layer: '', verbs: { out, in: inn }, ...extra })
const ACCES_ATTR = { name: 'acces', label: 'Sens de l’accès', type: 'string', values: [{ value: 'Read', label: 'lecture' }, { value: 'Write', label: 'écriture' }, { value: 'ReadWrite', label: 'lecture-écriture' }], unset: 'non précisé' }
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'business', label: 'Métier' }],
  base: [],
  types: [
    el('BusinessActor', 'Acteur métier'),
    el('BusinessProcess', 'Processus métier'),
    el('BusinessObject', 'Objet métier'),
    rel('Access', 'Accès', 'accède à', 'accédé par', { attributes: [ACCES_ATTR] }),
    rel('Assignment', 'Affectation', 'affecté à', 'mené par'),
    rel('Association', 'Association', 'associé à', 'associé à'),
    rel('Flow', 'Flux', 'transmet à', 'reçoit de'),
  ],
}
const TYPES = [
  { slug: 'acteur', title: 'Acteur', archimate: 'BusinessActor', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'processus', title: 'Processus de vente', archimate: 'BusinessProcess', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'document', title: 'Document métier', archimate: 'BusinessObject', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'acces', title: 'Accès', archimate: 'Access', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'affectation', title: 'Affectation', archimate: 'Assignment', path: 'p', properties: 0, objects: 0, state: null },
  { slug: 'association', title: 'Association', archimate: 'Association', path: 'p', properties: 0, objects: 1, state: null },
  { slug: 'flux', title: 'Flux', archimate: 'Flow', path: 'p', properties: 0, objects: 1, state: null },
]
const summary = (key: string, type: string, type_title: string, archimate: string, name: string, extra: Record<string, unknown> = {}) => ({ key, type, ref: `${type}/${key}`, type_title, archimate, name, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null, ...extra })
const OBJECTS = [
  summary('ACT-CLIENT', 'acteur', 'Acteur', 'BusinessActor', 'Client'),
  summary('PRC-PRISE-COMMANDE', 'processus', 'Processus de vente', 'BusinessProcess', 'Prise de commande'),
  summary('OBJ-COMMANDE', 'document', 'Document métier', 'BusinessObject', 'Commande'),
  summary('REL-FLUX', 'flux', 'Flux', 'Flow', 'Transmet au paiement', { is_relation: true }),
  summary('REL-ECRIT', 'acces', 'Accès', 'Access', 'Écrit la commande', { is_relation: true }),
]
const ACCES_SCHEMA = { type: 'object', additionalProperties: false, properties: { acces: { type: 'string', title: 'Sens', 'x-archimate': true, enum: ['Read', 'Write', 'ReadWrite'], 'x-labels': { Read: 'lecture', Write: 'écriture', ReadWrite: 'lecture-écriture' }, 'x-unset': 'non précisé' } } }
const EMPTY_SCHEMA = { type: 'object', additionalProperties: false, properties: {} }
const choice = (slug: string, title: string, archimate: string, schema = EMPTY_SCHEMA) => ({ slug, title, archimate, object_schema: schema })
// Ce que les règles d'ArchiMate permettent pour chaque couple (source, cible).
const PERMITTED: Record<string, { archimate: string[]; types: ReturnType<typeof choice>[] }> = {
  'acteur/ACT-CLIENT>processus/PRC-PRISE-COMMANDE': { archimate: ['Assignment', 'Serving', 'Triggering', 'Flow', 'Association'], types: [choice('affectation', 'Affectation', 'Assignment'), choice('association', 'Association', 'Association'), choice('flux', 'Flux', 'Flow')] },
  'document/OBJ-COMMANDE>flux/REL-FLUX': { archimate: ['Association'], types: [choice('association', 'Association', 'Association')] },
  'processus/PRC-PRISE-COMMANDE>document/OBJ-COMMANDE': { archimate: ['Access', 'Association'], types: [choice('acces', 'Accès', 'Access', ACCES_SCHEMA), choice('association', 'Association', 'Association')] },
}
const objectDetail = (key: string, name: string, type: string, type_title: string, archimate: string, relations = { outgoing: [] as unknown[], incoming: [] as unknown[] }) => ({ key, type, ref: `${type}/${key}`, type_title, archimate, name, documentation: '', properties: {}, source: null, target: null, path: 'p', schema: EMPTY_SCHEMA, relations, dates: null, state: null, problems: [] })
const ECRIT_ROW = { key: 'REL-ECRIT', ref: 'acces/REL-ECRIT', name: 'Écrit la commande', type: 'acces', type_title: 'Accès', archimate: 'Access', properties: { acces: 'Write' }, other: { key: 'OBJ-COMMANDE', ref: 'document/OBJ-COMMANDE', name: 'Commande', type_title: 'Document métier', exists: true } }

type Call = { method: string; path: string; body?: string }

// Les types vers lesquels la source peut être reliée (`cibles-permises`, Gael 01/12) ;
// par défaut, tous.
function setup(url: string, options: { reachable?: string[]; listLags?: boolean } = {}) {
  const calls: Call[] = []
  const created: ReturnType<typeof summary>[] = []
  let ecrit: Record<string, unknown> = {
    ...objectDetail('REL-ECRIT', 'Écrit la commande', 'acces', 'Accès', 'Access', {
      outgoing: [],
      incoming: [{ key: 'REL-NOTE', ref: 'association/REL-NOTE', name: 'Note', type: 'association', type_title: 'Association', archimate: 'Association', properties: {}, other: { key: 'OBJ-COMMANDE', ref: 'document/OBJ-COMMANDE', name: 'Commande', type_title: 'Document métier', exists: true } }],
    }),
    properties: { acces: 'Write' },
    schema: ACCES_SCHEMA,
    source: 'processus/PRC-PRISE-COMMANDE',
    target: 'document/OBJ-COMMANDE',
    ends: {
      source: { key: 'PRC-PRISE-COMMANDE', ref: 'processus/PRC-PRISE-COMMANDE', name: 'Prise de commande', type_title: 'Processus de vente', archimate: 'BusinessProcess', is_relation: false, exists: true },
      target: { key: 'OBJ-COMMANDE', ref: 'document/OBJ-COMMANDE', name: 'Commande', type_title: 'Document métier', archimate: 'BusinessObject', is_relation: false, exists: true },
    },
    rule: ['Access', 'Association'],
  }
  let prise = objectDetail('PRC-PRISE-COMMANDE', 'Prise de commande', 'processus', 'Processus de vente', 'BusinessProcess', { outgoing: [ECRIT_ROW], incoming: [] })
  vi.stubGlobal(
    'fetch',
    vi.fn((raw: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const [path, query] = raw.split('?')
      calls.push({ method, path: raw, body: init?.body as string | undefined })
      let body: unknown = {}
      const permitted = /\/objets\/([^/]+\/[^/]+)\/relations-permises$/.exec(path)
      const reachable = /\/objets\/[^/]+\/[^/]+\/cibles-permises$/.test(path)
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types`) body = { readonly: false, types: TYPES }
      else if (reachable) body = { types: options.reachable ?? TYPES.map((t) => t.slug) }
      else if (permitted) body = PERMITTED[`${decodeURIComponent(permitted[1])}>${new URLSearchParams(query).get('cible')}`] ?? { archimate: [], types: [] }
      else if (path === `${BASE}/objets` && method === 'GET') body = { readonly: false, objects: [...OBJECTS, ...created] }
      else if (path === `${BASE}/modeles`) body = { readonly: false, models: [], rules: [] }
      else if (path === `${BASE}/processus`) body = { readonly: false, processes: [] }
      else if (path === `${BASE}/objets` && method === 'POST') {
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        body = { ...objectDetail(String(sent.key), String(sent.name), String(sent.type), 'Accès', 'Access'), revision: 'draft:1' }
        // `listLags` : la liste relue ne contient pas encore l'objet créé.
        if (!sent.source && !options.listLags) created.push(summary(String(sent.key), String(sent.type), 'Document métier', 'BusinessObject', String(sent.name)))
      } else if (path === `${BASE}/objets/acces/REL-ECRIT` && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)) as { properties: Record<string, unknown> }
        ecrit = { ...ecrit, properties: sent.properties }
        prise = { ...prise, relations: { outgoing: [{ ...ECRIT_ROW, properties: sent.properties }], incoming: [] } }
        body = { ...ecrit, revision: 'draft:2' }
      } else if (path === `${BASE}/objets/acces/REL-ECRIT`) body = ecrit
      else if (path === `${BASE}/objets/processus/PRC-PRISE-COMMANDE`) body = prise
      else if (path === `${BASE}/objets/acteur/ACT-CLIENT`) body = objectDetail('ACT-CLIENT', 'Client', 'acteur', 'Acteur', 'BusinessActor')
      else if (path === `${BASE}/objets/document/OBJ-COMMANDE`) body = objectDetail('OBJ-COMMANDE', 'Commande', 'document', 'Document métier', 'BusinessObject')
      else if (path.startsWith(`${BASE}/objets/`)) {
        const [type, key] = path.split('/').slice(-2).map(decodeURIComponent)
        body = objectDetail(key, 'Créée', type, 'Accès', 'Access')
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/cartographie/objets" element={<CartographiePage />} />
          <Route path="/cartographie/objets/nouveau" element={<CartoObjectPage />} />
          <Route path="/cartographie/objets/:type/:key" element={<CartoObjectPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

async function openRelate(user: ReturnType<typeof userEvent.setup>, heading: string) {
  await screen.findByRole('heading', { name: heading })
  await user.click(screen.getByRole('button', { name: '+ Relier…' }))
  return screen.getByRole('dialog', { name: 'Nouvelle relation' })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Ticket dc564209 (reprise du 30/11) : la fiche d'un objet s'ouvre en lecture ; « Modifier l'objet » la passe en édition. */
async function startEditing() {
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Modifier l’objet' }))
}

describe('Cartographie — relations (ticket b58a0a13)', () => {
  it('d’un acteur vers un processus : affectation proposée, composition absente (critère 1)', async () => {
    setup('/cartographie/objets/acteur/ACT-CLIENT')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    await user.click(within(dialog).getByRole('option', { name: /Prise de commande/ }))
    expect(await within(dialog).findByRole('radio', { name: /Affectation/ })).toBeInTheDocument()
    expect(within(dialog).queryByRole('radio', { name: /Composition/ })).not.toBeInTheDocument()
  })

  it('d’un objet métier vers une relation de flux : association proposée (critère 2)', async () => {
    setup('/cartographie/objets/document/OBJ-COMMANDE')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Commande')
    await user.type(within(dialog).getByRole('searchbox'), 'paiement')
    await user.click(within(dialog).getByRole('option', { name: /Transmet au paiement/ }))
    const radios = await within(dialog).findAllByRole('radio')
    expect(radios.map((r) => r.closest('label')?.querySelector('strong')?.textContent)).toEqual(['Association'])
    // Seul type permis : coché d'office, nom et clé proposés (Gael, 01/12).
    await waitFor(() => expect(radios[0]).toBeChecked())
  })

  it('accès : le sens est demandé et écrit avec sa valeur ArchiMate (critères 3 et 6)', async () => {
    const calls = setup('/cartographie/objets/processus/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Prise de commande')
    await user.click(within(dialog).getByRole('option', { name: /Commande OBJ-COMMANDE/ }))
    await user.click(await within(dialog).findByRole('radio', { name: /Accès/ }))
    // La clé vient du nom proposé (bug 59039146).
    expect(within(dialog).getByLabelText(/^Clé/)).toHaveValue('ACCEDE-A-COMMANDE')
    expect(within(dialog).getByLabelText(/^Nom/)).toHaveValue('Accède à Commande')
    await user.click(within(dialog).getByRole('button', { name: 'Modifier acces' }))
    await user.click(within(dialog).getByRole('radio', { name: 'écriture' }))
    await waitFor(() => expect(within(dialog).getByText('Accès · écriture')).toBeInTheDocument())
    expect(within(dialog).getByText('cartographie/objets/acces/accede-a-commande.yaml')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      key: 'ACCEDE-A-COMMANDE',
      type: 'acces',
      name: 'Accède à Commande',
      documentation: '',
      properties: { acces: 'Write' },
      source: 'processus/PRC-PRISE-COMMANDE',
      target: 'document/OBJ-COMMANDE',
    })
  })

  it('un trigramme saisi dans « + Relier… » est écrit dans la relation (ticket 77a0c330)', async () => {
    const calls = setup('/cartographie/objets/processus/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Prise de commande')
    await user.click(within(dialog).getByRole('option', { name: /Commande OBJ-COMMANDE/ }))
    await user.click(await within(dialog).findByRole('radio', { name: /Accès/ }))
    const trigram = within(dialog).getByLabelText(/^Trigramme/)
    await user.type(trigram, 'a1c')
    expect(within(dialog).getByText(/Exactement trois lettres A-Z/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Créer la relation' })).toBeDisabled()
    await user.clear(trigram)
    await user.type(trigram, 'acm')
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!).trigram).toBe('acm')
  })

  it('le nom saisi refait la clé ; une clé saisie n’est plus réécrite (bug 59039146)', async () => {
    setup('/cartographie/objets/processus/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Prise de commande')
    await user.click(within(dialog).getByRole('option', { name: /Commande OBJ-COMMANDE/ }))
    await user.click(await within(dialog).findByRole('radio', { name: /Accès/ }))
    await user.clear(within(dialog).getByLabelText(/^Nom/))
    await user.type(within(dialog).getByLabelText(/^Nom/), 'Lit la commande')
    expect(within(dialog).getByLabelText(/^Clé/)).toHaveValue('LIT-LA-COMMANDE')
    await user.clear(within(dialog).getByLabelText(/^Clé/))
    await user.type(within(dialog).getByLabelText(/^Clé/), 'REL-A-MOI')
    await user.type(within(dialog).getByLabelText(/^Nom/), ' client')
    expect(within(dialog).getByLabelText(/^Clé/)).toHaveValue('REL-A-MOI')
  })

  it('fiche de la relation : passer à « lecture », le retour ramène à l’objet (critère 4)', async () => {
    const calls = setup('/cartographie/objets/processus/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Accès Commande' }))
    expect(await screen.findByRole('heading', { name: 'Écrit la commande' })).toBeInTheDocument()
    await startEditing()
    const band = screen.getByRole('region', { name: 'Source et cible' })
    expect(within(band).getByRole('link', { name: 'Prise de commande' })).toBeInTheDocument()
    expect(within(band).getByText('écriture')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Règle ArchiMate' })).toHaveTextContent('Entre Processus métier et Objet métier')
    await user.click(screen.getByRole('button', { name: 'Modifier acces' }))
    await user.click(screen.getByRole('radio', { name: 'lecture' }))
    await waitFor(() => expect(within(band).getByText('écriture → lecture')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).properties).toEqual({ acces: 'Read' })
    await user.click(await screen.findByRole('link', { name: '← Prise de commande' }))
    const row = await screen.findByRole('link', { name: 'Accès Commande' })
    expect(within(row).getByText('lecture')).toBeInTheDocument()
  })

  it('relation cible d’une association : Supprimer grisé, l’association listée (critère 5)', async () => {
    setup('/cartographie/objets/acces/REL-ECRIT')
    await screen.findByRole('heading', { name: 'Écrit la commande' })
    expect(screen.getByRole('button', { name: 'Supprimer' })).toBeDisabled()
    expect(screen.getByRole('note')).toHaveTextContent('REL-NOTE')
    expect(screen.getByRole('region', { name: 'Relations sur cette relation' })).toHaveTextContent('Association')
  })

  it('« Relier… » depuis une vignette', async () => {
    setup('/cartographie/objets')
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Client' })
    await user.click(screen.getAllByRole('button', { name: 'Relier…' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle relation' })
    expect(within(dialog).getByText('Client')).toBeInTheDocument()
  })
})

describe('Nouvelle relation : cibles reliables et cible créée à la volée (Gael, 01/12)', () => {
  it('la liste ne propose que les objets des types reliables depuis la source', async () => {
    setup('/cartographie/objets/acteur/ACT-CLIENT', { reachable: ['processus'] })
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    expect(await within(dialog).findByRole('option', { name: /Prise de commande/ })).toBeInTheDocument()
    expect(within(dialog).queryByRole('option', { name: /Commande OBJ-COMMANDE/ })).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('option', { name: /Transmet au paiement/ })).not.toBeInTheDocument()
  })

  it('aucun type reliable : la liste le dit', async () => {
    setup('/cartographie/objets/acteur/ACT-CLIENT', { reachable: [] })
    const dialog = await openRelate(userEvent.setup(), 'Client')
    expect(await within(dialog).findByText(/Aucun type ne peut être relié depuis « Client »/)).toBeInTheDocument()
    expect(within(dialog).queryAllByRole('option')).toEqual([])
  })

  it('« créez-la » mène à la création, limitée aux types reliables, puis revient poursuivre la relation', async () => {
    const calls = setup('/cartographie/objets/acteur/ACT-CLIENT', { reachable: ['processus', 'document', 'flux'] })
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    expect(within(dialog).getByText('Choisissez la cible dans la liste ou')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'créez-la' }))
    expect(await screen.findByRole('heading', { name: 'Nouvel objet' })).toBeInTheDocument()
    // Seuls les types d'objet reliables (une relation se crée en reliant, pas ici).
    const select = screen.getByLabelText(/Type d’objet|Type/)
    const offered = within(select).getAllByRole('option').map((o) => o.textContent)
    expect(offered).toEqual(['Choisir un type…', 'Processus de vente', 'Document métier'])
    expect(screen.getByText(/Pour relier à « Client »/)).toBeInTheDocument()
    await user.selectOptions(select, 'document')
    await user.type(screen.getByLabelText(/^Nom/), 'Bon de livraison')
    await user.click(screen.getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    // Retour à la source : la fenêtre se rouvre avec l'objet créé pour cible.
    const reopened = await screen.findByRole('dialog', { name: 'Nouvelle relation' })
    expect(await within(reopened).findByRole('option', { name: /Bon de livraison/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { name: 'Client' })).toBeInTheDocument()
  })

  it('un seul type reliable : il est choisi d’office à la création (bug 59039146)', async () => {
    setup('/cartographie/objets/acteur/ACT-CLIENT', { reachable: ['document', 'flux'] })
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    await user.click(within(dialog).getByRole('button', { name: 'créez-la' }))
    expect(await screen.findByRole('heading', { name: 'Nouvel objet' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText(/Type d’objet|Type/)).toHaveValue('document'))
    // On peut toujours revenir au choix vide.
    await user.selectOptions(screen.getByLabelText(/Type d’objet|Type/), '')
    expect(screen.getByLabelText(/Type d’objet|Type/)).toHaveValue('')
  })

  it('le bouton « + Créer un objet » mène aussi à la création', async () => {
    setup('/cartographie/objets/acteur/ACT-CLIENT')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    await user.click(within(dialog).getByRole('button', { name: '+ Créer un objet' }))
    expect(await screen.findByRole('heading', { name: 'Nouvel objet' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '← Client' })).toHaveAttribute('href', '/cartographie/objets/acteur/ACT-CLIENT')
  })

  // Séquence « Relier » accélérée (Gael, 07/12/2026) : la relation créée depuis une fiche
  // y laisse la personne, et la fenêtre rouverte après « créez-la » n'attend pas la liste.
  it('relation créée depuis la fiche : on reste sur la fiche de la source', async () => {
    const calls = setup('/cartographie/objets/processus/PRC-PRISE-COMMANDE')
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Prise de commande')
    await user.click(within(dialog).getByRole('option', { name: /Commande OBJ-COMMANDE/ }))
    await user.click(await within(dialog).findByRole('radio', { name: /Accès/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Modifier acces' }))
    await user.click(within(dialog).getByRole('radio', { name: 'écriture' }))
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Nouvelle relation' })).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: 'Prise de commande' })).toBeInTheDocument()
  })

  it('cible créée : la fenêtre se rouvre avec elle, même avant que la liste la contienne', async () => {
    const calls = setup('/cartographie/objets/acteur/ACT-CLIENT', { reachable: ['processus', 'document', 'flux'], listLags: true })
    const user = userEvent.setup()
    const dialog = await openRelate(user, 'Client')
    await user.click(within(dialog).getByRole('button', { name: 'créez-la' }))
    await user.selectOptions(await screen.findByLabelText(/Type d’objet|Type/), 'document')
    await user.type(screen.getByLabelText(/^Nom/), 'Bon de livraison')
    await user.click(screen.getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const reopened = await screen.findByRole('dialog', { name: 'Nouvelle relation' })
    expect(await within(reopened).findByText('BON-DE-LIVRAISON')).toBeInTheDocument()
  })
})
