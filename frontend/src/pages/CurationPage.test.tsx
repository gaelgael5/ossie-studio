import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from '../apiClient'
import { CurationPage } from './CurationPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// BlockNote ne tourne pas dans jsdom : une doublure garde le contrat de
// l'éditeur (texte initial en Markdown, `getMarkdown` à l'enregistrement).
vi.mock('../components/MarkdownEditor', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    default: function FakeEditor({
      initial,
      editable = true,
      onReady,
      onChange,
      label,
    }: {
      initial: string
      editable?: boolean
      onReady: (h: { getMarkdown: () => string }) => void
      onChange?: () => void
      label: string
    }) {
      const ref = useRef<HTMLTextAreaElement>(null)
      useEffect(() => {
        onReady({ getMarkdown: () => ref.current?.value ?? '' })
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, [])
      return <textarea ref={ref} aria-label={`éditeur ${label}`} defaultValue={initial} readOnly={!editable} onChange={() => onChange?.()} />
    },
  }
})

const BASE = '/api/spaces/s1/branches/b1'

const SUMMARY = {
  source: 'api-boutique',
  path: 'commande.schema.yaml',
  title: 'Commande',
  kind: 'class',
  parser: 'csharp',
  origin: 'Ventes/Commande.cs',
  folder: 'Ventes',
  property_count: 3,
  raw_fields: 4,
  undescribed: 1,
  described: false,
  modified: false,
  orphan: false,
  property_names: ['Client', 'CreeLe', 'Numero', 'numeroCommande'],
  classification: [{ scheme: 'classification', values: ['Restreint'], declared: false, extra: 1 }],
  class_levels: ['classification/Interne', 'classification/Restreint'],
}
const CLIENT = {
  ...SUMMARY,
  path: 'client.schema.yaml',
  title: 'Client',
  undescribed: 0,
  modified: true,
  property_names: ['Email'],
  classification: [],
  class_levels: [],
}
// Schéma de classification (ticket 5e8680d7).
const SCHEME = {
  id: 'classification',
  name: 'Classification',
  badge_prefix: '',
  multi_value: false,
  levels: [
    { name: 'Interne', label: 'Interne', short_name: '', rank: 1, color: '#3b5bdb' },
    { name: 'Restreint', label: 'Restreint', short_name: '', rank: 3, color: '#c92a2a' },
  ],
}
const GOVERNANCE = {
  schemes: [SCHEME],
  object: [
    {
      scheme: 'classification',
      values: ['Restreint'],
      declared: false,
      declared_value: [],
      extra: 1,
      derived_from: ['Restreint', 'Interne'],
      gap: null,
      invalid: false,
    },
  ],
  fields: [
    { name: 'Numero', values: { classification: ['Restreint'] } },
    { name: 'Client', values: { classification: ['Interne'] }, rules: { classification: { rule: 'clients', rule_name: 'Clients' } } },
    { name: 'CreeLe', values: {} },
  ],
  invalid: [],
}
const MERMAID = 'Articles commandés.\n\n```mermaid\ngraph TD; A-->B\n```\n'
const DETAIL = {
  ...SUMMARY,
  description: '',
  business_name: '',
  properties: [
    {
      name: 'Numero',
      business_name: 'numeroCommande',
      type: 'string',
      format: '',
      max_length: 20,
      ref: null,
      external: '',
      description: 'Numéro lisible.',
      missing: false,
    },
    {
      name: 'Client',
      business_name: '',
      type: '',
      format: '',
      max_length: null,
      ref: { source: 'api-boutique', path: 'client.schema.yaml', title: 'Client', kind: 'field', retained: true },
      external: '',
      description: MERMAID,
      missing: false,
    },
    {
      name: 'CreeLe',
      business_name: '',
      type: 'string',
      format: 'date-time',
      max_length: null,
      ref: null,
      external: '',
      description: '',
      missing: false,
    },
  ],
  governance: GOVERNANCE,
}

