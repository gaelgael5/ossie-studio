import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectDetail, CartoSankeyData, CartoSankeyNode, CartoView } from '../apiClient'
import { ObjectViews, TypeViews } from './TypeViews'

// Le rendu Markdown réel (BlockNote) n'a pas sa place ici : le texte suffit.
vi.mock('../components/MarkdownEditor', () => ({ default: ({ initial }: { initial: string }) => <div data-testid="markdown">{initial}</div> }))

// Ticket f92a7f94 : les échanges du portail client (données calculées par le serveur).

const item = (key: string, name: string, type = 'application') => ({ ref: `${type}/${key}`, key, name, type, type_title: type, documentation: `Doc **${name}**` })
const rel = (key: string, label: string, valeur: number | null) => ({ ...item(key, key, 'communique'), label, valeur })

function node(key: string, name: string, valeur: number, relations: CartoSankeyNode['relations']): CartoSankeyNode {
  return { ...item(key, name), valeur, relations }
}

const COUNT: CartoSankeyData = {
  centre: item('PORT', 'Portail client'),
  entrants: [node('CRM', 'CRM', 1, [rel('F5', 'F5', 1)]), node('PAY', 'Paiement', 1, [rel('F4', 'statut', 1)])],
  sortants: [
    node('PAY', 'Paiement', 3, [rel('F1', 'autorisation', 1), rel('F2', 'capture', 1), rel('F3', 'remboursement', 1)]),
    node('FACT', 'Facturation', 1, [rel('F6', 'F6', 1)]),
  ],
  sans_valeur: 0,
  critere: null,
  relation_title: 'Communique',
}

const VOLUME: CartoSankeyData = {
  ...COUNT,
  entrants: [node('CRM', 'CRM', 0, [rel('F5', 'F5', null)]), node('PAY', 'Paiement', 0, [rel('F4', 'statut', null)])],
  sortants: [
    node('PAY', 'Paiement', 150, [rel('F1', 'autorisation', 100), rel('F2', 'capture', 50), rel('F3', 'remboursement', null)]),
    node('FACT', 'Facturation', 0, [rel('F6', 'F6', null)]),
  ],
  sans_valeur: 4,
  critere: 'Volume quotidien',
}

function show(data: CartoSankeyData = COUNT) {
  const view: CartoView = { format: 'sankey', titre: 'Échanges', relation: 'communique', sankey: data }
  const detail = { key: 'PORT', name: 'Portail client', vues: [view] } as unknown as CartoObjectDetail
  return render(
    <MemoryRouter>
      <ObjectViews detail={detail} />
    </MemoryRouter>,
  )
}

const band = (name: string) => Number(screen.getByRole('button', { name }).getAttribute('data-band'))

