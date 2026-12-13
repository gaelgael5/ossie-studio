import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { focusManager, notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Profiler } from 'react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider, useCompanionSelection } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket 39c6c26c : le volet de conversation avec le compagnon, hors du routeur.

type Stored = {
  id: number
  role: 'user' | 'assistant'
  content: string
  tools: unknown[]
  error: string | null
  unsent?: boolean
}

function sse(events: object[]): string {
  return events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('')
}

/** Un flux SSE dont on pousse les fragments à la main (réponse « en cours »). */
function controlledStream() {
  let push: (text: string) => void = () => {}
  let close: () => void = () => {}
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder()
      push = (text) => controller.enqueue(encoder.encode(text))
      close = () => controller.close()
    },
  })
  return { body, push: (t: string) => push(t), close: () => close() }
}

let companions: object[] = []
let stored: Stored[] = []
let nextReply: ReturnType<typeof controlledStream> | null = null
let refuse: { status: number; body: object } | null = null
// Retient la réponse d'un refus (ticket 86fb1727) : la personne tape pendant l'attente.
let refuseGate: Promise<void> | null = null
// Tour en cours côté serveur (page rouverte pendant un tour, ticket 84a2fc7b).
let turnState: object = { state: 'idle' }
let turnStream: ReturnType<typeof controlledStream> | null = null
// « Nouvelle conversation » refusée par le serveur (ticket 81da3cb6).
let resetFails = false
// Relecture de la conversation en échec (fin de tour, ticket 54859478).
let conversationFails = false
const posts: { path: string; body: { text: string; context: unknown; attachments?: unknown } }[] = []

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve(new Response(status === 204 ? null : JSON.stringify(body), { status }))
}

