import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, RouterProvider, createMemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DmnSettingsPage } from './DmnSettingsPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// L'écran « Personnalisation des diagrammes DMN » (ticket 78636c31), contre une API simulée.
const URL = '/api/spaces/s1/branches/b1/cartographie/personnalisation/dmn'
const ROWS = [
  { archimate: 'BusinessObject', label: 'Objet métier', types: [{ slug: 'document-metier', title: 'Document métier' }] },
  { archimate: 'Principle', label: 'Principe', types: [{ slug: 'principe', title: 'Principe' }] },
]
let answer: Record<string, unknown>
const puts: unknown[] = []
// L'écran exige `cartographie:write` dans l'espace regardé (ticket 86c29891).
let spaceCaps: string[] = []

beforeEach(() => {
  puts.length = 0
  spaceCaps = ['cartographie:read', 'cartographie:write']
  answer = { path: 'cartographie/personnalisation/dmn.yaml', reglages: { admis: {}, styles: {} }, types: ROWS, absents: [], problems: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const json = (body: unknown) => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      if (url === '/api/session') return json({ authenticated: true, capabilities: [], space_capabilities: ['cartographie:write'] })
      if (url === '/api/spaces/s1/me') return json({ capabilities: spaceCaps })
      if (url === URL && init?.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        puts.push(body)
        answer = { ...answer, reglages: body }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
})
afterEach(() => vi.unstubAllGlobals())

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DmnSettingsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const admitted = () => screen.getByRole('region', { name: 'Objets admis par élément DMN' })

describe('Personnalisation des diagrammes DMN (ticket 78636c31)', () => {
  it('sans `cartographie:write` dans cet espace : un message, ni lecture ni « Enregistrer » (ticket 86c29891)', async () => {
    // L'union de la session ouvre la page (menu), pas l'écriture dans cet espace.
    spaceCaps = ['cartographie:read']
    setup()
    expect(await screen.findByText('Vos droits ne permettent pas de modifier cet écran dans cet espace.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    const calls = (fetch as unknown as { mock: { calls: [string][] } }).mock.calls.map(([url]) => url)
    expect(calls).not.toContain(URL)
  })

  it('sans réglage : chaque élément admet tous les objets ; « Enregistrer » inactif (critère 1)', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Personnalisation des diagrammes DMN' })
    expect(within(admitted()).getAllByText('tous les objets')).toHaveLength(4)
    expect(within(admitted()).getByText('Document métier')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(screen.getByRole('link', { name: 'Aide' })).toHaveAttribute('href', expect.stringContaining('Cartographie-Personnalisation-DMN'))
  })

  it('restreindre les données d’entrée aux objets métier, puis enregistrer (critère 2)', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Objet métier admis en Donnée d’entrée' }))
    expect(within(admitted()).getAllByText('tous les objets')).toHaveLength(3)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ admis: { input_data: ['BusinessObject'] }, styles: {} }]))
  })

  it('style d’un type : couleur au sélecteur, motif, et retour au standard (critères 6 à 8)', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Fond de Objet métier' }))
    expect(screen.getByLabelText('Fond de Objet métier')).toHaveAttribute('type', 'color')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Motif de trait de Objet métier' }), 'dashed')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ admis: {}, styles: { BusinessObject: { fond: '#ffffff', motif: 'dashed' } } }]))
    await user.click(await screen.findByRole('button', { name: 'Retirer : Fond de Objet métier' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Motif de trait de Objet métier' }), '')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts[1]).toEqual({ admis: {}, styles: {} }))
  })

  it('un type réglé absent de la cartographie est signalé et se retire (critère 9)', async () => {
    answer = { ...answer, reglages: { admis: { decision: ['Goal', 'Principle'] }, styles: {} }, absents: ['Goal'] }
    setup()
    const user = userEvent.setup()
    const absent = await screen.findByRole('region', { name: 'Types réglés absents de la cartographie' })
    await user.click(within(absent).getByRole('button', { name: 'Retirer Goal' }))
    expect(screen.queryByRole('region', { name: 'Types réglés absents de la cartographie' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ admis: { decision: ['Principle'] }, styles: {} }]))
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : quitter l'écran avec
// un réglage non enregistré le demande.
describe('Personnalisation des diagrammes DMN : garde de sortie', () => {
  function setupRouted() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const router = createMemoryRouter(
      [
        {
          path: '/dmn',
          element: (
            <QueryClientProvider client={client}>
              <DmnSettingsPage />
            </QueryClientProvider>
          ),
        },
        { path: '/cartographie/decisions', element: <p>décisions</p> },
        { path: '*', element: <p>ailleurs</p> },
      ],
      { initialEntries: ['/dmn'] },
    )
    render(<RouterProvider router={router} />)
    return router
  }
  const guardDialog = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })
  const box = () => screen.findByRole('checkbox', { name: 'Objet métier admis en Donnée d’entrée' })

  it('une case cochée : « Retour » ouvre la fenêtre ; « Rester » garde la saisie', async () => {
    const router = setupRouted()
    const user = userEvent.setup()
    await user.click(await box())
    await user.click(screen.getAllByRole('link', { name: /décisions/i }).at(-1)!)
    expect(guardDialog()).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(router.state.location.pathname).toBe('/dmn')
    expect(await box()).toBeChecked()
  })

  it('« Enregistrer et quitter » enregistre puis ouvre la page demandée', async () => {
    const router = setupRouted()
    const user = userEvent.setup()
    await user.click(await box())
    await user.click(screen.getAllByRole('link', { name: /décisions/i }).at(-1)!)
    await user.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/dmn'))
    expect(puts).toEqual([{ admis: { input_data: ['BusinessObject'] }, styles: {} }])
  })

  it('case cochée puis décochée : aucune fenêtre', async () => {
    const router = setupRouted()
    const user = userEvent.setup()
    await user.click(await box())
    await user.click(await box())
    await user.click(screen.getAllByRole('link', { name: /décisions/i }).at(-1)!)
    expect(guardDialog()).toBeNull()
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/dmn'))
  })

  it('enregistré puis quitté : aucune fenêtre', async () => {
    const router = setupRouted()
    const user = userEvent.setup()
    await user.click(await box())
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled())
    await user.click(screen.getAllByRole('link', { name: /décisions/i }).at(-1)!)
    expect(guardDialog()).toBeNull()
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/dmn'))
  })
})
