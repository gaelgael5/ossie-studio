import { act, fireEvent, render, screen } from '@testing-library/react'
import '../i18n'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SplitPane, clampWidth } from './SplitPane'

// Ticket f74c8e74 : barre de séparation entre une liste et son détail.

// jsdom n'a pas PointerEvent : sans lui, clientX et button sont perdus.
if (typeof window.PointerEvent === 'undefined') {
  class FakePointerEvent extends MouseEvent {
    pointerId: number
    constructor(type: string, init: PointerEventInit = {}) {
      super(type, init)
      this.pointerId = init.pointerId ?? 0
    }
  }
  window.PointerEvent = FakePointerEvent as unknown as typeof PointerEvent
}

function mount(width: number, id = 'ecran') {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    x: 0, y: 0, top: 0, left: 0, right: width, bottom: 400, width, height: 400, toJSON: () => ({}),
  } as DOMRect)
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ authenticated: true, bootstrap_required: false, user: { email: 'a@b.c', role: 'admin' } })) })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SplitPane id={id} left={<p>liste</p>} right={<p>détail</p>} />
    </QueryClientProvider>,
  )
}

const columns = (id = 'ecran') => (screen.getByTestId(`split-${id}`) as HTMLElement).style.gridTemplateColumns

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('clampWidth', () => {
  it('aucun côté sous 260 px (critère 3)', () => {
    expect(clampWidth(100, 1000)).toBe(260)
    expect(clampWidth(900, 1000)).toBe(1000 - 12 - 260)
    expect(clampWidth(500, 1000)).toBe(500)
  })
})

describe('SplitPane', () => {
  it('séparateur réglable annoncé, à la moitié par défaut (critère 7)', () => {
    mount(1000)
    const bar = screen.getByRole('separator', { name: 'Largeur de la liste et du détail' })
    expect(bar).toHaveAttribute('aria-orientation', 'vertical')
    expect(bar).toHaveAttribute('tabindex', '0')
    expect(columns()).toMatch(/^500px 12px/)
  })

  it('flèches ±24 px, retenu pour l’écran, double-clic : largeur par défaut (critères 2, 4, 5)', () => {
    mount(1000)
    const bar = screen.getByRole('separator')
    fireEvent.keyDown(bar, { key: 'ArrowRight' })
    expect(columns()).toMatch(/^524px/)
    fireEvent.keyDown(bar, { key: 'ArrowLeft' })
    fireEvent.keyDown(bar, { key: 'ArrowLeft' })
    expect(columns()).toMatch(/^476px/)
    expect(Object.entries(localStorage).find(([k]) => k.startsWith('ossie.split.ecran.'))?.[1]).toBe('476')
    fireEvent.doubleClick(bar)
    expect(columns()).toMatch(/^500px/)
    expect(Object.keys(localStorage).some((k) => k.startsWith('ossie.split.ecran.'))).toBe(false)
  })

  it('glisser déplace la barre, borné à 260 px de chaque côté (critères 1, 3)', () => {
    mount(1000)
    const bar = screen.getByRole('separator')
    bar.setPointerCapture = vi.fn()
    bar.releasePointerCapture = vi.fn()
    fireEvent.pointerDown(bar, { button: 0, pointerId: 1, clientX: 506 })
    expect(document.body).toHaveClass('split-dragging')
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 706 })
    expect(columns()).toMatch(/^700px/)
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 990 })
    expect(columns()).toMatch(/^728px/)
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 990 })
    expect(document.body).not.toHaveClass('split-dragging')
  })

  it('largeur retenue relue, ramenée dans les bornes d’une fenêtre plus étroite (critère 4)', () => {
    localStorage.setItem('ossie.split.ecran.anonyme', '900')
    mount(800)
    expect(columns()).toMatch(/^528px/)
  })

  it('fenêtre trop étroite : le détail passe sous la liste, sans barre (critère 6)', () => {
    mount(400)
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    expect(screen.getByTestId('split-ecran')).toHaveClass('split-pane-stacked')
    expect(screen.getByText('liste')).toBeInTheDocument()
    expect(screen.getByText('détail')).toBeInTheDocument()
  })

  it('côté repliable d’un DSL : replié, une bande le rouvre ; l’état est retenu (08/12/2026)', () => {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 0, top: 0, left: 0, right: 1000, bottom: 400, width: 1000, height: 400, toJSON: () => ({}),
    } as DOMRect)
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') })))
    const tree = (
      <QueryClientProvider client={new QueryClient()}>
        <SplitPane id="dsl" left={<p>diagramme</p>} right={<p>propriétés</p>} collapsible="right" collapseLabel="Propriétés" />
      </QueryClientProvider>
    )
    const { unmount } = render(tree)
    fireEvent.click(screen.getByRole('button', { name: 'Replier : Propriétés' }))
    expect(screen.queryByText('propriétés')).not.toBeInTheDocument()
    expect(columns('dsl')).toBe('minmax(0, 1fr) 28px')
    unmount()
    render(tree)
    fireEvent.click(screen.getByRole('button', { name: 'Rouvrir : Propriétés' }))
    expect(screen.getByText('propriétés')).toBeInTheDocument()
  })
})

