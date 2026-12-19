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

// urban-archimate 0.2.0 : la vue VUE-1 porte déjà REL-MAGASIN-CAISSE ; une relation nouvelle
// (REL-MAGASIN-CAISSE-2) attend l'enregistrement.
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
        elements: ['APP-MAGASIN', 'APP-CAISSE'],
        relationships: ['REL-MAGASIN-CAISSE'],
        vues: [{ id: 'VUE-1', connexions: [{ id: 'C1', relationship: 'REL-MAGASIN-CAISSE', de: 'N1', vers: 'N2' }] }],
      },
      graphique: {},
      nouvellesRelations: [{ cle: 'REL-MAGASIN-CAISSE-2', type: 'flux', source: 'APP-MAGASIN', cible: 'APP-CAISSE' }],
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
    { chemin: 'a', data: { cle: 'APP-MAGASIN', type: 'application', nom: 'MAGASIN' } },
    { chemin: 'b', data: { cle: 'APP-CAISSE', type: 'application', nom: 'Caisse' } },
    { chemin: 'c', data: { cle: 'REL-MAGASIN-CAISSE', type: 'flux', nom: 'Communique les commandes', source: 'APP-MAGASIN', cible: 'APP-CAISSE' } },
  ],
  vues: [{ id: 'VUE-1' }],
}
const SUMMARY = {
  slug: 'flux', id: 'MOD-FLUX', name: 'Flux commandes', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 2, relationships: 1, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const FLUX_SCHEMA = { chemin: 'cartographie/types/flux.schema.yaml', data: { title: 'Flux', 'x-archimate': 'Flow', type: 'object' } }
const CONNECT = {
  source: { ref: 'application/APP-MAGASIN', cle: 'APP-MAGASIN', nom: 'MAGASIN', type_title: 'Application', archimate: 'ApplicationComponent' },
  cible: { ref: 'application/APP-CAISSE', cle: 'APP-CAISSE', nom: 'Caisse', type_title: 'Application', archimate: 'ApplicationComponent' },
  existantes: [
    {
      ref: 'flux/REL-CAISSE-MAGASIN', cle: 'REL-CAISSE-MAGASIN', nom: 'Renvoie les statuts', type: 'flux', type_title: 'Flux',
      archimate: 'Flow', sens: 'inverse',
      objet: { chemin: 'cartographie/objets/flux/rel-caisse-magasin.yaml', data: { cle: 'REL-CAISSE-MAGASIN', type: 'flux', nom: 'Renvoie les statuts', source: 'APP-CAISSE', cible: 'APP-MAGASIN' } },
    },
    {
      ref: 'flux/REL-MAGASIN-CAISSE', cle: 'REL-MAGASIN-CAISSE', nom: 'Communique les commandes', type: 'flux', type_title: 'Flux',
      archimate: 'Flow', sens: 'direct',
      objet: { chemin: 'cartographie/objets/flux/rel-magasin-caisse.yaml', data: { cle: 'REL-MAGASIN-CAISSE', type: 'flux', nom: 'Communique les commandes', source: 'APP-MAGASIN', cible: 'APP-CAISSE' } },
    },
  ],
  schemasType: [FLUX_SCHEMA],
  regles: [{ type: 'flux', name: '$.nom' }],
  cles: { flux: ['REL-CAISSE-MAGASIN', 'REL-MAGASIN-CAISSE'] },
  permises: {
    archimate: ['Flow'],
    types: [{ slug: 'flux', title: 'Flux', archimate: 'Flow', object_schema: { type: 'object' }, type_schema: FLUX_SCHEMA.data }],
  },
}

function setup(locked: string[] = [], kindRights: unknown = {}, keyRule = false, puts: string[] = []) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(path)
      let body: unknown = {}
      const p = path.split('?')[0]
      if (init?.method === 'PUT') {
        puts.push(String(init.body))
        body = { ...SUMMARY, revision: 'draft:2', created_relations: ['FLX-00001'] }
      } else if (keyRule && p === `${BASE}/types/flux`) body = { identifiant: { actif: true, formule: 'f' } }
      else if (keyRule && p === `${BASE}/types/flux/identifiant/apercu`) {
        body = { key: 'FLX-00000', key_valid: true, preview_number: '00000', error: null }
      } else if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === '/api/spaces/s1/kind-rights') body = kindRights
      else if (p === `${BASE}/modeles/flux`) body = SUMMARY
      else if (p === `${BASE}/modeles/flux/hydrate`) body = HYDRATED
      else if (p === `${BASE}/modeles/flux/outils`) body = { groupes: [] }
      else if (p === `${BASE}/modeles/flux/relier`) body = { ...CONNECT, verrouillees: locked }
      else if (p === `${BASE}/modeles/flux/liens-dessines`) body = { types: [{ type: 'flux', archimate: 'Flow', libelle: 'Flux' }] }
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
    answer = diagram.delegates.connect!('APP-MAGASIN', 'APP-CAISSE')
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
      elements: ['APP-MAGASIN', 'APP-CAISSE', 'APP-PAIEMENT'],
      elementsVue: ['APP-MAGASIN', 'APP-CAISSE'],
    })
    const url = new URL(calls.filter((c) => c.includes('/outils')).at(-1)!, 'http://x')
    // Les objets de la zone de travail, pas tous ceux du modèle (Gael, 30/11).
    expect(url.searchParams.getAll('elements')).toEqual(['application/APP-MAGASIN', 'application/APP-CAISSE'])
    expect(url.searchParams.getAll('posees')).toEqual(['flux/REL-MAGASIN-CAISSE'])
  })

  it('relier : les relations existantes, celle déjà posée cochée et grisée ; « Afficher dans le diagramme » rend les cochées (b7e31e48)', async () => {
    const calls = setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    expect(await within(dialog).findByRole('heading', { name: 'Relier MAGASIN et Caisse' })).toBeInTheDocument()
    // Un seul appel pour la fenêtre : les types permis viennent avec `relier` (520e0dd8).
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeInTheDocument()
    expect(calls.some((c) => c.includes('/relations-permises'))).toBe(false)
    const placed = within(dialog).getByRole('checkbox', { name: /Communique les commandes/ })
    expect(placed).toBeChecked()
    expect(placed).toBeDisabled()
    const user = userEvent.setup()
    // La recherche filtre sur le nom, la clé et le type.
    await user.type(within(dialog).getByRole('searchbox', { name: 'Chercher une relation (nom, clé, type)' }), 'statuts')
    expect(within(dialog).queryByRole('checkbox', { name: /Communique les commandes/ })).not.toBeInTheDocument()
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
    expect(within(dialog).getByLabelText(/Clé/)).toHaveValue('TRANSMET-A-CAISSE')
    expect(within(dialog).getByLabelText(/Nom/)).toHaveValue('Transmet à Caisse')
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    const result = await answer
    expect(result?.relations).toEqual([
      { data: { cle: 'TRANSMET-A-CAISSE', type: 'flux', nom: 'Transmet à Caisse', source: 'APP-MAGASIN', cible: 'APP-CAISSE' } },
    ])
    expect(result?.schemasType).toEqual([FLUX_SCHEMA])
  })

  it('relier vers un objet verrouillé : créer est grisé avec la raison, afficher une existante reste permis (fb3e6ee5)', async () => {
    setup(['application/APP-CAISSE'])
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeChecked()
    const create = within(dialog).getByRole('button', { name: 'Créer la relation' })
    expect(create).toBeDisabled()
    expect(create).toHaveAttribute('title', expect.stringContaining('application/APP-CAISSE'))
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
    // Ni droit sur la cartographie ni sur le modèle (aucun droit `diagramme`) : la maquette
    // est grisée elle aussi, avec sa raison (ba4d7bd9).
    const mockup = within(dialog).getByRole('radio', { name: /Maquette/ })
    expect(mockup).toBeDisabled()
    expect(mockup.closest('label')).toHaveAttribute('title', 'Votre profil ne permet pas de modifier ce modèle.')
  })

  it('relier en maquette : un lien dessiné seulement, rendu dans `generique`, rien pour la cartographie (ba4d7bd9)', async () => {
    const calls = setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    const user = userEvent.setup()
    // Les deux droits : la cartographie est proposée d'abord, la maquette reste à un clic.
    const carto = await within(dialog).findByRole('radio', { name: /Relation de la cartographie/ })
    await waitFor(() => expect(carto).toBeChecked())
    await user.click(within(dialog).getByRole('radio', { name: /Maquette/ }))
    expect(within(dialog).queryByRole('button', { name: 'Créer la relation' })).not.toBeInTheDocument()
    // Un seul type de lien permis : coché d'office.
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeChecked()
    expect(within(dialog).getByText(/Le lien n’existe que dans ce modèle/)).toBeInTheDocument()
    // Les types viennent de la règle entre les TYPES des deux bouts, comme pour un générique.
    const url = new URL(calls.find((c) => c.includes('/liens-dessines'))!, 'http://x')
    expect([url.searchParams.get('source'), url.searchParams.get('cible')]).toEqual(['application', 'application'])
    await user.type(within(dialog).getByLabelText('Libellé'), 'Envoie le panier')
    await user.click(within(dialog).getByRole('button', { name: 'Tracer le lien' }))
    expect(await answer).toEqual({ generique: { type: 'flux', archimate: 'Flow', nom: 'Envoie le panier' } })
    expect(screen.queryByRole('dialog', { name: 'Relier' })).not.toBeInTheDocument()
  })

  it('relier sans droit de créer une relation mais avec le droit d’écrire le modèle : cartographie grisée, maquette présélectionnée (ba4d7bd9)', async () => {
    setup([], {
      defaults: { 'cartographie-objet': ['view', 'create', 'update', 'delete'], 'cartographie-relation': [], diagramme: ['create', 'update', 'delete'] },
      kinds: {},
    })
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    const mockup = await within(dialog).findByRole('radio', { name: /Maquette/ })
    await waitFor(() => expect(mockup).toBeChecked())
    const carto = within(dialog).getByRole('radio', { name: /Relation de la cartographie/ })
    expect(carto).toBeDisabled()
    expect(carto.closest('label')).toHaveAttribute('title', 'Votre profil ne permet de créer aucune relation dans la cartographie.')
    // La partie gauche ne change pas : afficher une relation existante reste possible.
    expect(within(dialog).getByRole('checkbox', { name: /Renvoie les statuts/ })).toBeEnabled()
    // Le libellé est facultatif.
    const user = userEvent.setup()
    await within(dialog).findByRole('radio', { name: /Flux/ })
    await user.click(within(dialog).getByRole('button', { name: 'Tracer le lien' }))
    expect(await answer).toEqual({ generique: { type: 'flux', archimate: 'Flow' } })
  })

  it('relier avec un type à règle d’identifiant : clé verrouillée, clé provisoire nommée au serveur à l’enregistrement (51f4a51c)', async () => {
    const puts: string[] = []
    const calls = setup([], {}, true, puts)
    const diagram = await element()
    const { answer } = await connect(diagram)
    const dialog = screen.getByRole('dialog', { name: 'Relier' })
    const user = userEvent.setup()
    expect(await within(dialog).findByRole('radio', { name: /Flux/ })).toBeChecked()
    // Comme dans la fiche : la clé ne se saisit pas, l'aperçu montre le numéro fictif.
    const key = within(dialog).getByLabelText(/Clé/)
    await waitFor(() => expect(key).toHaveAttribute('readonly'))
    await waitFor(() => expect(key).toHaveValue('FLX-00000'))
    expect(within(dialog).getByText(/Calculée par la règle du type/)).toBeInTheDocument()
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Créer la relation' })).toBeEnabled())
    await user.click(within(dialog).getByRole('button', { name: 'Créer la relation' }))
    const result = await answer
    // Une clé provisoire pour le composant (son contrat en exige une), tirée du nom.
    const data = result?.relations?.[0].data as { cle: string; type: string; source: string; cible: string }
    expect(data).toMatchObject({ cle: 'TRANSMET-A-CAISSE', type: 'flux' })
    // Rien n'est tiré à l'ouverture : seul l'aperçu est demandé, jamais une écriture.
    expect(calls.some((c) => c.includes('/identifiant/apercu'))).toBe(true)
    expect(puts).toEqual([])
    // À l'enregistrement, la clé provisoire est nommée à part, sans toucher au contrat.
    diagram.save = () => ({
      modele: { id: 'MOD-FLUX', elements: [], relationships: ['TRANSMET-A-CAISSE'], vues: [] },
      graphique: {},
      nouvellesRelations: [data, { cle: 'REL-SAISIE', type: 'flux', source: 'APP-MAGASIN', cible: 'APP-CAISSE' }],
    })
    act(() => {
      diagram.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
    })
    await user.click(await screen.findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(JSON.parse(puts[0]).cles_provisoires).toEqual(['TRANSMET-A-CAISSE'])
  })

  it('relier puis annuler : rien n’est posé (b7e31e48)', async () => {
    setup()
    const diagram = await element()
    const { answer } = await connect(diagram)
    await userEvent.setup().click(within(screen.getByRole('dialog', { name: 'Relier' })).getByRole('button', { name: 'Annuler' }))
    expect(await answer).toBeNull()
  })
})
