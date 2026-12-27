import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { GlobalSearchResponse, GlobalSearchResult } from '../apiClient'
import { WorkspaceProvider } from '../workspace'
import { GlobalSearchButton, GlobalSearchProvider } from './GlobalSearch'

// La recherche globale (maquettes « Recherche globale », décisions de Gael du 16/12/2026) :
// le raccourci, la liste groupée, le clavier, les filtres et les droits. Données d'une
// boutique en ligne inventée.

const READ_ALL = ['cartographie:read', 'contrats:read', 'referentiels:read', 'documentation:read']

function result(over: Partial<GlobalSearchResult> & Pick<GlobalSearchResult, 'name'>): GlobalSearchResult {
  const id = over.name.toUpperCase().replace(/\s+/g, '-')
  return {
    section: 'cartographie',
    document_type: 'carto_objet',
    identity: { type: 'objet-metier', id },
    context: 'Objet métier',
    path: `cartographie/objets/${id}.yaml`,
    url: `/cartographie/objets/${id}`,
    match: 'name',
    ...over,
  }
}

const COMMANDE = result({ name: 'Commande' })
const COMMANDE_CLIENT = result({ name: 'Commande client' })
const VUE = result({
  name: 'Vue des commandes',
  document_type: 'carto_modele',
  identity: { id: 'MOD-COMMANDES' },
  context: '',
  url: '/cartographie/modeles/vue-commandes',
})
const PRISE = result({
  name: 'Prise de commande en ligne',
  document_type: 'processus',
  identity: { id: 'PRC-PRISE-COMMANDE' },
  context: '',
  url: '/cartographie/processus/PRC-PRISE-COMMANDE',
})
const CONTRAT = result({
  name: 'Commandes en ligne',
  section: 'contrats',
  document_type: 'contrat',
  identity: { key: 'commandes' },
  context: '',
  url: '/contrats/commandes',
})

/** La réponse « tout » pour « comm » : 5 en cartographie (4 lus), 1 en contrats. */
const ALL_COMM: GlobalSearchResponse = {
  query: 'comm',
  total: 6,
  best: COMMANDE,
  sections: [
    { key: 'cartographie', total: 5, results: [COMMANDE, COMMANDE_CLIENT, VUE, PRISE] },
    { key: 'contrats', total: 1, results: [CONTRAT] },
    { key: 'referentiels', total: 0, results: [] },
    { key: 'documentation', total: 0, results: [] },
  ],
}

function empty(query: string, keys = ['cartographie', 'contrats', 'referentiels', 'documentation']): GlobalSearchResponse {
  return { query, total: 0, best: null, sections: keys.map((key) => ({ key, total: 0, results: [] })) }
}

type Answer = (params: URLSearchParams) => GlobalSearchResponse

function Where() {
  const location = useLocation()
  return <p data-testid="where">{`${location.pathname}${location.search}`}</p>
}

