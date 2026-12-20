import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { chooseDetail, openDetail } from './detailPickerTesting'
import { CartoDecisionPage } from './CartoDecisionPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// Le vrai composant est servi par le backend : ici, un élément de remplacement qui garde ce
// qu'Ossie y charge et suit le standard d'export urban-* (urban-dmn 0.3.0, ticket 13c856d1).
class FakeDmn extends HTMLElement {
  static exports: { xml: string | null; inPage: boolean; format: string }[] = []
  readOnly = false
  delegates: Record<string, unknown> = {}
  lastError: string | undefined = undefined
  openedDecisionId: string | undefined = undefined
  xml: string | null = null
  setXml(xml: string) {
    this.xml = xml
  }
  getXml() {
    return this.xml ?? ''
  }
  references() {
    return []
  }
  refreshReferencedNames() {
    return 0
  }
  getExportCapabilities() {
    const one = (id: string, genre: string, version: string, output = 'text') => ({
      id, label: id, mediaType: '', extension: id, output, scope: 'document', options: [],
      genres: [{ id: genre, label: genre }], versions: [{ id: version, label: version }],
    })
    return Promise.resolve({
      standard: '1',
      component: { name: 'urban-dmn', version: '0.3.0' },
      formats: [one('svg', 'drd', '1.1'), one('png', 'drd', '1.2', 'binary'), one('dmn', 'decision', '1.6')],
    })
  }
  exportDiagram(request: { format: string }) {
    FakeDmn.exports.push({ xml: this.xml, inPage: this.isConnected, format: request.format })
    // Le composant nomme le fichier d'après le nom de la décision dans le fichier DMN.
    return Promise.resolve({
      format: request.format, genre: 'drd', version: '1.1', mediaType: 'image/svg+xml', filename: `dish.${request.format}`,
      content: '<svg xmlns="http://www.w3.org/2000/svg"/>', counts: { exported: { element: 1 }, skipped: {} }, warnings: [],
    })
  }
}

beforeAll(() => {
  customElements.define('urban-dmn', FakeDmn)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const PREVIEW = {
  boxes: [
    { x: 160, y: 100, l: 180, h: 80, kind: 'decision', label: 'Remise' },
    { x: 60, y: 260, l: 125, h: 45, kind: 'input', label: 'Client' },
    { x: 320, y: 260, l: 100, h: 63, kind: 'source', label: 'Politique' },
  ],
  links: [{ points: [[120, 260], [200, 180]] }],
}

function decision(key: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    path: `cartographie/decisions/${key.toLowerCase()}.dmn`,
    errors: 0,
    readable: true,
    version: '1.3',
    detail_of: null,
    decisions: 1,
    inputs: 2,
    sources: 1,
    knowledge_models: 0,
    tables: 1,
    unattached_inputs: 0,
    preview: PREVIEW,
    dates: { created_at: '2026-11-30T10:00:00+00:00', created_by: 'camille.d', updated_at: '2026-11-30T10:00:00+00:00', updated_by: 'camille.d' },
    state: null,
    ...extra,
  }
}

const DECISIONS = [
  decision('DMN-REMISE', 'Remise client', {
    detail_of: { key: 'DEC-REMISE', ref: 'decision/DEC-REMISE', name: 'Remise', exists: true },
  }),
  decision('DMN-PLAT', 'Dish', { unattached_inputs: 2 }),
]
const OBJECTS = [
  { key: 'DEC-REMISE', name: 'Remise', archimate: 'BusinessProcess', details: ['dmn'], type: 'decision' },
  { key: 'PRC-VENTE', name: 'Vente', archimate: 'BusinessProcess', details: ['bpmn'], type: 'processus' },
].map((o) => ({ ...o, ref: `${o.type}/${o.key}`, type_title: 'T', excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }))

const CHECK = {
  valid: true,
  error: null,
  version: '1.3',
  has_diagram: true,
  decisions: 3,
  inputs: 2,
  sources: 2,
  knowledge_models: 1,
  tables: 2,
  unattached_inputs: 2,
  attached: 0,
  name: 'Dish',
  suggested_key: 'DMN-DISH',
  preview: PREVIEW,
}

function setup(options: { capabilities?: string[]; at?: string; check?: Record<string, unknown> } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path === `${BASE}/decisions` && method === 'GET') body = { decisions: DECISIONS }
      else if (path === `${BASE}/decisions/verifier`) body = options.check ?? CHECK
      else if (path === `${BASE}/decisions/importer` || (path === `${BASE}/decisions` && method === 'POST')) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string }
        body = { ...decision(req.key, req.name), state: 'created', revision: 'draft:1' }
      } else if (path.endsWith('/renommer')) {
        const req = JSON.parse(String(init?.body)) as { name: string }
        body = { ...DECISIONS[1], name: req.name, revision: 'draft:2' }
      } else if (path.startsWith(`${BASE}/decisions/`)) body = { ...DECISIONS[1], problems: [], content: '<definitions/>' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/cartographie/decisions']}>
        <Routes>
          <Route path="/cartographie/decisions" element={<CartographiePage />} />
          <Route path="/cartographie/decisions/:key" element={<CartoDecisionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  FakeDmn.exports = []
  vi.unstubAllGlobals()
})

