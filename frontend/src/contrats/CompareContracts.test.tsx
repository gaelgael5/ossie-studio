import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratsPage } from './ContratsPage'

// Associer des contrats (ticket e4e7018f) : cocher des contrats, « Associer (n) » ouvre la
// comparaison de leurs méthodes. Exemples inventés : une librairie en ligne.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats'

function summary(key: string, name: string, format: string, domain = 'ventes') {
  return {
    key,
    name,
    format,
    domain,
    path: `contrats/${domain}.${key.toLowerCase()}.contrat.yaml`,
    versions_deposited: 1,
    versions_raw: 0,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    latest_version: 'v1',
    latest_version_ref: 'v1',
  }
}

const LIST = [
  summary('CTR-LIVRES', 'Livres en direct', 'openapi'),
  summary('CTR-LIVRES-GW', 'Livres passerelle', 'openapi'),
  summary('CTR-AUTEURS', 'Auteurs', 'openapi', 'catalogue'),
  summary('CTR-SOAP', 'Service SOAP', 'wsdl'),
  summary('CTR-FICHIERS', 'Export', 'fichiers'),
  summary('CTR-FICHIERS-BIS', 'Export bis', 'fichiers'),
  summary('CTR-MOM', 'Commandes Kafka', 'messages'),
  summary('CTR-MOM-BIS', 'Commandes Rabbit', 'messages'),
]

const contract = (key: string, name: string, version = 'v1', status = 'ok', error = '') => ({
  key,
  name,
  domain_label: 'Ventes',
  version,
  view: '',
  view_label: '',
  status,
  error,
})

function comparison(reference: string, method: string) {
  const others = ['CTR-LIVRES', 'CTR-LIVRES-GW'].filter((k) => k !== reference)
  const cell = (state: string, reasons: string[] = []) => Object.fromEntries(others.map((k) => [k, { state, reasons }]))
  return {
    format: 'openapi',
    supported: true,
    reference,
    threshold: 0.3,
    contracts: [contract('CTR-LIVRES', 'Livres en direct'), contract('CTR-LIVRES-GW', 'Livres passerelle', 'v3')],
    rows: [
      { key: 'GET /livres/{}', label: 'GET /livres/{id}', cells: cell('same') },
      { key: 'POST /livres', label: 'POST /livres', cells: cell('different', ['type_changed']) },
      { key: 'DELETE /livres/{}', label: 'DELETE /livres/{id}', cells: cell('missing') },
    ],
    extras: Object.fromEntries(others.map((k) => [k, [{ key: 'GET /auteurs', label: 'GET /auteurs' }]])),
    similarity: Object.fromEntries(others.map((k) => [k, reference === 'CTR-LIVRES' ? 0.31 : 0.2])),
    detail:
      method === 'POST /livres'
        ? {
            method,
            description: {},
            // La passerelle est reconstruite depuis le code (ticket 9ec29768) ; la référence non.
            code: {
              'CTR-LIVRES-GW': {
                function: 'AddBook',
                file: 'src/Library/BooksController.cs',
                line: 30,
                forge_url: 'https://forge.example.org/acme/librairie/BooksController.cs#L30',
                roles: [],
                policies: [],
                route_attribute: '',
                source: 'librairie',
                class_file: 'books-controller.schema.yaml',
              },
            },
            sections: [
              {
                key: 'request',
                kind: 'request',
                name: '',
                outcome: false,
                present: { reference: true, 'CTR-LIVRES-GW': true },
                truncated: false,
                fields: [
                  {
                    key: 'titre',
                    reference: { label: 'titre', type: 'string', format: '', required: true, description: '' },
                    others: {
                      'CTR-LIVRES-GW': {
                        state: 'type',
                        field: { label: 'titre', type: 'integer', format: '', required: true, description: '' },
                      },
                    },
                  },
                  {
                    key: 'resume',
                    reference: null,
                    others: {
                      'CTR-LIVRES-GW': {
                        state: 'extra',
                        field: { label: 'resume', type: 'string', format: '', required: false, description: '' },
                      },
                    },
                  },
                ],
              },
            ],
          }
        : null,
  }
}

// Étape 2 (ticket 551113b9) : le plan que rendrait le serveur, selon les vues envoyées. La passerelle
// est la seule vue du format : la fenêtre la préremplit ; « aucune » met v1 en collision.
type AssociateSent = {
  kept: string
  keys: string[]
  views: { contract: string; version: string; view: string }[]
  confirmed?: boolean
}
let posted: { path: string; body: AssociateSent }[] = []

