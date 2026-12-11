import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { translateError } from '../errors'
import { AttachDialog } from './AttachDialog'
import { CartoObjectPage } from './CartoObjectPage'
import { RelateDialog } from './RelateDialog'
import type { CartoCatalog, CartoObjectSummary } from '../apiClient'

// Identifiants générés (epic d7de066e, ticket bf0709ed) : à la création d'un objet d'un type
// à règle active, la clé ne se saisit pas ; le champ, en lecture seule, montre l'aperçu de la
// formule, et la création l'envoie vide (le serveur la calcule à l'enregistrement).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({ default: () => <div /> }))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const el = (name: string, label: string, extra: Record<string, unknown> = {}) => ({ name, kind: 'element', layer: 'application', label, definition: '', icon: ICON, attributes: [], relations: [], verbs: { out: 'transmet à', in: 'reçoit de' }, ...extra })
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'application', label: 'Application' }],
  base: [],
  types: [el('ApplicationComponent', 'Composant applicatif'), el('Flow', 'Flux', { kind: 'relation', layer: '' })],
} as unknown as CartoCatalog
const TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: 'p', properties: 1, objects: 1, state: null },
  { slug: 'flux', title: 'Flux', archimate: 'ApplicationComponent', path: 'p', properties: 1, objects: 0, state: null },
  { slug: 'echange', title: 'Échange', archimate: 'Flow', path: 'p', properties: 0, objects: 0, state: null },
]
const SCHEMA = { type: 'object', additionalProperties: false, properties: { source: { type: 'string' } } }
const summary = (key: string, type: string, name: string): CartoObjectSummary =>
  ({ key, type, ref: `${type}/${key}`, type_title: type, archimate: 'ApplicationComponent', name, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }) as unknown as CartoObjectSummary
const PORTAIL = summary('PORTAIL', 'application', 'Portail client')
const VITRINE = summary('VITRINE', 'application', 'Vitrine')
// La règle du type, par slug : active pour « flux » et « echange », absente ailleurs.
const RULES: Record<string, { actif: boolean; formule: string }> = {
  flux: { actif: true, formule: 'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))' },
  echange: { actif: true, formule: 'upper(slugify(concat(["ECH-", padleft(sequence("ech"), 3, "0")])))' },
}

type Call = { method: string; path: string; body?: string }

/** Le serveur : la règle des types, l'aperçu (la clé avec le numéro fictif, selon le nom
 *  envoyé), la création (la clé calculée), ou le refus de la règle. */
function stubServer(options: { refuse?: boolean } = {}) {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      let status = 200
      const type = /\/cartographie\/types\/([^/]+)(\/identifiant\/apercu)?$/.exec(path)
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path.endsWith('/kind-rights')) body = {}
      else if (path === `${BASE}/catalogue`) body = CATALOG
      else if (path === `${BASE}/types`) body = { readonly: false, types: TYPES }
      else if (path === `${BASE}/objets` && method === 'GET') body = { readonly: false, objects: [PORTAIL, VITRINE] }
      else if (type && type[2]) {
        const sent = JSON.parse(String(init?.body)) as { object: { name: string } }
        const slug = type[1]
        body =
          sent.object.name === 'Catalogue'
            ? { key: null, key_valid: false, preview_number: '0', error: { code: 'key_rule_property_missing', detail: 'trigram (application/VITRINE)', message: 'propriété absente ou vide : trigram (application/VITRINE)' } }
            : { key: slug === 'echange' ? 'ECH-000' : 'FLX-00000', key_valid: true, preview_number: '0', error: null }
      } else if (type) {
        const slug = type[1]
        body = { slug, title: slug, archimate: 'ApplicationComponent', object_schema: SCHEMA, categories: { categories: [], properties: {} }, computed: [], verrous: { objets_importes: false, creation_bloquee: false }, ...(RULES[slug] ? { identifiant: RULES[slug] } : { identifiant: { actif: false, formule: '' } }) }
      } else if (path === `${BASE}/objets` && method === 'POST') {
        const sent = JSON.parse(String(init?.body)) as { key: string; type: string; name: string }
        if (options.refuse) {
          status = 400
          body = { error: 'carto_key_rule_failed', error_args: { type: sent.type, rule_code: 'key_rule_property_missing', detail: 'trigram (application/VITRINE)', message: 'propriété absente ou vide : trigram (application/VITRINE)' } }
        } else {
          const key = sent.key || (sent.type === 'echange' ? 'ECH-001' : 'FLX-00001')
          body = { key, type: sent.type, ref: `${sent.type}/${key}`, name: sent.name, documentation: '', properties: {}, relations: { outgoing: [], incoming: [] }, schema: SCHEMA, problems: [], dates: null, state: 'created', revision: 'draft:1' }
        }
      } else if (path.startsWith(`${BASE}/objets/`) && path.endsWith('/relations-permises?cible=application%2FVITRINE')) {
        body = { archimate: ['Flow'], types: [{ slug: 'echange', title: 'Échange', archimate: 'Flow', object_schema: { type: 'object', properties: {} } }] }
      } else if (path.endsWith('/cibles-permises')) body = { types: ['application'] }
      else if (path.startsWith(`${BASE}/objets/`)) {
        const [slug, key] = path.split('/').slice(-2).map(decodeURIComponent)
        body = { key, type: slug, ref: `${slug}/${key}`, type_title: slug, archimate: 'ApplicationComponent', name: `Fiche ${key}`, documentation: '', properties: {}, source: null, target: null, path: 'p', schema: SCHEMA, relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [] }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })
