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

// Ticket E10 : le texte du champ appartient à une branche. La page de publication reste
// montée quand seule la branche de l'adresse change (lien du menu de la personne après un
// changement d'espace ou de branche regardée) : le champ repart du commentaire de la
// nouvelle branche, et la saisie en attente part pour la branche quittée.
describe('useCommitMessage, changement de branche', () => {
  function BranchPage({ branchId }: { branchId: string }) {
    const draft = useQuery({ queryKey: ['draft', 's1', branchId], queryFn: () => api.myDraft('s1', branchId) })
    const comment = useCommitMessage('s1', branchId, draft.data)
    return <textarea aria-label="commentaire" value={comment.text} onChange={(e) => comment.change(e.target.value)} />
  }

  /** Serveur doublé par branche : les PUT répondent après `releasePut()`, les GET aussitôt
   *  (ou en panne pour les branches de `failing`). */
  function stubBranches(saved: Record<string, string>, failing: string[] = []) {
    const puts: { branch: string; message: string }[] = []
    const pendingPuts: (() => void)[] = []
    vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
      const branch = path.split('/')[5]
      const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
      if (init?.method === 'PUT') {
        const message = JSON.parse(String(init.body)).message
        puts.push({ branch, message })
        return new Promise((resolve) => pendingPuts.push(() => {
          saved[branch] = message
          resolve(reply({ commit_message: message }))
        }))
      }
      if (failing.includes(branch)) return Promise.resolve(reply({ detail: { code: 'internal', message: 'panne' } }, 500))
      return Promise.resolve(reply(draftOf(saved[branch] ?? '')))
    }))
    const releasePut = () => act(async () => {
      pendingPuts.splice(0).forEach((resolve) => resolve())
      await new Promise((r) => setTimeout(r, 50))
    })
    return { puts, releasePut }
  }

  function renderBranch(cached: Record<string, string>) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    for (const [branch, message] of Object.entries(cached)) client.setQueryData(['draft', 's1', branch], draftOf(message))
    const view = render(<QueryClientProvider client={client}><BranchPage branchId="b1" /></QueryClientProvider>)
    const go = (branchId: string) => view.rerender(<QueryClientProvider client={client}><BranchPage branchId={branchId} /></QueryClientProvider>)
    return { go, field: () => screen.getByLabelText('commentaire') as HTMLTextAreaElement }
  }

  it('la saisie pas encore enregistrée ne suit pas sur la branche suivante, et part pour la branche quittée', async () => {
    const { puts, releasePut } = stubBranches({ b1: '', b2: '' })
    const { go, field } = renderBranch({ b1: '', b2: '' })
    await userEvent.type(field(), 'Correction des prix')
    go('b2')
    await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
    expect(field().value).toBe('')
    expect(puts).toEqual([{ branch: 'b1', message: 'Correction des prix' }])
    await releasePut()
    expect(field().value).toBe('')
  }, 15000)

  it('pendant l’enregistrement de la branche quittée, le champ montre le commentaire de la branche suivante', async () => {
    const { releasePut } = stubBranches({ b1: '', b2: 'Soldes d’hiver' })
    const { go, field } = renderBranch({ b1: '', b2: 'Soldes d’hiver' })
    await userEvent.type(field(), 'Correction des prix')
    go('b2')
    await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
    expect(field().value).toBe('Soldes d’hiver')
    await releasePut()
    expect(field().value).toBe('Soldes d’hiver')
  }, 15000)

  it('lecture du brouillon de la branche suivante en panne : le champ est vide', async () => {
    const { releasePut } = stubBranches({ b1: '' }, ['b2'])
    const { go, field } = renderBranch({ b1: '' })
    await userEvent.type(field(), 'Correction des prix')
    go('b2')
    await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
    expect(field().value).toBe('')
    await releasePut()
    expect(field().value).toBe('')
  }, 15000)

  it('retour sur la branche quittée : le champ montre son commentaire enregistré', async () => {
    const { puts, releasePut } = stubBranches({ b1: '', b2: 'Soldes d’hiver' })
    const { go, field } = renderBranch({ b1: '', b2: 'Soldes d’hiver' })
    await userEvent.type(field(), 'Correction des prix')
    go('b2')
    await releasePut()
    go('b1')
    await waitFor(() => expect(field().value).toBe('Correction des prix'))
    expect(puts.map((p) => p.branch)).toEqual(['b1'])
  }, 15000)
})
