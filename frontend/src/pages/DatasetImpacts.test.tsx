import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '../errors'
import { DatasetImpacts, impactsOfError } from './DatasetImpacts'

// Impacts d'une modification de dataset ; citations bloquantes (droits, verrou) :
// corrections de Gael du 05/12/2026 sur le ticket a35376b9.

describe('DatasetImpacts', () => {
  it('sans impact bloquant : la confirmation est proposée', () => {
    render(
      <DatasetImpacts
        impacts={[{ kind: 'definition', name: 'commande', effect: 'follows' }]}
        busy={false}
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.getByText(/« commande » : suit le renommage/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer quand même' })).toBeInTheDocument()
    expect(screen.queryByText('Bloquant')).not.toBeInTheDocument()
  })

  it('impacts bloquants : marqués à part, pas de « Enregistrer quand même », compte sans identifiant', () => {
    render(
      <DatasetImpacts
        impacts={[
          { kind: 'reference', name: 'Suivi_statut', effect: 'follows' },
          { kind: 'carto_object', name: 'flux/FLX-1', effect: 'locked' },
          { kind: 'definition', name: '', effect: 'forbidden', count: 2 },
        ]}
        busy={false}
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName(/Renommage impossible/)
    expect(screen.getAllByText('Bloquant')).toHaveLength(2)
    expect(screen.getByText(/« flux\/FLX-1 » : bloquant, importé et verrouillé/)).toBeInTheDocument()
    expect(screen.getByText(/2 élément\(s\) que vous ne pouvez pas consulter/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer quand même' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Annuler' })).toBeInTheDocument()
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