const previews = (calls: Call[]) => calls.filter((c) => c.path.endsWith('/identifiant/apercu'))
const created = (calls: Call[]) => calls.filter((c) => c.method === 'POST' && c.path === `${BASE}/objets`)

function renderPage(url: string) {
  render(
    <QueryClientProvider client={client()}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/cartographie/objets/nouveau" element={<CartoObjectPage />} />
          <Route path="/cartographie/objets/:type/:key" element={<CartoObjectPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Identifiant généré — fiche de création (ticket bf0709ed)', () => {
  it('type sans règle : la clé se saisit comme avant (critère 1)', async () => {
    const calls = stubServer()
    renderPage('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'application')
    await user.type(screen.getByLabelText(/^Nom/), 'Compta')
    const key = screen.getByLabelText(/^Clé/)
    await waitFor(() => expect(key).toHaveValue('COMPTA'))
    expect(key).not.toHaveAttribute('readonly')
    expect(previews(calls)).toHaveLength(0)
  })

  it('type à règle active : clé en lecture seule, aperçu suivi, création sans clé (critères 2 et 3)', async () => {
    const calls = stubServer()
    renderPage('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'flux')
    await waitFor(() => expect(screen.getByLabelText(/^Clé/)).toHaveValue('FLX-00000'))
    expect(screen.getByLabelText(/^Clé/)).toHaveAttribute('readonly')
    expect(screen.getByText(/Calculée par la règle du type à l’enregistrement, puis figée/)).toBeInTheDocument()
    // L'aperçu suit la saisie : relu avec le nom une fois la frappe arrêtée.
    await user.type(screen.getByLabelText(/^Nom/), 'Commandes')
    await waitFor(() => expect(previews(calls).some((c) => JSON.parse(c.body!).object.name === 'Commandes')).toBe(true))
    const create = screen.getByRole('button', { name: 'Créer' })
    await waitFor(() => expect(create).toBeEnabled())
    await user.click(create)
    await waitFor(() => expect(created(calls)).toHaveLength(1))
    expect(JSON.parse(created(calls)[0].body!)).toMatchObject({ key: '', type: 'flux', name: 'Commandes' })
    // La fiche de l'objet créé s'ouvre, avec la clé calculée par le serveur.
    expect(await screen.findByRole('heading', { name: 'Fiche FLX-00001' })).toBeInTheDocument()
  })

  it('la formule ne s’évalue pas : l’aperçu le dit, la création refusée montre la raison traduite (critère 7)', async () => {
    const calls = stubServer({ refuse: true })
    renderPage('/cartographie/objets/nouveau')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText(/Type d’objet/), 'flux')
    await user.type(screen.getByLabelText(/^Nom/), 'Catalogue')
    expect(await screen.findByText('propriété absente ou vide : trigram (application/VITRINE)', {}, { timeout: 3000 })).toBeInTheDocument()
    const create = screen.getByRole('button', { name: 'Créer' })
    await waitFor(() => expect(create).toBeEnabled())
    await user.click(create)
    await waitFor(() => expect(created(calls)).toHaveLength(1))
    expect(
      await screen.findByText('La clé n’a pas pu être calculée par la règle du type : propriété absente ou vide : trigram (application/VITRINE). Rien n’a été créé.'),
    ).toBeInTheDocument()
  })

  it('un objet existant : sa clé affichée, non modifiable, jamais recalculée (critère 9)', async () => {
    const calls = stubServer()
    renderPage('/cartographie/objets/flux/FLX-00007')
    expect(await screen.findByRole('heading', { name: 'Fiche FLX-00007' })).toBeInTheDocument()
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Modifier l’objet' }))
    const key = screen.getByLabelText(/^Clé/)
    expect(key).toHaveValue('FLX-00007')
    expect(key).toBeDisabled()
    expect(previews(calls)).toHaveLength(0)
  })
})

describe('Identifiant généré — « Relier » et « Rattacher » (ticket bf0709ed)', () => {
  it('« Relier » vers un type de relation à règle active : clé en lecture seule, envoyée vide', async () => {
    const calls = stubServer()
    const onCreated = vi.fn()
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <RelateDialog
            spaceId="s1"
            branchId="b1"
            catalog={CATALOG}
            source={{ key: 'PORTAIL', ref: 'application/PORTAIL', name: 'Portail client', type_title: 'Application', archimate: 'ApplicationComponent' }}
            objects={[PORTAIL, VITRINE]}
            initialTarget={VITRINE}
            onClose={() => undefined}
            onCreated={onCreated}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByLabelText(/^Clé/)).toHaveValue('ECH-000'))
    expect(screen.getByLabelText(/^Clé/)).toHaveAttribute('readonly')
    const sent = previews(calls).map((c) => JSON.parse(c.body!).object)
    expect(sent[sent.length - 1]).toMatchObject({ source: 'application/PORTAIL', target: 'application/VITRINE' })
    const user = userEvent.setup()
    const create = screen.getByRole('button', { name: 'Créer la relation' })
    await waitFor(() => expect(create).toBeEnabled())
    await user.click(create)
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('echange/ECH-001'))
    expect(JSON.parse(created(calls)[0].body!)).toMatchObject({ key: '', type: 'echange', source: 'application/PORTAIL', target: 'application/VITRINE' })
  })

  it('« Rattacher » : un nouvel objet d’un type à règle active, clé calculée, retenu par sa clé écrite', async () => {
    const calls = stubServer()
    const made = { cle: 'FLX-00001', nom: 'Commandes', type: 'flux' }
    const onChoose = vi.fn()
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <AttachDialog
            spaceId="s1"
            branchId="b1"
            choices={[]}
            admitted={{ archimate: [{ name: 'ApplicationComponent', label: 'Composant applicatif' }], types: [{ slug: 'flux', title: 'Flux', archimate: 'ApplicationComponent' }] }}
            canCreate
            reload={() => Promise.resolve([made])}
            onChoose={onChoose}
            onCancel={() => undefined}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Nouveau|Créer/ }))
    await user.type(await screen.findByLabelText(/Nom/), 'Commandes')
    await waitFor(() => expect(screen.getByLabelText(/^Clé/)).toHaveValue('FLX-00000'))
    expect(screen.getByLabelText(/^Clé/)).toHaveAttribute('readonly')
    const confirm = screen.getByRole('button', { name: /Créer et rattacher|Créer/ })
    await waitFor(() => expect(confirm).toBeEnabled())
    await user.click(confirm)
    await waitFor(() => expect(onChoose).toHaveBeenCalledWith(made))
    expect(JSON.parse(created(calls)[0].body!)).toMatchObject({ key: '', type: 'flux', name: 'Commandes' })
  })
})

