import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { WorkspaceProvider } from '../workspace'
import { SpaceDetailPage } from './SpaceDetailPage'

// Ticket 86597a46 : sans branche regardée enregistrée, la fiche de l'espace retient la même
// branche de repli que WorkspaceProvider et affiche « Mon brouillon » et « Versions ».

const MAIN = { id: 'b1', label: 'main', slug: 'main', kind: 'base', git_ref: 'main' }
const WORK = { id: 'b2', label: 'work/alice', slug: 'work-alice', kind: 'child', git_ref: 'work/alice' }
const SPACE = { id: 's1', name: 'Espace', slug: 'espace', connection_id: 'c1', repo_url: 'u', last_probe_status: null, last_probe_at: null }

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function stub(branches: unknown[], viewed: string | null, spaceCaps: string[] = ['spaces:read'], pending?: string): string[] {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path}`)
    if (pending && path.endsWith(pending)) return new Promise(() => {})
    let body: unknown = {}
    if (path === '/api/spaces/s1/me') body = { capabilities: spaceCaps }
    else if (path === '/api/spaces/s1/rights') body = { rights: [] }
    // Connexions de l'espace (ticket bafcd5de), montrées avec ses administrateurs.
    else if (path === '/api/spaces/s1/connections') body = { can_manage: true, forges: [], databases: [] }
    else if (path === '/api/spaces/s1/connections/kinds') body = { forges: [], engines: [] }
    else if (path === '/api/session') body = { bootstrap_required: false, authenticated: true, user: { email: 'a@b.fr', role: 'admin' }, capabilities: ['spaces:read'] }
    else if (path === '/api/spaces') body = { spaces: [SPACE] }
    else if (path === '/api/spaces/s1/branches') body = { branches, viewed_branch_id: viewed }
    else if (path === '/api/spaces/s1/teams') body = { teams: [] }
    else if (path.endsWith('/versions') && method === 'GET') body = { versions: [] }
    else if (path.endsWith('/versions')) body = { number: 1, commit: 'abc', already_exists: false }
    else if (path.endsWith('/draft')) body = { count: 0, items: [] }
    // Le contrôle des fiches produites (ticket 79eb7c44), dans la forme rendue par le serveur.
    else if (path.endsWith('/cartographie/fiches/controle')) body = { gabarits: [], total: { a_jour: 0, differentes: 0, manquantes: 0, en_trop: 0 } }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
  return calls
}

function renderPage({ withWorkspace = false, address = '/spaces/s1' } = {}) {
  const page = (
    <Routes>
      <Route path="/spaces/:spaceId" element={<SpaceDetailPage />} />
    </Routes>
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[address]}>{withWorkspace ? <WorkspaceProvider>{page}</WorkspaceProvider> : page}</MemoryRouter>
    </QueryClientProvider>,
  )
}

async function shownBranch(): Promise<string | undefined> {
  const select = (await screen.findByLabelText('Branche regardée')) as HTMLSelectElement
  return select.value
}

describe('SpaceDetailPage : aucune branche regardée enregistrée', () => {
  it('espace à une seule branche : « Mon brouillon » et « Versions » portent sur elle, et l’on peut enregistrer une version', async () => {
    await i18n.changeLanguage('fr')
    // Enregistrer une version demande `spaces:version` dans l'espace (ticket 86c29891).
    const calls = stub([MAIN], null, ['spaces:read', 'spaces:version'])
    renderPage()
    expect(await shownBranch()).toBe('b1')
    expect(await screen.findByRole('heading', { name: 'Versions' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Mon brouillon' })).toBeInTheDocument()
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b1/draft'))
    await userEvent.type(screen.getByLabelText('Libellé de la version'), 'v1')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer une version' }))
    await waitFor(() => expect(calls).toContain('POST /api/spaces/s1/branches/b1/versions'))
    // Rien n'est enregistré sans geste de la personne.
    expect(calls.some((c) => c.startsWith('PUT'))).toBe(false)
  })

  it('plusieurs branches, espace courant : la branche montrée est celle que WorkspaceProvider retient (mémorisée)', async () => {
    await i18n.changeLanguage('fr')
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b2')
    const calls = stub([MAIN, WORK], null)
    renderPage({ withWorkspace: true })
    await waitFor(async () => expect(await shownBranch()).toBe('b2'))
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })

  it('plusieurs branches, hors de l’espace de travail : la première branche', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([WORK, MAIN], null)
    renderPage()
    expect(await shownBranch()).toBe('b2')
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })

  it('branche regardée enregistrée puis supprimée : même repli que sans branche enregistrée', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], 'disparue')
    renderPage()
    expect(await shownBranch()).toBe('b1')
    expect(await screen.findByRole('heading', { name: 'Versions' })).toBeInTheDocument()
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b1/versions'))
    expect(calls.some((c) => c.includes('disparue'))).toBe(false)
  })

  it('choisir une autre branche l’enregistre', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], null)
    renderPage()
    await userEvent.selectOptions(await screen.findByLabelText('Branche regardée'), 'b2')
    await waitFor(() => expect(calls).toContain('PUT /api/spaces/s1/branches/viewed'))
  })

  // Ticket 37b89b0f : l'onglet Historique porte sur la branche montrée, enregistrée ou non.
  it.each([
    ['rien d’enregistré', [MAIN], null, 'b1'],
    ['branche enregistrée puis supprimée', [MAIN, WORK], 'disparue', 'b1'],
    ['branche enregistrée et valide', [MAIN, WORK], 'b2', 'b2'],
  ])('onglet Historique, %s : le dessin porte sur la branche montrée', async (_, branches, viewed, shown) => {
    await i18n.changeLanguage('fr')
    const calls = stub(branches, viewed)
    renderPage()
    expect(await shownBranch()).toBe(shown)
    await userEvent.click(screen.getByRole('tab', { name: 'Historique' }))
    await waitFor(() => expect(calls).toContain(`GET /api/spaces/s1/railmap?limit=200&branch_id=${shown}`))
  })

  it('branche regardée enregistrée et valide : elle fait foi', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN, WORK], 'b2')
    renderPage()
    expect(await shownBranch()).toBe('b2')
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b2/versions'))
  })
})

// Décision de Gael (ticket 35c565de) : « Revenir à une version » demande confirmation avant
// de perdre les fichiers créés au brouillon, listés par le serveur.
const VERSION = { number: 1, label: 'Première', commit: 'abcdef123456', author: 'a@b.fr', date: '2026-12-01T10:00:00Z' }

type Call = { method: string; path: string; body?: string }

function stubRestore(lost: string[], spacesCaps: string[] = ['spaces:read', 'spaces:version']): Call[] {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const body = init?.body as string | undefined
    calls.push({ method, path, body })
    let response: unknown = {}
    // Revenir à une version demande `spaces:version` dans l'espace (ticket 86c29891).
    if (path === '/api/spaces/s1/me') response = { capabilities: spacesCaps }
    else if (path === '/api/session') response = { bootstrap_required: false, authenticated: true, user: { email: 'a@b.fr', role: 'admin' }, capabilities: ['spaces:read'] }
    else if (path === '/api/spaces') response = { spaces: [SPACE] }
    else if (path === '/api/spaces/s1/branches') response = { branches: [MAIN], viewed_branch_id: 'b1' }
    else if (path === '/api/spaces/s1/teams') response = { teams: [] }
    else if (path.endsWith('/versions') && method === 'GET') response = { versions: [VERSION] }
    else if (path.endsWith('/versions/1/restore')) {
      const accepted = body ? (JSON.parse(body) as { created_lost: string[] }).created_lost : []
      if (!lost.every((p) => accepted.includes(p))) {
        const error = { error: 'version_restore_created_lost', error_args: { created_lost: lost } }
        return Promise.resolve({ ok: false, status: 409, text: () => Promise.resolve(JSON.stringify(error)) })
      }
      response = { number: 1, label: 'Première', already_current: false, created: true, created_lost: lost }
    } else if (path.endsWith('/draft')) response = { count: 0, items: [] }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(response)) })
  }))
  return calls
}

describe('SpaceDetailPage : droits de l’espace courant (ticket 86c29891)', () => {
  it('sans `spaces:version` ni `spaces:branch` : ni version à enregistrer, ni retour, ni branche à créer', async () => {
    await i18n.changeLanguage('fr')
    stubRestore([], ['spaces:read'])
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Versions' })).toBeInTheDocument()
    expect(await screen.findByText('Première')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Revenir à cette version' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer une version' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Nouvelle branche/ })).not.toBeInTheDocument()
  })
})

const restores = (calls: Call[]) => calls.filter((c) => c.method === 'POST' && c.path.endsWith('/versions/1/restore'))

describe('SpaceDetailPage : revenir à une version (ticket 35c565de)', () => {
  it('fichiers créés perdus : la liste est montrée, la confirmation renvoie la demande avec elle', async () => {
    await i18n.changeLanguage('fr')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const calls = stubRestore(['domaines/nouveau.yaml', 'modeles/client.modele.yaml'])
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Revenir à cette version' }))
    const dialog = await screen.findByRole('dialog', { name: 'Revenir à la version 1' })
    expect(dialog).toHaveTextContent('domaines/nouveau.yaml')
    expect(dialog).toHaveTextContent('modeles/client.modele.yaml')
    expect(dialog).toHaveTextContent('2 fichiers créés dans votre brouillon seront perdus définitivement.')
    expect(restores(calls)).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Revenir et perdre 2 fichiers' }))
    await waitFor(() => expect(restores(calls)).toHaveLength(2))
    expect(JSON.parse(restores(calls)[1]!.body!)).toEqual({ created_lost: ['domaines/nouveau.yaml', 'modeles/client.modele.yaml'] })
    expect(await screen.findByText('Retour à la version 1 préparé : un commit est à publier.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Revenir à la version 1' })).toBeNull()
    vi.restoreAllMocks()
  })

  it('annulé dans la fenêtre : rien n’est renvoyé, la fenêtre se ferme', async () => {
    await i18n.changeLanguage('fr')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const calls = stubRestore(['domaines/nouveau.yaml'])
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Revenir à cette version' }))
    await screen.findByRole('dialog', { name: 'Revenir à la version 1' })
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog', { name: 'Revenir à la version 1' })).toBeNull()
    expect(restores(calls)).toHaveLength(1)
    expect(screen.queryByText(/Retour à la version 1 préparé/)).toBeNull()
    vi.restoreAllMocks()
  })

  it('aucun fichier créé : un seul envoi, sans fenêtre de perte', async () => {
    await i18n.changeLanguage('fr')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const calls = stubRestore([])
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Revenir à cette version' }))
    expect(await screen.findByText('Retour à la version 1 préparé : un commit est à publier.')).toBeInTheDocument()
    expect(restores(calls)).toHaveLength(1)
    expect(screen.queryByRole('dialog')).toBeNull()
    vi.restoreAllMocks()
  })
})

// Ticket 19a24032 : la section des administrateurs suit `spaces:admin` sur l'espace, et
// apparaît même sur un espace tout juste créé, sans branche encore.
describe('SpaceDetailPage : administrateurs de l’espace', () => {
  it('espace sans branche, administré par la personne : la section est montrée', async () => {
    await i18n.changeLanguage('fr')
    stub([], null, ['spaces:read', 'spaces:admin'])
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Administrateurs de l’espace' })).toBeInTheDocument()
  })

  it('espace à une branche, administré par la personne : la section est montrée sous l’onglet Branches', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], null, ['spaces:read', 'spaces:admin'])
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Administrateurs de l’espace' })).toBeInTheDocument()
  })

  it('sans spaces:admin : pas de section', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN], null)
    renderPage()
    await shownBranch()
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/me'))
    expect(screen.queryByRole('heading', { name: 'Administrateurs de l’espace' })).toBeNull()
  })
})

// Epic bc81f597, ticket 79eb7c44 : le contrôle des fiches produites et « Tout régénérer »,
// pour tout l'espace, depuis sa fiche ; l'onglet suit le droit de lire la cartographie.
describe('SpaceDetailPage : fiches produites (ticket 79eb7c44)', () => {
  it('onglet « Fiches produites » : le contrôle de tout l’espace, sur la branche regardée', async () => {
    await i18n.changeLanguage('fr')
    const calls = stub([MAIN], 'b1', ['spaces:read', 'cartographie:read', 'cartographie:write'])
    renderPage()
    await userEvent.click(await screen.findByRole('tab', { name: 'Fiches produites' }))
    expect(await screen.findByRole('heading', { name: 'Fiches produites sur la branche publiée' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tout régénérer' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    await waitFor(() => expect(calls).toContain('GET /api/spaces/s1/branches/b1/cartographie/fiches/controle'))
    expect(await screen.findByText('Aucun gabarit ne produit de fiche.')).toBeInTheDocument()
  })

  it('lecture seule : le contrôle sans « Tout régénérer »', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], 'b1', ['spaces:read', 'cartographie:read'])
    renderPage()
    await userEvent.click(await screen.findByRole('tab', { name: 'Fiches produites' }))
    await screen.findByRole('heading', { name: 'Fiches produites sur la branche publiée' })
    expect(screen.queryByRole('button', { name: 'Tout régénérer' })).toBeNull()
  })

  it('sans droit de lire la cartographie : pas d’onglet', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], 'b1', ['spaces:read'])
    renderPage()
    await screen.findByRole('tab', { name: 'Plugins' })
    expect(screen.queryByRole('tab', { name: 'Fiches produites' })).toBeNull()
  })
})

// Étape « Enregistrer votre jeton personnel » de l'accueil : le bloc du jeton est en bas de la fiche.
describe('SpaceDetailPage : lien vers le jeton personnel', () => {
  const scrolled = vi.fn()
  const native = window.Element.prototype.scrollIntoView
  afterEach(() => {
    window.Element.prototype.scrollIntoView = native
  })
  const track = () => {
    scrolled.mockReset()
    window.Element.prototype.scrollIntoView = function (this: Element) {
      scrolled(this.id)
    }
  }

  it('avec l’ancre : la fiche s’ouvre sur « Mon identifiant de publication »', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], 'b1')
    track()
    renderPage({ address: '/spaces/s1#mon-identifiant' })
    const heading = await screen.findByRole('heading', { name: 'Mon identifiant de publication' })
    expect(heading.closest('section')).toHaveAttribute('id', 'mon-identifiant')
    await waitFor(() => expect(scrolled).toHaveBeenLastCalledWith('mon-identifiant'))
  })

  it('des versions qui tardent n’empêchent pas d’y arriver', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], 'b1', ['spaces:read'], '/versions')
    track()
    renderPage({ address: '/spaces/s1#mon-identifiant' })
    await waitFor(() => expect(scrolled).toHaveBeenLastCalledWith('mon-identifiant'))
  })

  it('sans l’ancre : la fiche reste en haut', async () => {
    await i18n.changeLanguage('fr')
    stub([MAIN], 'b1')
    track()
    renderPage()
    await screen.findByRole('heading', { name: 'Versions' })
    expect(scrolled).not.toHaveBeenCalled()
  })
})
