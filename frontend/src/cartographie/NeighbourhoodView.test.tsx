import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoNeighbourEdge, CartoNeighbourNode, CartoNeighbourhoodData, CartoObjectDetail, CartoView } from '../apiClient'
import { impactLevels, radialLayout } from './NeighbourhoodView'
import { ObjectViews, TypeViews } from './TypeViews'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket f0ac44f6 : le voisinage du portail client par Communique et Supporte (données
// calculées par le serveur, jusqu'à 3 niveaux).

const n = (key: string, name: string, niveau: number, type = 'application'): CartoNeighbourNode => ({
  ref: `${type}/${key}`, key, name, type, type_title: type, documentation: `Doc **${name}**`, niveau,
})
const e = (key: string, relation: string, source: string, cible: string, label = ''): CartoNeighbourEdge => ({
  ref: `${relation}/${key}`, key, name: key, type: relation, type_title: relation, documentation: `Doc **${key}**`, relation, source, cible, label,
})

const DATA: CartoNeighbourhoodData = {
  noeuds: [
    n('PORT', 'Portail client', 0),
    n('E1', 'Conception', 1, 'etape'),
    n('CRM', 'CRM', 1),
    n('FACT', 'Facturation', 1),
    n('PAY', 'Paiement', 1),
    n('BANK', 'Banque', 2),
    n('APP2', 'Outil métier', 2),
    n('CLEAR', 'Compensation', 3),
  ],
  aretes: [
    e('F1', 'communique', 'application/PORT', 'application/PAY', 'autorisation'),
    e('F5', 'communique', 'application/CRM', 'application/PORT'),
    e('F6', 'communique', 'application/PORT', 'application/FACT'),
    e('F7', 'communique', 'application/CRM', 'application/FACT'),
    e('F8', 'communique', 'application/PAY', 'application/BANK'),
    e('F9', 'communique', 'application/BANK', 'application/CLEAR'),
    e('S1', 'supporte', 'application/PORT', 'etape/E1', 'sert'),
    e('S2', 'supporte', 'application/APP2', 'etape/E1'),
  ],
  relations: [
    { slug: 'communique', title: 'Communique' },
    { slug: 'supporte', title: 'Supporte' },
  ],
  tronque_niveau: null,
}

function show(data: CartoNeighbourhoodData = DATA, profondeur = 2) {
  const view: CartoView = { format: 'voisinage', titre: 'Voisinage du portail', relations: ['communique', 'supporte'], profondeur, voisinage: data }
  const detail = { key: 'PORT', name: 'Portail client', vues: [view] } as unknown as CartoObjectDetail
  return render(
    <MemoryRouter>
      <ObjectViews detail={detail} />
    </MemoryRouter>,
  )
}

const nodeNames = () =>
  screen
    .getAllByRole('button')
    .map((b) => b.getAttribute('aria-label') ?? '')
    .filter((name) => /, niveau \d$/.test(name))

describe('Vue « Voisinage » (ticket f0ac44f6)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('profondeur 2 : centre, premier et second cercles ; deux styles de trait et leur légende (critère 1)', () => {
    show()
    expect(nodeNames()).toEqual([
      'Portail client, niveau 0',
      'Conception, niveau 1',
      'CRM, niveau 1',
      'Facturation, niveau 1',
      'Paiement, niveau 1',
      'Banque, niveau 2',
      'Outil métier, niveau 2',
    ])
    expect(screen.getByRole('button', { name: 'Profondeur 2' })).toHaveAttribute('aria-pressed', 'true')
    const dash = (relation: string) => document.querySelector(`g[data-relation="${relation}"] line`)?.getAttribute('stroke-dasharray') ?? ''
    expect(dash('communique')).not.toEqual(dash('supporte'))
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(legend).toHaveTextContent('Communique')
    expect(legend).toHaveTextContent('Supporte')
  })

  it('profondeur 1 : seuls les voisins directs ; 3 : un niveau de plus (critère 2)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Profondeur 1' }))
    expect(nodeNames()).toHaveLength(5)
    expect(document.querySelectorAll('g[data-relation]')).toHaveLength(5)
    await user.click(screen.getByRole('button', { name: 'Profondeur 3' }))
    expect(nodeNames()).toContain('Compensation, niveau 3')
  })

  it('clic sur un objet : sa documentation ; clic sur une arête : la relation et son détail (critère 5)', async () => {
    show()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Banque, niveau 2' }))
    expect(await within(screen.getByRole('region', { name: /Banque/ })).findByTestId('markdown')).toHaveTextContent('Doc **Banque**')
    fireEvent.click(document.querySelector('g[data-relation="communique"]') as Element)
    const relation = screen.getByRole('region', { name: 'Relation' })
    expect(relation).toHaveTextContent('Portail client → Paiement · Communique · autorisation')
    expect(await within(relation).findByTestId('markdown')).toHaveTextContent('Doc **F1**')
  })

  it('au clavier : Entrée sur un objet montre sa documentation', async () => {
    show()
    const crm = screen.getByRole('button', { name: 'CRM, niveau 1' })
    crm.focus()
    fireEvent.keyDown(crm, { key: 'Enter' })
    expect(await within(await screen.findByRole('region', { name: /CRM/ })).findByTestId('markdown')).toHaveTextContent('Doc **CRM**')
  })

  it('survol d’un objet : ses voisins directs en évidence, les autres atténués', async () => {
    show()
    const user = userEvent.setup()
    await user.hover(screen.getByRole('button', { name: 'Banque, niveau 2' }))
    expect(screen.getByRole('button', { name: 'Paiement, niveau 1' })).not.toHaveClass('dim')
    expect(screen.getByRole('button', { name: 'CRM, niveau 1' })).toHaveClass('dim')
  })

  it('troncature : mention seulement quand la profondeur affichée atteint le niveau amputé (critère 4)', async () => {
    show({ ...DATA, tronque_niveau: 3 })
    expect(screen.queryByText('Graphe tronqué à 60 objets')).not.toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Profondeur 3' }))
    expect(screen.getByText('Graphe tronqué à 60 objets')).toBeInTheDocument()
  })

  it('placement stable pour les mêmes données, objets du premier cercle à des places distinctes', () => {
    const level2 = DATA.noeuds.filter((x) => x.niveau <= 2)
    const a = radialLayout(level2, DATA.aretes, 900, 460)
    const b = radialLayout(level2, DATA.aretes, 900, 460)
    expect([...a.entries()]).toEqual([...b.entries()])
    const ring = level2.filter((x) => x.niveau === 1).map((x) => a.get(x.ref)!)
    expect(new Set(ring.map((p) => `${Math.round(p.x)}:${Math.round(p.y)}`)).size).toBe(ring.length)
    expect(a.get('application/PORT')).toMatchObject({ x: 450, y: 230 })
  })

  it('réglage : relations suivies, objets, profondeur', async () => {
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
          slug="application"
          saved={[{ format: 'voisinage', relations: [], profondeur: 2 }]}
          relationTypes={[{ slug: 'communique', title: 'Communique' }, { slug: 'supporte', title: 'Supporte' }]}
          objectTypes={[]}
          readOnly={false}
        />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    const save = screen.getByRole('button', { name: 'Enregistrer les vues' })
    await user.click(screen.getByLabelText('Relations suivies de la vue 1'))
    await user.click(screen.getByRole('checkbox', { name: 'Communique' }))
    await user.click(screen.getByRole('checkbox', { name: 'Supporte' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Profondeur de la vue 1' }), '3')
    await user.click(save)
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [{ format: 'voisinage', relations: ['communique', 'supporte'], profondeur: 3 }] })
  })
})

