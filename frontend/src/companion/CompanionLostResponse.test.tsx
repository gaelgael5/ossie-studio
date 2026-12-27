import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api, importsApi } from '../apiClient'
import { ApiRequestError } from '../errors'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket 00e3c301, suite : le volet du compagnon lit sa réponse en flux, hors d'`apiFetch`.
// Une page HTML 504 du proxy, une coupure réseau ou un flux coupé en route affichaient
// « Une erreur est survenue (unknown) » ; ils rendent maintenant les mêmes erreurs nommées
// que le reste de l'écran (« l'opération a pu aboutir »), et l'état réel est relu.

type Answer = 'html504' | 'network' | 'cut' | 'garbled' | 'refused' | 'resume'

let answer: Answer = 'html504'
let stored: { id: number; role: 'user' | 'assistant'; content: string; tools: unknown[]; error: null }[] = []
let screenReads = 0
let sentTurnId = ''
const resumed: string[] = []

function sse(events: object[]): string {
  return events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('')
}

/** Un flux qui livre un premier fragment, puis échoue comme un flux coupé par le réseau. */
function cutStream(): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(sse([{ type: 'delta', text: 'Je commence' }])))
      setTimeout(() => controller.error(new TypeError('network error')), 0)
    },
  })
}

function messagesResponse(): Promise<Response> {
  switch (answer) {
    case 'network':
      return Promise.reject(new TypeError('Failed to fetch'))
    case 'html504':
      return Promise.resolve(
        new Response('<html><head><title>504 Gateway Time-out</title></head></html>', {
          status: 504,
          headers: { 'Content-Type': 'text/html' },
        }),
      )
    case 'refused':
      // Un refus qui ne s'écrit pas dans la conversation (second tour du ticket b44dd67c) :
      // un droit manquant.
      return Promise.resolve(
        new Response(JSON.stringify({ error: 'companion_not_accepted', error_args: {} }), { status: 403 }),
      )
    case 'garbled':
      return Promise.resolve(
        new Response('data: <html>\n\n', { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
      )
    case 'cut':
    case 'resume':
      return Promise.resolve(new Response(cutStream(), { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
  }
}

beforeEach(() => {
  answer = 'html504'
  sentTurnId = ''
  resumed.length = 0
  stored = []
  screenReads = 0
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const json = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
      if (path === '/api/companions') {
        return json([{ id: 'github-copilot', label: 'GitHub Copilot', linked: true, max_chars: 200 }])
      }
      if (path.endsWith('/conversation') && method === 'GET') return json({ messages: stored })
      // Le tour demandé par son identifiant (ticket b44dd67c) : seul le message envoyé est
      // connu ; sans identifiant, le dernier tour.
      const [route, query = ''] = path.split('?')
      const asked = new URLSearchParams(query).get('client_turn_id')
      if (answer === 'resume' && sentTurnId && route!.endsWith('/turn') && (asked === null || asked === sentTurnId)) {
        return json({ state: 'running', client_turn_id: sentTurnId, events: 3, text: 'bonjour', started: true })
      }
      if (answer === 'resume' && path.includes('/turn/events')) {
        resumed.push(path)
        return Promise.resolve(
          new Response(sse([{ type: 'delta', text: ' et je finis', seq: 1 }, { type: 'done', seq: 2 }]), { status: 200 }),
        )
      }
      if (path.endsWith('/messages')) {
        sentTurnId = (JSON.parse(String(init?.body)) as { client_turn_id: string }).client_turn_id
        // Le serveur a pu aller au bout : il stocke la question et la réponse, même
        // quand la réponse n'arrive pas jusqu'à l'écran.
        if (answer !== 'refused' && answer !== 'network') {
          stored = [
            { id: 1, role: 'user', content: 'bonjour', tools: [], error: null },
            { id: 2, role: 'assistant', content: 'Réponse stockée par le serveur', tools: [], error: null },
          ]
        }
        return messagesResponse()
      }
      if (path === '/api/ecran') {
        screenReads += 1
        return json({ ok: true })
      }
      // Contrat du serveur (api/companions.py, turn_state) : aucun tour en mémoire, par
      // exemple juste après un redémarrage, rend {"state": "idle"} — jamais {} (ticket f025c3fa) ;
      // demandé par son identifiant, un tour qu'il ne connaît pas rend {"state": "unknown"}.
      if (route!.endsWith('/turn')) return json(asked === null ? { state: 'idle' } : { state: 'unknown' })
      return json({})
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

/** Les données de l'écran de gauche : relues quand l'issue d'un tour est incertaine. */
function ScreenData() {
  useQuery({ queryKey: ['ecran'], queryFn: () => fetch('/api/ecran').then((r) => r.json()) })
  return <p>écran</p>
}

function setup() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionProvider email="ana@example.org">
          <CompanionToggle />
          <CompanionDock>
            <ScreenData />
          </CompanionDock>
        </CompanionProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function sendMessage() {
  setup()
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
  const panel = await screen.findByRole('complementary', { name: 'GitHub Copilot' })
  await waitFor(() => expect(screenReads).toBe(1))
  await user.type(within(panel).getByLabelText('Message au compagnon'), 'bonjour{Enter}')
  return panel
}

describe('Volet du compagnon : réponse illisible ou perdue (ticket 00e3c301)', () => {
  it('page HTML 504 du proxy : l’opération a pu aboutir, la conversation et l’écran sont relus', async () => {
    answer = 'html504'
    const panel = await sendMessage()
    expect(await within(panel).findByText(/statut 504.*L’opération a pu aboutir/)).toBeInTheDocument()
    expect(within(panel).queryByText(/unknown/)).not.toBeInTheDocument()
    expect(await within(panel).findByText('Réponse stockée par le serveur')).toBeInTheDocument()
    await waitFor(() => expect(screenReads).toBe(2))
  })

  it('coupure réseau avant la réponse : même message', async () => {
    answer = 'network'
    const panel = await sendMessage()
    expect(await within(panel).findByText(/n’a pas pu être joint.*L’opération a pu aboutir/)).toBeInTheDocument()
    expect(within(panel).queryByText(/unknown/)).not.toBeInTheDocument()
    await waitFor(() => expect(screenReads).toBe(2))
  })

  it('flux coupé en route : même message, la réponse stockée remplace la réponse partielle', async () => {
    answer = 'cut'
    const panel = await sendMessage()
    expect(await within(panel).findByText(/n’a pas pu être joint.*L’opération a pu aboutir/)).toBeInTheDocument()
    expect(within(panel).queryByText(/unknown/)).not.toBeInTheDocument()
    expect(await within(panel).findByText('Réponse stockée par le serveur')).toBeInTheDocument()
    await waitFor(() => expect(screenReads).toBe(2))
  })

  it('flux coupé, tour retrouvé côté serveur : reprise au fragment suivant, sans erreur (08/12/2026)', async () => {
    answer = 'resume'
    const panel = await sendMessage()
    // Le tour est suivi par son identifiant d'envoi (ticket b44dd67c).
    await waitFor(() =>
      expect(resumed).toEqual([`/api/companions/github-copilot/turn/events?after=0&client_turn_id=${sentTurnId}`]),
    )
    expect(await within(panel).findByText('Réponse stockée par le serveur')).toBeInTheDocument()
    expect(within(panel).queryByText(/L’opération a pu aboutir/)).not.toBeInTheDocument()
    // Message arrivé (tour retrouvé) : rien n'est rendu, il ne partirait pas en double (ticket 86fb1727).
    expect(within(panel).getByLabelText('Message au compagnon')).toHaveValue('')
  })

  it('coupure à l’envoi, serveur sans aucun tour (redémarré) : erreur affichée, « Prêt », nouvel envoi possible (ticket f025c3fa)', async () => {
    answer = 'network'
    const panel = await sendMessage()
    expect(await within(panel).findByText(/n’a pas pu être joint.*L’opération a pu aboutir/)).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    // Le message n'est jamais arrivé : il revient dans la saisie (ticket 86fb1727).
    expect(within(panel).getByLabelText('Message au compagnon')).toHaveValue('bonjour')
    const user = userEvent.setup()
    await user.clear(within(panel).getByLabelText('Message au compagnon'))
    answer = 'html504'
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'encore{Enter}')
    expect(await within(panel).findByText(/statut 504.*L’opération a pu aboutir/)).toBeInTheDocument()
  })

  it('page rouverte, serveur sans aucun tour : ni erreur ni réponse en cours (ticket f025c3fa)', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
    const panel = await screen.findByRole('complementary', { name: 'GitHub Copilot' })
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(within(panel).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(panel).getByText('Prêt')).toBeInTheDocument()
  })

  it('refus nommé du serveur : son message, l’écran n’est pas relu', async () => {
    answer = 'refused'
    const panel = await sendMessage()
    expect(await within(panel).findByText(/n’est pas accepté sur l’application/)).toBeInTheDocument()
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(screenReads).toBe(1)
  })
})

describe('streamCompanionMessage : les mêmes erreurs nommées qu’apiFetch', () => {
  const run = () => api.streamCompanionMessage('github-copilot', { text: 'bonjour' }, () => {})
  const codeOf = async (promise: Promise<unknown>) => {
    const error = await promise.then(
      () => null,
      (e: unknown) => e,
    )
    expect(error).toBeInstanceOf(ApiRequestError)
    return { code: (error as ApiRequestError).body.error, args: (error as ApiRequestError).body.error_args }
  }

  it('page HTML 504 : server_unreadable, avec le statut', async () => {
    answer = 'html504'
    expect(await codeOf(run())).toEqual({ code: 'server_unreadable', args: { status: 504 } })
  })

  it('coupure réseau : server_unreachable', async () => {
    answer = 'network'
    expect((await codeOf(run())).code).toBe('server_unreachable')
  })

  it('flux coupé en route : server_unreachable, après les fragments déjà reçus', async () => {
    answer = 'cut'
    const events: unknown[] = []
    const error = await codeOf(api.streamCompanionMessage('github-copilot', { text: 'bonjour' }, (e) => events.push(e)))
    expect(error.code).toBe('server_unreachable')
    expect(events).toEqual([{ type: 'delta', text: 'Je commence' }])
  })

  it('fragment illisible dans le flux : server_unreadable', async () => {
    answer = 'garbled'
    expect(await codeOf(run())).toEqual({ code: 'server_unreadable', args: { status: 200 } })
  })

  it('refus JSON : son code, inchangé', async () => {
    answer = 'refused'
    expect((await codeOf(run())).code).toBe('companion_not_accepted')
  })

  it('apiFetch et apiDownload : une réponse coupée pendant sa lecture devient aussi server_unreachable', async () => {
    const cut = () => {
      const body = new ReadableStream<Uint8Array>({ start: (c) => c.error(new TypeError('network error')) })
      return Promise.resolve(new Response(body, { status: 200 }))
    }
    vi.mocked(fetch).mockImplementationOnce(cut)
    expect((await codeOf(api.getCompanionConversation('github-copilot', null))).code).toBe('server_unreachable')
    vi.mocked(fetch).mockImplementationOnce(cut)
    expect((await codeOf(importsApi('/api/essai/imports').errorsCsv('clients'))).code).toBe('server_unreachable')
  })
})