function associationPlan(sent: AssociateSent) {
  const chosen = (version: string) => sent.views.find((v) => v.contract === 'CTR-LIVRES-GW' && v.version === version)?.view ?? ''
  const view = chosen('v1')
  const v3 = chosen('v3')
  const v1 = view
    ? { target: `v1@${view}`, action: 'added', against: '' }
    : { target: 'v1', action: 'replaces', against: 'CTR-LIVRES' }
  const steps = [
    { kind: 'version', contract: 'CTR-LIVRES-GW', item: 'v1', origin: 'deposited', view, ...v1 },
    { kind: 'version', contract: 'CTR-LIVRES-GW', item: 'v3', target: v3 ? `v3@${v3}` : 'v3', action: 'added', origin: 'raw', view: v3, against: '' },
    { kind: 'document', contract: 'CTR-LIVRES-GW', item: 'guide', target: 'guide', action: 'same', origin: 'written', view: '', against: 'CTR-LIVRES' },
  ]
  const head = (key: string, name: string, owner: string) => ({ key, name, domain_label: 'Ventes', owner, tags: [] })
  return {
    kept: head('CTR-LIVRES', 'Livres en direct', 'application/APP-BOUTIQUE'),
    absorbed: [head('CTR-LIVRES-GW', 'Livres passerelle', 'application/APP-STOCK')],
    format: 'openapi',
    views: [{ key: 'passerelle', label: 'Passerelle', format: 'openapi' }],
    steps,
    replaced: steps.filter((s) => s.action === 'replaces').length,
    objects: [{ ref: 'flux/REL-STOCK', name: 'Lit le stock', contracts: ['CTR-LIVRES-GW'], cites_kept: false }],
    replaces: ['CTR-LIVRES-GW'],
    tags: [],
    owners_differ: true,
    public_links: ['CTR-LIVRES-GW'],
    naming: [{ source: 'depot', source_label: 'Dépôt librairie', path: 'api/livres.yaml', key: 'CTR-LIVRES-GW' }],
  }
}

