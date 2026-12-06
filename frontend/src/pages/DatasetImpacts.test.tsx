import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ApiRequestError } from '../errors'
import { confirmable, DatasetImpacts, impactsOfError } from './DatasetImpacts'

// Impacts d'une modification de dataset ; citations bloquantes (droits, verrou) :
// corrections de Gael du 05/12/2026 sur le ticket a35376b9.

describe('DatasetImpacts', () => {
  // Gael, 06/12/2026 : la liste n'a plus ses propres boutons ; elle renvoie au bouton
  // principal de la fenêtre.
  it('sans impact bloquant : la liste renvoie au bouton de la fenêtre, sans bouton à elle', () => {
    render(
      <DatasetImpacts
        impacts={[{ kind: 'definition', name: 'commande', effect: 'follows' }]}
      />,
    )
    expect(screen.getByText(/« commande » : suit le renommage/)).toBeInTheDocument()
    expect(screen.getByText(/Confirmez avec le bouton en bas de la fenêtre/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByText('Bloquant')).not.toBeInTheDocument()
  })

  it('impacts bloquants : marqués à part, sans invitation à confirmer, compte sans identifiant', () => {
    render(
      <DatasetImpacts
        impacts={[
          { kind: 'reference', name: 'Suivi_statut', effect: 'follows' },
          { kind: 'carto_object', name: 'flux/FLX-1', effect: 'locked' },
          { kind: 'definition', name: '', effect: 'forbidden', count: 2 },
        ]}
      />,
    )
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName(/Renommage impossible/)
    expect(screen.getAllByText('Bloquant')).toHaveLength(2)
    expect(screen.getByText(/« flux\/FLX-1 » : bloquant, importé et verrouillé/)).toBeInTheDocument()
    expect(screen.getByText(/2 élément\(s\) que vous ne pouvez pas consulter/)).toBeInTheDocument()
    expect(screen.queryByText(/Confirmez avec le bouton/)).not.toBeInTheDocument()
  })

  it('confirmable : seulement des impacts montrés et sans citation bloquante', () => {
    expect(confirmable(null)).toBe(false)
    expect(confirmable([{ kind: 'reference', name: 'r', effect: 'follows' }])).toBe(true)
    expect(confirmable([{ kind: 'carto_object', name: 'f', effect: 'locked' }])).toBe(false)
  })

  it('impactsOfError : confirmation et refus portent les impacts, les autres erreurs non', () => {
    const impacts = [{ kind: 'carto_object', name: '', effect: 'forbidden', count: 1 }]
    for (const code of ['dataset_change_impacts', 'dataset_rename_forbidden', 'dataset_rename_locked']) {
      expect(impactsOfError(new ApiRequestError({ error: code, error_args: { impacts } }, 409))).toEqual(impacts)
    }
    expect(impactsOfError(new ApiRequestError({ error: 'dataset_name_taken' }, 409))).toBeNull()
    expect(impactsOfError(new Error('x'))).toBeNull()
  })
})
