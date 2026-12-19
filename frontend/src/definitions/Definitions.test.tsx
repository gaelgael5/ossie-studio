import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FoldedProperties } from '../cartographie/FoldedProperties'
import { ObjectDefinitionsSection } from './DefinitionObjects'
import { DefinitionPage } from './DefinitionPage'
import { DefinitionsPage } from './DefinitionsPage'
import { definitionFilePage } from './paths'

// Section « Définitions » (epic b4ec4298, ticket 2b3be079) : liste, recherche, création,
// refus nommé, suppression confirmée, lecture seule sans le droit d'écrire.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({
    initial,
    editable = true,
    onChange,
    label,
  }: {
    initial: string
    editable?: boolean
    onChange?: (markdown: string) => void
    label: string
  }) {
    if (!editable) return <div aria-label={`lecture ${label}`}>{initial}</div>
    return <textarea aria-label={`éditeur ${label}`} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
  },
}))

// Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`) et
// celles de l'espace regardé (`/api/spaces/s1/me`). `caps` null : la réponse par défaut.
const RIGHTS = { union: [] as string[], caps: null as string[] | null }
afterEach(() => {
  RIGHTS.union = []
  RIGHTS.caps = null
})

const SPACE = '/api/spaces/s1/branches/b1'
const BASE = `${SPACE}/definitions`

function summary(key: string, term: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    term,
    synonyms: [],
    // Le domaine : un domaine de la cartographie (ticket 16148981).
    domain: '',
    domain_slug: null,
    domain_label: '',
    owner: '',
    excerpt: '',
    path: `definitions/${key}.yaml`,
    problems: [],
    state: null,
    // Culture du terme et pluriels calculés (tickets 071aa423 et 85b7abe2).
    culture: 'fr',
    culture_detected: 'fr',
    culture_chosen: null,
    synonym_cultures: {},
    plurals_enabled: true,
    plurals: [],
    culture_names: [],
    ...extra,
  }
}

const ACTIF = summary('client-actif', 'Client actif', {
  synonyms: ['client en activité'],
  domain: 'ventes',
  domain_slug: 'ventes',
  domain_label: 'Ventes',
  owner: 'Direction commerciale',
  excerpt: 'Un client qui a commandé dans les douze derniers mois.',
  plurals: ['Clients actifs', 'clients en activité'],
})
const CA = summary('chiffre-affaires', "Chiffre d'affaires", {
  synonyms: ['CA'],
  domain: 'finance',
  domain_slug: 'finance',
  domain_label: 'Finance',
  state: 'created',
})
const LIST = [CA, ACTIF]

interface Options {
  capabilities?: string[]
  at?: string
  list?: unknown[]
  refuse?: { status: number; error: string; error_args: Record<string, unknown> }
  detail?: Record<string, unknown>
  /** « Employé dans » (ticket c56a976a) ; par défaut, rien n'est cherché. */
  usages?: Record<string, unknown>
  /** Valeurs de domaine absentes de la cartographie (ticket 16148981). */
  unknownDomains?: string[]
  /** Colonnes de la liste (ticket ab5251cb) ; absent : aucune propriété ajoutée. */
  columns?: Record<string, unknown>
}

// Objets de la cartographie (ticket 8b25f7c6).
const CARTO_OBJECTS = [
  { ref: 'application/APP-CRM', type: 'application', key: 'APP-CRM', type_title: 'Application', name: 'CRM', is_relation: false },
  { ref: 'application/APP-ERP', type: 'application', key: 'APP-ERP', type_title: 'Application', name: 'ERP', is_relation: false },
  { ref: 'flux/REL-ENVOIE', type: 'flux', key: 'REL-ENVOIE', type_title: 'Flux', name: 'Envoie les commandes', is_relation: true },
]
const CRM_LINK = {
  ref: 'application/APP-CRM',
  type: 'application',
  key: 'APP-CRM',
  type_title: 'Application',
  name: 'CRM',
  relation: false,
  found: true,
}
const ACTIF_DETAIL = {
  ...ACTIF,
  text: 'Un client qui a commandé dans les douze derniers mois.',
  objects: [],
  datasets: [],
  fields: [],
  properties: [],
}