// Ticket 38acf87b : le côté qui reste porte souvent un éditeur (dessin en cours, pile
// d'annulation) ; replier l'autre côté ne doit jamais le démonter.
const mounts = { left: 0, right: 0, leftUnmount: 0, rightUnmount: 0 }
function Probe({ side }: { side: 'left' | 'right' }) {
  useEffect(() => {
    mounts[side] += 1
    return () => {
      mounts[`${side}Unmount`] += 1
    }
  }, [side])
  return <p>{side}</p>
}

/** Monte une SplitPane repliable de largeur `box.width`, modifiable ensuite ; le
 *  ResizeObserver factice permet de rejouer un changement de largeur du conteneur. */
function mountProbes(collapsible: 'left' | 'right') {
  mounts.left = mounts.right = mounts.leftUnmount = mounts.rightUnmount = 0
  const box = { width: 1000 }
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
    () => ({ x: 0, y: 0, top: 0, left: 0, right: box.width, bottom: 400, width: box.width, height: 400, toJSON: () => ({}) }) as DOMRect,
  )
  const observers: (() => void)[] = []
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        observers.push(callback)
      }
      observe() {}
      disconnect() {}
    },
  )
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') })))
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SplitPane id={`probe-${collapsible}`} left={<Probe side="left" />} right={<Probe side="right" />} collapsible={collapsible} collapseLabel="Volet" />
    </QueryClientProvider>,
  )
  const resize = (width: number) => {
    box.width = width
    act(() => observers.forEach((notify) => notify()))
  }
  return { resize }
}

describe('SplitPane repliable : le côté qui reste garde son montage (ticket 38acf87b)', () => {
  it('collapsible="right" : replier puis rouvrir garde le côté gauche monté', () => {
    mountProbes('right')
    fireEvent.click(screen.getByRole('button', { name: 'Replier : Volet' }))
    fireEvent.click(screen.getByRole('button', { name: 'Rouvrir : Volet' }))
    expect(mounts.left).toBe(1)
    expect(mounts.leftUnmount).toBe(0)
  })

  it('collapsible="left" : replier puis rouvrir garde le côté droit monté (critère 2)', () => {
    mountProbes('left')
    fireEvent.click(screen.getByRole('button', { name: 'Replier : Volet' }))
    expect(screen.queryByText('left')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rouvrir : Volet' }))
    expect(screen.getByText('left')).toBeInTheDocument()
    expect(mounts.right).toBe(1)
    expect(mounts.rightUnmount).toBe(0)
  })

  it('collapsible="left", replié : passer sous le seuil d’empilement puis revenir garde le côté droit monté (critère 3)', () => {
    const { resize } = mountProbes('left')
    fireEvent.click(screen.getByRole('button', { name: 'Replier : Volet' }))
    resize(400)
    expect(screen.getByTestId('split-probe-left')).toHaveClass('split-pane-stacked')
    resize(1000)
    expect(screen.getByRole('button', { name: 'Rouvrir : Volet' })).toBeInTheDocument()
    expect(mounts.right).toBe(1)
    expect(mounts.rightUnmount).toBe(0)
  })

  it('collapsible="right", replié : passer sous le seuil d’empilement puis revenir garde le côté gauche monté (critère 3)', () => {
    const { resize } = mountProbes('right')
    fireEvent.click(screen.getByRole('button', { name: 'Replier : Volet' }))
    resize(400)
    resize(1000)
    expect(mounts.left).toBe(1)
    expect(mounts.leftUnmount).toBe(0)
  })
})
