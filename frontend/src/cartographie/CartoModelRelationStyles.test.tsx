import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import { DiagramReader } from './DiagramReader'

// Ticket 1b3f33e3 : les relations d'un modèle ArchiMate sont dessinées avec le style de leur
// type. Ossie donne au composant la table `{ slug du type: style }` (`setRelationStyles`),
// lue dans la liste des types ; le composant ne l'enregistre jamais. Espace inventé : une
// librairie en ligne, ses applications et leurs flux.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

class FakeArchimate extends HTMLElement {
  /** Faux : une version du composant sans `setRelationStyles` (critère 7). */
  static withStyles = true
  static last: FakeArchimate | null = null
  delegates = {}
  readOnly = false
  noUntranslatedMark = false
  loaded: Record<string, unknown> | null = null
  styles: Record<string, unknown>[] = []
  setRelationStyles?: (styles: Record<string, unknown>) => void
  constructor() {
    super()
    if (FakeArchimate.withStyles) this.setRelationStyles = (styles) => void this.styles.push(styles)
  }
  connectedCallback() {
    FakeArchimate.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  // Le composant n'écrit jamais le style : `save()` rend le même modèle avec ou sans table.
  save() {
    return { modele: { id: 'MOD-LIB', elements: ['APP-CAISSE'] }, graphique: { vues: [] }, nouvellesRelations: [] }
  }
}

beforeAll(() => {
  if (!customElements.get('urban-archimate')) customElements.define('urban-archimate', FakeArchimate)
})

const CARTO = '/api/spaces/s1/branches/b1/cartographie'
const BASE = `${CARTO}/modeles/librairie`
const SUMMARY = {
  slug: 'librairie', id: 'MOD-LIB', name: 'librairie', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const HYDRATED = {
  id: 'MOD-LIB',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  documents: [
    { chemin: 'a', data: { cle: 'APP-CAISSE', type: 'application', nom: 'Caisse' } },
    { chemin: 'b', data: { cle: 'APP-STOCK', type: 'application', nom: 'Stock' } },
    { chemin: 'f', data: { cle: 'FLX-VENTE', type: 'flux', nom: 'Vente', source: 'APP-CAISSE', cible: 'APP-STOCK' } },
    { chemin: 's', data: { cle: 'SRV-1', type: 'service', nom: 'Sert', source: 'APP-CAISSE', cible: 'APP-STOCK' } },
  ],
}
const PLEIN = { motif: 'plein', couleur: '#1f6feb', epaisseur: 2 }

function typesOf(fluxStyle: Record<string, unknown> | null) {
  return [
    { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', style: null, path: 'a', properties: 0, objects: 2, state: null },
    { slug: 'flux', title: 'Flux', archimate: 'Flow', style: fluxStyle, path: 'f', properties: 0, objects: 1, state: null },
    { slug: 'service', title: 'Sert', archimate: 'Serving', style: null, path: 's', properties: 0, objects: 1, state: null },
    // Le type d'un lien dessiné de maquette (ticket 4a43e2d2), sans objet dans ce modèle.
    { slug: 'acces-maquette', title: 'Accès', archimate: 'Access', style: { motif: 'pointilles' }, path: 'm', properties: 0, objects: 0, state: null },
  ]
}

/** Le type tel que le serveur le sert, changeable entre deux ouvertures (critères 3 et 4). */
const served = { flux: PLEIN as Record<string, unknown> | null }

function stubFetch(puts: Record<string, unknown>[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (init?.method === 'PUT') {
        puts.push(JSON.parse(String(init.body)) as Record<string, unknown>)
        body = { ...SUMMARY, revision: 'draft:2', created_relations: [] }
      } else if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === BASE) body = SUMMARY
      else if (path === `${BASE}/hydrate`) body = HYDRATED
      else if (path === `${CARTO}/types`) body = { readonly: false, types: typesOf(served.flux) }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
}

function openEditor(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  const puts: Record<string, unknown>[] = []
  stubFetch(puts)
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/modeles/librairie']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { puts, ...view }
}

async function lastStyles(): Promise<Record<string, unknown>> {
  await waitFor(() => expect(FakeArchimate.last?.styles.length ?? 0).toBeGreaterThan(0))
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last!.styles.at(-1)!
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
  FakeArchimate.withStyles = true
  served.flux = PLEIN
})

describe('Modèle ArchiMate : style du trait des relations par type (ticket 1b3f33e3)', () => {
  it('éditeur : la table des types réglés est donnée au composant ; les autres types n’y sont pas', async () => {
    openEditor()
    await waitFor(async () => expect(await lastStyles()).toEqual({ flux: PLEIN, 'acces-maquette': { motif: 'pointilles' } }))
    const styles = await lastStyles()
    expect(styles).not.toHaveProperty('application')
    expect(styles).not.toHaveProperty('service')
  })

  it('lien générique de maquette : son type réglé est dans la table, même sans objet de ce type dans le modèle (critère 6)', async () => {
    openEditor()
    await waitFor(async () => expect(await lastStyles()).toHaveProperty('acces-maquette', { motif: 'pointilles' }))
  })

  it('réglage changé puis retiré sur la fiche du type : le modèle rouvert le prend, puis revient à la notation (critères 3 et 4)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const first = openEditor(client)
    await waitFor(async () => expect((await lastStyles()).flux).toEqual(PLEIN))
    first.unmount()
    // La fiche du type enregistre (elle invalide la liste des types), puis on rouvre le modèle.
    served.flux = { motif: 'tirets' }
    await client.invalidateQueries({ queryKey: ['carto-types'] })
    const second = openEditor(client)
    await waitFor(async () => expect((await lastStyles()).flux).toEqual({ motif: 'tirets' }))
    second.unmount()
    served.flux = null
    await client.invalidateQueries({ queryKey: ['carto-types'] })
    openEditor(client)
    await waitFor(async () => expect(await lastStyles()).toEqual({ 'acces-maquette': { motif: 'pointilles' } }))
  })

  it('« Enregistrer » n’écrit rien du style : même envoi avec ou sans réglage (critère 5)', async () => {
    const sent: Record<string, unknown>[][] = []
    for (const style of [PLEIN, null]) {
      served.flux = style
      const { puts, unmount } = openEditor()
      await lastStyles()
      FakeArchimate.last?.dispatchEvent(new CustomEvent('changed'))
      await userEvent.click(await screen.findByRole('button', { name: 'Enregistrer' }))
      await waitFor(() => expect(puts).toHaveLength(1))
      sent.push(puts)
      unmount()
    }
    expect(sent[0]).toEqual(sent[1])
    expect(JSON.stringify(sent[0])).not.toMatch(/motif|plein|#1f6feb/)
  })

  it('composant sans `setRelationStyles` : le modèle s’ouvre quand même (critère 7)', async () => {
    FakeArchimate.withStyles = false
    openEditor()
    await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
    expect(FakeArchimate.last?.setRelationStyles).toBeUndefined()
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeInTheDocument()
  })

  it('lecteur (documentation, thèmes) : la même table est donnée au composant (critère 2)', async () => {
    stubFetch([])
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <DiagramReader type="carto_modele" spaceId="s1" branchId="b1" id="librairie" />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(async () => expect(await lastStyles()).toEqual({ flux: PLEIN, 'acces-maquette': { motif: 'pointilles' } }))
    expect(FakeArchimate.last?.readOnly).toBe(true)
  })
})