const EMPTY_ENRICHMENT = { path: '', title: '', object: { name: '', tags: [] }, fields: [] }
let enrichment: unknown = EMPTY_ENRICHMENT
// Enum retenue (ticket a972e813) : pas de propriété, des valeurs.
const STATUT = { ...SUMMARY, path: 'statut.schema.yaml', title: 'Statut', kind: 'enum', property_count: 0 }
const STATUT_MEMBERS = [
  { name: 'Unknown', value: 0, description: 'Inconnu' },
  { name: 'Borrowed', value: 1 },
]

function mockApi(
  capabilities: string[] = ['curation:read', 'curation:write'],
  assets = [SUMMARY, CLIENT],
  domains: unknown[] = [],
  definitions: unknown[] = [],
) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/curation-assets`)
        body = {
          sources: assets.length ? [{ slug: 'api-boutique', label: 'api-boutique' }] : [],
          assets,
          schemes: [SCHEME],
        }
      else if (path === `${BASE}/domains`) body = { domains }
      else if (path.startsWith(`${BASE}/definitions?`)) body = { definitions, problems: [], domains: [], total: 1 }
      else if (path.startsWith(`${BASE}/curation-assets/asset/history`)) body = { commits: [] }
      else if (path.startsWith(`${BASE}/curation-assets/asset`)) {
        body = path.includes('client.schema.yaml')
          ? { ...DETAIL, ...CLIENT, properties: [] }
          : path.includes('statut.schema.yaml')
            ? { ...DETAIL, ...STATUT, properties: [], enum_members: STATUT_MEMBERS }
            : DETAIL
      } else if (method === 'PUT' && path.endsWith('/curation/enrich')) body = { ok: true, commit: 'draft:2' }
      else if (method === 'PUT' && path.endsWith('/curation/classify')) body = { ok: true, commit: 'draft:3' }
      else if (path.includes('/curation/enrichment'))
        body = enrichment
      return Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(JSON.stringify(body)),
        json: () => Promise.resolve(body),
      })
    }),
  )
  return calls
}

function renderPage(url = '/curation') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <CurationPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  setCurrentWorkspace('s1', 'b1')
  enrichment = EMPTY_ENRICHMENT
})
afterEach(() => vi.unstubAllGlobals())

describe('CurationPage', () => {
  it('liste les seuls assets retenus, avec compteurs et filtres', async () => {
    mockApi()
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByRole('button', { name: /Commande/ })).toBeInTheDocument()
    expect(screen.getByText('1 à décrire')).toBeInTheDocument()
    expect(screen.getByText('décrit')).toBeInTheDocument()
    expect(screen.getByText(/Seuls les objets retenus apparaissent ici/)).toBeInTheDocument()
    // La recherche porte aussi sur les propriétés (nom raw ou métier).
    await user.type(screen.getByRole('searchbox'), 'numerocom')
    expect(screen.getByRole('button', { name: /Commande/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Client/ })).not.toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox'))
    await user.click(screen.getByRole('button', { name: 'Sans description (1)' }))
    expect(screen.queryByRole('button', { name: /Client/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifiés dans raw (1)' }))
    expect(screen.getByRole('button', { name: /Client/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Commande/ })).not.toBeInTheDocument()
  })

  it('aucun asset : renvoie vers l’Explorateur raw', async () => {
    mockApi(undefined, [])
    renderPage()
    expect(await screen.findByText('Aucun asset retenu sur cette branche.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Retenir des objets depuis l’Explorateur raw' })).toBeInTheDocument()
  })

  it('tableau des propriétés : nom métier, nom raw, type, début de description, mermaid', async () => {
    mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    const table = await screen.findByRole('table')
    expect(within(table).getByText('numeroCommande')).toBeInTheDocument()
    expect(within(table).getByText('raw : Numero')).toBeInTheDocument()
    expect(within(table).getByText('string ≤ 20')).toBeInTheDocument()
    expect(within(table).getByText('date-time')).toBeInTheDocument()
    expect(within(table).getByText('mermaid')).toBeInTheDocument()
    expect(within(table).getByText('— à décrire')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Voir dans l’Explorateur raw' })).toHaveAttribute(
      'href',
      '/sources?tab=raw&source=api-boutique&path=Ventes&sel=commande.schema.yaml',
    )
    // Une référence vers un asset retenu le sélectionne.
    await user.click(within(table).getByRole('button', { name: '→ Client' }))
    expect(await screen.findByRole('heading', { name: 'Client' })).toBeInTheDocument()
  })

  it('enum retenue : ses valeurs (nom, valeur, description) à la place des propriétés (ticket a972e813)', async () => {
    mockApi(undefined, [SUMMARY, STATUT])
    renderPage('/curation?source=api-boutique&path=statut.schema.yaml')
    const table = await screen.findByRole('table', { name: 'Valeurs de Statut' })
    const rows = within(table).getAllByRole('row').map((r) => r.textContent)
    expect(rows).toEqual(['NomValeurDescription', 'Unknown0Inconnu', 'Borrowed1—'])
    expect(screen.queryByText('Aucune propriété retenue.')).not.toBeInTheDocument()
  })

  it('les définitions qui citent un champ, avec `definitions:read` (ticket 68678a0d)', async () => {
    const actif = { key: 'client-actif', term: 'Client actif', excerpt: 'A commandé récemment.', cited_fields: ['Client'] }
    const calls = mockApi(['curation:read', 'definitions:read'], undefined, [], [actif])
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    const table = await screen.findByRole('table')
    const link = await within(table).findByRole('link', { name: 'Client actif' })
    expect(link).toHaveAttribute('href', '/definitions/client-actif')
    // Sur la ligne du champ cité, et sur elle seule.
    expect(link.closest('tr')).toHaveTextContent('raw : Client')
    expect(within(table).getAllByText(/Définition :/)).toHaveLength(1)
    expect(
      calls.some(
        (c) => c.path === `${BASE}/definitions?asset_source=api-boutique&asset_path=commande.schema.yaml`,
      ),
    ).toBe(true)
  })

  it('sans `definitions:read` : pas de définitions sur les champs (ticket 68678a0d)', async () => {
    const actif = { key: 'client-actif', term: 'Client actif', excerpt: '', cited_fields: ['Client'] }
    const calls = mockApi(['curation:read'], undefined, [], [actif])
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    const table = await screen.findByRole('table')
    expect(within(table).queryByText(/Définition :/)).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/definitions'))).toBe(false)
  })

  it('« Rédiger » : la description existante s’ouvre telle quelle, « Enregistrer » n’envoie qu’elle', async () => {
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    await user.click(await screen.findByRole('button', { name: 'Rédiger la description de Client' }))
    const dialog = screen.getByRole('dialog')
    const editor = await within(dialog).findByRole('textbox')
    expect(editor).toHaveValue(MERMAID)
    await user.clear(editor)
    await user.type(editor, 'Client qui a passé la commande.')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/sources/api-boutique/curation/enrich`)
    expect(JSON.parse(put.body!)).toEqual({
      path: 'commande.schema.yaml',
      fields: { Client: { description: 'Client qui a passé la commande.' } },
    })
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] })
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('description de la source : affichée « de la source » tant que rien n’est rédigé (bug f578d601)', async () => {
    const detail = {
      ...DETAIL,
      source_description: 'Commandes passées sur la boutique.',
      properties: DETAIL.properties.map((p) =>
        p.name === 'CreeLe' ? { ...p, source_description: 'Date when the order was created' } : p,
      ),
    }
    mockApi()
    const base = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((path, init) =>
      String(path).startsWith(`${BASE}/curation-assets/asset?`)
        ? Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(detail)) } as Response)
        : base(path, init),
    )
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    const table = await screen.findByRole('table')
    expect(within(table).getByText('Date when the order was created')).toBeInTheDocument()
    expect(within(table).getByText('de la source')).toBeInTheDocument()
    expect(within(table).queryByText('— à décrire')).not.toBeInTheDocument()
    // Rédiger part d’un texte vide, la description de la source restant visible.
    await user.click(screen.getByRole('button', { name: 'Rédiger la description de CreeLe' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Date when the order was created')).toBeInTheDocument()
    expect(await within(dialog).findByRole('textbox')).toHaveValue('')
  })

  it('« Annuler » sans rien taper : ferme tout de suite, sans rien écrire', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    await user.click(await screen.findByRole('button', { name: 'Rédiger la description de CreeLe' }))
    const dialog = screen.getByRole('dialog')
    await within(dialog).findByRole('textbox')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  // Ticket 2 de l'epic « Ne jamais perdre une saisie » : fermer la fenêtre de rédaction
  // avec un texte modifié ouvre la fenêtre de la garde.
  describe('garde de sortie de la fenêtre de rédaction', () => {
    async function openAndType(user: ReturnType<typeof userEvent.setup>) {
      renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
      await user.click(await screen.findByRole('button', { name: 'Rédiger la description de CreeLe' }))
      const dialog = screen.getByRole('dialog', { name: /CreeLe/ })
      const editor = await within(dialog).findByRole('textbox')
      await user.type(editor, 'brouillon')
      return { dialog, editor }
    }

    it('« Annuler » puis « Rester » : la fenêtre et le texte restent', async () => {
      mockApi()
      const user = userEvent.setup()
      const { dialog, editor } = await openAndType(user)
      await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
      const guard = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
      await user.click(within(guard).getByRole('button', { name: 'Rester' }))
      expect(screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })).not.toBeInTheDocument()
      expect(editor).toHaveValue('brouillon')
    })

    it('la croix puis « Quitter sans enregistrer » : ferme sans rien écrire', async () => {
      const calls = mockApi()
      const user = userEvent.setup()
      const { dialog } = await openAndType(user)
      await user.click(within(dialog).getByRole('button', { name: 'Fermer' }))
      const guard = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
      await user.click(within(guard).getByRole('button', { name: 'Quitter sans enregistrer' }))
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    })

    it('« Enregistrer et quitter » réussi : le texte part et la fenêtre se ferme', async () => {
      const calls = mockApi()
      const user = userEvent.setup()
      const { dialog } = await openAndType(user)
      await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
      const guard = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
      await user.click(within(guard).getByRole('button', { name: 'Enregistrer et quitter' }))
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({
        path: 'commande.schema.yaml',
        fields: { CreeLe: { description: 'brouillon' } },
      })
    })

    it('« Enregistrer et quitter » refusé : la fenêtre reste, texte intact, erreur visible', async () => {
      mockApi()
      const base = vi.mocked(fetch).getMockImplementation()!
      vi.mocked(fetch).mockImplementation((path, init) =>
        init?.method === 'PUT'
          ? Promise.resolve({
              ok: false,
              status: 403,
              text: () => Promise.resolve(JSON.stringify({ error: 'forbidden' })),
            } as Response)
          : base(path, init),
      )
      const user = userEvent.setup()
      const { dialog, editor } = await openAndType(user)
      await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
      const guard = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
      await user.click(within(guard).getByRole('button', { name: 'Enregistrer et quitter' }))
      expect(await within(dialog).findByRole('alert')).toBeInTheDocument()
      expect(screen.getByRole('dialog', { name: /CreeLe/ })).toBeInTheDocument()
      expect(editor).toHaveValue('brouillon')
    })
  })

  it('description de l’asset : même fenêtre, sur l’objet', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=description')
    expect(await screen.findByText('— à décrire')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rédiger' }))
    const dialog = screen.getByRole('dialog')
    await user.type(await within(dialog).findByRole('textbox'), 'Une commande.')
    await user.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({
      path: 'commande.schema.yaml',
      obj: { description: 'Une commande.' },
    })
  })

  it('sans curation:write : « Rédiger » désactivé', async () => {
    mockApi(['curation:read'])
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    const write = await screen.findByRole('button', { name: 'Rédiger la description de CreeLe' })
    expect(write).toBeDisabled()
  })

  it('classification : badges, valeur dérivée avec +N, déclarer sur l’asset et classer un champ', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    expect(await screen.findByText('dérivée des champs (Restreint, Interne)')).toBeInTheDocument()
    expect(screen.getAllByText('+1').length).toBeGreaterThan(0)
    await user.selectOptions(screen.getByRole('combobox', { name: 'Déclarer Classification sur l’asset' }), 'Interne')
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/curation/classify'))).toBe(true))
    expect(JSON.parse(calls.find((c) => c.path.endsWith('/curation/classify'))!.body!)).toEqual({
      path: 'commande.schema.yaml',
      obj: { classification: ['Interne'] },
    })
    await user.click(screen.getByRole('button', { name: 'Classer CreeLe pour Classification' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Classer CreeLe pour Classification' }), 'Restreint')
    await waitFor(() =>
      expect(calls.filter((c) => c.path.endsWith('/curation/classify')).map((c) => JSON.parse(c.body!))).toContainEqual({
        path: 'commande.schema.yaml',
        fields: { CreeLe: { classification: ['Restreint'] } },
      }),
    )
  })

  it('valeur posée par règle : marquée « par règle », déclarer une autre valeur (ticket 568a0547)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    expect(await screen.findByText('par règle')).toBeInTheDocument()
    expect(screen.getByTitle('par la règle « Clients »')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Déclarer une autre valeur pour Client (Classification)' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Classer Client pour Classification' }), 'Restreint')
    await waitFor(() =>
      expect(calls.filter((c) => c.path.endsWith('/curation/classify')).map((c) => JSON.parse(c.body!))).toContainEqual({
        path: 'commande.schema.yaml',
        fields: { Client: { classification: ['Restreint'] } },
      }),
    )
  })

  it('valeur posée par règle : la retirer (droit gouvernance, ticket 77ce0d79)', async () => {
    const calls = mockApi(['curation:read', 'curation:write', 'governance:write'])
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    await user.click(await screen.findByRole('button', { name: 'Retirer la valeur posée par règle sur Client (Classification)' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/governance/classification-removals'))).toBe(true))
    const sent = calls.find((c) => c.path.endsWith('/governance/classification-removals'))!
    expect(JSON.parse(sent.body!)).toMatchObject({
      object: 'api-boutique/commande.schema.yaml',
      field: 'Client',
      scheme: 'classification',
      rule: 'clients',
    })
  })

  it('valeur posée par règle : sans droit gouvernance, pas de « Retirer »', async () => {
    mockApi()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    expect(await screen.findByText('par règle')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Retirer la valeur posée par règle/ })).not.toBeInTheDocument()
  })

  it('domaine qui référence des assets absents : signalé, filtre compris (bug 206d434c)', async () => {
    const shop = {
      name: 'vente-a-l-article', label: 'Vente à l’article', description: '', consultable: 0, virtual: 3, warnings: [],
      assets: [
        { source: 'api-boutique', path: 'commande.schema.yaml' },
        { source: 'shop-backend', path: 'paniers.schema.yaml' },
        { source: 'shop-backend', path: 'produit.schema.yaml' },
      ],
    }
    const other = { ...shop, name: 'complet', label: 'Complet', assets: [{ source: 'api-boutique', path: 'commande.schema.yaml' }] }
    mockApi(undefined, undefined, [shop, other])
    renderPage()
    const banner = await screen.findByText('Vente à l’article : 2 assets référencés absents de la Curation')
    const box = banner.closest('[role="status"]')!
    expect(box).toHaveTextContent('shop-backend / paniers.schema.yaml')
    expect(box).toHaveTextContent('shop-backend / produit.schema.yaml')
    // Comment résoudre (ticket 7787976d) : retenir à nouveau, ou retirer du domaine.
    expect(box).toHaveTextContent('Pour corriger : retenez à nouveau')
    const retain = within(box as HTMLElement).getAllByRole('link', { name: 'Retenir à nouveau' })
    expect(retain[0]).toHaveAttribute('href', '/sources?tab=raw&source=shop-backend&sel=paniers.schema.yaml')
    expect(within(box as HTMLElement).getAllByRole('link', { name: 'Retirer du domaine' })[0]).toHaveAttribute('href', '/domaines/vente-a-l-article')
    // Un domaine complet ne produit aucun bandeau.
    expect(screen.queryByText(/^Complet :/)).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filtrer par domaine' }), 'vente-a-l-article')
    expect(screen.getByText('Vente à l’article : 2 assets référencés absents de la Curation')).toBeInTheDocument()
    // Vérification du 11/12/2026 : l'asset présent du domaine reste dans la liste filtrée,
    // un asset hors du domaine n'y est plus.
    expect(screen.getByText('Commande')).toBeInTheDocument()
    expect(screen.queryByText('Client')).not.toBeInTheDocument()
  })

  it('asset orphelin (raw disparu) : marqué dans la liste, filtre « Orphelins » (ticket ce21a9e8)', async () => {
    mockApi(undefined, [SUMMARY, { ...CLIENT, orphan: true }])
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByText('orphelin')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Orphelins (1)' }))
    expect(screen.queryByText('Commande')).not.toBeInTheDocument()
    expect(screen.getByText('Client')).toBeInTheDocument()
  })

  it('sans orphelin : pas de filtre « Orphelins »', async () => {
    mockApi()
    renderPage()
    expect(await screen.findByText('Client')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Orphelins/ })).not.toBeInTheDocument()
  })

  it('filtre par niveau : un asset apparaît si l’un de ses niveaux (champs compris) correspond', async () => {
    mockApi()
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByText('Client')).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filtrer par niveau de classification' }), 'classification/Interne')
    expect(screen.getByText('Commande')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^C?Client/ })).not.toBeInTheDocument()
  })

  it('renommer le dataset dérivé dans chaque domaine où l’asset est utilisé (ticket a35376b9)', async () => {
    const domain = (name: string, label: string, dataset: string) => ({
      name, label, description: '', consultable: 1, virtual: 0, warnings: [],
      assets: [{ source: 'api-boutique', path: 'commande.schema.yaml', dataset }],
    })  // prettier-ignore
    const calls = mockApi(undefined, undefined, [
      domain('ventes', 'Ventes', 'Commande'),
      domain('achats', 'Achats', 'Commande_api'),
    ])
    const user = userEvent.setup()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    // Chaque domaine garde son propre nom de dataset.
    expect(await screen.findByRole('button', { name: 'Renommer le dataset Commande dans le domaine Ventes' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Renommer le dataset Commande_api dans le domaine Achats' }))
    const input = screen.getByLabelText('Nouveau nom')
    await user.clear(input)
    await user.type(input, 'Achat')
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/domains/achats/datasets/Commande_api`)
    expect(JSON.parse(put.body!)).toEqual({ name: 'Achat', confirm: false })
  })

  it('sans `curation:write` : pas de renommage proposé', async () => {
    mockApi(['curation:read'], undefined, [
      { name: 'ventes', label: 'Ventes', description: '', consultable: 1, virtual: 0, warnings: [],
        assets: [{ source: 'api-boutique', path: 'commande.schema.yaml', dataset: 'Commande' }] },
    ])  // prettier-ignore
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml')
    expect(await screen.findByRole('link', { name: 'Ventes' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Renommer le dataset/ })).not.toBeInTheDocument()
  })

  it('tags hérités du raw : à part des tags de l’asset, en lecture (ticket c3439b15)', async () => {
    enrichment = {
      ...EMPTY_ENRICHMENT,
      object: { name: '', tags: ['propre'] },
      raw_tags: [{ tag: 'technique/api', rule_name: 'Contrôleurs', via_title: 'ControllerBase' }],
    }
    mockApi()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    const inherited = await screen.findByLabelText('Tags hérités du raw')
    const tag = within(inherited).getByText('technique/api')
    expect(tag).toHaveAttribute('title', 'Règle « Contrôleurs » — hérité de ControllerBase')
    expect(within(inherited).queryByText('propre')).not.toBeInTheDocument()
    expect(within(inherited).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByText('propre')).toBeInTheDocument()
  })

  it('sans tag hérité du raw : pas de rangée', async () => {
    mockApi()
    renderPage('/curation?source=api-boutique&path=commande.schema.yaml&tab=governance')
    expect(await screen.findByText('Tags de l’asset')).toBeInTheDocument()
    expect(screen.queryByText('Tags hérités du raw')).not.toBeInTheDocument()
  })
})
