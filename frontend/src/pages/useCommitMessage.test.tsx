import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import { useCommitMessage } from './useCommitMessage'

// Ticket 0bea232e : une lecture du brouillon partie avant l'enregistrement du commentaire
// ne vide pas le champ en revenant après lui.

afterEach(() => vi.unstubAllGlobals())

// Comme PublishPage : la requête du brouillon et le champ du commentaire.
function Page() {
  const draft = useQuery({ queryKey: ['draft', 's1', 'b1'], queryFn: () => api.myDraft('s1', 'b1') })
  const comment = useCommitMessage('s1', 'b1', draft.data)
  return <textarea aria-label="commentaire" value={comment.text} onChange={(e) => comment.change(e.target.value)} />
}

const draftOf = (message: string) => ({ count: 1, revision: 1, changed_upstream_count: 0, objects: [], commit_message: message, limits: { commit_message: 4000 } })

/** Serveur doublé : `GET …/draft` lent (il lit Git) et qui a lu le commentaire à son départ ;
 * les lectures attendent `release()`. */
function stubServer({ failPut = false } = {}) {
  const state = { saved: '', calls: [] as string[] }
  const pending: (() => void)[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    state.calls.push(`${method} ${path}`)
    const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    if (method === 'PUT') {
      if (failPut) return Promise.resolve(reply({ detail: { code: 'internal', message: 'panne' } }, 500))
      state.saved = JSON.parse(String(init?.body)).message
      return Promise.resolve(reply({ commit_message: state.saved }))
    }
    const seen = state.saved
    return new Promise((resolve) => pending.push(() => resolve(reply(draftOf(seen)))))
  }))
  const release = () => act(async () => {
    pending.splice(0).forEach((resolve) => resolve())
    await new Promise((r) => setTimeout(r, 50))
  })
  return { state, release }
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Le brouillon est déjà en cache (pastille de l'en-tête) : la page l'affiche et le relit.
  client.setQueryData(['draft', 's1', 'b1'], draftOf(''))
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  return { client, field: screen.getByLabelText('commentaire') as HTMLTextAreaElement }
}

describe('useCommitMessage', () => {
  it('une lecture du brouillon partie avant l’enregistrement et revenue après ne vide pas le champ', async () => {
    const { state, release } = stubServer()
    const { client, field } = renderPage()
    await waitFor(() => expect(state.calls).toContain('GET /api/spaces/s1/branches/b1/draft'))
    await userEvent.type(field, 'Ajout des contrats')
    await waitFor(() => expect(state.saved).toBe('Ajout des contrats'), { timeout: 3000 })
    await release()
    await release()
    expect(field.value).toBe('Ajout des contrats')
    // La pastille de l'en-tête garde ses données, et le cache dit le texte enregistré.
    expect(client.getQueryData(['draft', 's1', 'b1'])).toMatchObject({ count: 1, commit_message: 'Ajout des contrats' })
  }, 15000)

  it('un commentaire écrit par l’agent après l’enregistrement remplace le champ à la relecture suivante', async () => {
    const { state, release } = stubServer()
    const { client, field } = renderPage()
    await release()
    await userEvent.type(field, 'Mon texte')
    await waitFor(() => expect(state.saved).toBe('Mon texte'), { timeout: 3000 })
    await release()
    // L'agent (set_commit_message) réécrit le commentaire ; fin de tour : relecture du brouillon.
    state.saved = 'Texte de l’agent'
    await act(() => { void client.invalidateQueries({ queryKey: ['draft'] }) })
    await release()
    expect(field.value).toBe('Texte de l’agent')
  }, 15000)

  it('enregistrement refusé : la saisie reste, même quand une relecture du brouillon revient', async () => {
    const { state, release } = stubServer({ failPut: true })
    const { client, field } = renderPage()
    await release()
    await userEvent.type(field, 'Pas encore enregistré')
    await waitFor(() => expect(state.calls.some((c) => c.startsWith('PUT'))).toBe(true), { timeout: 3000 })
    await act(() => { void client.invalidateQueries({ queryKey: ['draft'] }) })
    await release()
    expect(field.value).toBe('Pas encore enregistré')
  }, 15000)
})
