import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MergeDialog } from './MergeDialog'

// Ticket ff573cb2 : le vrai composant de fusion (CodeMirror), sans la doublure de
// MergeDialog.test.tsx — elle garde son propre état et ne voit pas la reconstruction de
// l'éditeur quand la vue change.

const PATH = 'modeles/client.modele.yaml'
const MARKER = '⟨ à choisir ⟩'
const BASE = {
  path: PATH, state: 'modified', changed_upstream: true, readonly: false, structured: true,
  theirs_absent: false, mine_absent: false, base: null, theirs: null, mine: null, proposed: null,
  conflicts: [], marker: MARKER, auto: 1, kind: 'auto',
}
const V1 = { ...BASE, texts: { base: 'a: 1\n', theirs: 'a: 2\n', mine: 'a: 1\nb: 1\n', proposed: 'a: 2\nb: 1\n' } }
// Entre-temps, la personne a modifié l'objet dans son éditeur : « c: 3 » ajouté au brouillon.
const V2 = { ...BASE, texts: { base: 'a: 1\n', theirs: 'a: 2\n', mine: 'a: 1\nb: 1\nc: 3\n', proposed: 'a: 2\nb: 1\nc: 3\n' } }

type Call = { method: string; path: string; body?: string }

function stubServer(views: unknown[]): Call[] {
  const calls: Call[] = []
  let reads = 0
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ method, path, body: init?.body as string | undefined })
    const body = method === 'GET' ? views[Math.min(reads++, views.length - 1)] : { path: PATH, merged: true }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
  return calls
}

function shownPanes(container: HTMLElement): string[] {
  const editors = [...container.querySelectorAll('.CodeMirror')] as (HTMLElement & { CodeMirror: { getValue(): string } })[]
  return editors.map((e) => e.CodeMirror.getValue())
}

// Décision de Gael (ticket ff573cb2) : message quand la vue change après des retouches.
const REPLACED = 'L’objet a changé, vos retouches ont été remplacées.'

function middleEditor(container: HTMLElement): { setValue(v: string): void } {
  const editors = [...container.querySelectorAll('.CodeMirror')] as (HTMLElement & { CodeMirror: { setValue(v: string): void } })[]
  return editors[1]!.CodeMirror
}

async function validatedContent(calls: Call[]): Promise<string> {
  await userEvent.click(screen.getByRole('button', { name: 'Valider la fusion' }))
  await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
  return JSON.parse(calls.find((c) => c.method === 'POST')!.body!).content
}

afterEach(() => vi.unstubAllGlobals())

describe('MergeDialog : la vue de fusion change pendant que la fenêtre est affichée', () => {
  it('fenêtre rouverte (vue en cache puis vue relue) : « Valider la fusion » envoie le texte affiché au milieu', async () => {
    const calls = stubServer([V2])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    // La fenêtre a déjà été ouverte une fois (puis refermée sans valider) : sa vue est en cache.
    client.setQueryData(['merge', 's1', 'b1', PATH], V1)
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V2.texts.proposed))
    expect(await validatedContent(calls)).toBe(V2.texts.proposed)
  })

  it('vue relue fenêtre ouverte : le compteur de conflits et l’envoi suivent la nouvelle proposition affichée', async () => {
    const withConflict = { ...V1, texts: { ...V1.texts, proposed: `a: ${MARKER}\nb: 1\n` } }
    const calls = stubServer([withConflict, V2])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/1 conflit à trancher/)).toBeInTheDocument()
    // Relecture (retour du focus, écriture du compagnon…) : la vue a changé côté serveur.
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V2.texts.proposed))
    expect(screen.getByText(/Conflits résolus/)).toBeInTheDocument()
    expect(await validatedContent(calls)).toBe(V2.texts.proposed)
  })

  it('vue changée après des retouches du milieu : repart de la nouvelle proposition et le dit (décision de Gael)', async () => {
    const calls = stubServer([V1, V2])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    act(() => middleEditor(container).setValue('a: 2\nb: 1\nd: 4\n'))
    expect(screen.queryByText(REPLACED)).toBeNull()
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V2.texts.proposed))
    expect(screen.getByText(REPLACED)).toBeInTheDocument()
    // Ce qui part est ce qui est affiché : la nouvelle proposition, pas les retouches.
    expect(await validatedContent(calls)).toBe(V2.texts.proposed)
  })

  it('retouches puis vue devenue lecture seule : le message est dit aussi', async () => {
    stubServer([V1, { ...V2, readonly: true }])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    act(() => middleEditor(container).setValue('a: 2\nb: 1\nd: 4\n'))
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    expect(await screen.findByText(REPLACED)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Valider la fusion' })).toBeNull()
  })

  it('vue changée sans retouche du milieu : aucun message', async () => {
    stubServer([V1, V2])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V2.texts.proposed))
    expect(screen.queryByText(REPLACED)).toBeNull()
  })

  it('retouches revenues au texte proposé, puis vue changée : aucun message', async () => {
    stubServer([V1, V2])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    act(() => middleEditor(container).setValue('a: 2\nb: 1\nd: 4\n'))
    act(() => middleEditor(container).setValue(V1.texts.proposed))
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V2.texts.proposed))
    expect(screen.queryByText(REPLACED)).toBeNull()
  })

  it('relecture qui rend la même vue après des retouches : elles restent et partent, sans message', async () => {
    const calls = stubServer([V1, V1])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    act(() => middleEditor(container).setValue('a: 2\nb: 1\nd: 4\n'))
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    expect(shownPanes(container)[1]).toBe('a: 2\nb: 1\nd: 4\n')
    expect(screen.queryByText(REPLACED)).toBeNull()
    expect(await validatedContent(calls)).toBe('a: 2\nb: 1\nd: 4\n')
  })

  it('relecture qui rend la même vue : le milieu n’est pas reconstruit', async () => {
    stubServer([V1, V1])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MergeDialog spaceId="s1" branchId="b1" path={PATH} onClose={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(shownPanes(container)[1]).toBe(V1.texts.proposed))
    const middle = container.querySelectorAll('.CodeMirror')[1]
    await act(() => client.invalidateQueries({ queryKey: ['merge'] }))
    expect(container.querySelectorAll('.CodeMirror')[1]).toBe(middle)
  })
})
