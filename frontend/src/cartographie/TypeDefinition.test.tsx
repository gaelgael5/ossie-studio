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

// Cause B (ticket a4bc300a) : la saisie n'est plus remplacée par une relecture qui change la
// définition enregistrée, ni au retour de « Enregistrer » quand on a tapé pendant l'envoi.
describe('TypeDefinition : la saisie survit aux relectures', () => {
  beforeEach(() => vi.restoreAllMocks())

  function renderLive(saved: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const ui = (value: string) => (
      <QueryClientProvider client={client}>
        <TypeDefinition spaceId="s" branchId="b" slug="flux" saved={value} archimateDefinition="" readOnly={false} />
      </QueryClientProvider>
    )
    const view = render(ui(saved))
    return { relire: (value: string) => view.rerender(ui(value)) }
  }
  const box = () => screen.getByRole('textbox', { name: 'Définition' })

  it('une écriture faite ailleurs ne remplace pas la saisie ; l’avis le dit et « Recharger » la reprend', () => {
    const { relire } = renderLive('Ancienne')
    fireEvent.change(box(), { target: { value: 'Ma saisie' } })
    relire('Écrite ailleurs')
    expect(box()).toHaveValue('Ma saisie')
    expect(screen.getByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(box()).toHaveValue('Écrite ailleurs')
  })

  it('sans saisie en cours, la relecture montre la nouvelle valeur', () => {
    const { relire } = renderLive('Ancienne')
    relire('Écrite ailleurs')
    expect(box()).toHaveValue('Écrite ailleurs')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })

  it('une frappe faite pendant l’envoi est encore là au retour, sans avis', async () => {
    let answer: (v: { definition: string; revision: null }) => void = () => {}
    const save = vi.spyOn(api, 'saveCartoTypeDefinition').mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    const { relire } = renderLive('Ancienne')
    fireEvent.change(box(), { target: { value: 'Premier' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la définition' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith('s', 'b', 'flux', 'Premier'))
    fireEvent.change(box(), { target: { value: 'Premier et second' } })
    answer({ definition: 'Premier', revision: null })
    relire('Premier')
    await screen.findByRole('button', { name: 'Enregistrer la définition' })
    expect(box()).toHaveValue('Premier et second')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })
})