/** La recherche dans un espace « Boutique », branche « main », avec ces droits. */
function setup({
  caps = READ_ALL,
  answer = (p: URLSearchParams) => empty(p.get('q') ?? ''),
  email = 'alice@example.org',
}: { caps?: string[]; answer?: Answer; email?: string } = {}) {
  const searches: URLSearchParams[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, user: { email, role: 'user' }, capabilities: caps }
      else if (url === '/api/spaces') body = { spaces: [{ id: 's1', name: 'Boutique', slug: 'boutique' }] }
      else if (url === '/api/spaces/s1/branches') body = { branches: [{ id: 'b1', label: 'main', slug: 'main' }], viewed_branch_id: 'b1' }
      else if (url.startsWith('/api/spaces/s1/branches/b1/recherche?')) {
        const params = new URLSearchParams(url.split('?')[1])
        searches.push(params)
        body = answer(params)
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const can = (capability?: string | string[]) =>
    capability === undefined || (Array.isArray(capability) ? capability : [capability]).some((c) => caps.includes(c))
  const user = userEvent.setup()
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/accueil']}>
        <WorkspaceProvider>
          <GlobalSearchProvider can={can}>
            <GlobalSearchButton />
            <Where />
          </GlobalSearchProvider>
        </WorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { user, searches, unmount }
}

const dialog = () => screen.queryByRole('dialog', { name: 'Recherche globale' })
const field = () => screen.getByRole('combobox', { name: 'Recherche globale' })
const chip = (name: string) => within(screen.getByRole('group', { name: 'Filtres' })).getByRole('button', { name: new RegExp(`^${name}`) })
const where = () => screen.getByTestId('where').textContent

/** Ouvre par Ctrl+K et attend que l'espace et la branche soient connus. */
async function openSearch(user: ReturnType<typeof userEvent.setup>) {
  await waitFor(() => expect(screen.getByRole('button', { name: /Rechercher/ })).toBeInTheDocument())
  await user.keyboard('{Control>}k{/Control}')
  await waitFor(() => expect(screen.getByText('Espace Boutique · branche main')).toBeInTheDocument())
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('recherche globale : ouverture', () => {
  it('Ctrl+K ouvre la fenêtre, le champ prend le clavier ; Échap la ferme', async () => {
    const { user } = setup()
    await openSearch(user)
    expect(dialog()).toBeInTheDocument()
    expect(field()).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(dialog()).not.toBeInTheDocument()
  })

  it('⌘K ouvre aussi, et la loupe du bandeau', async () => {
    const { user } = setup()
    await waitFor(() => expect(screen.getByRole('button', { name: /Rechercher/ })).toBeInTheDocument())
    await user.keyboard('{Meta>}k{/Meta}')
    expect(dialog()).toBeInTheDocument()
    await user.keyboard('{Escape}')
    const button = screen.getByRole('button', { name: 'Rechercher (Ctrl K)' })
    await user.click(button)
    expect(dialog()).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(button).toHaveFocus()
  })

  it('ne s’ouvre pas par-dessus une autre fenêtre', async () => {
    const { user } = setup()
    await waitFor(() => expect(screen.getByRole('button', { name: /Rechercher/ })).toBeInTheDocument())
    const other = document.createElement('div')
    other.setAttribute('role', 'dialog')
    document.body.appendChild(other)
    try {
      await user.keyboard('{Control>}k{/Control}')
      expect(dialog()).not.toBeInTheDocument()
    } finally {
      other.remove()
    }
  })
})

describe('recherche globale : résultats', () => {
  it('le meilleur résultat en tête, puis trois par section et « N autres »', async () => {
    const { user, searches } = setup({ answer: (p) => (p.get('q') === 'comm' ? ALL_COMM : empty(p.get('q') ?? '')) })
    await openSearch(user)
    await user.type(field(), 'comm')
    await waitFor(() => expect(screen.getByText('Meilleur résultat')).toBeInTheDocument())
    expect(searches.at(-1)?.get('limit')).toBe('4')
    expect(searches.at(-1)?.has('section')).toBe(false)
    const names = screen.getAllByRole('option').map((o) => o.textContent)
    expect(names).toEqual([
      'CommandeObjet · Objet métier',
      'Commande clientObjet · Objet métier',
      'Vue des commandesModèle',
      'Prise de commande en ligneProcessus',
      '1 autre dans Cartographie',
      'Commandes en ligneContrat',
    ])
    // Le choix courant est le premier, montré dans l'aperçu.
    expect(screen.getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('Cartographie › Objet métier')).toBeInTheDocument()
    // Les puces portent le nombre de résultats ; une section vide est éteinte.
    expect(chip('Cartographie')).toHaveTextContent('5')
    expect(chip('Référentiels')).toBeDisabled()
  })

  it('↓ puis Entrée ouvre l’élément choisi et le garde dans les récents', async () => {
    const { user } = setup({ answer: (p) => (p.get('q') === 'comm' ? ALL_COMM : empty(p.get('q') ?? '')) })
    await openSearch(user)
    await user.type(field(), 'comm')
    await waitFor(() => expect(screen.getByText('Meilleur résultat')).toBeInTheDocument())
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowUp}')
    expect(screen.getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{Enter}')
    expect(where()).toBe('/cartographie/objets/COMMANDE-CLIENT')
    expect(dialog()).not.toBeInTheDocument()
    // Rouverte : le dernier élément ouvert est proposé.
    await user.keyboard('{Control>}k{/Control}')
    expect(screen.getByText('Récents')).toBeInTheDocument()
    expect(screen.getByRole('option')).toHaveTextContent('Commande client')
  })

  it('les récents d’une personne ne sont pas montrés à la suivante sur le même navigateur', async () => {
    const alice = setup({ answer: (p) => (p.get('q') === 'comm' ? ALL_COMM : empty(p.get('q') ?? '')) })
    await openSearch(alice.user)
    await alice.user.type(field(), 'comm')
    await waitFor(() => expect(screen.getByText('Meilleur résultat')).toBeInTheDocument())
    await alice.user.keyboard('{Enter}')
    expect(where()).toBe('/cartographie/objets/COMMANDE')
    alice.unmount()
    vi.unstubAllGlobals()

    const bob = setup({ email: 'bob@example.org' })
    await openSearch(bob.user)
    expect(screen.queryByText('Récents')).not.toBeInTheDocument()
    expect(screen.queryByText('Commande')).not.toBeInTheDocument()
    bob.unmount()
    vi.unstubAllGlobals()

    // Alice relue sur ce navigateur retrouve les siens.
    const again = setup()
    await openSearch(again.user)
    expect(screen.getByText('Récents')).toBeInTheDocument()
    expect(screen.getByRole('option')).toHaveTextContent('Commande')
  })

  it('« N autres dans … » filtre sur la section, et le serveur en renvoie plus', async () => {
    const { user, searches } = setup({
      answer: (p) =>
        p.get('section') === 'cartographie'
          ? { ...ALL_COMM, total: 5, sections: [ALL_COMM.sections[0]] }
          : p.get('q') === 'comm'
            ? ALL_COMM
            : empty(p.get('q') ?? ''),
    })
    await openSearch(user)
    await user.type(field(), 'comm')
    await user.click(await screen.findByText('1 autre dans Cartographie'))
    await waitFor(() => expect(searches.at(-1)?.get('section')).toBe('cartographie'))
    expect(searches.at(-1)?.get('limit')).toBe('50')
    expect(chip('Cartographie')).toHaveAttribute('aria-pressed', 'true')
    // Groupés par type de document, sans « meilleur résultat ».
    await waitFor(() => expect(screen.getByText('Processus', { selector: '.gs-sec' })).toBeInTheDocument())
    expect(screen.queryByText('Meilleur résultat')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retirer le filtre Cartographie' })).toBeInTheDocument()
    // Le compte suit le filtre.
    expect(screen.getByRole('status')).toHaveTextContent('5 résultats')
  })

  it('un élément visible mais fermé ne s’ouvre pas', async () => {
    const closed = result({ name: 'Stock principal', context: 'Serveur', url: '/cartographie/objets/SRV-1', viewable: false })
    const { user } = setup({
      answer: (p) => ({
        query: p.get('q') ?? '',
        total: 1,
        best: closed,
        sections: [{ key: 'cartographie', total: 1, results: [closed] }],
      }),
    })
    await openSearch(user)
    await user.type(field(), 'stock')
    await waitFor(() => expect(screen.getByText("Vous pouvez voir qu'il existe, mais pas ouvrir sa fiche.")).toBeInTheDocument())
    expect(screen.getByRole('button', { name: /^Ouvrir/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /^Nouvel onglet/ })).toBeDisabled()
    await user.keyboard('{Enter}')
    expect(where()).toBe('/accueil')
    expect(dialog()).toBeInTheDocument()
  })

  it('un contrat nomme son propriétaire, sur la ligne et dans l’aperçu', async () => {
    const owned = { ...CONTRAT, owner: { ref: 'application/APP-CAISSE', name: 'Caisse', type_title: 'Application' } }
    const bare = { ...CONTRAT, name: 'Retours', url: '/contrats/retours', owner: { ref: 'application/APP-STOCK' } }
    const { user } = setup({
      answer: (p) => ({
        query: p.get('q') ?? '',
        total: 2,
        best: null,
        sections: [{ key: 'contrats', total: 2, results: [owned, bare] }],
      }),
    })
    await openSearch(user)
    await user.type(field(), 'comm')
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(2))
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Commandes en ligneContrat · Propriétaire : Caisse',
      'RetoursContrat · Propriétaire : application/APP-STOCK',
    ])
    expect(screen.getByText('Propriétaire : Application — Caisse')).toBeInTheDocument()
    // Sans le droit de lire la cartographie, la référence seule.
    await user.keyboard('{ArrowDown}')
    expect(screen.getByText('Propriétaire : application/APP-STOCK', { selector: '.gs-pv-owner' })).toBeInTheDocument()
  })

  it('« Nouvel onglet » de l’aperçu ouvre l’élément dans un autre onglet', async () => {
    const { user } = setup({ answer: (p) => (p.get('q') === 'comm' ? ALL_COMM : empty(p.get('q') ?? '')) })
    const opened = vi.fn()
    vi.stubGlobal('open', opened)
    await openSearch(user)
    await user.type(field(), 'comm')
    await waitFor(() => expect(screen.getByText('Meilleur résultat')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: /^Nouvel onglet/ }))
    expect(opened).toHaveBeenCalledTimes(1)
    expect(String(opened.mock.calls[0][0])).toContain('/cartographie/objets/COMMANDE')
    expect(opened.mock.calls[0][1]).toBe('_blank')
    expect(where()).toBe('/accueil')
  })
})

