import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoDecisionPage } from './CartoDecisionPage'
import { UnsavedProvider } from '../referentiels/unsaved'

// Ticket G8 (epic 0dcc66bc), critère 5 : une seconde page qui a son propre bouton et le
// raccourci Ctrl+S ne lance qu'un enregistrement à la fois. Le composant est remplacé par un
// élément qui garde son modèle (comme dans CartoDecisionUnsaved.test.tsx).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanDmn')>()),
  loadUrbanDmn: () => Promise.resolve(),
}))

const XML = '<definitions id="DMN-REMISE"/>'

class FakeDmn extends HTMLElement {
  static instances: FakeDmn[] = []
  delegates = {}
  readOnly = false
  lastError: string | undefined = undefined
  openedDecisionId: string | undefined = undefined
  selection = []
  loaded: string | null = null
  /** Le modèle que porte l'élément : ce qu'il a ouvert, plus ce qu'on y a modifié. */
  drawing = ''
  connectedCallback() {
    FakeDmn.instances.push(this)
  }
  setXml(xml: string) {
    this.loaded = xml
    this.drawing = xml
  }
  getXml() {
    return this.drawing
  }
  decisions() {
    return [{ elementId: 'Decision_1', nom: 'Décision 1', aTable: true }]
  }
  references() {
    return []
  }
  // De quoi montrer la grille de propriétés de la page.
  getModelProperties() {
    return { nom: 'Remise', description: '', langageExpressionLibelle: 'FEEL', espaceDeNoms: 'urn:remise' }
  }
  getPropertyChoices() {
    return { typesDeDonnee: [], langagesExpression: [] }
  }
  /** Un geste de la personne dans le schéma ou la table. */
  draw(mark: string) {
    this.drawing += `<!-- ${mark} -->`
    this.dispatchEvent(new Event('urban-dmn-change'))
  }
}
beforeAll(() => customElements.define('urban-dmn', FakeDmn))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const summary = {
  key: 'DMN-REMISE', name: 'Remise', path: 'p', errors: 0, readable: true, version: '1.6',
  detail_of: { key: 'DEC-REMISE', ref: 'decision/DEC-REMISE', name: 'Remise accordée', exists: true },
  decisions: 1, inputs: 0, sources: 0, knowledge_models: 0, tables: 0, unattached_inputs: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [], content: XML,
}

function page(client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/decisions/DMN-REMISE']}>
        <UnsavedProvider>
          <Routes>
            <Route path="/cartographie/decisions/:key" element={<CartoDecisionPage />} />
          </Routes>
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function setup() {
  // Le fichier de la décision côté serveur : ce que rend `…/contenu`, ce qu'écrit `PUT`.
  // `hold` retient la réponse du `PUT` jusqu'à `release()` ; `refuse` la rend en erreur.
  const server = {
    stored: XML, reads: 0, received: 0, puts: [] as string[],
    hold: false, refuse: false, release: () => undefined as void,
  }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  FakeDmn.instances = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (p === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/decisions/DMN-REMISE` && method === 'PUT') {
        const sent = (JSON.parse(String(init?.body)) as { content: string }).content
        server.received += 1
        const written = () => {
          if (server.refuse) return answer({ error: 'carto_decision_invalid', error_args: { key: 'DMN-REMISE', problems: [] } }, 400)
          server.stored = sent
          server.puts.push(sent)
          return answer({ ...summary, revision: 'draft:2' })
        }
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (p === `${BASE}/decisions/DMN-REMISE`) body = summary
      else if (p === `${BASE}/decisions/DMN-REMISE/contenu`) {
        server.reads += 1
        body = { key: 'DMN-REMISE', content: server.stored, references: [], styles: {} }
      } else if (p === `${BASE}/decisions/DMN-REMISE/outils`) body = { detail_of: 'DEC-REMISE', groupes: [] }
      return Promise.resolve(answer(body))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(page(client))
  return { server, client, view }
}

const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

async function opened(): Promise<FakeDmn> {
  await waitFor(() => expect(FakeDmn.instances.at(-1)?.loaded ?? null).not.toBeNull())
  await waitFor(() => expect(saveButton()).toBeDisabled())
  return FakeDmn.instances.at(-1)!
}

const ctrlS = () => act(() => {
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }))
})
const pause = () => act(async () => {
  await new Promise((r) => setTimeout(r, 100))
})

describe('décision : un seul enregistrement à la fois (ticket G8)', () => {
  it('clic sur « Enregistrer », puis Ctrl+S pendant l’envoi : un seul PUT ; après le retour, Ctrl+S relance', async () => {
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
    await waitFor(() => expect(server.puts).toHaveLength(1))
    act(() => element.draw('second'))
    await waitFor(() => expect(saveButton()).toBeEnabled())
    await ctrlS()
    await waitFor(() => expect(server.received).toBe(2))
    await act(async () => server.release())
  })
})
