import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { CompanionDock } from './CompanionDock'
import { CompanionProvider, useCompanionSelection } from './CompanionProvider'
import { CompanionToggle } from './CompanionToggle'

// Ticket 39c6c26c : le volet de conversation avec le compagnon, hors du routeur.

type Stored = { id: number; role: 'user' | 'assistant'; content: string; tools: unknown[]; error: null }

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
  posts.length = 0
  localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (path === '/api/companions') return jsonResponse(200, companions)
      if (path.endsWith('/conversation') && method === 'GET') return jsonResponse(200, { messages: stored })
      if (path.endsWith('/conversation') && method === 'DELETE') {
        stored = []
        return jsonResponse(204, null)
      }
      if (path.includes('/confirmations/')) {
        posts.push({ path, body: JSON.parse(String(init!.body)) })
        return jsonResponse(204, null)
      }
      if (path.endsWith('/messages')) {
        const body = JSON.parse(String(init!.body))
        posts.push({ path, body })
        if (refuse) return jsonResponse(refuse.status, refuse.body)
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

function setup(path = '/') {
  render(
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
    </QueryClientProvider>,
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
    refuse = { status: 502, body: { error: 'companion_provider_unavailable', error_args: {} } }
    setup()
    const { user, panel } = await openPanel()
    await user.type(within(panel).getByLabelText('Message au compagnon'), 'bonjour{Enter}')
    expect(await within(panel).findByText(/ne répond pas/)).toBeInTheDocument()
    refuse = null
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