describe('Vue « Sankey » (ticket f92a7f94)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('entrants à gauche, sortants à droite, épaisseurs proportionnelles au nombre de relations (critère 1)', () => {
    show()
    expect(screen.getByRole('button', { name: 'CRM → Portail client : 1' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Portail client → Paiement : 3' })).toBeInTheDocument()
    expect(band('Portail client → Paiement : 3')).toBeCloseTo(3 * band('Portail client → Facturation : 1'), 1)
    expect(band('CRM → Portail client : 1')).toBeCloseTo(band('Portail client → Facturation : 1'), 1)
    expect(screen.getByRole('button', { name: 'Paiement : 3' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Portail client : 4' })).toBeInTheDocument()
    expect(screen.getByText('Épaisseur : nombre de relations')).toBeInTheDocument()
  })

  it('épaisseur selon une propriété : rubans proportionnels, relations sans valeur signalées, ruban nul en pointillé (critère 2)', () => {
    show(VOLUME)
    expect(screen.getByText(/Épaisseur : Volume quotidien · 4 relations sans valeur, comptées pour 0/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Portail client → Facturation : 0' })).toHaveClass('carto-sankey-zero')
    expect(band('Portail client → Paiement : 150')).toBeGreaterThan(0)
  })

  it('clic sur un ruban : ses relations listées, chacune ouvre son détail ; recliquer referme (critère 3)', async () => {
    show(VOLUME)
    const user = userEvent.setup()
    const ribbon = screen.getByRole('button', { name: 'Portail client → Paiement : 150' })
    await user.click(ribbon)
    const list = screen.getByRole('region', { name: 'Relations du ruban' })
    const items = within(list).getAllByRole('button')
    expect(items.map((b) => b.textContent)).toEqual([
      'Portail client → Paiement · autorisation : 100',
      'Portail client → Paiement · capture : 50',
      'Portail client → Paiement · remboursement : Non renseigné',
    ])
    await user.click(items[0])
    expect(await within(list).findByTestId('markdown')).toHaveTextContent('Doc **F1**')
    await user.click(ribbon)
    expect(screen.queryByRole('region', { name: 'Relations du ruban' })).not.toBeInTheDocument()
  })

  it('au clavier : Entrée sur un nœud montre sa documentation', async () => {
    show()
    const crm = screen.getByRole('button', { name: 'CRM : 1' })
    crm.focus()
    fireEvent.keyDown(crm, { key: 'Enter' })
    expect(await screen.findByRole('region', { name: /CRM/ })).toHaveTextContent('Doc **CRM**')
  })

  it('survol d’un nœud : ses rubans en évidence, les autres atténués', async () => {
    show()
    const user = userEvent.setup()
    await user.hover(screen.getByRole('button', { name: 'CRM : 1' }))
    expect(screen.getByRole('button', { name: 'CRM → Portail client : 1' })).not.toHaveClass('dim')
    expect(screen.getByRole('button', { name: 'Portail client → Paiement : 3' })).toHaveClass('dim')
  })

  it('objet sans relation du type : un message, pas d’erreur (critère 4)', () => {
    show({ ...COUNT, entrants: [], sortants: [] })
    expect(screen.getByText('Aucune relation Communique')).toBeInTheDocument()
  })

  it('réglage : relation, épaisseur selon une propriété numérique du type de relation', async () => {
    const calls: { method?: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method, body: init?.body as string | undefined })
        let body: unknown = {}
        if (init?.method === 'PUT') body = { ...JSON.parse(String(init.body)), revision: 'r1' }
        else if (path.endsWith('/types/communique'))
          body = { slug: 'communique', document: { properties: { volume: { title: 'Volume quotidien', type: 'number' }, protocole: { type: 'string' } } } }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TypeViews
          spaceId="S"
          branchId="B"
          slug="application"
          saved={[{ format: 'sankey', relation: '' }]}
          relationTypes={[{ slug: 'communique', title: 'Communique' }]}
          objectTypes={[]}
          readOnly={false}
        />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Relation de la vue 1' }), 'communique')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Épaisseur de la vue 1' }), 'propriete')
    const save = screen.getByRole('button', { name: 'Enregistrer les vues' })
    expect(save).toBeDisabled()
    const property = screen.getByRole('combobox', { name: 'Propriété d’épaisseur de la vue 1' })
    await within(property).findByRole('option', { name: 'Volume quotidien' })
    expect(within(property).queryByRole('option', { name: 'protocole' })).not.toBeInTheDocument()
    await user.selectOptions(property, 'volume')
    await user.click(save)
    const put = calls.filter((c) => c.method === 'PUT').at(-1)!
    expect(JSON.parse(put.body!)).toEqual({ vues: [{ format: 'sankey', relation: 'communique', epaisseur: { selon: 'propriete', propriete: 'volume' } }] })
  })
})

// Ticket 9e530c39 : au-delà de 12 voisins d'un côté, « Autres (n) ».

function many(count: number): CartoSankeyNode[] {
  return Array.from({ length: count }, (_, i) => node(`N${i}`, `Voisin ${String(i + 1).padStart(2, '0')}`, count - i, [rel(`R${i}`, `flux ${i + 1}`, count - i)]))
}

describe('Vue « Sankey » : regroupement en « Autres (n) » (ticket 9e530c39)', () => {
  it('20 voisins sortants : 11 nœuds puis « Autres (9) », dont le ruban porte la somme des 9 (critère 1)', () => {
    show({ ...COUNT, sortants: many(20) })
    const outgoing = screen.getAllByRole('button').filter((b) => /^Voisin \d+ : /.test(b.getAttribute('aria-label') ?? ''))
    expect(outgoing).toHaveLength(11)
    // Les 9 plus petits valent 9 + 8 + … + 1 = 45.
    const others = screen.getByRole('button', { name: 'Autres (9) : 45' })
    expect(others).toHaveClass('carto-sankey-others')
    expect(screen.getByRole('button', { name: 'Portail client → Autres (9) : 45' })).toBeInTheDocument()
    // Côté entrant, 2 voisins : pas de regroupement.
    expect(screen.getByRole('button', { name: 'CRM : 1' })).toBeInTheDocument()
  })

  it('12 voisins exactement : pas de regroupement (critère 2)', () => {
    show({ ...COUNT, sortants: many(12) })
    expect(screen.queryByRole('button', { name: /^Autres/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Voisin 12 : 1' })).toBeInTheDocument()
  })

  it('clic sur « Autres (9) » : les 9 objets listés, chacun ouvre son détail (critère 3)', async () => {
    show({ ...COUNT, sortants: many(20) })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Autres (9) : 45' }))
    const list = screen.getByRole('region', { name: 'Objets regroupés' })
    const items = within(list).getAllByRole('button')
    expect(items).toHaveLength(9)
    expect(items[0]).toHaveTextContent('Voisin 12 : 9')
    await user.click(items[0])
    expect(await within(list).findByTestId('markdown')).toHaveTextContent('Doc **Voisin 12**')
  })

  it('clic sur le ruban de « Autres » : toutes les relations regroupées, avec leur voisin', async () => {
    show({ ...COUNT, sortants: many(20) })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Portail client → Autres (9) : 45' }))
    const items = within(screen.getByRole('region', { name: 'Relations du ruban' })).getAllByRole('button')
    expect(items).toHaveLength(9)
    expect(items[0]).toHaveTextContent('Portail client → Voisin 12 · flux 12')
  })
})
