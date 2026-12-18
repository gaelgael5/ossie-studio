import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import '../i18n'
import { OwnerBadge, canManage } from './ConnectionOwnership'

// Connexions par personne (Gael, 08/12/2026). Elles ne se partagent pas (ticket d6c0e8f2) :
// ce qui se partage, ce sont les connexions d'un espace.

describe('ConnectionOwnership', () => {
  it('dit à qui est la connexion, sans aucune mention de partage', () => {
    render(
      <>
        <OwnerBadge connection={{ owner: 'me', can_manage: true }} />
        <OwnerBadge connection={{ owner: 'application', can_manage: false }} />
      </>,
    )
    expect(screen.getByText('à moi')).toBeInTheDocument()
    expect(screen.getByText('application')).toBeInTheDocument()
    expect(screen.queryByText(/partag/i)).not.toBeInTheDocument()
    expect(canManage({ can_manage: false })).toBe(false)
    expect(canManage({})).toBe(true)
  })
})