function setup(options: Options = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['definitions:read', 'definitions:write']
  const list = options.list ?? LIST
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: RIGHTS.union }
      else if (path === '/api/spaces/s1/me' && RIGHTS.caps) body = { capabilities: RIGHTS.caps }
      else if (path.startsWith(BASE) && !path.startsWith(`${BASE}/`) && method === 'GET') {
        const params = new URL(path, 'http://t').searchParams
        const q = (params.get('q') ?? '').toLowerCase()
        const domain = params.get('domain') ?? ''
        const found = (list as { term: string; domain: string }[]).filter(
          (d) => (!q || d.term.toLowerCase().includes(q)) && (!domain || d.domain === domain),
        )
        body = {
          definitions: found,
          problems: [],
          domains: [
            { slug: 'finance', label: 'Finance' },
            { slug: 'ventes', label: 'Ventes' },
          ].filter(() => list.length > 0),
          unknown_domains: options.unknownDomains ?? [],
          total: list.length,
        }
      } else if (path === BASE && method === 'POST') {
        if (options.refuse) {
          status = options.refuse.status
          body = { error: options.refuse.error, error_args: options.refuse.error_args, detail: options.refuse.error }
        } else {
          const req = JSON.parse(String(init?.body)) as { key: string; term: string; text: string }
          body = { ...summary(req.key, req.term), text: req.text, objects: [], datasets: [], fields: [], state: 'created' }
        }
      } else if (path === `${BASE}/-/modele/colonnes`) {
        body = options.columns ?? { properties: [], values: {} }
      } else if (path === `${BASE}/apercu` && method === 'POST') {
        // Ce que le serveur calcule pendant la saisie (tickets 071aa423 et 85b7abe2) : l'écran
        // n'a aucune règle, le faux serveur répond selon la culture et la case.
        const req = JSON.parse(String(init?.body)) as { term: string; culture: string | null; plurals_enabled: boolean }
        const detected = /order/i.test(req.term) ? 'en' : 'fr'
        const culture = req.culture ?? detected
        const plural = culture.startsWith('en') ? `${req.term}s` : req.term.split(' ').map((w) => `${w}s`).join(' ')
        body = { culture, culture_detected: detected, plurals: req.plurals_enabled ? [plural] : [] }
      } else if (path === `${BASE}/client-actif` && method === 'DELETE') {
        status = 204
        body = ''
      } else if (path === `${BASE}/client-actif/emplois`) {
        body = options.usages ?? { objects: null, documents: null }
      } else if (path === `${BASE}/client-actif`) {
        body = options.detail ?? ACTIF_DETAIL
      } else if (path === '/api/spaces/s1/branches/b1/cartographie/objets') {
        body = { readonly: false, objects: CARTO_OBJECTS }
      } else if (path === `${SPACE}/domains`) {
        body = { domains: [{ name: 'ventes', label: 'Ventes' }] }
      } else if (path === `${SPACE}/domains/ventes`) {
        body = { name: 'ventes', label: 'Ventes', datasets: [{ name: 'clients' }, { name: 'commandes' }] }
      } else if (path === `${SPACE}/curation-assets`) {
        body = { sources: [], schemes: [], assets: [{ source: 'crm', path: 'clients.schema.yaml', title: 'Clients' }] }
      } else if (path.startsWith(`${SPACE}/curation-assets/asset?`)) {
        body = {
          source: 'crm',
          path: 'clients.schema.yaml',
          title: 'Clients',
          properties: [
            { name: 'id', business_name: '' },
            { name: 'statut_client', business_name: 'Statut du client' },
          ],
        }
      }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(body === '' ? '' : JSON.stringify(body)),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/definitions']}>
        <Routes>
          <Route path="/definitions" element={<DefinitionsPage />} />
          <Route path="/definitions/nouvelle" element={<DefinitionPage />} />
          <Route path="/definitions/:key" element={<DefinitionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Section Définitions — liste (ticket 2b3be079)', () => {
  it('les définitions triées par le serveur : terme, synonymes, domaine, extrait, responsable', async () => {
    setup()
    const table = await screen.findByRole('table', { name: 'Définitions' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getByRole('link').textContent)).toEqual(["Chiffre d'affaires", 'Client actif'])
    const actif = rows[1]
    expect(within(actif).getByText('client en activité')).toBeInTheDocument()
    expect(within(actif).getByText('Ventes')).toBeInTheDocument()
    expect(within(actif).getByText('Direction commerciale')).toBeInTheDocument()
    expect(within(actif).getByText(/douze derniers mois/)).toBeInTheDocument()
    // Une définition créée dans le brouillon porte le badge « nouveau ».
    expect(within(rows[0]).getByText('nouveau')).toBeInTheDocument()
    expect(screen.getByText('2 définitions')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '+ Nouvelle définition' })).toHaveAttribute('href', '/definitions/nouvelle')
  })

  it('la recherche et le filtre par domaine interrogent le serveur', async () => {
    const calls = setup()
    await screen.findByRole('table', { name: 'Définitions' })
    await userEvent.type(screen.getByRole('searchbox', { name: /Rechercher un terme/ }), 'client')
    await waitFor(() => expect(screen.queryByRole('link', { name: "Chiffre d'affaires" })).not.toBeInTheDocument())
    expect(calls.some((c) => c.path === `${BASE}?q=client`)).toBe(true)
    await userEvent.clear(screen.getByRole('searchbox', { name: /Rechercher un terme/ }))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Domaine' }), 'Finance')
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Client actif' })).not.toBeInTheDocument())
    // Le filtre envoie le slug du domaine choisi par son libellé (ticket 16148981).
    expect(calls.some((c) => c.path === `${BASE}?domain=finance`)).toBe(true)
    expect(screen.getByRole('link', { name: "Chiffre d'affaires" })).toBeInTheDocument()
  })

  it('une ligne cliquable ouvre la fiche', async () => {
    setup()
    const link = await screen.findByRole('link', { name: 'Client actif' })
    await userEvent.click(link.closest('tr')!.querySelector('td:nth-child(3)')!)
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
  })

  it('glossaire vide : un message et un lien de création', async () => {
    setup({ list: [] })
    expect(await screen.findByText(/Le glossaire est vide. Créez la première définition/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Créer la première définition' })).toHaveAttribute('href', '/definitions/nouvelle')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  describe('droits de l’espace courant (ticket 86c29891)', () => {
    const READ = ['definitions:read']
    const UNION = ['definitions:read', 'definitions:write']

    it('écrire ailleurs ne donne pas « + Nouvelle définition » ici', async () => {
      // Contributrice sur un autre espace (union de la session), lectrice sur celui-ci.
      RIGHTS.union = UNION
      RIGHTS.caps = READ
      setup({ capabilities: ['definitions:read'] })
      await screen.findByRole('table', { name: 'Définitions' })
      expect(screen.queryByRole('link', { name: '+ Nouvelle définition' })).not.toBeInTheDocument()
    })

    it('écrire ici donne « + Nouvelle définition »', async () => {
      RIGHTS.union = UNION
      RIGHTS.caps = UNION
      setup({ capabilities: ['definitions:read'] })
      expect(await screen.findByRole('link', { name: '+ Nouvelle définition' })).toBeInTheDocument()
    })
  })

  it('sans le droit d’écrire : ni bouton de création ni lien vers la création', async () => {
    setup({ capabilities: ['definitions:read'] })
    await screen.findByRole('table', { name: 'Définitions' })
    expect(screen.queryByRole('link', { name: '+ Nouvelle définition' })).not.toBeInTheDocument()
  })
})

