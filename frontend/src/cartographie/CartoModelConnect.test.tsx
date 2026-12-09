import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates, ConnectResult } from './urbanArchimate'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

// urban-archimate 0.2.0 : la vue VUE-1 porte déjà REL-PUDO-PARCEL ; une relation nouvelle
// (REL-PUDO-PARCEL-2) attend l'enregistrement.
class FakeArchimate extends HTMLElement {
  static last: FakeArchimate | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  loaded: Record<string, unknown> | null = null
  refreshToolbox = vi.fn(() => Promise.resolve())
  connectedCallback() {
    FakeArchimate.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return {
      modele: {
        id: 'MOD-FLUX',
        elements: ['APP-AMS-PUDO', 'APP-PARCEL21'],
        relationships: ['REL-PUDO-PARCEL'],
        vues: [{ id: 'VUE-1', connexions: [{ id: 'C1', relationship: 'REL-PUDO-PARCEL', de: 'N1', vers: 'N2' }] }],
      },
      graphique: {},
      nouvellesRelations: [{ cle: 'REL-PUDO-PARCEL-2', type: 'flux', source: 'APP-AMS-PUDO', cible: 'APP-PARCEL21' }],
    }
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeArchimate)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const HYDRATED = {
  id: 'MOD-FLUX',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  documents: [
    { chemin: 'a', data: { cle: 'APP-AMS-PUDO', type: 'application', nom: 'AMS PUDO' } },
    { chemin: 'b', data: { cle: 'APP-PARCEL21', type: 'application', nom: 'Parcel21' } },
    { chemin: 'c', data: { cle: 'REL-PUDO-PARCEL', type: 'flux', nom: 'Communique les colis', source: 'APP-AMS-PUDO', cible: 'APP-PARCEL21' } },
  ],
  vues: [{ id: 'VUE-1' }],
}
const SUMMARY = {
  slug: 'flux', id: 'MOD-FLUX', name: 'Flux colis', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 2, relationships: 1, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const FLUX_SCHEMA = { chemin: 'cartographie/types/flux.schema.yaml', data: { title: 'Flux', 'x-archimate': 'Flow', type: 'object' } }
const CONNECT = {
  source: { ref: 'application/APP-AMS-PUDO', cle: 'APP-AMS-PUDO', nom: 'AMS PUDO', type_title: 'Application', archimate: 'ApplicationComponent' },
  cible: { ref: 'application/APP-PARCEL21', cle: 'APP-PARCEL21', nom: 'Parcel21', type_title: 'Application', archimate: 'ApplicationComponent' },
  existantes: [
    {
      ref: 'flux/REL-PARCEL-PUDO', cle: 'REL-PARCEL-PUDO', nom: 'Renvoie les statuts', type: 'flux', type_title: 'Flux',
      archimate: 'Flow', sens: 'inverse',
      objet: { chemin: 'cartographie/objets/flux/rel-parcel-pudo.yaml', data: { cle: 'REL-PARCEL-PUDO', type: 'flux', nom: 'Renvoie les statuts', source: 'APP-PARCEL21', cible: 'APP-AMS-PUDO' } },
    },
    {
      ref: 'flux/REL-PUDO-PARCEL', cle: 'REL-PUDO-PARCEL', nom: 'Communique les colis', type: 'flux', type_title: 'Flux',
      archimate: 'Flow', sens: 'direct',
      objet: { chemin: 'cartographie/objets/flux/rel-pudo-parcel.yaml', data: { cle: 'REL-PUDO-PARCEL', type: 'flux', nom: 'Communique les colis', source: 'APP-AMS-PUDO', cible: 'APP-PARCEL21' } },
    },
  ],
  schemasType: [FLUX_SCHEMA],
  regles: [{ type: 'flux', name: '$.nom' }],
  cles: { flux: ['REL-PARCEL-PUDO', 'REL-PUDO-PARCEL'] },
  permises: {
    archimate: ['Flow'],
    types: [{ slug: 'flux', title: 'Flux', archimate: 'Flow', object_schema: { type: 'object' }, type_schema: FLUX_SCHEMA.data }],
  },
}

function setup(locked: string[] = [], kindRights: unknown = {}) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      let body: unknown = {}
      const p = path.split('?')[0]
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === '/api/spaces/s1/kind-rights') body = kindRights
      else if (p === `${BASE}/modeles/flux`) body = SUMMARY
      else if (p === `${BASE}/modeles/flux/hydrate`) body = HYDRATED
      else if (p === `${BASE}/modeles/flux/outils`) body = { groupes: [] }
      else if (p === `${BASE}/modeles/flux/relier`) body = { ...CONNECT, verrouillees: locked }
      else if (p === `${BASE}/catalogue`) {
        body = { archimate: '3.2', layers: [], base: [], types: [{ name: 'Flow', kind: 'relation', label: 'Flux', layer: '', icon: '', attributes: [], verbs: { out: 'transmet à', in: 'reçoit de' } }] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/modeles/flux']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
})

async function element(): Promise<FakeArchimate> {
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last as FakeArchimate
}

/** Le geste « relier » : la fenêtre s'ouvre, le délégué attend sa réponse (rendue dans
 * un objet : une promesse rendue par une fonction async serait attendue avec elle). */
async function connect(diagram: FakeArchimate): Promise<{ answer: Promise<ConnectResult | null> }> {
  let answer: Promise<ConnectResult | null> = Promise.resolve(null)
  await act(async () => {
    answer = diagram.delegates.connect!('APP-AMS-PUDO', 'APP-PARCEL21')
  })
  await screen.findByRole('dialog', { name: 'Relier' })
  return { answer }
}

describe('Diagramme d’un modèle avec urban-archimate 0.2.0', () => {
  it('boîte à outils : Ossie demande les relations entre les objets posés sur la vue, moins celles déjà posées (da6d73de)', async () => {
    const calls = setup()
    const diagram = await element()
    await diagram.delegates.toolbox!({
      vueId: 'VUE-1',
      elements: ['APP-AMS-PUDO', 'APP-PARCEL21', 'APP-TRANSPORTEUR'],
      elementsVue: ['APP-AMS-PUDO', 'APP-PARCEL21'],
    })
    const url = new URL(calls.filter((c) => c.includes('/outils')).at(-1)!, 'http://x')
    // Les objets de la zone de travail, pas tous ceux du modèle (Gael, 30/11).
    expect(url.searchParams.getAll('elements')).toEqual(['application/APP-AMS-PUDO', 'application/APP-PARCEL21'])
    expect(url.searchParams.getAll('posees')).toEqual(['flux/REL-PUDO-PARCEL'])
  })

  it('relier : les relations existantes, celle déjà posée cochée et grisée ; « Afficher dans le diagramme » rend les cochées (b7e31e48)', async () => {
    const calls = setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    expect(await within(dialog).findByRole('heading', { name: 'Relier AMS PUDO et Parcel21' })).toBeInTheDocument()
    // Un seul appel pour la fenêtre : les types permis viennent avec `relier` (520e0dd8).
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeInTheDocument()
    expect(calls.some((c) => c.includes('/relations-permises'))).toBe(false)
    const placed = within(dialog).getByRole('checkbox', { name: /Communique les colis/ })
    expect(placed).toBeChecked()
    expect(placed).toBeDisabled()
    const user = userEvent.setup()
    // La recherche filtre sur le nom, la clé et le type.
    await user.type(within(dialog).getByRole('searchbox', { name: 'Chercher une relation (nom, clé, type)' }), 'statuts')
    expect(within(dialog).queryByRole('checkbox', { name: /Communique les colis/ })).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('checkbox', { name: /Renvoie les statuts/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Afficher dans le diagramme' }))
    expect(await answer).toEqual({
      relations: [CONNECT.existantes[0].objet],
      schemasType: [FLUX_SCHEMA],
      regles: [{ type: 'flux', name: '$.nom' }],
    })
    expect(screen.queryByRole('dialog', { name: 'Relier' })).not.toBeInTheDocument()
    // Le composant pose les relations (événement `changed`) : la boîte est redemandée, pour
    // ne plus proposer celles qui viennent d'être posées.
    act(() => {
      diagram.dispatchEvent(new Event('changed'))
    })
    await waitFor(() => expect(diagram.refreshToolbox).toHaveBeenCalledTimes(1))
  })

  it('relier : créer une relation nouvelle, sans chemin, avec clé et nom proposés (b7e31e48)', async () => {
    setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    const user = userEvent.setup()
    // Un seul type permis (Flux) : coché d'office (Gael, 01/12).
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeChecked()
    expect(user).toBeDefined()
    // Le nom d'abord ; la clé vient du nom (bug 59039146).
    const fields = within(dialog).getAllByRole('textbox').filter((f) => /connect-(name|key)/.test(f.id))
    expect(fields.map((f) => f.id)).toEqual(['carto-connect-name', 'carto-connect-key'])
    expect(within(dialog).getByLabelText(/Clé/)).toHaveValue('TRANSMET-A-PARCEL21')
    expect(within(dialog).getByLabelText(/Nom/)).toHaveValue('Transmet à Parcel21')
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    const result = await answer
    expect(result?.relations).toEqual([
      { data: { cle: 'TRANSMET-A-PARCEL21', type: 'flux', nom: 'Transmet à Parcel21', source: 'APP-AMS-PUDO', cible: 'APP-PARCEL21' } },
    ])
    expect(result?.schemasType).toEqual([FLUX_SCHEMA])
  })

  it('relier vers un objet verrouillé : créer est grisé avec la raison, afficher une existante reste permis (fb3e6ee5)', async () => {
    setup(['application/APP-PARCEL21'])
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeChecked()
    const create = within(dialog).getByRole('button', { name: 'Créer la relation' })
    expect(create).toBeDisabled()
    expect(create).toHaveAttribute('title', expect.stringContaining('application/APP-PARCEL21'))
    const user = userEvent.setup()
    await user.click(within(dialog).getByRole('checkbox', { name: /Renvoie les statuts/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Afficher dans le diagramme' }))
    expect((await answer)?.relations).toEqual([CONNECT.existantes[0].objet])
  })

  it('relier sans le droit de créer le type Flux : le type est grisé avec la raison, pas masqué (e33f145d)', async () => {
    setup([], {
      defaults: { 'cartographie-objet': ['view', 'create', 'update', 'delete'], 'cartographie-relation': ['create', 'update', 'delete'] },
      kinds: { 'cartographie-relation:flux': [] },
    })
    const diagram = await element()
    await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    const radio = await within(dialog).findByRole('radio', { name: /Flux/ })
    await waitFor(() => expect(radio).toBeDisabled())
    expect(radio.closest('label')).toHaveAttribute('title', 'Votre profil ne permet pas de créer ce type.')
    expect(within(dialog).getByRole('button', { name: 'Créer la relation' })).toBeDisabled()
  })

  it('relier puis annuler : rien n’est posé (b7e31e48)', async () => {
    setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    await userEvent.setup().click(within(screen.getByRole('dialog', { name: 'Relier' })).getByRole('button', { name: 'Annuler' }))
    expect(await answer).toBeNull()
  })
})
