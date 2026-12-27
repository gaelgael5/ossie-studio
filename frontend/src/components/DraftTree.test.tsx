import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { buildTree, DraftBlocks, DraftTree } from './DraftTree'
import { DraftLabels } from './FileIdentity'

const objets = Array.from({ length: 25 }, (_, i) => ({
  path: `cartographie/objets/composant-applicatif/app-${String(i).padStart(2, '0')}.yaml`,
  state: 'created',
}))
const FILES = [
  { path: 'cartographie/imports/communique/flux.yaml', state: 'created' },
  { path: 'cartographie/imports/communique/flux.jslt', state: 'modified' },
  { path: 'cartographie/modeles/test2.modele.yaml', state: 'created' },
  ...objets,
  { path: 'README.md', state: 'modified' },
]

describe('Arbre des fichiers du brouillon (ticket 8810604c)', () => {
  it('regroupe par répertoire, un niveau par ligne (bug 3a451428 : plus de fusion), trie', () => {
    const root = buildTree(FILES)
    expect(root.files.map((f) => f.path)).toEqual(['README.md'])
    const [carto] = root.dirs
    expect(carto.name).toBe('cartographie')
    expect(carto.dirs.map((d) => d.name)).toEqual(['imports', 'modeles', 'objets'])
    expect(carto.dirs[0].dirs.map((d) => d.name)).toEqual(['communique'])
    expect(carto.dirs[0].dirs[0].files.map((f) => f.path)).toEqual([
      'cartographie/imports/communique/flux.jslt',
      'cartographie/imports/communique/flux.yaml',
    ])
  })

  it('compte par état, replie au-delà de 20 fichiers, signale un conflit replié, ouvre la fusion', async () => {
    const onOpen = vi.fn()
    render(
      <DraftTree
        files={FILES}
        conflicts={new Set(['cartographie/objets/composant-applicatif/app-03.yaml'])}
        onOpen={onOpen}
      />,
    )
    const objetsDir = screen.getByRole('button', { name: 'Déplier composant-applicatif' })
    expect(objetsDir).toHaveAttribute('aria-expanded', 'false')
    expect(objetsDir).toHaveTextContent('25 fichiers · 25 créé')
    expect(within(objetsDir).getByText('en conflit')).toBeInTheDocument()
    expect(screen.queryByText('app-00.yaml')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Replier cartographie' })).toHaveTextContent('28 fichiers · 27 créé · 1 modifié')
    const user = userEvent.setup()
    await user.click(screen.getByText('flux.jslt'))
    expect(onOpen).toHaveBeenCalledWith('cartographie/imports/communique/flux.jslt')
    await user.click(objetsDir)
    expect(screen.getByText('app-00.yaml')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Replier cartographie' }))
    expect(screen.queryByText('flux.jslt')).not.toBeInTheDocument()
  })
})

describe('Blocs de l’écran de publication (ticket 9774a263)', () => {
  const files = [
    ...FILES,
    { path: 'sources/articles/raw/a.schema.yaml', state: 'created' },
    { path: 'governance/classifications/x.yaml', state: 'deleted' },
    { path: 'contrats-imports/crm/contrat.yaml', state: 'created' },
    // Un thème (enabler c652580c) : son manifeste a son bloc, pas « Autres ».
    { path: 'themes/parcours-client/manifest.yaml', state: 'created' },
  ]

  it('un bloc par domaine, dans l’ordre, tous repliés ; « Autres » pour le reste', () => {
    render(<DraftBlocks files={files} conflicts={new Set()} onOpen={() => undefined} />)
    const heads = screen.getAllByRole('button', { name: /^Déplier / })
    expect(heads.map((h) => h.getAttribute('aria-label'))).toEqual([
      'Déplier Cartographie',
      'Déplier Contrats d’import',
      'Déplier Gouvernance',
      'Déplier Sources',
      'Déplier Thèmes',
      'Déplier Autres',
    ])
    expect(heads[0]).toHaveTextContent('28 fichiers · 27 créé · 1 modifié')
    expect(screen.queryByText('flux.jslt')).not.toBeInTheDocument()
  })

  it('déplié : l’arbre du bloc, sans répéter son répertoire', async () => {
    const onOpen = vi.fn()
    render(<DraftBlocks files={files} conflicts={new Set()} onOpen={onOpen} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Déplier Cartographie' }))
    const tree = screen.getByRole('list', { name: 'Cartographie' })
    expect(within(tree).getByRole('button', { name: 'Replier communique' })).toBeInTheDocument()
    expect(within(tree).queryByText('cartographie/')).not.toBeInTheDocument()
    await user.click(within(tree).getByText('flux.jslt'))
    expect(onOpen).toHaveBeenCalledWith('cartographie/imports/communique/flux.jslt')
  })
})

describe('Fiches produites dans la liste des changements (epic bc81f597, ticket cae6084d)', () => {
  const files = [
    { path: 'cartographie/objets/application/paiement.yaml', state: 'modified' },
    { path: 'cartographie/types/application.extend.yaml', state: 'modified' },
    { path: 'cartographie/generated/application/paiement.indexation.gab.md', state: 'modified' },
    { path: 'cartographie/generated/application/portail.indexation.gab.md', state: 'created' },
  ]

  it('regroupées dans leur bloc, après la cartographie, et distinguées des changements saisis', async () => {
    render(<DraftBlocks files={files} conflicts={new Set()} onOpen={() => undefined} />)
    const heads = screen.getAllByRole('button', { name: /^Déplier / })
    expect(heads.map((h) => h.getAttribute('aria-label'))).toEqual(['Déplier Cartographie', 'Déplier Fiches produites'])
    expect(heads[0]).toHaveTextContent('2 fichiers · 2 modifié')
    expect(heads[1]).toHaveTextContent('2 fichiers · 1 créé · 1 modifié')
    const user = userEvent.setup()
    await user.click(heads[1])
    expect(screen.getByText('Recalculées à la publication, quelle que soit leur version dans le brouillon.')).toBeInTheDocument()
    const tree = screen.getByRole('list', { name: 'Fiches produites' })
    expect(within(tree).getByText('paiement.indexation.gab.md')).toBeInTheDocument()
    expect(within(tree).queryByText('generated/')).not.toBeInTheDocument()
  })
})

describe('Noms des éléments dans l’arbre (ticket 7027bd01)', () => {
  const SHOP = 'cartographie/objets/application/app-boutique.yaml'
  const PROCESS = 'cartographie/processus/boutique.bpmn'
  const NEW = 'cartographie/objets/application/app-aaa.yaml'
  const files = [
    { path: SHOP, state: 'modified' },
    { path: NEW, state: 'created' },
    { path: PROCESS, state: 'deleted' },
  ]
  const labels = {
    [SHOP]: { name: 'Boutique en ligne', kind: 'carto_objet', type_name: 'Application' },
    [PROCESS]: { name: 'Boutique en ligne', kind: 'processus', type_name: null },
    [NEW]: { name: null, kind: null, type_name: null },
  }
  const tree = (known: typeof labels | object, onOpen = vi.fn()) => (
    <DraftLabels.Provider value={known as typeof labels}>
      <DraftTree files={files} conflicts={new Set([SHOP])} onOpen={onOpen} />
    </DraftLabels.Provider>
  )
  const rows = (container: HTMLElement) =>
    [...container.querySelectorAll('.file-identity')].map((row) =>
      [...row.children].map((part) => part.textContent),
    )

  it('le nom, puis le type et l’état, puis le chemin ; sans nom connu, le chemin en prend la place', () => {
    const { container } = render(tree(labels))
    expect(rows(container)).toEqual([
      [NEW, 'créé'],
      ['Boutique en ligne', 'Application·modifiéen conflit', SHOP],
      // Même nom, autre type : la deuxième ligne et le chemin les distinguent.
      ['Boutique en ligne', 'Processus·supprimé', PROCESS],
    ])
  })

  it('le nom arrivé ensuite ne change pas l’ordre des lignes ; le clic ouvre la fusion', async () => {
    const onOpen = vi.fn()
    const { container, rerender } = render(tree({}, onOpen))
    expect(rows(container).map((r) => r[0])).toEqual([NEW, SHOP, PROCESS])
    rerender(tree({ ...labels, [NEW]: { name: 'Zèbre', kind: 'carto_objet', type_name: 'Application' } }, onOpen))
    expect(rows(container).map((r) => r[0])).toEqual(['Zèbre', 'Boutique en ligne', 'Boutique en ligne'])
    await userEvent.click(screen.getByRole('button', { name: 'Zèbre' }))
    expect(onOpen).toHaveBeenCalledWith(NEW)
  })
})