// Ticket 6ed7b6f2 : simulation d'indisponibilité, 6 voisins directs et 6 au second cercle.

const RING: CartoNeighbourhoodData = {
  noeuds: [
    n('C', 'Centre', 0),
    ...Array.from({ length: 6 }, (_, i) => n(`D${i}`, `Direct ${i + 1}`, 1)),
    ...Array.from({ length: 6 }, (_, i) => n(`I${i}`, `Indirect ${i + 1}`, 2)),
  ],
  aretes: [
    ...Array.from({ length: 6 }, (_, i) => e(`A${i}`, 'communique', 'application/C', `application/D${i}`)),
    ...Array.from({ length: 6 }, (_, i) => e(`B${i}`, 'communique', `application/D${i}`, `application/I${i}`)),
  ],
  relations: [{ slug: 'communique', title: 'Communique' }],
  tronque_niveau: null,
}

function showRing(profondeur = 2) {
  const view: CartoView = { format: 'voisinage', relations: ['communique'], profondeur, voisinage: RING }
  const detail = { key: 'C', name: 'Centre', vues: [view] } as unknown as CartoObjectDetail
  return render(
    <MemoryRouter>
      <ObjectViews detail={detail} />
    </MemoryRouter>,
  )
}

describe('Vue « Voisinage » : simulation d’indisponibilité (ticket 6ed7b6f2)', () => {
  it('case cochée, profondeur 2 : 6 directs, 6 indirects, compteurs 6 / 6, légende (critère 1)', async () => {
    showRing()
    const user = userEvent.setup()
    const box = screen.getByRole('checkbox', { name: 'Simuler l’indisponibilité de Centre' })
    expect(box).not.toBeChecked()
    await user.click(box)
    expect(document.querySelectorAll('.carto-neighbour-impact-direct')).toHaveLength(6)
    expect(document.querySelectorAll('.carto-neighbour-impact-indirect')).toHaveLength(6)
    expect(screen.getByRole('button', { name: 'Direct 1, niveau 1, impact direct' })).toBeInTheDocument()
    const panel = screen.getByRole('region', { name: 'Impacts' })
    expect(panel).toHaveTextContent('Impacts directs : 6 · impacts indirects : 6')
    expect(panel).toHaveTextContent('Distance 1')
    expect(panel).toHaveTextContent('Distance 2')
    const legend = screen.getByRole('group', { name: 'Légende' })
    expect(legend).toHaveTextContent('Impact direct')
    expect(legend).toHaveTextContent('Impact indirect')
  })

  it('profondeur 1 : aucun impact indirect (critère 2)', async () => {
    showRing()
    const user = userEvent.setup()
    await user.click(screen.getByRole('checkbox', { name: 'Simuler l’indisponibilité de Centre' }))
    await user.click(screen.getByRole('button', { name: 'Profondeur 1' }))
    expect(document.querySelectorAll('.carto-neighbour-impact-indirect')).toHaveLength(0)
    expect(screen.getByRole('region', { name: 'Impacts' })).toHaveTextContent('Impacts directs : 6 · impacts indirects : 0')
  })

  it('clic sur un objet de la liste : son détail (critère 3)', async () => {
    showRing()
    const user = userEvent.setup()
    await user.click(screen.getByRole('checkbox', { name: 'Simuler l’indisponibilité de Centre' }))
    await user.click(within(screen.getByRole('region', { name: 'Impacts' })).getByRole('button', { name: 'Indirect 3' }))
    expect(await within(screen.getByRole('region', { name: /Indirect 3/ })).findByTestId('markdown')).toHaveTextContent('Doc **Indirect 3**')
  })

  it('case décochée : le graphe sans marque d’impact (critère 4)', () => {
    showRing()
    expect(document.querySelectorAll('[class*="carto-neighbour-impact-"]')).toHaveLength(0)
    expect(screen.queryByRole('region', { name: 'Impacts' })).not.toBeInTheDocument()
  })
})

