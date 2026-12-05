import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectPresentation, CartoTreeNode } from '../apiClient'
import { RelationTreemap } from './RelationTreemap'
import { TypePresentations } from './TypePresentations'
import { TAG_NEUTRAL, TAG_ORDINAL, TAG_PALETTE } from './tagPalette'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket faf9d73f : une chaîne de valeur, ses étapes et leurs sous-capacités, taille selon
// le nombre d'applications qui les supportent (arbre et tailles calculés par le serveur).

function node(key: string, name: string, enfants: CartoTreeNode[] = [], taille?: number | null): CartoTreeNode {
  return {
    ref: `capacite/${key}`, key, name, type: 'capacite', type_title: 'Capacité', documentation: `Doc **${name}**`,
    relation: `compose/C-${key}`, deja_present: false, enfants, ...(taille !== undefined ? { taille } : {}),
  }
}

const SIZED = [
  node('E1', 'Conception', [node('S1', 'Mesure', [], 2), node('S2', 'Analyse', [], 0), node('S3', 'Pilotage', [], 5)]),
  node('E2', 'Collecte', [node('S4', 'Retour', [], 3)]),
]

function presentation(noeuds: CartoTreeNode[] = SIZED, extra: Partial<CartoObjectPresentation> = {}): CartoObjectPresentation {
  return {
    format: 'treemap', relation: 'compose', sens: 'sortantes', relation_title: 'Compose', titre: 'Capacités',
    taille: { selon: 'nombre', relation: 'supporte', sens: 'entrantes' }, size_title: 'Supporte',
    arbre: { noeuds, tronque: false }, ...extra,
  }
}

function show(p: CartoObjectPresentation = presentation()) {
  return render(
    <MemoryRouter>
      <RelationTreemap presentation={p} />
    </MemoryRouter>,
  )
}

const area = (el: HTMLElement) => parseFloat(el.style.width) * parseFloat(el.style.height)
const block = (name: string) => screen.getByRole('button', { name }).closest('[role=listitem]') as HTMLElement

describe('Objets reliés en treemap (ticket faf9d73f)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('l’étape qui a le plus d’applications occupe la plus grande surface ; chaque bloc affiche son nombre (critère 1)', () => {
    show()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Capacités · 2')
    expect(screen.getByText('Taille : nombre d’objets reliés par « Supporte »')).toBeInTheDocument()
    expect(area(block('Conception : 7'))).toBeGreaterThan(area(block('Collecte : 3')))
    const pilotage = screen.getByRole('button', { name: 'Pilotage : 5' })
    const mesure = screen.getByRole('button', { name: 'Mesure : 2' })
    expect(pilotage).toHaveTextContent('5')
    expect(area(pilotage)).toBeGreaterThan(area(mesure))
  })

  it('sous-capacité sans application : bloc minimal en pointillé, « en amélioration continue » (critère 4)', () => {
    show()
    const analyse = screen.getByRole('button', { name: 'Analyse : en amélioration continue' })
    expect(analyse).toHaveClass('carto-treemap-cell-empty')
    expect(analyse).toHaveTextContent('en amélioration continue')
    expect(area(analyse)).toBeGreaterThan(0)
  })

  it('le texte réglé remplace le texte par défaut ; une valeur absente est traitée comme sans valeur', () => {
    show(presentation([node('E1', 'Conception', [node('S1', 'Mesure', [], null), node('S2', 'Analyse', [], 4)])], { texte_sans_valeur: 'À outiller' }))
    expect(screen.getByRole('button', { name: 'Mesure : À outiller' })).toHaveClass('carto-treemap-cell-empty')
  })

  it('taille selon une propriété : surfaces proportionnelles aux valeurs (critère 2)', () => {
    show(
      presentation([node('E1', 'Conception', [node('S1', 'Mesure', [], 12), node('S2', 'Analyse', [], 4)])], {
        taille: { selon: 'propriete', propriete: 'cout' },
        size_title: 'Coût',
      }),
    )
    expect(screen.getByText('Taille : Coût')).toBeInTheDocument()
    const ratio = area(screen.getByRole('button', { name: 'Mesure : 12' })) / area(screen.getByRole('button', { name: 'Analyse : 4' }))
    expect(ratio).toBeCloseTo(3, 1)
  })

  it('sans critère de taille : blocs du deuxième niveau de même surface (critère 3)', () => {
    const plain = [node('E1', 'Conception', [node('S1', 'Mesure'), node('S2', 'Analyse'), node('S3', 'Pilotage'), node('S5', 'Bilan')])]
    show(presentation(plain, { taille: undefined, size_title: undefined }))
    expect(screen.getByText('Taille : identique pour chaque bloc')).toBeInTheDocument()
    const areas = ['Mesure', 'Analyse', 'Pilotage', 'Bilan'].map((n) => area(screen.getByRole('button', { name: n })))
    for (const a of areas) expect(a).toBeCloseTo(areas[0], 0)
  })

  it('un clic sur un bloc montre sa documentation sous le treemap ; recliquer referme (critère 5)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Mesure : 2' }))
    const doc = screen.getByRole('region', { name: /Mesure/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc **Mesure**')
    expect(within(doc).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/capacite/S1')
    await user.click(screen.getByRole('button', { name: 'Collecte : 3' }))
    expect(screen.getByRole('region', { name: /Collecte/ })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Collecte : 3' }))
    expect(screen.queryByRole('region', { name: /Collecte/ })).not.toBeInTheDocument()
  })

  it('une étape sans sous-capacité garde une place, « Aucun élément »', () => {
    show(presentation([...SIZED, node('E3', 'Vente')]))
    const vente = block('Vente : 0')
    expect(vente).toHaveTextContent('Aucun élément')
    expect(area(vente)).toBeGreaterThan(0)
  })
})

