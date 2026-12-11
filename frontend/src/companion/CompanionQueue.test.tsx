import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket b44dd67c : un message envoyé pendant que le compagnon répond attend son tour au
// lieu d'être refusé « occupé ». Le serveur le met en file et commence son flux par
// `queued`, puis `started` au début de son tour. Le volet le montre « en attente », la fin
// d'un tour n'efface pas le suivant, et l'ordre d'envoi est gardé.

type Stored = { id: number; role: 'user' | 'assistant'; content: string; tools: unknown[]; error: string | null }
type Stream = ReturnType<typeof controlledStream>

const QUEUED = 'En attente : il partira dès que le compagnon aura fini.'

function sse(events: object[]): string {
  return events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('')
}

/** Un flux SSE dont on pousse les fragments à la main ; `fail` le coupe comme le réseau. */
function controlledStream() {
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  return {
    body,
    push: (text: string) => controller!.enqueue(new TextEncoder().encode(text)),
    close: () => controller!.close(),
    fail: () => controller!.error(new TypeError('network error')),
  }
}

let stored: Stored[] = []
// Un flux par envoi, dans l'ordre d'arrivée au serveur.
let streams: Stream[] = []
let posts: { text: string; client_turn_id: string }[] = []
// Réponses aux envois retenues (`holdPosts`) : le serveur n'a pas encore répondu.
let holdPosts = false
let gates: (() => void)[] = []
// Ce que le serveur dit du dernier tour (sans identifiant) et de chaque tour par son identifiant.
let lastTurn: object = { state: 'idle' }
let turnStates: Record<string, object> = {}
let turnStreams: Record<string, Stream> = {}
let resumed: string[] = []

function message(id: number, role: Stored['role'], content: string, error: string | null = null): Stored {
  return { id, role, content, tools: [], error }
}

function eventStream(body: ReadableStream<Uint8Array>): Response {
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

beforeEach(() => {
  stored = []
  streams = []
  posts = []
  holdPosts = false
  gates = []
  lastTurn = { state: 'idle' }
  turnStates = {}
  turnStreams = {}
  resumed = []
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
      const [route, query = ''] = path.split('?')
      const asked = new URLSearchParams(query).get('client_turn_id')
      if (path === '/api/companions') {
        return json([{ id: 'github-copilot', label: 'GitHub Copilot', linked: true, max_chars: 200 }])
      }
      if (route!.endsWith('/conversation') && method === 'GET') return json({ messages: stored })
      if (route!.endsWith('/turn')) return json(asked === null ? lastTurn : (turnStates[asked] ?? { state: 'unknown' }))
      if (route!.endsWith('/turn/events')) {
        resumed.push(path)
        const stream = asked === null ? undefined : turnStreams[asked]
        return stream ? Promise.resolve(eventStream(stream.body)) : json({ error: 'not_found' }, 404)
      }
      if (route!.endsWith('/messages') && method === 'POST') {
        const body = JSON.parse(String(init!.body)) as { text: string; client_turn_id: string }
        posts.push({ text: body.text, client_turn_id: body.client_turn_id })
        const stream = controlledStream()
        streams.push(stream)
        if (!holdPosts) return Promise.resolve(eventStream(stream.body))
        return new Promise<Response>((resolve) => gates.push(() => resolve(eventStream(stream.body))))
      }
      return json({})
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function setup() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionProvider email="ana@example.org">
          <CompanionToggle />
          <CompanionDock>
            <p>écran</p>
          </CompanionDock>
        </CompanionProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function openPanel() {
  setup()
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
  const panel = await screen.findByRole('complementary', { name: 'GitHub Copilot' })
  await waitFor(() => expect(within(panel).queryByText('Chargement…')).toBeNull())
  return { user, panel }
}

const input = (panel: HTMLElement) => within(panel).getByLabelText('Message au compagnon')
const push = (stream: Stream | undefined, events: object[]) => act(() => stream!.push(sse(events)))
const finish = (stream: Stream | undefined, events: object[]) =>
  act(() => {
    stream!.push(sse(events))
    stream!.close()
  })
const pause = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)))
const choiceGets = () =>
  vi.mocked(fetch).mock.calls.filter(([path]) => String(path) === '/api/me/companion-choice').length

