import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoTreeNode, CartoTreeTag } from '../apiClient'
import { RelationTree } from './RelationTree'
import { TypePresentations } from './TypePresentations'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket 1b8195c5 : une chaîne de valeur, ses étapes, leurs sous-étapes (arbre construit
// par le serveur, ici donné tel quel).

function node(key: string, name: string, enfants: CartoTreeNode[] = [], deja_present = false): CartoTreeNode {
  return {
    ref: `etape/${key}`, key, name, type: 'etape', type_title: 'Étape', documentation: `Doc **${name}**`,
    relation: `compose/C-${key}`, deja_present, enfants,
  }
}

const TREE = [
  node('E1', 'Catalogue', [node('S1', 'Mise en rayon'), node('S2', 'Assortiment'), node('S3', 'Photos')]),
  node('E2', 'Caisse', [node('S4', 'Remboursement', [node('E2', 'Caisse', [], true)])]),
]

function presentation(noeuds: CartoTreeNode[] = TREE, tronque = false): CartoObjectPresentation {
  return { format: 'arbre', relation: 'compose', sens: 'sortantes', relation_title: 'Compose', titre: 'Décomposition', arbre: { noeuds, tronque } }
}

const DETAIL = { key: 'VEL', name: 'Vente en ligne', ref: 'chaine/VEL', documentation: 'La chaîne', relations: { outgoing: [], incoming: [] } } as unknown as CartoObjectDetail

function show(p: CartoObjectPresentation = presentation()) {
  return render(
    <MemoryRouter>
      <RelationTree detail={DETAIL} presentation={p} />
    </MemoryRouter>,
  )
}

const labels = () => screen.getAllByRole('treeitem').map((i) => i.querySelector('.carto-tree-label')?.textContent)

describe('Objets reliés en arbre (ticket 1b8195c5)', () => {
  it('à l’ouverture : l’objet, le premier niveau replié avec le nombre d’enfants (critère 1)', () => {
    show()
    expect(screen.getByRole('tree', { name: 'Arbre des objets reliés par Compose' })).toBeInTheDocument()
    expect(screen.getAllByRole('heading')[0]).toHaveTextContent('Décomposition · 2')
    expect(labels()).toEqual(['Vente en ligne', 'Catalogue', 'Caisse'])
    const catalogue = screen.getAllByRole('treeitem')[1]
    expect(catalogue).toHaveAttribute('aria-expanded', 'false')
    expect(catalogue).toHaveTextContent('(3)')
  })

  it('« Tout déplier » montre tous les niveaux, « Tout replier » ne laisse que le premier (critère 2)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tout déplier' }))
    expect(labels()).toEqual(['Vente en ligne', 'Catalogue', 'Mise en rayon', 'Assortiment', 'Photos', 'Caisse', 'Remboursement', 'Caisse'])
    await user.click(screen.getByRole('button', { name: 'Tout replier' }))
    expect(labels()).toEqual(['Vente en ligne', 'Catalogue', 'Caisse'])
  })

  it('un objet déjà présent plus haut : marqué, non dépliable (critère 4)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tout déplier' }))
    const repeat = screen.getAllByRole('treeitem').at(-1)!
    expect(repeat).toHaveTextContent('déjà présent plus haut')
    expect(repeat).not.toHaveAttribute('aria-expanded')
  })

  it('profondeur 1 : aucun nœud dépliable (critère 3)', () => {
    show(presentation([node('E1', 'Catalogue'), node('E2', 'Caisse')]))
    const [, ...level1] = screen.getAllByRole('treeitem')
    expect(level1.every((i) => !i.hasAttribute('aria-expanded'))).toBe(true)
  })

  it('un clic sur une sous-étape montre sa documentation sous le bloc (critère 6)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tout déplier' }))
    await user.click(screen.getByText('Assortiment'))
    const doc = screen.getByRole('region', { name: /Assortiment/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc **Assortiment**')
    expect(within(doc).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/etape/S2')
  })

  it('au clavier : flèches pour se déplacer, droite déplie, gauche replie, Entrée montre le détail', async () => {
    show()
    const user = userEvent.setup()
    const [root] = screen.getAllByRole('treeitem')
    root.focus()
    await user.keyboard('{ArrowDown}')
    const catalogue = screen.getAllByRole('treeitem')[1]
    expect(catalogue).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(catalogue).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{ArrowRight}')
    expect(screen.getAllByRole('treeitem')[2]).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('region', { name: /Mise en rayon/ })).toBeInTheDocument()
    await user.keyboard('{ArrowLeft}')
    expect(catalogue).toHaveFocus()
    await user.keyboard('{ArrowLeft}')
    expect(catalogue).toHaveAttribute('aria-expanded', 'false')
  })

  it('arbre tronqué : la fiche l’indique', () => {
    show(presentation(TREE, true))
    expect(screen.getByText('Arbre tronqué à 500 éléments.')).toBeInTheDocument()
  })
})

