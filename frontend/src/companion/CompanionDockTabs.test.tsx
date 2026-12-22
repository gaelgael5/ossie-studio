import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'

// Le volet droit porte des onglets (epic « Remarques », ticket 1) : la barre n'apparaît
// qu'avec deux onglets ; sans compagnon, le volet s'ouvre quand même pour les remarques.

const state = vi.hoisted(() => ({ value: null as Record<string, unknown> | null }))
vi.mock('./CompanionProvider', () => ({
  COMPANION_DEFAULT_WIDTH: 420,
  COMPANION_MIN_WIDTH: 320,
  useCompanion: () => state.value,
}))
vi.mock('./CompanionPanel', () => ({ CompanionPanel: () => <p>panneau du compagnon</p> }))
vi.mock('../remarks/RemarksPanel', () => ({ RemarksPanel: () => <p>panneau des remarques</p> }))

import { CompanionDock } from './CompanionDock'

function dock(patch: Record<string, unknown>) {
  const showTab = vi.fn()
  state.value = {
    companion: { label: 'Copilot' },
    open: true,
    width: 420,
    tabs: ['companion', 'remarks'],
    tab: 'companion',
    showTab,
    setOpen: vi.fn(),
    setWidth: vi.fn(),
    ...patch,
  }
  render(
    <CompanionDock>
      <p>page</p>
    </CompanionDock>,
  )
  return showTab
}

describe('Onglets du volet droit', () => {
  it('deux onglets : la barre, et un clic change d’onglet', () => {
    const showTab = dock({})
    expect(screen.getByRole('tab', { name: 'Copilot' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('tab', { name: 'Remarques' }))
    expect(showTab).toHaveBeenCalledWith('remarks')
    expect(screen.queryByText('panneau des remarques')).not.toBeInTheDocument()
  })

  it('sans compagnon : le volet des remarques seul, sans barre', () => {
    dock({ companion: null, tabs: ['remarks'], tab: 'remarks' })
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    expect(screen.getByText('panneau des remarques')).toBeInTheDocument()
    expect(screen.getByRole('complementary', { name: 'Remarques' })).toBeInTheDocument()
  })

  it('aucun onglet : pas de volet', () => {
    dock({ companion: null, tabs: [], open: false })
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
  })
})
