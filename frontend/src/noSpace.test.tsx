import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from './i18n'
import { App } from './App'

// Sans espace, chaque écran mène à la création du premier espace (epic « Démarrer et
// publier sans aide », ticket 1). L'application entière est montée : le message dépend de la
// liste des espaces, des droits du compte et du routage.

const CREATE = 'Créer mon premier espace'
const INTRO = 'Aucun espace pour l’instant. Un espace est le dépôt Git où votre travail est rangé.'
const ASK_ADMIN = 'Vous n’avez encore accès à aucun espace : demandez l’accès à un administrateur.'
const NO_BRANCH = 'Aucune branche de travail dans cet espace.'

const READ = [
  'spaces:read', 'sources:read', 'curation:read', 'referentiels:read', 'cartographie:read',
  'cartographie:write', 'contrats:read', 'definitions:read', 'documentation:read', 'themes:read',
]

const space = (id: string, name: string) => ({
  id, name, slug: id, connection_id: 'c1', repo_url: `https://git.example.com/acme/${id}.git`,
  last_probe_status: 'valid', last_probe_at: null, created_at: '2026-01-01T00:00:00Z', my_rights: ['spaces:admin'],
})

type Reply = { status?: number; body?: unknown }

/** `spaces` : la liste rendue, relue à chaque appel ; une promesse la laisse en attente. */
function open(
  path: string,
  {
    capabilities = [...READ, 'spaces:create', 'spaces:branch'],
    spaces = () => ({ body: { spaces: [] } }),
    create = () => ({ status: 500 }),
  }: {
    capabilities?: string[]
    spaces?: () => Reply | Promise<Reply>
    create?: () => Reply | Promise<Reply>
  } = {},
) {
  const routes: Record<string, () => Reply | Promise<Reply>> = {
    'GET /api/session': () => ({
      body: {
        bootstrap_required: false, authenticated: true, user: { email: 'lea@example.org', role: 'user' },
        capabilities, space_capabilities: [], is_admin: capabilities.includes('spaces:create'),
      },
    }),
    'GET /api/spaces': spaces,
    'POST /api/spaces': create,
    'GET /api/connections': () => ({ body: { connections: [] } }),
    'GET /api/me/bienvenue': () => ({ body: { show: false, domain: null, spaces: [] } }),
  }
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input)
    const known = routes[`${init?.method ?? 'GET'} ${url}`]
    let reply: Reply = known ? await known() : {}
    if (/^\/api\/spaces\/[^/]+\/branches$/.test(url)) reply = { body: { branches: [], viewed_branch_id: null } }
    if (/^\/api\/spaces\/[^/]+\/branches\/remote$/.test(url)) {
      reply = { body: { root: 'main', branches: [{ name: 'main', is_root: true, tracked: false }] } }
    }
    if (/^\/api\/spaces\/[^/]+\/me$/.test(url)) reply = { body: { capabilities } }
    const status = reply.status ?? 200
    return { ok: status < 400, status, text: () => Promise.resolve(reply.body ? JSON.stringify(reply.body) : '') }
  }))
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** Remplit le formulaire de création avec un jeton saisi, et l'envoie. */
async function submitSpace(name: string) {
  await userEvent.type(await screen.findByLabelText("Nom de l'espace"), name)
  await userEvent.type(screen.getByLabelText("Jeton d'accès personnel"), 'jeton-invente')
  await userEvent.type(screen.getByLabelText(/^URL du dépôt/), 'https://git.example.com/acme/boutique.git')
  await userEvent.click(screen.getByRole('button', { name: 'Éprouver les cinq droits et créer' }))
}

const chip = () => screen.getByText(/^Espace\s:\s—$/)

beforeEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

const SCREENS = [
  '/sources', '/exploration-contrats', '/curation', '/domaines',
  '/referentiels', '/documentation', '/themes', '/themes/boutique',
  '/definitions', '/definitions/nouvelle', '/contrats', '/contrats/CTR-1',
  '/connecteurs-imports', '/reglages?section=definitions', '/reglages?section=cultures',
  '/reglages?section=vues-contrats',
  '/cartographie/objets', '/cartographie/objets/nouveau', '/cartographie/types/application',
  '/cartographie/modeles/vue', '/cartographie/sequences/SEQ-1', '/cartographie/processus/PRO-1',
  '/cartographie/decisions/DEC-1', '/cartographie/personnalisation-dmn',
  '/cartographie/icones-sequences', '/cartographie/liaisons',
  // Trois écrans qui avaient un autre message, ou rien.
  '/sources/ventes', '/cartographie/types/application/imports/i1/executions/1',
  '/referentiels/pays/imports/i1/executions/1',
]

describe('aucun espace', () => {
  it.each(SCREENS)('%s : le message, et le bouton vers la création', async (path) => {
    open(path)
    expect(await screen.findByRole('link', { name: CREATE })).toHaveAttribute('href', '/spaces?nouveau=1')
    expect(screen.getByText(INTRO)).toBeInTheDocument()
    expect(screen.queryByText(NO_BRANCH)).toBeNull()
    expect(chip()).toHaveAttribute('title', INTRO)
  })

  it('sans le droit d’en créer : demander à un administrateur, sans bouton', async () => {
    open('/definitions', { capabilities: READ })
    expect(await screen.findByText(ASK_ADMIN)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: CREATE })).toBeNull()
    expect(chip()).toHaveAttribute('title', ASK_ADMIN)
  })

  it('sans le droit d’ouvrir la page Espaces : pas de bouton qui ramènerait à l’accueil', async () => {
    open('/definitions', { capabilities: ['definitions:read', 'spaces:create'] })
    expect(await screen.findByText(ASK_ADMIN)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: CREATE })).toBeNull()
  })

  it('l’espace retenu par le navigateur n’existe plus : même message', async () => {
    localStorage.setItem('ossie.space', 'supprime')
    localStorage.setItem('ossie.branch', 'b9')
    open('/definitions')
    expect(await screen.findByRole('link', { name: CREATE })).toBeInTheDocument()
  })

  it('en anglais', async () => {
    open('/definitions')
    await screen.findByRole('link', { name: CREATE })
    await i18n.changeLanguage('en')
    expect(await screen.findByRole('link', { name: 'Create my first space' })).toBeInTheDocument()
    expect(screen.getByText('No space yet. A space is the Git repository where your work is stored.')).toBeInTheDocument()
  })
})