beforeEach(() => {
  companions = [
    { id: 'github-copilot', label: 'GitHub Copilot', linked: true, max_chars: 20, max_attachment_bytes: 2048, max_attachments: 2 },
  ]
  stored = []
  nextReply = null
  refuse = null
  refuseGate = null
  turnState = { state: 'idle' }
  turnStream = null
  resetFails = false
  conversationFails = false
  posts.length = 0
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (path === '/api/companions') return jsonResponse(200, companions)
      if (path.endsWith('/conversation') && method === 'GET') {
        if (conversationFails) return jsonResponse(500, { error: 'internal_error', error_args: {} })
        return jsonResponse(200, { messages: stored })
      }
      if (path.endsWith('/conversation') && method === 'DELETE') {
        if (resetFails) return jsonResponse(500, { error: 'internal_error', error_args: {} })
        stored = []
        return jsonResponse(204, null)
      }
      // Un tour demandé par son identifiant (ticket b44dd67c) : celui de `turnState` s'il
      // porte cet identifiant, sinon inconnu du serveur.
      const [route, query = ''] = path.split('?')
      if (route!.endsWith('/turn')) {
        const asked = new URLSearchParams(query).get('client_turn_id')
        const known = asked === null || asked === (turnState as { client_turn_id?: string }).client_turn_id
        return jsonResponse(200, known ? turnState : { state: 'unknown' })
      }
      if (path.includes('/turn/events') && turnStream) {
        return Promise.resolve(new Response(turnStream.body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
      }
      if (path.includes('/confirmations/')) {
        posts.push({ path, body: JSON.parse(String(init!.body)) })
        return jsonResponse(204, null)
      }
      if (path.endsWith('/messages')) {
        const body = JSON.parse(String(init!.body))
        posts.push({ path, body })
        if (refuse) {
          const { status, body: refusal } = refuse
          return (refuseGate ?? Promise.resolve()).then(() => {
            // Refus écrit dans la conversation (second tour du ticket b44dd67c) : le
            // message, puis une réponse vide qui porte l'erreur, jamais envoyés au moteur.
            const { error, error_args } = refusal as { error: string; error_args?: { stored?: boolean } }
            if (error_args?.stored) {
              stored = [
                ...stored,
                { id: stored.length + 1, role: 'user', content: body.text, tools: [], error: null, unsent: true },
                { id: stored.length + 2, role: 'assistant', content: '', tools: [], error, unsent: true },
              ]
            }
            return jsonResponse(status, refusal)
          })
        }
        stored = [...stored, { id: stored.length + 1, role: 'user', content: body.text, tools: [], error: null }]
        const reply = nextReply ?? controlledStream()
        if (!nextReply) {
          // Réponse immédiate, stockée comme le ferait le serveur.
          stored = [...stored, { id: stored.length + 1, role: 'assistant', content: 'Réponse', tools: [], error: null }]
          reply.push(sse([{ type: 'delta', text: 'Réponse' }, { type: 'message', text: 'Réponse' }, { type: 'done' }]))
          reply.close()
        }
        return Promise.resolve(new Response(reply.body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
      }
      return jsonResponse(200, {})
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function ObjectScreen() {
  useCompanionSelection({ type: 'application', key: 'CRM' })
  return <p>fiche CRM</p>
}

function setup(path = '/', onCommit?: () => void) {
  render(
    <Profiler id="volet" onRender={() => onCommit?.()}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[path]}>
          <CompanionProvider email="ana@example.org">
            <CompanionToggle />
            <CompanionDock>
              <div className="page">
                <nav>
                  <Link to="/a">écran A</Link> <Link to="/b">écran B</Link> <Link to="/c">écran C</Link>
                  <Link to="/objet">fiche</Link>
                </nav>
                <Routes>
                  <Route path="/objet" element={<ObjectScreen />} />
                  <Route path="*" element={<p>écran</p>} />
                </Routes>
              </div>
            </CompanionDock>
          </CompanionProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </Profiler>,
  )
}

async function openPanel() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Compagnon' }))
  return { user, panel: await screen.findByRole('complementary', { name: 'GitHub Copilot' }) }
}

describe('Volet du compagnon', () => {
  it('sans compagnon accepté, le bouton n’apparaît pas', async () => {
    companions = []
    setup()
    await screen.findByText('écran')
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/companions', expect.anything()))
    expect(screen.queryByRole('button', { name: 'Compagnon' })).not.toBeInTheDocument()
  })

  it('compte non relié : le volet invite à le relier', async () => {
    companions = [{ id: 'github-copilot', label: 'GitHub Copilot', linked: false, max_chars: 20 }]
    setup()
    const { panel } = await openPanel()
    expect(within(panel).getByRole('link', { name: 'Relier mon compte' })).toHaveAttribute('href', '/agent-connections')
  })

  it('la réponse continue pendant qu’on navigue vers trois écrans, puis reste affichée', async () => {
    setup('/depart')
    const { user, panel } = await openPanel()
    nextReply = controlledStream()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'bonjour{Enter}')
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je ' }])))
    expect(await within(panel).findByText('Je')).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'écran A' }))
    await user.click(screen.getByRole('link', { name: 'écran B' }))
    await user.click(screen.getByRole('link', { name: 'écran C' }))
    act(() => nextReply!.push(sse([{ type: 'tool_start', tool: 'ossie-list_spaces', tool_call_id: 'c1' }])))
    act(() => nextReply!.push(sse([{ type: 'tool_end', tool_call_id: 'c1', success: true }])))
    stored = [
      ...stored,
      { id: 2, role: 'assistant', content: 'Je réponds en entier.', tools: [{ tool: 'ossie-list_spaces', success: true }], error: null },
    ]
    act(() => {
      nextReply!.push(sse([{ type: 'message', text: 'Je réponds en entier.' }, { type: 'done' }]))
      nextReply!.close()
    })
    expect(await within(panel).findByText('Je réponds en entier.')).toBeInTheDocument()
    expect(within(panel).getByText('ossie-list_spaces')).toBeInTheDocument()
    expect(posts[0]?.body.context).toEqual({ screen: '/depart' })
  })

  it('le fil descend dès l’envoi, sans attendre la réponse', async () => {
    // Gael, 07/12/2026 : le message envoyé restait caché jusqu'à la réponse.
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    setup()
    const { user, panel } = await openPanel()
    await waitFor(() => expect(within(panel).queryByText('Chargement…')).toBeNull())
    nextReply = controlledStream()
    scroll.mockClear()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'bonjour{Enter}')
    expect(await within(panel).findByText('bonjour')).toBeInTheDocument()
    // Aucun fragment de réponse reçu : le fil est déjà descendu sur le message envoyé.
    await waitFor(() => expect(scroll).toHaveBeenCalled())
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
  })

  it('le contexte porte l’écran et l’objet sélectionné', async () => {
    setup('/objet')
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'décris-le{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]!.body).toEqual({
      text: 'décris-le',
      context: { screen: '/objet', object: { type: 'application', key: 'CRM' } },
      // Reprise après coupure (08/12/2026) : le navigateur reconnaît son tour.
      client_turn_id: expect.any(String),
    })
  })

  it('message vide : envoi impossible ; trop long : limite affichée, envoi impossible', async () => {
    setup()
    const { user, panel } = await openPanel()
    const send = within(panel).getByRole('button', { name: 'Envoyer' })
    expect(send).toBeDisabled()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'x'.repeat(21))
    expect(within(panel).getByText('Message trop long : 20 caractères au plus.')).toBeInTheDocument()
    expect(send).toBeDisabled()
  })

  it('refus du serveur : message d’erreur, saisie de nouveau possible', async () => {
    // Un refus qui ne s'écrit pas dans la conversation (droit manquant, second tour du
    // ticket b44dd67c) : l'alerte, et le texte rendu à la saisie.
    refuse = { status: 403, body: { error: 'companion_not_accepted', error_args: {} } }
    setup()
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'bonjour{Enter}')
    expect(await within(panel).findByText(/n’est pas accepté sur l’application/)).toBeInTheDocument()
    refuse = null
    // Le texte refusé revient dans la saisie (ticket 86fb1727) : on le remplace.
    await user.clear(within(panel).getByLabelText('Message au compagnon'))
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'encore{Enter}')
    expect(await within(panel).findByText('Réponse')).toBeInTheDocument()
  })

  it('nouvelle conversation : annuler ne change rien, confirmer vide', async () => {
    stored = [{ id: 1, role: 'user', content: 'ancien message', tools: [], error: null }]
    setup()
    const { user, panel } = await openPanel()
    expect(await within(panel).findByText('ancien message')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annuler' }))
    expect(within(panel).getByText('ancien message')).toBeInTheDocument()

    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Effacer' }))
    await waitFor(() => expect(within(panel).queryByText('ancien message')).not.toBeInTheDocument())
  })

  it('écriture demandée : confirmation affichée, acceptée, puis marquée', async () => {
    setup()
    const { user, panel } = await openPanel()
    nextReply = controlledStream()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'résous le conflit{Enter}')
    act(() =>
      nextReply!.push(
        sse([
          { type: 'tool_start', tool: 'ossie-resolve_merge', tool_call_id: 'c1' },
          { type: 'confirm', tool: 'resolve_merge', tool_call_id: 'c1', arguments: { path: 'a.yaml' }, destructive: true },
        ]),
      ),
    )
    const card = await within(panel).findByRole('group', { name: 'Le compagnon demande à modifier' })
    expect(within(card).getByText('Résoudre un conflit du brouillon')).toBeInTheDocument()
    expect(within(card).getByText('a.yaml')).toBeInTheDocument()
    expect(within(card).getByText('Destructif')).toBeInTheDocument()
    await user.click(within(card).getByRole('button', { name: 'Accepter' }))
    await waitFor(() => expect(posts.find((p) => p.path.includes('/confirmations/c1'))?.body).toEqual({ accepted: true }))
    act(() => nextReply!.push(sse([{ type: 'confirmed', tool_call_id: 'c1', success: true }])))
    expect(await within(card).findByText('✓ Acceptée')).toBeInTheDocument()
    act(() => {
      nextReply!.push(sse([{ type: 'tool_end', tool_call_id: 'c1', success: true }, { type: 'done' }]))
      nextReply!.close()
    })
  })

  it('demande en attente : volet fermé, le bouton la signale ; rouvert, elle est toujours là', async () => {
    setup()
    const { user, panel } = await openPanel()
    nextReply = controlledStream()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'modifie{Enter}')
    act(() => nextReply!.push(sse([{ type: 'confirm', tool: 'auto_merge', tool_call_id: 'c9', arguments: {} }])))
    await within(panel).findByRole('group', { name: 'Le compagnon demande à modifier' })
    await user.click(within(panel).getByRole('button', { name: 'Fermer le volet' }))
    expect(screen.getByLabelText('Une modification attend votre accord')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Compagnon/ }))
    expect(within(panel).getByRole('group', { name: 'Le compagnon demande à modifier' })).toBeInTheDocument()
    expect(posts.some((p) => p.path.includes('/confirmations/'))).toBe(false)
  })

  it('l’état ouvert est retenu pour l’utilisateur', async () => {
    setup()
    await openPanel()
    expect(JSON.parse(localStorage.getItem('ossie.companion.ana@example.org') ?? '{}')).toMatchObject({ open: true })
  })
})

