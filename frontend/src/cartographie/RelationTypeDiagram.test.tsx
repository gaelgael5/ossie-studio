import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CartoNeighbourhood, CartoRelationSide } from '../apiClient'
import { PARALLEL_GAP, RelationTypeDiagram } from './RelationTypeDiagram'

// L'espace et la branche de la page (le bouton « Exporter… » en a besoin), et la fenêtre
// d'export remplacée par un témoin de ce qu'elle reçoit : elle a ses propres tests
// (DiagramExport.test.tsx).
const exported = vi.hoisted(() => ({ last: null as CartoNeighbourhood | null }))
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./DiagramExport', () => ({
  NeighbourhoodExportDialog: ({ neighbourhood }: { neighbourhood: CartoNeighbourhood }) => {
    exported.last = neighbourhood
    return <div role="dialog" aria-label="export" />
  },
}))

function rel(key: string, name: string, other: string): CartoRelationSide {
  return {
    key,
    ref: `communique/${key}`,
    name,
    type: 'communique',
    type_title: 'Communique',
    archimate: 'Flow',
    properties: {},
    other: { key: other, ref: `application/${other}`, name: other, type_title: 'Application', exists: true },
  }
}

// Gael (30/11) : « permettre de selectionner / deselectionner les relation en les
// regroupants par cible et source pour aléger le diagram ».
describe('Diagramme d’un type de relation — relations affichées (ticket 7f35a574, troisième reprise)', () => {
  function setup() {
    render(
      <MemoryRouter>
        <RelationTypeDiagram
          center={{ name: 'Caisse', key: 'CAISSE', ref: 'application/CAISSE', typeTitle: 'Application', documentation: '' }}
          typeTitle="Communique"
          incoming={[rel('R1', 'Validation commande', 'PARTNER'), rel('R2', 'Relance', 'PARTNER'), rel('R3', 'Suggestion', 'RECOMMANDATION')]}
          outgoing={[rel('R4', 'Notification', 'NOTIF')]}
          labelOf={(r) => r.name}
          onClose={vi.fn()}
        />
      </MemoryRouter>,
    )
    return {
      user: userEvent.setup(),
      filter: screen.getByRole('complementary', { name: 'Relations affichées' }),
      edge: (name: string) => screen.queryByRole('button', { name: `Afficher la relation ${name}` }),
      box: (name: string) => screen.queryByRole('button', { name: `Afficher ${name}` }),
    }
  }

  it('sources et cibles groupées par objet, tout coché à l’ouverture', () => {
    const { filter } = setup()
    const sources = within(filter).getByRole('region', { name: 'Sources' })
    expect(within(sources).getAllByRole('checkbox').map((c) => c.getAttribute('aria-label'))).toEqual([
      'Afficher les relations avec PARTNER',
      'Afficher les relations avec RECOMMANDATION',
    ])
    expect(within(filter).getAllByRole('checkbox').every((c) => (c as HTMLInputElement).checked)).toBe(true)
    expect(within(sources).getByRole('button', { name: 'Détailler les relations avec PARTNER' })).toHaveTextContent('2/2')
  })

  it('décocher un objet masque sa boîte et ses flèches ; une relation, sa seule flèche', async () => {
    const { user, filter, edge, box } = setup()
    await user.click(within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }))
    expect(box('PARTNER')).toBeNull()
    expect(edge('Validation commande')).toBeNull()
    expect(edge('Relance')).toBeNull()
    expect(edge('Suggestion')).not.toBeNull()
    expect(screen.getByText(/2 relations masquées\./)).toBeInTheDocument()
    // Recochée, puis une seule relation masquée : la case de l'objet est à moitié cochée.
    await user.click(within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }))
    await user.click(within(filter).getByRole('button', { name: 'Détailler les relations avec PARTNER' }))
    await user.click(within(filter).getByRole('checkbox', { name: 'Relance' }))
    expect(edge('Relance')).toBeNull()
    expect(edge('Validation commande')).not.toBeNull()
    expect(box('PARTNER')).not.toBeNull()
    expect((within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }) as HTMLInputElement).indeterminate).toBe(true)
  })

  it('« Tout décocher » des sources ne laisse que les cibles ; la flèche choisie masquée, le panneau revient au centre', async () => {
    const { user, filter, edge, box } = setup()
    await user.click(edge('Suggestion')!)
    expect(screen.getByRole('complementary', { name: 'Description de Suggestion' })).toBeInTheDocument()
    await user.click(within(within(filter).getByRole('region', { name: 'Sources' })).getByRole('button', { name: 'Tout décocher' }))
    expect(box('PARTNER')).toBeNull()
    expect(box('RECOMMANDATION')).toBeNull()
    expect(edge('Notification')).not.toBeNull()
    expect(screen.getByRole('complementary', { name: 'Description de Caisse' })).toBeInTheDocument()
    await user.click(within(within(filter).getByRole('region', { name: 'Sources' })).getByRole('button', { name: 'Tout cocher' }))
    expect(edge('Suggestion')).not.toBeNull()
  })
})

