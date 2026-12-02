import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoSequencePage } from './CartoSequencePage'

// Écran Séquences de la cartographie (epic « Cartographie — diagrammes de séquence »),
// sur le modèle de l'écran Décisions : liste, créer, vérifier puis importer un fichier
// Mermaid, rattacher / détacher, supprimer, lecture seule sans le droit de modifier.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const DATES = { created_at: '2026-11-30T10:00:00+00:00', created_by: 'camille.d', updated_at: '2026-11-30T10:00:00+00:00', updated_by: 'camille.d' }
const MERMAID = 'sequenceDiagram\n  participant client as Client\n  client->>boutique: commande\n'
const ANNEX = 'version: 1\nnom: Passage de commande\ndetaille: interaction/INT-COMMANDE\n'

function sequence(key: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    path: `cartographie/sequences/${key.toLowerCase()}.mmd`,
    annex_path: `cartographie/sequences/${key.toLowerCase()}.extend.yaml`,
    errors: 0,
    readable: true,
    detail_of: null,
    participants_linked: 2,
    messages_linked: 1,
    dates: DATES,
    state: null,
    ...extra,
  }
}

const SEQUENCES = [
  sequence('SEQ-COMMANDE', 'Passage de commande', {
    detail_of: { key: 'INT-COMMANDE', ref: 'interaction/INT-COMMANDE', name: 'Commande en ligne', exists: true },
    messages_linked: 3,
  }),
  sequence('SEQ-PAIEMENT', 'Paiement', { errors: 1, participants_linked: 1, messages_linked: 0, state: 'created', dates: null }),
]
const DETAILS: Record<string, Record<string, unknown>> = {
  'SEQ-COMMANDE': { ...SEQUENCES[0], problems: [], content: MERMAID, annex: ANNEX },
  'SEQ-PAIEMENT': {
    ...SEQUENCES[1],
    problems: [{ path: 'cartographie/sequences/seq-paiement.extend.yaml', code: 'sequence_object_unknown', detail: 'application/APP-X', field: 'items.client.objet' }],
    content: 'sequenceDiagram\n',
    annex: null,
  },
}
const OBJECTS = [
  { key: 'INT-COMMANDE', name: 'Commande en ligne', archimate: 'BusinessInteraction', details: 'sequence', type: 'interaction' },
  { key: 'INT-PAIEMENT', name: 'Paiement carte', archimate: 'ApplicationInteraction', details: 'sequence', type: 'interaction' },
  { key: 'DEC-REMISE', name: 'Remise', archimate: 'BusinessProcess', details: 'dmn', type: 'decision' },
].map((o) => ({ ...o, ref: `${o.type}/${o.key}`, type_title: 'T', excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }))

const CHECK = { valid: true, error: null, name: 'retour', suggested_key: 'SEQ-RETOUR' }

