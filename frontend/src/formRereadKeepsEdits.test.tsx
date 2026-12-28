import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { stringify } from 'yaml'
import type { ReactNode } from 'react'
import { DefinitionModelSection } from './definitions/DefinitionModelSection'
import { DefinitionCulturesSection } from './definitions/DefinitionCulturesSection'
import { ReferentielsPage } from './pages/ReferentielsPage'
import { ObjectSheetPanel } from './cartographie/ObjectSheetPanel'
import { DmnSettingsPage } from './cartographie/DmnSettingsPage'

// Cause A de l'epic « Ne jamais perdre une saisie » (ticket 05af6fbd) : un formulaire remonté
// par une `key` calculée sur le contenu lu perdait la saisie à chaque relecture qui changeait
// ce contenu — écriture faite ailleurs, ou retour de son propre « Enregistrer » pendant
// qu'on tapait encore. Pour chacun des cinq écrans : la saisie survit à la relecture, le
// changement fait ailleurs est signalé, « Recharger » rend la version du serveur, et une
// frappe faite pendant l'envoi reste. Exemples inventés : une librairie en ligne.

vi.mock('./workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// L'éditeur de modèle (JSONJoy + Monaco) ne tourne pas dans jsdom : un champ pour le YAML.
vi.mock('./referentiels/SchemaEditor', () => ({
  default: ({ text, onYaml, before }: { text: string; onYaml: (t: string) => void; before?: ReactNode }) => (
    <div>
      {before}
      <textarea aria-label="YAML" value={text} onChange={(e) => onYaml(e.target.value)} />
    </div>
  ),
}))

// La fiche repliée de l'objet : un champ par propriété, qui rend la fiche entière à chaque frappe.
vi.mock('./cartographie/FoldedProperties', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  FoldedProperties: ({ values, onChange }: { values: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void }) => (
    <div>
      {Object.keys(values).map((p) => (
        <input key={p} aria-label={p} value={String(values[p] ?? '')} onChange={(e) => onChange({ ...values, [p]: e.target.value })} />
      ))}
    </div>
  ),
}))

/** Un serveur simulé : `routes` rend le corps d'une requête (GET ou PUT) ; une réponse peut
 *  être retenue (`hold`) pour taper pendant l'envoi. */
function serve(routes: (method: string, path: string, body: unknown) => unknown) {
  const puts: unknown[] = []
  const held: { release: (() => void) | null } = { release: null }
  let holding = false
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      if (method === 'PUT') {
        puts.push(body)
        if (holding) await new Promise<void>((resolve) => (held.release = resolve))
      }
      const answer = routes(method, path, body) ?? {}
      return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) }
    }),
  )
  return {
    puts,
    hold: () => {
      holding = true
    },
    release: () => {
      holding = false
      held.release?.()
    },
  }
}

function mount(ui: ReactNode, url = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
  return { reread: () => act(() => client.invalidateQueries()) }
}

const NOTICE = /modifié ailleurs/

afterEach(() => vi.unstubAllGlobals())

const yamlBox = () => screen.getByLabelText('YAML') as HTMLTextAreaElement
const typeYaml = (text: string) => fireEvent.change(yamlBox(), { target: { value: text } })

// ── Définitions, modèle ─────────────────────────────────────────────────────────────────

const ISBN = { type: 'string', title: 'ISBN' }
const FORMAT = { type: 'string', title: 'Format' }
const DEVISE = { type: 'string', title: 'Devise' }

function schema(properties: Record<string, unknown>) {
  return { type: 'object', properties }
}

function definitionModel(document: Record<string, unknown>) {
  return {
    path: 'definitions/_modele/definition.schema.yaml',
    extend_path: 'definitions/_modele/definition.extend.yaml',
    document,
    yaml: stringify(document),
    proprietes: {},
    usage: {},
    fixed: ['cle', 'terme'],
    state: null,
  }
}