describe('Volet du compagnon : accueil et fichiers joints (07/12/2026)', () => {
  it('conversation vide : une question pour démarrer remplit la saisie sans l’envoyer', async () => {
    setup()
    const { user, panel } = await openPanel()
    expect(await within(panel).findByText('Bonjour ! Comment puis-je vous aider ?')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Explique-moi ce que montre cet écran.' }))
    expect(within(panel).getByLabelText('Message au compagnon')).toHaveValue('Explique-moi ce que montre cet écran.')
    expect(posts).toHaveLength(0)
  })

  it('un fichier texte joint part avec le message, puis la saisie se vide', async () => {
    setup()
    const { user, panel } = await openPanel()
    const file = new File(['id;nom\n1;Ana'], 'clients.csv', { type: 'text/csv' })
    await user.upload(within(panel).getByTestId('companion-file-input'), file)
    const files = await within(panel).findByRole('list', { name: 'Fichiers joints' })
    expect(within(files).getByText('clients.csv')).toBeInTheDocument()
    // Un message peut n'être que des fichiers.
    await user.click(within(panel).getByRole('button', { name: 'Envoyer' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]!.body.attachments).toEqual([{ name: 'clients.csv', content: 'id;nom\n1;Ana' }])
    await waitFor(() => expect(within(panel).queryByRole('button', { name: 'Retirer clients.csv' })).not.toBeInTheDocument())
  })

  it('une présentation .pptx part en base64 (lue par le serveur) ; un .ppt est refusé (08/12/2026)', async () => {
    setup()
    const { user, panel } = await openPanel()
    const input = within(panel).getByTestId('companion-file-input')
    await user.upload(input, new File(['ancien'], 'vieux.ppt'))
    expect(
      await within(panel).findByText('« vieux.ppt » n’a pas été joint : l’ancien format .ppt n’est pas lu. Enregistrez la présentation en .pptx.'),
    ).toBeInTheDocument()
    await user.upload(input, new File(['PK\u0003\u0004'], 'revue.pptx'))
    const files = await within(panel).findByRole('list', { name: 'Fichiers joints' })
    expect(within(files).getByText('présentation, lue par le serveur')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Envoyer' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]!.body.attachments).toEqual([{ name: 'revue.pptx', content: btoa('PK\u0003\u0004'), encoding: 'base64' }])
  })

  it('un fichier se retire avant l’envoi', async () => {
    setup()
    const { user, panel } = await openPanel()
    await user.upload(within(panel).getByTestId('companion-file-input'), new File(['a'], 'a.txt'))
    await user.click(await within(panel).findByRole('button', { name: 'Retirer a.txt' }))
    expect(within(panel).queryByText('a.txt')).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Envoyer' })).toBeDisabled()
  })

  it('refuse un binaire, un dépassement de taille et un fichier de trop, avec un message', async () => {
    setup()
    const { user, panel } = await openPanel()
    const input = within(panel).getByTestId('companion-file-input')
    await user.upload(input, new File(['PNG\u0000'], 'image.png'))
    expect(await within(panel).findByText('« image.png » n’a pas été joint : ce n’est pas un fichier texte.')).toBeInTheDocument()
    await user.upload(input, new File(['x'.repeat(3000)], 'gros.txt'))
    expect(await within(panel).findByText(/« gros\.txt » n’a pas été joint : les fichiers dépasseraient 2 Ko/)).toBeInTheDocument()
    await user.upload(input, [new File(['a'], 'a.txt'), new File(['b'], 'b.txt'), new File(['c'], 'c.txt')])
    expect(await within(panel).findByText('Vous pouvez joindre 2 fichiers au plus par message.')).toBeInTheDocument()
    const files = within(panel).getByRole('list', { name: 'Fichiers joints' })
    expect(within(files).getAllByRole('listitem')).toHaveLength(2)
  })

  it('la conversation relue montre les fichiers joints d’un message', async () => {
    stored = [
      { id: 1, role: 'user', content: 'résume', tools: [], error: null, attachments: [{ name: 'a.csv', size: 3 }] } as Stored,
    ]
    setup()
    const { panel } = await openPanel()
    expect(await within(panel).findByText('a.csv')).toBeInTheDocument()
    expect(within(panel).getByText('3 o')).toBeInTheDocument()
  })
})

describe('Volet du compagnon : actions d’un message (08/12/2026)', () => {
  it('un message de la personne se copie, se reprend dans la saisie et se renvoie', async () => {
    stored = [
      { id: 1, role: 'user', content: 'oui je confirme', tools: [], error: null },
      { id: 2, role: 'assistant', content: 'Fait.', tools: [], error: null },
    ]
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('oui je confirme')
    // Copier : sur les deux messages.
    expect(within(panel).getAllByRole('button', { name: 'copier' })).toHaveLength(2)
    await user.click(within(panel).getByRole('button', { name: 'Modifier (reprendre dans la saisie)' }))
    expect(within(panel).getByLabelText('Message au compagnon')).toHaveValue('oui je confirme')
    expect(posts).toHaveLength(0)
    await user.click(within(panel).getByRole('button', { name: 'Renvoyer ce message' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]!.body.text).toBe('oui je confirme')
  })
})

describe('Volet du compagnon : envoi refusé, la saisie est rendue (ticket 86fb1727)', () => {
  const input = (panel: HTMLElement) => within(panel).getByLabelText('Message au compagnon')

  // Les refus qui ne s'écrivent pas dans la conversation (limite confirmée par Gael au
  // second tour du ticket b44dd67c) : ceux du message lui-même et ceux d'un droit (403).
  const NOT_ACCEPTED = { error: 'companion_not_accepted', error_args: {} }
  const NOT_ACCEPTED_TEXT = 'Ce compagnon n’est pas accepté sur l’application ; un administrateur peut l’accepter.'

  it.each([
    [403, NOT_ACCEPTED, NOT_ACCEPTED_TEXT],
    [
      400,
      { error: 'invalid_request', error_args: { fields: ['companion_message_too_long'] } },
      'Le message dépasse la limite de 20 000 caractères.',
    ],
  ])('refus %i : le texte envoyé revient tel quel dans la saisie, avec l’alerte', async (status, body, message) => {
    refuse = { status, body }
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'bonjour  !{Enter}')
    expect(await within(panel).findByText(message)).toBeInTheDocument()
    await waitFor(() => expect(input(panel)).toHaveValue('bonjour  !'))
  })

  it('refus sur un fichier : texte et fichiers rendus ; retirer le fautif puis renvoyer fonctionne', async () => {
    refuse = { status: 400, body: { error: 'invalid_request', error_args: {} } }
    setup()
    const { user, panel } = await openPanel()
    await user.upload(within(panel).getByTestId('companion-file-input'), [
      new File(['PK\u0003\u0004'], 'revue.pptx'),
      new File(['a;b'], 'notes.csv'),
    ])
    await within(panel).findByRole('button', { name: 'Retirer notes.csv' })
    await user.type(input(panel), 'résume{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    await waitFor(() => expect(input(panel)).toHaveValue('résume'))
    const files = within(panel).getByRole('list', { name: 'Fichiers joints' })
    expect(within(files).getByText('revue.pptx')).toBeInTheDocument()
    expect(within(files).getByText('notes.csv')).toBeInTheDocument()
    refuse = null
    await user.click(within(panel).getByRole('button', { name: 'Retirer revue.pptx' }))
    await user.click(within(panel).getByRole('button', { name: 'Envoyer' }))
    await waitFor(() => expect(posts).toHaveLength(2))
    expect(posts[1]!.body.text).toBe('résume')
    expect(posts[1]!.body.attachments).toEqual([{ name: 'notes.csv', content: 'a;b' }])
  })

  it('texte tapé pendant l’attente : le texte refusé est placé avant, rien n’est écrasé', async () => {
    let release: () => void = () => {}
    refuseGate = new Promise((resolve) => {
      release = resolve
    })
    refuse = { status: 403, body: NOT_ACCEPTED }
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'premier{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    await user.type(input(panel), 'second')
    await act(async () => release())
    expect(await within(panel).findByText(NOT_ACCEPTED_TEXT)).toBeInTheDocument()
    await waitFor(() => expect(input(panel)).toHaveValue('premier\n\nsecond'))
  })

  it('envoi accepté dont la réponse porte une erreur : la saisie reste vide', async () => {
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'bonjour{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(input(panel)).toHaveValue('')
    act(() => {
      nextReply!.push(sse([{ type: 'error', code: 'companion_turn_failed' }, { type: 'done' }]))
      nextReply!.close()
    })
    await waitFor(() => expect(within(panel).getByText('Prêt')).toBeInTheDocument())
    expect(input(panel)).toHaveValue('')
  })

  it('« Renvoyer » refusé : la saisie en cours n’est pas touchée', async () => {
    stored = [{ id: 1, role: 'user', content: 'ancien', tools: [], error: null }]
    refuse = { status: 403, body: NOT_ACCEPTED }
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ancien')
    await user.type(input(panel), 'brouillon')
    await user.click(within(panel).getByRole('button', { name: 'Renvoyer ce message' }))
    expect(await within(panel).findByText(NOT_ACCEPTED_TEXT)).toBeInTheDocument()
    expect(input(panel)).toHaveValue('brouillon')
  })
})

describe('Volet du compagnon : refus écrit dans la conversation (ticket b44dd67c, second tour)', () => {
  const input = (panel: HTMLElement) => within(panel).getByLabelText('Message au compagnon')
  // Montré dans le fil, où l'erreur stockée n'a pas ses paramètres : le texte n'en a pas.
  const QUEUE_FULL_TEXT =
    'La file d’attente du compagnon était pleine : ce message n’a pas été envoyé. Attendez sa réponse avant d’en envoyer un autre.'

  it.each([
    [409, { error: 'companion_queue_full', error_args: { max: 3, stored: true } }, QUEUE_FULL_TEXT],
    [
      502,
      { error: 'companion_provider_unavailable', error_args: { stored: true } },
      'Le service du compagnon ne répond pas ; réessayez dans un moment.',
    ],
  ])('refus %i : le fil montre le message et son erreur, la saisie se vide, aucune alerte', async (status, body, message) => {
    refuse = { status, body }
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'bonjour{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(await within(panel).findByText(message)).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getAllByText('bonjour')).toHaveLength(1))
    expect(input(panel)).toHaveValue('')
    expect(within(panel).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('texte tapé pendant l’attente : il reste tel quel, le message refusé est dans le fil', async () => {
    let release: () => void = () => {}
    refuseGate = new Promise((resolve) => {
      release = resolve
    })
    refuse = { status: 409, body: { error: 'companion_queue_full', error_args: { max: 3, stored: true } } }
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'premier{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    await user.type(input(panel), 'second')
    await act(async () => release())
    expect(await within(panel).findByText(QUEUE_FULL_TEXT)).toBeInTheDocument()
    expect(input(panel)).toHaveValue('second')
  })

  it('file pleine pendant un tour : le message du tour en cours reste affiché une seule fois', async () => {
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'un{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je réponds' }])))
    expect(await within(panel).findByText('Je réponds')).toBeInTheDocument()
    // Le refus « file pleine » est rangé pendant le tour, après son message et avant sa
    // réponse : la conversation relue ne doit pas faire réapparaître « un ».
    refuse = { status: 409, body: { error: 'companion_queue_full', error_args: { max: 3, stored: true } } }
    await user.type(input(panel), 'cinq{Enter}')
    expect(await within(panel).findByText(QUEUE_FULL_TEXT)).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getAllByText('cinq')).toHaveLength(1))
    expect(within(panel).getAllByText('un')).toHaveLength(1)
    // Troisième tour (Gael, 11/12/2026) : une réponse suit toujours sa question. La réponse
    // en cours s'affiche juste après « un », le refus après elle.
    expect(inOrder(panel, ['un', 'Je réponds', 'cinq', QUEUE_FULL_TEXT])).toBe(true)
    // Le tour finit. Le serveur range sa réponse juste après sa question.
    refuse = null
    const [question, ...refused] = stored
    stored = [
      question!,
      { id: stored.length + 1, role: 'assistant', content: 'Je réponds, fini', tools: [], error: null },
      ...refused,
    ]
    act(() => {
      nextReply!.push(sse([{ type: 'message', text: 'Je réponds, fini' }, { type: 'done' }]))
      nextReply!.close()
    })
    expect(await within(panel).findByText('Je réponds, fini')).toBeInTheDocument()
    expect(within(panel).getAllByText('un')).toHaveLength(1)
    expect(inOrder(panel, ['un', 'Je réponds, fini', 'cinq', QUEUE_FULL_TEXT])).toBe(true)
    expect(within(panel).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('page rouverte pendant un tour, refus déjà rangé : la réponse en cours suit sa question', async () => {
    stored = [
      { id: 1, role: 'user', content: 'question en cours', tools: [], error: null },
      { id: 2, role: 'user', content: 'refusé', tools: [], error: null, unsent: true },
      { id: 3, role: 'assistant', content: '', tools: [], error: 'companion_queue_full', unsent: true },
    ]
    turnState = { state: 'running', turn_id: 't1', client_turn_id: 'c1', text: 'question en cours', events: 1 }
    turnStream = controlledStream()
    setup()
    const { panel } = await openPanel()
    act(() => turnStream!.push(sse([{ type: 'delta', text: 'Je réponds', seq: 0 }])))
    expect(await within(panel).findByText('Je réponds')).toBeInTheDocument()
    expect(within(panel).getAllByText('question en cours')).toHaveLength(1)
    expect(inOrder(panel, ['question en cours', 'Je réponds', 'refusé', QUEUE_FULL_TEXT])).toBe(true)
  })
})

/** Les textes apparaissent-ils dans cet ordre dans le volet ? */
function inOrder(panel: HTMLElement, texts: string[]): boolean {
  const nodes = texts.map((text) => within(panel).getByText(text))
  return nodes.every((node, i) => i === 0 || Boolean(nodes[i - 1]!.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING))
}

describe('Volet du compagnon : la fin d’un tour sans saut du fil (ticket 54859478)', () => {
  // Chaque rendu validé est relevé : à aucun moment la question ou la réponse ne paraît
  // deux fois, ni la réponse ne manque, pendant le passage de la réponse en cours à la
  // conversation relue.
  const seen: { question: number; answer: number }[] = []
  const record = () => {
    const panel = document.querySelector('[aria-label="GitHub Copilot"]')
    if (!panel) return
    const count = (text: string) =>
      Array.from(panel.querySelectorAll('*')).filter(
        (el) => el.children.length === 0 && el.textContent?.trim() === text,
      ).length
    seen.push({ question: count('ma question'), answer: count('Je réponds') })
  }
  const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  const conversationReads = () =>
    vi.mocked(fetch).mock.calls.filter(([path, init]) => String(path).endsWith('/conversation') && !init?.method).length

  beforeEach(() => {
    seen.length = 0
    // TanStack prévient les écrans d'une conversation relue dans une tâche à part : on
    // l'éloigne de la fin de l'attente, comme dans un navigateur chargé. Le fil doit rester
    // stable quel que soit l'ordre des deux mises à jour.
    notifyManager.setScheduler((callback) => setTimeout(callback, 10))
  })
  afterEach(() => notifyManager.setScheduler((callback) => setTimeout(callback, 0)))

  it('tour envoyé depuis le volet : jamais deux bulles, jamais un rendu sans la réponse', async () => {
    nextReply = controlledStream()
    setup('/', record)
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'ma question{Enter}')
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je réponds' }])))
    await within(panel).findByText('Je réponds')
    // Le serveur range la réponse à la fin du tour.
    stored = [...stored, { id: stored.length + 1, role: 'assistant', content: 'Je réponds', tools: [], error: null }]
    seen.length = 0
    const before = conversationReads()
    act(() => {
      nextReply!.push(sse([{ type: 'message', text: 'Je réponds' }, { type: 'done' }]))
      nextReply!.close()
    })
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await settle()
    expect(seen.length).toBeGreaterThan(0)
    expect(seen.filter((s) => s.question !== 1 || s.answer !== 1)).toEqual([])
    expect(within(panel).getAllByText('ma question')).toHaveLength(1)
    expect(within(panel).getAllByText('Je réponds')).toHaveLength(1)
  })

  it('tour repris à l’ouverture de la page : même chose', async () => {
    stored = [{ id: 1, role: 'user', content: 'ma question', tools: [], error: null }]
    turnState = { state: 'running', turn_id: 't1', client_turn_id: 'c1', text: 'ma question', events: 1 }
    turnStream = controlledStream()
    setup('/', record)
    const { panel } = await openPanel()
    act(() => turnStream!.push(sse([{ type: 'delta', text: 'Je réponds', seq: 0 }])))
    await within(panel).findByText('Je réponds')
    stored = [...stored, { id: 2, role: 'assistant', content: 'Je réponds', tools: [], error: null }]
    seen.length = 0
    const before = conversationReads()
    act(() => {
      turnStream!.push(sse([{ type: 'done', seq: 1 }]))
      turnStream!.close()
    })
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await settle()
    expect(seen.length).toBeGreaterThan(0)
    expect(seen.filter((s) => s.question !== 1 || s.answer !== 1)).toEqual([])
  })

  it('relecture de la conversation en échec à la fin du tour : la réponse en cours reste affichée', async () => {
    nextReply = controlledStream()
    setup('/', record)
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'ma question{Enter}')
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je réponds' }])))
    await within(panel).findByText('Je réponds')
    conversationFails = true
    seen.length = 0
    const before = conversationReads()
    act(() => {
      nextReply!.push(sse([{ type: 'message', text: 'Je réponds' }, { type: 'done' }]))
      nextReply!.close()
    })
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await settle()
    expect(seen.filter((s) => s.answer !== 1)).toEqual([])
    expect(within(panel).getByText('Je réponds')).toBeInTheDocument()
    expect(within(panel).getAllByText('ma question')).toHaveLength(1)
    // La relecture suivante qui réussit remplace la réponse en cours par la conversation.
    conversationFails = false
    stored = [...stored, { id: stored.length + 1, role: 'assistant', content: 'Je réponds', tools: [], error: null }]
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await settle()
    focusManager.setFocused(undefined)
    expect(within(panel).getAllByText('Je réponds')).toHaveLength(1)
    expect(within(panel).getAllByText('ma question')).toHaveLength(1)
  })
})

describe('Volet du compagnon : le message du tour en cours affiché une seule fois (ticket 84a2fc7b)', () => {
  // Ce que fait TanStack au retour sur l'onglet : la conversation est relue.
  const refocus = () =>
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
  const conversationReads = () =>
    vi.mocked(fetch).mock.calls.filter(([path, init]) => String(path).endsWith('/conversation') && !init?.method).length

  afterEach(() => focusManager.setFocused(undefined))

  it('page rouverte pendant un tour : une seule bulle pour le message et ses fichiers, puis la réponse', async () => {
    stored = [
      { id: 1, role: 'user', content: 'question en cours', tools: [], error: null, attachments: [{ name: 'a.csv', size: 3 }] } as Stored,
    ]
    turnState = {
      state: 'running',
      turn_id: 't1',
      client_turn_id: 'c1',
      text: 'question en cours',
      attachments: [{ name: 'a.csv', size: 3 }],
      events: 1,
    }
    turnStream = controlledStream()
    setup()
    const { panel } = await openPanel()
    act(() => turnStream!.push(sse([{ type: 'delta', text: 'Je réponds', seq: 0 }])))
    expect(await within(panel).findByText('Je réponds')).toBeInTheDocument()
    expect(within(panel).getAllByText('question en cours')).toHaveLength(1)
    expect(within(panel).getAllByText('a.csv')).toHaveLength(1)
    act(() => {
      turnStream!.push(sse([{ type: 'done', seq: 1 }]))
      turnStream!.close()
    })
  })

  it('conversation relue pendant le tour (retour sur l’onglet) : une seule bulle, avant comme après', async () => {
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'ma question{Enter}')
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je réponds' }])))
    await within(panel).findByText('Je réponds')
    expect(within(panel).getAllByText('ma question')).toHaveLength(1)
    const before = conversationReads()
    refocus()
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(within(panel).getAllByText('ma question')).toHaveLength(1)
    expect(within(panel).getByText('Je réponds')).toBeInTheDocument()
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
  })

  it('deux messages au même texte (« ok », réponse, « ok ») : deux bulles, la seconde suivie de la réponse en cours', async () => {
    stored = [
      { id: 1, role: 'user', content: 'ok', tools: [], error: null },
      { id: 2, role: 'assistant', content: 'Bien noté.', tools: [], error: null },
    ]
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('Bien noté.')
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'ok{Enter}')
    act(() => nextReply!.push(sse([{ type: 'delta', text: 'Je réponds' }])))
    await within(panel).findByText('Je réponds')
    expect(within(panel).getAllByText('ok')).toHaveLength(2)
    const before = conversationReads()
    refocus()
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(within(panel).getAllByText('ok')).toHaveLength(2)
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
  })

  it('tour précédent resté sans réponse, même texte renvoyé : le nouveau message n’est pas masqué', async () => {
    stored = [{ id: 1, role: 'user', content: 'ok', tools: [], error: null }]
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ok')
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'ok{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(within(panel).getAllByText('ok')).toHaveLength(2)
    const before = conversationReads()
    refocus()
    await waitFor(() => expect(conversationReads()).toBeGreaterThan(before))
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(within(panel).getAllByText('ok')).toHaveLength(2)
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
  })
})

