import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactElement } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Link, RouterProvider, createMemoryRouter } from 'react-router'
import '../i18n'
import { api } from '../apiClient'
import { UnsavedProvider } from '../referentiels/unsaved'
import { RelationLabels } from './RelationLabels'
import { TypeDefinition } from './TypeDefinition'
import { TypePresentations } from './TypePresentations'
import { TypeViews } from './TypeViews'

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : les sections de la
// page d'un type qui s'enregistrent par leur propre bouton se déclarent à la garde de la page.

function setup(section: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(
    [
      {
        path: '/type',
        element: (
          <QueryClientProvider client={client}>
            <UnsavedProvider>
              <Link to="/ailleurs">ailleurs</Link>
              {section}
            </UnsavedProvider>
          </QueryClientProvider>
        ),
      },
      { path: '/ailleurs', element: <p>page ailleurs</p> },
    ],
    { initialEntries: ['/type'] },
  )
  render(<RouterProvider router={router} />)
  return router
}

const leave = () => fireEvent.click(screen.getByRole('link', { name: 'ailleurs' }))
const guardDialog = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })
const types = [{ slug: 'flux', title: 'Flux' }]

const definition = (readOnly = false) => (
  <TypeDefinition spaceId="s" branchId="b" slug="flux" saved="Ancienne" archimateDefinition="" readOnly={readOnly} />
)
const labels = (readOnly = false) => <RelationLabels spaceId="s" branchId="b" slug="flux" saved={[]} properties={[]} readOnly={readOnly} />
const views = () => <TypeViews spaceId="s" branchId="b" slug="processus" saved={[]} relationTypes={types} objectTypes={types} readOnly={false} />
const presentations = () => (
  <TypePresentations spaceId="s" branchId="b" slug="processus" saved={[]} relationTypes={types} objectTypes={types} readOnly={false} />
)

describe('page d’un type : garde de sortie des sections', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('définition modifiée : la fenêtre s’ouvre ; « Rester » garde la saisie', () => {
    const router = setup(definition())
    fireEvent.change(screen.getByRole('textbox', { name: 'Définition' }), { target: { value: 'Ma saisie' } })
    leave()
    expect(guardDialog()).toBeInTheDocument()
    expect(within(guardDialog()!).getByRole('listitem')).toHaveTextContent('Définition')
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(router.state.location.pathname).toBe('/type')
    expect(screen.getByRole('textbox', { name: 'Définition' })).toHaveValue('Ma saisie')
  })

  it('définition : « Enregistrer et quitter » réussi ouvre la page demandée', async () => {
    const save = vi.spyOn(api, 'saveCartoTypeDefinition').mockResolvedValue({ definition: 'Ma saisie', revision: null })
    const router = setup(definition())
    fireEvent.change(screen.getByRole('textbox', { name: 'Définition' }), { target: { value: 'Ma saisie' } })
    leave()
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/ailleurs'))
    expect(save).toHaveBeenCalledWith('s', 'b', 'flux', 'Ma saisie')
  })

  it('définition : « Enregistrer et quitter » refusé laisse sur l’écran, saisie intacte, erreur visible', async () => {
    vi.spyOn(api, 'saveCartoTypeDefinition').mockRejectedValue(new Error('réseau coupé'))
    const router = setup(definition())
    fireEvent.change(screen.getByRole('textbox', { name: 'Définition' }), { target: { value: 'Ma saisie' } })
    leave()
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(guardDialog()).toBeNull())
    expect(router.state.location.pathname).toBe('/type')
    expect(screen.getByRole('textbox', { name: 'Définition' })).toHaveValue('Ma saisie')
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('définition revenue à la valeur enregistrée, ou lecture seule : aucune fenêtre', () => {
    const router = setup(definition())
    const box = screen.getByRole('textbox', { name: 'Définition' })
    fireEvent.change(box, { target: { value: 'Ma saisie' } })
    fireEvent.change(box, { target: { value: 'Ancienne' } })
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })

  it('étiquettes modifiées : la fenêtre s’ouvre ; « Quitter sans enregistrer » ouvre la page demandée', async () => {
    const save = vi.spyOn(api, 'saveCartoTypeLabels')
    const router = setup(labels())
    fireEvent.click(screen.getByRole('button', { name: '+ Ajouter une étiquette' }))
    leave()
    expect(guardDialog()).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/ailleurs'))
    expect(save).not.toHaveBeenCalled()
  })

  it('étiquettes : après un enregistrement réussi, aucune fenêtre', async () => {
    vi.spyOn(api, 'saveCartoTypeLabels').mockResolvedValue({ labels: [], revision: null } as never)
    const router = setup(labels())
    fireEvent.click(screen.getByRole('button', { name: '+ Ajouter une étiquette' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer les étiquettes' })).toBeEnabled())
    // La relecture rendrait la liste enregistrée ; ici le serveur ne relit rien : la saisie
    // envoyée est retirée, l'écran repart de la lecture (vide), rien n'est en attente.
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })

  it('étiquettes en lecture seule : aucune fenêtre', () => {
    const router = setup(labels(true))
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })

  it('vues modifiées : la fenêtre s’ouvre', () => {
    setup(views())
    fireEvent.click(screen.getByRole('button', { name: '+ Ajouter une vue' }))
    leave()
    expect(guardDialog()).toBeInTheDocument()
    expect(within(guardDialog()!).getByRole('listitem')).toHaveTextContent('Vues des relations')
  })

  it('présentation modifiée : la fenêtre s’ouvre', () => {
    setup(presentations())
    fireEvent.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    leave()
    expect(guardDialog()).toBeInTheDocument()
    expect(within(guardDialog()!).getByRole('listitem')).toHaveTextContent('Présentation dans la fiche des objets')
  })
})