describe('Réglage d’un treemap dans le type (ticket faf9d73f)', () => {
  afterEach(() => vi.unstubAllGlobals())

  function stub(calls: { method?: string; body?: string }[]) {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        let body: unknown = {}
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        else if (path.endsWith('/types/capacite'))
          body = { slug: 'capacite', document: { properties: { cout: { title: 'Coût', type: 'number' }, libelle: { title: 'Libellé', type: 'string' } } } }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
  }

  function settings() {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations
          spaceId="S"
          branchId="B"
          slug="chaine"
          saved={[]}
          relationTypes={[{ slug: 'compose', title: 'Compose' }, { slug: 'supporte', title: 'Supporte' }]}
          objectTypes={[{ slug: 'capacite', title: 'Capacité' }]}
          readOnly={false}
        />
      </QueryClientProvider>,
    )
  }

  it('« Treemap » dans les formats ; taille selon le nombre d’objets reliés et texte des blocs sans valeur', async () => {
    const calls: { method?: string; body?: string }[] = []
    stub(calls)
    settings()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'treemap')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    expect(screen.queryByRole('spinbutton', { name: /Profondeur/ })).not.toBeInTheDocument()
    await user.type(screen.getByRole('textbox', { name: 'Texte d’un bloc sans valeur de la présentation 1' }), 'À outiller')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Taille selon, présentation 1' }), 'nombre')
    const save = screen.getByRole('button', { name: 'Enregistrer la présentation' })
    expect(save).toBeDisabled()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation comptée de la présentation 1' }), 'supporte')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Sens de la relation comptée de la présentation 1' }), 'entrantes')
    await user.click(save)
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({
      presentations: [
        { format: 'treemap', relation: 'compose', sens: 'sortantes', taille: { selon: 'nombre', relation: 'supporte', sens: 'entrantes' }, texte_sans_valeur: 'À outiller' },
      ],
    })
  })

  it('taille selon une propriété : seules les propriétés numériques sont proposées', async () => {
    const calls: { method?: string; body?: string }[] = []
    stub(calls)
    settings()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'treemap')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Taille selon, présentation 1' }), 'propriete')
    const property = screen.getByRole('combobox', { name: 'Propriété de taille de la présentation 1' })
    await within(property).findByRole('option', { name: 'Coût (Capacité)' })
    expect(within(property).queryByRole('option', { name: 'Libellé (Capacité)' })).not.toBeInTheDocument()
    await user.selectOptions(property, 'cout')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!).presentations[0].taille).toEqual({ selon: 'propriete', propriete: 'cout' })
  })
})

// Ticket 9c0553e1 : la couleur des blocs du deuxième niveau selon leur criticité (enum
// Gold, Silver, Bronze), avec la légende de la carte de capacités.

function rated(key: string, name: string, valeur: string | null, taille = 1): CartoTreeNode {
  return { ...node(key, name, [], taille), valeur }
}

