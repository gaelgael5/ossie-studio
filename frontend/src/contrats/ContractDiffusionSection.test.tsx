import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDetail, ContratDiffusion } from '../apiClient'
import { ContractDiffusionSection } from './ContractDiffusionSection'

// Lien public d'un contrat (ticket a5207031). Exemple abstrait et inventé : « Contrat de
// test », secret factice.

const URL_BASE = '/api/spaces/s1/branches/b1/contrats/CTR-TEST/diffusion'
const PATH = '/public/contrats/SECRET_FACTICE'

const CONTRACT = {
  key: 'CTR-TEST', name: 'Contrat de test', format: 'fichiers', domain: 'tests', path: 'contrats/tests.ctr-test.contrat.yaml',
  versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
  tags: [], tag_vocabulary: [], versions: [], document_list: [], operations: [], flows: [], shareable: true,
} as ContratDetail

const LINK = { created_at: '2026-12-08T10:00:00Z', created_by: 'Personne A <a@example.test>' }

function setup(initial: ContratDiffusion) {
  const calls: string[] = []
  let state = initial
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (path === URL_BASE && method !== 'GET') {
        calls.push(method)
        state = method === 'POST' ? { ...state, link: { ...LINK, path: PATH } } : { ...state, link: null }
      }
      const answer = path === URL_BASE ? state : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ContractDiffusionSection spaceId="s1" branchId="b1" contract={CONTRACT} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Diffusion d’un contrat (ticket a5207031)', () => {
  it('qui lit le contrat voit le lien actif, par qui et quand, sans l’adresse ni les boutons', async () => {
    setup({ published: true, can_share: false, link: { ...LINK, path: null } })
    expect(await screen.findByText(/Lien public actif, créé par Personne A <a@example.test> le/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Adresse du lien public')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Désactiver le lien' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Créer le lien public' })).toBeNull()
  })

  it('sans lien et sans droit : aucun bouton', async () => {
    setup({ published: true, can_share: false, link: null })
    expect(await screen.findByText(/Aucun lien public/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Créer le lien public' })).toBeNull()
  })

  it('contrat non publié : la création est impossible et le dit', async () => {
    setup({ published: false, can_share: true, link: null })
    expect(await screen.findByText(/pas encore publié/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Créer le lien public' })).toBeDisabled()
  })

  it('avec « Contrats : diffuser » : créer après confirmation, copier, désactiver après confirmation', async () => {
    const user = userEvent.setup()
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    vi.stubGlobal('isSecureContext', true)
    const calls = setup({ published: true, can_share: true, link: null })

    await user.click(await screen.findByRole('button', { name: 'Créer le lien public' }))
    const ask = screen.getByRole('dialog', { name: 'Créer le lien public ?' })
    expect(ask).toHaveTextContent('« Contrat de test » sans compte')
    expect(calls).toEqual([])
    await user.click(within(ask).getByRole('button', { name: 'Créer le lien public' }))
    await waitFor(() => expect(calls).toEqual(['POST']))

    const url = `${window.location.origin}${PATH}`
    expect(await screen.findByLabelText('Adresse du lien public')).toHaveValue(url)
    expect(screen.getByRole('link', { name: 'Ouvrir' })).toHaveAttribute('href', url)
    expect(screen.getByRole('link', { name: 'Ouvrir' })).toHaveAttribute('rel', 'noreferrer')
    await user.click(screen.getByRole('button', { name: 'copier' }))
    expect(writeText).toHaveBeenCalledWith(url)

    await user.click(screen.getByRole('button', { name: 'Désactiver le lien' }))
    const confirm = screen.getByRole('dialog', { name: 'Désactiver le lien public ?' })
    expect(confirm).toHaveTextContent('une autre adresse sera créée')
    await user.click(within(confirm).getByRole('button', { name: 'Désactiver le lien' }))
    await waitFor(() => expect(calls).toEqual(['POST', 'DELETE']))
    expect(await screen.findByText(/Aucun lien public/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Adresse du lien public')).toBeNull()
  })
})