describe('recherche globale : filtres et droits', () => {
  it('Tab passe d’un filtre à l’autre, Retour arrière sur le champ vide le retire', async () => {
    const { user } = setup()
    await openSearch(user)
    expect(chip('Tout')).toHaveAttribute('aria-pressed', 'true')
    await user.keyboard('{Tab}')
    expect(chip('Cartographie')).toHaveAttribute('aria-pressed', 'true')
    expect(field()).toHaveFocus()
    await user.keyboard('{Shift>}{Tab}{/Shift}{Shift>}{Tab}{/Shift}')
    expect(chip('Pages')).toHaveAttribute('aria-pressed', 'true')
    await user.keyboard('{Backspace}')
    expect(chip('Tout')).toHaveAttribute('aria-pressed', 'true')
  })

  it('les puces et les pages suivent les droits', async () => {
    const { user } = setup({
      caps: ['cartographie:read'],
      answer: (p) => empty(p.get('q') ?? '', ['cartographie']),
    })
    await openSearch(user)
    const chips = within(screen.getByRole('group', { name: 'Filtres' }))
      .getAllByRole('button')
      .map((b) => b.textContent)
    expect(chips).toEqual(['Tout', 'Cartographie', 'Pages'])
    await user.type(field(), 'contrats')
    await waitFor(() => expect(screen.getByText('Aucun résultat pour « contrats ».')).toBeInTheDocument())
    await user.clear(field())
    await user.type(field(), 'objets')
    await waitFor(() => expect(screen.getByRole('option', { name: /Objets/ })).toBeInTheDocument())
    await user.keyboard('{Enter}')
    expect(where()).toBe('/cartographie/objets')
  })

  it('« Diagrammes » et « Modèles » sont deux pages, chacune sous son nom (ticket 0e6783c4)', async () => {
    const { user } = setup({ caps: ['cartographie:read', 'curation:read'] })
    await openSearch(user)
    await user.type(field(), 'modèles')
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1))
    expect(screen.getByRole('option')).toHaveTextContent('Modèles')
    await user.clear(field())
    await user.type(field(), 'diagrammes')
    await waitFor(() => expect(screen.getByRole('option')).toHaveTextContent(/Diagrammes.*Cartographie|Cartographie.*Diagrammes/))
    await user.keyboard('{Enter}')
    expect(where()).toBe('/cartographie/modeles')
  })

  it('une définition a sa puce et ouvre sa fiche', async () => {
    const fidele = result({
      name: 'Client fidèle',
      section: 'definitions',
      document_type: 'definition',
      identity: { key: 'client-fidele' },
      context: '',
      path: 'definitions/client-fidele.yaml',
      url: '/definitions/client-fidele',
      match: 'content',
    })
    const { user } = setup({
      caps: ['cartographie:read', 'definitions:read'],
      answer: (p) => ({
        query: p.get('q') ?? '',
        total: 1,
        best: fidele,
        sections: [
          { key: 'cartographie', total: 0, results: [] },
          { key: 'definitions', total: 1, results: [fidele] },
        ],
      }),
    })
    await openSearch(user)
    const chips = within(screen.getByRole('group', { name: 'Filtres' }))
      .getAllByRole('button')
      .map((b) => b.textContent)
    expect(chips).toEqual(['Tout', 'Cartographie', 'Définitions', 'Pages'])
    await user.type(field(), 'habitue')
    await waitFor(() => expect(screen.getByRole('option', { name: /Client fidèle/ })).toHaveTextContent('Définition'))
    expect(screen.getByText('Trouvé par un autre de ses noms (synonyme, autre culture).')).toBeInTheDocument()
    await user.keyboard('{Enter}')
    expect(where()).toBe('/definitions/client-fidele')
  })
})
