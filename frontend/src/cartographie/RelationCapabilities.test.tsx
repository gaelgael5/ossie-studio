import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoTreeNode, CartoTreeTag } from '../apiClient'
import { RelationCapabilities } from './RelationCapabilities'
import { TypePresentations } from './TypePresentations'
import { TAG_NEUTRAL, TAG_ORDINAL, TAG_PALETTE } from './tagPalette'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket 92014f4f : une chaîne de valeur, ses étapes (Compose, ordre 1 à 5), leurs
// sous-capacités (Compose) et les applications qui les supportent (étiquettes). L'arbre
// est construit par le serveur, ici donné tel quel.

function app(key: string): CartoTreeTag {
  return { ref: `application/${key}`, key, name: `App ${key}`, type: 'application', type_title: 'Application', documentation: `Doc de ${key}` }
}

function node(key: string, name: string, enfants: CartoTreeNode[] = [], apps?: CartoTreeTag[]): CartoTreeNode {
  return {
    ref: `capacite/${key}`, key, name, type: 'capacite', type_title: 'Capacité', documentation: `Doc **${name}**`,
    relation: `compose/C-${key}`, deja_present: false, enfants, ...(apps ? { etiquettes: [apps] } : {}),
  }
}

const STEPS = [
  node('E1', 'Catalogue', [node('S1', 'Mise en rayon', [], [app('A'), app('B')]), node('S2', 'Assortiment', [], [])]),
  node('E2', 'Caisse', [node('S3', 'Remboursement', [], [app('C')])]),
  node('E3', 'Vente'),
  node('E4', 'Préparation', [node('S4', 'Picking', [], [app('D')])]),
  node('E5', 'Service client', [node('S5', 'Avis clients', [], [app('E')])]),
]

function presentation(noeuds: CartoTreeNode[] = STEPS, extra: Partial<CartoObjectPresentation> = {}): CartoObjectPresentation {
  return {
    format: 'capacites', relation: 'compose', sens: 'sortantes', relation_title: 'Compose', ordre: 'ordre',
    etiquettes: [{ relation: 'supporte', sens: 'entrantes', objets: ['application'] }], tree_label_titles: ['Supporte'],
    arbre: { noeuds, tronque: false }, ...extra,
  }
}

// La fiche connaît les relations du premier niveau : la valeur d'ordre de chaque chevron.
const DETAIL = {
  key: 'VEL', name: 'Vente en ligne', ref: 'chaine/VEL', documentation: '',
  relations: {
    outgoing: STEPS.map((s, i) => ({
      key: `C-${s.key}`, ref: s.relation, name: '', type: 'compose', type_title: 'Compose', archimate: 'Composition',
      properties: { ordre: i + 1 }, other: { key: s.key, ref: s.ref, name: s.name, type_title: 'Capacité', type: 'capacite', properties: {} },
    })),
    incoming: [],
  },
} as unknown as CartoObjectDetail

function show(p: CartoObjectPresentation = presentation()) {
  return render(
    <MemoryRouter>
      <RelationCapabilities detail={DETAIL} presentation={p} />
    </MemoryRouter>,
  )
}

const columns = () => within(screen.getByRole('list', { name: 'Carte des objets reliés par Compose' })).getAllByRole('listitem').filter((li) => li.classList.contains('carto-cap-column'))

