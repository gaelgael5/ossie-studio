import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DomainPage, DomainsPage } from './DomainsPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/domains'
const DETAIL = {
  name: 'expedition',
  label: 'Expédition',
  description: 'Commandes',
  consultable: 0,
  virtual: 2,
  assets: [],
  warnings: [],
  datasets: [
    { name: 'Order', source: 'raw:app/order.schema.yaml', consultable: false, derived: true, asset: { source: 'app', path: 'order.schema.yaml' }, description: '', fields: [{ name: 'id' }], primary_key: [] },
    { name: 'Customer', source: 'raw:app/customer.schema.yaml', consultable: false, derived: true, asset: { source: 'app', path: 'customer.schema.yaml' }, description: '', fields: [], primary_key: [] },
  ],
  relationships: [],
  references: [{ name: 'Order_customer', from_dataset: 'Order', field: 'customer', to_dataset: 'Customer', kind: 'field', cardinality: 'n:1' }],
  datatypes: ['String', 'Integer', 'Decimal', 'Float', 'Boolean', 'Date', 'Time', 'DateTime', 'DateTimeTz', 'Opaque'],
}
const MANUAL = {
  name: 'Tarif',
  source: 'logistique.public.tarif',
  consultable: true,
  derived: false,
  asset: null,
  description: '',
  fields: [{ name: 'code', expression: 'code', description: '', label: '', datatype: 'String', property: '' }],
  primary_key: ['code'],
  unique_keys: [],
}

