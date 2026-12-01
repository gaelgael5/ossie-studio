import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoMatrixData, CartoObjectDetail, CartoTreeTag, CartoView } from '../apiClient'
import { MATRIX_TIERS } from './MatrixView'
import { contrast } from './tagPalette'
import { ObjectViews, TypeViews } from './TypeViews'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket a6024b5f : sous-capacités groupées par étape en lignes, applications qui les
// supportent en colonnes (données calculées par le serveur, données telles quelles).

function obj(type: string, key: string, name: string): CartoTreeTag {
  return { ref: `${type}/${key}`, key, name, type, type_title: type, documentation: `Doc **${name}**` }
}

const rel = (key: string, label = key) => ({ ...obj('supporte', key, key), label })

const MATRIX: CartoMatrixData = {
  groupes: [obj('etape', 'E2', 'Collecte'), obj('etape', 'E1', 'Conception')],
  lignes: [
    { ...obj('etape', 'S3', 'Tournées'), groupe: 0 },
    { ...obj('etape', 'S2', 'Analyse'), groupe: 1 },
    { ...obj('etape', 'S1', 'Mesure'), groupe: 1 },
  ],
  colonnes: [obj('application', 'CRM', 'CRM'), obj('application', 'PAIE', 'Paie'), obj('application', 'ERP', 'ERP')],
  cases: [
    { ligne: 0, colonne: 0, relations: [rel('P4')] },
    { ligne: 1, colonne: 0, relations: [rel('P3')] },
    { ligne: 2, colonne: 1, relations: [rel('P1', 'calcul'), rel('P2', 'contrôle')] },
    { ligne: 2, colonne: 2, relations: [rel('P5'), rel('P6'), rel('P7'), rel('P8')] },
  ],
  tronque: false,
}

const VIEW: CartoView = { format: 'matrice', titre: 'Couverture applicative', mode: 'couverture', matrice: MATRIX }

function show(view: CartoView = VIEW) {
  const detail = { key: 'OOH', vues: [view] } as unknown as CartoObjectDetail
  return render(
    <MemoryRouter>
      <ObjectViews detail={detail} />
    </MemoryRouter>,
  )
}

describe('Vue « Matrice », mode Couverture (ticket a6024b5f)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('lignes groupées par étape, colonnes, une case par relation comptée (critère 1)', () => {
    show()
    const zone = screen.getByRole('region', { name: 'Couverture applicative' })
    const table = within(zone).getByRole('table')
    const groups = within(table).getAllByRole('rowheader').filter((th) => th.getAttribute('scope') === 'rowgroup')
    expect(groups.map((g) => g.textContent)).toEqual(['Collecte', 'Conception'])
    const rows = within(table).getAllByRole('rowheader').filter((th) => th.getAttribute('scope') === 'row')
    expect(rows.map((r) => r.textContent)).toEqual(['Tournées', 'Analyse', 'Mesure'])
    expect(within(table).getAllByRole('columnheader').slice(1).map((c) => c.textContent)).toEqual(['CRM', 'Paie', 'ERP'])
    const one = screen.getByRole('button', { name: 'Tournées → CRM : 1 relation' })
    expect(one).toHaveTextContent('1')
    expect(one).toHaveStyle({ background: MATRIX_TIERS[0].background })
    expect(screen.getByRole('button', { name: 'Mesure → Paie : 2 relations' })).toHaveStyle({ background: MATRIX_TIERS[1].background })
    expect(screen.getByRole('button', { name: 'Mesure → ERP : 4 relations' })).toHaveStyle({ background: MATRIX_TIERS[2].background })
    expect(table.querySelectorAll('td.carto-matrix-empty')).toHaveLength(5)
    expect(screen.getByRole('group', { name: 'Légende' })).toHaveTextContent('3 et +')
  })

  it('le nombre reste lisible sur chaque palier (contraste ≥ 4,5:1)', () => {
    for (const tier of MATRIX_TIERS) expect(contrast(tier.color, tier.background)).toBeGreaterThanOrEqual(4.5)
  })

  it('clic sur une case : les relations comptées ; clic sur l’une : son détail ; recliquer la case referme (critère 3)', async () => {
    show()
    const user = userEvent.setup()
    const cell = screen.getByRole('button', { name: 'Mesure → Paie : 2 relations' })
    await user.click(cell)
    const counted = screen.getByRole('region', { name: 'Relations comptées' })
    const items = within(counted).getAllByRole('button')
    expect(items.map((b) => b.textContent)).toEqual(['Mesure → Paie · calcul', 'Mesure → Paie · contrôle'])
    await user.click(items[1])
    expect(await within(counted).findByTestId('markdown')).toHaveTextContent('Doc **P2**')
    expect(within(counted).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/supporte/P2')
    await user.click(cell)
    expect(screen.queryByRole('region', { name: 'Relations comptées' })).not.toBeInTheDocument()
  })

  it('clic sur un en-tête (ligne, colonne, intertitre) : sa documentation sous la zone', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Paie' }))
    expect(await screen.findByRole('region', { name: /Paie/ })).toHaveTextContent('Doc **Paie**')
    await user.click(screen.getByRole('button', { name: 'Conception' }))
    expect(screen.getByRole('region', { name: /Conception/ })).toBeInTheDocument()
  })

  it('survol d’une case : sa ligne et sa colonne sont mises en évidence', async () => {
    show()
    const user = userEvent.setup()
    await user.hover(screen.getByRole('button', { name: 'Mesure → Paie : 2 relations' }))
    expect(screen.getByRole('rowheader', { name: 'Mesure' }).closest('tr')).toHaveClass('carto-matrix-hl')
    expect(screen.getByRole('columnheader', { name: 'Paie' })).toHaveClass('carto-matrix-hl')
    expect(screen.getByRole('columnheader', { name: 'CRM' })).not.toHaveClass('carto-matrix-hl')
  })

  it('matrice tronquée : la mention s’affiche (critère 4)', () => {
    show({ ...VIEW, matrice: { ...MATRIX, tronque: true } })
    expect(screen.getByText('Matrice tronquée à 50 × 50')).toBeInTheDocument()
  })

  it('réglage : une matrice en couverture, lignes sur deux niveaux, colonnes filtrées', async () => {
    const calls: { method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        const body = init?.method === 'PUT' ? { ...JSON.parse(String(init.body)), revision: 'r1' } : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypeViews
          spaceId="S"
          branchId="B"
          slug="chaine"
          saved={[]}
          relationTypes={[{ slug: 'compose', title: 'Compose' }, { slug: 'supporte', title: 'Supporte' }]}
          objectTypes={[{ slug: 'application', title: 'Application' }]}
          readOnly={false}
        />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une vue' }))
    expect(screen.getByRole('combobox', { name: 'Format de la vue 1' })).toHaveValue('matrice')
    const save = screen.getByRole('button', { name: 'Enregistrer les vues' })
    expect(save).toBeDisabled()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des lignes de la vue 1' }), 'compose')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Profondeur des lignes de la vue 1' }), '2')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des colonnes de la vue 1' }), 'supporte')
    await user.click(screen.getByLabelText('Objets des colonnes de la vue 1'))
    await user.click(screen.getAllByRole('checkbox', { name: 'Application' }).at(-1)!)
    await user.click(save)
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({
      vues: [
        {
          format: 'matrice',
          mode: 'couverture',
          lignes: { relation: 'compose', sens: 'sortantes', profondeur: 2 },
          colonnes: { relation: 'supporte', sens: 'entrantes', objets: ['application'] },
        },
      ],
    })
  })
})
