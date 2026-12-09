import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoSequencePage } from './CartoSequencePage'

// Le diagramme non enregistré d'une séquence. Face aux relectures de l'écran (ticket
// 8e1b1bc0) : invalidation générale (compagnon, changement de vue, fusion). Et pendant
// l'aller-retour d'un enregistrement (ticket 8ec42b4f). Le composant est remplacé par un
// élément qui garde son diagramme : le recréer, c'est le perdre.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))
// BlockNote ne tourne pas dans jsdom.
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

const MERMAID = 'sequenceDiagram\n  participant a as A\n'

class FakeSequence extends HTMLElement {
  static instances: FakeSequence[] = []
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  loaded: string | null = null
  /** Le diagramme que porte l'élément : ce qu'il a ouvert, plus ce qu'on y a modifié. */
  drawing = ''
  connectedCallback() {
    FakeSequence.instances.push(this)
  }
  setSource(source: { mermaid: string }) {
    this.loaded = source.mermaid
    this.drawing = source.mermaid
  }
  getSource() {
    return { mermaid: this.drawing, extend: { version: 1 as const } }
  }
  getModel() {
    return { autonumber: false, participants: [], items: [], extend: {} }
  }
  getSelection() {
    return []
  }
  /** Un geste de la personne dans le diagramme. */
  draw(line: string) {
    this.drawing += `  ${line}\n`
    this.dispatchEvent(new CustomEvent('urban-sequence-change'))
  }
}
beforeAll(() => customElements.define('urban-sequence', FakeSequence))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const CONTENT_KEY = ['carto-sequence-contenu', 's1', 'b1', 'SEQ-COMMANDE']
const summary = {
  key: 'SEQ-COMMANDE', name: 'Commande', path: 'p.mmd', annex_path: 'p.extend.yaml', errors: 0, readable: true,
  detail_of: { key: 'INT-COMMANDE', ref: 'interaction/INT-COMMANDE', name: 'Commande en ligne', exists: true },
  participants_linked: 0, messages_linked: 0, participants_count: 1, messages_count: 0, preview: null, dates: null, state: null,
  problems: [], content: MERMAID, annex: 'version: 1\n',
}

function page(client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/sequences/SEQ-COMMANDE']}>
        <Routes>
          <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function setup() {
  // Le Mermaid de la séquence côté serveur : ce que rend `…/contenu`, ce qu'écrit `PUT`.
  // `hold` retient la réponse du `PUT` jusqu'à `release()` ; `refuse` la rend en erreur.
  const server = {
    stored: MERMAID, reads: 0, received: 0, puts: [] as string[],
    hold: false, refuse: false, release: () => undefined as void,
  }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  FakeSequence.instances = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/sequences/SEQ-COMMANDE` && method === 'PUT') {
        const sent = (JSON.parse(String(init?.body)) as { mermaid: string }).mermaid
        server.received += 1
        const written = () => {
          if (server.refuse) return answer({ error: 'carto_sequence_invalid', error_args: { key: 'SEQ-COMMANDE', problems: [] } }, 400)
          server.stored = sent
          server.puts.push(sent)
          return answer({ ...summary, revision: 'draft:2' })
        }
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE`) body = summary
      else if (p === `${BASE}/sequences/SEQ-COMMANDE/contenu`) {
        server.reads += 1
        body = { key: 'SEQ-COMMANDE', mermaid: server.stored, extend: { version: 1 }, references: [], item_references: [] }
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE/outils`) body = { objets: [], flux: [] }
      return Promise.resolve(answer(body))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(page(client))
  return { server, client, view }
}

const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

async function opened(): Promise<FakeSequence> {
  await waitFor(() => expect(FakeSequence.instances.at(-1)?.loaded ?? null).not.toBeNull())
  await waitFor(() => expect(saveButton()).toBeDisabled())
  return FakeSequence.instances.at(-1)!
}

/** Laisse le temps aux relectures d'arriver à l'écran et à l'éditeur d'être recréé s'il
 *  devait l'être (l'élément est créé après une promesse). */
async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 60))
  })
}

/** Modifier, enregistrer, puis modifier encore sans enregistrer : l'état où le défaut
 *  apparaissait (le cache gardait le contenu d'avant l'enregistrement). */
async function savedThenEdited() {
  const context = setup()
  const element = await opened()
  act(() => element.draw('a->>a: premier'))
  await userEvent.setup().click(saveButton())
  await waitFor(() => expect(saveButton()).toBeDisabled())
  expect(context.server.puts).toEqual([`${MERMAID}  a->>a: premier\n`])
  act(() => element.draw('a->>a: second'))
  expect(saveButton()).toBeEnabled()
  return { ...context, element }
}

describe('séquence : le diagramme en cours face aux relectures de l’écran (ticket 8e1b1bc0)', () => {
  it('invalidation générale (compagnon, changement de vue, fusion) après un enregistrement : l’éditeur n’est pas recréé (critère 3)', async () => {
    const { server, client, element } = await savedThenEdited()
    const before = server.reads
    await act(async () => {
      await client.invalidateQueries()
    })
    expect(server.reads).toBeGreaterThan(before)
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    expect(saveButton()).toBeEnabled()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    // Le diagramme entier part au prochain enregistrement.
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${MERMAID}  a->>a: premier\n  a->>a: second\n`)
  })

  it('le contenu a vraiment changé ailleurs pendant une modification en cours : le diagramme est gardé, jamais rechargé en silence', async () => {
    const { server, client, element } = await savedThenEdited()
    server.stored = `${MERMAID}  a->>a: écrit par le compagnon\n`
    await act(async () => {
      await client.invalidateQueries()
    })
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    expect(element.drawing).toBe(`${MERMAID}  a->>a: premier\n  a->>a: second\n`)
    expect(saveButton()).toBeEnabled()
  })

  it('sans modification en cours, l’éditeur suit le serveur : un contenu changé ailleurs est rechargé', async () => {
    const { server, client } = setup()
    const element = await opened()
    // Enregistré une première fois : le contenu relu ensuite n'est pas celui de l'ouverture.
    act(() => element.draw('a->>a: premier'))
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(saveButton()).toBeDisabled())
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    const elsewhere = `${server.stored}  a->>a: écrit ailleurs\n`
    server.stored = elsewhere
    await act(async () => {
      await client.invalidateQueries()
    })
    await waitFor(() => expect(FakeSequence.instances.at(-1)?.loaded).toBe(elsewhere))
    expect(FakeSequence.instances).toHaveLength(2)
    expect(saveButton()).toBeDisabled()
  })

  it('après un enregistrement, le cache porte la version enregistrée : rouvrir la page la charge une seule fois (critères 4 et 5)', async () => {
    const { client, view, element } = await savedThenEdited()
    const saved = `${MERMAID}  a->>a: premier\n`
    // Ce que lit aussi le volet de la Documentation (même entrée du cache).
    expect((client.getQueryData(CONTENT_KEY) as { mermaid: string }).mermaid).toBe(saved)
    view.unmount()
    render(page(client))
    const reopened = await opened()
    await settle()
    expect(reopened).not.toBe(element)
    expect(reopened.loaded).toBe(saved)
    expect(FakeSequence.instances).toEqual([element, reopened])
  })
})

