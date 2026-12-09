import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, onlineManager } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoProcessPage } from './CartoProcessPage'

// Le dessin non enregistré d'un processus. Face aux relectures de l'écran (ticket 8e1b1bc0) :
// retour du réseau, invalidation générale (compagnon, changement de vue, fusion). Et pendant
// l'aller-retour d'un enregistrement (ticket 8ec42b4f). Le composant est remplacé par un
// élément qui garde son dessin : le recréer, c'est le perdre.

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
const CONTENT_KEY = ['carto-process', 's1', 'b1', 'PRC-VENTE', 'contenu']
const summary = {
  key: 'PRC-VENTE', name: 'Vente', path: 'p', errors: 0, readable: true,
  detail_of: { key: 'PRC-X', ref: 'processus-metier/PRC-X', name: 'X', exists: true },
  participants: 0, lanes: 0, attached: 0, pools: [], preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

function page(client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/cartographie/processus/PRC-VENTE']}>
        <Routes>
          <Route path="/cartographie/processus/:key" element={<CartoProcessPage />} />
        </Routes>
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
  act(() => element.draw('premier'))
  await userEvent.setup().click(saveButton())
  await waitFor(() => expect(saveButton()).toBeDisabled())
  expect(context.server.puts).toEqual([`${XML}<!-- premier -->`])
  act(() => element.draw('second'))
  expect(saveButton()).toBeEnabled()
  return { ...context, element }
}

describe('processus : le dessin en cours face aux relectures de l’écran (ticket 8e1b1bc0)', () => {
  it('retour du réseau après un enregistrement : le même élément reste, le dessin et « Enregistrer » aussi (critère 1)', async () => {
    const { server, element } = await savedThenEdited()
    const before = server.reads
    act(() => {
      onlineManager.setOnline(false)
      onlineManager.setOnline(true)
    })
    await waitFor(() => expect(server.reads).toBeGreaterThan(before))
    await settle()
    expect(FakeBpmn.instances).toEqual([element])
    expect(element.drawing).toBe(`${XML}<!-- premier --><!-- second -->`)
    expect(saveButton()).toBeEnabled()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })

  it('invalidation générale (compagnon, changement de vue, fusion) après un enregistrement : l’éditeur n’est pas recréé (critère 3)', async () => {
    const { server, client, element } = await savedThenEdited()
    const before = server.reads
    await act(async () => {
      await client.invalidateQueries()
    })
    expect(server.reads).toBeGreaterThan(before)
    await settle()
    expect(FakeBpmn.instances).toEqual([element])
    expect(saveButton()).toBeEnabled()
    // Le dessin entier part au prochain enregistrement.
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${XML}<!-- premier --><!-- second -->`)
  })

  it('le contenu a vraiment changé ailleurs pendant une modification en cours : le dessin est gardé, jamais rechargé en silence', async () => {
    const { server, client, element } = await savedThenEdited()
    server.stored = '<bpmn:definitions id="PRC-VENTE"><!-- écrit par le compagnon --></bpmn:definitions>'
    await act(async () => {
      await client.invalidateQueries()
    })
    await settle()
    expect(FakeBpmn.instances).toEqual([element])
    expect(element.drawing).toBe(`${XML}<!-- premier --><!-- second -->`)
    expect(saveButton()).toBeEnabled()
  })

  it('sans modification en cours, l’éditeur suit le serveur : un contenu changé ailleurs (rattachement) est rechargé (critère 6)', async () => {
    const { server, client } = setup()
    const element = await opened()
    // Enregistré une première fois : le contenu relu ensuite n'est pas celui de l'ouverture.
    act(() => element.draw('premier'))
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(saveButton()).toBeDisabled())
    await settle()
    expect(FakeBpmn.instances).toEqual([element])
    const attached = `${server.stored}<!-- rattaché -->`
    server.stored = attached
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['carto-process'] })
    })
    await waitFor(() => expect(FakeBpmn.instances.at(-1)?.loaded).toBe(attached))
    expect(FakeBpmn.instances).toHaveLength(2)
    expect(saveButton()).toBeDisabled()
  })

  it('après un enregistrement, le cache porte la version enregistrée : rouvrir la page la charge une seule fois (critères 4 et 5)', async () => {
    const { client, view, element } = await savedThenEdited()
    const saved = `${XML}<!-- premier -->`
    // Ce que lit aussi le volet de la Documentation (même entrée du cache).
    expect((client.getQueryData(CONTENT_KEY) as { content: string }).content).toBe(saved)
    view.unmount()
    render(page(client))
    const reopened = await opened()
    await settle()
    expect(reopened).not.toBe(element)
    expect(reopened.loaded).toBe(saved)
    expect(FakeBpmn.instances).toEqual([element, reopened])
  })
})

describe('processus : une modification faite pendant l’enregistrement (ticket 8ec42b4f)', () => {
  it('elle reste « modifiée » au retour, et part au second enregistrement (critère 1)', async () => {
    const { server } = setup()
    const element = await opened()
    const user = userEvent.setup()
    act(() => element.draw('premier'))
    server.hold = true
    await user.click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    // L'envoi est parti ; la personne continue dans le dessin avant la réponse du serveur.
    act(() => element.draw('pendant'))
    await act(async () => server.release())
    await screen.findByRole('button', { name: 'Enregistrer' })
    await settle()
    expect(server.puts).toEqual([`${XML}<!-- premier -->`])
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
    server.hold = false
    await user.click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${XML}<!-- premier --><!-- pendant -->`)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(FakeBpmn.instances).toEqual([element])
  })

  it('sans modification pendant l’attente : l’indicateur est effacé, « Enregistrer » grisé (critère 4)', async () => {
    const { server } = setup()
    const element = await opened()
    act(() => element.draw('premier'))
    server.hold = true
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await act(async () => server.release())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled())
    expect(screen.queryByText('modifié, non enregistré')).not.toBeInTheDocument()
    expect(FakeBpmn.instances).toEqual([element])
  })

  it('enregistrement refusé par le serveur : l’écran reste « modifié » (critère 5)', async () => {
    const { server } = setup()
    const element = await opened()
    act(() => element.draw('premier'))
    server.refuse = true
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.received).toBe(1))
    await settle()
    expect(server.puts).toEqual([])
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
    expect(saveButton()).toBeEnabled()
  })
})