function setup(options: { capabilities?: string[]; at?: string } = {}) {
  const calls: string[] = []
  const capabilities = options.capabilities ?? ['contrats:read', 'contrats:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(path)
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: [] }
      else if (path === BASE) {
        body = {
          contracts: LIST,
          problems: [],
          formats: ['openapi', 'wsdl', 'fichiers'],
          domains: [
            { slug: 'catalogue', label: 'Catalogue', contracts: 1 },
            { slug: 'ventes', label: 'Ventes', contracts: 5 },
          ],
        }
      } else if (path.startsWith(`${BASE}/comparer?`)) {
        const params = new URL(path, 'http://t').searchParams
        const keys = params.getAll('cles')
        if (keys.includes('CTR-FICHIERS')) {
          // Ticket bfbd89dd : les contrats de fichiers se comparent, une ligne par fichier.
          body = {
            ...comparison('CTR-FICHIERS', ''),
            format: 'fichiers',
            reference: 'CTR-FICHIERS',
            contracts: [contract('CTR-FICHIERS', 'Export'), contract('CTR-FICHIERS-BIS', 'Export bis')],
            rows: [
              {
                key: 'stock',
                label: 'stock (STOCK)',
                cells: { 'CTR-FICHIERS-BIS': { state: 'close', reasons: ['optional_added'] } },
              },
            ],
            extras: { 'CTR-FICHIERS-BIS': [] },
            similarity: { 'CTR-FICHIERS-BIS': 0.75 },
            trait_gaps: [],
          }
        } else if (keys.includes('CTR-MOM')) {
          body = {
            ...comparison('CTR-MOM', ''),
            format: 'messages',
            reference: 'CTR-MOM',
            contracts: [contract('CTR-MOM', 'Commandes Kafka'), contract('CTR-MOM-BIS', 'Commandes Rabbit')],
            rows: [
              {
                key: 'commandes / CommandePassee',
                label: 'commandes / CommandePassee',
                cells: { 'CTR-MOM-BIS': { state: 'different', reasons: ['type_changed'] } },
              },
            ],
            extras: { 'CTR-MOM-BIS': [] },
            similarity: { 'CTR-MOM-BIS': 0.25 },
            trait_gaps: [{ key: 'CTR-MOM-BIS', trait: 'technology', reference: 'kafka', value: 'rabbitmq' }],
          }
        } else body = comparison(params.get('reference') || keys[0], params.get('methode') ?? '')
      } else if (path === `${BASE}/associer/plan`) {
        const sent = JSON.parse(String(init?.body)) as AssociateSent
        posted.push({ path, body: sent })
        body = associationPlan(sent)
      } else if (path === `${BASE}/associer`) {
        posted.push({ path, body: JSON.parse(String(init?.body)) as AssociateSent })
        body = { kept: 'CTR-LIVRES', deleted: ['CTR-LIVRES-GW'], links: [], revision: 'draft:3' }
      } else if (path.startsWith(`${BASE}/associer/difference?`)) {
        body = { path: 'contrats/ventes.ctr-livres.v1.version.yaml', current: 'a: 1\n', incoming: 'a: 2\n' }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/contrats/domaines/ventes']}>
        <Routes>
          <Route path="/contrats" element={<ContratsPage />} />
          <Route path="/contrats/domaines/:domain" element={<ContratsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.sessionStorage.clear()
  posted = []
})

const box = (name: string) => screen.getByRole('checkbox', { name: `Cocher « ${name} » pour l’associer` })

describe('Associer des contrats : sélection', () => {
  it('coches décochées, autre format grisé, bouton actif à deux, tout décocher', async () => {
    setup()
    await screen.findByText('Livres en direct')
    const button = screen.getByRole('button', { name: 'Associer (0)' })
    expect(button).toBeDisabled()
    expect(box('Livres en direct')).not.toBeChecked()
    fireEvent.click(box('Livres en direct'))
    expect(screen.getByRole('button', { name: 'Associer (1)' })).toBeDisabled()
    // Un autre format n'est plus cochable, et l'info-bulle dit pourquoi.
    expect(box('Service SOAP')).toBeDisabled()
    expect(box('Service SOAP').closest('label')).toHaveAttribute(
      'title',
      'Un contrat OpenAPI est déjà coché : seuls des contrats de même format s’associent.',
    )
    fireEvent.click(box('Livres passerelle'))
    expect(screen.getByRole('button', { name: 'Associer (2)' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Tout décocher' }))
    expect(screen.getByRole('button', { name: 'Associer (0)' })).toBeDisabled()
    expect(box('Service SOAP')).toBeEnabled()
  })

  it('la sélection tient quand la recherche ou le format change', async () => {
    setup({ at: '/contrats?q=livres' })
    await screen.findByText('Livres en direct')
    fireEvent.click(box('Livres en direct'))
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'auteurs' } })
    // La liste filtrée couvre plusieurs domaines : un contrat d'un autre domaine se coche aussi.
    await screen.findByText('Auteurs')
    fireEvent.click(box('Auteurs'))
    expect(screen.getByRole('button', { name: 'Associer (2)' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Fichiers' }))
    expect(screen.getByRole('button', { name: 'Associer (2)' })).toBeEnabled()
  })

  it('sans contrats:write, ni coches ni bouton', async () => {
    setup({ capabilities: ['contrats:read'] })
    await screen.findByText('Livres en direct')
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('button', { name: /Associer/ })).toBeNull()
  })
})

describe('Associer des contrats : la fenêtre de comparaison', () => {
  async function open() {
    const calls = setup()
    await screen.findByText('Livres en direct')
    fireEvent.click(box('Livres en direct'))
    fireEvent.click(box('Livres passerelle'))
    fireEvent.click(screen.getByRole('button', { name: 'Associer (2)' }))
    const dialog = await screen.findByRole('dialog', { name: 'Associer des contrats : comparer les méthodes' })
    await within(dialog).findByText('GET /livres/{id}')
    return { calls, dialog }
  }

  it('compare la version la plus haute, états, ressemblance et méthodes en plus', async () => {
    const { calls, dialog } = await open()
    expect(calls).toContain(`${BASE}/comparer?cles=CTR-LIVRES&cles=CTR-LIVRES-GW&reference=CTR-LIVRES`)
    expect(within(dialog).getByText('version v3')).toBeInTheDocument()
    expect(within(dialog).getByText('pareil')).toBeInTheDocument()
    expect(within(dialog).getByText('différent')).toBeInTheDocument()
    expect(within(dialog).getByText('manquant')).toBeInTheDocument()
    expect(within(dialog).getByText('un champ change de type')).toBeInTheDocument()
    expect(within(dialog).getByText('Ressemblance : 31 %')).toBeInTheDocument()
    expect(within(dialog).getByText('GET /auteurs')).toBeInTheDocument()
    // 31 % : au-dessus du seuil, pas d'avertissement.
    expect(within(dialog).queryByRole('alert')).toBeNull()
    // N'afficher que les écarts : la ligne pareille disparaît.
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'N’afficher que les écarts' }))
    expect(within(dialog).queryByText('GET /livres/{id}')).toBeNull()
    expect(within(dialog).getByText('POST /livres')).toBeInTheDocument()
  })

  it('changer de référence recalcule et prévient sous le seuil', async () => {
    const { calls, dialog } = await open()
    fireEvent.change(within(dialog).getByRole('combobox', { name: 'Référence' }), { target: { value: 'CTR-LIVRES-GW' } })
    await waitFor(() =>
      expect(calls).toContain(`${BASE}/comparer?cles=CTR-LIVRES&cles=CTR-LIVRES-GW&reference=CTR-LIVRES-GW`),
    )
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      '« Livres en direct » ne semble pas être le même contrat que la référence (ressemblance 20 %).',
    )
  })

  it('un clic sur une ligne montre le détail champ par champ', async () => {
    const { calls, dialog } = await open()
    fireEvent.click(within(dialog).getByText('POST /livres').closest('tr')!)
    await waitFor(() => expect(calls.some((c) => c.includes('methode=POST+%2Flivres'))).toBe(true))
    const section = await within(dialog).findByRole('region', { name: 'Corps de la requête' })
    expect(within(section).getByText('type différent')).toBeInTheDocument()
    expect(within(section).getByText('en plus')).toBeInTheDocument()
    expect(within(dialog).getByText('Livres passerelle : 2 écarts de champs')).toBeInTheDocument()
    // Contrat reconstruit : sa méthode et son fichier à la ligne en tête de colonne ; sans
    // `sources:read`, pas de lien vers l'explorateur raw.
    expect(within(section).getByText('AddBook')).toBeInTheDocument()
    expect(within(section).getByRole('link', { name: 'src/Library/BooksController.cs:30' })).toHaveAttribute(
      'href',
      'https://forge.example.org/acme/librairie/BooksController.cs#L30',
    )
    expect(within(section).queryByRole('link', { name: 'Ouvrir la classe dans l’explorateur raw' })).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: '← Retour au tableau' }))
    expect(within(dialog).getByText('GET /livres/{id}')).toBeInTheDocument()
  })

  it('avec sources:read, la classe d’un contrat reconstruit s’ouvre dans l’explorateur raw', async () => {
    setup({ capabilities: ['contrats:read', 'contrats:write', 'sources:read'] })
    await screen.findByText('Livres en direct')
    fireEvent.click(box('Livres en direct'))
    fireEvent.click(box('Livres passerelle'))
    fireEvent.click(screen.getByRole('button', { name: 'Associer (2)' }))
    const dialog = await screen.findByRole('dialog', { name: 'Associer des contrats : comparer les méthodes' })
    fireEvent.click((await within(dialog).findByText('POST /livres')).closest('tr')!)
    const section = await within(dialog).findByRole('region', { name: 'Corps de la requête' })
    // Une seule colonne reconstruite : un seul lien.
    expect(within(section).getByRole('link', { name: 'Ouvrir la classe dans l’explorateur raw' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=librairie&sel=books-controller.schema.yaml',
    )
  })

  it('contrats de fichiers : une ligne par fichier, mêmes états', async () => {
    setup()
    await screen.findByText('Export')
    fireEvent.click(box('Export'))
    fireEvent.click(box('Export bis'))
    fireEvent.click(screen.getByRole('button', { name: 'Associer (2)' }))
    // L'unité comparée suit le format : le titre et l'en-tête de colonne parlent de fichiers.
    const dialog = await screen.findByRole('dialog', { name: 'Associer des contrats : comparer les fichiers' })
    expect(await within(dialog).findByText('stock (STOCK)')).toBeInTheDocument()
    expect(within(dialog).getByText('Fichier · Référence')).toBeInTheDocument()
    expect(within(dialog).getByText('presque pareil')).toBeInTheDocument()
    expect(within(dialog).getByText('un champ facultatif en plus')).toBeInTheDocument()
    expect(within(dialog).queryByRole('alert')).toBeNull()
  })

  it('contrats de messages : une technologie différente est signalée en tête', async () => {
    setup()
    await screen.findByText('Commandes Kafka')
    fireEvent.click(box('Commandes Kafka'))
    fireEvent.click(box('Commandes Rabbit'))
    fireEvent.click(screen.getByRole('button', { name: 'Associer (2)' }))
    const dialog = await screen.findByRole('dialog', { name: 'Associer des contrats : comparer les canaux et messages' })
    expect(await within(dialog).findByText('commandes / CommandePassee')).toBeInTheDocument()
    expect(within(dialog).getByText('Canal / message · Référence')).toBeInTheDocument()
    // Les technologies par leur libellé, pas par leur valeur brute.
    const alerts = within(dialog).getAllByRole('alert').map((a) => a.textContent)
    expect(alerts).toContain(
      '« Commandes Rabbit » passe par RabbitMQ, la référence par Kafka : la technologie n’est pas la même.',
    )
  })
})

