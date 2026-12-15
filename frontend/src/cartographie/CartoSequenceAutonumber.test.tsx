import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoSequencePage } from './CartoSequencePage'
import type { SequenceAutonumber } from './urbanSequence'

// Numérotation automatique dans les propriétés du document (ticket 2c61af70). Le composant
// est remplacé par un élément qui imite `setAutonumber` d'urban-sequence 2.0.0 : la ligne
// écrite juste après `sequenceDiagram`, `autonumber N` quand le pas vaut 1, l'émission de
// `urban-sequence-change`, et `getModel()` qui relit la ligne du Mermaid chargé.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))
// BlockNote ne tourne pas dans jsdom.
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

const BODY = '  participant a as A\n  a->>a: Vérifier\n'
const PLAIN = `sequenceDiagram\n${BODY}`
const AUTONUMBER = /^\s*autonumber(?:\s+(\d+)(?:\s+(\d+))?)?\s*$/

class FakeSequence extends HTMLElement {
  static instances: FakeSequence[] = []
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  loaded: string | null = null
  drawing = ''
  calls: SequenceAutonumber[] = []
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
    let autonumber: SequenceAutonumber = false
    for (const line of this.drawing.split('\n')) {
      const m = AUTONUMBER.exec(line)
      if (m) autonumber = m[1] === undefined || { start: Number(m[1]), step: m[2] === undefined ? 1 : Number(m[2]) }
    }
    return { autonumber, participants: [], items: [], extend: {} }
  }
  getSelection() {
    return []
  }
  setAutonumber(value: SequenceAutonumber) {
    this.calls.push(value)
    if (typeof value === 'object' && (!Number.isInteger(value.start) || !Number.isInteger(value.step) || value.step < 1)) {
      throw new TypeError('setAutonumber : start entier et step entier ≥ 1 attendus')
    }
    const lines = this.drawing.split('\n').filter((l) => !AUTONUMBER.test(l))
    if (value !== false) {
      const line =
        value === true ? '  autonumber' : value.step === 1 ? `  autonumber ${value.start}` : `  autonumber ${value.start} ${value.step}`
      lines.splice(lines.indexOf('sequenceDiagram') + 1, 0, line)
    }
    this.drawing = lines.join('\n')
    this.dispatchEvent(new CustomEvent('urban-sequence-change'))
  }
}
beforeAll(() => customElements.define('urban-sequence', FakeSequence))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const WRITER = ['cartographie:read', 'cartographie:write']
const summary = {
  key: 'SEQ-COMMANDE', name: 'Commande', path: 'p.mmd', annex_path: 'p.extend.yaml', errors: 0, readable: true,
  detail_of: null, participants_linked: 0, messages_linked: 0, participants_count: 1, messages_count: 1,
  preview: null, dates: null, state: null, problems: [], content: PLAIN, annex: 'version: 1\n',
}