describe('Étiquettes d’une deuxième et d’une troisième relation (ticket 1fb8fac3)', () => {
  afterEach(() => vi.unstubAllGlobals())
  const app = (key: string, name: string): CartoTreeTag => ({ ref: `application/${key}`, key, name, type: 'application', type_title: 'Application', documentation: `Doc ${name}` })
  const APPS = 'ABCDEFG'.split('').map((c) => app(`A${c}`, `Appli ${c}`))
  const labelled = (): CartoObjectPresentation => {
    const p = presentation([
      { ...node('E1', 'Catalogue'), etiquettes: [APPS, [app('X1', 'Équipe X')]] },
      { ...node('E2', 'Caisse'), etiquettes: [[], []] },
    ])
    return { ...p, etiquettes: [{ relation: 'supporte', sens: 'entrantes' }, { relation: 'pilote', sens: 'entrantes' }], tree_label_titles: ['Supporte', 'Pilote'] }
  }

  it('sur chaque nœud, la deuxième relation puis la troisième, distinguables ; 4 puis « +3 » (critères 1 à 3)', async () => {
    show(labelled())
    const catalogue = screen.getAllByRole('treeitem')[1]
    const tags = within(catalogue).getAllByRole('button').map((b) => b.getAttribute('aria-label'))
    expect(tags).toEqual([
      'Supporte : Appli A', 'Supporte : Appli B', 'Supporte : Appli C', 'Supporte : Appli D',
      'Montrer les 3 autres « Supporte »', 'Pilote : Équipe X',
    ])
    expect(within(catalogue).getByRole('button', { name: 'Pilote : Équipe X' })).toHaveAttribute('title', 'Pilote')
    const user = userEvent.setup()
    await user.click(within(catalogue).getByRole('button', { name: 'Montrer les 3 autres « Supporte »' }))
    expect(within(catalogue).getAllByRole('button', { name: /^Supporte :/ })).toHaveLength(7)
    // Sans objet relié, rien n'est montré.
    expect(within(screen.getAllByRole('treeitem')[2]).queryAllByRole('button')).toHaveLength(0)
  })

  it('un clic sur une étiquette montre la documentation de l’objet (critère 4)', async () => {
    show(labelled())
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supporte : Appli B' }))
    const doc = screen.getByRole('region', { name: /Appli B/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc Appli B')
    expect(within(doc).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/application/AB')
  })

  it('réglage : jusqu’à deux relations d’étiquettes, avec sens et objets', async () => {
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
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={relations} objectTypes={[{ slug: 'application', title: 'Application' }]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'arbre')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    await user.click(screen.getByRole('button', { name: '+ Étiquettes' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation des étiquettes 2 de la présentation 1' }), 'supporte')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Sens des étiquettes 2 de la présentation 1' }), 'entrantes')
    await user.click(screen.getByLabelText('Objets des étiquettes 2 de la présentation 1'))
    await user.click(screen.getAllByRole('checkbox', { name: 'Application' }).at(-1)!)
    await user.click(screen.getByRole('button', { name: '+ Étiquettes' }))
    expect(screen.queryByRole('button', { name: '+ Étiquettes' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer les étiquettes 3 de la présentation 1' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!).presentations[0].etiquettes).toEqual([{ relation: 'supporte', sens: 'entrantes', objets: ['application'] }])
  })
})

describe('Réglage d’un arbre dans le type (ticket 1b8195c5)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('« Arbre » dans les formats ; la profondeur (3 par défaut) part avec la présentation', async () => {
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
        <TypePresentations spaceId="S" branchId="B" slug="chaine" saved={[]} relationTypes={[{ slug: 'compose', title: 'Compose' }]} objectTypes={[]} readOnly={false} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une présentation' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format de la présentation 1' }), 'arbre')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la présentation 1' }), 'compose')
    const depth = screen.getByRole('spinbutton', { name: 'Profondeur de l’arbre de la présentation 1' })
    expect(depth).toHaveValue(3)
    await user.clear(depth)
    await user.type(depth, '4')
    await user.click(screen.getByRole('button', { name: 'Enregistrer la présentation' }))
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ presentations: [{ format: 'arbre', relation: 'compose', sens: 'sortantes', profondeur: 4 }] })
  })
})