describe('Objets reliés en carte de capacités (ticket 92014f4f)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('5 chevrons dans l’ordre, sous chacun ses sous-capacités avec leurs applications (critère 1)', () => {
    show()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Compose · 5')
    const cols = columns()
    expect(cols.map((c) => c.querySelector('.carto-chevron-link')?.textContent)).toEqual(['Catalogue', 'Caisse', 'Vente', 'Préparation', 'Service client'])
    expect(cols.map((c) => c.querySelector('.carto-chevron-order')?.textContent)).toEqual(['1', '2', '3', '4', '5'])
    const first = within(cols[0]).getByRole('list', { name: 'Colonne Catalogue' })
    const cards = within(first).getAllByRole('listitem')
    expect(cards.map((c) => c.querySelector('.carto-cap-card-name')?.textContent)).toEqual(['Mise en rayon', 'Assortiment'])
    expect(within(cards[0]).getByRole('button', { name: 'Supporte : App A' })).toBeInTheDocument()
    expect(within(cards[0]).getByRole('button', { name: 'Supporte : App B' })).toBeInTheDocument()
  })

  it('sous-capacité sans application : carte en pointillé, « en amélioration continue » (critère 2)', () => {
    show()
    const assortiment = screen.getByRole('button', { name: 'Assortiment' }).closest('li')!
    expect(assortiment).toHaveClass('carto-cap-card-empty')
    expect(assortiment).toHaveTextContent('en amélioration continue')
    expect(screen.getByRole('button', { name: 'Mise en rayon' }).closest('li')).not.toHaveClass('carto-cap-card-empty')
  })

  it('le texte réglé remplace le texte par défaut ; vide, le défaut revient (critère 3)', () => {
    const { unmount } = show(presentation(STEPS, { texte_sans_etiquette: 'À couvrir' }))
    expect(screen.getByRole('button', { name: 'Assortiment' }).closest('li')).toHaveTextContent('À couvrir')
    unmount()
    show(presentation(STEPS, { texte_sans_etiquette: '  ' }))
    expect(screen.getByRole('button', { name: 'Assortiment' }).closest('li')).toHaveTextContent('en amélioration continue')
  })

  it('une étape sans sous-capacité : colonne avec « Aucun élément »', () => {
    show()
    expect(columns()[2]).toHaveTextContent('Aucun élément')
  })

  it('au-delà de 6 colonnes, chacune garde un sixième de la largeur : le bloc défile (critère 4)', () => {
    const eight = Array.from({ length: 8 }, (_, i) => node(`E${i}`, `Étape ${i}`))
    show(presentation(eight))
    const grid = screen.getByRole('list', { name: 'Carte des objets reliés par Compose' })
    expect(grid.style.gridTemplateColumns).toContain('repeat(8,')
    expect(grid.style.gridTemplateColumns).toContain('/ 6')
    expect(grid.parentElement).toHaveClass('carto-cap-wrap')
  })

  it('un clic sur une carte puis sur une étiquette : la documentation s’affiche sous le bloc (critère 5)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Mise en rayon' }))
    let doc = screen.getByRole('region', { name: /Mise en rayon/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc **Mise en rayon**')
    expect(within(doc).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/capacite/S1')
    await user.click(screen.getByRole('button', { name: 'Supporte : App B' }))
    doc = screen.getByRole('region', { name: /App B/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc de B')
    await user.click(screen.getByRole('button', { name: 'Caisse' }))
    expect(screen.getByRole('region', { name: /Caisse/ })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Caisse' }))
    expect(screen.queryByRole('region', { name: /Caisse/ })).not.toBeInTheDocument()
  })

  it('réglage : « Carte de capacités », étiquettes et texte d’une carte sans étiquette', async () => {
    const calls: { method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        const body = init?.method === 'PUT' ? { ...JSON.parse(String(init.body)), revision: 'r1' } : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const relations = [{ slug: 'compose', title: 'Compose' }, { slug: 'supporte', title: 'Supporte' }]
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={relations} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'capacites')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    expect(screen.queryByRole('spinbutton', { name: /Profondeur/ })).not.toBeInTheDocument()
    const text = screen.getByRole('textbox', { name: 'Texte d’une carte sans étiquette de la présentation 1' })
    expect(text).toHaveValue('')
    expect(text).toHaveAttribute('placeholder', 'en amélioration continue')
    await user.type(text, 'À couvrir')
    await user.click(screen.getByRole('button', { name: '+ Étiquettes' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des étiquettes 2 de la présentation 1' }), 'supporte')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Sens des étiquettes 2 de la présentation 1' }), 'entrantes')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({
      presentations: [
        { format: 'capacites', relation: 'compose', sens: 'sortantes', etiquettes: [{ relation: 'supporte', sens: 'entrantes' }], texte_sans_etiquette: 'À couvrir' },
      ],
    })
  })
})

// Ticket 91a0bb9c : la couleur des étiquettes « Supporte » selon la criticité des
// applications (enum Gold, Silver, Bronze), avec sa légende.

function rated(key: string, valeur: string | null): CartoTreeTag {
  return { ...app(key), valeur }
}

const RATED = [
  node('E1', 'Catalogue', [node('S1', 'Mise en rayon', [], [rated('A', 'Gold'), rated('B', 'Bronze')]), node('S2', 'Assortiment', [], [])]),
  node('E2', 'Caisse', [node('S3', 'Remboursement', [], [rated('C', 'Silver'), rated('D', null)])]),
]

const COLORS = [{ propriete: 'criticite', titre: 'Criticité', valeurs: ['Gold', 'Silver', 'Bronze'] }]

describe('Couleur des étiquettes selon une propriété (ticket 91a0bb9c)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('trois couleurs dans l’ordre de l’enum, légende Gold / Silver / Bronze (critère 1)', () => {
    show(presentation(RATED, { tree_label_colors: COLORS }))
    const gold = screen.getByRole('button', { name: 'Supporte : App A (Criticité : Gold)' })
    const silver = screen.getByRole('button', { name: 'Supporte : App C (Criticité : Silver)' })
    const bronze = screen.getByRole('button', { name: 'Supporte : App B (Criticité : Bronze)' })
    expect(gold).toHaveStyle({ background: TAG_PALETTE[0].background })
    expect(silver).toHaveStyle({ background: TAG_PALETTE[1].background })
    expect(bronze).toHaveStyle({ background: TAG_PALETTE[2].background })
    expect(gold).toHaveAttribute('title', 'Supporte · Criticité : Gold')
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(legend).toHaveTextContent('Supporte · Criticité')
    expect(within(legend).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Gold', 'Silver', 'Bronze', 'Non renseigné'])
  })

  it('une application sans criticité : couleur neutre, « Non renseigné » (critère 2)', () => {
    show(presentation(RATED, { tree_label_colors: COLORS }))
    const none = screen.getByRole('button', { name: 'Supporte : App D (Criticité : Non renseigné)' })
    expect(none).toHaveStyle({ background: TAG_NEUTRAL.background })
  })

  it('propriété à valeurs ordonnées : un dégradé, Gold le plus soutenu, Bronze le plus clair', () => {
    show(presentation(RATED, { tree_label_colors: [{ ...COLORS[0], ordinal: 3 }] }))
    expect(screen.getByRole('button', { name: 'Supporte : App A (Criticité : Gold)' })).toHaveStyle({ background: TAG_ORDINAL[0].background })
    expect(screen.getByRole('button', { name: 'Supporte : App C (Criticité : Silver)' })).toHaveStyle({ background: TAG_ORDINAL[3].background })
    expect(screen.getByRole('button', { name: 'Supporte : App B (Criticité : Bronze)' })).toHaveStyle({ background: TAG_ORDINAL[5].background })
    expect(within(screen.getByRole('group', { name: 'Légende' })).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Gold', 'Silver', 'Bronze', 'Non renseigné'])
  })

  it('sans couleur réglée : pas de légende, étiquettes inchangées (critère 3)', () => {
    show(presentation(RATED))
    expect(screen.queryByRole('group', { name: 'Légende' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Supporte : App A' })).not.toHaveAttribute('style')
  })

  it('plus de valeurs que de couleurs : les suivantes en neutre, et la légende le dit', async () => {
    const values = ['v1', 'v2', 'v3', 'v4', 'v5', 'v6', 'v7', 'v8']
    const many = [node('E1', 'Catalogue', [node('S1', 'Mise en rayon', [], values.map((v, i) => rated(`K${i}`, v)))])]
    show(presentation(many, { tree_label_colors: [{ propriete: 'p', titre: 'Niveau', valeurs: values }] }))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Montrer les 4 autres « Supporte »' }))
    expect(screen.getByRole('button', { name: /App K5/ })).toHaveStyle({ background: TAG_PALETTE[5].background })
    expect(screen.getByRole('button', { name: /App K7/ })).toHaveStyle({ background: TAG_NEUTRAL.background })
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(legend).toHaveTextContent('Autres valeurs (2)')
    expect(legend).not.toHaveTextContent('Non renseigné')
  })

  it('réglage : « Couleur selon » parmi les propriétés des types étiquetés', async () => {
    const calls: { method?: string; path: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, path, body: init?.body as string | undefined })
        let body: unknown = {}
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        else if (path.endsWith('/types/application'))
          body = { slug: 'application', document: { properties: { criticite: { title: 'Criticité', enum: ['Gold', 'Silver', 'Bronze'] } } } }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const relations = [{ slug: 'compose', title: 'Compose' }, { slug: 'supporte', title: 'Supporte' }]
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={relations} objectTypes={[{ slug: 'application', title: 'Application' }]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'capacites')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    await user.click(screen.getByRole('button', { name: '+ Étiquettes' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des étiquettes 2 de la présentation 1' }), 'supporte')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Sens des étiquettes 2 de la présentation 1' }), 'entrantes')
    const color = screen.getByRole('combobox', { name: 'Couleur des étiquettes 2 de la présentation 1' })
    await within(color).findByRole('option', { name: 'Criticité (Application)' })
    await user.selectOptions(color, 'criticite')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!).presentations[0].etiquettes).toEqual([{ relation: 'supporte', sens: 'entrantes', couleur_par: 'criticite' }])
  })

  it('un arbre ne propose pas de couleur', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[{ format: 'arbre', relation: 'compose', sens: 'sortantes', etiquettes: [{ relation: 'supporte', sens: 'entrantes' }] }]} relationTypes={[{ slug: 'compose', title: 'Compose' }, { slug: 'supporte', title: 'Supporte' }]} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>,
    )
    expect(screen.queryByRole('combobox', { name: /Couleur des étiquettes/ })).not.toBeInTheDocument()
  })
})