function card(name: string): HTMLElement {
  return screen.getByRole('link', { name }).closest('article') as HTMLElement
}

describe('Cartographie — écran Décisions (ticket c5a78542)', () => {
  it('les décisions en vignettes : aperçu, objet détaillé, non rattachée, nombres', async () => {
    setup()
    await screen.findByRole('link', { name: 'Remise client' })
    expect(screen.getByRole('heading', { level: 1, name: 'Décisions' })).toBeInTheDocument()
    const remise = card('Remise client')
    expect(within(remise).getByRole('link', { name: 'Remise' })).toHaveAttribute('href', '/cartographie/objets/decision/DEC-REMISE')
    expect(within(remise).getByText('2 données d’entrée')).toBeInTheDocument()
    expect(within(remise).getByText('1 source d’autorité')).toBeInTheDocument()
    expect(remise.querySelectorAll('.carto-dmn-shape')).toHaveLength(3)
    const dish = card('Dish')
    expect(within(dish).getByText('Non rattachée à un objet de la cartographie')).toBeInTheDocument()
    expect(within(dish).getByText('2 données d’entrée non rattachées')).toBeInTheDocument()
    expect(within(dish).getByRole('button', { name: 'Rattacher…' })).toBeInTheDocument()
  })

  it('filtre « Non rattachées » et recherche', async () => {
    setup()
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Non rattachées' }))
    expect(screen.queryByRole('link', { name: 'Remise client' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Toutes' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher une décision…' }), 'remise')
    expect(screen.getByRole('link', { name: 'Remise client' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Dish' })).not.toBeInTheDocument()
  })

  it('importer un fichier dmn-js : vérifications, aperçu, clé proposée (critère 1)', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier DMN' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier DMN' })
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .dmn'), new File(['<definitions/>'], 'dish.dmn'))
    expect(await within(dialog).findByText('XML DMN 1.3 lisible')).toBeInTheDocument()
    expect(within(dialog).getByText('Dessin présent (DMNDI)')).toBeInTheDocument()
    expect(within(dialog).getByText('3 décisions, 2 données d’entrée, 2 sources d’autorité')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('DMN-DISH')
    expect(within(dialog).getByText('Rangée dans cartographie/decisions/dmn-dish.dmn')).toBeInTheDocument()
    // Seuls les objets dont le type se détaille en DMN sont proposés.
    const detail = await openDetail(user, dialog, 'Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Vente/ })).not.toBeInTheDocument()
    expect(within(detail).getByRole('option', { name: /Remise/ })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Dish' })
    const imported = calls.find((c) => c.path === `${BASE}/decisions/importer`)
    expect(JSON.parse(String(imported?.body))).toEqual({ key: 'DMN-DISH', name: 'Dish', detail_of: null, content: '<definitions/>' })
  })

  it('un fichier sans dessin ne s’importe pas (critère 2)', async () => {
    setup({ check: { ...CHECK, has_diagram: false } })
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier DMN' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier DMN' })
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .dmn'), new File(['x'], 'x.dmn'))
    expect(await within(dialog).findByText('Pas de dessin (DMNDI) : la décision ne s’afficherait pas')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
  })

  it('créer une décision : la clé suit le nom', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouvelle décision' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle décision' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Éligibilité au crédit')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('DMN-ELIGIBILITE-AU-CREDIT')
    await chooseDetail(user, dialog, 'Objet détaillé', 'decision/DEC-REMISE')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/decisions`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/decisions`)
    expect(JSON.parse(String(post?.body))).toEqual({
      key: 'DMN-ELIGIBILITE-AU-CREDIT',
      name: 'Éligibilité au crédit',
      detail_of: 'decision/DEC-REMISE',
    })
  })

  it('renommer depuis le menu « … » de la vignette : le nom seul part (Gael, 20/12/2026)', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    await user.click(within(card('Remise client')).getByRole('button', { name: 'Actions de la décision' }))
    await user.click(screen.getByRole('menuitem', { name: 'Renommer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Renommer « Remise client »' })
    const confirm = within(dialog).getByRole('button', { name: 'Renommer' })
    expect(confirm).toBeDisabled() // même nom : rien à faire
    await user.clear(within(dialog).getByLabelText('Nom'))
    expect(confirm).toBeDisabled() // nom vide
    await user.type(within(dialog).getByLabelText('Nom'), '  Remise en ligne ')
    await user.click(confirm)
    const path = `${BASE}/decisions/DMN-REMISE/renommer`
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === path)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === path)?.body))).toEqual({ name: 'Remise en ligne' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('sans le droit de modifier : vignettes visibles, ni création, ni import, ni rattachement (critère 5)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Remise client' })
    expect(screen.queryByRole('button', { name: '⇪ Importer un fichier DMN' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouvelle décision' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
    // Ni droit de modifier, ni droit d'écrire les thèmes : « … » ne porte que « Exporter… »
    // (ticket 13c856d1 — Gael, 05/12/2026), l'export n'écrit rien.
    const user = userEvent.setup()
    const remise = card('Remise client')
    await user.click(within(remise).getByRole('button', { name: 'Actions de la décision' }))
    expect(within(remise).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…'])
  })

  it('« Exporter… » depuis une vignette : la fenêtre des autres onglets, le fichier au nom de la décision (ticket 13c856d1)', async () => {
    const calls = setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    const remise = card('Remise client')
    await user.click(within(remise).getByRole('button', { name: 'Actions de la décision' }))
    await user.click(within(remise).getByRole('menuitem', { name: 'Exporter…' }))
    // Le menu se referme, la fenêtre s'ouvre sur la décision de la vignette.
    expect(within(remise).queryByRole('menuitem')).not.toBeInTheDocument()
    const dialog = await screen.findByRole('dialog', { name: 'Exporter la décision « Remise client »' })
    // Les formats sont ceux qu'annonce le composant ; le fichier porte la clé de la décision
    // (Gael, 05/12/2026 : Ossie impose son nom), pas le nom que propose le composant.
    await waitFor(() =>
      expect(within(within(dialog).getByLabelText('Format')).getAllByRole('option').map((o) => o.textContent)).toEqual(['SVG', 'PNG', 'DMN (XML)']),
    )
    expect(await within(dialog).findByRole('button', { name: 'Télécharger dmn-remise.svg' })).toBeInTheDocument()
    // Le fichier enregistré de CETTE décision, chargé dans un élément jamais mis dans la page.
    expect(calls.filter((c) => c.path.endsWith('/contenu')).map((c) => c.path)).toEqual([`${BASE}/decisions/DMN-REMISE/contenu`])
    expect(FakeDmn.exports).toEqual([{ xml: '<definitions/>', inPage: false, format: 'svg' }])
    await user.click(within(dialog).getAllByRole('button', { name: 'Fermer' })[0])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('« … » propose « Ajouter dans un thème » avec le seul droit d’écrire les thèmes (ticket c3b4d25d)', async () => {
    const calls = setup({ capabilities: ['cartographie:read', 'themes:write'] })
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    const remise = card('Remise client')
    await user.click(within(remise).getByRole('button', { name: 'Actions de la décision' }))
    // Pas de « Supprimer » sans le droit de modifier la cartographie.
    expect(within(remise).getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Exporter…', 'Ajouter dans un thème'])
    await user.click(within(remise).getByRole('menuitem', { name: 'Ajouter dans un thème' }))
    expect(await screen.findByRole('dialog', { name: 'Ajouter « Remise client » dans un thème' })).toBeInTheDocument()
    await waitFor(() =>
      expect(
        calls.some((c) => c.path === '/api/spaces/s1/branches/b1/themes/-/appartenances?type=decision&id=DMN-REMISE'),
      ).toBe(true),
    )
  })

  it('la page d’une décision en lecture : badge « lecture seule », ni rattachement ni enregistrement', async () => {
    // L’éditeur s’ouvre en lecture seule (ticket 9bdd5298) : couvert par CartoDecisionOpen.test.
    setup({ at: '/cartographie/decisions/DMN-PLAT', capabilities: ['cartographie:read'] })
    expect(await screen.findByRole('heading', { level: 1, name: 'Dish' })).toBeInTheDocument()
    expect(screen.getByText('lecture seule')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  it('écran de la décision en lecture : la pastille du domaine se lit sans se changer (ticket 6de133fd)', async () => {
    setup({ at: '/cartographie/decisions/DMN-PLAT', capabilities: ['cartographie:read'] })
    const chip = await screen.findByText('Sans domaine')
    expect(chip.closest('.carto-type-head')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Sans domaine' })).not.toBeInTheDocument()
  })
})
