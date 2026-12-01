import { Suspense, type ReactElement } from 'react'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import './i18n'
import { lazyChunk } from './lazyChunk'
import { onPreloadError } from './preloadReload'
import { UnsavedProvider, useUnsaved } from './referentiels/unsaved'

// Bug 77d48dad : un onglet ouvert avant un redéploiement ne trouve plus un morceau de
// code chargé à la demande.

function Host({ load }: { load: () => Promise<{ default: () => ReactElement } | undefined> }) {
  const Editor = lazyChunk(load)
  return (
    <Suspense fallback="…">
      <Editor />
    </Suspense>
  )
}

describe('morceau de code introuvable', () => {
  it('import en échec : un message et « Recharger la page », pas d’exception', async () => {
    render(<Host load={() => Promise.reject(new Error('Failed to fetch dynamically imported module'))} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('nouvelle version d’Ossie')
    expect(screen.getByRole('button', { name: 'Recharger la page' })).toBeInTheDocument()
  })

  it('module vide (erreur avalée par le rechargement automatique) : le même message', async () => {
    render(<Host load={() => Promise.resolve(undefined)} />)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('module présent : l’éditeur s’affiche', async () => {
    render(<Host load={() => Promise.resolve({ default: () => <p>éditeur</p> })} />)
    expect(await screen.findByText('éditeur')).toBeInTheDocument()
  })
})

function Dirty({ dirty }: { dirty: boolean }) {
  useUnsaved('test:objet', { label: 'Nouvel objet', dirty, saveable: true }, () => Promise.resolve())
  return null
}

describe('rechargement automatique après un redéploiement', () => {
  afterEach(() => sessionStorage.clear())

  it('sans modification : la page se recharge (bug f5f5bfa9)', () => {
    const reload = vi.fn()
    const event = new Event('vite:preloadError', { cancelable: true })
    onPreloadError(event, reload)
    expect(reload).toHaveBeenCalledOnce()
    expect(event.defaultPrevented).toBe(true)
  })

  it('avec des modifications non enregistrées : ni rechargement ni mire, l’erreur suit son cours', () => {
    const { unmount } = render(
      <UnsavedProvider>
        <Dirty dirty />
      </UnsavedProvider>,
    )
    const reload = vi.fn()
    const event = new Event('vite:preloadError', { cancelable: true })
    onPreloadError(event, reload)
    expect(reload).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(false)
    // L'écran quitté, la garde ne retient plus rien.
    unmount()
    onPreloadError(new Event('vite:preloadError', { cancelable: true }), reload)
    expect(reload).toHaveBeenCalledOnce()
  })
})
