import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoProcessPage } from './CartoProcessPage'
import { CartoSequencePage } from './CartoSequencePage'

// La description d'un processus BPMN et d'une séquence (ticket 000d3a27) : saisie dans la
// fenêtre « Propriétés », envoyée avec « Enregistrer » seulement quand elle a changé, relue
// du serveur, en lecture seule sans le droit d'écrire. Les composants sont remplacés par des
// éléments qui gardent leur dessin.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanBpmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanBpmn')>()),
  loadUrbanBpmn: () => Promise.resolve(),
}))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))
// BlockNote ne tourne pas dans jsdom.
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

class FakeBpmn extends HTMLElement {
  delegates = {}
  readOnly = false
  drawing = ''
  loadXml(xml: string) {
    this.drawing = xml
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return Promise.resolve({ xml: this.drawing })
  }
}

class FakeSequence extends HTMLElement {
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  drawing = ''
  setSource(source: { mermaid: string }) {
    this.drawing = source.mermaid
  }
  /** Ce que rend le composant : l'annexe avec les clés de l'hôte qu'il garde sans les lire. */
  getSource() {
    return { mermaid: this.drawing, extend: { version: 1 as const, nom: 'Paiement', description: 'Lue à l’ouverture' } }
  }
  getModel() {
    return { autonumber: false, participants: [], items: [], extend: {} }
  }
  getSelection() {
    return []
  }
}
beforeAll(() => {
  customElements.define('urban-bpmn', FakeBpmn)
  customElements.define('urban-sequence', FakeSequence)
})
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const XML = '<bpmn:definitions id="PRC-VENTE"/>'
const MERMAID = 'sequenceDiagram\n  participant l as Lecteur\n'
const PROCESS = {
  key: 'PRC-VENTE', name: 'Vente de livres', path: 'p', errors: 0, readable: true,
  detail_of: { key: 'PRC-X', ref: 'processus-metier/PRC-X', name: 'X', exists: true },
  participants: 0, lanes: 0, attached: 0, pools: [], preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}
const SEQUENCE = {
  key: 'SEQ-PAIEMENT', name: 'Paiement', path: 'p.mmd', annex_path: 'p.extend.yaml', errors: 0, readable: true,
  detail_of: { key: 'INT-PAIEMENT', ref: 'interaction/INT-PAIEMENT', name: 'Paiement', exists: true },
  participants_linked: 0, messages_linked: 0, participants_count: 1, messages_count: 0, preview: null, dates: null, state: null,
  problems: [], content: MERMAID, annex: 'version: 1\n',
}

/** Le serveur d'un diagramme : la description qu'il garde, et les corps des `PUT` reçus. */
function serve(kind: 'processus' | 'sequences', key: string, description: string, capabilities: string[]) {
  const server = { description, puts: [] as Record<string, unknown>[] }
  const answer = (body: unknown) => ({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  const summary = kind === 'processus' ? PROCESS : SEQUENCE
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/${kind}/${key}` && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        server.puts.push(sent)
        if (typeof sent.description === 'string') server.description = sent.description
        body = { ...summary, revision: 'draft:2' }
      } else if (p === `${BASE}/${kind}/${key}`) body = { ...summary, description: server.description }
      else if (p === `${BASE}/processus/${key}/contenu`) body = { key, content: XML, references: [] }
      else if (p === `${BASE}/sequences/${key}/contenu`)
        body = { key, mermaid: MERMAID, extend: { version: 1 }, references: [], item_references: [] }
      else if (p === `${BASE}/sequences/${key}/outils`) body = { objets: [], flux: [] }
      return Promise.resolve(answer(body))
    }),
  )
  return server
}

function open(path: string, route: string, element: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const WRITE = ['cartographie:read', 'cartographie:write']
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })
const field = () => within(screen.getByRole('dialog')).getByRole('textbox', { name: 'Description' })

async function properties(): Promise<HTMLElement> {
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Propriétés' }))
  return field()
}

describe('description d’un processus BPMN (ticket 000d3a27)', () => {
  const openProcess = () => open('/cartographie/processus/PRC-VENTE', '/cartographie/processus/:key', <CartoProcessPage />)

  it('écrite par un autre outil : montrée ; changée puis enregistrée avec le dessin, relue ensuite', async () => {
    const server = serve('processus', 'PRC-VENTE', 'Écrite ailleurs', WRITE)
    openProcess()
    await waitFor(() => expect(saveButton()).toBeDisabled())
    const user = userEvent.setup()
    const box = await properties()
    expect(box).toHaveValue('Écrite ailleurs')
    await user.clear(box)
    await user.type(box, 'Vente au comptoir')
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toEqual([{ content: XML, description: 'Vente au comptoir' }]))
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(await properties()).toHaveValue('Vente au comptoir')
  })

  it('vidée : envoyée vide, pour que le serveur retire l’élément', async () => {
    const server = serve('processus', 'PRC-VENTE', 'À retirer', WRITE)
    openProcess()
    await waitFor(() => expect(saveButton()).toBeDisabled())
    const user = userEvent.setup()
    await user.clear(await properties())
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toEqual([{ content: XML, description: '' }]))
  })

  it('sans le droit d’écrire : montrée, sans pouvoir être modifiée', async () => {
    serve('processus', 'PRC-VENTE', 'Vente au comptoir', ['cartographie:read'])
    openProcess()
    const box = await properties()
    expect(box).toHaveValue('Vente au comptoir')
    expect(box).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Appliquer' })).not.toBeInTheDocument()
  })
})

describe('description d’une séquence (ticket 000d3a27)', () => {
  const openSequence = () => open('/cartographie/sequences/SEQ-PAIEMENT', '/cartographie/sequences/:key', <CartoSequencePage />)

  it('envoyée à part de l’annexe rendue, qui ne la porte pas ; relue ensuite', async () => {
    const server = serve('sequences', 'SEQ-PAIEMENT', '', WRITE)
    openSequence()
    await waitFor(() => expect(saveButton()).toBeDisabled())
    const user = userEvent.setup()
    const box = await properties()
    expect(box).toHaveValue('')
    await user.type(box, 'Paiement en caisse')
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    await user.click(saveButton())
    await waitFor(() =>
      expect(server.puts).toEqual([{ mermaid: MERMAID, extend: { version: 1 }, description: 'Paiement en caisse' }]),
    )
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(await properties()).toHaveValue('Paiement en caisse')
  })

  it('sans le droit d’écrire : montrée, sans pouvoir être modifiée', async () => {
    serve('sequences', 'SEQ-PAIEMENT', 'Paiement en caisse', ['cartographie:read'])
    openSequence()
    const box = await properties()
    expect(box).toHaveValue('Paiement en caisse')
    expect(box).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Appliquer' })).not.toBeInTheDocument()
  })
})
