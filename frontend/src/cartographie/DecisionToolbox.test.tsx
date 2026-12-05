import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { DecisionToolbox } from './DecisionToolbox'
import type { CartoDmnTool } from '../apiClient'

// Ticket 43d5f5f4 : la boîte à outils propose tous les objets de la cartographie (Gael :
// « par défaut tu mets tous les objets »), plus seulement ceux de l'ancienne table.

function tool(cle: string, nom: string, type: string, title: string): CartoDmnTool {
  return { cle, nom, type, ref: `${type}/${cle}`, element: 'inputData', icone: '', description: `${cle} · ${title}` }
}

describe('Boîte à outils d’une décision', () => {
  it('une cartographie d’applications et de processus : les objets sont proposés, à poser en donnée d’entrée', () => {
    const onPick = vi.fn()
    const groups = [
      {
        id: 'objets' as const,
        outils: [tool('APP-CRM', 'CRM', 'application', 'Application'), tool('PRC-VENTE', 'Vente', 'processus', 'Processus')],
      },
    ]
    render(<DecisionToolbox groups={groups} onPick={onPick} />)
    const box = screen.getByRole('complementary', { name: 'Boîte à outils' })
    expect(within(box).queryByText('Aucun objet à poser.')).not.toBeInTheDocument()
    within(box).getByRole('button', { name: 'Poser CRM (Donnée d’entrée)' }).click()
    expect(onPick).toHaveBeenCalledWith(groups[0].outils[0])
    expect(within(box).getByRole('button', { name: 'Poser Vente (Donnée d’entrée)' })).toBeInTheDocument()
  })

  it('une cartographie vide : « Aucun objet à poser »', () => {
    render(<DecisionToolbox groups={[]} onPick={() => undefined} />)
    expect(screen.getByText('Aucun objet à poser.')).toBeInTheDocument()
  })
})
