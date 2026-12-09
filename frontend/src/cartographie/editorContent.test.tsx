import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, notifyManager } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { useEditorContent } from './editorContent'

// Le contenu passé à l'éditeur d'un diagramme, entre le cache et lui (ticket 8e1b1bc0).
// Les écrans eux-mêmes sont éprouvés dans `Carto*Unsaved.test.tsx` ; ici, les cas que leurs
// parcours n'atteignent pas (autre diagramme, ordre des notifications, relecture en échec).

function setup(initial: { name: string; dirty: boolean }) {
  // Ce que rend le serveur pour chaque diagramme ; `null` : la lecture échoue.
  const server: Record<string, string | null> = { a: 'A1', b: 'B1' }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const hook = renderHook(
    ({ name, dirty }: { name: string; dirty: boolean }) =>
      useEditorContent(
        {
          queryKey: ['contenu', name],
          queryFn: () => {
            const content = server[name]
            return content === null ? Promise.reject(new Error('réseau')) : Promise.resolve({ content })
          },
        },
        dirty,
      ),
    { wrapper, initialProps: initial },
  )
  const opened = () => hook.result.current.opened
  return { server, client, hook, opened }
}

afterEach(() => notifyManager.setScheduler((callback) => setTimeout(callback, 0)))

describe('useEditorContent — le contenu passé à l’éditeur d’un diagramme (ticket 8e1b1bc0)', () => {
  it('sans modification en cours, une relecture qui rend un autre contenu est passée à l’éditeur', async () => {
    const { server, client, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    server.a = 'A2'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(opened()).toEqual({ content: 'A2' }))
  })

  it('avec des modifications en cours, elle ne l’est pas : l’éditeur garde ce qu’il a reçu, la lecture suit le cache', async () => {
    const { server, client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    const first = opened()
    hook.rerender({ name: 'a', dirty: true })
    server.a = 'A2'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(hook.result.current.query.data).toEqual({ content: 'A2' }))
    expect(opened()).toBe(first)
  })

  it('un autre diagramme n’est pas une relecture : il est ouvert même avec des modifications en cours sur le précédent', async () => {
    const { client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    // Déjà en cache : le contenu passe d'un diagramme à l'autre sans étape « en attente ».
    client.setQueryData(['contenu', 'b'], { content: 'B0' })
    hook.rerender({ name: 'b', dirty: true })
    expect(opened()).toEqual({ content: 'B0' })
  })

  it('saved : le cache prend la version enregistrée, l’éditeur n’est pas rechargé — même prévenu avant la fin de la relecture', async () => {
    // Le cache prévient l'écran aussitôt : il rend la relecture avant que `saved` ait fini,
    // alors que l'indicateur « modifié » est déjà effacé.
    notifyManager.setScheduler((callback) => callback())
    const { server, client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    const first = opened()
    server.a = 'A2'
    await act(() => hook.result.current.saved())
    hook.rerender({ name: 'a', dirty: false })
    expect(client.getQueryData(['contenu', 'a'])).toEqual({ content: 'A2' })
    expect(hook.result.current.query.data).toEqual({ content: 'A2' })
    expect(opened()).toBe(first)
    // Une relecture suivante qui rend autre chose est, elle, un vrai changement.
    server.a = 'A3'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(opened()).toEqual({ content: 'A3' }))
  })

  it('saved dont la relecture échoue : rien ne change ; la relecture réussie suivante est passée à l’éditeur', async () => {
    const { server, client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    const first = opened()
    server.a = null
    await act(() => hook.result.current.saved())
    expect(opened()).toBe(first)
    server.a = 'A2'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(opened()).toEqual({ content: 'A2' }))
  })
})

// Décision de Gael (9 décembre 2026, ticket 8e1b1bc0) : un contenu changé ailleurs pendant
// des modifications en cours est gardé hors de l'éditeur ET signalé ; `reload` le lui passe.
describe('useEditorContent — changement venu d’ailleurs (décision de Gael, ticket 8e1b1bc0)', () => {
  it('signalé avec des modifications en cours ; reload le passe à l’éditeur et éteint le signal', async () => {
    const { server, client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    expect(hook.result.current.changedElsewhere).toBe(false)
    const first = opened()
    hook.rerender({ name: 'a', dirty: true })
    server.a = 'A2'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(hook.result.current.changedElsewhere).toBe(true))
    expect(opened()).toBe(first)
    act(() => hook.result.current.reload())
    expect(opened()).toEqual({ content: 'A2' })
    expect(hook.result.current.changedElsewhere).toBe(false)
  })

  it('jamais signalé sans modification en cours : l’éditeur suit le serveur', async () => {
    const { server, client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    server.a = 'A2'
    await act(() => client.invalidateQueries())
    await waitFor(() => expect(opened()).toEqual({ content: 'A2' }))
    expect(hook.result.current.changedElsewhere).toBe(false)
  })

  it('pas de signal pour la relecture d’après enregistrement, même rendue avant la fin de saved', async () => {
    notifyManager.setScheduler((callback) => callback())
    const { server, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    const first = opened()
    hook.rerender({ name: 'a', dirty: true })
    server.a = 'A2'
    const seen: boolean[] = []
    const saving = hook.result.current.saved()
    await act(async () => {
      await saving
    })
    seen.push(hook.result.current.changedElsewhere)
    hook.rerender({ name: 'a', dirty: true })
    seen.push(hook.result.current.changedElsewhere)
    expect(seen).toEqual([false, false])
    expect(opened()).toBe(first)
  })

  it('un autre diagramme n’est pas un changement venu d’ailleurs', async () => {
    const { client, hook, opened } = setup({ name: 'a', dirty: false })
    await waitFor(() => expect(opened()).toEqual({ content: 'A1' }))
    client.setQueryData(['contenu', 'b'], { content: 'B0' })
    hook.rerender({ name: 'b', dirty: true })
    expect(hook.result.current.changedElsewhere).toBe(false)
  })
})