describe('Réglages › Définitions, modèle : une relecture ne remonte pas l’éditeur', () => {
  const URL = '/api/spaces/s1/branches/b1/definitions/-/modele'
  function setup() {
    const state = { model: definitionModel(schema({ isbn: ISBN })) }
    const server = serve((method, path, body) => {
      if (path === '/api/session') return { authenticated: true, capabilities: ['definitions:read', 'cartographie:write'] }
      if (path !== URL) return undefined
      if (method === 'PUT') state.model = definitionModel((body as { schema: Record<string, unknown> }).schema)
      return state.model
    })
    const ui = mount(<DefinitionModelSection />)
    return { state, server, ...ui }
  }

  it('une saisie survit à une écriture faite ailleurs, signalée ; « Recharger » rend la version du serveur', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('isbn'))
    typeYaml(stringify(schema({ isbn: ISBN, devise: DEVISE })))
    state.model = definitionModel(schema({ isbn: ISBN, format: FORMAT }))
    await reread()
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
    expect(yamlBox().value).toContain('devise')
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(yamlBox().value).toContain('format')
    expect(yamlBox().value).not.toContain('devise')
  })

  it('sans saisie, la relecture montre la nouvelle version, sans avis', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('isbn'))
    state.model = definitionModel(schema({ isbn: ISBN, format: FORMAT }))
    await reread()
    await waitFor(() => expect(yamlBox().value).toContain('format'))
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi de « Enregistrer » reste après le retour', async () => {
    const { server } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('isbn'))
    typeYaml(stringify(schema({ isbn: ISBN, devise: DEVISE })))
    server.hold()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    typeYaml(stringify(schema({ isbn: ISBN, devise: DEVISE, format: FORMAT })))
    server.release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).not.toHaveAttribute('aria-busy', 'true'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    expect(yamlBox().value).toContain('format')
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })
})

// ── Définitions, cultures gérées ────────────────────────────────────────────────────────

describe('Réglages › Définitions, cultures : une relecture ne remonte pas la liste', () => {
  const URL = '/api/spaces/s1/branches/b1/definitions/-/cultures'
  const served = (cultures: string[]) => ({ path: 'definitions/_modele/cultures.yaml', cultures, problems: [], state: null })
  function setup() {
    const state = { cultures: served(['fr']) }
    const server = serve((method, path, body) => {
      if (path === '/api/session') return { authenticated: true, capabilities: ['definitions:read', 'cartographie:write'] }
      if (path !== URL) return undefined
      if (method === 'PUT') state.cultures = served((body as { cultures: string[] }).cultures)
      return state.cultures
    })
    return { state, server, ...mount(<DefinitionCulturesSection />) }
  }
  const box = (code: string) => screen.getByRole('checkbox', { name: new RegExp(`\\b${code}$`) })

  it('une case cochée survit à une écriture faite ailleurs, signalée ; « Recharger » rend la version du serveur', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(box('fr')).toBeChecked())
    await userEvent.click(box('de'))
    state.cultures = served(['fr', 'it'])
    await reread()
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
    expect(box('de')).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(box('de')).not.toBeChecked()
    expect(box('it')).toBeChecked()
  })

  it('sans saisie, la relecture montre la nouvelle liste', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(box('fr')).toBeChecked())
    state.cultures = served(['fr', 'it'])
    await reread()
    await waitFor(() => expect(box('it')).toBeChecked())
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })

  it('une case cochée pendant l’envoi de « Enregistrer » reste après le retour', async () => {
    const { server } = setup()
    await waitFor(() => expect(box('fr')).toBeChecked())
    await userEvent.click(box('de'))
    server.hold()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await userEvent.click(box('it'))
    server.release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Annuler' })).toBeEnabled())
    expect(box('de')).toBeChecked()
    expect(box('it')).toBeChecked()
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })
})

// ── Référentiel, onglet Modèle ──────────────────────────────────────────────────────────

