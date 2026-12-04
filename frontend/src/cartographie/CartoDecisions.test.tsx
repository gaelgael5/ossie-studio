import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoDecisionPage } from './CartoDecisionPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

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
    const detail = within(dialog).getByLabelText('Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Vente/ })).not.toBeInTheDocument()
    expect(within(detail).getByRole('option', { name: /Remise/ })).toBeInTheDocument()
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
    await user.selectOptions(within(dialog).getByLabelText('Objet détaillé'), 'decision/DEC-REMISE')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/decisions`)).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/decisions`)
    expect(JSON.parse(String(post?.body))).toEqual({
      key: 'DMN-ELIGIBILITE-AU-CREDIT',
      name: 'Éligibilité au crédit',
      detail_of: 'decision/DEC-REMISE',
    })
  })

  it('sans le droit de modifier : vignettes visibles, ni création, ni import, ni rattachement (critère 5)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Remise client' })
    expect(screen.queryByRole('button', { name: '⇪ Importer un fichier DMN' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouvelle décision' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
    // Ni droit de modifier, ni droit d'écrire les thèmes : pas de menu « … » (ticket c3b4d25d).
    expect(screen.queryByRole('button', { name: 'Actions de la décision' })).not.toBeInTheDocument()
  })

  it('« … » propose « Ajouter dans un thème » avec le seul droit d’écrire les thèmes (ticket c3b4d25d)', async () => {
    const calls = setup({ capabilities: ['cartographie:read', 'themes:write'] })
    await screen.findByRole('link', { name: 'Remise client' })
    const user = userEvent.setup()
    const remise = card('Remise client')
    await user.click(within(remise).getByRole('button', { name: 'Actions de la décision' }))
    // La seule entrée : pas de « Supprimer » sans le droit de modifier la cartographie.
    expect(within(remise).getAllByRole('menuitem')).toHaveLength(1)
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
})