describe('Volet du compagnon : Entrée pendant une composition (IME) n’envoie pas (ticket 223f2395)', () => {
  const input = (panel: HTMLElement) => within(panel).getByLabelText('Message au compagnon')

  it.each([
    ['composition en cours (Chrome, Edge)', { key: 'Enter', keyCode: 229, isComposing: true }],
    ['validation de composition sous Safari (code 229, isComposing faux)', { key: 'Enter', keyCode: 229 }],
  ])('%s : rien n’est envoyé, la saisie reste', async (_name, keyEvent) => {
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), 'にほんご')
    const allowed = fireEvent.keyDown(input(panel), keyEvent)
    // L'action par défaut (valider la proposition) n'est pas empêchée.
    expect(allowed).toBe(true)
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(posts).toHaveLength(0)
    expect(input(panel)).toHaveValue('にほんご')
  })

  it('après la composition, l’Entrée suivante envoie le message complet, une seule fois', async () => {
    setup()
    const { user, panel } = await openPanel()
    await user.type(input(panel), '日本語')
    fireEvent.keyDown(input(panel), { key: 'Enter', keyCode: 229, isComposing: true })
    await user.type(input(panel), 'です{Enter}')
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]!.body.text).toBe('日本語です')
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(posts).toHaveLength(1)
  })
})