// Ticket 3109d5f0 (Gael, 14/12/2026 : « les flux sont compliqués à lire ») : l'objet du milieu
// étiré sur toute la hauteur, des flèches droites, deux panneaux repliables et « Exporter… ».
describe('Diagramme d’un type de relation — centre étiré, panneaux repliables, export (ticket 3109d5f0)', () => {
  afterEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
    exported.last = null
  })

  function draw(incoming: CartoRelationSide[], outgoing: CartoRelationSide[]) {
    return render(
      <MemoryRouter>
        <RelationTypeDiagram
          center={{ name: 'Caisse', key: 'CAISSE', ref: 'application/CAISSE', typeTitle: 'Application', documentation: '' }}
          typeTitle="Communique"
          incoming={incoming}
          outgoing={outgoing}
          labelOf={(r) => r.name}
          onClose={vi.fn()}
        />
      </MemoryRouter>,
    )
  }

  /** Le bloc du centre : sa place (transform) et sa hauteur. */
  function centerBox() {
    const g = screen.getByRole('button', { name: 'Afficher Caisse' })
    const [, x, y] = /translate\(([-\d.]+),([-\d.]+)\)/.exec(g.getAttribute('transform') ?? '') ?? []
    return { x: Number(x), y: Number(y), h: Number(g.querySelector('rect')?.getAttribute('height')) }
  }

  /** Chaque flèche : ses deux bouts, lus dans le tracé. */
  function arrows() {
    return Array.from(document.querySelectorAll('[data-testid^="carto-rel-edge-"]')).map((g) => {
      const d = g.querySelector('path')?.getAttribute('d') ?? ''
      const m = /^M([-\d.]+),([-\d.]+) L([-\d.]+),([-\d.]+)$/.exec(d)
      if (!m) throw new Error(`tracé inattendu : ${d}`)
      const [x1, y1, x2, y2] = m.slice(1).map(Number)
      return { ref: g.getAttribute('data-testid'), x1, y1, x2, y2 }
    })
  }

  it('8 sources et 5 cibles : chaque flèche est droite et arrive sur le bloc central', () => {
    const incoming = Array.from({ length: 8 }, (_, i) => rel(`IN${i}`, `Envoi ${i}`, `AMONT-${i}`))
    const outgoing = Array.from({ length: 5 }, (_, i) => rel(`OUT${i}`, `Retour ${i}`, `AVAL-${i}`))
    draw(incoming, outgoing)
    const center = centerBox()
    const all = arrows()
    expect(all).toHaveLength(13)
    for (const a of all) {
      // Même ordonnée aux deux bouts : un trait horizontal…
      expect(a.y1).toBe(a.y2)
      // … qui touche le bloc central, étiré sur toute la hauteur des colonnes.
      expect(a.y1).toBeGreaterThan(center.y)
      expect(a.y1).toBeLessThan(center.y + center.h)
      // Entrante : finit sur le bord gauche du centre ; sortante : part de son bord droit.
      if (a.ref?.includes('/IN')) expect(a.x2).toBe(center.x)
      else expect(a.x1).toBe(center.x + 200)
    }
  })

  it('1 source et 0 cible, puis aucune relation : le dessin reste correct', () => {
    const { unmount } = draw([rel('R1', 'Envoi', 'AMONT')], [])
    const [only] = arrows()
    expect(only.y1).toBe(only.y2)
    expect(only.x2).toBe(centerBox().x)
    unmount()
    draw([], [])
    expect(arrows()).toEqual([])
    expect(centerBox().h).toBe(46)
  })

  it('cinq relations vers le même objet : flèches écartées d’au moins un libellé, dans sa boîte', () => {
    draw([], Array.from({ length: 5 }, (_, i) => rel(`P${i}`, `Relance ${i}`, 'CRM')))
    const ys = arrows()
      .map((a) => a.y1)
      .sort((a, b) => a - b)
    expect(PARALLEL_GAP).toBeGreaterThanOrEqual(10)
    for (let i = 1; i < ys.length; i += 1) expect(ys[i] - ys[i - 1]).toBeGreaterThanOrEqual(PARALLEL_GAP)
    const box = screen.getByRole('button', { name: 'Afficher CRM' })
    const top = Number(/translate\([-\d.]+,([-\d.]+)\)/.exec(box.getAttribute('transform') ?? '')?.[1])
    const height = Number(box.querySelector('rect')?.getAttribute('height'))
    expect(ys[0]).toBeGreaterThan(top)
    expect(ys[ys.length - 1]).toBeLessThan(top + height)
  })

  it('replier un panneau puis l’autre ; rouvrir la fenêtre garde l’état replié', async () => {
    const user = userEvent.setup()
    const { unmount } = draw([rel('R1', 'Envoi', 'AMONT')], [rel('R2', 'Retour', 'AVAL')])
    const body = document.querySelector('.carto-rel-diagram-body')
    await user.click(screen.getByRole('button', { name: 'Replier : Relations affichées' }))
    expect(screen.queryByRole('complementary', { name: 'Relations affichées' })).toBeNull()
    expect(body).toHaveClass('left-collapsed')
    await user.click(screen.getByRole('button', { name: 'Replier : Description' }))
    expect(screen.queryByRole('complementary', { name: 'Description de Caisse' })).toBeNull()
    expect(body).toHaveClass('right-collapsed')
    unmount()
    draw([rel('R1', 'Envoi', 'AMONT')], [])
    expect(screen.getByRole('button', { name: 'Rouvrir : Relations affichées' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rouvrir : Description' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rouvrir : Relations affichées' }))
    expect(screen.getByRole('complementary', { name: 'Relations affichées' })).toBeInTheDocument()
  })

  it('stockage indisponible : la fenêtre s’ouvre et le repli vaut pour la visite', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('stockage refusé')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('stockage refusé')
    })
    const user = userEvent.setup()
    draw([rel('R1', 'Envoi', 'AMONT')], [])
    await user.click(screen.getByRole('button', { name: 'Replier : Relations affichées' }))
    expect(screen.getByRole('button', { name: 'Rouvrir : Relations affichées' })).toBeInTheDocument()
  })

  it('« Exporter… » reçoit les relations cochées, pas les décochées', async () => {
    const user = userEvent.setup()
    draw([rel('R1', 'Validation commande', 'PARTNER'), rel('R3', 'Suggestion', 'RECOMMANDATION')], [rel('R4', 'Notification', 'NOTIF')])
    const filter = screen.getByRole('complementary', { name: 'Relations affichées' })
    await user.click(within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }))
    await user.click(screen.getByRole('button', { name: 'Exporter…' }))
    expect(screen.getByRole('dialog', { name: 'export' })).toBeInTheDocument()
    expect(exported.last).toEqual({
      objet: 'application/CAISSE',
      relations: ['communique/R3', 'communique/R4'],
      nom: 'Relations « Communique » de Caisse',
    })
  })
})
