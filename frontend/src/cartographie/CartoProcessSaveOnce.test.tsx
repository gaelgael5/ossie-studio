import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoProcessPage } from './CartoProcessPage'
import { UnsavedProvider } from '../referentiels/unsaved'

// Ticket G8 (epic 0dcc66bc) : « Enregistrer » puis Ctrl+S pendant l'envoi (ou l'inverse)
// lançait deux enregistrements du même processus en parallèle. Le composant de dessin est
// remplacé par un élément qui garde son dessin (comme dans CartoProcessUnsaved.test.tsx).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanBpmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanBpmn')>()),
  loadUrbanBpmn: () => Promise.resolve(),
}))

const XML = '<bpmn:definitions id="PRC-VENTE"/>'

class FakeBpmn extends HTMLElement {
  static instances: FakeBpmn[] = []
  delegates = {}
  readOnly = false
  loaded: string | null = null
  /** Le dessin que porte l'élément : ce qu'il a chargé, plus ce qu'on y a dessiné. */
  drawing = ''
  connectedCallback() {
    FakeBpmn.instances.push(this)
  }
  loadXml(xml: string) {
    this.loaded = xml
    this.drawing = xml
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return Promise.resolve({ xml: this.drawing })
  }
  /** Un geste de la personne dans le dessin. */
  draw(mark: string) {
    this.drawing += `<!-- ${mark} -->`
    this.dispatchEvent(new CustomEvent('changed'))
  }
}
beforeAll(() => customElements.define('urban-bpmn', FakeBpmn))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const summary = {
  key: 'PRC-VENTE', name: 'Vente', path: 'p', errors: 0, readable: true,
  detail_of: { key: 'PRC-X', ref: 'processus-metier/PRC-X', name: 'X', exists: true },
  participants: 0, lanes: 0, attached: 0, pools: [], preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

function page(client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/processus/PRC-VENTE']}>
        <UnsavedProvider>
          <Routes>
            <Route path="/cartographie/processus/:key" element={<CartoProcessPage />} />
          </Routes>
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function setup() {
  // Le fichier du processus côté serveur : ce que rend `…/contenu`, ce qu'écrit `PUT`.
  // `hold` retient la réponse du `PUT` jusqu'à `release()` ; `refuse` la rend en erreur.
  const server = {
    stored: XML, reads: 0, received: 0, puts: [] as string[],
    hold: false, refuse: false, release: () => undefined as void,
  }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  FakeBpmn.instances = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (p === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/processus/PRC-VENTE` && method === 'PUT') {
        const sent = (JSON.parse(String(init?.body)) as { content: string }).content
        server.received += 1
        const written = () => {
          if (server.refuse) return answer({ error: 'carto_process_invalid', error_args: { key: 'PRC-VENTE', problems: [] } }, 400)
          server.stored = sent
          server.puts.push(sent)
          return answer({ ...summary, revision: 'draft:2' })
        }
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (p === `${BASE}/processus/PRC-VENTE`) body = summary
      else if (p === `${BASE}/processus/PRC-VENTE/contenu`) {
        server.reads += 1
        body = { key: 'PRC-VENTE', content: server.stored, references: [] }
      }
      return Promise.resolve(answer(body))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(page(client))
  return { server, client, view }
}

const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

async function opened(): Promise<FakeBpmn> {
  await waitFor(() => expect(FakeBpmn.instances.at(-1)?.loaded ?? null).not.toBeNull())
  await waitFor(() => expect(saveButton()).toBeDisabled())
  return FakeBpmn.instances.at(-1)!
}

const ctrlS = () => act(() => {
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }))
})
const pause = () => act(async () => {
  await new Promise((r) => setTimeout(r, 100))
})

describe('processus : un seul enregistrement à la fois (ticket G8)', () => {
  it('clic sur « Enregistrer », puis Ctrl+S pendant l’envoi : un seul PUT', async () => {
    const { server } = setup()
    const element = await opened()
    server.hold = true
    act(() => element.draw('premier'))
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await ctrlS()
    await pause()
    expect(server.received).toBe(1)
    await act(async () => server.release())
  })

  it('Ctrl+S, puis clic sur « Enregistrer » pendant l’envoi : un seul PUT', async () => {
    const { server } = setup()
    const element = await opened()
    server.hold = true
    act(() => element.draw('premier'))
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await ctrlS()
    await waitFor(() => expect(server.received).toBe(1))
    await userEvent.setup().click(saveButton())
    await pause()
    expect(server.received).toBe(1)
    await act(async () => server.release())
  })

  it('après le retour du premier, en succès comme en échec, Ctrl+S relance un enregistrement', async () => {
    const { server } = setup()
    const element = await opened()
    server.hold = true
    server.refuse = true
    act(() => element.draw('premier'))
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await act(async () => server.release())
    await pause()
    server.refuse = false
    await ctrlS()
    await waitFor(() => expect(server.received).toBe(2))
    await act(async () => server.release())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    act(() => element.draw('second'))
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await ctrlS()
    await waitFor(() => expect(server.received).toBe(3))
    await act(async () => server.release())
  })
})
