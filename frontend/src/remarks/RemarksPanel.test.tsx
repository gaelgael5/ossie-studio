import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RemarkDetail, RemarkMessage, RemarkPerson } from '../apiClient'
import { RemarksPanel } from './RemarksPanel'
import { type RemarkTarget, RemarksProvider, useRemarkTarget, useRemarks } from './RemarksProvider'

// Onglet « Remarques » du volet droit (epic « Remarques », ticket 1) : liste, création
// (cible, visibilité, destinataires proposés et ajoutés), conversation et réponse.

vi.mock('../workspace', () => ({ useOptionalWorkspace: () => ({ spaceId: 's1' }) }))

// Le volet du compagnon, pour les seuls tests de la garde (fermeture du volet) : ailleurs,
// pas de volet (null), comme avant.
const dock = vi.hoisted(() => ({ current: null as null | { setOpen: (open: boolean) => void; showTab: () => void } }))
vi.mock('../companion/CompanionProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../companion/CompanionProvider')>()),
  useCompanion: () => dock.current,
}))

const PATH = 'cartographie/objets/livre/liv-1.yaml'
const TARGET: RemarkTarget = {
  spaceId: 's1',
  branchId: 'b1',
  path: PATH,
  title: 'Un livre',
  properties: [
    { path: 'nom', label: 'Nom' },
    { path: 'proprietes.editeur', label: 'Éditeur' },
  ],
}
const BOB: RemarkPerson = { id: 'u-bob', label: 'Bob', email: 'bob@example.org' }
const CYD: RemarkPerson = { id: 'u-cyd', label: 'Cyd', email: 'cyd@example.org' }
const ZOE: RemarkPerson = { id: 'u-zoe', label: 'Zoé', email: 'zoe@example.org' }

function remark(patch: Partial<RemarkDetail> = {}): RemarkDetail {
  return {
    id: 'r1',
    space_id: 's1',
    path: PATH,
    property_path: 'proprietes.editeur',
    visibility: 'private',
    author: { id: 'u-ana', label: 'Ana' },
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    orphaned_at: null,
    resolved_by: null,
    can_resolve: true,
    recipients: [BOB],
    message_count: 1,
    text: 'Le bon éditeur ?',
    messages: [
      {
        id: 'm1',
        author: { id: 'u-ana', label: 'Ana' },
        by_agent: false,
        agent_label: null,
        kind: 'message',
        body: 'Le bon éditeur ?',
        created_at: '2026-12-21T10:00:00+00:00',
      },
    ],
    ...patch,
  }
}

type Call = { url: string; method: string; body: unknown }