const RATED = [
  node('E1', 'Conception', [rated('S1', 'Mesure', 'Gold', 2), rated('S2', 'Analyse', 'Bronze', 3)]),
  node('E2', 'Collecte', [rated('S4', 'Retour', 'Silver', 3), rated('S5', 'Bilan', null, 1)]),
]

const COLORS = { propriete: 'criticite', titre: 'Criticité', valeurs: ['Gold', 'Silver', 'Bronze'] }

describe('Couleur des blocs du treemap selon une propriété (ticket 9c0553e1)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('blocs colorés Gold / Silver / Bronze, légende au-dessus ; premier niveau neutre (critère 1)', () => {
    show(presentation(RATED, { couleur_par: 'criticite', node_colors: COLORS }))
    expect(screen.getByRole('button', { name: 'Mesure : 2 (Criticité : Gold)' })).toHaveStyle({ background: TAG_PALETTE[0].background })
    expect(screen.getByRole('button', { name: 'Retour : 3 (Criticité : Silver)' })).toHaveStyle({ background: TAG_PALETTE[1].background })
    expect(screen.getByRole('button', { name: 'Analyse : 3 (Criticité : Bronze)' })).toHaveStyle({ background: TAG_PALETTE[2].background })
    expect(screen.getByRole('button', { name: 'Bilan : 1 (Criticité : Non renseigné)' })).toHaveStyle({ background: TAG_NEUTRAL.background })
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(legend).toHaveTextContent('Criticité')
    expect(within(legend).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Gold', 'Silver', 'Bronze', 'Non renseigné'])
    const head = screen.getByRole('button', { name: 'Conception : 5' })
    expect(head.getAttribute('style')).toBeNull()
    expect((head.closest('[role=listitem]') as HTMLElement).style.background).toBe('')
  })

  it('propriété à valeurs ordonnées : les blocs en dégradé, dans l’ordre de l’enum', () => {
    show(presentation(RATED, { couleur_par: 'criticite', node_colors: { ...COLORS, ordinal: 3 } }))
    expect(screen.getByRole('button', { name: 'Mesure : 2 (Criticité : Gold)' })).toHaveStyle({ background: TAG_ORDINAL[0].background })
    expect(screen.getByRole('button', { name: 'Analyse : 3 (Criticité : Bronze)' })).toHaveStyle({ background: TAG_ORDINAL[5].background })
  })

  it('sans couleur réglée : rendu sans couleur ni légende (critère 2)', () => {
    show(presentation(RATED))
    expect(screen.queryByRole('group', { name: 'Légende' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mesure : 2' }).style.background).toBe('')
  })

  it('réglage : « Couleur des blocs » parmi les propriétés des objets montrés', async () => {
    const calls: { method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        let body: unknown = {}
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        else if (path.endsWith('/types/capacite'))
          body = { slug: 'capacite', document: { properties: { criticite: { title: 'Criticité', enum: ['Gold', 'Silver', 'Bronze'] } } } }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[{ slug: 'capacite', title: 'Capacité' }]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'treemap')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    const color = screen.getByRole('combobox', { name: 'Couleur des blocs de la présentation 1' })
    await within(color).findByRole('option', { name: 'Criticité (Capacité)' })
    await user.selectOptions(color, 'criticite')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ presentations: [{ format: 'treemap', relation: 'compose', sens: 'sortantes', couleur_par: 'criticite' }] })
  })
})

// Ticket c35f924c : le zoom sur un bloc du premier niveau. Le bandeau d'une étape porte un
// bouton « Agrandir <nom> », distinct du nom (qui reste le détail) ; agrandie, l'étape
// occupe toute la surface et un fil d'Ariane ramène à la vue entière.