/** A en cours (un premier fragment reçu), puis B envoyé pendant la réponse et mis en file. */
async function aThenQueuedB() {
  const { user, panel } = await openPanel()
  await user.type(input(panel), 'question A{Enter}')
  await waitFor(() => expect(streams).toHaveLength(1))
  stored = [message(1, 'user', 'question A')]
  push(streams[0], [{ type: 'delta', text: 'Je réponds à A', seq: 0 }])
  await within(panel).findByText('Je réponds à A')
  await user.type(input(panel), 'question B{Enter}')
  await waitFor(() => expect(streams).toHaveLength(2))
  push(streams[1], [{ type: 'queued', position: 1 }])
  await within(panel).findByText(QUEUED)
  return { user, panel }
}

describe('Volet du compagnon : un message envoyé pendant une réponse attend son tour (ticket b44dd67c)', () => {
  it('critères 1 et 4 : B est accepté, montré « en attente », la fin de A ne l’efface pas, puis sa réponse arrive', async () => {
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'question A{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    stored = [message(1, 'user', 'question A')]
    push(streams[0], [{ type: 'delta', text: 'Je réponds à A', seq: 0 }])
    await within(panel).findByText('Je réponds à A')

    // Pendant la réponse, on peut écrire, joindre un fichier et envoyer.
    await user.type(input(panel), 'question B')
    expect(within(panel).getByRole('button', { name: 'Envoyer' })).toBeEnabled()
    expect(within(panel).getByRole('button', { name: 'Joindre des fichiers' })).toBeEnabled()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(posts.map((p) => p.text)).toEqual(['question A', 'question B']))
    expect(input(panel)).toHaveValue('')

    // Le serveur l'a mis en file : « en attente », jamais montré comme envoyé au compagnon.
    push(streams[1], [{ type: 'queued', position: 1 }])
    expect(await within(panel).findByText(QUEUED)).toBeInTheDocument()
    expect(within(panel).getByText('question B')).toBeInTheDocument()
    expect(within(panel).queryByRole('status', { name: 'Le compagnon réfléchit' })).toBeNull()

    // Fin de A : sa réponse stockée remplace la réponse en cours ; B reste là, en attente.
    stored = [...stored, message(2, 'assistant', 'Réponse à A')]
    finish(streams[0], [
      { type: 'message', text: 'Réponse à A', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à A')).toBeInTheDocument()
    await waitFor(() => expect(within(panel).queryByText('Je réponds à A')).toBeNull())
    expect(within(panel).getByText('question B')).toBeInTheDocument()
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()

    // Son tour commence : B devient le tour en cours, et sa réponse s'écrit.
    stored = [...stored, message(3, 'user', 'question B')]
    push(streams[1], [{ type: 'started' }, { type: 'delta', text: 'Je réponds à B', seq: 0 }])
    expect(await within(panel).findByText('Je réponds à B')).toBeInTheDocument()
    expect(within(panel).queryByText(QUEUED)).toBeNull()
    stored = [...stored, message(4, 'assistant', 'Réponse à B')]
    finish(streams[1], [
      { type: 'message', text: 'Réponse à B', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à B')).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    expect(within(panel).getAllByText('question A')).toHaveLength(1)
    expect(within(panel).getAllByText('question B')).toHaveLength(1)
    expect(within(panel).queryByRole('alert')).toBeNull()
  })

  it('critère 2 : trois messages envoyés vite partent dans l’ordre, chacun une fois le précédent arrivé au serveur', async () => {
    holdPosts = true
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'message A{Enter}')
    await user.type(input(panel), 'message B{Enter}')
    await user.type(input(panel), 'message C{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    // B et C attendent que le serveur ait répondu à A : « en attente », pas encore partis.
    expect(within(panel).getAllByText(QUEUED)).toHaveLength(2)
    await pause()
    expect(posts).toHaveLength(1)
    act(() => gates[0]!())
    await waitFor(() => expect(posts).toHaveLength(2))
    await pause()
    expect(posts).toHaveLength(2)
    act(() => gates[1]!())
    await waitFor(() => expect(posts).toHaveLength(3))
    act(() => gates[2]!())
    expect(posts.map((p) => p.text)).toEqual(['message A', 'message B', 'message C'])
    expect(new Set(posts.map((p) => p.client_turn_id)).size).toBe(3)
  })

  // Gael, 11/12/2026 (question 3) : « je préfère qu'il apparaisse avec l'erreur ». Un
  // message en attente qui ne part pas est écrit par le serveur dans la conversation avec
  // son erreur, et se montre comme un message dont le tour a échoué : rien n'est rendu à la
  // saisie, aucune alerte en plus.
  it('message en attente dont le tour ne peut pas commencer : montré dans la conversation avec son erreur, comme un tour en échec', async () => {
    const { panel } = await aThenQueuedB()
    // Le tour de B ne se lance qu'une fois A rangé : A va d'abord au bout.
    stored = [...stored, message(2, 'assistant', 'Réponse à A')]
    finish(streams[0], [
      { type: 'message', text: 'Réponse à A', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à A')).toBeInTheDocument()
    stored = [
      ...stored,
      message(3, 'user', 'question B'),
      message(4, 'assistant', '', 'companion_provider_unavailable'),
    ]
    finish(streams[1], [
      { type: 'error', code: 'companion_provider_unavailable', seq: 0 },
      { type: 'done', seq: 1 },
    ])
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    expect(within(panel).getByText('Le service du compagnon ne répond pas ; réessayez dans un moment.')).toBeInTheDocument()
    expect(within(panel).getAllByText('question B')).toHaveLength(1)
    expect(within(panel).queryByText(QUEUED)).toBeNull()
    expect(input(panel)).toHaveValue('')
    expect(within(panel).queryByRole('alert')).toBeNull()
  })

  it('« Nouvelle conversation » d’un autre onglet : le message retiré de la file reste visible, avec sa raison, dans le fil vidé', async () => {
    const { panel } = await aThenQueuedB()
    // Le serveur interrompt A et vide la conversation…
    stored = []
    finish(streams[0], [
      { type: 'error', code: 'companion_turn_failed', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    // … puis y écrit le message retiré et sa raison, avant de finir son flux.
    stored = [message(1, 'user', 'question B'), message(2, 'assistant', '', 'companion_queue_dropped')]
    const choiceReads = choiceGets()
    finish(streams[1], [
      { type: 'error', code: 'companion_queue_dropped', seq: 0 },
      { type: 'done', seq: 1 },
    ])
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    // La remise à zéro a pu venir d'un changement de moteur : le choix est relu, pour
    // montrer la conversation du moteur choisi, où le message est écrit.
    await waitFor(() => expect(choiceGets()).toBeGreaterThan(choiceReads))
    expect(
      within(panel).getByText(
        'Message retiré de la file d’attente : la conversation a été remise à zéro avant son tour. Il n’a pas été envoyé.',
      ),
    ).toBeInTheDocument()
    expect(within(panel).getAllByText('question B')).toHaveLength(1)
    expect(within(panel).queryByText('question A')).toBeNull()
    expect(within(panel).queryByText('Je réponds à A')).toBeNull()
    expect(within(panel).queryByText(QUEUED)).toBeNull()
    expect(input(panel)).toHaveValue('')
    expect(within(panel).queryByRole('alert')).toBeNull()
  })

  // Gael, 11/12/2026 (question 4) : « Nouvelle conversation » reste désactivée dans
  // l'onglet qui envoie, tant qu'un message est en route (tour en cours ou en attente).
  it('« Nouvelle conversation » désactivée pendant le tour de A et l’attente de B, de nouveau possible ensuite', async () => {
    const { panel } = await aThenQueuedB()
    const resetButton = () => within(panel).getByRole('button', { name: 'Nouvelle conversation' })
    expect(resetButton()).toBeDisabled()
    stored = [...stored, message(2, 'assistant', 'Réponse à A')]
    finish(streams[0], [
      { type: 'message', text: 'Réponse à A', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à A')).toBeInTheDocument()
    // A est fini mais B attend encore son tour : toujours désactivée.
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()
    expect(resetButton()).toBeDisabled()
    stored = [...stored, message(3, 'user', 'question B')]
    push(streams[1], [{ type: 'started' }, { type: 'delta', text: 'Je réponds à B', seq: 0 }])
    expect(await within(panel).findByText('Je réponds à B')).toBeInTheDocument()
    expect(resetButton()).toBeDisabled()
    stored = [...stored, message(4, 'assistant', 'Réponse à B')]
    finish(streams[1], [
      { type: 'message', text: 'Réponse à B', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à B')).toBeInTheDocument()
    await waitFor(() => expect(resetButton()).toBeEnabled())
  })

  it('critère 5 : le tour de A échoue, son erreur reste sur A ; B part quand même et sa réponse arrive', async () => {
    const { panel } = await aThenQueuedB()
    stored = [...stored, message(2, 'assistant', '', 'companion_turn_failed')]
    finish(streams[0], [
      { type: 'error', code: 'companion_turn_failed', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Le compagnon n’a pas pu répondre ; réessayez.')).toBeInTheDocument()
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()
    stored = [...stored, message(3, 'user', 'question B')]
    push(streams[1], [{ type: 'started' }, { type: 'delta', text: 'Je réponds à B', seq: 0 }])
    expect(await within(panel).findByText('Je réponds à B')).toBeInTheDocument()
    stored = [...stored, message(4, 'assistant', 'Réponse à B')]
    finish(streams[1], [
      { type: 'message', text: 'Réponse à B', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à B')).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    // L'erreur reste affichée sur A, dans la conversation ; rien n'est rendu à la saisie.
    expect(within(panel).getByText('Le compagnon n’a pas pu répondre ; réessayez.')).toBeInTheDocument()
    expect(within(panel).queryByRole('alert')).toBeNull()
    expect(input(panel)).toHaveValue('')
  })

  it('page rouverte : le tour en cours puis le message en attente reprennent, chacun par son identifiant', async () => {
    stored = [message(1, 'user', 'question A')]
    const running = { state: 'running', client_turn_id: 'tour-a', text: 'question A', events: 0, started: true }
    const waiting = { state: 'queued', client_turn_id: 'tour-b', text: 'question B', events: 0, started: false, position: 1 }
    lastTurn = { ...running, queue: [waiting] }
    turnStates = { 'tour-a': running, 'tour-b': waiting }
    turnStreams = { 'tour-a': controlledStream(), 'tour-b': controlledStream() }
    const { panel } = await openPanel()
    await waitFor(() =>
      expect([...resumed].sort()).toEqual([
        '/api/companions/github-copilot/turn/events?after=0&client_turn_id=tour-a',
        '/api/companions/github-copilot/turn/events?after=0&client_turn_id=tour-b',
      ]),
    )
    push(turnStreams['tour-a'], [{ type: 'delta', text: 'Je réponds à A', seq: 0 }])
    push(turnStreams['tour-b'], [{ type: 'queued', position: 1 }])
    expect(await within(panel).findByText('Je réponds à A')).toBeInTheDocument()
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()
    expect(within(panel).getAllByText('question A')).toHaveLength(1)
    expect(within(panel).getAllByText('question B')).toHaveLength(1)

    stored = [...stored, message(2, 'assistant', 'Réponse à A')]
    finish(turnStreams['tour-a'], [
      { type: 'message', text: 'Réponse à A', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à A')).toBeInTheDocument()
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()
    stored = [...stored, message(3, 'user', 'question B')]
    push(turnStreams['tour-b'], [{ type: 'started' }, { type: 'delta', text: 'Je réponds à B', seq: 0 }])
    expect(await within(panel).findByText('Je réponds à B')).toBeInTheDocument()
    expect(within(panel).queryByText(QUEUED)).toBeNull()
    stored = [...stored, message(4, 'assistant', 'Réponse à B')]
    finish(turnStreams['tour-b'], [
      { type: 'message', text: 'Réponse à B', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à B')).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    expect(within(panel).getAllByText('question B')).toHaveLength(1)
    expect(posts).toHaveLength(0)
  })

  it('coupure pendant l’attente : le message est retrouvé par son identifiant et suivi jusqu’au bout, sans être renvoyé', async () => {
    const { panel } = await aThenQueuedB()
    const idB = posts[1]!.client_turn_id
    turnStates[idB] = { state: 'queued', client_turn_id: idB, text: 'question B', events: 0, started: false, position: 1 }
    turnStreams[idB] = controlledStream()
    act(() => streams[1]!.fail())
    await waitFor(() =>
      expect(resumed).toEqual([`/api/companions/github-copilot/turn/events?after=0&client_turn_id=${idB}`]),
    )
    push(turnStreams[idB], [{ type: 'queued', position: 1 }])
    expect(within(panel).getByText(QUEUED)).toBeInTheDocument()

    stored = [...stored, message(2, 'assistant', 'Réponse à A')]
    finish(streams[0], [
      { type: 'message', text: 'Réponse à A', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à A')).toBeInTheDocument()
    stored = [...stored, message(3, 'user', 'question B')]
    push(turnStreams[idB], [{ type: 'started' }, { type: 'delta', text: 'Je réponds à B', seq: 0 }])
    expect(await within(panel).findByText('Je réponds à B')).toBeInTheDocument()
    stored = [...stored, message(4, 'assistant', 'Réponse à B')]
    finish(turnStreams[idB], [
      { type: 'message', text: 'Réponse à B', seq: 1 },
      { type: 'done', seq: 2 },
    ])
    expect(await within(panel).findByText('Réponse à B')).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    expect(posts).toHaveLength(2)
    expect(input(panel)).toHaveValue('')
    expect(within(panel).queryByRole('alert')).toBeNull()
    expect(within(panel).getAllByText('question B')).toHaveLength(1)
  })
})