describe('Section Définitions — fiche (ticket 2b3be079)', () => {
  it('créer : le terme d’abord, la clé proposée depuis le terme, la définition et les synonymes envoyés', async () => {
    const calls = setup({ at: '/definitions/nouvelle' })
    await userEvent.type(await screen.findByLabelText('Terme'), 'Client actif')
    expect(screen.getByLabelText('Clé')).toHaveValue('client-actif')
    await userEvent.type(await screen.findByLabelText('éditeur Définition'), 'Un client qui commande.')
    await userEvent.type(screen.getByLabelText('Exemple'), 'Un client actif reçoit la lettre.')
    await userEvent.type(screen.getByLabelText('Synonymes et abréviations'), 'client en activité{Enter}')
    expect(screen.getByRole('button', { name: 'Retirer « client en activité »' })).toBeInTheDocument()
    // Un domaine de la cartographie, choisi par son libellé (ticket 16148981).
    await screen.findByRole('option', { name: 'Ventes' })
    await userEvent.selectOptions(screen.getByLabelText('Domaine'), 'Ventes')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la définition' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === BASE)!
    expect(post.path).toBe(BASE)
    expect(JSON.parse(post.body!)).toEqual({
      key: 'client-actif',
      term: 'Client actif',
      text: 'Un client qui commande.',
      synonyms: ['client en activité'],
      domain: 'ventes',
      owner: '',
      objects: [],
      datasets: [],
      fields: [],
      // Par défaut, la culture de la personne (ticket 85b7abe2) ; le synonyme la suit.
      culture: 'fr-FR',
      synonym_cultures: {},
      example: 'Un client actif reçoit la lettre.',
      plurals_enabled: true,
      cultures: [],
    })
  })

  it('un terme déjà défini : le refus nomme la définition existante', async () => {
    setup({
      at: '/definitions/nouvelle',
      refuse: {
        status: 409,
        error: 'definition_term_duplicate',
        error_args: { key: 'client-actif-2', name: 'Client actif', other: 'Client actif', other_key: 'client-actif' },
      },
    })
    await userEvent.type(await screen.findByLabelText('Terme'), 'Client actif')
    await userEvent.type(await screen.findByLabelText('éditeur Définition'), 'Doublon.')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la définition' }))
    expect(
      await screen.findByText('Le terme « Client actif » est déjà défini : voir la définition « Client actif » (client-actif).'),
    ).toBeInTheDocument()
  })

  it('la fiche en lecture, puis la suppression demande confirmation', async () => {
    const calls = setup({ at: '/definitions/client-actif' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
    expect(await screen.findByLabelText('lecture Définition')).toHaveTextContent('douze derniers mois')
    const details = screen.getByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('client en activité')).toBeInTheDocument()
    expect(within(details).getByText('Direction commerciale')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(screen.getByText('Supprimer cette définition de votre brouillon ?')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer la définition' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/client-actif`)).toBe(true))
  })

  it('modifier : la clé reste figée, montrée sous le titre et pas répétée dans le formulaire', async () => {
    setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText('Terme')).toHaveValue('Client actif')
    expect(screen.queryByLabelText('Clé')).not.toBeInTheDocument()
    expect(screen.getByText('client-actif', { selector: '.carto-key' })).toBeInTheDocument()
  })

  it('sans le droit d’écrire : la fiche se lit, sans Modifier ni Supprimer', async () => {
    setup({ at: '/definitions/client-actif', capabilities: ['definitions:read'] })
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
  })
})

describe('Section Définitions — chemins (ticket 2b3be079)', () => {
  it('un fichier de définition mène à sa fiche, un autre fichier à rien', () => {
    expect(definitionFilePage('definitions/client-actif.yaml')).toBe('/definitions/client-actif')
    expect(definitionFilePage('definitions/sous/client.yaml')).toBeNull()
    expect(definitionFilePage('contrats/x/contrat.yaml')).toBeNull()
  })
})

describe('Définitions — objets de la cartographie concernés (ticket 8b25f7c6)', () => {
  it('la fiche montre les objets reliés : nom, type, clé ; une relation ; un objet introuvable', async () => {
    setup({
      at: '/definitions/client-actif',
      detail: {
        ...ACTIF_DETAIL,
        objects: [
          CRM_LINK,
          { ref: 'flux/REL-ENVOIE', type: 'flux', key: 'REL-ENVOIE', type_title: 'Flux', name: 'Envoie les commandes', relation: true, found: true },
          { ref: 'application/APP-SUPPRIMEE', type: 'application', key: 'APP-SUPPRIMEE', type_title: 'Application', name: '', relation: false, found: false },
        ],
      },
    })
    const rubric = await screen.findByRole('region', { name: 'Objets concernés' })
    expect(within(rubric).getByRole('link', { name: 'CRM' })).toHaveAttribute('href', '/cartographie/objets/application/APP-CRM')
    expect(within(rubric).getAllByText('Application').length).toBeGreaterThan(0)
    expect(within(rubric).getByRole('link', { name: 'Envoie les commandes' })).toHaveAttribute(
      'href',
      '/cartographie/objets/flux/REL-ENVOIE',
    )
    expect(within(rubric).getByText(/relation/)).toBeInTheDocument()
    const missing = within(rubric).getByText('application/APP-SUPPRIMEE').closest('li') as HTMLElement
    expect(within(missing).getByText('introuvable')).toBeInTheDocument()
    expect(within(missing).queryByRole('link')).not.toBeInTheDocument()
  })

  it('en édition : chercher un objet par son nom, l’ajouter, enregistrer', async () => {
    const calls = setup({ at: '/definitions/client-actif', capabilities: ['definitions:read', 'definitions:write', 'cartographie:read'] })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Ajouter un objet : nom ou clé' }), 'crm')
    const results = await screen.findByRole('list', { name: 'Objets trouvés' })
    expect(within(results).queryByText('ERP')).not.toBeInTheDocument()
    await userEvent.click(within(results).getByRole('button', { name: 'Ajouter « CRM »' }))
    expect(screen.getByRole('button', { name: 'Retirer « CRM »' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!).objects).toEqual(['application/APP-CRM'])
  })

  it('en édition : retirer un objet relié (même introuvable)', async () => {
    const calls = setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, objects: [CRM_LINK] } })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    // Sans `cartographie:read`, pas de recherche : on retire seulement.
    expect(screen.queryByRole('searchbox', { name: 'Ajouter un objet : nom ou clé' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer « CRM »' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).objects).toEqual([])
  })
})

describe('Définitions — le domaine est un domaine de la cartographie (ticket 16148981)', () => {
  // Une valeur écrite avant le ticket, qui ne désigne aucun domaine de la cartographie.
  const RAYONS = { domain: 'Rayons', domain_slug: null, domain_label: 'Rayons' }

  it('la fiche montre le libellé du domaine, et la mention pour une valeur absente', async () => {
    setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, ...RAYONS } })
    const details = await screen.findByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('Rayons')).toBeInTheDocument()
    expect(within(details).getByText(/absent de la cartographie/)).toBeInTheDocument()
  })

  it('en édition : la liste des domaines, la valeur absente gardée, puis remplacée par un domaine', async () => {
    const calls = setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, ...RAYONS } })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const select = screen.getByLabelText('Domaine')
    await within(select).findByRole('option', { name: 'Ventes' })
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Aucun',
      'Finance',
      'Ventes',
      'Rayons (absent de la cartographie)',
    ])
    expect(select).toHaveValue('Rayons')
    await userEvent.selectOptions(select, 'Ventes')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).domain).toBe('ventes')
  })

  it('un domaine de la cartographie est choisi par son slug, sans marquer la fiche modifiée', async () => {
    setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const select = screen.getByLabelText('Domaine')
    expect(select).toHaveValue('ventes')
    expect(within(select).queryByText(/absent de la cartographie/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('la liste : la mention sur la ligne, les valeurs absentes proposées au filtre', async () => {
    const calls = setup({ list: [CA, { ...ACTIF, ...RAYONS }], unknownDomains: ['Rayons'] })
    const table = await screen.findByRole('table', { name: 'Définitions' })
    const actif = within(table).getAllByRole('row')[2]
    expect(within(actif).getByText('Rayons')).toBeInTheDocument()
    expect(within(actif).getByText(/absent de la cartographie/)).toBeInTheDocument()
    const filter = screen.getByRole('combobox', { name: 'Domaine' })
    expect(within(filter).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Tous les domaines',
      'Finance',
      'Ventes',
      'Rayons (absent de la cartographie)',
    ])
    await userEvent.selectOptions(filter, 'Rayons (absent de la cartographie)')
    await waitFor(() => expect(calls.some((c) => c.path === `${BASE}?domain=Rayons`)).toBe(true))
  })
})

describe('Fiche d’un objet : la rubrique « Définitions » (ticket 8b25f7c6)', () => {
  function renderSection(capabilities: string[], citing: unknown[]) {
    const calls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        calls.push(path)
        const body =
          path === '/api/session'
            ? { authenticated: true, capabilities }
            : { definitions: citing, problems: [], domains: [], total: 3 }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const view = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <ObjectDefinitionsSection spaceId="s1" branchId="b1" objectRef="application/APP-CRM" />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return { calls, view }
  }

  it('les définitions qui citent l’objet : terme (lien vers la fiche) et début du texte', async () => {
    const { calls } = renderSection(['cartographie:read', 'definitions:read'], [ACTIF])
    const rubric = await screen.findByRole('region', { name: 'Définitions' })
    expect(within(rubric).getByRole('link', { name: 'Client actif' })).toHaveAttribute('href', '/definitions/client-actif')
    expect(within(rubric).getByText(/douze derniers mois/)).toBeInTheDocument()
    expect(calls).toContain(`${BASE}?object=application%2FAPP-CRM`)
  })

  it('absente s’il n’y en a aucune', async () => {
    const { calls } = renderSection(['cartographie:read', 'definitions:read'], [])
    await waitFor(() => expect(calls).toContain(`${BASE}?object=application%2FAPP-CRM`))
    expect(screen.queryByRole('region', { name: 'Définitions' })).not.toBeInTheDocument()
  })

  it('absente sans `definitions:read`, sans appel à l’API des définitions', async () => {
    const { calls } = renderSection(['cartographie:read'], [ACTIF])
    await waitFor(() => expect(calls).toContain('/api/session'))
    expect(screen.queryByRole('region', { name: 'Définitions' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.startsWith(BASE))).toBe(false)
  })
})

describe('Définitions — datasets de domaine et champs d’assets (ticket 68678a0d)', () => {
  const DATASET = { domain: 'ventes', dataset: 'clients', domain_label: 'Ventes', found: true }
  const FIELD = {
    source: 'crm',
    asset: 'clients.schema.yaml',
    field: 'statut_client',
    asset_title: 'Clients',
    field_label: 'Statut du client',
    found: true,
  }

  it('la fiche montre la rubrique « Données » : dataset, champ, champ introuvable', async () => {
    setup({
      at: '/definitions/client-actif',
      detail: {
        ...ACTIF_DETAIL,
        datasets: [DATASET],
        fields: [FIELD, { source: 'crm', asset: 'disparu.schema.yaml', field: 'x', asset_title: '', field_label: '', found: false }],
      },
    })
    const rubric = await screen.findByRole('region', { name: 'Données' })
    expect(within(rubric).getByText(/Dataset clients/)).toBeInTheDocument()
    expect(within(rubric).getByRole('link', { name: 'Ventes' })).toHaveAttribute('href', '/domaines/ventes')
    expect(within(rubric).getByText(/Champ Statut du client/)).toBeInTheDocument()
    expect(within(rubric).getByRole('link', { name: 'Clients' })).toHaveAttribute(
      'href',
      '/curation?source=crm&path=clients.schema.yaml',
    )
    const missing = within(rubric).getByText('crm/disparu.schema.yaml · x').closest('li') as HTMLElement
    expect(within(missing).getByText('introuvable')).toBeInTheDocument()
    expect(within(missing).queryByRole('link')).not.toBeInTheDocument()
  })

  it('sans rien de rattaché : la rubrique le dit', async () => {
    setup({ at: '/definitions/client-actif' })
    const rubric = await screen.findByRole('region', { name: 'Données' })
    expect(within(rubric).getByText('Aucun dataset ni champ d’asset n’est rattaché.')).toBeInTheDocument()
  })

  it('en édition : choisir un dataset d’un domaine et un champ d’un asset, enregistrer', async () => {
    const calls = setup({ at: '/definitions/client-actif', capabilities: ['definitions:read', 'definitions:write', 'curation:read'] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Modifier' }))
    await within(screen.getByLabelText('Domaine de données')).findByRole('option', { name: 'Ventes' })
    await user.selectOptions(screen.getByLabelText('Domaine de données'), 'ventes')
    await screen.findByRole('option', { name: 'clients' })
    await user.selectOptions(screen.getByLabelText('Dataset du domaine'), 'clients')
    await user.click(screen.getByRole('button', { name: 'Ajouter le dataset' }))
    expect(screen.getByRole('button', { name: 'Retirer « ventes / clients »' })).toBeInTheDocument()
    // Déjà rattaché : il n'est plus proposé.
    expect(within(screen.getByLabelText('Dataset du domaine')).queryByRole('option', { name: 'clients' })).not.toBeInTheDocument()

    await screen.findByRole('option', { name: 'Clients (crm)' })
    await user.selectOptions(screen.getByLabelText('Asset'), 'crm/clients.schema.yaml')
    await screen.findByRole('option', { name: 'Statut du client (statut_client)' })
    await user.selectOptions(screen.getByLabelText('Champ de l’asset'), 'statut_client')
    await user.click(screen.getByRole('button', { name: 'Ajouter le champ' }))
    expect(screen.getByRole('button', { name: 'Retirer « clients.schema.yaml · statut_client »' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const sent = JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)
    expect(sent.datasets).toEqual([{ domain: 'ventes', dataset: 'clients' }])
    expect(sent.fields).toEqual([{ source: 'crm', asset: 'clients.schema.yaml', field: 'statut_client' }])
  })

  it('sans `curation:read` : pas de choix, on retire seulement', async () => {
    const calls = setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, datasets: [DATASET], fields: [FIELD] } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Modifier' }))
    expect(screen.queryByLabelText('Domaine de données')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Asset')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer « ventes / clients »' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const sent = JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)
    expect(sent.datasets).toEqual([])
    expect(sent.fields).toEqual([{ source: 'crm', asset: 'clients.schema.yaml', field: 'statut_client' }])
    expect(calls.some((c) => c.path.includes('/curation-assets') || c.path.includes('/domains'))).toBe(false)
  })
})

describe('Définitions — propriétés des types qui y renvoient (ticket 0a62d480)', () => {
  it('la fiche liste « Application › statut_client », vers la page du type', async () => {
    setup({
      at: '/definitions/client-actif',
      detail: {
        ...ACTIF_DETAIL,
        properties: [{ type: 'application', type_title: 'Application', property: 'statut_client', property_title: 'Statut client' }],
      },
    })
    const rubric = await screen.findByRole('region', { name: 'Propriétés qui y renvoient' })
    // Avec la fiche de la définition, pour y revenir (bug b2a1ef3b).
    expect(within(rubric).getByRole('link', { name: 'Application › statut_client' })).toHaveAttribute(
      'href',
      '/cartographie/types/application?retour=%2Fdefinitions%2Fclient-actif',
    )
    expect(within(rubric).getByText('(Statut client)')).toBeInTheDocument()
  })

  it('aucune propriété : pas de rubrique', async () => {
    setup({ at: '/definitions/client-actif' })
    await screen.findByRole('region', { name: 'Données' })
    expect(screen.queryByRole('region', { name: 'Propriétés qui y renvoient' })).not.toBeInTheDocument()
  })
})

describe('Définitions — culture du terme et pluriels calculés (tickets 071aa423 et 85b7abe2)', () => {
  const previews = (calls: { method: string; path: string; body?: string }[]) =>
    calls.filter((c) => c.path === `${BASE}/apercu`).map((c) => JSON.parse(c.body!) as Record<string, unknown>)
  const put = async (calls: { method: string; body?: string }[]) => {
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    return JSON.parse(calls.find((c) => c.method === 'PUT')!.body!) as Record<string, unknown>
  }

  it('la fiche montre la culture proposée et les pluriels calculés reçus du serveur', async () => {
    setup({ at: '/definitions/client-actif' })
    const details = await screen.findByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('Pluriels calculés')).toBeInTheDocument()
    expect(within(details).getByText('Clients actifs')).toBeInTheDocument()
    expect(within(details).getByText('clients en activité')).toBeInTheDocument()
    expect(within(details).getByText('Culture du terme')).toBeInTheDocument()
    expect(within(details).getByText('Français')).toBeInTheDocument()
    expect(within(details).getByText(/proposée par Ossie/)).toBeInTheDocument()
  })

  it('pluriels coupés : la fiche le dit ; culture choisie : son nom et son code, plus « proposée »', async () => {
    setup({
      at: '/definitions/client-actif',
      detail: { ...ACTIF_DETAIL, plurals: [], plurals_enabled: false, culture: 'en-GB', culture_chosen: 'en-GB' },
    })
    const details = await screen.findByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('coupés')).toBeInTheDocument()
    expect(within(details).getByText('Anglais (Royaume-Uni)')).toBeInTheDocument()
    expect(within(details).getByText('en-GB')).toBeInTheDocument()
    expect(within(details).queryByText(/proposée par Ossie/)).not.toBeInTheDocument()
  })

  it('changer la culture du terme : l’aperçu du serveur suit, la culture part à l’enregistrement', async () => {
    const calls = setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    // Définition d'avant sans culture : la langue détectée, proposée par Ossie.
    const culture = screen.getByLabelText('Culture du terme')
    expect(culture).toHaveValue('')
    expect(within(culture).getByRole('option', { name: 'Français — proposée par Ossie' })).toBeInTheDocument()
    expect(await screen.findByText('Clients actifs')).toBeInTheDocument()
    await userEvent.selectOptions(culture, 'en-GB')
    expect(await screen.findByText('Client actifs')).toBeInTheDocument()
    expect(previews(calls).at(-1)).toEqual({
      key: 'client-actif',
      term: 'Client actif',
      synonyms: ['client en activité'],
      culture: 'en-GB',
      synonym_cultures: {},
      plurals_enabled: true,
    })
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const body = await put(calls)
    expect([body.culture, body.plurals_enabled]).toEqual(['en-GB', true])
  })

  it('la case « pas de pluriel » : plus aucun pluriel ; rien de choisi, aucune culture n’est envoyée', async () => {
    const calls = setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Pas de pluriel (terme invariable, sigle)' }))
    expect(await screen.findByText('coupés')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const body = await put(calls)
    expect([body.culture, body.plurals_enabled]).toEqual([null, false])
  })

  it('nouvelle définition : la culture de la personne par défaut ; une langue détectée qui la contredit est signalée', async () => {
    const calls = setup({ at: '/definitions/nouvelle' })
    await userEvent.type(await screen.findByLabelText('Terme'), 'Purchase order')
    const culture = screen.getByLabelText('Culture du terme')
    expect(culture).toHaveValue('fr-FR')
    expect(within(culture).queryByRole('option', { name: /proposée par Ossie/ })).not.toBeInTheDocument()
    expect(await screen.findByText('Le terme semble d’une autre langue : Anglais, d’après Ossie.')).toBeInTheDocument()
    // La frappe posée, une seule demande pour le terme complet (pas une par lettre).
    expect(previews(calls).map((b) => b.term)).toEqual(['Purchase order'])
    await userEvent.click(screen.getByRole('button', { name: 'Choisir Anglais' }))
    expect(culture).toHaveValue('en')
    expect(await screen.findByText('Purchase orders')).toBeInTheDocument()
    expect(screen.queryByText(/semble d’une autre langue/)).not.toBeInTheDocument()
  })
})

describe('Définitions — culture des synonymes et exemple (ticket 85b7abe2)', () => {
  const put = async (calls: { method: string; body?: string }[]) => {
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    return JSON.parse(calls.find((c) => c.method === 'PUT')!.body!) as Record<string, unknown>
  }

  it('en lecture : la pastille de culture d’un synonyme et l’exemple sous la définition', async () => {
    setup({
      at: '/definitions/client-actif',
      detail: {
        ...ACTIF_DETAIL,
        synonyms: ['client en activité', 'active customer'],
        synonym_cultures: { 'active customer': 'en-GB' },
        example: 'Un client actif reçoit\nla lettre.',
      },
    })
    const details = await screen.findByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('active customer')).toContainElement(within(details).getByTitle('Anglais (Royaume-Uni)'))
    expect(within(details).getByText('client en activité').querySelector('.pill')).toBeNull()
    const definition = screen.getByRole('region', { name: 'Définition' })
    expect(within(definition).getByText(/reçoit/)).toHaveClass('definition-culture-example')
  })

  it('un synonyme ajouté dans une autre culture : choisie à côté, montrée sur la puce, envoyée ; celle du terme ne s’envoie pas', async () => {
    const calls = setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    const choice = screen.getByLabelText('Culture du synonyme')
    // Par défaut, la culture de la personne.
    expect(choice).toHaveValue('fr-FR')
    await userEvent.selectOptions(choice, 'en-GB')
    await userEvent.type(screen.getByLabelText('Synonymes et abréviations'), 'active customer{Enter}')
    const chip = screen.getByRole('button', { name: 'Retirer « active customer »' }).closest('.pg-chip')!
    expect(within(chip as HTMLElement).getByText('en-GB')).toBeInTheDocument()
    // La culture choisie reste pour le synonyme suivant ; revenue à celle du terme, rien à retenir.
    expect(choice).toHaveValue('en-GB')
    await userEvent.selectOptions(choice, 'fr-FR')
    await userEvent.type(screen.getByLabelText('Synonymes et abréviations'), 'client fidèle{Enter}')
    await userEvent.type(screen.getByLabelText('Exemple'), 'Un client actif reçoit la lettre.')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const body = await put(calls)
    expect(body.synonyms).toEqual(['client en activité', 'active customer', 'client fidèle'])
    expect(body.synonym_cultures).toEqual({ 'active customer': 'en-GB' })
    expect([body.culture, body.example]).toEqual([null, 'Un client actif reçoit la lettre.'])
  })

  it('la culture du terme ne se propose pas pour un panneau de culture', async () => {
    setup({ at: '/definitions/nouvelle' })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter une culture' }))
    const choice = within(screen.getByRole('region', { name: 'Culture : Nouvelle culture' })).getByLabelText(/^Culture/)
    expect(within(choice).queryByRole('option', { name: 'Français (France) — fr-FR' })).not.toBeInTheDocument()
    expect(within(choice).getByRole('option', { name: 'Français (Canada) — fr-CA' })).toBeInTheDocument()
  })
})

describe('Définitions — « Employé dans » (ticket c56a976a)', () => {
  const REGLES = { contract: 'CTR-VENTES', contract_name: 'Ventes', key: 'regles', subject: 'Règles de calcul' }
  const CRM_USE = { ref: 'application/APP-CRM', type: 'application', key: 'APP-CRM', type_title: 'Application', name: 'CRM', relation: false }
  const FLUX_USE = { ref: 'flux/REL-ENVOIE', type: 'flux', key: 'REL-ENVOIE', type_title: 'Flux', name: 'Envoie les commandes', relation: true }

  it('les documents de contrat et les objets dont le texte emploie le terme, chacun vers sa page', async () => {
    const calls = setup({
      at: '/definitions/client-actif',
      detail: { ...ACTIF_DETAIL, objects: [CRM_LINK] },
      usages: { documents: [REGLES], objects: [CRM_USE, FLUX_USE] },
    })
    const rubric = await screen.findByRole('region', { name: 'Employé dans' })
    const documents = within(rubric).getByRole('list', { name: 'Documents des contrats' })
    expect(within(documents).getByRole('link', { name: 'Règles de calcul' })).toHaveAttribute(
      'href',
      '/contrats/CTR-VENTES?document=regles',
    )
    expect(within(documents).getByText('Contrat Ventes')).toBeInTheDocument()
    const objects = within(rubric).getByRole('list', { name: 'Objets de la cartographie' })
    expect(within(objects).getByRole('link', { name: 'CRM' })).toHaveAttribute('href', '/cartographie/objets/application/APP-CRM')
    expect(within(objects).getByRole('link', { name: 'Envoie les commandes' })).toBeInTheDocument()
    expect(within(objects).getByText(/relation/)).toBeInTheDocument()
    // Distinct des « Objets concernés » : le même objet figure dans les deux rubriques.
    const linked = screen.getByRole('region', { name: 'Objets concernés' })
    expect(within(linked).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
    expect(calls.some((c) => c.path === `${BASE}/client-actif/emplois`)).toBe(true)
  })

  it('rien de trouvé : la rubrique le dit', async () => {
    setup({ at: '/definitions/client-actif', usages: { documents: [], objects: [] } })
    const rubric = await screen.findByRole('region', { name: 'Employé dans' })
    expect(within(rubric).getByText('Le terme n’est employé dans aucun document ni aucune description.')).toBeInTheDocument()
  })

  it('sans `contrats:read` (documents non cherchés) : les objets seulement', async () => {
    setup({ at: '/definitions/client-actif', usages: { documents: null, objects: [CRM_USE] } })
    const rubric = await screen.findByRole('region', { name: 'Employé dans' })
    expect(within(rubric).queryByRole('list', { name: 'Documents des contrats' })).not.toBeInTheDocument()
    expect(within(rubric).getByRole('link', { name: 'CRM' })).toBeInTheDocument()
  })

  it('rien de cherché (glossaire sans mot, ni contrats ni cartographie lisibles) : pas de rubrique', async () => {
    setup({ at: '/definitions/client-actif', usages: { documents: null, objects: null } })
    await screen.findByRole('region', { name: 'Données' })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Employé dans' })).not.toBeInTheDocument())
  })

  it('en édition : pas de rubrique', async () => {
    setup({ at: '/definitions/client-actif', usages: { documents: [REGLES], objects: [] } })
    await screen.findByRole('region', { name: 'Employé dans' })
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    expect(screen.queryByRole('region', { name: 'Employé dans' })).not.toBeInTheDocument()
  })
})

describe('Fiche d’un objet : le renvoi d’une propriété à une définition (ticket 0a62d480)', () => {
  const SCHEMA = { type: 'object', properties: { statut_client: { type: 'string' }, criticite: { type: 'integer' } } }

  function renderSheet(capabilities: string[], settings: Record<string, Record<string, unknown>>) {
    const calls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        calls.push(path)
        const body =
          path === '/api/session'
            ? { authenticated: true, capabilities }
            : { definitions: [ACTIF], problems: [], domains: [], total: 1 }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <FoldedProperties
            schema={SCHEMA}
            values={{ statut_client: 'actif', criticite: 2 }}
            opened={[]}
            readOnly
            problems={new Map()}
            onChange={() => undefined}
            onOpen={() => undefined}
            settings={settings}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return calls
  }

  it('à côté du libellé : un lien vers la définition, son terme en infobulle', async () => {
    renderSheet(['cartographie:read', 'definitions:read'], { statut_client: { definition: 'client-actif' } })
    const link = await screen.findByRole('link', { name: 'Définition : Client actif' })
    expect(link).toHaveAttribute('href', '/definitions/client-actif')
    expect(link).toHaveAttribute('title', 'Client actif : Un client qui a commandé dans les douze derniers mois.')
    expect(within(screen.getByTestId('pg-row-statut_client')).getByRole('link')).toBe(link)
    expect(within(screen.getByTestId('pg-row-criticite')).queryByRole('link')).not.toBeInTheDocument()
  })

  it('sans `definitions:read` : rien, sans appel à l’API des définitions', async () => {
    const calls = renderSheet(['cartographie:read'], { statut_client: { definition: 'client-actif' } })
    await waitFor(() => expect(calls).toContain('/api/session'))
    expect(screen.getByTestId('pg-row-statut_client')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(calls.some((c) => c.startsWith(BASE))).toBe(false)
  })

  it('définition supprimée (absente du glossaire), ou réglage retiré : rien', async () => {
    const calls = renderSheet(['cartographie:read', 'definitions:read'], { statut_client: { definition: 'client-perdu' } })
    await waitFor(() => expect(calls).toContain(BASE))
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    cleanup()
    const none = renderSheet(['cartographie:read', 'definitions:read'], { statut_client: { autre: 'gardé' } })
    expect(await screen.findByTestId('pg-row-statut_client')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(none.some((c) => c.startsWith(BASE))).toBe(false)
  })
})

describe('Définitions — le terme dans d’autres cultures (ticket 85b7abe2)', () => {
  const EN_GB = {
    culture: 'en-GB',
    term: 'Active customer',
    text: 'Customer who ordered this year.',
    example: 'Every active customer\nreceives the newsletter.',
  }
  const DE = { culture: 'de', term: 'Aktiver Kunde', text: '', example: '' }

  it('la fiche en lecture : un panneau par culture, avec le terme, la définition et l’exemple', async () => {
    setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, cultures: [EN_GB, DE] } })
    const english = await screen.findByRole('region', { name: 'Culture : Anglais (Royaume-Uni)' })
    expect(within(english).getByRole('heading', { name: /Anglais \(Royaume-Uni\)/ })).toHaveTextContent('en-GB')
    expect(within(english).getByText('Active customer')).toBeInTheDocument()
    expect(await within(english).findByLabelText('lecture Définition — Anglais (Royaume-Uni)')).toHaveTextContent('ordered this year')
    expect(within(english).getByText(/receives the newsletter/)).toHaveClass('definition-culture-example')
    // Sans définition ni exemple : des tirets.
    const german = screen.getByRole('region', { name: 'Culture : Allemand' })
    expect(within(german).getByText('Aktiver Kunde')).toBeInTheDocument()
    expect(within(german).getAllByText('—')).toHaveLength(2)
  })

  it('« Ajouter une culture », en haut de la fiche : un panneau vide en édition, qui prend le focus', async () => {
    const calls = setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, cultures: [DE] } })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter une culture' }))
    const added = screen.getByRole('region', { name: 'Culture : Nouvelle culture' })
    const choice = within(added).getByLabelText(/^Culture/)
    expect(choice).toHaveFocus()
    // Une culture déjà déclinée n'est plus proposée.
    expect(within(choice).queryByRole('option', { name: 'Allemand — de' })).not.toBeInTheDocument()
    expect(within(choice).getByRole('option', { name: 'Allemand (Suisse) — de-CH' })).toBeInTheDocument()
    // La culture et le terme sont obligatoires.
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    await userEvent.selectOptions(choice, 'en-GB')
    const english = screen.getByRole('region', { name: 'Culture : Anglais (Royaume-Uni)' })
    expect(save).toBeDisabled()
    await userEvent.type(within(english).getByLabelText(/^Terme/), ' Active customer ')
    await userEvent.type(await within(english).findByLabelText('éditeur Définition — Anglais (Royaume-Uni)'), 'Ordered this year.')
    await userEvent.type(within(english).getByLabelText('Exemple'), 'Every active customer.')
    expect(save).toBeEnabled()
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).cultures).toEqual([
      DE,
      { culture: 'en-GB', term: 'Active customer', text: 'Ordered this year.', example: 'Every active customer.' },
    ])
  })

  it('en édition : retirer une culture ; annuler rend les cultures enregistrées', async () => {
    const calls = setup({ at: '/definitions/client-actif', detail: { ...ACTIF_DETAIL, cultures: [EN_GB, DE] } })
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter une culture' }))
    expect(screen.getAllByRole('button', { name: 'Retirer la culture' })).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(await screen.findByRole('region', { name: 'Culture : Allemand' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Culture : Nouvelle culture' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Modifier' }))
    const german = screen.getByRole('region', { name: 'Culture : Allemand' })
    await userEvent.click(within(german).getByRole('button', { name: 'Retirer la culture' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!).cultures).toEqual([EN_GB])
  })

  it('sans le droit d’écrire : les cultures se lisent, sans « Ajouter une culture »', async () => {
    setup({ at: '/definitions/client-actif', capabilities: ['definitions:read'], detail: { ...ACTIF_DETAIL, cultures: [DE] } })
    expect(await screen.findByRole('region', { name: 'Culture : Allemand' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter une culture' })).not.toBeInTheDocument()
  })
})

// Ticket ab5251cb : les propriétés ajoutées aux définitions (ticket 9e8b6b9c) en colonnes et
// en filtres, avec les fenêtres de la liste des objets. Exemples inventés : une boutique.
describe('Liste du glossaire — propriétés ajoutées (ticket ab5251cb)', () => {
  const column = (name: string, title: string, extra: Record<string, unknown> = {}) => ({
    name,
    title,
    kind: 'text',
    array: false,
    enum: null,
    types: [],
    schema: { type: 'string', title },
    display: null,
    ...extra,
  })
  const COLUMNS = {
    properties: [
      column('source_reglementaire', 'Source réglementaire'),
      column('statut', 'Statut', { kind: 'list', enum: ['brouillon', 'valide'], schema: { type: 'string', enum: ['brouillon', 'valide'] } }),
    ],
    // Chiffre d'affaires n'a aucune valeur.
    values: { 'client-actif': { source_reglementaire: 'Code de commerce', statut: 'valide' } },
  }
  const rowsOf = () => within(screen.getByRole('table', { name: 'Définitions' })).getAllByRole('row').slice(1)

  beforeEach(() => window.localStorage.clear())
  afterEach(() => window.localStorage.clear())

  it('sans propriété ajoutée : ni Colonnes ni Filtres, les colonnes d’avant', async () => {
    setup()
    const table = await screen.findByRole('table', { name: 'Définitions' })
    expect(within(table).getAllByRole('columnheader')).toHaveLength(5)
    expect(screen.queryByRole('button', { name: 'Colonnes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Filtres' })).not.toBeInTheDocument()
  })

  it('les deux propriétés en colonnes : cellule vide sans valeur, choix retenu', async () => {
    setup({ columns: COLUMNS })
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Définitions' })
    await user.click(await screen.findByRole('button', { name: 'Colonnes' }))
    await user.click(await screen.findByRole('checkbox', { name: /Source réglementaire/ }))
    await user.click(screen.getByRole('checkbox', { name: /Statut/ }))
    expect(screen.getByRole('columnheader', { name: /Source réglementaire/ })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: /Statut/ })).toBeInTheDocument()
    const [ca, actif] = rowsOf()
    expect(within(actif).getByText('Code de commerce')).toBeInTheDocument()
    expect(within(actif).getByText('valide')).toBeInTheDocument()
    expect(ca.querySelectorAll('td')[5].textContent).toBe('')
    expect(ca.querySelectorAll('td')[6].textContent).toBe('')
    expect(JSON.parse(window.localStorage.getItem('ossie.definitions.view')!).columns).toEqual(['source_reglementaire', 'statut'])
  })

  it('filtre « Statut est parmi valide » : seule la définition qui a la valeur reste', async () => {
    setup({ columns: COLUMNS })
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Définitions' })
    await user.click(await screen.findByRole('button', { name: 'Filtres' }))
    const editor = await screen.findByRole('group', { name: 'Filtres' })
    await user.selectOptions(within(editor).getByRole('combobox', { name: 'Propriété' }), 'statut')
    await user.click(within(editor).getByRole('checkbox', { name: 'valide' }))
    await user.click(within(editor).getByRole('button', { name: 'Ajouter le filtre' }))
    expect(screen.getByText(/Statut est parmi valide/)).toBeInTheDocument()
    expect(rowsOf().map((r) => within(r).getByRole('link').textContent)).toEqual(['Client actif'])
    // La recherche plein texte du serveur se combine au filtre.
    await user.type(screen.getByRole('searchbox', { name: /Rechercher un terme/ }), 'chiffre')
    expect(await screen.findByText('Aucune définition ne correspond.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
    expect(await screen.findByRole('link', { name: "Chiffre d'affaires" })).toBeInTheDocument()
  })

  it('propriété renommée ou retirée du modèle : colonne et filtre retenus ignorés, sans erreur', async () => {
    window.localStorage.setItem(
      'ossie.definitions.view',
      JSON.stringify({ columns: ['ancienne', 'statut'], filters: [{ prop: 'ancienne', op: 'notempty' }] }),
    )
    setup({ columns: COLUMNS })
    await waitFor(() => expect(screen.getByRole('columnheader', { name: /Statut/ })).toBeInTheDocument())
    expect(screen.queryByRole('columnheader', { name: /ancienne/ })).not.toBeInTheDocument()
    expect(rowsOf()).toHaveLength(2)
  })
})