describe('Référentiel, onglet Modèle : une relecture ne remonte pas l’onglet', () => {
  const BASE = '/api/spaces/s1/branches/b1/referentiels'
  const model = (properties: Record<string, unknown>) => ({ title: 'Pays', type: 'object', 'x-key': ['code'], required: ['code'], properties })
  const CODE = { type: 'string' }
  const detail = (m: Record<string, unknown>) => ({
    name: 'pays',
    title: 'Pays',
    model: m,
    model_yaml: stringify(m),
    model_path: 'referentiels/pays/modele.schema.yaml',
    count: 2,
    unpublished: false,
    readonly: false,
  })
  function setup() {
    const state = { detail: detail(model({ code: CODE })) }
    const server = serve((method, path, body) => {
      if (path === '/api/session') return { authenticated: true, capabilities: ['referentiels:read', 'referentiels:write'] }
      if (path === BASE) return { readonly: false, referentiels: [{ name: 'pays', title: 'Pays', key: ['code'], tags: [], count: 2 }] }
      if (path === `${BASE}/pays/modele` && method === 'PUT') state.detail = detail((body as { model: Record<string, unknown> }).model)
      if (path === `${BASE}/pays` || path === `${BASE}/pays/modele`) return state.detail
      if (path === `${BASE}/pays/valeurs`) return { values: [], count: 0 }
      if (path === `${BASE}/pays/modele/apercu`) return { ok: true, model_problems: [], values: 0, valid: 0, removed: [], problems: [], problem_count: 0, duplicates: [] }
      return undefined
    })
    return {
      state,
      server,
      ...mount(
        <Routes>
          <Route path="/referentiels/:name/parametrage" element={<ReferentielsPage />} />
        </Routes>,
        '/referentiels/pays/parametrage',
      ),
    }
  }

  it('une saisie survit à une écriture faite ailleurs, signalée ; « Recharger » rend la version du serveur', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('code'))
    typeYaml(stringify(model({ code: CODE, devise: DEVISE })))
    state.detail = detail(model({ code: CODE, format: FORMAT }))
    await reread()
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
    expect(yamlBox().value).toContain('devise')
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(yamlBox().value).toContain('format')
    expect(yamlBox().value).not.toContain('devise')
  })

  it('sans saisie, la relecture montre la nouvelle version, sans avis', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('code'))
    state.detail = detail(model({ code: CODE, format: FORMAT }))
    await reread()
    await waitFor(() => expect(yamlBox().value).toContain('format'))
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi de « Enregistrer » reste après le retour', async () => {
    const { server } = setup()
    await waitFor(() => expect(yamlBox().value).toContain('code'))
    typeYaml(stringify(model({ code: CODE, devise: DEVISE })))
    server.hold()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    typeYaml(stringify(model({ code: CODE, devise: DEVISE, format: FORMAT })))
    server.release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    await new Promise((r) => setTimeout(r, 50))
    expect(yamlBox().value).toContain('format')
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })
})

// ── Onglet « Objets » d'un type, panneau de l'objet ─────────────────────────────────────

describe('Panneau de l’objet (onglet « Objets » d’un type) : une relecture ne remonte pas la fiche', () => {
  const CARTO = '/api/spaces/s1/branches/b1/cartographie'
  const OBJECT = `${CARTO}/objets/application/APP-BOUTIQUE`
  const object = (properties: Record<string, unknown>) => ({
    key: 'APP-BOUTIQUE', type: 'application', ref: 'application/APP-BOUTIQUE', type_title: 'Application', archimate: 'ApplicationComponent',
    name: 'Boutique', documentation: '', source: null, target: null, path: 'p', yaml: '',
    properties,
    schema: { type: 'object', properties: { editeur: { type: 'string' }, pays: { type: 'string' } } },
    categories: { categories: [], properties: {} }, proprietes: {}, icones: {},
    relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
  })
  function setup() {
    const state = { object: object({ editeur: 'Acme', pays: 'FR' }) }
    const server = serve((method, path, body) => {
      if (path === `${CARTO}/types/application/referentiels/valeurs`) return { slug: 'application', links: [] }
      if (path !== OBJECT) return undefined
      if (method === 'PUT') state.object = object((body as { properties: Record<string, unknown> }).properties)
      return state.object
    })
    return {
      state,
      server,
      ...mount(<ObjectSheetPanel spaceId="s1" branchId="b1" objectRef="application/APP-BOUTIQUE" typeSlug="application" categories={null} writable />),
    }
  }
  const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement

  it('une saisie survit à une écriture faite ailleurs, signalée ; « Recharger » rend la version du serveur', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(field('editeur').value).toBe('Acme'))
    fireEvent.change(field('editeur'), { target: { value: 'Globex' } })
    state.object = object({ editeur: 'Initech', pays: 'FR' })
    await reread()
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
    expect(field('editeur').value).toBe('Globex')
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(field('editeur').value).toBe('Initech')
  })

  it('une propriété non modifiée suit la relecture, la saisie des autres reste', async () => {
    const { state, reread } = setup()
    await waitFor(() => expect(field('editeur').value).toBe('Acme'))
    fireEvent.change(field('editeur'), { target: { value: 'Globex' } })
    state.object = object({ editeur: 'Acme', pays: 'BE' })
    await reread()
    await waitFor(() => expect(field('pays').value).toBe('BE'))
    expect(field('editeur').value).toBe('Globex')
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi de « Enregistrer » reste après le retour', async () => {
    const { server } = setup()
    await waitFor(() => expect(field('editeur').value).toBe('Acme'))
    fireEvent.change(field('editeur'), { target: { value: 'Globex' } })
    server.hold()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    fireEvent.change(field('pays'), { target: { value: 'BE' } })
    server.release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    await new Promise((r) => setTimeout(r, 50))
    expect(field('pays').value).toBe('BE')
    expect(field('editeur').value).toBe('Globex')
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })
})

