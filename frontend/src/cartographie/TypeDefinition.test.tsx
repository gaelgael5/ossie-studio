import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import '../i18n'
import { api } from '../apiClient'
import { TypeDefinition } from './TypeDefinition'

// Ticket 46a0d9b1 : la définition propre au type, enregistrée par son propre bouton ;
// vide, la définition d'ArchiMate est rappelée.

function renderIt(saved = '', readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TypeDefinition spaceId="s" branchId="b" slug="flux" saved={saved} archimateDefinition="Un comportement transmet." readOnly={readOnly} />
    </QueryClientProvider>,
  )
}

describe('TypeDefinition', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('rappelle la définition ArchiMate quand le type n’a pas la sienne', () => {
    renderIt()
    expect(screen.getByText(/Définition ArchiMate montrée/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Enregistrer la définition' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('enregistre le texte saisi, sans les espaces autour', async () => {
    const save = vi.spyOn(api, 'saveCartoTypeDefinition').mockResolvedValue({ definition: 'Échange', revision: null })
    renderIt()
    fireEvent.change(screen.getByRole('textbox', { name: 'Définition' }), { target: { value: '  Échange  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la définition' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith('s', 'b', 'flux', 'Échange'))
  })

  it('en lecture seule : ni saisie ni bouton', () => {
    renderIt('Échange', true)
    expect((screen.getByRole('textbox', { name: 'Définition' }) as HTMLTextAreaElement).disabled).toBe(true)
    expect(screen.queryByRole('button', { name: 'Enregistrer la définition' })).toBeNull()
  })
})
