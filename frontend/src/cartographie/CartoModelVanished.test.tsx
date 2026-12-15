import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

class FakeArchimate extends HTMLElement {
  static last: FakeArchimate | null = null
  delegates = {}
  readOnly = false
  loaded: Record<string, unknown> | null = null
  /** Les listes passées à `setObjectsInError` (urban-archimate 0.15.0), dans l'ordre. */
  errorCalls: string[][] = []
  // Comme le composant : la propriété reflète l'attribut `no-untranslated-mark`.
  get noUntranslatedMark() {
    return this.hasAttribute('no-untranslated-mark')
  }
  set noUntranslatedMark(value: boolean) {
    this.toggleAttribute('no-untranslated-mark', value)
  }
  setObjectsInError(cles: string[]) {
    this.errorCalls.push([...cles])
  }
  connectedCallback() {
    FakeArchimate.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: { id: 'MOD-VENTE', elements: ['APP-VENTE'] }, graphique: {}, nouvellesRelations: [] }
  }
}

beforeAll(() => {
  if (!customElements.get('urban-archimate')) customElements.define('urban-archimate', FakeArchimate)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie/modeles/commandes'
const GONE = [
  { cle: 'VNT-0007', type: 'communique', relation: true, cause: 'absent', dessine: true },
  { cle: 'REL-ORPHELINE', type: 'flux', relation: true, cause: 'absent', dessine: false },
]
const HEALTHY_DOCS = [{ chemin: 'a', data: { cle: 'APP-VENTE', type: 'application', nom: 'Registre des ventes' } }]
const SUMMARY = {
  slug: 'commandes', id: 'MOD-VENTE', name: 'commandes', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

// Ticket 976a3dc3 : relation dont un import forcé a changé la cible ; elle existe toujours.
const MOVED = [
  {
    cle: 'FLX-0101',
    type: 'flux',
    relation: true,
    cause: 'bouts',
    source: 'application/APP-VENTE',
    cible: 'application/APP-COMPTA',
    dessine: true,
  },
]
const MOVED_DOC = { chemin: 'f', data: { cle: 'FLX-0101', type: 'flux', nom: 'FLX-0101', source: 'APP-VENTE', cible: 'APP-CAISSE' } }

function setup(options: { vanished?: boolean; refuseFirstSave?: boolean; moved?: boolean } = {}) {
  const puts: Record<string, unknown>[] = []
  // Après un retrait enregistré, le modèle relu n'a plus de disparus.
  let removed = false
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let status = 200
      let body: unknown = {}
      if (init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as Record<string, unknown>
        puts.push(sent)
        if (options.refuseFirstSave && !sent.retirer_disparus) {
          status = 400
          body = {
            error: 'carto_model_invalid',
            error_args: {
              disparus: GONE.slice(0, 1),
              problems: [{ path: 'p', code: 'model_document_missing', detail: 'x.yaml', field: 'documents[2]' }],
            },
          }
        } else {
          if (sent.retirer_disparus) removed = true
          body = { ...SUMMARY, revision: 'draft:2', created_relations: [] }
        }
      } else if (path === '/api/session') {
        body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      } else if (path === BASE) body = SUMMARY
      else if (path === `${BASE}/hydrate` && removed) {
        body = { id: 'MOD-VENTE', regles: { chemin: 'r', data: {} }, graphique: { chemin: 'g', data: {} }, documents: HEALTHY_DOCS }
      } else if (path === `${BASE}/hydrate`) {
        body = {
          id: 'MOD-VENTE',
          regles: { chemin: 'r', data: {} },
          graphique: { chemin: 'g', data: {} },
          documents: options.vanished
            ? [...HEALTHY_DOCS, { chemin: 'm', data: { cle: 'VNT-0007', type: 'communique', nom: 'VNT-0007' } }]
            : options.moved
              ? [...HEALTHY_DOCS, MOVED_DOC]
              : HEALTHY_DOCS,
          ...(options.vanished ? { disparus: GONE } : options.moved ? { disparus: MOVED } : {}),
        }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/modeles/commandes']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
})

async function loaded(): Promise<Record<string, unknown>> {
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last?.loaded as Record<string, unknown>
}

describe('Éléments disparus de la cartographie (ticket c152f66b)', () => {
  it('à l’ouverture : bandeau qui les nomme, remplaçants repérables sur le dessin, contrat du composant respecté', async () => {
    setup({ vanished: true })
    const model = await loaded()
    const banner = await screen.findByRole('alert', { name: 'Éléments disparus de la cartographie' })
    expect(banner).toHaveTextContent('2 éléments de ce modèle n’existent plus dans la cartographie')
    expect(banner).toHaveTextContent('communique/VNT-0007')
    expect(banner).toHaveTextContent('dessinée dans aucune vue')
    expect(model).not.toHaveProperty('disparus')
    const names = (model.documents as { data: { cle: string; nom: string } }[]).map((d) => d.data.nom)
    expect(names).toEqual(['Registre des ventes', '⚠ Disparu : VNT-0007'])
  })

  it('« Retirer les éléments disparus et enregistrer » envoie le modèle avec le retrait demandé', async () => {
    const puts = setup({ vanished: true })
    await loaded()
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer les éléments disparus et enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]?.retirer_disparus).toBe(true)
  })

  it('objet supprimé pendant que le modèle est ouvert : le refus les nomme et propose de les retirer', async () => {
    const puts = setup({ refuseFirstSave: true })
    await loaded()
    expect(screen.queryByRole('alert', { name: 'Éléments disparus de la cartographie' })).not.toBeInTheDocument()
    FakeArchimate.last?.dispatchEvent(new CustomEvent('changed'))
    await userEvent.click(await screen.findByRole('button', { name: 'Enregistrer' }))
    const banner = await screen.findByRole('alert', { name: 'Éléments disparus de la cartographie' })
    expect(banner).toHaveTextContent('1 élément de ce modèle n’existe plus dans la cartographie')
    expect(screen.queryByText(/model_document_missing/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer les éléments disparus et enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(2))
    expect(puts[0]?.retirer_disparus).toBeUndefined()
    expect(puts[1]?.retirer_disparus).toBe(true)
  })
})

describe('Relation aux bouts changés par un import forcé (ticket 976a3dc3)', () => {
  it('le modèle s’ouvre ; le bandeau la nomme avec ses bouts actuels, sans la dire disparue ; le trait est repérable', async () => {
    setup({ moved: true })
    const model = await loaded()
    const banner = await screen.findByRole('alert', { name: 'Relations aux bouts changés' })
    expect(banner).toHaveTextContent('1 relation de ce modèle ne relie plus les éléments de son trait')
    expect(banner).toHaveTextContent('flux/FLX-0101 — relie maintenant application/APP-VENTE → application/APP-COMPTA')
    expect(banner).not.toHaveTextContent('n’existe')
    expect(model).not.toHaveProperty('disparus')
    const names = (model.documents as { data: { cle: string; nom: string } }[]).map((d) => d.data.nom)
    expect(names).toEqual(['Registre des ventes', '⚠ Incohérent : FLX-0101'])
    // Le geste la retire du modèle, pas de la cartographie : le bouton ne parle pas de disparus.
    expect(screen.getByRole('button', { name: 'Retirer du modèle les éléments signalés et enregistrer' })).toBeInTheDocument()
  })
})

describe('Disparus et relations incohérentes en rouge (ticket 838c15e1)', () => {
  it('leurs clés sont désignées au composant à l’ouverture, puis la liste est vidée après le retrait', async () => {
    const puts = setup({ vanished: true })
    await loaded()
    const element = FakeArchimate.last!
    expect(element.errorCalls).toEqual([['VNT-0007', 'REL-ORPHELINE']])
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer les éléments disparus et enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    await waitFor(() => expect(element.errorCalls.at(-1)).toEqual([]))
    expect(element.errorCalls).toHaveLength(2)
  })

  it('une relation aux bouts changés est désignée aussi', async () => {
    setup({ moved: true })
    await loaded()
    expect(FakeArchimate.last!.errorCalls).toEqual([['FLX-0101']])
  })

  it('sans disparu : aucun appel', async () => {
    setup()
    await loaded()
    await screen.findByRole('button', { name: 'Enregistrer' })
    expect(FakeArchimate.last!.errorCalls).toEqual([])
  })
})

describe('Marque « non traduit » (ticket 378c7cfb)', () => {
  it('l’éditeur du modèle garde la marque : l’attribut n’est pas posé', async () => {
    setup()
    await loaded()
    expect(FakeArchimate.last).not.toHaveAttribute('no-untranslated-mark')
  })
})