function setup(
  url: string,
  domains: unknown[] = [],
  options: {
    detail?: unknown
    impactsOnce?: boolean
    capabilities?: string[]
    definitions?: unknown[]
    impacts?: unknown[]
    /** Refus du serveur à chaque écriture d'un dataset (droits, verrou). */
    refusal?: { status: number; error: string; error_args: Record<string, unknown> }
  } = {},
) {
  let impacts = options.impactsOnce ?? false
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      let status = method === 'DELETE' ? 204 : 200
      if (path.startsWith(`${BASE}/expedition/datasets`) && !path.includes('/referentiel-link') && method !== 'DELETE') {
        const sent = JSON.parse(String(init?.body))
        if (options.refusal) {
          status = options.refusal.status
          body = { error: options.refusal.error, error_args: options.refusal.error_args }
        } else if (impacts && !sent.confirm) {
          impacts = false
          status = 409
          body = {
            error: 'dataset_change_impacts',
            error_args: { impacts: options.impacts ?? [{ kind: 'relationship', name: 'panier_tarif', effect: 'follows' }] },
          }
        } else body = { dataset: { ...MANUAL, ...sent }, impacts: [] }
      } else if (path.endsWith('/curation-assets/referentiels')) {
        body = {
          readonly: false,
          referentiels: [
            { name: 'pays', title: 'Pays', schema: 'referentiels/pays/modele.schema.yaml', key: ['code'], properties: [{ name: 'code', type: 'string' }] },
          ],
        }
      } else if (path.includes('/referentiel-link')) {
        body = { ok: true, fields: ['code'] }
      } else if (path === '/api/session') body = { authenticated: true, capabilities: options.capabilities ?? ['curation:read', 'curation:write'] }
      else if (path.startsWith('/api/spaces/s1/branches/b1/definitions?'))
        body = { definitions: options.definitions ?? [], problems: [], domains: [], total: 1 }
      else if (path === BASE && method === 'GET') body = { domains }
      else if (path === BASE) body = { ...DETAIL, datasets: undefined }
      else if (path === `${BASE}/expedition` && method === 'PATCH') body = { ...DETAIL, ...JSON.parse(String(init?.body)) }
      else if (path === `${BASE}/expedition`) body = options.detail ?? DETAIL
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(status === 204 ? '' : JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/domaines" element={<DomainsPage />} />
          <Route path="/domaines/:name" element={<DomainPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Domaines (tickets a7baaaa3, 36d35a88)', () => {
  it('les définitions qui citent un dataset, avec `definitions:read` (ticket 68678a0d)', async () => {
    const actif = {
      key: 'client-actif',
      term: 'Client actif',
      excerpt: 'A commandé dans les douze derniers mois.',
      cited_datasets: ['Customer'],
    }
    const calls = setup('/domaines/expedition', [], {
      capabilities: ['curation:read', 'definitions:read'],
      definitions: [actif],
    })
    const link = await screen.findByRole('link', { name: 'Client actif' })
    expect(link).toHaveAttribute('href', '/definitions/client-actif')
    expect(link).toHaveAttribute('title', 'A commandé dans les douze derniers mois.')
    expect(link.closest('div')).toHaveTextContent('Définition : Client actif')
    expect(screen.getAllByRole('link', { name: 'Client actif' })).toHaveLength(1)
    expect(calls.some((c) => c.path === '/api/spaces/s1/branches/b1/definitions?dataset_domain=expedition')).toBe(true)
  })

  it('sans `definitions:read` : ni définitions ni appel à leur API (ticket 68678a0d)', async () => {
    const calls = setup('/domaines/expedition', [], { definitions: [{ key: 'a', term: 'A', excerpt: '', cited_datasets: ['Order'] }] })
    expect(await screen.findByText('Datasets virtuels (2)')).toBeInTheDocument()
    expect(screen.queryByText(/Définition :/)).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/definitions'))).toBe(false)
  })

  it('liste vide puis création', async () => {
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup('/domaines')
    expect(await screen.findByText(/Aucun domaine/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Nouveau domaine' }))
    await user.type(screen.getByLabelText('Libellé'), 'Retrait en magasin DRIVE')
    expect(screen.getByLabelText('Slug')).toHaveValue('retrait-en-magasin-drive')
    await user.click(screen.getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      name: 'retrait-en-magasin-drive',
      label: 'Retrait en magasin DRIVE',
      description: '',
    })
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('toute la ligne de la liste ouvre le domaine', async () => {
    setup('/domaines', [{ ...DETAIL, datasets: undefined }])
    const user = userEvent.setup()
    await user.click(await screen.findByText('Commandes'))
    expect((await screen.findAllByText('Order')).length).toBeGreaterThan(0)
  })

  it('« Éditer » change libellé et description, sans ouvrir le domaine', async () => {
    const calls = setup('/domaines', [{ ...DETAIL, datasets: undefined }])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Éditer le domaine Expédition' }))
    // Le bouton n'a pas ouvert le domaine : la liste est toujours là.
    expect(screen.getByRole('dialog', { name: 'Éditer le domaine Expédition' })).toBeInTheDocument()
    expect(screen.getByText('expedition', { selector: 'code' })).toBeInTheDocument()
    const label = screen.getByLabelText('Libellé')
    await user.clear(label)
    await user.type(label, 'Vente à l’article')
    const desc = screen.getByLabelText('Description')
    await user.clear(desc)
    await user.type(desc, 'Vue par l’article')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PATCH')!.body!)).toEqual({
      label: 'Vente à l’article',
      description: 'Vue par l’article',
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('supprimer le domaine revient tout de suite à la liste, sans relire la fiche supprimée', async () => {
    const domains = [{ name: 'expedition', label: 'Expédition', description: '', consultable: 0, virtual: 2, assets: [], warnings: [] }]
    const calls = setup('/domaines/expedition', domains)
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Expédition' })
    await user.click(screen.getByRole('button', { name: 'Supprimer le domaine' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Supprimer le domaine' }))
    expect(await screen.findByRole('heading', { name: 'Domaines' })).toBeInTheDocument()
    const deleted = calls.findIndex((c) => c.method === 'DELETE' && c.path === `${BASE}/expedition`)
    expect(deleted).toBeGreaterThanOrEqual(0)
    // La fiche supprimée n'est plus demandée ; la liste, si.
    const after = calls.slice(deleted + 1)
    expect(after.some((c) => c.method === 'GET' && c.path === `${BASE}/expedition`)).toBe(false)
    await waitFor(() => expect(calls.slice(deleted + 1).some((c) => c.method === 'GET' && c.path === BASE)).toBe(true))
  })

  // Ticket 02705240 : lire le domaine suffit pour télécharger son document Ossie complet.
  it('écran du domaine : « Télécharger le document Ossie » avec le seul droit de lire (ticket 02705240)', async () => {
    setup('/domaines/expedition', [], { capabilities: ['curation:read'] })
    await screen.findByRole('heading', { name: 'Expédition' })
    const button = await screen.findByRole('button', { name: 'Télécharger le document Ossie' })
    // Seulement des datasets virtuels : pas de choix, le fichier du document virtuel.
    expect(button).toHaveAttribute('title', 'expedition.virtuel.ossie.yaml')
    expect(screen.queryByRole('combobox', { name: 'Document Ossie à télécharger' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Éditer' })).toBeNull()
  })

  it('écran du domaine : datasets virtuels, liens, retrait d’un dataset', async () => {
    const calls = setup('/domaines/expedition')
    expect(await screen.findByText('Datasets virtuels (2)')).toBeInTheDocument()
    expect(screen.getByText('Order.customer → Customer (référence, n:1)')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Voir l’asset' })[0]).toHaveAttribute(
      'href',
      '/curation?source=app&path=order.schema.yaml',
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer Customer du domaine' }))
    // Customer a des liens : l'écran le dit et demande de confirmer (ticket 4e856094).
    const confirm = await screen.findByRole('alertdialog', { name: 'Retirer Customer du domaine' })
    expect(confirm).toHaveTextContent('retire aussi ses 1 relation(s), référence(s) et métrique(s)')
    await user.click(within(confirm).getByRole('button', { name: 'Retirer' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/expedition/datasets/Customer`)).toBe(true),
    )
  })

  it('champs d’un dataset dérivé : lien hérité de l’asset, partiel signalé (ticket 65235f64)', async () => {
    const link = (property: string, extra: Record<string, unknown> = {}) => ({
      referentiel: 'degressifs', title: 'Dégressifs', schema: 'referentiels/degressifs/modele.schema.yaml', property,
      group: 'g1', key_index: 1, key_size: 2, linked_keys: 2, status: 'ok', missing: [], members: [property],
      inherited: true, ...extra,
    })
    const order = {
      ...DETAIL.datasets[0],
      fields: [
        { name: 'statut', expression: 'statut', description: '', label: '', datatype: 'String', property: 'statut', referentiel: { ...link('code'), referentiel: 'statuts', key_size: 1, group: '' } },
        { name: 'pays', expression: 'pays', description: '', label: '', datatype: 'String', property: 'pays', referentiel: link('pays', { status: 'partial', linked_keys: 1, missing: ['canal'] }) },
        { name: 'montant', expression: 'montant', description: '', label: '', datatype: 'Decimal', property: 'montant', referentiel: null },
      ],
    }
    setup('/domaines/expedition', [], { detail: { ...DETAIL, datasets: [order] } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Champs de Order' }))
    const table = screen.getByRole('table', { name: 'Champs de Order' })
    expect(table).toHaveTextContent('statuts · code')
    expect(table).toHaveTextContent('degressifs · pays · clé 1/2')
    expect(table).toHaveTextContent('Lien partiel : la clé demande aussi canal.')
    expect(screen.getAllByText('hérité de l’asset')).toHaveLength(2)
    // Lecture seule : aucun bouton pour lier ou délier sur un dataset dérivé.
    expect(screen.queryByRole('button', { name: /Lier/ })).not.toBeInTheDocument()
  })

  it('dataset dérivé qui suit son asset : orphelin signalé, champ disponible ajouté à la demande (ticket f4cf2f77)', async () => {
    const order = {
      ...DETAIL.datasets[0],
      asset_state: 'orphan',
      available_fields: [
        { name: 'date', datatype: 'Date' },
        { name: 'total', datatype: 'Decimal' },
      ],
    }
    const customer = { ...DETAIL.datasets[1], asset_state: 'missing', available_fields: [] }
    const calls = setup('/domaines/expedition', [], { detail: { ...DETAIL, datasets: [order, customer] } })
    expect(
      await screen.findByText('1 dataset dont l’objet raw a disparu : Order. Rien n’est supprimé.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('1 dataset dont l’asset n’est plus dans la Curation : Customer. Rien n’est supprimé.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Objet raw disparu')).toBeInTheDocument()
    expect(screen.getByText('Asset absent')).toBeInTheDocument()
    expect(screen.getByText('2 champs disponibles')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Champs de Order' }))
    const available = screen.getByRole('region', { name: 'Champs disponibles de Order' })
    const add = within(available).getByRole('button', { name: 'Ajouter au dataset' })
    // Rien n'est ajouté seul : il faut cocher.
    expect(add).toBeDisabled()
    await user.click(within(available).getByRole('checkbox', { name: /total/ }))
    await user.click(add)
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/expedition/datasets/Order/fields`)).toBe(true),
    )
    const sent = calls.find((c) => c.path === `${BASE}/expedition/datasets/Order/fields`)!
    expect(JSON.parse(sent.body!)).toEqual({ fields: ['total'] })
  })

  it('dataset dérivé : tags de l’asset et tags hérités du raw, distingués (ticket c3439b15)', async () => {
    const order = {
      ...DETAIL.datasets[0],
      asset_tags: ['propre'],
      raw_tags: [{ tag: 'technique/api', rule_name: 'Contrôleurs', via_title: '' }],
    }
    setup('/domaines/expedition', [], { detail: { ...DETAIL, datasets: [order, DETAIL.datasets[1]] } })
    const row = await screen.findByLabelText('Tags de Order')
    expect(row).toHaveTextContent('Tags de l’asset :propre')
    expect(row).toHaveTextContent('hérités du raw :technique/api')
    expect(within(row).getByText('technique/api')).toHaveClass('raw-tag', 'inherited')
    expect(within(row).getByText('propre')).not.toHaveClass('inherited')
    expect(within(row).getByText('technique/api')).toHaveAttribute('title', 'Règle « Contrôleurs »')
    // Sans tag, aucune rangée.
    expect(screen.queryByLabelText('Tags de Customer')).not.toBeInTheDocument()
  })

  it('dataset dérivé d’une enum : ses valeurs (nom, valeur, description) au lieu de « 0 champ » (ticket a972e813)', async () => {
    const statut = {
      ...DETAIL.datasets[1],
      name: 'Statut',
      enum_members: [
        { name: 'Unknown', value: 0, description: 'Inconnu' },
        { name: 'Borrowed', value: 1 },
        { name: 'Returned' },
      ],
    }
    setup('/domaines/expedition', [], { detail: { ...DETAIL, datasets: [DETAIL.datasets[0], statut] } })
    expect(await screen.findByText('3 valeurs')).toBeInTheDocument()
    expect(screen.queryByText('0 champ')).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Champs de Statut' }))
    const table = screen.getByRole('table', { name: 'Valeurs de Statut' })
    const rows = within(table).getAllByRole('row').map((r) => r.textContent)
    expect(rows).toEqual(['NomValeurDescription', 'Unknown0Inconnu', 'Borrowed1—', 'Returned——'])
    expect(screen.queryByText('Aucun champ.')).not.toBeInTheDocument()
  })

  it('métriques de modèle : liste, création sur un dataset dérivé (ticket 68acadff)', async () => {
    const metrics = [{ name: 'nb_commandes', expression: 'COUNT(*)', datasets: ['Order'], datatype: 'Integer', description: '' }]
    const calls = setup('/domaines/expedition', [], { detail: { ...DETAIL, metrics } })
    const panel = await screen.findByRole('region', { name: 'Métriques (1)' })
    expect(panel).toHaveTextContent('nb_commandes')
    expect(panel).toHaveTextContent('sur Order')
    // Le bouton Aide, à côté de « + Nouvelle métrique », mène à la page du wiki.
    expect(within(panel).getByRole('link', { name: 'Aide' })).toHaveAttribute(
      'href',
      'https://github.com/gaelgael5/ossie-studio/wiki/Domaine-M%C3%A9triques',
    )
    const user = userEvent.setup()
    await user.click(within(panel).getByRole('button', { name: '+ Nouvelle métrique' }))
    const form = screen.getByRole('form', { name: '+ Nouvelle métrique' })
    await user.type(within(form).getByLabelText('Nom'), 'ca')
    await user.click(within(form).getByRole('checkbox', { name: 'Customer' }))
    await user.type(within(form).getByLabelText('Expression SQL'), 'SUM(montant)')
    await user.selectOptions(within(form).getByLabelText('Type'), 'Decimal')
    await user.click(within(form).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/expedition/metrics`)).toBe(true))
    const sent = calls.find((c) => c.path === `${BASE}/expedition/metrics`)!
    expect(JSON.parse(sent.body!)).toEqual({
      name: 'ca',
      expression: 'SUM(montant)',
      datasets: ['Order', 'Customer'],
      datatype: 'Decimal',
      description: '',
    })
  })

  it('dataset manuel : lier un champ avec la popup de la Curation, délier (ticket 80bb56af)', async () => {
    const linked = {
      ...MANUAL,
      fields: [
        ...MANUAL.fields,
        {
          name: 'pays', expression: 'pays', description: '', label: '', datatype: 'String', property: '',
          referentiel: { referentiel: 'pays', title: 'Pays', schema: 'referentiels/pays/modele.schema.yaml', property: 'code', group: '', key_index: 1, key_size: 1, linked_keys: 1, status: 'ok', missing: [], members: ['pays'], inherited: false },
        },
      ],
    }
    const calls = setup('/domaines/expedition', [], { detail: { ...DETAIL, consultable: 1, datasets: [linked] } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Champs de Tarif' }))
    await user.click(screen.getByRole('button', { name: 'Lier code à un référentiel' }))
    const dialog = await screen.findByRole('dialog', { name: /référentiel/i })
    expect(dialog).toBeInTheDocument()
    await user.selectOptions(await screen.findByLabelText('Référentiel'), 'pays')
    await user.selectOptions(screen.getByLabelText('Propriété'), 'code')
    await user.click(screen.getByRole('button', { name: 'Lier' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/datasets/Tarif/referentiel-link'))).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)).toEqual({
      referentiel: 'pays',
      links: { code: 'code' },
      replace: null,
    })
    // Le champ déjà lié : étiquette, puis Délier.
    await user.click(screen.getByRole('button', { name: 'pays · code' }))
    await user.click(screen.getByRole('menuitem', { name: 'Délier' }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/datasets/Tarif/referentiel-link?field=pays')),
      ).toBe(true),
    )
  })

  it('dataset manuel : création consultable, types servis par le serveur (ticket 1c68a20a)', async () => {
    const calls = setup('/domaines/expedition')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Dataset manuel' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau dataset manuel' })
    expect(dialog).toBeInTheDocument()
    await user.type(screen.getByLabelText('Nom'), 'Tarif')
    await user.type(screen.getByLabelText('Source'), 'logistique.public.tarif')
    await user.type(screen.getAllByLabelText('Champ')[0], 'code')
    await user.type(screen.getAllByLabelText('Expression (colonne ou SQL)')[0], 'code')
    const type = screen.getAllByLabelText('Type')[0]
    expect([...(type as HTMLSelectElement).options].map((o) => o.value)).toContain('DateTimeTz')
    await user.selectOptions(type, 'String')
    await user.click(screen.getByLabelText('code dans la clé primaire'))
    await user.click(screen.getByRole('button', { name: '+ Champ' }))
    await user.type(screen.getAllByLabelText('Champ')[1], 'cree_le')
    await user.type(screen.getAllByLabelText('Expression (colonne ou SQL)')[1], 'created_at')
    await user.selectOptions(screen.getAllByLabelText('Type')[1], 'DateTimeTz')
    await user.click(screen.getByRole('button', { name: 'Créer le dataset' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/expedition/datasets`)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      name: 'Tarif',
      consultable: true,
      source: 'logistique.public.tarif',
      description: '',
      fields: [
        { name: 'code', expression: 'code', datatype: 'String', description: '', previous: '' },
        { name: 'cree_le', expression: 'created_at', datatype: 'DateTimeTz', description: '', previous: '' },
      ],
      primary_key: ['code'],
      unique_keys: [],
      confirm: false,
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('dataset manuel : virtuel sans source ni expression, source manuel: affichée', async () => {
    const calls = setup('/domaines/expedition')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Dataset manuel' }))
    await user.type(screen.getByLabelText('Nom'), 'Suivi')
    await user.click(screen.getByLabelText(/Consultable/))
    expect(screen.queryByLabelText('Source')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Expression (colonne ou SQL)')).not.toBeInTheDocument()
    expect(screen.getByText('manuel:expedition/Suivi')).toBeInTheDocument()
    await user.type(screen.getAllByLabelText('Champ')[0], 'etape')
    await user.click(screen.getByRole('button', { name: 'Créer le dataset' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const sent = JSON.parse(calls.find((c) => c.method === 'POST')!.body!)
    expect([sent.consultable, sent.source, sent.fields[0].expression]).toEqual([false, '', ''])
  })

  it('dataset manuel : renommer un champ lié montre les liens touchés, puis confirme', async () => {
    const detail = { ...DETAIL, datasets: [...DETAIL.datasets, MANUAL] }
    const calls = setup('/domaines/expedition', [], { detail, impactsOnce: true })
    const user = userEvent.setup()
    // Un dataset dérivé n'a pas de bouton « Modifier » ; le manuel, si.
    expect(await screen.findByRole('button', { name: 'Modifier le dataset Tarif' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier le dataset Order' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier le dataset Tarif' }))
    const name = screen.getAllByLabelText('Champ')[0]
    await user.clear(name)
    await user.type(name, 'ident')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Relation « panier_tarif » : suit le renommage')).toBeInTheDocument()
    // Un seul bouton de confirmation : celui de la fenêtre (Gael, 06/12/2026).
    expect(screen.queryByRole('button', { name: 'Enregistrer quand même' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: "Confirmer l'enregistrement" }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(2))
    const [first, second] = calls.filter((c) => c.method === 'PUT').map((c) => JSON.parse(c.body!))
    expect(calls.find((c) => c.method === 'PUT')!.path).toBe(`${BASE}/expedition/datasets/Tarif`)
    expect(first.fields[0]).toEqual({ name: 'ident', expression: 'code', datatype: 'String', description: '', previous: 'code' })
    // La clé primaire suit le champ renommé.
    expect([first.primary_key, first.confirm, second.confirm]).toEqual([['ident'], false, true])
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  // Ticket a35376b9 : renommer un dataset dérivé, seul le nom est envoyé.
  const RENAME_IMPACTS = [
    { kind: 'reference', name: 'Order_customer', effect: 'follows' },
    { kind: 'definition', name: 'commande', effect: 'follows' },
    { kind: 'carto_object', name: 'flux/FLX-1', effect: 'follows' },
  ]

  it('dataset dérivé : renommer montre les impacts ; changer le nom les retire sans rien écrire', async () => {
    const detail = { ...DETAIL, datasets: [...DETAIL.datasets, MANUAL] }
    const calls = setup('/domaines/expedition', [], { detail, impactsOnce: true, impacts: RENAME_IMPACTS })
    const user = userEvent.setup()
    // Le renommage est proposé aux dérivés ; le manuel se renomme par « Modifier ».
    await user.click(await screen.findByRole('button', { name: 'Renommer le dataset Order' }))
    expect(screen.queryByRole('button', { name: 'Renommer le dataset Tarif' })).not.toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Renommer le dataset Order' })
    const input = within(dialog).getByLabelText('Nouveau nom')
    expect(input).toHaveValue('Order')
    await user.clear(input)
    await user.type(input, 'Commande')
    await user.click(within(dialog).getByRole('button', { name: 'Renommer' }))
    const banner = await screen.findByRole('alertdialog', { name: /touche des liens/ })
    expect(banner).toHaveTextContent('Référence « Order_customer » : suit le renommage')
    expect(banner).toHaveTextContent('Définition du glossaire « commande » : suit le renommage')
    expect(banner).toHaveTextContent('Objet de cartographie « flux/FLX-1 » : suit le renommage')
    expect(within(banner).queryByRole('button')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Confirmer le renommage' })).toBeEnabled()
    await user.type(input, 's')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Renommer' })).toBeEnabled()
    const puts = calls.filter((c) => c.method === 'PUT')
    expect(puts).toHaveLength(1)
    expect(puts[0].path).toBe(`${BASE}/expedition/datasets/Order`)
    expect(JSON.parse(puts[0].body!)).toEqual({ name: 'Commande', confirm: false })
  })

  it('dataset dérivé : confirmer le renommage envoie `confirm` et ferme', async () => {
    const calls = setup('/domaines/expedition', [], { impactsOnce: true, impacts: RENAME_IMPACTS })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Renommer le dataset Order' }))
    const input = screen.getByLabelText('Nouveau nom')
    await user.clear(input)
    await user.type(input, 'Commande')
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    await user.click(await screen.findByRole('button', { name: 'Confirmer le renommage' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const bodies = calls.filter((c) => c.method === 'PUT').map((c) => JSON.parse(c.body!))
    expect(bodies).toEqual([
      { name: 'Commande', confirm: false },
      { name: 'Commande', confirm: true },
    ])
  })

  // Corrections de Gael (05/12/2026) : citations hors des droits de la personne.
  it('dataset dérivé : renommage refusé faute de droits, impacts bloquants sans confirmation', async () => {
    const refusal = {
      status: 403,
      error: 'dataset_rename_forbidden',
      error_args: {
        definitions: 0,
        carto_objects: 3,
        impacts: [
          { kind: 'definition', name: 'commande', effect: 'follows' },
          { kind: 'carto_object', name: '', effect: 'forbidden', count: 3 },
        ],
      },
    }
    const calls = setup('/domaines/expedition', [], { refusal })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Renommer le dataset Order' }))
    const input = screen.getByLabelText('Nouveau nom')
    await user.clear(input)
    await user.type(input, 'Commande')
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    expect(await screen.findByText(/Demandez ce renommage à une personne qui a le droit/)).toBeInTheDocument()
    const banner = screen.getByRole('alertdialog', { name: /Renommage impossible/ })
    expect(banner).toHaveTextContent('Objet de cartographie : 3 élément(s) que vous ne pouvez pas consulter')
    expect(within(banner).queryByRole('button')).not.toBeInTheDocument()
    // Bloqué : le bouton principal ne peut pas confirmer.
    expect(screen.getByRole('button', { name: 'Renommer' })).toBeDisabled()
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(1)
  })
})