describe('la liste des espaces n’est pas lue', () => {
  it.each(['/definitions', '/sources', '/spaces'])('%s, pendant le chargement : jamais « Aucun espace »', async (path) => {
    let answer: (r: Reply) => void = () => undefined
    open(path, { spaces: () => new Promise<Reply>((resolve) => (answer = resolve)) })
    await waitFor(() => expect(chip()).toHaveAttribute('title', 'Chargement…'))
    expect(within(screen.getByRole('main')).getByText('Chargement…')).toBeInTheDocument()
    expect(screen.queryByText(/Aucun espace/)).toBeNull()
    answer({ body: { spaces: [] } })
    expect(await screen.findByText(/Aucun espace/)).toBeInTheDocument()
  })

  it.each(['/definitions', '/sources', '/spaces'])('%s, liste illisible : une erreur, pas « Aucun espace »', async (path) => {
    open(path, { spaces: () => ({ status: 500, body: { error: 'internal_error' } }) })
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText(/Aucun espace/)).toBeNull()
    expect(screen.queryByRole('link', { name: CREATE })).toBeNull()
    expect(chip().getAttribute('title')).toBe(screen.getByRole('alert').textContent)
  })
})

describe('créer son premier espace', () => {
  it('le bouton ouvre le formulaire ; « Annuler » laisse sur la page Espaces', async () => {
    open('/definitions')
    await userEvent.click(await screen.findByRole('link', { name: CREATE }))
    expect(await screen.findByLabelText("Nom de l'espace")).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByLabelText("Nom de l'espace")).toBeNull()
    expect(screen.getByRole('heading', { name: 'Espaces Git' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Nouvel espace' })).toBeInTheDocument()
  })

  it('création refusée : l’erreur s’affiche et la saisie reste', async () => {
    open('/spaces?nouveau=1', { create: () => ({ status: 409, body: { error: 'space_name_taken' } }) })
    await submitSpace('Boutique')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByLabelText("Nom de l'espace")).toHaveValue('Boutique')
    expect(screen.getByLabelText("Jeton d'accès personnel")).toHaveValue('jeton-invente')
  })

  it('premier espace créé : sa fiche s’ouvre sur le choix de la branche, et la barre le montre', async () => {
    const list: object[] = []
    open('/definitions', {
      spaces: () => ({ body: { spaces: list } }),
      create: () => {
        list.push(space('boutique', 'Boutique'))
        return { status: 201, body: space('boutique', 'Boutique') }
      },
    })
    await userEvent.click(await screen.findByRole('link', { name: CREATE }))
    await submitSpace('Boutique')
    expect(await screen.findByRole('region', { name: 'Nouvelle branche de base' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Espace' })).toHaveValue('boutique')
  })

  it('espace suivant : la liste reste, avec le nouvel espace, formulaire refermé', async () => {
    const list = [space('librairie', 'Librairie')]
    open('/spaces?nouveau=1', {
      spaces: () => ({ body: { spaces: list } }),
      create: () => {
        list.push(space('boutique', 'Boutique'))
        return { status: 201, body: space('boutique', 'Boutique') }
      },
    })
    await screen.findByRole('row', { name: 'Ouvrir l’espace Librairie' })
    await submitSpace('Boutique')
    expect(await screen.findByRole('row', { name: 'Ouvrir l’espace Boutique' })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByLabelText("Nom de l'espace")).toBeNull())
    expect(screen.queryByRole('region', { name: 'Nouvelle branche de base' })).toBeNull()
    expect(screen.getByRole('combobox', { name: 'Espace' })).toHaveValue('librairie')
  })

  it('page quittée pendant la création : la fiche ne s’ouvre pas à la place de l’écran choisi', async () => {
    const list: object[] = []
    let answer: (r: Reply) => void = () => undefined
    open('/spaces?nouveau=1', {
      spaces: () => ({ body: { spaces: list } }),
      create: () => new Promise<Reply>((resolve) => (answer = resolve)),
    })
    await submitSpace('Boutique')
    await userEvent.click(screen.getByRole('link', { name: 'Accueil' }))
    list.push(space('boutique', 'Boutique'))
    answer({ status: 201, body: space('boutique', 'Boutique') })
    expect(await screen.findByRole('combobox', { name: 'Espace' })).toHaveValue('boutique')
    expect(screen.queryByRole('region', { name: 'Nouvelle branche de base' })).toBeNull()
  })
})

it('un espace sans branche : le message et son lien ne changent pas', async () => {
  open('/definitions', { spaces: () => ({ body: { spaces: [space('boutique', 'Boutique')] } }) })
  expect(await screen.findByText(NO_BRANCH)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Choisir la branche de base →' })).toHaveAttribute('href', '/spaces/boutique')
  expect(screen.queryByRole('link', { name: CREATE })).toBeNull()
})