function setup(stored = PLAIN, capabilities = WRITER) {
  const server = { stored, puts: [] as string[] }
  const answer = (body: unknown) => ({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  FakeSequence.instances = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/sequences/SEQ-COMMANDE` && method === 'PUT') {
        const sent = (JSON.parse(String(init?.body)) as { mermaid: string }).mermaid
        server.stored = sent
        server.puts.push(sent)
        body = { ...summary, revision: 'draft:2' }
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE`) body = summary
      else if (p === `${BASE}/sequences/SEQ-COMMANDE/contenu`) {
        body = { key: 'SEQ-COMMANDE', mermaid: server.stored, extend: { version: 1 }, references: [], item_references: [] }
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE/outils`) body = { objets: [], flux: [] }
      return Promise.resolve(answer(body))
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = () =>
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/cartographie/sequences/SEQ-COMMANDE']}>
          <Routes>
            <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  return { server, view: view(), reopen: view }
}

const box = () => screen.getByRole('checkbox', { name: 'Numérotation automatique' })
const startField = () => screen.getByRole('textbox', { name: 'Commencer à' })
const stepField = () => screen.getByRole('textbox', { name: 'Pas' })
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

async function opened(): Promise<FakeSequence> {
  await waitFor(() => expect(FakeSequence.instances.at(-1)?.loaded ?? null).not.toBeNull())
  // Le résumé s'affiche quand l'éditeur est prêt (case activée pour qui peut écrire).
  await screen.findByRole('checkbox', { name: 'Numérotation automatique' })
  return FakeSequence.instances.at(-1)!
}

async function saved(server: { puts: string[] }, count: number) {
  await userEvent.setup().click(saveButton())
  await waitFor(() => expect(server.puts).toHaveLength(count))
  await waitFor(() => expect(saveButton()).toBeDisabled())
}

describe('séquence : numérotation automatique dans les propriétés du document (ticket 2c61af70)', () => {
  it('cocher puis enregistrer : la ligne `autonumber` part seule, et la case est cochée à la réouverture', async () => {
    const { server, view, reopen } = setup()
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    expect(box()).not.toBeChecked()
    expect(screen.queryByRole('textbox', { name: 'Commencer à' })).toBeNull()
    await userEvent.setup().click(box())
    expect(element.calls).toEqual([true])
    expect(box()).toBeChecked()
    expect(saveButton()).toBeEnabled()
    await saved(server, 1)
    expect(server.puts[0]).toBe(`sequenceDiagram\n  autonumber\n${BODY}`)
    view.unmount()
    reopen()
    const again = await opened()
    expect(again).not.toBe(element)
    expect(box()).toBeChecked()
  })

  it('« Commencer à » 10 et « Pas » 5 : `autonumber 10 5`', async () => {
    const { server } = setup()
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    const user = userEvent.setup()
    await user.click(box())
    await user.type(startField(), '10')
    await user.type(stepField(), '5{Enter}')
    expect(element.calls).toEqual([true, { start: 10, step: 1 }, { start: 10, step: 5 }])
    expect(startField()).toHaveValue('10')
    expect(stepField()).toHaveValue('5')
    await saved(server, 1)
    expect(server.puts[0]).toBe(`sequenceDiagram\n  autonumber 10 5\n${BODY}`)
  })

  it('décocher puis enregistrer : plus de ligne `autonumber`', async () => {
    const { server } = setup(`sequenceDiagram\n  autonumber\n${BODY}`)
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    expect(box()).toBeChecked()
    await userEvent.setup().click(box())
    expect(element.calls).toEqual([false])
    expect(box()).not.toBeChecked()
    await saved(server, 1)
    expect(server.puts[0]).toBe(PLAIN)
  })

  it('un Mermaid importé avec `autonumber 10 5` : case cochée et champs remplis à l’ouverture', async () => {
    setup(`sequenceDiagram\n  autonumber 10 5\n${BODY}`)
    await opened()
    await waitFor(() => expect(box()).toBeChecked())
    expect(startField()).toHaveValue('10')
    expect(stepField()).toHaveValue('5')
  })

  it.each(['0', '-1', '1.5', 'abc'])('« %s » est refusé avec un message, rien n’est envoyé au composant', async (typed) => {
    setup(`sequenceDiagram\n  autonumber\n${BODY}`)
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    const user = userEvent.setup()
    await user.type(startField(), `${typed}{Enter}`)
    expect(screen.getByRole('alert')).toHaveTextContent('Un entier supérieur ou égal à 1 est attendu.')
    await user.type(stepField(), `${typed}`)
    await user.tab()
    expect(element.calls).toEqual([])
    expect(saveButton()).toBeDisabled()
  })

  it('les deux champs vidés : `autonumber` seul, pas `autonumber 1`', async () => {
    const { server } = setup(`sequenceDiagram\n  autonumber 10 5\n${BODY}`)
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    const user = userEvent.setup()
    await user.clear(startField())
    await user.clear(stepField())
    await user.tab()
    expect(element.calls.at(-1)).toBe(true)
    await saved(server, 1)
    expect(server.puts[0]).toBe(`sequenceDiagram\n  autonumber\n${BODY}`)
  })

  it('`autonumber 1` ouvert, champs traversés sans frappe : rien n’est récrit', async () => {
    setup(`sequenceDiagram\n  autonumber 1\n${BODY}`)
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    const user = userEvent.setup()
    await user.click(startField())
    await user.click(stepField())
    await user.tab()
    expect(element.calls).toEqual([])
    expect(saveButton()).toBeDisabled()
  })

  it('en lecture seule : la case est visible et désactivée, les champs aussi', async () => {
    setup(`sequenceDiagram\n  autonumber 3\n${BODY}`, ['cartographie:read'])
    await opened()
    expect(box()).toBeChecked()
    expect(box()).toBeDisabled()
    expect(startField()).toBeDisabled()
    expect(stepField()).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
  })

  it('la ligne changée ailleurs (texte Mermaid) : la case et les champs suivent le modèle', async () => {
    setup()
    const element = await opened()
    await waitFor(() => expect(box()).toBeEnabled())
    act(() => {
      element.drawing = `sequenceDiagram\n  autonumber 7 2\n${BODY}`
      element.dispatchEvent(new CustomEvent('urban-sequence-change'))
    })
    expect(box()).toBeChecked()
    expect(startField()).toHaveValue('7')
    expect(stepField()).toHaveValue('2')
  })
})
