import { render, screen, waitFor, within, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from './CartographiePage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`) et
// celles de l'espace regardé (`/api/spaces/s1/me`). `caps` null : la réponse par défaut.
const SPACE = { union: [] as string[], caps: null as string[] | null }
afterEach(() => {
  SPACE.union = []
  SPACE.caps = null
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'

function archimate(name: string, label: string, layer: string, extra: Record<string, unknown> = {}) {
  return {
    name,
    kind: layer === '' ? 'relation' : 'element',
    layer,
    label,
    definition: `Définition de ${label}.`,
    icon: ICON,
    attributes: [],
    relations: ['Composition', 'Association'],
    ...extra,
  }
}

const CATALOG = {
  archimate: '3.2',
  layers: [
    { key: 'business', label: 'Métier' },
    { key: 'application', label: 'Application' },
  ],
  base: [
    { name: 'cle', type: 'string', required: true },
    { name: 'nom', type: 'string', required: true },
    { name: 'documentation', type: 'string', required: false },
  ],
  types: [
    archimate('BusinessActor', 'Acteur métier', 'business'),
    archimate('BusinessInteraction', 'Interaction métier', 'business', { details: ['sequence'] }),
    archimate('BusinessProcess', 'Processus métier', 'business', { details: ['bpmn', 'dmn'] }),
    archimate('ApplicationComponent', 'Composant applicatif', 'application'),
    archimate('Composition', 'Composition', ''),
    archimate('Association', 'Association', ''),
    archimate('Access', 'Accès', '', {
      attributes: [
        {
          name: 'acces',
          label: 'Sens de l’accès',
          type: 'string',
          values: [
            { value: 'Read', label: 'lecture' },
            { value: 'Write', label: 'écriture' },
            { value: 'ReadWrite', label: 'lecture-écriture' },
          ],
          unset: 'non précisé',
        },
      ],
    }),
  ],
}

const TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: 'p', properties: 4, objects: 11, state: null },
  { slug: 'client', title: 'Client', archimate: 'BusinessActor', path: 'p', properties: 2, objects: 12, state: null },
  { slug: 'service-interne', title: 'Service interne', archimate: 'BusinessActor', path: 'p', properties: 1, objects: 6, state: 'created' },
]

// L'aperçu au survol (Gael, 13/12/2026) : un type d'objet décrit, et un autre relié par
// une relation « sert » vers dix types (au-delà de huit, la liste se coupe).
const OVERVIEW = {
  application: {
    locks: { imported: true, creation: false },
    description: 'Les applications du SI.',
    relation: false,
    sources: [{ type: 'client', relations: ['sert'] }],
    destinations: Array.from({ length: 10 }, (_, i) => ({ type: `cible-${i}`, relations: ['sert'] })),
  },
  client: { locks: { imported: false, creation: false }, description: '', relation: false, sources: [], destinations: [] },
}

function setup(options: { capabilities?: string[]; types?: unknown[] } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: SPACE.union }
      else if (path === '/api/spaces/s1/me' && SPACE.caps) body = { capabilities: SPACE.caps }
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types` && method === 'GET') body = { readonly: false, types: options.types ?? TYPES }
      else if (path === `${BASE}/types/-/survol`) body = { types: OVERVIEW }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (path === `${BASE}/modeles`) body = { readonly: false, models: [], rules: [] }
      else if (path === `${BASE}/processus`) body = { readonly: false, processes: [] }
      else if (path === `${BASE}/types/apercu`) {
        const req = JSON.parse(String(init?.body)) as { label: string; slug: string; archimate: string }
        body = {
          path: `cartographie/types/${req.slug}.schema.yaml`,
          yaml: `title: ${req.label}\nx-archimate: ${req.archimate}\ntype: object\n`,
          problems: [],
        }
      } else if (path === `${BASE}/types`) body = { type: { ...TYPES[0], state: 'created' }, revision: 'draft:1' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/types']}>
        <Routes>
          <Route path="/cartographie/types" element={<CartographiePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Cartographie — types en vignettes (ticket e7521e80)', () => {
  it('au survol : description, sources et destinations possibles, avec les relations qui les permettent (Gael, 13/12/2026)', async () => {
    setup()
    const application = await screen.findByRole('link', { name: 'Application' })
    const hover = await within(application).findByRole('tooltip', { hidden: true })
    expect(application).toHaveAttribute('aria-describedby', hover.id)
    expect(hover).toHaveTextContent('Les applications du SI.')
    expect(hover).toHaveTextContent('Sources possibles')
    expect(hover).toHaveTextContent('Client (sert)')
    // Au-delà de huit, la liste se coupe.
    expect(hover).toHaveTextContent('cible-7 (sert) … et 2 autres')
    expect(hover).not.toHaveTextContent('cible-8')
    // Sans description ni lien possible : il le dit.
    const client = within(screen.getByRole('link', { name: 'Client' })).getByRole('tooltip', { hidden: true })
    expect(client).toHaveTextContent('Pas de description.')
    expect(client).toHaveTextContent('Destinations possiblesaucune')
  })

  it('un cadenas sur la vignette d’un type qui verrouille ses objets importés (Gael, 13/12/2026)', async () => {
    setup()
    const application = await screen.findByRole('link', { name: 'Application' })
    const lock = within(application).getByRole('img', { name: 'Objets importés verrouillés : seul leur import les modifie' })
    expect(lock).toHaveTextContent('🔒')
    expect(within(screen.getByRole('link', { name: 'Client' })).queryByRole('img', { name: /verrouillés|bloquée/ })).toBeNull()
  })

  it('une vignette de la moitié droite de l’écran ouvre sa bulle vers la gauche', async () => {
    setup()
    const application = await screen.findByRole('link', { name: 'Application' })
    const rect = vi.spyOn(application, 'getBoundingClientRect').mockReturnValue({ left: 1500 } as DOMRect)
    vi.stubGlobal('innerWidth', 2000)
    fireEvent.mouseEnter(application)
    expect(application).toHaveClass('carto-type-hover-flip')
    rect.mockReturnValue({ left: 100 } as DOMRect)
    fireEvent.mouseEnter(application)
    expect(application).not.toHaveClass('carto-type-hover-flip')
  })

  it('une vignette par type, avec son type ArchiMate et ses nombres (critère 5)', async () => {
    setup()
    const client = await screen.findByRole('link', { name: 'Client' })
    // Un clic sur la vignette ouvre la fenêtre d'édition du type (ticket 5c39d4df).
    expect(client).toHaveAttribute('href', '/cartographie/types/client')
    expect(within(client).getByText('Acteur métier')).toBeInTheDocument()
    expect(within(client).getByText('2 propriétés')).toBeInTheDocument()
    expect(within(client).getByText('12 objets')).toBeInTheDocument()
    const internal = screen.getByRole('link', { name: 'Service interne' })
    expect(within(internal).getByText('Acteur métier')).toBeInTheDocument()
    expect(within(internal).getByText('nouveau')).toBeInTheDocument()
  })

  it('filtre par couche, par nom et par type ArchiMate (critère 7)', async () => {
    setup()
    await screen.findByRole('link', { name: 'Client' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Application' }))
    expect(screen.getByRole('link', { name: 'Application' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Client' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Application' }))
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer par nom…' }), 'interne')
    // Les liens « Aide » (ticket ba275df4) et « Liaisons » de l'en-tête ne sont pas des vignettes.
    const tiles = () => screen.getAllByRole('link').filter((a) => !['Aide', 'Liaisons'].includes(a.textContent ?? ''))
    expect(tiles().map((a) => a.getAttribute('aria-label'))).toEqual(['Service interne'])
    await user.clear(screen.getByRole('searchbox', { name: 'Filtrer par nom…' }))
    await user.selectOptions(screen.getByRole('combobox'), 'BusinessActor')
    expect(tiles().map((a) => a.getAttribute('aria-label'))).toEqual(['Client', 'Service interne'])
  })

  it('vue par type ArchiMate ou en vrac, filtres compris, gardée au rechargement (ticket eefff429)', async () => {
    localStorage.clear()
    setup()
    await screen.findByRole('link', { name: 'Client' })
    const user = userEvent.setup()
    expect(screen.getByRole('button', { name: 'En vrac' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('region', { name: 'Acteur métier' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Par type ArchiMate' }))
    // Couches dans l'ordre du catalogue : Métier avant Application.
    const groups = screen.getAllByRole('region')
    expect(groups.map((g) => g.getAttribute('aria-label'))).toEqual(['Acteur métier', 'Composant applicatif'])
    expect(within(groups[0]).getAllByRole('heading')[0]).toHaveTextContent('Acteur métier(2)')
    expect(within(groups[0]).getAllByRole('link').map((a) => a.getAttribute('aria-label'))).toEqual(['Client', 'Service interne'])
    // Un groupe sans carte après filtre disparaît.
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer par nom…' }), 'appli')
    expect(screen.getAllByRole('region').map((g) => g.getAttribute('aria-label'))).toEqual(['Composant applicatif'])
    expect(localStorage.getItem('ossie-carto-types-grouping')).toBe('archimate')
    localStorage.clear()
  })

  it('choisir un type sans rien saisir : nom par défaut, puis ajout (critères 1 et 2)', async () => {
    const calls = setup({ types: [] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un type' })
    await user.click(within(dialog).getByRole('button', { name: 'Composant applicatif' }))
    expect(within(dialog).getByLabelText('Libellé')).toHaveValue('Composant applicatif')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('composant-applicatif')
    expect(await within(dialog).findByText(/cartographie\/types\/composant-applicatif\.schema\.yaml/)).toBeInTheDocument()
    // Le trigramme est obligatoire (ticket 68e9dbd1) : l’ajout attend sa saisie.
    expect(within(dialog).getByRole('button', { name: 'Ajouter' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Trigramme'), 'cpa')
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/types`)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST' && c.path === `${BASE}/types`)!.body!)).toEqual({
      label: 'Composant applicatif',
      slug: 'composant-applicatif',
      archimate: 'ApplicationComponent',
      trigram: 'cpa',
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('document de détail : proposé pour un processus métier seulement (ticket 2b16e67b)', async () => {
    const calls = setup({ types: [] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un type' })
    // Acteur métier : aucun choix.
    await user.click(within(dialog).getByRole('button', { name: 'Acteur métier' }))
    expect(within(dialog).queryByLabelText('Document de détail')).not.toBeInTheDocument()
    // Processus métier : BPMN par défaut ; DMN choisi part avec l'ajout.
    await user.click(within(dialog).getByRole('button', { name: 'Processus métier' }))
    const choice = within(dialog).getByLabelText('Document de détail')
    expect(choice).toHaveValue('bpmn')
    await user.selectOptions(choice, 'dmn')
    await user.clear(within(dialog).getByLabelText('Libellé'))
    await user.type(within(dialog).getByLabelText('Libellé'), 'Décision')
    await waitFor(() =>
      expect(calls.some((c) => c.path === `${BASE}/types/apercu` && JSON.parse(c.body!).details === 'dmn')).toBe(true),
    )
    await user.type(within(dialog).getByLabelText('Trigramme'), 'DEC')
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/types`)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST' && c.path === `${BASE}/types`)!.body!)).toEqual({
      label: 'Décision',
      slug: 'decision',
      archimate: 'BusinessProcess',
      details: 'dmn',
      trigram: 'DEC',
    })
  })

  it('document de détail : Séquence proposée par défaut pour une interaction (ticket 53812186)', async () => {
    const calls = setup({ types: [] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un type' })
    await user.click(within(dialog).getByRole('button', { name: 'Interaction métier' }))
    const choice = within(dialog).getByLabelText('Document de détail')
    expect(choice).toHaveValue('sequence')
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Aucun',
      'Séquence (diagramme de séquence)',
    ])
    // Passer à un processus métier repart sur son propre défaut (BPMN), sans Séquence.
    await user.click(within(dialog).getByRole('button', { name: 'Processus métier' }))
    expect(within(dialog).getByLabelText('Document de détail')).toHaveValue('bpmn')
    expect(within(within(dialog).getByLabelText('Document de détail')).queryByRole('option', { name: /Séquence/ })).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Interaction métier' }))
    await user.type(within(dialog).getByLabelText('Trigramme'), 'inm')
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/types`)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST' && c.path === `${BASE}/types`)!.body!)).toEqual({
      label: 'Interaction métier',
      slug: 'interaction-metier',
      archimate: 'BusinessInteraction',
      details: 'sequence',
      trigram: 'inm',
    })
  })

  it('un libellé saisi est conservé quand on change de type (critère 3)', async () => {
    setup({ types: [] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Interaction métier' }))
    await user.clear(within(dialog).getByLabelText('Libellé'))
    await user.type(within(dialog).getByLabelText('Libellé'), 'Application')
    await user.click(within(dialog).getByRole('button', { name: 'Composant applicatif' }))
    expect(within(dialog).getByLabelText('Libellé')).toHaveValue('Application')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('application')
  })

  it('Accès montre la propriété acces en plus des propriétés de base (critère 4)', async () => {
    setup({ types: [] })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Accès' }))
    for (const name of ['cle', 'nom', 'documentation', 'acces']) {
      expect(within(dialog).getByText(name)).toBeInTheDocument()
    }
    expect(within(dialog).getByText('lecture, écriture, lecture-écriture')).toBeInTheDocument()
  })

  it('un slug déjà pris est refusé avant l’envoi (critère 6)', async () => {
    setup()
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: '+ Ajouter' }))[0])
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Acteur métier' }))
    await user.clear(within(dialog).getByLabelText('Libellé'))
    await user.type(within(dialog).getByLabelText('Libellé'), 'Client')
    expect(within(dialog).getByText('Ce slug est déjà pris par un type de l’espace.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Ajouter' })).toBeDisabled()
  })

  describe('droits de l’espace courant (ticket 86c29891)', () => {
    const READ = ['cartographie:read']
    const UNION = ['cartographie:read', 'cartographie:write']

    it('écrire ailleurs ne donne pas « + Ajouter » (un type) ici', async () => {
      // Contributrice sur un autre espace (union de la session), lectrice sur celui-ci.
      SPACE.union = UNION
      SPACE.caps = READ
      setup({ capabilities: ['cartographie:read'] })
      expect(await screen.findByRole('link', { name: 'Client' })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: '+ Ajouter' })).not.toBeInTheDocument()
    })

    it('écrire ici donne « + Ajouter »', async () => {
      SPACE.union = UNION
      SPACE.caps = UNION
      setup({ capabilities: ['cartographie:read'] })
      expect((await screen.findAllByRole('button', { name: '+ Ajouter' })).length).toBeGreaterThan(0)
    })
  })

  it('sans le droit de modifier : vignettes visibles, pas de « + Ajouter » (critère 8)', async () => {
    setup({ capabilities: ['cartographie:read'] })
    expect(await screen.findByRole('link', { name: 'Client' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Ajouter' })).not.toBeInTheDocument()
    // « Liaisons » se lit sans droit de modifier : le bouton reste.
    expect(screen.getByRole('link', { name: 'Liaisons' })).toHaveAttribute('href', '/cartographie/liaisons')
  })

  it('« Liaisons » à côté de « + Ajouter » (retiré du menu Cartographie, 03/12/2026)', async () => {
    setup()
    const add = (await screen.findAllByRole('button', { name: '+ Ajouter' }))[0]
    const liaisons = screen.getByRole('link', { name: 'Liaisons' })
    expect(liaisons).toHaveAttribute('href', '/cartographie/liaisons')
    expect(liaisons.parentElement).toBe(add.parentElement)
  })
})