function setup({
  published = true,
  caps = ['remarks:use'],
  replies = [],
}: { published?: boolean; caps?: string[]; replies?: RemarkMessage[] } = {}) {
  const calls: Call[] = []
  let stored: RemarkDetail[] = [remark({ messages: [...remark().messages, ...replies] })]
  const reply = (body: unknown, status = 200) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      if (url === '/api/session') return reply({ authenticated: true, bootstrap_required: false, user: null, capabilities: [] })
      if (url === '/api/spaces/s1/me') return reply({ capabilities: caps })
      if (url.startsWith('/api/spaces/s1/remarks/target')) return reply({ published, recipients: published ? [BOB, CYD] : [] })
      if (url.startsWith('/api/spaces/s1/remarks/people')) return reply({ people: [BOB, ZOE] })
      if (url.startsWith('/api/spaces/s1/remarks?')) return reply({ remarks: stored })
      if (url === '/api/spaces/s1/remarks' && method === 'POST') {
        const created = remark({ id: 'r2', visibility: 'public', property_path: null, text: 'Neuf', recipients: [] })
        stored = [created, ...stored]
        return reply(created, 201)
      }
      if (url === '/api/spaces/s1/remarks/r1/messages') {
        const message = { id: 'm2', author: { id: 'u-bob', label: 'Bob' }, by_agent: false, agent_label: null, kind: 'message' as const, body: 'Oui', created_at: '2026-12-21T11:00:00+00:00' }
        stored = [remark({ message_count: 2, messages: [...remark().messages, message] })]
        return reply(message, 201)
      }
      if (url === '/api/spaces/s1/remarks/r1') return reply(stored.find((r) => r.id === 'r1'))
      return reply({ error: 'not_found' }, 404)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function Target({ target }: { target: RemarkTarget | null }) {
    useRemarkTarget(target)
    return null
  }
  function Available() {
    return <span data-testid="available">{String(useRemarks()?.available)}</span>
  }
  render(
    <QueryClientProvider client={client}>
      <RemarksProvider>
        <Target target={TARGET} />
        <Available />
        <RemarksPanel />
      </RemarksProvider>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Onglet Remarques', () => {
  it('liste les remarques visibles, avec la propriété visée et la visibilité (critères 1, 6)', async () => {
    setup()
    const card = await screen.findByRole('button', { name: /Le bon éditeur/ })
    expect(card).toHaveTextContent('Ana')
    expect(card).toHaveTextContent('Sur : Éditeur')
    expect(card).toHaveTextContent('Privée')
    expect(screen.getByText('Un livre')).toBeInTheDocument()
    // Aucune erreur affichée quand rien n'a échoué.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('le droit dans l’espace rend l’onglet disponible ; sans lui, non (critère 8)', async () => {
    setup()
    await waitFor(() => expect(screen.getByTestId('available')).toHaveTextContent('true'))
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
    setup({ caps: ['spaces:read'] })
    await screen.findByRole('button', { name: /Le bon éditeur/ })
    expect(screen.getByTestId('available')).toHaveTextContent('false')
  })

  it('objet non publié : pas de création, le volet le dit', async () => {
    setup({ published: false })
    expect(await screen.findByText(/pas encore publié/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouvelle remarque' })).not.toBeInTheDocument()
  })

  it('crée une remarque : destinataires proposés, retirés et ajoutés, cible et visibilité (critères 3, 5)', async () => {
    const calls = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Nouvelle remarque' }))
    const form = screen.getByRole('form', { name: 'Nouvelle remarque' })
    const recipients = within(form).getByRole('list', { name: 'Destinataires' })
    expect(within(recipients).getByText('Bob')).toBeInTheDocument()
    expect(within(recipients).getByText('Cyd')).toBeInTheDocument()
    fireEvent.click(within(form).getByRole('button', { name: 'Retirer Cyd' }))
    fireEvent.change(within(form).getByRole('searchbox'), { target: { value: 'zo' } })
    const found = await within(form).findByRole('list', { name: 'Personnes trouvées' })
    // Bob est déjà destinataire : seule Zoé est proposée.
    expect(within(found).queryByText('Bob')).not.toBeInTheDocument()
    fireEvent.click(within(found).getByRole('button', { name: /Zoé/ }))
    fireEvent.change(within(form).getByRole('combobox'), { target: { value: 'nom' } })
    fireEvent.click(within(form).getByRole('radio', { name: /Privée/ }))
    const post = within(form).getByRole('button', { name: 'Poser la remarque' })
    expect(post).toBeDisabled()
    fireEvent.change(within(form).getByRole('textbox', { name: 'Remarque' }), { target: { value: 'Neuf' } })
    fireEvent.click(post)
    await screen.findByRole('list', { name: 'Conversation' })
    const created = calls.find((c) => c.method === 'POST')
    expect(created?.url).toBe('/api/spaces/s1/remarks')
    expect(created?.body).toEqual({
      branch_id: 'b1',
      path: PATH,
      property_path: 'nom',
      visibility: 'private',
      text: 'Neuf',
      recipients: ['u-bob', 'u-zoe'],
    })
  })

  it('ouvre la conversation et répond ; une réponse vide ne part pas (critère 7)', async () => {
    const calls = setup()
    fireEvent.click(await screen.findByRole('button', { name: /Le bon éditeur/ }))
    const thread = await screen.findByRole('list', { name: 'Conversation' })
    expect(within(thread).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByText('Destinataires : Bob')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    const send = screen.getByRole('button', { name: 'Répondre' })
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre réponse' }), { target: { value: '   ' } })
    expect(send).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre réponse' }), { target: { value: 'Oui' } })
    fireEvent.click(send)
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Conversation' })).getAllByRole('listitem')).toHaveLength(2))
    expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/messages'))?.body).toEqual({ text: 'Oui' })
    fireEvent.click(screen.getByRole('button', { name: '← Toutes les remarques' }))
    expect(await screen.findByText('1 réponse')).toBeInTheDocument()
  })

  it('une réponse d’agent porte le nom de l’agent, distincte d’un message humain (ticket 6, critère 2)', async () => {
    setup({
      replies: [
        { id: 'm2', author: { id: 'u-bob', label: 'Bob' }, by_agent: true, agent_label: 'Claude', kind: 'message', body: 'Corrigé', created_at: '2026-12-21T11:00:00+00:00' },
      ],
    })
    fireEvent.click(await screen.findByRole('button', { name: /Le bon éditeur/ }))
    const items = within(await screen.findByRole('list', { name: 'Conversation' })).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).not.toHaveTextContent('agent')
    expect(items[1]).toHaveTextContent('Bob')
    expect(items[1]).toHaveTextContent('par l’agent Claude, pour son compte')
  })
})

// Ticket 2 de l'epic « Ne jamais perdre une saisie » : une remarque ou une réponse en cours
// de rédaction n'est pas perdue sans question quand on ferme le volet, « Annuler » ou
// « Retour ».
describe('Onglet Remarques — garde de sortie', () => {
  let setOpen = vi.fn()
  beforeEach(() => {
    setOpen = vi.fn()
    dock.current = { setOpen, showTab: () => undefined }
  })
  afterEach(() => {
    dock.current = null
  })
  const guard = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })

  it('nouvelle remarque sans rien saisir : « Annuler » et la croix ferment sans question', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Nouvelle remarque' }))
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).toBeNull()
    expect(await screen.findByRole('button', { name: /Le bon éditeur/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle remarque' }))
    fireEvent.click(screen.getByRole('button', { name: 'Fermer les remarques' }))
    expect(guard()).toBeNull()
    expect(setOpen).toHaveBeenCalledWith(false)
  })

  it('nouvelle remarque en cours : « Annuler » demande ; « Rester » garde le texte, « Quitter sans enregistrer » revient à la liste', async () => {
    const calls = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Nouvelle remarque' }))
    const text = screen.getByRole('textbox', { name: 'Remarque' })
    fireEvent.change(text, { target: { value: 'À revoir' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).not.toBeNull()
    // Poser la remarque la publie aux destinataires : la garde ne le fait pas à leur place.
    expect(screen.queryByRole('button', { name: 'Enregistrer et quitter' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(guard()).toBeNull()
    expect(screen.getByRole('textbox', { name: 'Remarque' })).toHaveValue('À revoir')
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    fireEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(await screen.findByRole('button', { name: /Le bon éditeur/ })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('un destinataire retiré compte aussi comme une saisie en cours', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Nouvelle remarque' }))
    fireEvent.click(screen.getByRole('button', { name: 'Retirer Cyd' }))
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).not.toBeNull()
  })

  it('nouvelle remarque en cours : la croix du volet demande ; « Quitter sans enregistrer » ferme et abandonne', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Nouvelle remarque' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Remarque' }), { target: { value: 'À revoir' } })
    fireEvent.click(screen.getByRole('button', { name: 'Fermer les remarques' }))
    expect(guard()).not.toBeNull()
    expect(setOpen).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('textbox', { name: 'Remarque' })).toHaveValue('À revoir')
    fireEvent.click(screen.getByRole('button', { name: 'Fermer les remarques' }))
    fireEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(setOpen).toHaveBeenCalledWith(false)
    expect(screen.queryByRole('textbox', { name: 'Remarque' })).toBeNull()
  })

  it('réponse en cours : « Retour » et la croix demandent ; après l’envoi, plus de question', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: /Le bon éditeur/ }))
    await screen.findByRole('list', { name: 'Conversation' })
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre réponse' }), { target: { value: 'Oui' } })
    fireEvent.click(screen.getByRole('button', { name: '← Toutes les remarques' }))
    expect(guard()).not.toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    fireEvent.click(screen.getByRole('button', { name: 'Fermer les remarques' }))
    expect(guard()).not.toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('textbox', { name: 'Votre réponse' })).toHaveValue('Oui')
    fireEvent.click(screen.getByRole('button', { name: 'Répondre' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Votre réponse' })).toHaveValue(''))
    fireEvent.click(screen.getByRole('button', { name: 'Fermer les remarques' }))
    expect(guard()).toBeNull()
    expect(setOpen).toHaveBeenCalledWith(false)
  })
})