describe('Identifiant généré — refus traduits (ticket bf0709ed, critère 13)', () => {
  const failed = { error: 'carto_key_rule_failed', error_args: { rule_code: 'key_rule_property_missing', detail: 'trigram (application/VITRINE)', message: 'propriété absente ou vide : trigram (application/VITRINE)' } }
  const taken = { error: 'carto_key_rule_key_taken', error_args: { key: 'FLX-COMMANDES', attempts: 2 } }

  it('en français et en anglais', async () => {
    await i18n.changeLanguage('fr')
    expect(translateError(i18n.t, failed)).toBe('La clé n’a pas pu être calculée par la règle du type : propriété absente ou vide : trigram (application/VITRINE). Rien n’a été créé.')
    expect(translateError(i18n.t, taken)).toMatch(/^Identifiant déjà pris : la règle du type redonne la clé « FLX-COMMANDES »/)
    await i18n.changeLanguage('en')
    expect(translateError(i18n.t, failed)).toBe('The type’s rule could not compute the key: missing or empty property: trigram (application/VITRINE). Nothing was created.')
    expect(translateError(i18n.t, taken)).toMatch(/^Identifier already taken: the type’s rule gives the key “FLX-COMMANDES” again/)
    await i18n.changeLanguage('fr')
  })
})
