import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoModelPage } from './CartoModelPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le composant urban-archimate est servi par le backend. Ici il ne définit rien : l'élément
// créé n'a ni `getExportCapabilities` ni `exportDiagram`, comme un composant d'avant le
// standard d'export — la fenêtre garde alors les choix et les fichiers d'Ossie (ticket
// 13c856d1, non-régression ; le composant au standard est couvert par DiagramExport.test.tsx).
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const DATES = { created_at: '2026-11-20T10:00:00+00:00', created_by: 'alex.r', updated_at: '2026-11-25T10:00:00+00:00', updated_by: 'camille.d' }
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'application', label: 'Application' }],
  base: [],
  types: [],
  viewpoints: [
    { id: 'layered', label: 'En couches', purpose: 'Vue en couches qui traverse toute l’architecture.' },
    { id: 'application-cooperation', label: 'Coopération applicative', purpose: 'Montrer comment les applications collaborent.' },
  ],
}

function model(slug: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    slug,
    id: `MOD-${slug.toUpperCase()}`,
    name,
    description: '',
    path: `cartographie/modeles/${slug}.modele.yaml`,
    graphic: `cartographie/modeles/${slug}.graphique.yaml`,
    rules: 'cartographie/regles/standard.rules.yaml',
    rules_name: 'standard',
    views: [{ id: 'VUE-1', name: 'Vue', viewpoint: '' }],
    elements: 0,
    relationships: 0,
    keys: [],
    refs: [],
    unused_documents: 0,
    errors: 0,
    preview: { boxes: [], links: [] },
    dates: DATES,
    state: null,
    ...extra,
  }
}

const MODELS = [
  model('boutique-applicatif', 'Boutique — vue applicative', {
    description: 'Ce que la boutique expose.',
    views: [
      { id: 'VUE-1', name: 'Coopération', viewpoint: '' },
      { id: 'VUE-2', name: 'Détail', viewpoint: '' },
    ],
    elements: 2,
    relationships: 1,
    keys: ['APP-BOUTIQUE', 'OBJ-COMMANDE', 'REL-ECRIT'],
    refs: ['t/APP-BOUTIQUE', 't/OBJ-COMMANDE', 't/REL-ECRIT'],
    preview: {
      boxes: [
        { x: 40, y: 60, l: 200, h: 80, label: 'Boutique en ligne', kind: 'element' },
        { x: 340, y: 60, l: 120, h: 55, label: 'Commande', kind: 'element' },
      ],
      links: [{ x1: 140, y1: 100, x2: 400, y2: 87 }],
    },
  }),
  model('reclamations', 'Réclamations', {
    keys: ['SRV-CLIENT'],
    refs: ['t/SRV-CLIENT'],
    elements: 1,
    unused_documents: 1,
    errors: 1,
    state: 'created',
    dates: null,
  }),
]
function cartoObject(type: string, key: string, name: string, extra: Record<string, unknown> = {}) {
  return { key, name, type, ref: `${type}/${key}`, type_title: 'T', archimate: '', excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null, ...extra }
}

const OBJECTS = [
  cartoObject('t', 'APP-BOUTIQUE', 'Boutique en ligne'),
  cartoObject('t', 'SRV-CLIENT', 'Service client'),
  cartoObject('t', 'OBJ-FACTURE', 'Facture'),
]