// Ticket 3c8cc298 : propagation orientée, sens réglé par relation.

describe('Vue « Voisinage » : simulation orientée (ticket 3c8cc298)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('Communique vers les cibles : le paiement (cible) est touché, le CRM (source vers le portail) non (critère 1)', () => {
    const levels = impactLevels('application/PORT', DATA.aretes, { communique: 'vers_cibles' })
    expect(levels.get('application/PAY')).toBe(1)
    expect(levels.get('application/FACT')).toBe(1)
    expect(levels.get('application/BANK')).toBe(2)
    expect(levels.has('application/CRM')).toBe(false)
    // Supporte reste dans les deux sens : l'outil métier est touché à travers l'étape.
    expect(levels.get('application/APP2')).toBe(2)
  })

  it('toutes les relations dans les deux sens : même résultat que la version simple (critère 2)', () => {
    expect(impactLevels('application/PORT', DATA.aretes, { communique: 'les_deux', supporte: 'les_deux' })).toEqual(impactLevels('application/PORT', DATA.aretes))
  })

  it('un objet du second cercle atteint seulement à contre-sens : affiché, non marqué (critère 3)', async () => {
    const data: CartoNeighbourhoodData = {
      ...DATA,
      noeuds: [...DATA.noeuds, n('X', 'Fournisseur', 2)],
      aretes: [...DATA.aretes, e('FX', 'communique', 'application/X', 'application/PAY')],
    }
    const view: CartoView = { format: 'voisinage', relations: ['communique', 'supporte'], profondeur: 2, propagation: { communique: 'vers_cibles' }, voisinage: data }
    const detail = { key: 'PORT', name: 'Portail client', vues: [view] } as unknown as CartoObjectDetail
    render(
      <MemoryRouter>
        <ObjectViews detail={detail} />
      </MemoryRouter>,
    )
    await userEvent.setup().click(screen.getByRole('checkbox', { name: 'Simuler l’indisponibilité de Portail client' }))
    expect(screen.getByRole('button', { name: 'Fournisseur, niveau 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Banque, niveau 2, impact indirect' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'CRM, niveau 1' })).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Impacts' })).queryByRole('button', { name: 'Fournisseur' })).not.toBeInTheDocument()
  })

  it('réglage : un sens d’impact par relation suivie, écrit seulement s’il n’est pas « les deux »', async () => {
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
          slug="application"
          saved={[{ format: 'voisinage', relations: ['communique', 'supporte'], profondeur: 2 }]}
          relationTypes={[{ slug: 'communique', title: 'Communique' }, { slug: 'supporte', title: 'Supporte' }]}
          objectTypes={[]}
          readOnly={false}
        />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Impact par « Communique », vue 1' }), 'vers_cibles')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    let put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!).vues[0].propagation).toEqual({ communique: 'vers_cibles' })
    // Ne plus suivre Communique retire son sens d'impact.
    await user.click(screen.getByLabelText('Relations suivies de la vue 1'))
    await user.click(screen.getByRole('checkbox', { name: 'Communique' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les vues' }))
    put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!).vues[0]).toEqual({ format: 'voisinage', relations: ['supporte'], profondeur: 2 })
  })
})
