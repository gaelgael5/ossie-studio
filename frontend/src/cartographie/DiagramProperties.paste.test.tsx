import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DiagramPropertiesDialog } from './DiagramProperties'

// Une mise en page HTML collée dans la description d'un diagramme devient du Markdown
// (Gael, 18/12/2026). Une boutique en ligne inventée.

function setup(description = '') {
  const onApply = vi.fn()
  render(<DiagramPropertiesDialog title="Propriétés de la séquence" description={description} readOnly={false} onApply={onApply} onClose={() => undefined} />)
  return { onApply, area: screen.getByRole('textbox') as HTMLTextAreaElement }
}

const paste = (area: HTMLTextAreaElement, data: Record<string, string>) =>
  fireEvent.paste(area, { clipboardData: { getData: (type: string) => data[type] ?? '' } })

describe('description d’un diagramme : collage HTML', () => {
  it('le HTML du presse-papiers est collé en Markdown, à la place de la sélection', () => {
    const { area, onApply } = setup('Avant. Après.')
    area.setSelectionRange(7, 7)
    paste(area, { 'text/html': '<p>Paiement <b>requis</b></p>', 'text/plain': 'Paiement requis' })
    expect(area.value).toBe('Avant. Paiement **requis**Après.')
    fireEvent.click(screen.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith('Avant. Paiement **requis**Après.')
  })

  it('un texte brut à `<br/>` devient des retours à la ligne', () => {
    const { area } = setup()
    paste(area, { 'text/plain': 'Commande payée.<br/>Envoi sous 48 h.' })
    expect(area.value).toBe('Commande payée.\nEnvoi sous 48 h.')
  })

  it('une description déjà collée avec ses balises se convertit d’un bouton', () => {
    const { area } = setup('Commande payée.<br/>Envoi sous 48 h.')
    fireEvent.click(screen.getByRole('button', { name: 'Convertir le HTML en Markdown' }))
    expect(area.value).toBe('Commande payée.\nEnvoi sous 48 h.')
    expect(screen.queryByRole('button', { name: 'Convertir le HTML en Markdown' })).not.toBeInTheDocument()
  })
})
