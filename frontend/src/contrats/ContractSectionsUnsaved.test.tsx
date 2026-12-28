import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useState, type ReactElement } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Link, RouterProvider, createMemoryRouter } from 'react-router'
import '../i18n'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { UnsavedProvider } from '../referentiels/unsaved'
import { ContractDescriptionSection } from './ContractDescriptionSection'
import { ContractDomainSection } from './ContractDomainSection'
import { Dialog, useChangedSinceOpen } from './FilesDialogs'

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : les sections de la
// fiche d'un contrat qui s'enregistrent par leur propre bouton se déclarent à la garde de la
// fiche (`UnsavedProvider` de ContratPage).

vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label, onChange }: { initial: string; label: string; onChange?: (markdown: string) => void }) {
    return <textarea aria-label={label} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
  },
}))
vi.mock('../companion/CompanionProvider', () => ({ useCompanion: () => null }))

function contract(over: Partial<ContratDetail> = {}): ContratDetail {
  return {
    key: 'CTR-A', name: 'A', format: 'openapi', domain: 'ventes', domain_label: 'Ventes', path: 'contrats/ventes.ctr-a.contrat.yaml',
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
    tags: [], tag_vocabulary: [], owner: null, description: 'Le catalogue.',
    versions: [], document_list: [], operations: [], flows: [],
    ...over,
  } as ContratDetail
}

function setup(section: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(
    [
      {
        path: '/contrat',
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
    { initialEntries: ['/contrat'] },
  )
  render(<RouterProvider router={router} />)
  return router
}

const leave = () => fireEvent.click(screen.getByRole('link', { name: 'ailleurs' }))
const guardDialog = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(api, 'listContrats').mockResolvedValue({
    contracts: [],
    domains: [
      { slug: 'ventes', label: 'Ventes', contracts: 1 },
      { slug: 'achats', label: 'Achats', contracts: 0 },
    ],
  } as never)
})

describe('fiche d’un contrat : garde de sortie de la description', () => {
  const description = (editable = true) => (
    <ContractDescriptionSection spaceId="s1" branchId="b1" contract={contract()} editable={editable} />
  )
  const edit = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Modifier la description' }))
    fireEvent.change(await screen.findByRole('textbox', { name: 'Description' }), { target: { value: 'Ma saisie' } })
  }

  it('description modifiée : la fenêtre s’ouvre ; « Rester » garde la saisie', async () => {
    const router = setup(description())
    await edit()
    leave()
    const dialog = guardDialog()!
    expect(within(dialog).getByText('Description')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(router.state.location.pathname).toBe('/contrat')
    expect(screen.getByRole('textbox', { name: 'Description' })).toHaveValue('Ma saisie')
  })

  it('« Enregistrer et quitter » refusé : on reste, la saisie et l’erreur sont visibles', async () => {
    vi.spyOn(api, 'saveContratDescription').mockRejectedValue(new Error('réseau coupé'))
    const router = setup(description())
    await edit()
    leave()
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(guardDialog()).toBeNull())
    expect(router.state.location.pathname).toBe('/contrat')
    expect(screen.getByRole('textbox', { name: 'Description' })).toHaveValue('Ma saisie')
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('« Enregistrer et quitter » réussi ouvre la page demandée', async () => {
    const save = vi.spyOn(api, 'saveContratDescription').mockResolvedValue(contract({ description: 'Ma saisie' }))
    const router = setup(description())
    await edit()
    leave()
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/ailleurs'))
    expect(save).toHaveBeenCalledWith('s1', 'b1', 'CTR-A', 'Ma saisie')
  })

  it('éditeur ouvert sans changement : aucune fenêtre', async () => {
    const router = setup(description())
    fireEvent.click(screen.getByRole('button', { name: 'Modifier la description' }))
    await screen.findByRole('textbox', { name: 'Description' })
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })
})

describe('fiche d’un contrat : garde de sortie du domaine', () => {
  const domain = (editable = true) => <ContractDomainSection spaceId="s1" branchId="b1" contract={contract()} editable={editable} />

  it('autre domaine choisi : la fenêtre s’ouvre ; « Quitter sans enregistrer » ne déplace rien', async () => {
    const move = vi.spyOn(api, 'moveContrat')
    const router = setup(domain())
    await screen.findByRole('option', { name: 'Achats' })
    fireEvent.change(screen.getByRole('combobox', { name: 'Domaine' }), { target: { value: 'achats' } })
    leave()
    expect(within(guardDialog()!).getByText('Domaine')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/ailleurs'))
    expect(move).not.toHaveBeenCalled()
  })

  it('domaine revenu au domaine enregistré : aucune fenêtre', async () => {
    const router = setup(domain())
    await screen.findByRole('option', { name: 'Achats' })
    const select = screen.getByRole('combobox', { name: 'Domaine' })
    fireEvent.change(select, { target: { value: 'achats' } })
    fireEvent.change(select, { target: { value: 'ventes' } })
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })
})

describe('fiche d’un contrat : quitter la page avec une fenêtre de saisie ouverte', () => {
  function Window({ save }: { save: () => Promise<unknown> }) {
    const [name, setName] = useState('')
    const dirty = useChangedSinceOpen({ name })
    return (
      <Dialog title="Nouveau fichier" busy={false} canSave error={null} onSave={() => undefined} onClose={() => undefined} guard={{ dirty, save }}>
        <input aria-label="Nom" value={name} onChange={(e) => setName(e.target.value)} />
      </Dialog>
    )
  }

  it('la garde de la page nomme la fenêtre ; « Enregistrer et quitter » passe par son enregistrement', async () => {
    const save = vi.fn(() => Promise.resolve())
    const router = setup(<Window save={save} />)
    fireEvent.change(screen.getByRole('textbox', { name: 'Nom' }), { target: { value: 'FICHIER_C' } })
    leave()
    expect(within(guardDialog()!).getByText('Nouveau fichier')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/ailleurs'))
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('fenêtre ouverte sans saisie : aucune fenêtre', () => {
    const router = setup(<Window save={() => Promise.resolve()} />)
    leave()
    expect(guardDialog()).toBeNull()
    expect(router.state.location.pathname).toBe('/ailleurs')
  })
})
