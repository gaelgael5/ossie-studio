import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates } from './urbanArchimate'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// Le vrai composant est servi par le backend : ici, un élément de remplacement qui
// garde ce qu'Ossie lui passe.
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

class FakeArchimate extends HTMLElement {
  static last: FakeArchimate | null = null
  /** Les éléments ajoutés au document : un modèle relu ne doit pas en créer un autre. */
  static created: FakeArchimate[] = []
  /** Les appels faits à un élément déjà retiré du document (bug 6b5aa6d4). */
  static detachedCalls: string[] = []
  /** Retient le chargement du modèle suivant tant qu'il n'est pas relâché. */
  static hold: Promise<void> | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  loaded: Record<string, unknown> | null = null
  /** Les modèles reçus par `loadModel`, dans l'ordre. */
  loads: Record<string, unknown>[] = []
  saved = SAVED
  /** Les objets placés dans une vue (`select` les trouve) et les `select` demandés. */
  static placed = new Set<string>(['APP-BOUTIQUE'])
  selects: string[] = []
  async select(key: string) {
    this.selects.push(key)
    const found = FakeArchimate.placed.has(key)
    this.settledSelects += 1
    return found
  }
  /** Les recentrages demandés (`fit`, comme « Recentrer »). */
  fits = 0
  /** Combien de `select` étaient réglés quand le recentrage a eu lieu. */
  selectsAtFit: number[] = []
  settledSelects = 0
  fit() {
    this.fits += 1
    this.selectsAtFit.push(this.settledSelects)
    return 1
  }
  connectedCallback() {
    FakeArchimate.last = this
    FakeArchimate.created.push(this)
  }
  async loadModel(model: Record<string, unknown>) {
    this.loads.push(model)
    if (FakeArchimate.hold) await FakeArchimate.hold
    this.loaded = model
    return { warnings: [] }
  }
  // Comme le vrai composant : retiré du document, il ne répond plus.
  save() {
    if (!this.isConnected) {
      FakeArchimate.detachedCalls.push('save')
      throw new Error('composant non attaché au document')
    }
    return this.saved
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeArchimate)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const SAVED = {
  modele: { id: 'MOD-BOUTIQUE', regles: 'r', graphique: 'g', elements: ['APP-BOUTIQUE'] },
  graphique: { vues: { 'VUE-1': { noeuds: { N1: { x: 80, y: 60 } } } } },
  nouvellesRelations: [{ cle: 'REL-NOUVELLE', type: 'acces', source: 'A', cible: 'B' }],
}
const HYDRATED = {
  id: 'MOD-BOUTIQUE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  documents: [{ chemin: 'c', data: { cle: 'PRC-PRISE-COMMANDE', type: 'processus-metier', nom: 'Prise de commande' } }],
}
const CATALOG = {
  archimate: '3.2',
  layers: [],
  base: [],
  types: [],
  viewpoints: [
    { id: 'layered', label: 'En couches', purpose: 'Vue en couches qui traverse toute l’architecture.' },
    { id: 'application-cooperation', label: 'Coopération applicative', purpose: 'Montrer comment les applications collaborent.' },
  ],
}
const SUMMARY = {
  slug: 'boutique', id: 'MOD-BOUTIQUE', name: 'Boutique', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

function setup(
  options: {
    capabilities?: string[]
    refused?: boolean
    saveRefused?: boolean
    changesOnSave?: boolean
    description?: string
    entry?: string
  } = {},
) {
  const calls: string[] = []
  const puts: string[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(path)
      let status = 200
      let body: unknown = {}
      if (init?.method === 'PUT') {
        puts.push(String(init.body))
        if (options.saveRefused) {
          status = 409
          body = {
            error: 'carto_model_relation_refused',
            error_args: { key: 'REL-NOUVELLE', reason: 'object_key_taken', problems: [] },
          }
        } else body = { ...SUMMARY, revision: 'draft:3', created_relations: ['REL-NOUVELLE'] }
      } else if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/modeles/boutique`) body = { ...SUMMARY, description: options.description ?? '' }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/modeles/boutique/hydrate` && options.refused) {
        status = 409
        body = {
          error: 'carto_model_invalid',
          error_args: { problems: [{ path: 'p', code: 'model_key_without_document', detail: 'APP-ABSENT', field: 'elements[0]' }] },
        }
      } else if (path === `${BASE}/modeles/boutique/hydrate`) {
        // Le modèle relu après un enregistrement n'est plus le même (positions, relations
        // devenues des objets) : il est rechargé dans le diagramme.
        body = options.changesOnSave && puts.length > 0 ? { ...HYDRATED, graphique: { chemin: 'g', data: { relu: puts.length } } } : HYDRATED
      }
      else if (path.startsWith(`${BASE}/modeles/boutique/outils`)) {
        body = {
          groupes: [
            { id: 'application', libelle: 'Application', outils: [{ cle: 'APP-BOUTIQUE', libelle: 'Boutique en ligne', icone: '<svg/>' }] },
            { id: 'relations', libelle: '', outils: [{ cle: 'REL-1', libelle: 'Écrit (A → B)' }] },
          ],
        }
      } else if (path === `${BASE}/modeles/boutique/pose/OBJ-FACTURE`) {
        body = { objet: { chemin: 'c', data: { cle: 'OBJ-FACTURE', type: 'document', nom: 'Facture' } }, regles: { name: '$.nom' } }
      } else if (path.includes('/relations-permises')) {
        body = {
          archimate: ['Access', 'Association'],
          types: [
            { slug: 'acces', title: 'Accès', archimate: 'Access', object_schema: {}, type_schema: { title: 'Accès', 'x-archimate': 'Access' } },
            { slug: 'association', title: 'Association', archimate: 'Association', object_schema: {}, type_schema: { title: 'Association', 'x-archimate': 'Association' } },
          ],
        }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.entry ?? '/cartographie/modeles/boutique']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return Object.assign(calls, { puts, unmount })
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
  FakeArchimate.created = []
  FakeArchimate.detachedCalls = []
  FakeArchimate.hold = null
  FakeArchimate.placed = new Set(['APP-BOUTIQUE'])
})

async function element(): Promise<FakeArchimate> {
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last as FakeArchimate
}

describe('Cartographie — ouvrir un modèle (ticket f5421cc7)', () => {
  it('le modèle hydraté par Ossie est passé au composant, modifiable avec le droit (critère 1)', async () => {
    setup()
    expect(await screen.findByRole('heading', { name: 'Boutique' })).toBeInTheDocument()
    const diagram = await element()
    expect(diagram.loaded).toEqual(HYDRATED)
    expect(diagram.readOnly).toBe(false)
    // Le retour et le chemin portent le nom de l'entrée du menu (ticket 0e6783c4).
    expect(screen.getByRole('link', { name: '← Diagrammes' })).toHaveAttribute('href', '/cartographie/modeles')
    expect(screen.getByRole('link', { name: 'Diagrammes' })).toHaveAttribute('href', '/cartographie/modeles')
    expect(screen.queryByRole('link', { name: /Modèles/ })).not.toBeInTheDocument()
  })

  it('boîte à outils : objets existants par type, relations existantes, filtrées par le point de vue (critère 2)', async () => {
    const calls = setup()
    const diagram = await element()
    const groups = await diagram.delegates.toolbox!({ pointDeVue: 'application-cooperation', vueId: 'VUE-1' })
    expect(calls).toContain(`${BASE}/modeles/boutique/outils?point_de_vue=application-cooperation`)
    expect(groups.map((g) => [g.id, g.libelle])).toEqual([
      ['application', 'Application'],
      ['relations', 'Relations existantes'],
    ])
  })

  it('délégué de pose : la clé part vers Ossie, l’objet et sa règle reviennent (critère 3)', async () => {
    const calls = setup()
    const diagram = await element()
    const dropped = await diagram.delegates.drop!('OBJ-FACTURE')
    expect(calls).toContain(`${BASE}/modeles/boutique/pose/OBJ-FACTURE`)
    expect(dropped.objet.data.nom).toBe('Facture')
    expect(dropped.regles).toEqual({ name: '$.nom' })
  })

  it('relations permises : les types de l’espace, au format du contrat (critère 4)', async () => {
    const calls = setup()
    const diagram = await element()
    // Le composant donne les clés des nœuds ; l'API reçoit `type/CLÉ`, d'après les
    // documents du modèle et les objets posés (ticket 421832ee).
    await diagram.delegates.drop!('OBJ-FACTURE')
    const allowed = await diagram.delegates.allowedRelations!('PRC-PRISE-COMMANDE', 'OBJ-FACTURE')
    expect(calls).toContain(
      `${BASE}/objets/processus-metier/PRC-PRISE-COMMANDE/relations-permises?cible=document%2FOBJ-FACTURE`,
    )
    expect(allowed).toEqual([
      { type: 'acces', archimate: 'Access', libelle: 'Accès', schema: { title: 'Accès', 'x-archimate': 'Access' } },
      { type: 'association', archimate: 'Association', libelle: 'Association', schema: { title: 'Association', 'x-archimate': 'Association' } },
    ])
  })

  it('sans le droit de modifier : diagramme en lecture seule (critère 7)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    const diagram = await element()
    expect(diagram.readOnly).toBe(true)
    expect(screen.getByText('lecture seule')).toBeInTheDocument()
  })

  it('un modèle incohérent ne s’ouvre pas : le problème est nommé', async () => {
    setup({ refused: true })
    // Traduit (plus de code brut « Fichier du type : model_… »), avec l'endroit du fichier.
    expect(
      await screen.findByText('clé sans document gardé dans le modèle (APP-ABSENT) — elements[0]'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/model_key_without_document/)).not.toBeInTheDocument()
    expect(FakeArchimate.last).toBeNull()
  })

  it('enregistrer : ce que rend le composant part vers Ossie, puis le modèle est rechargé (ticket c3dd045c)', async () => {
    const calls = setup()
    const diagram = await element()
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    act(() => {
      diagram.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    expect(await screen.findByText('modifié, non enregistré')).toBeInTheDocument()
    const hydrations = () => calls.filter((c) => c.endsWith('/hydrate')).length
    const before = hydrations()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.puts).toHaveLength(1))
    expect(JSON.parse(calls.puts[0])).toEqual({ ...SAVED, objets: [] })
    await waitFor(() => expect(hydrations()).toBeGreaterThan(before))
    await waitFor(() => expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument())
  })

  it('modèle relu après l’enregistrement : rechargé dans le même composant, qui reste appelé (bug 6b5aa6d4)', async () => {
    const calls = setup({ changesOnSave: true })
    const first = await element()
    act(() => {
      first.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    // Le rechargement est retenu : c'est dans cet intervalle qu'Ossie appelait autrefois un
    // composant retiré (« composant non attaché au document »).
    let release: () => void = () => undefined
    FakeArchimate.hold = new Promise<void>((resolve) => {
      release = resolve
    })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(first.loads).toHaveLength(2))
    // Aucun autre composant : le même, toujours dans le document, reçoit le modèle relu.
    expect(FakeArchimate.created).toEqual([first])
    expect(first.isConnected).toBe(true)
    expect(first.loads[1]).toMatchObject({ graphique: { data: { relu: 1 } } })
    // Pendant le rechargement, il demande sa boîte à outils et signale une sélection vide,
    // comme le vrai : rien ne part vers un composant retiré.
    await first.delegates.toolbox!({ pointDeVue: 'application-cooperation', vueId: 'VUE-1' })
    act(() => {
      first.dispatchEvent(new CustomEvent('selection', { detail: {} }))
    })
    expect(FakeArchimate.detachedCalls).toEqual([])
    // Une fois rechargé, c'est toujours lui qu'on enregistre.
    first.saved = { ...SAVED, graphique: { vues: { 'VUE-1': { noeuds: { N1: { x: 1, y: 2 } } } } } }
    await act(async () => release())
    await waitFor(() => expect(first.loaded).toBe(first.loads[1]))
    act(() => {
      first.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.puts).toHaveLength(2))
    expect(JSON.parse(calls.puts[1]).graphique).toEqual(first.saved.graphique)
    expect(FakeArchimate.created).toEqual([first])
    expect(FakeArchimate.detachedCalls).toEqual([])
  })

  it('à l’ouverture, le dessin est centré une fois ; pas après un enregistrement (Gael, 12/12/2026)', async () => {
    setup({ changesOnSave: true })
    const diagram = await element()
    await waitFor(() => expect(diagram.loaded).not.toBeNull())
    await waitFor(() => expect(diagram.fits).toBe(1))
    act(() => {
      diagram.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(diagram.loads).toHaveLength(2))
    await waitFor(() => expect(diagram.loaded).toBe(diagram.loads[1]))
    // Rechargé sur place : le cadrage choisi par la personne n'est pas touché.
    expect(diagram.fits).toBe(1)
  })

  it('page quittée : le composant est retiré et n’est plus appelé (`onDetached`, bug 6b5aa6d4)', async () => {
    const calls = setup()
    const diagram = await element()
    calls.unmount()
    expect(diagram.isConnected).toBe(false)
    // Un événement tardif du composant retiré (sélection vidée) : sans `onDetached`, la page
    // le croirait encore là et lui redemanderait son modèle pour les comptes.
    act(() => {
      diagram.dispatchEvent(new CustomEvent('selection', { detail: {} }))
    })
    expect(FakeArchimate.detachedCalls).toEqual([])
  })

  it('une nouvelle relation refusée : l’erreur nomme sa clé, le dessin reste modifié', async () => {
    setup({ saveRefused: true })
    const diagram = await element()
    act(() => {
      diagram.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'model' } }))
    })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/REL-NOUVELLE/)).toBeInTheDocument()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })

  it('sans le droit de modifier : pas de bouton « Enregistrer »', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await element()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })
})