// ── Personnalisation des diagrammes DMN ─────────────────────────────────────────────────

describe('Personnalisation des diagrammes DMN : une relecture ne remonte pas le formulaire', () => {
  const URL = '/api/spaces/s1/branches/b1/cartographie/personnalisation/dmn'
  const ROWS = [
    { archimate: 'BusinessObject', label: 'Objet métier', types: [{ slug: 'commande', title: 'Commande' }] },
    { archimate: 'Principle', label: 'Principe', types: [{ slug: 'principe', title: 'Principe' }] },
  ]
  const answer = (reglages: Record<string, unknown>) => ({ path: 'cartographie/personnalisation/dmn.yaml', reglages, types: ROWS, absents: [], problems: [] })
  function setup() {
    const state = { answer: answer({ admis: {}, styles: {} }) }
    const server = serve((method, path, body) => {
      if (path === '/api/session') return { authenticated: true, capabilities: [], space_capabilities: ['cartographie:write'] }
      if (path === '/api/spaces/s1/me') return { capabilities: ['cartographie:read', 'cartographie:write'] }
      if (path !== URL) return undefined
      if (method === 'PUT') state.answer = answer(body as Record<string, unknown>)
      return state.answer
    })
    return { state, server, ...mount(<DmnSettingsPage />) }
  }

  it('une case cochée survit à une écriture faite ailleurs, signalée ; « Recharger » rend la version du serveur', async () => {
    const { state, reread } = setup()
    await userEvent.click(await screen.findByRole('checkbox', { name: /Objet métier.*Décision$/ }))
    state.answer = answer({ admis: { decision: ['Principle'] }, styles: {} })
    await reread()
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Objet métier.*Décision$/ })).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(screen.getByRole('checkbox', { name: /Objet métier.*Décision$/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /Principe.*Décision$/ })).toBeChecked()
  })

  it('sans saisie, la relecture montre les nouveaux réglages', async () => {
    const { state, reread } = setup()
    await screen.findByRole('checkbox', { name: /Principe.*Décision$/ })
    state.answer = answer({ admis: { decision: ['Principle'] }, styles: {} })
    await reread()
    await waitFor(() => expect(screen.getByRole('checkbox', { name: /Principe.*Décision$/ })).toBeChecked())
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })

  it('une case cochée pendant l’envoi de « Enregistrer » reste après le retour', async () => {
    const { server } = setup()
    await userEvent.click(await screen.findByRole('checkbox', { name: /Objet métier.*Décision$/ }))
    server.hold()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await userEvent.click(screen.getByRole('checkbox', { name: /Principe.*Décision$/ }))
    server.release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByRole('checkbox', { name: /Objet métier.*Décision$/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /Principe.*Décision$/ })).toBeChecked()
    expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
  })
})
