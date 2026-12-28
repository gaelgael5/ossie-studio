import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api } from '../apiClient'
import type { CartoPresentation } from '../apiClient'
import { TypePresentations } from './TypePresentations'

// Cause B (ticket a4bc300a) : la présentation des objets reliés garde la saisie quand le type
// est relu, et une frappe faite pendant l'envoi reste au retour.

const ROW: CartoPresentation = { format: 'chevrons', relation: 'compose', sens: 'sortantes' }

function renderLive(saved: CartoPresentation[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') })),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const ui = (value: CartoPresentation[]) => (
    <QueryClientProvider client={client}>
      <TypePresentations
        spaceId="S"
        branchId="B"
        slug="application"
        saved={value}
        relationTypes={[{ slug: 'compose', title: 'Compose' }]}
        objectTypes={[]}
        readOnly={false}
      />
    </QueryClientProvider>
  )
  const view = render(ui(saved))
  return { relire: (value: CartoPresentation[]) => view.rerender(ui(value)) }
}
const title = (rank: number) => screen.getByRole('textbox', { name: `Titre du bloc de la présentation ${rank}` })

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Présentation des objets reliés : la saisie survit aux relectures', () => {
  it('une écriture faite ailleurs ne remplace pas la saisie ; l’avis le dit', async () => {
    const { relire } = renderLive([ROW])
    const user = userEvent.setup()
    await user.type(title(1), 'Composants')
    relire([ROW, { ...ROW, sens: 'entrantes' }])
    expect(title(1)).toHaveValue('Composants')
    expect(screen.getByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    let answer: (v: { presentations: CartoPresentation[]; revision: null }) => void = () => {}
    const save = vi.spyOn(api, 'saveCartoPresentations').mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    const { relire } = renderLive([ROW])
    const user = userEvent.setup()
    await user.type(title(1), 'Compo')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(title(1), 'sants')
    const sent = { ...ROW, titre: 'Compo' }
    answer({ presentations: [sent], revision: null })
    relire([sent])
    await screen.findByRole('button', { name: 'Enregistrer la présentation' })
    expect(title(1)).toHaveValue('Composants')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })
})