describe('Cartographie — propriétés d’un modèle (Gael, 12/12/2026)', () => {
  const DESCRIPTION = 'Vue de l’écosystème applicatif'

  it('la description quitte l’en-tête ; les pastilles sont sur la ligne du titre', async () => {
    setup({ description: DESCRIPTION })
    const title = await screen.findByRole('heading', { name: 'Boutique' })
    await element()
    expect(screen.queryByText(DESCRIPTION)).not.toBeInTheDocument()
    expect(title).toHaveAttribute('title', DESCRIPTION)
    const head = title.parentElement as HTMLElement
    expect(head).toHaveClass('carto-model-head')
    expect(head).toHaveTextContent('MOD-BOUTIQUE')
  })

  it('« Propriétés » : nom et description changés partent avec « Enregistrer », dans le modèle', async () => {
    const calls = setup({ description: DESCRIPTION })
    await element()
    const user = userEvent.setup()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Propriétés' }))
    const dialog = screen.getByRole('dialog', { name: 'Propriétés du modèle' })
    const name = within(dialog).getByLabelText('Libellé')
    const description = within(dialog).getByLabelText('Description')
    expect(name).toHaveValue('Boutique')
    expect(description).toHaveValue(DESCRIPTION)
    // Rien de changé : rien à appliquer.
    expect(within(dialog).getByRole('button', { name: 'Appliquer' })).toBeDisabled()
    await user.clear(name)
    await user.type(name, 'Boutique en ligne')
    await user.clear(description)
    await user.type(description, 'Nouvelle description')
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    // Appliqué à l'écran, pas encore écrit : l'en-tête suit, « Enregistrer » s'active.
    expect(screen.getByRole('heading', { name: 'Boutique en ligne' })).toBeInTheDocument()
    expect(calls.puts).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.puts).toHaveLength(1))
    expect(JSON.parse(calls.puts[0]).modele).toEqual({
      ...SAVED.modele,
      nom: 'Boutique en ligne',
      description: 'Nouvelle description',
    })
  })

  it('une description vidée est retirée du modèle envoyé', async () => {
    const calls = setup({ description: DESCRIPTION })
    const diagram = await element()
    const withDescription: typeof SAVED.modele & { nom?: string; description?: string } = {
      ...SAVED.modele,
      nom: 'Boutique',
      description: DESCRIPTION,
    }
    diagram.saved = { ...SAVED, modele: withDescription }
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Propriétés' }))
    await user.clear(screen.getByLabelText('Description'))
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.puts).toHaveLength(1))
    expect(JSON.parse(calls.puts[0]).modele).toEqual({ ...SAVED.modele, nom: 'Boutique' })
  })

  it('un libellé vide ne s’applique pas', async () => {
    setup()
    await element()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Propriétés' }))
    await user.clear(screen.getByLabelText('Libellé'))
    expect(screen.getByText('Le libellé est obligatoire.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeDisabled()
  })

  it('en lecture seule : les propriétés se lisent, ne s’appliquent pas', async () => {
    setup({ capabilities: ['cartographie:read'], description: DESCRIPTION })
    await element()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Propriétés' }))
    expect(screen.getByLabelText('Description')).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Appliquer' })).not.toBeInTheDocument()
    await user.click(within(screen.getByRole('dialog')).getAllByRole('button', { name: 'Fermer' }).at(-1)!)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('Cartographie — « + » des onglets : la fenêtre « Nouvelle vue » d’Ossie (Gael, 12/12/2026)', () => {
  it('le délégué ouvre la fenêtre ; le point de vue se choisit dans la liste de « Nouveau modèle »', async () => {
    setup()
    const diagram = await element()
    const user = userEvent.setup()
    let answer: Promise<unknown> = Promise.resolve()
    act(() => {
      answer = diagram.delegates.addView!({ vues: [] })
    })
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle vue' })
    expect(within(dialog).getByRole('button', { name: 'Ajouter' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Nom de la vue'), '  Flux commandes ')
    // La liste est celle du catalogue, comme dans « Nouveau modèle », avec la raison au survol.
    await user.click(within(dialog).getByRole('button', { name: 'Point de vue' }))
    const option = await within(dialog).findByRole('option', { name: 'Coopération applicative' })
    await user.hover(option)
    expect(within(dialog).getByText('Montrer comment les applications collaborent.')).toBeInTheDocument()
    await user.click(option)
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await expect(answer).resolves.toEqual({ nom: 'Flux commandes', pointDeVue: 'application-cooperation' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('sans point de vue : la vue part sans point de vue', async () => {
    setup()
    const diagram = await element()
    const user = userEvent.setup()
    let answer: Promise<unknown> = Promise.resolve()
    act(() => {
      answer = diagram.delegates.addView!({ vues: [] })
    })
    await user.type(await screen.findByLabelText('Nom de la vue'), 'Vue simple{Enter}')
    await expect(answer).resolves.toEqual({ nom: 'Vue simple' })
  })

  it('Annuler ou Échap : le composant reçoit null, rien n’est ajouté', async () => {
    setup()
    const diagram = await element()
    const user = userEvent.setup()
    let answer: Promise<unknown> = Promise.resolve()
    act(() => {
      answer = diagram.delegates.addView!({ vues: [] })
    })
    await user.click(await screen.findByRole('button', { name: 'Annuler' }))
    await expect(answer).resolves.toBeNull()
    act(() => {
      answer = diagram.delegates.addView!({ vues: [] })
    })
    await screen.findByRole('dialog', { name: 'Nouvelle vue' })
    await user.keyboard('{Escape}')
    await expect(answer).resolves.toBeNull()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('Cartographie — ouvrir un modèle sur un objet (lien « Références » de sa fiche)', () => {
  it('?objet=CLÉ : l’objet est sélectionné, sur une vue qui le place, au premier chargement seulement', async () => {
    const calls = setup({ entry: '/cartographie/modeles/boutique?objet=APP-BOUTIQUE', changesOnSave: true })
    const first = await element()
    await waitFor(() => expect(first.selects).toEqual(['APP-BOUTIQUE']))
    expect(screen.queryByText(/n’est placé dans aucune/)).toBeNull()
    // « Enregistrer » relit le modèle : l'objet n'est pas resélectionné.
    act(() => {
      first.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
    })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.puts).toHaveLength(1))
    await waitFor(() => expect(FakeArchimate.last?.loads.length ?? 0).toBeGreaterThan(1))
    expect(FakeArchimate.created.flatMap((e) => e.selects)).toEqual(['APP-BOUTIQUE'])
  })

  it('retenu sans être placé dans aucune vue : la page le dit', async () => {
    FakeArchimate.placed = new Set()
    setup({ entry: '/cartographie/modeles/boutique?objet=APP-ABSENTE' })
    expect(await screen.findByText(/APP-ABSENTE est retenu par ce modèle, mais n’est placé dans aucune de ses vues/)).toBeInTheDocument()
  })

  it('objet demandé et placé : `select` est appelé, `fit` ne l’est pas (bug b9d9e405)', async () => {
    setup({ entry: '/cartographie/modeles/boutique?objet=APP-BOUTIQUE' })
    const el = await element()
    await waitFor(() => expect(el.selects).toEqual(['APP-BOUTIQUE']))
    await new Promise((r) => setTimeout(r, 50))
    expect(el.fits).toBe(0)
  })

  it('objet demandé mais placé nulle part : rien à garder à l’écran, le dessin est centré après `select`', async () => {
    FakeArchimate.placed = new Set()
    setup({ entry: '/cartographie/modeles/boutique?objet=APP-ABSENTE' })
    const el = await element()
    await waitFor(() => expect(el.fits).toBe(1))
    expect(el.selectsAtFit).toEqual([1])
  })

  it('sans ?objet : rien n’est sélectionné', async () => {
    setup()
    const el = await element()
    await new Promise((r) => setTimeout(r, 20))
    expect(el.selects).toEqual([])
  })
})