describe('Volet du compagnon : « Nouvelle conversation » pendant un tour, et son échec (ticket 81da3cb6)', () => {
  const OLD: Stored = { id: 1, role: 'user', content: 'ancien message', tools: [], error: null }
  const confirmButton = () => within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Effacer' })
  const deletes = () =>
    vi.mocked(fetch).mock.calls.filter(([path, init]) => String(path).endsWith('/conversation') && init?.method === 'DELETE')

  it('confirmation ouverte puis envoi : impossible de vider pendant le tour, raison affichée ; possible ensuite', async () => {
    stored = [OLD]
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ancien message')
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'question{Enter}')
    await waitFor(() => expect(confirmButton()).toBeDisabled())
    expect(within(screen.getByRole('alertdialog')).getByText(/Attendez la fin de la réponse/)).toBeInTheDocument()
    await user.click(confirmButton())
    expect(deletes()).toHaveLength(0)
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
    await waitFor(() => expect(confirmButton()).toBeEnabled())
    await user.click(confirmButton())
    await waitFor(() => expect(deletes()).toHaveLength(1))
    await waitFor(() => expect(within(panel).queryByText('ancien message')).not.toBeInTheDocument())
  })

  it('tour lancé par « Renvoyer » : la confirmation ouverte est désactivée aussi', async () => {
    stored = [OLD]
    nextReply = controlledStream()
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ancien message')
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.click(within(panel).getByRole('button', { name: 'Renvoyer ce message' }))
    await waitFor(() => expect(confirmButton()).toBeDisabled())
    act(() => {
      nextReply!.push(sse([{ type: 'done' }]))
      nextReply!.close()
    })
  })

  it('remise à zéro refusée : erreur affichée, on peut réessayer ou annuler', async () => {
    stored = [OLD]
    resetFails = true
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ancien message')
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.click(confirmButton())
    const dialog = screen.getByRole('alertdialog')
    expect(await within(dialog).findByRole('alert')).toBeInTheDocument()
    expect(within(panel).getByText('ancien message')).toBeInTheDocument()
    resetFails = false
    await user.click(confirmButton())
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    await waitFor(() => expect(within(panel).queryByText('ancien message')).not.toBeInTheDocument())
  })

  it('« Annuler » après un échec : le bandeau se ferme, l’erreur ne revient pas à la réouverture', async () => {
    stored = [OLD]
    resetFails = true
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('ancien message')
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    await user.click(confirmButton())
    expect(await within(screen.getByRole('alertdialog')).findByRole('alert')).toBeInTheDocument()
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Nouvelle conversation' }))
    expect(within(screen.getByRole('alertdialog')).queryByRole('alert')).not.toBeInTheDocument()
  })
})

