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
  groupes: [obj('etape', 'E2', 'Caisse'), obj('etape', 'E1', 'Catalogue')],
  lignes: [
    { ...obj('etape', 'S3', 'Tickets'), groupe: 0 },
    { ...obj('etape', 'S2', 'Assortiment'), groupe: 1 },
    { ...obj('etape', 'S1', 'Mise en rayon'), groupe: 1 },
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
  const detail = { key: 'VEL', vues: [view] } as unknown as CartoObjectDetail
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
    expect(groups.map((g) => g.textContent)).toEqual(['Caisse', 'Catalogue'])
    const rows = within(table).getAllByRole('rowheader').filter((th) => th.getAttribute('scope') === 'row')
    expect(rows.map((r) => r.textContent)).toEqual(['Tickets', 'Assortiment', 'Mise en rayon'])
    expect(within(table).getAllByRole('columnheader').slice(1).map((c) => c.textContent)).toEqual(['CRM', 'Paie', 'ERP'])
    const one = screen.getByRole('button', { name: 'Tickets → CRM : 1 relation' })
    expect(one).toHaveTextContent('1')
    expect(one).toHaveStyle({ background: MATRIX_TIERS[0].background })
    expect(screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' })).toHaveStyle({ background: MATRIX_TIERS[1].background })
    expect(screen.getByRole('button', { name: 'Mise en rayon → ERP : 4 relations' })).toHaveStyle({ background: MATRIX_TIERS[2].background })
    expect(table.querySelectorAll('td.carto-matrix-empty')).toHaveLength(5)
    expect(screen.getByRole('group', { name: 'Légende' })).toHaveTextContent('3 et +')
  })

  it('le nombre reste lisible sur chaque palier (contraste ≥ 4,5:1)', () => {
    for (const tier of MATRIX_TIERS) expect(contrast(tier.color, tier.background)).toBeGreaterThanOrEqual(4.5)
  })

  it('clic sur une case : les relations comptées ; clic sur l’une : son détail ; recliquer la case referme (critère 3)', async () => {
    show()
    const user = userEvent.setup()
    const cell = screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' })
    await user.click(cell)
    const counted = screen.getByRole('region', { name: 'Relations comptées' })
    const items = within(counted).getAllByRole('button')
    expect(items.map((b) => b.textContent)).toEqual(['Mise en rayon → Paie · calcul', 'Mise en rayon → Paie · contrôle'])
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
    await user.click(screen.getByRole('button', { name: 'Catalogue' }))
    expect(screen.getByRole('region', { name: /Catalogue/ })).toBeInTheDocument()
  })

  it('survol d’une case : sa ligne et sa colonne sont mises en évidence', async () => {
    show()
    const user = userEvent.setup()
    await user.hover(screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' }))
    expect(screen.getByRole('rowheader', { name: 'Mise en rayon' }).closest('tr')).toHaveClass('carto-matrix-hl')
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

// Ticket 1581831e : le portail client et ses voisins par « Communique ».

const PORTAL = obj('application', 'PORT', 'Portail client')
const AXIS = [PORTAL, obj('application', 'CRM', 'CRM'), obj('application', 'FACT', 'Facturation'), obj('application', 'PAY', 'Paiement')]
const EXCHANGES: CartoView = {
  format: 'matrice',
  mode: 'echanges',
  voisins: { relation: 'communique', sens: 'les_deux' },
  matrice: {
    groupes: [],
    lignes: AXIS.map((o) => ({ ...o, groupe: null })),
    colonnes: AXIS,
    cases: [
      { ligne: 0, colonne: 2, relations: [rel('F6')] },
      { ligne: 0, colonne: 3, relations: [rel('F1', 'autorisation'), rel('F2', 'capture'), rel('F3', 'remboursement')] },
      { ligne: 1, colonne: 0, relations: [rel('F5')] },
      { ligne: 1, colonne: 2, relations: [rel('F7')] },
      { ligne: 3, colonne: 0, relations: [rel('F4', 'statut')] },
    ],
    tronque: false,
  },
}

function showExchanges(view: CartoView = EXCHANGES) {
  const detail = { key: 'PORT', name: 'Portail client', vues: [view] } as unknown as CartoObjectDetail
  return render(
    <MemoryRouter>
      <ObjectViews detail={detail} />
    </MemoryRouter>,
  )
}

describe('Vue « Matrice », mode Échanges (ticket 1581831e)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('l’objet en première ligne et colonne ; seules ses cases par défaut ; diagonale hachurée (critère 1)', () => {
    showExchanges()
    expect(screen.getByRole('rowheader', { name: 'Portail client' }).closest('tr')).toHaveClass('carto-matrix-self')
    expect(screen.getAllByRole('columnheader')[1]).toHaveClass('carto-matrix-self')
    expect(screen.getByRole('checkbox', { name: 'Objets reliés à Portail client seulement' })).toBeChecked()
    expect(screen.getByRole('button', { name: 'Portail client → Paiement : 3 relations' })).toHaveTextContent('3')
    expect(screen.getByRole('button', { name: 'Paiement → Portail client : 1 relation' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /CRM → Facturation/ })).not.toBeInTheDocument()
    expect(document.querySelectorAll('td.carto-matrix-diag')).toHaveLength(4)
    expect(screen.getByText('Lignes : source · colonnes : cible')).toBeInTheDocument()
  })

  it('option décochée : les cases entre voisins se remplissent (critère 2)', async () => {
    showExchanges()
    const user = userEvent.setup()
    await user.click(screen.getByRole('checkbox', { name: 'Objets reliés à Portail client seulement' }))
    expect(screen.getByRole('button', { name: 'CRM → Facturation : 1 relation' })).toBeInTheDocument()
  })

  it('clic sur une case : les trois relations, chacune recliquable (critère 3)', async () => {
    showExchanges()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Portail client → Paiement : 3 relations' }))
    const counted = screen.getByRole('region', { name: 'Relations comptées' })
    const items = within(counted).getAllByRole('button')
    expect(items.map((b) => b.textContent)).toEqual([
      'Portail client → Paiement · autorisation',
      'Portail client → Paiement · capture',
      'Portail client → Paiement · remboursement',
    ])
    await user.click(items[0])
    expect(await within(counted).findByTestId('markdown')).toHaveTextContent('Doc **F1**')
  })

  it('réglage : le mode Échanges remplace les lignes et colonnes par les voisins (les deux sens par défaut)', async () => {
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
        <TypeViews spaceId="S" branchId="B" slug="application" saved={[]} relationTypes={[{ slug: 'communique', title: 'Communique' }]} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une vue' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Mode de la vue 1' }), 'echanges')
    expect(screen.queryByRole('combobox', { name: 'Relation des lignes de la vue 1' })).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Sens des voisins de la vue 1' })).toHaveValue('les_deux')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des voisins de la vue 1' }), 'communique')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [{ format: 'matrice', mode: 'echanges', voisins: { relation: 'communique', sens: 'les_deux' } }] })
  })
})

