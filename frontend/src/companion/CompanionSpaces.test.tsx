import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { WorkspaceProvider, useWorkspace } from '../workspace'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket b8198b6f : une conversation par espace avec le compagnon. Changer d'espace change
// de conversation, sans couper la réponse en cours ni perdre la saisie ; le compagnon ne
// donne qu'une réponse à la fois, tous espaces confondus, et le volet dit où.

type Stored = { id: number; role: 'user' | 'assistant'; content: string; tools: unknown[]; error: string | null }
type Post = { text: string; client_turn_id: string; context: { space_id?: string } }

const NORTH = { id: 'nord-id', slug: 'nord', name: 'Librairie nord' }
const SOUTH = { id: 'sud-id', slug: 'sud', name: 'Librairie sud' }
const ANSWERS_NORTH = 'Le compagnon répond dans l’espace « Librairie nord » : un message envoyé ici partira quand il aura fini.'

let spaces: { id: string; slug: string; name: string }[] = []
// La conversation de chaque espace ('' : aucun espace), comme le serveur la range.
let stored: Record<string, Stored[]> = {}
let posts: Post[] = []
let streams: ReturnType<typeof controlledStream>[] = []
let cleared: string[] = []
let lastTurn: object = { state: 'idle' }
let turnStreams: Record<string, ReturnType<typeof controlledStream>> = {}
let conversationReads: string[] = []

function controlledStream() {
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  const push = (events: object[]) =>
    act(() => controller!.enqueue(new TextEncoder().encode(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''))))
  return {
    body,
    push,
    finish: async (events: object[]) => {
      await push(events)
      await act(() => controller!.close())
    },
  }
}

const message = (id: number, role: Stored['role'], content: string): Stored => ({ id, role, content, tools: [], error: null })
const eventStream = (body: ReadableStream<Uint8Array>) =>
  new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })

beforeEach(() => {
  spaces = [NORTH, SOUTH]
  stored = {}
  posts = []
  streams = []
  cleared = []
  lastTurn = { state: 'idle' }
  turnStreams = {}
  conversationReads = []
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const json = (body: unknown, status = 200) =>
        Promise.resolve(new Response(status === 204 ? null : JSON.stringify(body), { status }))
      const [route, query = ''] = path.split('?')
      const params = new URLSearchParams(query)
      if (path === '/api/session') return json({ authenticated: true, capabilities: [] })
      if (path === '/api/spaces') return json({ spaces })
      if (route!.startsWith('/api/spaces/')) return json({ branches: [], viewed_branch_id: null })
      if (path === '/api/companions') {
        return json([{ id: 'github-copilot', label: 'GitHub Copilot', linked: true, max_chars: 200, max_attachments: 3, max_attachment_bytes: 1000 }])
      }
      if (route!.endsWith('/conversation')) {
        const space = params.get('space_id') ?? ''
        if (space && !spaces.some((s) => s.id === space)) return json({ error: 'space_not_found' }, 404)
        if (method === 'DELETE') {
          cleared.push(space)
          stored[space] = []
          return json(null, 204)
        }
        conversationReads.push(space)
        return json({ messages: stored[space] ?? [], other_conversations: false })
      }
      const asked = params.get('client_turn_id')
      if (route!.endsWith('/turn')) {
        if (asked === null) return json(lastTurn)
        return json(asked in turnStreams ? { state: 'running', started: true, client_turn_id: asked } : { state: 'unknown' })
      }
      if (route!.endsWith('/turn/events')) return Promise.resolve(eventStream(turnStreams[asked!]!.body))
      if (route!.endsWith('/messages') && method === 'POST') {
        const body = JSON.parse(String(init!.body)) as Post
        posts.push(body)
        const space = body.context.space_id ?? ''
        if (space && !spaces.some((s) => s.id === space)) return json({ error: 'space_not_found' }, 404)
        const stream = controlledStream()
        streams.push(stream)
        return Promise.resolve(eventStream(stream.body))
      }
      return json({})
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

/** Le sélecteur d'espace de l'en-tête, réduit à ses choix. */
function SpacePicker() {
  const { spaces: list, setSpace } = useWorkspace()
  return list.map((s) => (
    <button key={s.id} type="button" onClick={() => setSpace(s.id)}>
      {`aller : ${s.name}`}
    </button>
  ))
}

async function openPanel() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <WorkspaceProvider>
          <CompanionProvider email="ana@example.org">
            <SpacePicker />
            <CompanionToggle />
            <CompanionDock>
              <p>écran</p>
            </CompanionDock>
          </CompanionProvider>
        </WorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
  const panel = await screen.findByRole('complementary', { name: 'GitHub Copilot' })
  const settled = () => waitFor(() => expect(within(panel).queryByText('Chargement…')).toBeNull())
  await settled()
  return {
    user,
    panel,
    input: () => within(panel).getByLabelText('Message au compagnon'),
    say: (text: string) => user.type(within(panel).getByLabelText('Message au compagnon'), `${text}{Enter}`),
    go: async (space: typeof NORTH) => {
      await user.click(screen.getByRole('button', { name: `aller : ${space.name}` }))
      await settled()
    },
  }
}

describe('Une conversation par espace', () => {
  it('changer d’espace montre l’autre conversation, y revenir retrouve la première', async () => {
    stored = { [NORTH.id]: [message(1, 'user', 'range les romans')], [SOUTH.id]: [message(2, 'user', 'trie les cartes')] }
    const { panel, go } = await openPanel()
    expect(await within(panel).findByText('range les romans')).toBeInTheDocument()
    expect(within(panel).queryByText('trie les cartes')).toBeNull()
    await go(SOUTH)
    expect(await within(panel).findByText('trie les cartes')).toBeInTheDocument()
    expect(within(panel).queryByText('range les romans')).toBeNull()
    await go(NORTH)
    expect(await within(panel).findByText('range les romans')).toBeInTheDocument()
  })

  it('une réponse en cours finit dans son espace, sans se montrer dans l’autre, qui dit où elle est', async () => {
    const { panel, say, go } = await openPanel()
    await say('au nord')
    await streams[0]!.push([{ type: 'delta', text: 'Je range', seq: 0 }])
    expect(await within(panel).findByText('Je range')).toBeInTheDocument()

    await go(SOUTH)
    expect(within(panel).queryByText('au nord')).toBeNull()
    expect(within(panel).queryByText('Je range')).toBeNull()
    expect(within(panel).getByText(ANSWERS_NORTH)).toBeInTheDocument()
    expect(within(panel).getByText('Répond ailleurs')).toBeInTheDocument()

    stored[NORTH.id] = [message(1, 'user', 'au nord'), message(2, 'assistant', 'Je range tout.')]
    await streams[0]!.finish([{ type: 'done', seq: 1 }])
    await waitFor(() => expect(within(panel).queryByText(ANSWERS_NORTH)).toBeNull())
    expect(within(panel).getByText('Prêt')).toBeInTheDocument()
    expect(within(panel).queryByText('Je range tout.')).toBeNull()
    await go(NORTH)
    expect(await within(panel).findByText('Je range tout.')).toBeInTheDocument()
    expect(within(panel).getAllByText('au nord')).toHaveLength(1)
  })

  it('un message envoyé dans l’autre espace attend, puis sa réponse arrive là', async () => {
    const { panel, say, go } = await openPanel()
    await say('au nord')
    await go(SOUTH)
    // L'autre onglet a écrit son espace dans le stockage partagé : celui-ci garde le sien.
    localStorage.setItem('ossie.space', NORTH.id)
    await say('au sud')
    expect(posts.map((p) => p.context.space_id)).toEqual([NORTH.id, SOUTH.id])
    await streams[1]!.push([{ type: 'queued', position: 1 }])
    expect(within(panel).getByText('En attente : il partira dès que le compagnon aura fini.')).toBeInTheDocument()
    expect(within(panel).getByText(ANSWERS_NORTH)).toBeInTheDocument()

    stored[NORTH.id] = [message(1, 'user', 'au nord'), message(2, 'assistant', 'fini au nord')]
    await streams[0]!.finish([{ type: 'done', seq: 0 }])
    await streams[1]!.push([{ type: 'started' }, { type: 'delta', text: 'réponse au sud', seq: 0 }])
    expect(await within(panel).findByText('réponse au sud')).toBeInTheDocument()
    expect(within(panel).queryByText(ANSWERS_NORTH)).toBeNull()
    expect(within(panel).getByText('Répond…')).toBeInTheDocument()
    expect(within(panel).queryByText('fini au nord')).toBeNull()
  })

  it('le texte et le fichier pas encore envoyés suivent la personne', async () => {
    const { user, panel, input, go } = await openPanel()
    await user.type(input(), 'pas fini')
    await user.upload(within(panel).getByTestId('companion-file-input'), new File(['a;b'], 'liste.csv', { type: 'text/csv' }))
    expect(await within(panel).findByText('liste.csv')).toBeInTheDocument()
    await go(SOUTH)
    expect(input()).toHaveValue('pas fini')
    expect(within(panel).getByText('liste.csv')).toBeInTheDocument()
    expect(posts).toEqual([])
  })
})

describe('Nouvelle conversation dans un espace', () => {
  it('n’efface que lui, et le dit ; le bandeau ne suit pas la personne dans un autre espace', async () => {
    stored = { [NORTH.id]: [message(1, 'user', 'nord')], [SOUTH.id]: [message(2, 'user', 'sud')] }
    const { user, panel, go } = await openPanel()
    const ask = () => user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await within(panel).findByText('nord')
    await ask()
    expect(within(panel).getByRole('alertdialog')).toHaveTextContent('Vos conversations dans les autres espaces sont gardées.')
    await go(SOUTH)
    expect(within(panel).queryByRole('alertdialog')).toBeNull()
    await ask()
    await user.click(within(panel).getByRole('button', { name: 'Effacer' }))
    await waitFor(() => expect(within(panel).queryByText('sud')).toBeNull())
    expect(cleared).toEqual([SOUTH.id])
    await go(NORTH)
    expect(await within(panel).findByText('nord')).toBeInTheDocument()
  })

  it('reste possible pendant une réponse dans un autre espace', async () => {
    stored = { [SOUTH.id]: [message(2, 'user', 'sud')] }
    const { panel, say, go } = await openPanel()
    await say('au nord')
    expect(within(panel).getByRole('button', { name: 'Nouvelle conversation' })).toBeDisabled()
    await go(SOUTH)
    await within(panel).findByText('sud')
    expect(within(panel).getByRole('button', { name: 'Nouvelle conversation' })).toBeEnabled()
  })
})

describe('Une réponse que ce volet n’a pas demandée', () => {
  it('page rouverte dans un autre espace : le volet dit où le compagnon répond', async () => {
    localStorage.setItem('ossie.space', SOUTH.id)
    turnStreams = { t1: controlledStream() }
    lastTurn = { state: 'running', started: true, client_turn_id: 't1', text: 'au nord', space_id: NORTH.id }
    const { panel, go } = await openPanel()
    expect(await within(panel).findByText(ANSWERS_NORTH)).toBeInTheDocument()
    expect(within(panel).queryByText('au nord')).toBeNull()
    await go(NORTH)
    expect(await within(panel).findByText('au nord')).toBeInTheDocument()
  })

  it('demandée d’un autre onglet : découverte quand un message d’ici est mis en attente', async () => {
    localStorage.setItem('ossie.space', SOUTH.id)
    const { panel, say } = await openPanel()
    turnStreams = { t1: controlledStream() }
    lastTurn = { state: 'running', started: true, client_turn_id: 't1', text: 'au nord', space_id: NORTH.id }
    await say('au sud')
    await streams[0]!.push([{ type: 'queued', position: 1 }])
    expect(await within(panel).findByText(ANSWERS_NORTH)).toBeInTheDocument()
    expect(within(panel).getByText('au sud')).toBeInTheDocument()
  })

  it('une modification y attend l’accord de la personne : dit ici, à donner là-bas', async () => {
    const { panel, say, go } = await openPanel()
    await say('au nord')
    await go(SOUTH)
    await streams[0]!.push([{ type: 'confirm', tool: 'update_asset', tool_call_id: 'c1', arguments: {}, seq: 0 }])
    expect(await within(panel).findByText(/Une modification attend votre accord dans l’espace « Librairie nord »/)).toBeInTheDocument()
    expect(screen.getByLabelText('Une modification attend votre accord')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Accepter' })).toBeNull()
    await go(NORTH)
    expect(await within(panel).findByRole('button', { name: 'Accepter' })).toBeInTheDocument()
  })
})

describe('L’espace choisi est vérifié avant de servir', () => {
  it('aucun espace visible : le volet s’utilise, sans envoyer l’espace resté en mémoire', async () => {
    spaces = []
    localStorage.setItem('ossie.space', 'ancien')
    const { panel, say } = await openPanel()
    await say('bonjour')
    expect(within(panel).getByText('bonjour')).toBeInTheDocument()
    expect(posts[0]!.context).not.toHaveProperty('space_id')
    expect(new Set(conversationReads)).toEqual(new Set(['']))
  })

  it('espace en mémoire disparu : seul le premier espace visible est lu', async () => {
    localStorage.setItem('ossie.space', 'ancien')
    await openPanel()
    await waitFor(() => expect(new Set(conversationReads)).toEqual(new Set([NORTH.id])))
  })

  it('espace supprimé pendant qu’on le regarde : le message est rendu, un autre espace est montré', async () => {
    stored = { [NORTH.id]: [message(1, 'user', 'nord')], [SOUTH.id]: [message(2, 'user', 'sud')] }
    const { panel, say, input } = await openPanel()
    await within(panel).findByText('nord')
    spaces = [SOUTH]
    await say('encore')
    expect(await within(panel).findByText('Espace introuvable.')).toBeInTheDocument()
    expect(await within(panel).findByText('sud')).toBeInTheDocument()
    expect(within(panel).queryByText('nord')).toBeNull()
    expect(input()).toHaveValue('encore')
  })
})