describe('séquence : une modification faite pendant l’enregistrement (ticket 8ec42b4f)', () => {
  it('elle reste « modifiée » au retour, et part au second enregistrement (critère 1)', async () => {
    const { server } = setup()
    const element = await opened()
    const user = userEvent.setup()
    act(() => element.draw('a->>a: premier'))
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    // L'envoi est parti ; la personne continue dans le diagramme avant la réponse du serveur.
    act(() => element.draw('a->>a: pendant'))
    await act(async () => server.release())
    await screen.findByRole('button', { name: 'Enregistrer' })
    await settle()
    expect(server.puts).toEqual([`${MERMAID}  a->>a: premier\n`])
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
    server.hold = false
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${MERMAID}  a->>a: premier\n  a->>a: pendant\n`)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(FakeSequence.instances).toEqual([element])
  })

  it('sans modification pendant l’attente : l’indicateur est effacé, « Enregistrer » grisé (critère 4)', async () => {
    const { server } = setup()
    const element = await opened()
    act(() => element.draw('a->>a: premier'))
    server.hold = true
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await act(async () => server.release())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(FakeSequence.instances).toEqual([element])
  })

  it('enregistrement refusé par le serveur : l’écran reste « modifié » (critère 5)', async () => {
    const { server } = setup()
    const element = await opened()
    act(() => element.draw('a->>a: premier'))
    server.refuse = true
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await settle()
    expect(server.puts).toEqual([])
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
  })
})

describe('séquence : replier la boîte à outils avec des modifications non enregistrées (ticket 38acf87b)', () => {
  it('replier puis rouvrir garde le même éditeur, le dessin en cours et l’indicateur « modifié » (critère 1)', async () => {
    const { server } = setup()
    const element = await opened()
    act(() => element.draw('a->>a: nouveau message'))
    expect(saveButton()).toBeEnabled()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Replier : Boîte à outils' }))
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    expect(saveButton()).toBeEnabled()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rouvrir : Boîte à outils' }))
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toEqual([`${MERMAID}  a->>a: nouveau message\n`]))
  })
})

// Décision de Gael (9 décembre 2026, ticket 8e1b1bc0) : le diagramme en cours est gardé ET
// le changement venu d'ailleurs est signalé, avec de quoi recharger la version du serveur
// (modifications locales abandonnées après confirmation).
const ELSEWHERE = `${MERMAID}  a->>a: écrit par le compagnon\n`
const notice = () => screen.queryByText('Ce diagramme a changé ailleurs.')
const reloadButton = () => screen.getByRole('button', { name: 'Recharger la version du serveur' })

/** Enregistré, modifié encore, puis le compagnon écrit cette même séquence. */
async function changedElsewhere() {
  const context = await savedThenEdited()
  context.server.stored = ELSEWHERE
  await act(async () => {
    await context.client.invalidateQueries()
  })
  await settle()
  return context
}

describe('séquence : contenu changé ailleurs pendant des modifications en cours (décision de Gael, ticket 8e1b1bc0)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('l’écran le signale et garde le diagramme ; « Enregistrer » y met le diagramme de la personne', async () => {
    const { server, element } = await changedElsewhere()
    expect(notice()).toBeInTheDocument()
    expect(FakeSequence.instances).toEqual([element])
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${MERMAID}  a->>a: premier\n  a->>a: second\n`)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(notice()).toBeNull()
    expect(FakeSequence.instances).toEqual([element])
  })

  it('« Recharger la version du serveur », confirmé : l’éditeur charge cette version, plus rien à enregistrer', async () => {
    await changedElsewhere()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    await userEvent.setup().click(reloadButton())
    await waitFor(() => expect(FakeSequence.instances.at(-1)?.loaded).toBe(ELSEWHERE))
    expect(FakeSequence.instances).toHaveLength(2)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(notice()).toBeNull()
  })

  it('confirmation refusée : rien ne change, l’avis reste', async () => {
    const { element } = await changedElsewhere()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    await userEvent.setup().click(reloadButton())
    await settle()
    expect(FakeSequence.instances).toEqual([element])
    expect(element.drawing).toBe(`${MERMAID}  a->>a: premier\n  a->>a: second\n`)
    expect(saveButton()).toBeEnabled()
    expect(notice()).toBeInTheDocument()
  })
})
