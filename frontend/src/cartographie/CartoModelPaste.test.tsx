import { render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { act } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates } from './urbanArchimate'

// Délégué de collage d'un modèle (ticket 5c7290d2) : un seul appel au serveur par collage,
// les objets acceptés reviennent au composant, les refus avec leur raison traduite.
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

class FakeArchimate extends HTMLElement {
  static last: FakeArchimate | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  loaded: Record<string, unknown> | null = null
  connectedCallback() {
    FakeArchimate.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: {}, graphique: {}, nouvellesRelations: [] }
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeArchimate)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const SUMMARY = {
  id: 'MOD', name: 'Modèle', description: '', path: 'p', graphic: 'g', rules: 'r', rules_name: 'standard', views: [],
  elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0, preview: { boxes: [], links: [] },
  dates: null, state: null, problems: [],
}
// Dans « boutique », DOUBLON est un processus ; dans « autre », une application.
const DOCUMENTS: Record<string, { cle: string; type: string; nom: string }[]> = {
  boutique: [
    { cle: 'PRC-PRISE-COMMANDE', type: 'processus-metier', nom: 'Prise de commande' },
    { cle: 'DOUBLON', type: 'processus-metier', nom: 'Doublon processus' },
  ],
  autre: [{ cle: 'DOUBLON', type: 'application', nom: 'Doublon application' }],
}

interface Pasted {
  path: string
  body: { point_de_vue: string; objets: string[] }
}

function setup(slug = 'boutique', answer?: (objets: string[]) => unknown) {
  const pastes: Pasted[] = []
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(path)
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path.endsWith('/coller')) {
        const sent = JSON.parse(String(init?.body)) as Pasted['body']
        pastes.push({ path, body: sent })
        body = answer
          ? answer(sent.objets)
          : {
              objects: sent.objets.map((ref) => {
                const [type, cle] = ref.includes('/') ? ref.split('/') : ['document', ref]
                return { ref, chemin: `cartographie/objets/${type}/${cle.toLowerCase()}.yaml`, data: { cle, type, nom: cle } }
              }),
              schemas: [],
              rules: { elements: [], relationships: [] },
              refused: [],
            }
      } else if (path === `${BASE}/modeles/${slug}`) body = { ...SUMMARY, slug }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [], viewpoints: [] }
      else if (path === `${BASE}/modeles/${slug}/hydrate`) {
        body = {
          id: 'MOD',
          regles: { chemin: 'r', data: {} },
          graphique: { chemin: 'g', data: {} },
          documents: DOCUMENTS[slug].map((data) => ({ chemin: 'c', data })),
        }
      } else if (path.includes('/relations-permises')) body = { archimate: [], types: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/cartographie/modeles/${slug}`]}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { pastes, calls, unmount: view.unmount }
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
})

async function element(): Promise<FakeArchimate> {
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last as FakeArchimate
}

describe('Modèle ArchiMate — coller une sélection copiée (ticket 5c7290d2)', () => {
  it('50 objets collés : un seul appel au serveur, avec le point de vue de la vue cible (critère 4)', async () => {
    const { pastes, calls } = setup()
    const diagram = await element()
    const keys = Array.from({ length: 50 }, (_, n) => `OBJ-${String(n).padStart(2, '0')}`)
    const result = await diagram.delegates.paste!(keys, { pointDeVue: 'application-cooperation', vueId: 'VUE-2' })
    expect(pastes).toHaveLength(1)
    expect(pastes[0].path).toBe(`${BASE}/modeles/boutique/coller`)
    expect(pastes[0].body.point_de_vue).toBe('application-cooperation')
    expect(pastes[0].body.objets).toEqual(keys)
    expect(result.objects).toHaveLength(50)
    // Les données de la pose, sans l'identifiant demandé (hors contrat du composant).
    expect(result.objects[0]).toEqual({
      chemin: 'cartographie/objets/document/obj-00.yaml',
      data: { cle: 'OBJ-00', type: 'document', nom: 'OBJ-00' },
    })
    expect(calls.filter((c) => c.includes('/pose/'))).toEqual([])
  })

  it('une clé du modèle part en type/CLÉ ; un objet collé est connu ensuite, comme après une pose (critère 3)', async () => {
    const { pastes, calls } = setup()
    const diagram = await element()
    await diagram.delegates.paste!(['PRC-PRISE-COMMANDE', 'OBJ-FACTURE'], {})
    expect(pastes[0].body.objets).toEqual(['processus-metier/PRC-PRISE-COMMANDE', 'OBJ-FACTURE'])
    await diagram.delegates.allowedRelations!('PRC-PRISE-COMMANDE', 'OBJ-FACTURE')
    expect(calls.some((c) => c.includes('/processus-metier/PRC-PRISE-COMMANDE/relations-permises') && c.includes('document%2FOBJ-FACTURE'))).toBe(true)
  })

  it('les refus reviennent au composant avec sa clé et la raison traduite (critères 2, 3 et 6)', async () => {
    setup('boutique', () => ({
      objects: [{ ref: 'processus-metier/PRC-PRISE-COMMANDE', chemin: 'c', data: { cle: 'PRC-PRISE-COMMANDE', type: 'processus-metier' } }],
      schemas: [{ chemin: 't', data: { title: 'Processus' } }],
      rules: { elements: [{ type: 'processus-metier' }], relationships: [] },
      refused: [
        { ref: 'OBJ-B', code: 'viewpoint_forbidden', point_de_vue: 'application-cooperation' },
        { ref: 'OBJ-SUPPRIME', code: 'object_not_found' },
      ],
    }))
    const diagram = await element()
    const result = await diagram.delegates.paste!(['PRC-PRISE-COMMANDE', 'OBJ-B', 'OBJ-SUPPRIME'], {})
    expect(result.schemas).toEqual([{ chemin: 't', data: { title: 'Processus' } }])
    expect(result.rules).toEqual({ elements: [{ type: 'processus-metier' }], relationships: [] })
    expect(result.refused).toEqual([
      { key: 'OBJ-B', reason: 'type interdit par le point de vue de la vue' },
      { key: 'OBJ-SUPPRIME', reason: 'n’existe plus dans la cartographie' },
    ])
  })

  it('copier dans un modèle, coller dans un autre : les objets copiés, avec leur type (critère 5)', async () => {
    const first = setup('boutique')
    const source = await element()
    act(() => {
      source.dispatchEvent(new CustomEvent('copy', { detail: { count: 2 } }))
    })
    first.unmount()
    FakeArchimate.last = null
    const { pastes } = setup('autre')
    const target = await element()
    await target.delegates.paste!(['DOUBLON', 'PRC-PRISE-COMMANDE'], {})
    expect(pastes[0].path).toBe(`${BASE}/modeles/autre/coller`)
    // DOUBLON est le processus copié, pas l'application de même clé du modèle cible.
    expect(pastes[0].body.objets).toEqual(['processus-metier/DOUBLON', 'processus-metier/PRC-PRISE-COMMANDE'])
  })
})