// Ticket eebf3bda : présence seule, une coche au lieu du nombre.

describe('Vue « Matrice », présence seule (ticket eebf3bda)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('les cases 1, 2 et 4 affichent toutes ✓ sur un fond identique ; le nom accessible garde le nombre (critère 1)', () => {
    show({ ...VIEW, presence_seule: true })
    const cells = [
      screen.getByRole('button', { name: 'Tickets → CRM : 1 relation' }),
      screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' }),
      screen.getByRole('button', { name: 'Mise en rayon → ERP : 4 relations' }),
    ]
    for (const cell of cells) {
      expect(cell).toHaveTextContent('✓')
      expect(cell).toHaveStyle({ background: cells[0].style.background })
    }
    expect(screen.getByRole('group', { name: 'Légende' })).toHaveTextContent('✓ relié')
    expect(screen.getByRole('group', { name: 'Légende' })).not.toHaveTextContent('3 et +')
  })

  it('clic sur une case ✓ : la liste des relations (critère 2) ; option absente : les nombres (critère 3)', async () => {
    const { unmount } = show({ ...VIEW, presence_seule: true })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' }))
    expect(within(screen.getByRole('region', { name: 'Relations comptées' })).getAllByRole('button')).toHaveLength(2)
    unmount()
    show()
    expect(screen.getByRole('button', { name: 'Mise en rayon → Paie : 2 relations' })).toHaveTextContent('2')
  })

  it('réglage : la case « Présence seule » ajoute la clé, décochée la retire', async () => {
    const calls: { method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        const body = init?.method === 'PUT' ? { ...JSON.parse(String(init.body)), revision: 'r1' } : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const saved: CartoView = { format: 'matrice', mode: 'echanges', voisins: { relation: 'communique', sens: 'les_deux' } }
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypeViews spaceId="S" branchId="B" slug="application" saved={[saved]} relationTypes={[{ slug: 'communique', title: 'Communique' }]} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    const box = screen.getByRole('checkbox', { name: 'Présence seule (coche au lieu du nombre), vue 1' })
    expect(box).not.toBeChecked()
    await user.click(box)
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [{ ...saved, presence_seule: true }] })
  })
})