describe('Associer des contrats : étape 2, associer', () => {
  async function continueTo() {
    const calls = setup()
    await screen.findByText('Livres en direct')
    fireEvent.click(box('Livres en direct'))
    fireEvent.click(box('Livres passerelle'))
    fireEvent.click(screen.getByRole('button', { name: 'Associer (2)' }))
    const first = await screen.findByRole('dialog', { name: 'Associer des contrats : comparer les méthodes' })
    await within(first).findByText('GET /livres/{id}')
    fireEvent.click(within(first).getByRole('button', { name: 'Continuer →' }))
    const dialog = await screen.findByRole('dialog', { name: 'Associer des contrats : choisir le contrat gardé' })
    return { calls, dialog }
  }

  it('référence gardée par défaut, vue unique préremplie, liens, suppressions et avertissements', async () => {
    const { dialog } = await continueTo()
    expect(within(dialog).getByRole('combobox', { name: 'Contrat gardé' })).toHaveValue('CTR-LIVRES')
    // La seule vue du format est préremplie sur la version sans vue : v1 arrive à côté de v1.
    expect(await within(dialog).findByText('ajoutée v1@passerelle')).toBeInTheDocument()
    expect(within(dialog).getByRole('combobox', { name: 'Vue de la version v1 de CTR-LIVRES-GW' })).toHaveValue(
      'passerelle',
    )
    expect(posted.at(-1)?.body.views).toEqual([
      { contract: 'CTR-LIVRES-GW', version: 'v1', view: 'passerelle' },
      { contract: 'CTR-LIVRES-GW', version: 'v3', view: 'passerelle' },
    ])
    expect(within(dialog).getByText('ajoutée v3@passerelle')).toBeInTheDocument()
    expect(within(dialog).getByText('déjà présente, identique')).toBeInTheDocument()
    expect(within(dialog).getByText('1 objet de la cartographie')).toBeInTheDocument()
    expect(within(dialog).getByText('Lit le stock (flux/REL-STOCK) : CTR-LIVRES-GW')).toBeInTheDocument()
    expect(
      within(dialog).getByText('1 lien public, qui servira le contrat gardé une fois publié'),
    ).toBeInTheDocument()
    const deleted = within(dialog).getByRole('region', { name: 'Contrats supprimés' })
    expect(within(deleted).getByText('Livres passerelle')).toBeInTheDocument()
    expect(within(dialog).getByText(/n’ont pas le même propriétaire/)).toBeInTheDocument()
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'La règle de nommage de la source « Dépôt librairie » calcule encore la clé CTR-LIVRES-GW',
    )
    // Rien à confirmer : « Associer » actif, sans case.
    expect(within(dialog).queryByRole('checkbox')).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Associer' })).toBeEnabled()
  })

  it('« aucune » vue : un fichier différent remplacé, la case débloque « Associer », la sélection se vide', async () => {
    const { calls, dialog } = await continueTo()
    const view = await within(dialog).findByRole('combobox', { name: 'Vue de la version v1 de CTR-LIVRES-GW' })
    fireEvent.change(view, { target: { value: '' } })
    expect(await within(dialog).findByText('⚠ remplace un fichier différent (v1)')).toBeInTheDocument()
    const submit = within(dialog).getByRole('button', { name: 'Associer' })
    expect(submit).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Voir la différence' }))
    await waitFor(() => expect(calls.some((c) => c.startsWith(`${BASE}/associer/difference?genre=version`))).toBe(true))
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'J’ai vu qu’un fichier différent sera remplacé' }))
    expect(submit).toBeEnabled()
    fireEvent.click(submit)
    await waitFor(() => expect(posted.some((p) => p.path === `${BASE}/associer`)).toBe(true))
    const sent = posted.find((p) => p.path === `${BASE}/associer`)!.body
    expect(sent).toMatchObject({ kept: 'CTR-LIVRES', confirmed: true })
    expect(sent.views).toEqual([
      { contract: 'CTR-LIVRES-GW', version: 'v1', view: '' },
      { contract: 'CTR-LIVRES-GW', version: 'v3', view: 'passerelle' },
    ])
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByRole('button', { name: 'Associer (0)' })).toBeDisabled()
  })
})