describe('Zoom sur un bloc du premier niveau du treemap (ticket c35f924c)', () => {
  afterEach(() => vi.unstubAllGlobals())

  const trail = () => screen.queryByRole('navigation', { name: 'Fil d’Ariane du treemap' })

  it('« Agrandir » : seules les sous-capacités de l’étape occupent la surface ; le fil d’Ariane ramène à la vue entière (critère 1)', async () => {
    show()
    const user = userEvent.setup()
    const before = area(screen.getByRole('button', { name: 'Pilotage : 5' }))
    expect(trail()).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Agrandir Conception' }))
    // L'étape prend toute la surface, ses blocs sont redécoupés à cette échelle.
    const conception = block('Conception : 7')
    expect(conception.style.left).toBe('0px')
    expect(conception.style.top).toBe('0px')
    expect(conception.style.width).toBe('960px')
    expect(conception.style.height).toBe('420px')
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
    expect(area(screen.getByRole('button', { name: 'Pilotage : 5' }))).toBeGreaterThan(before)
    expect(screen.getByRole('button', { name: 'Mesure : 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Analyse : en amélioration continue' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Collecte : 3' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retour : 3' })).not.toBeInTheDocument()
    // Agrandi, plus rien à agrandir : le bouton laisse la place au fil d'Ariane.
    expect(screen.queryByRole('button', { name: /^Agrandir/ })).not.toBeInTheDocument()
    expect(trail()).toHaveTextContent('Capacités › Conception')
    await user.click(within(trail()!).getByRole('button', { name: 'Capacités' }))
    expect(trail()).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Collecte : 3' })).toBeInTheDocument()
    expect(area(screen.getByRole('button', { name: 'Pilotage : 5' }))).toBeCloseTo(before, 3)
  })

  it('un clic sur le bloc, hors du bouton : le détail, pas de zoom (critère 2)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Conception : 7' }))
    expect(screen.getByRole('region', { name: /Conception/ })).toBeInTheDocument()
    expect(trail()).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Collecte : 3' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Mesure : 2' }))
    expect(screen.getByRole('region', { name: /Mesure/ })).toBeInTheDocument()
    expect(trail()).not.toBeInTheDocument()
  })

  it('au clavier : le bouton s’atteint par Tab, Entrée agrandit, Échap revient et rend le focus (critère 3)', async () => {
    show()
    const user = userEvent.setup()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Conception : 7' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Agrandir Conception' })).toHaveFocus()
    await user.keyboard('{Enter}')
    // Le bouton a disparu : le focus est sur le retour du fil d'Ariane.
    expect(within(trail()!).getByRole('button', { name: 'Capacités' })).toHaveFocus()
    expect(within(trail()!).getByText('Conception')).toHaveAttribute('aria-current', 'location')
    await user.keyboard('{Escape}')
    expect(trail()).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Collecte : 3' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Agrandir Conception' })).toHaveFocus()
  })

  it('Échap revient aussi depuis un bloc de l’étape agrandie ; sans zoom, Échap ne fait rien', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Mesure : 2' }))
    await user.keyboard('{Escape}')
    expect(screen.getByRole('region', { name: /Mesure/ })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Agrandir Collecte' }))
    await user.click(screen.getByRole('button', { name: 'Retour : 3' }))
    await user.keyboard('{Escape}')
    expect(trail()).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Conception : 7' })).toBeInTheDocument()
  })

  it('agrandir referme le détail d’un bloc qui n’est plus affiché, garde celui d’un bloc de l’étape', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Retour : 3' }))
    expect(screen.getByRole('region', { name: /Retour/ })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Agrandir Conception' }))
    expect(screen.queryByRole('region', { name: /Retour/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Mesure : 2' }))
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Agrandir Conception' }))
    expect(screen.getByRole('region', { name: /Mesure/ })).toBeInTheDocument()
  })

  it('pas de bouton quand il n’y a rien à agrandir : une seule étape, ou une étape sans sous-capacité', () => {
    const { unmount } = show(presentation([SIZED[0]]))
    expect(screen.queryByRole('button', { name: /^Agrandir/ })).not.toBeInTheDocument()
    unmount()
    show(presentation([...SIZED, node('E3', 'Vente')]))
    expect(screen.getByRole('button', { name: 'Agrandir Conception' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Agrandir Vente' })).not.toBeInTheDocument()
  })

  it('le zoom n’est pas mémorisé : la fiche rouverte montre la vue entière', async () => {
    const { unmount } = show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Agrandir Conception' }))
    expect(trail()).toBeInTheDocument()
    unmount()
    show()
    expect(trail()).not.toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
  })

  it('avec une couleur réglée : agrandie, la légende ne garde que les valeurs des blocs affichés', async () => {
    show(presentation(RATED, { couleur_par: 'criticite', node_colors: COLORS }))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Agrandir Conception' }))
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(within(legend).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Gold', 'Bronze'])
    expect(screen.getByRole('button', { name: 'Mesure : 2 (Criticité : Gold)' })).toHaveStyle({ background: TAG_PALETTE[0].background })
  })
})
