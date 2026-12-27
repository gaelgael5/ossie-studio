import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api } from '../apiClient'
import { RelationLabels } from './RelationLabels'
import type { CartoTypeLabel } from '../apiClient'

// Ticket 159bdc09 : les étiquettes des liens d'un type de relation dans les diagrammes.

function setup(saved: CartoTypeLabel[], readOnly = false) {
  const calls: { path: string; body?: string; method?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ path, body: init?.body as string | undefined, method: init?.method })
      const body = init?.method === 'PUT' ? { ...JSON.parse(String(init.body)), revision: 'r1' } : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RelationLabels
        spaceId="S"
        branchId="B"
        slug="interface"
        saved={saved}
        properties={[{ name: 'protocole', title: 'Protocole' }]}
        readOnly={readOnly}
      />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Étiquettes dans les diagrammes', () => {
  it('sans étiquette : le nom de la relation ; on règle Nom puis Protocole en couleur, puis on enregistre', async () => {
    const calls = setup([])
    expect(screen.getByText('Aucune étiquette : le nom de la relation s’affiche.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une étiquette' }))
    expect(screen.getByRole('combobox', { name: 'Valeur de l’étiquette 1' })).toHaveValue('$.nom')
    await user.click(screen.getByRole('button', { name: '+ Ajouter une étiquette' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Valeur de l’étiquette 2' }), 'Protocole')
    await user.click(screen.getAllByRole('checkbox', { name: 'Couleur' })[1])
    expect(screen.getByLabelText('Aperçu')).toHaveTextContent('Nom de la relation‹Protocole›')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe('/api/spaces/S/branches/B/cartographie/types/interface/etiquettes')
    expect(JSON.parse(put.body!)).toEqual({
      labels: [{ valeur: '$.nom' }, { valeur: '$.proprietes.protocole', couleur: '#0b6e6a' }],
    })
  })

  it('texte fixe, ordre et retrait', async () => {
    const calls = setup([{ valeur: '$.cle' }, { valeur: 'API' }])
    expect(screen.getByRole('textbox', { name: 'Texte de l’étiquette 2' })).toHaveValue('API')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Monter l’étiquette 2' }))
    await user.click(screen.getByRole('button', { name: 'Retirer l’étiquette 2' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({ labels: [{ valeur: 'API' }] })
  })

  it('fond et marges haute / basse en pixels (ticket bc74019b), montrés dans l’aperçu', async () => {
    const calls = setup([{ valeur: '$.nom' }, { valeur: '$.cle', fond: '#112233', marge_basse: 5 }])
    // Relues telles qu'enregistrées : rien à enregistrer.
    expect(screen.getByRole('button', { name: 'Enregistrer les étiquettes' })).toBeDisabled()
    expect(screen.getByRole('spinbutton', { name: 'Marge basse de l’étiquette 2 (px)' })).toHaveValue(5)
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('checkbox', { name: 'Fond' })[0])
    const top = screen.getByRole('spinbutton', { name: 'Marge haute de l’étiquette 1 (px)' })
    await user.clear(top)
    await user.type(top, '8')
    const first = screen.getByLabelText('Aperçu').querySelector('.carto-labels-preview-text') as HTMLElement
    expect(first.style.backgroundColor).not.toBe('')
    expect(first.style.marginTop).toBe('8px')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({
      labels: [
        { valeur: '$.nom', fond: '#fff3b0', marge_haute: 8 },
        { valeur: '$.cle', fond: '#112233', marge_basse: 5 },
      ],
    })
  })

  it('largeur en pixels (ticket 4500481f) : rangée, et montrée dans l’aperçu', async () => {
    const calls = setup([{ valeur: '$.nom' }])
    const user = userEvent.setup()
    const width = screen.getByRole('spinbutton', { name: 'Largeur de l’étiquette 1 (px, 90 par défaut)' })
    const preview = () => screen.getByLabelText('Aperçu').querySelector('.carto-labels-preview-text') as HTMLElement
    expect(preview().style.width).toBe('90px')
    await user.type(width, '250')
    expect(preview().style.width).toBe('250px')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({ labels: [{ valeur: '$.nom', largeur: 250 }] })
  })

  it('sans le droit de modifier : consultation seule', () => {
    setup([{ valeur: '$.nom', couleur: '#aa0000' }], true)
    expect(screen.getByRole('combobox', { name: 'Valeur de l’étiquette 1' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Enregistrer les étiquettes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Ajouter une étiquette' })).not.toBeInTheDocument()
  })
})

// Cause B (ticket a4bc300a) : la saisie survit à la relecture du type ; une frappe faite
// pendant l'envoi reste au retour.
describe('Étiquettes : la saisie survit aux relectures', () => {
  afterEach(() => vi.restoreAllMocks())
  function renderLive(saved: CartoTypeLabel[]) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const ui = (value: CartoTypeLabel[]) => (
      <QueryClientProvider client={client}>
        <RelationLabels spaceId="S" branchId="B" slug="interface" saved={value} properties={[]} readOnly={false} />
      </QueryClientProvider>
    )
    const view = render(ui(saved))
    return { relire: (value: CartoTypeLabel[]) => view.rerender(ui(value)) }
  }
  const text = () => screen.getByRole('textbox', { name: 'Texte de l’étiquette 1' })

  it('une écriture faite ailleurs ne remplace pas la saisie ; l’avis le dit', async () => {
    const { relire } = renderLive([{ valeur: 'API' }])
    const user = userEvent.setup()
    await user.type(text(), ' REST')
    relire([{ valeur: 'API' }, { valeur: '$.nom' }])
    expect(text()).toHaveValue('API REST')
    expect(screen.getByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    let answer: (v: { labels: CartoTypeLabel[]; revision: null }) => void = () => {}
    const save = vi.spyOn(api, 'saveCartoTypeLabels').mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    const { relire } = renderLive([{ valeur: 'API' }])
    const user = userEvent.setup()
    await user.type(text(), ' REST')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les étiquettes' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(text(), ' v2')
    answer({ labels: [{ valeur: 'API REST' }], revision: null })
    relire([{ valeur: 'API REST' }])
    await screen.findByRole('button', { name: 'Enregistrer les étiquettes' })
    expect(text()).toHaveValue('API REST v2')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })
})
