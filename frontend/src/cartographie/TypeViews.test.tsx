import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api } from '../apiClient'
import type { CartoObjectDetail, CartoView } from '../apiClient'
import { ObjectViews, TypeViews } from './TypeViews'
import { VIEW_FORMATS } from './viewFormats'

// Ticket 9dcdab3d : le bloc « Vues des relations », à part des présentations.

const BOUSSOLE: CartoView = { format: 'boussole', titre: 'Flux', niveaux: [{ relation: 'compose' }] }
const RADAR: CartoView = { format: 'radar', axes: 3 }

function stub(calls: { method?: string; body?: string }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((_path: string, init?: RequestInit) => {
      calls.push({ method: init?.method, body: init?.body as string | undefined })
      const body = init?.method === 'PUT' ? { ...JSON.parse(String(init.body)), revision: 'r1' } : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
}

function block(saved: CartoView[], readOnly = false) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TypeViews spaceId="S" branchId="B" slug="chaine" saved={saved} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[]} readOnly={readOnly} />
    </QueryClientProvider>,
  )
}

describe('Bloc « Vues des relations » (ticket 9dcdab3d)', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    delete VIEW_FORMATS.essai
  })

  it('sans format livré : aucune vue, ajout désactivé avec une indication', () => {
    const delivered = { ...VIEW_FORMATS }
    for (const key of Object.keys(VIEW_FORMATS)) delete VIEW_FORMATS[key]
    try {
      block([])
      expect(screen.getByRole('button', { name: '+ Ajouter une vue' })).toBeDisabled()
      expect(screen.getByText('Aucun format de vue n’est encore disponible.')).toBeInTheDocument()
    } finally {
      Object.assign(VIEW_FORMATS, delivered)
    }
  })

  it('sans vue : la phrase le dit', () => {
    block([])
    expect(screen.getByRole('region', { name: 'Vues des relations' })).toHaveTextContent('Aucune vue.')
  })

  it('un format inconnu est montré, déplacé, et renvoyé tel quel (critère 2)', async () => {
    const calls: { method?: string; body?: string }[] = []
    stub(calls)
    block([BOUSSOLE, RADAR])
    expect(screen.getByText('Format « boussole » inconnu de cet écran : conservé tel quel')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Titre de la vue 1' })).toBeDisabled()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Monter la vue 2' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [RADAR, BOUSSOLE] })
  })

  it('sans le droit de modifier : le bloc se consulte sans se modifier (critère 4)', () => {
    block([BOUSSOLE], true)
    expect(screen.queryByRole('button', { name: '+ Ajouter une vue' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer les vues' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer la vue 1' })).not.toBeInTheDocument()
  })

  it('un format livré : ajout, éditeur du format, réglage incomplet, titre nettoyé à l’enregistrement', async () => {
    VIEW_FORMATS.essai = {
      label: 'cartoViewsTitle',
      create: () => ({ format: 'essai', relation: '' }),
      Editor: ({ view, rank, onChange }) => (
        <input aria-label={`Relation de l’essai ${rank}`} value={String(view.relation ?? '')} onChange={(e) => onChange({ ...view, relation: e.target.value })} />
      ),
      Render: () => null,
      incomplete: (view) => !view.relation,
    }
    const calls: { method?: string; body?: string }[] = []
    stub(calls)
    block([{ format: 'essai', relation: '' }])
    const user = userEvent.setup()
    expect(screen.getByRole('combobox', { name: 'Format de la vue 1' })).toHaveValue('essai')
    const save = screen.getByRole('button', { name: 'Enregistrer les vues' })
    expect(save).toBeDisabled()
    await user.type(screen.getByRole('textbox', { name: 'Relation de l’essai 1' }), 'compose')
    await user.type(screen.getByRole('textbox', { name: 'Titre de la vue 1' }), '  Croisement ')
    await user.click(save)
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [{ format: 'essai', relation: 'compose', titre: 'Croisement' }] })
  })
})

describe('Vues dans la fiche d’un objet (ticket 9dcdab3d)', () => {
  afterEach(() => {
    delete VIEW_FORMATS.essai
  })

  it('une zone par vue d’un format connu, dans l’ordre, en-tête : titre sinon nom du format', () => {
    VIEW_FORMATS.essai = {
      label: 'cartoViewsTitle',
      create: () => ({ format: 'essai' }),
      Editor: () => null,
      Render: ({ detail, view }) => <p>{`Contenu ${String(view.n)} de ${detail.key}`}</p>,
    }
    const detail = { key: 'VEL', vues: [{ format: 'essai', titre: 'Premier', n: 1 }, BOUSSOLE, { format: 'essai', n: 2 }] } as unknown as CartoObjectDetail
    render(<ObjectViews detail={detail} />)
    const zones = screen.getAllByRole('region')
    expect(zones.map((z) => z.getAttribute('aria-label'))).toEqual(['Premier', 'Vues des relations'])
    expect(zones[0]).toHaveTextContent('Contenu 1 de VEL')
    expect(zones[1]).toHaveTextContent('Contenu 2 de VEL')
  })
})

// Cause B (ticket a4bc300a) : une vue ajoutée et non enregistrée survit à la relecture du
// type ; une frappe faite pendant l'envoi reste au retour.
describe('Vues des relations : la saisie survit aux relectures', () => {
  const ESSAI: CartoView = { format: 'essai', relation: 'compose' }
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    delete VIEW_FORMATS.essai
  })
  function renderLive(saved: CartoView[]) {
    VIEW_FORMATS.essai = {
      label: 'cartoViewsTitle',
      create: () => ({ format: 'essai', relation: 'compose' }),
      Editor: () => null,
      Render: () => null,
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const ui = (value: CartoView[]) => (
      <QueryClientProvider client={client}>
        <TypeViews spaceId="S" branchId="B" slug="chaine" saved={value} relationTypes={[]} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>
    )
    const view = render(ui(saved))
    return { relire: (value: CartoView[]) => view.rerender(ui(value)) }
  }
  const title = (rank: number) => screen.getByRole('textbox', { name: `Titre de la vue ${rank}` })

  it('une vue ajoutée reste après une écriture faite ailleurs ; l’avis le dit', async () => {
    const { relire } = renderLive([ESSAI])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une vue' }))
    await user.type(title(2), 'Flux sortants')
    relire([{ ...ESSAI, titre: 'Écrite ailleurs' }])
    expect(title(2)).toHaveValue('Flux sortants')
    expect(screen.getByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    let answer: (v: { vues: CartoView[]; revision: null }) => void = () => {}
    const save = vi.spyOn(api, 'saveCartoViews').mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    const { relire } = renderLive([ESSAI])
    const user = userEvent.setup()
    await user.type(title(1), 'Flux')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(title(1), ' sortants')
    const sent = { ...ESSAI, titre: 'Flux' }
    answer({ vues: [sent], revision: null })
    relire([sent])
    await screen.findByRole('button', { name: 'Enregistrer les vues' })
    expect(title(1)).toHaveValue('Flux sortants')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })
})