describe('Volet du compagnon : pastille « aller en bas » (Gael, 13/12/2026)', () => {
  /** Donne au fil une géométrie (jsdom n'en calcule pas) puis le fait défiler. */
  function scrollThread(thread: HTMLElement, scrollTop: number) {
    Object.defineProperty(thread, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(thread, 'clientHeight', { configurable: true, value: 300 })
    thread.scrollTop = scrollTop
    fireEvent.scroll(thread)
  }

  it('remonté dans le fil : la pastille paraît ; en bas : elle disparaît ; un clic ramène en bas', async () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    stored = [{ id: 1, role: 'user', content: 'bonjour', tools: [], error: null } as Stored]
    setup()
    const { user, panel } = await openPanel()
    await within(panel).findByText('bonjour')
    const thread = panel.querySelector('.companion-messages') as HTMLElement
    const button = () => within(panel).queryByRole('button', { name: 'Aller en bas de la conversation' })
    expect(button()).toBeNull()
    // Remonté de 400 pixels : la pastille.
    scrollThread(thread, 300)
    expect(button()).toBeInTheDocument()
    scroll.mockClear()
    await user.click(button()!)
    expect(scroll).toHaveBeenCalledWith({ block: 'end', behavior: 'smooth' })
    // Revenu en bas (à quelques pixels près) : plus de pastille.
    scrollThread(thread, 690)
    expect(button()).toBeNull()
  })
})
