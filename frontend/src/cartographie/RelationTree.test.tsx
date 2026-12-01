import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoObjectPresentation, CartoTreeNode } from '../apiClient'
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
  node('E1', 'Conception', [node('S1', 'Mesure'), node('S2', 'Analyse'), node('S3', 'Pilotage')]),
  node('E2', 'Collecte', [node('S4', 'Retour', [node('E2', 'Collecte', [], true)])]),
]

function presentation(noeuds: CartoTreeNode[] = TREE, tronque = false): CartoObjectPresentation {
  return { format: 'arbre', relation: 'compose', sens: 'sortantes', relation_title: 'Compose', titre: 'Décomposition', arbre: { noeuds, tronque } }
}

const DETAIL = { key: 'OOH', name: 'Hors domicile', ref: 'chaine/OOH', documentation: 'La chaîne', relations: { outgoing: [], incoming: [] } } as unknown as CartoObjectDetail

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
    expect(labels()).toEqual(['Hors domicile', 'Conception', 'Collecte'])
    const conception = screen.getAllByRole('treeitem')[1]
    expect(conception).toHaveAttribute('aria-expanded', 'false')
    expect(conception).toHaveTextContent('(3)')
  })

  it('« Tout déplier » montre tous les niveaux, « Tout replier » ne laisse que le premier (critère 2)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tout déplier' }))
    expect(labels()).toEqual(['Hors domicile', 'Conception', 'Mesure', 'Analyse', 'Pilotage', 'Collecte', 'Retour', 'Collecte'])
    await user.click(screen.getByRole('button', { name: 'Tout replier' }))
    expect(labels()).toEqual(['Hors domicile', 'Conception', 'Collecte'])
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
    show(presentation([node('E1', 'Conception'), node('E2', 'Collecte')]))
    const [, ...level1] = screen.getAllByRole('treeitem')
    expect(level1.every((i) => !i.hasAttribute('aria-expanded'))).toBe(true)
  })

  it('un clic sur une sous-étape montre sa documentation sous le bloc (critère 6)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tout déplier' }))
    await user.click(screen.getByText('Analyse'))
    const doc = screen.getByRole('region', { name: /Analyse/ })
    expect(await within(doc).findByTestId('markdown')).toHaveTextContent('Doc **Analyse**')
    expect(within(doc).getByRole('link', { name: /Ouvrir la fiche/ })).toHaveAttribute('href', '/cartographie/objets/etape/S2')
  })

  it('au clavier : flèches pour se déplacer, droite déplie, gauche replie, Entrée montre le détail', async () => {
    show()
    const user = userEvent.setup()
    const [root] = screen.getAllByRole('treeitem')
    root.focus()
    await user.keyboard('{ArrowDown}')
    const conception = screen.getAllByRole('treeitem')[1]
    expect(conception).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(conception).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{ArrowRight}')
    expect(screen.getAllByRole('treeitem')[2]).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('region', { name: /Mesure/ })).toBeInTheDocument()
    await user.keyboard('{ArrowLeft}')
    expect(conception).toHaveFocus()
    await user.keyboard('{ArrowLeft}')
    expect(conception).toHaveAttribute('aria-expanded', 'false')
  })

  it('arbre tronqué : la fiche l’indique', () => {
    show(presentation(TREE, true))
    expect(screen.getByText('Arbre tronqué à 500 éléments.')).toBeInTheDocument()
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