// Décision de Gael (9 décembre 2026, ticket 8e1b1bc0) : le dessin en cours est gardé ET le
// changement venu d'ailleurs est signalé, avec de quoi recharger la version du serveur
// (modifications locales abandonnées après confirmation).
const ELSEWHERE = '<bpmn:definitions id="PRC-VENTE"><!-- écrit par le compagnon --></bpmn:definitions>'
const notice = () => screen.queryByText('Ce diagramme a changé ailleurs.')
const reloadButton = () => screen.getByRole('button', { name: 'Recharger la version du serveur' })

/** Enregistré, modifié encore, puis le compagnon écrit ce même processus. */
async function changedElsewhere() {
  const context = await savedThenEdited()
  context.server.stored = ELSEWHERE
  await act(async () => {
    await context.client.invalidateQueries()
  })
  await settle()
  return context
}

describe('processus : contenu changé ailleurs pendant des modifications en cours (décision de Gael, ticket 8e1b1bc0)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('l’écran le signale et garde le dessin ; « Enregistrer » y met le dessin de la personne', async () => {
    const { server, element } = await changedElsewhere()
    expect(notice()).toBeInTheDocument()
    expect(FakeBpmn.instances).toEqual([element])
    expect(element.drawing).toBe(`${XML}<!-- premier --><!-- second -->`)
    await userEvent.setup().click(saveButton())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toBe(`${XML}<!-- premier --><!-- second -->`)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(notice()).toBeNull()
    expect(FakeBpmn.instances).toEqual([element])
  })

  it('« Recharger la version du serveur », confirmé : l’éditeur charge cette version, plus rien à enregistrer', async () => {
    const { element } = await changedElsewhere()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    await userEvent.setup().click(reloadButton())
    expect(confirm).toHaveBeenCalledWith(
      'Recharger la version du serveur ? Vos modifications non enregistrées de ce diagramme seront abandonnées.',
    )
    await waitFor(() => expect(FakeBpmn.instances.at(-1)?.loaded).toBe(ELSEWHERE))
    expect(FakeBpmn.instances).toHaveLength(2)
    expect(FakeBpmn.instances[0]).toBe(element)
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(notice()).toBeNull()
    expect(screen.queryByText('modifié, non enregistré')).toBeNull()
  })

  it('confirmation refusée : rien ne change, l’avis reste', async () => {
    const { element } = await changedElsewhere()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    await userEvent.setup().click(reloadButton())
    await settle()
    expect(FakeBpmn.instances).toEqual([element])
    expect(element.drawing).toBe(`${XML}<!-- premier --><!-- second -->`)
    expect(saveButton()).toBeEnabled()
    expect(notice()).toBeInTheDocument()
  })

  it('pas d’avis quand la relecture rend ce que la personne a enregistré', async () => {
    const { client } = await savedThenEdited()
    await act(async () => {
      await client.invalidateQueries()
    })
    await settle()
    expect(notice()).toBeNull()
  })

  it('pas d’avis sans modification en cours : l’éditeur suit le serveur', async () => {
    const { server, client } = setup()
    await opened()
    server.stored = ELSEWHERE
    await act(async () => {
      await client.invalidateQueries()
    })
    await waitFor(() => expect(FakeBpmn.instances.at(-1)?.loaded).toBe(ELSEWHERE))
    expect(notice()).toBeNull()
  })
})