function setup(
  options: { capabilities?: string[]; at?: string; models?: unknown[]; objects?: unknown[]; domains?: unknown } = {},
) {
  const models = options.models ?? MODELS
  const objects = options.objects ?? OBJECTS
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects }
      else if (path === `${BASE}/modeles` && method === 'GET') body = { readonly: false, models, rules: ['metier', 'standard'] }
      else if (path === `${BASE}/processus`) body = { readonly: false, processes: [] }
      else if (path === `${BASE}/domaines`) body = options.domains ?? { domains: [], problems: [] }
      else if (path === `${BASE}/modeles` && method === 'POST') {
        const req = JSON.parse(String(init?.body)) as { slug: string; label: string }
        body = { ...model(req.slug, req.label), state: 'created', dates: null, revision: 'draft:1' }
      } else if (path === `${BASE}/modeles/export/formats`) body = { formats: { mermaid: { genres: ['flowchart'], versions: ['11', '10'] }, plantuml: { genres: ['archimate'], versions: ['1.2023+'] } } }
      else if (path.startsWith(`${BASE}/modeles/boutique-applicatif/export?`)) {
        const q = new URL(path, 'http://t').searchParams
        body = {
          text: q.get('version') === '10' ? 'flowchart LR\n  n_N1["Boutique"]\n' : 'flowchart LR\n  n_N1@{ shape: rect, label: "Boutique" }\n',
          filename: q.get('vue') === 'V2' ? 'boutique-applicatif-v2.mmd' : 'boutique-applicatif-v1.mmd',
          view: q.get('vue') || 'V1',
          views: [{ id: 'V1', name: 'Coopération' }, { id: 'V2', name: 'Détail' }],
          nodes: 1,
          connections: 0,
          skipped: { notes: 2 },
        }
      } else if (path.startsWith(`${BASE}/modeles/`) && method === 'DELETE') body = { deleted: 'x', revision: 'draft:2' }
      else if (path.startsWith(`${BASE}/modeles/`)) body = { ...MODELS[0], problems: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/cartographie/modeles']}>
        <Routes>
          <Route path="/cartographie" element={<CartographiePage />} />
          <Route path="/cartographie/modeles" element={<CartographiePage />} />
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

function card(name: string): HTMLElement {
  const cover = screen.getByRole('link', { name })
  return cover.closest('article') as HTMLElement
}

describe('Cartographie — onglet Modèles (ticket 5a05c7bb)', () => {
  it('écran Modèles indépendant (ticket 1bea81d8) : vignettes avec aperçu, vues, nombres et règles', async () => {
    setup()
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    expect(screen.getByRole('heading', { level: 1, name: 'Modèles' })).toBeInTheDocument()
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    const boutique = card('Boutique — vue applicative')
    expect(within(boutique).getByText('2 vues')).toBeInTheDocument()
    expect(within(boutique).getByText('MOD-BOUTIQUE-APPLICATIF')).toBeInTheDocument()
    expect(within(boutique).getByText('2 objets')).toBeInTheDocument()
    expect(within(boutique).getByText('1 relation')).toBeInTheDocument()
    expect(within(boutique).getByText('règles : standard')).toBeInTheDocument()
    expect(within(boutique).getByText('modifié le 25/11')).toBeInTheDocument()
    expect(boutique.querySelectorAll('.carto-preview-box')).toHaveLength(2)
    expect(boutique.querySelectorAll('.carto-preview-link')).toHaveLength(1)
    // Un modèle à nettoyer est signalé ; il est encore dans le seul brouillon.
    const reclamations = card('Réclamations')
    expect(within(reclamations).getByText('1 document chargé sans objet retenu')).toBeInTheDocument()
    expect(within(reclamations).getByText('nouveau')).toBeInTheDocument()
    expect(within(reclamations).getByRole('link', { name: 'Ouvrir' })).toHaveAttribute(
      'href',
      '/cartographie/modeles/reclamations',
    )
    expect(screen.getByText('2 modèles')).toBeInTheDocument()
  })

  it('filtre « contient l’objet » et recherche (critère 2)', async () => {
    setup()
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const contains = screen.getByRole('combobox', { name: 'Contient l’objet' })
    // Seuls les objets retenus par un modèle sont proposés.
    expect(within(contains).queryByRole('option', { name: /Facture/ })).not.toBeInTheDocument()
    await user.selectOptions(contains, 't/APP-BOUTIQUE')
    expect(screen.getByRole('link', { name: 'Boutique — vue applicative' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Réclamations' })).not.toBeInTheDocument()
    await user.selectOptions(contains, '')
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher un modèle…' }), 'reclam')
    expect(screen.queryByRole('link', { name: 'Boutique — vue applicative' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Réclamations' })).toBeInTheDocument()
  })

  // Bug 3b52c6c7 : une clé n'est unique que dans son type (ticket 421832ee).
  const CRM = cartoObject('application', 'CRM', 'CRM')
  const FICHE_CRM = cartoObject('objet-metier', 'CRM', 'Fiche client CRM')
  const FLUX = cartoObject('flux', 'CRM', 'Flux CRM', { is_relation: true })

  async function containsFilter() {
    await screen.findByRole('link', { name: 'Vue applicative' })
    return screen.getByRole('combobox', { name: 'Contient l’objet' })
  }

  it('même clé dans deux types, un seul retenu : seul celui-là est proposé, et il liste son modèle (bug 3b52c6c7)', async () => {
    setup({
      objects: [CRM, FICHE_CRM, FLUX],
      models: [
        model('vue-applicative', 'Vue applicative', { keys: ['CRM'], refs: ['application/CRM', 'flux/CRM'] }),
        model('autre', 'Autre'),
      ],
    })
    const contains = await containsFilter()
    const values = within(contains).getAllByRole('option').map((o) => (o as HTMLOptionElement).value)
    expect(values).toEqual(['', 'application/CRM', 'flux/CRM'])
    expect(within(contains).queryByRole('option', { name: /Fiche client CRM/ })).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(contains, 'application/CRM')
    expect(screen.getByRole('link', { name: 'Vue applicative' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Autre' })).not.toBeInTheDocument()
    expect(contains).toHaveValue('application/CRM')
    // Une relation retenue se filtre de la même façon (critère 3).
    await user.selectOptions(contains, 'flux/CRM')
    expect(screen.getByRole('link', { name: 'Vue applicative' })).toBeInTheDocument()
  })

  it('même clé dans deux types, chacun retenu par un modèle : deux choix, chacun liste le sien (bug 3b52c6c7)', async () => {
    setup({
      objects: [CRM, FICHE_CRM],
      models: [
        model('vue-applicative', 'Vue applicative', { keys: ['CRM'], refs: ['application/CRM'] }),
        model('vue-metier', 'Vue métier', { keys: ['CRM'], refs: ['objet-metier/CRM'] }),
      ],
    })
    const contains = await containsFilter()
    const user = userEvent.setup()
    await user.selectOptions(contains, 'objet-metier/CRM')
    expect(contains).toHaveValue('objet-metier/CRM')
    expect(screen.getByRole('link', { name: 'Vue métier' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Vue applicative' })).not.toBeInTheDocument()
    await user.selectOptions(contains, 'application/CRM')
    expect(screen.getByRole('link', { name: 'Vue applicative' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Vue métier' })).not.toBeInTheDocument()
  })

  it('créer un modèle : fichiers affichés, « Créer et ouvrir » ouvre le modèle (critère 1)', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouveau modèle' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau modèle' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Vente en magasin')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('vente-en-magasin')
    expect(within(dialog).getByText('cartographie/modeles/vente-en-magasin.modele.yaml')).toBeInTheDocument()
    expect(within(dialog).getByText('cartographie/modeles/vente-en-magasin.graphique.yaml')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Fichier de règles')).toHaveValue('standard')
    expect(within(dialog).getByLabelText('Première vue')).toHaveValue('Vue principale')
    // Ticket 773a9504 : le survol d'un point de vue montre sa raison sans le choisir.
    await user.click(within(dialog).getByRole('button', { name: 'Point de vue' }))
    const list = within(dialog).getByRole('listbox', { name: 'Point de vue' })
    await user.hover(within(list).getByRole('option', { name: 'Coopération applicative' }))
    expect(within(dialog).getByRole('note', { name: 'Raison du point de vue' })).toHaveTextContent('Montrer comment les applications collaborent.')
    expect(within(dialog).getByRole('button', { name: 'Point de vue' })).toHaveTextContent('aucun')
    await user.click(within(list).getByRole('option', { name: 'En couches' }))
    expect(within(dialog).getByRole('button', { name: 'Point de vue' })).toHaveTextContent('En couches')
    expect(within(dialog).getByText('Vue en couches qui traverse toute l’architecture.')).toBeInTheDocument()
    // L'aide de la création, dans le wiki.
    expect(within(dialog).getByRole('link', { name: 'Aide' })).toHaveAttribute(
      'href',
      'https://github.com/gaelgael5/ossie-studio/wiki/Cartographie-Mod%C3%A8les#cr%C3%A9er-un-mod%C3%A8le',
    )
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await screen.findByRole('heading', { name: 'Boutique — vue applicative' })
    const post = calls.find((c) => c.method === 'POST')
    expect(JSON.parse(String(post?.body))).toEqual({
      label: 'Vente en magasin',
      slug: 'vente-en-magasin',
      description: '',
      rules: 'standard',
      view: 'Vue principale',
      viewpoint: 'layered',
    })
    expect(calls.some((c) => c.path === `${BASE}/modeles/vente-en-magasin`)).toBe(true)
  })

  it('un slug déjà pris est refusé avant l’envoi', async () => {
    setup()
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouveau modèle' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouveau modèle' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Réclamations')
    expect(within(dialog).getByText('Ce slug est déjà pris par un modèle.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Créer et ouvrir' })).toBeDisabled()
  })

  it('supprimer un modèle par « … », après confirmation (critère 3)', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const boutique = card('Boutique — vue applicative')
    await user.click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    await user.click(within(boutique).getByRole('menuitem', { name: 'Supprimer le modèle' }))
    await user.click(within(boutique).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/modeles/boutique-applicatif`)).toBe(true),
    )
  })

  it('sans le droit de modifier : vignettes visibles et ouvrables, ni création ni suppression (critère 5)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    expect(screen.queryByRole('button', { name: '+ Nouveau modèle' })).not.toBeInTheDocument()
    // « … » ne propose que l'export, qui n'écrit rien (ticket db06b8e6).
    const boutique = card('Boutique — vue applicative')
    await userEvent.setup().click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    expect(within(boutique).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…'])
    expect(within(card('Réclamations')).getByRole('link', { name: 'Ouvrir' })).toBeInTheDocument()
  })

  it('« … » propose « Ajouter dans un thème » avec le seul droit d’écrire les thèmes (ticket c3b4d25d)', async () => {
    const calls = setup({ capabilities: ['cartographie:read', 'themes:write'] })
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const boutique = card('Boutique — vue applicative')
    await user.click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    // Pas de « Supprimer » sans le droit de modifier la cartographie.
    expect(within(boutique).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…', 'Ajouter dans un thème'])
    await user.click(within(boutique).getByRole('menuitem', { name: 'Ajouter dans un thème' }))
    expect(
      await screen.findByRole('dialog', { name: 'Ajouter « Boutique — vue applicative » dans un thème' }),
    ).toBeInTheDocument()
    // La fenêtre s'ouvre sur le modèle : son type de document et son slug.
    await waitFor(() =>
      expect(
        calls.some((c) => c.path === '/api/spaces/s1/branches/b1/themes/-/appartenances?type=carto_modele&id=boutique-applicatif'),
      ).toBe(true),
    )
    // Le menu s'est refermé derrière la fenêtre.
    expect(within(boutique).queryByRole('menu')).not.toBeInTheDocument()
  })

  // « Ranger dans un domaine… » (ticket 6de133fd) suit « Ajouter dans un thème » quand on a le
  // droit d'écrire la cartographie ; il ne dépend pas du droit sur les thèmes.
  it('critère 4 (ticket c3b4d25d) : sans droit d’écriture sur les thèmes, « … » ne propose pas « Ajouter dans un thème »', async () => {
    setup({ capabilities: ['cartographie:read', 'cartographie:write', 'themes:read'] })
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const boutique = card('Boutique — vue applicative')
    await user.click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    expect(within(boutique).getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Exporter…',
      'Ranger dans un domaine…',
      'Supprimer le modèle',
    ])
  })

  it('avec les deux droits, « … » propose de ranger le modèle dans un thème et de le supprimer (ticket c3b4d25d)', async () => {
    setup({ capabilities: ['cartographie:read', 'cartographie:write', 'themes:write'] })
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const boutique = card('Boutique — vue applicative')
    await user.click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    expect(within(boutique).getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Exporter…',
      'Ajouter dans un thème',
      'Ranger dans un domaine…',
      'Supprimer le modèle',
    ])
  })

  it('« Exporter… » : format, type, version et vue ; aperçu, sauts signalés, téléchargement (ticket db06b8e6)', async () => {
    const calls = setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Boutique — vue applicative' })
    const user = userEvent.setup()
    const boutique = card('Boutique — vue applicative')
    await user.click(within(boutique).getByRole('button', { name: 'Actions du modèle' }))
    await user.click(within(boutique).getByRole('menuitem', { name: 'Exporter…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Exporter le modèle « Boutique — vue applicative »' })
    expect(within(dialog).getByLabelText('Format')).toHaveValue('mermaid')
    expect(within(dialog).getByLabelText('Type')).toHaveDisplayValue('Flowchart (ArchiMate)')
    expect(within(dialog).getByLabelText('Version')).toHaveDisplayValue('Mermaid 11')
    expect(await within(dialog).findByText(/1 élément\(s\), 0 relation\(s\)\. Non exporté ou rendu au plus proche : 2 notes\./)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Télécharger boutique-applicatif-v1.mmd' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'copier' })).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Version'), '10')
    await user.selectOptions(within(dialog).getByLabelText('Vue'), 'V2')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif-v2.mmd' })).toBeInTheDocument()
    const last = calls.filter((c) => c.path.includes('/export?')).pop()!
    expect(Object.fromEntries(new URL(last.path, 'http://t').searchParams)).toEqual({ format: 'mermaid', genre: 'flowchart', version: '10', vue: 'V2' })
    // PlantUML (ticket 410c205e) : son type et sa version remplacent ceux de Mermaid.
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'plantuml')
    expect(within(dialog).getByLabelText('Type')).toHaveDisplayValue('ArchiMate (bibliothèque PlantUML)')
    expect(within(dialog).getByLabelText('Version')).toHaveDisplayValue('PlantUML 1.2023+')
    await waitFor(() => {
      const sent = calls.filter((c) => c.path.includes('/export?')).pop()!
      expect(Object.fromEntries(new URL(sent.path, 'http://t').searchParams)).toEqual({ format: 'plantuml', genre: 'archimate', version: '1.2023+', vue: 'V2' })
    })
    await user.click(within(dialog).getAllByRole('button', { name: 'Fermer' })[0])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('écran du modèle : la pastille dit son domaine, près du titre (ticket 6de133fd)', async () => {
    setup({
      at: '/cartographie/modeles/boutique-applicatif',
      models: [{ ...MODELS[0], domain: 'logistique' }, MODELS[1]],
      domains: { domains: [{ slug: 'logistique', label: 'Logistique', description: '', path: '', counts: {} }], problems: [] },
    })
    const chip = await screen.findByRole('button', { name: 'Domaine : Logistique' })
    expect(chip.closest('.carto-type-head')).not.toBeNull()
    const user = userEvent.setup()
    await user.click(chip)
    expect(screen.getByRole('dialog', { name: 'Ranger « Boutique — vue applicative » dans un domaine' })).toBeInTheDocument()
  })

  it('écran du modèle en lecture seule : la pastille se lit sans se changer (ticket 6de133fd, critère 6)', async () => {
    setup({
      at: '/cartographie/modeles/boutique-applicatif',
      capabilities: ['cartographie:read'],
      models: [{ ...MODELS[0], domain: 'logistique' }, MODELS[1]],
      domains: { domains: [{ slug: 'logistique', label: 'Logistique', description: '', path: '', counts: {} }], problems: [] },
    })
    expect(await screen.findByText('Domaine : Logistique')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Domaine : Logistique' })).not.toBeInTheDocument()
  })
})