function setup(options: { capabilities?: string[]; at?: string; check?: Record<string, unknown> } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['cartographie:read', 'cartographie:write']
  // Les séquences créées ou importées pendant le test, relues par leur page.
  const written: Record<string, Record<string, unknown>> = {}
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path === `${BASE}/sequences` && method === 'GET') body = { sequences: SEQUENCES }
      else if (path === `${BASE}/sequences/verifier`) body = options.check ?? CHECK
      else if (path === `${BASE}/sequences/importer` || (path === `${BASE}/sequences` && method === 'POST')) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string; content?: string }
        written[req.key] = { ...sequence(req.key, req.name), state: 'created', dates: null, problems: [], content: req.content ?? 'sequenceDiagram\n', annex: null }
        body = { ...written[req.key], revision: 'draft:1' }
      } else if (path.endsWith('/rattacher')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        body = { ...DETAILS[key], revision: 'draft:2' }
      } else if (path.startsWith(`${BASE}/sequences/`) && method === 'DELETE') {
        body = { deleted: decodeURIComponent(path.split('/').pop() ?? ''), revision: 'draft:3' }
      } else if (path.startsWith(`${BASE}/sequences/`)) {
        const key = decodeURIComponent(path.split('/').pop() ?? '')
        body = DETAILS[key] ?? written[key]
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/cartographie/sequences']}>
        <Routes>
          <Route path="/cartographie/sequences" element={<CartographiePage />} />
          <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

function card(name: string): HTMLElement {
  return screen.getByRole('link', { name }).closest('article') as HTMLElement
}

describe('Cartographie — écran Séquences', () => {
  it('les séquences en vignettes : objet détaillé, non rattachée, éléments reliés, erreurs, état, dates', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    expect(screen.getByRole('heading', { level: 1, name: 'Séquences' })).toBeInTheDocument()
    expect(screen.getByText('2 séquences')).toBeInTheDocument()
    const commande = card('Passage de commande')
    expect(within(commande).getByText('SEQ-COMMANDE')).toBeInTheDocument()
    expect(within(commande).getByRole('link', { name: 'Commande en ligne' })).toHaveAttribute(
      'href',
      '/cartographie/objets/interaction/INT-COMMANDE',
    )
    expect(within(commande).getByText('2 participants reliés')).toBeInTheDocument()
    expect(within(commande).getByText('3 messages reliés')).toBeInTheDocument()
    expect(within(commande).getByText(/^créé le /)).toBeInTheDocument()
    // Pas de vignette : elle viendra avec le parseur du composant.
    expect(commande.querySelector('.carto-model-thumb')).toBeNull()
    const paiement = card('Paiement')
    expect(within(paiement).getByText('Non rattachée à un objet de la cartographie')).toBeInTheDocument()
    expect(within(paiement).getByText('1 problème à corriger')).toBeInTheDocument()
    expect(within(paiement).getByText('1 participant relié')).toBeInTheDocument()
    expect(within(paiement).getByText('0 message relié')).toBeInTheDocument()
    expect(within(paiement).getByText('nouveau')).toBeInTheDocument()
    expect(within(paiement).getByText('non publié')).toBeInTheDocument()
    expect(within(paiement).getByRole('button', { name: 'Rattacher…' })).toBeInTheDocument()
  })

  it('filtre « Non rattachées » et recherche', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Non rattachées' }))
    expect(screen.queryByRole('link', { name: 'Passage de commande' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Paiement' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Toutes' }))
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher une séquence…' }), 'commande')
    expect(screen.getByRole('link', { name: 'Passage de commande' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Paiement' })).not.toBeInTheDocument()
  })

  it('créer une séquence : la clé SEQ-<NOM> suit le nom ; seuls les objets détaillés en séquence sont proposés', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouvelle séquence' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Nom'), 'Retour produit')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR-PRODUIT')
    expect(within(dialog).getByText('Rangée dans cartographie/sequences/seq-retour-produit.mmd')).toBeInTheDocument()
    const detail = within(dialog).getByLabelText('Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    expect(within(detail).getByRole('option', { name: 'Paiement carte (INT-PAIEMENT)' })).toBeInTheDocument()
    await user.selectOptions(detail, 'interaction/INT-PAIEMENT')
    await user.click(within(dialog).getByRole('button', { name: 'Créer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Retour produit' })
    const post = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/sequences`)
    expect(JSON.parse(String(post?.body))).toEqual({
      key: 'SEQ-RETOUR-PRODUIT',
      name: 'Retour produit',
      detail_of: 'interaction/INT-PAIEMENT',
    })
  })

  it('une clé saisie n’est plus recalculée ; une clé déjà prise est refusée', async () => {
    setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: '+ Nouvelle séquence' })[0])
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle séquence' })
    await user.type(within(dialog).getByLabelText('Clé'), 'seq-commande')
    expect(within(dialog).getByText('Une séquence porte déjà cette clé.')).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Nom'), 'Autre')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-COMMANDE')
    expect(within(dialog).getByRole('button', { name: 'Créer et ouvrir' })).toBeDisabled()
  })

  it('importer un fichier Mermaid : vérifier, puis importer et ouvrir', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid' })
    const content = 'sequenceDiagram\n  a->>b: retour\n'
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .mmd'), new File([content], 'retour.mmd'))
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    const checked = calls.find((c) => c.path === `${BASE}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body))).toEqual({ content, filename: 'retour.mmd' })
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('retour')
    const detail = within(dialog).getByLabelText('Objet détaillé')
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'retour' })
    const imported = calls.find((c) => c.path === `${BASE}/sequences/importer`)
    expect(JSON.parse(String(imported?.body))).toEqual({ key: 'SEQ-RETOUR', name: 'retour', detail_of: null, content })
  })

  it('un fichier qui n’est pas un sequenceDiagram : l’erreur est dite, rien ne s’importe', async () => {
    const calls = setup({ check: { valid: false, error: { code: 'sequence_not_mermaid' } } })
    await screen.findByRole('link', { name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '⇪ Importer un fichier Mermaid' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer un fichier Mermaid' })
    await user.upload(within(dialog).getByLabelText('Choisir un fichier .mmd'), new File(['flowchart LR'], 'flux.mmd'))
    expect(
      await within(dialog).findByText('Fichier refusé : Le fichier n’est pas un diagramme de séquence Mermaid (sequenceDiagram).'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByLabelText('Clé')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    expect(calls.some((c) => c.path === `${BASE}/sequences/importer`)).toBe(false)
  })

  it('supprimer depuis la vignette, après confirmation', async () => {
    const calls = setup()
    await screen.findByRole('link', { name: 'Paiement' })
    const user = userEvent.setup()
    const paiement = card('Paiement')
    await user.click(within(paiement).getByRole('button', { name: 'Actions de la séquence' }))
    await user.click(within(paiement).getByRole('menuitem', { name: 'Supprimer la séquence' }))
    await user.click(within(paiement).getByRole('button', { name: 'Confirmer la suppression' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/sequences/SEQ-PAIEMENT`)).toBe(true),
    )
  })

  it('sans le droit de modifier : vignettes visibles, ni création, ni import, ni rattachement, ni suppression', async () => {
    setup({ capabilities: ['cartographie:read'] })
    await screen.findByRole('link', { name: 'Passage de commande' })
    expect(screen.queryByRole('button', { name: '⇪ Importer un fichier Mermaid' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouvelle séquence' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rattacher…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Actions de la séquence' })).not.toBeInTheDocument()
  })
})

describe('Cartographie — page d’une séquence', () => {
  it('en-tête, objet détaillé, Mermaid et annexe en lecture seule, fichiers et dates', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Séquences' })).toHaveAttribute('href', '/cartographie/sequences')
    expect(screen.getByText('SEQ-COMMANDE')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Commande en ligne' })).toHaveAttribute('href', '/cartographie/objets/interaction/INT-COMMANDE')
    const mermaid = screen.getByRole('region', { name: 'Diagramme (Mermaid)' })
    expect(within(mermaid).getByText('L’éditeur de diagramme arrive avec le composant urban-sequence.')).toBeInTheDocument()
    expect(within(mermaid).getByLabelText('cartographie/sequences/seq-commande.mmd')).toHaveTextContent('client->>boutique: commande')
    const annex = screen.getByRole('region', { name: 'Annexe' })
    expect(within(annex).getByLabelText('cartographie/sequences/seq-commande.extend.yaml')).toHaveTextContent(
      'detaille: interaction/INT-COMMANDE',
    )
    const files = screen.getByRole('region', { name: 'Fichier' })
    expect(within(files).getByText('cartographie/sequences/seq-commande.mmd')).toBeInTheDocument()
    // Créée et modifiée : dates de publication et auteur.
    expect(within(files).getAllByText(/ par camille\.d$/, { selector: 'dd' })).toHaveLength(2)
    expect(screen.queryByRole('region', { name: 'Problèmes' })).not.toBeInTheDocument()
  })

  it('les problèmes trouvés à la lecture ; une séquence sans annexe le dit', async () => {
    setup({ at: '/cartographie/sequences/SEQ-PAIEMENT' })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    const problems = screen.getByRole('region', { name: 'Problèmes' })
    expect(within(problems).getByText('objet cité par un participant introuvable (application/APP-X)')).toBeInTheDocument()
    expect(within(problems).getByText('· items.client.objet')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Annexe' })).getByText('Pas d’annexe.')).toBeInTheDocument()
    expect(screen.getByText('Non rattachée à un objet de la cartographie')).toBeInTheDocument()
    expect(screen.getByText('nouveau')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Fichier' })).getByText('pas encore publié : seulement dans votre brouillon')).toBeInTheDocument()
  })

  it('rattacher : la fenêtre ne propose que les objets détaillés en séquence', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-PAIEMENT' })
    await screen.findByRole('heading', { level: 1, name: 'Paiement' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Rattacher…' }))
    const dialog = screen.getByRole('dialog', { name: 'Rattacher « Paiement »' })
    const detail = within(dialog).getByLabelText('Objet détaillé')
    await waitFor(() => expect(within(detail).getByRole('option', { name: 'Paiement carte (INT-PAIEMENT)' })).toBeInTheDocument())
    expect(within(detail).queryByRole('option', { name: /Remise/ })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Rattacher' })).toBeDisabled()
    await user.selectOptions(detail, 'interaction/INT-PAIEMENT')
    await user.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const attach = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/sequences/SEQ-PAIEMENT/rattacher`)
    expect(JSON.parse(String(attach?.body))).toEqual({ detail_of: 'interaction/INT-PAIEMENT' })
  })

  it('détacher : le rattachement est retiré (detail_of: null)', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(screen.getByRole('button', { name: 'Changer l’objet détaillé…' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Détacher' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/sequences/SEQ-COMMANDE/rattacher`)).toBe(true),
    )
    const detach = calls.find((c) => c.path === `${BASE}/sequences/SEQ-COMMANDE/rattacher`)
    expect(JSON.parse(String(detach?.body))).toEqual({ detail_of: null })
  })

  it('supprimer, après confirmation, ramène à la liste', async () => {
    const calls = setup({ at: '/cartographie/sequences/SEQ-COMMANDE' })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer la séquence' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Confirmer la suppression' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Séquences' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/sequences/SEQ-COMMANDE`)).toBe(true)
  })

  it('sans le droit de modifier : badge « lecture seule », aucune action d’écriture', async () => {
    setup({ at: '/cartographie/sequences/SEQ-COMMANDE', capabilities: ['cartographie:read'] })
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(await screen.findByText('lecture seule')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Diagramme (Mermaid)' })).toBeInTheDocument()
    for (const name of ['Rattacher…', 'Changer l’objet détaillé…', 'Détacher', 'Supprimer la séquence']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })
})
