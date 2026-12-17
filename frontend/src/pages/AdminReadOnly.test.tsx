import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import type { ReactElement } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { stubSessionFetch } from '../sessionStub'
import { SpacesPage } from './SpacesPage'
import { ProfilesPage } from './ProfilesPage'
import { TeamsPage } from './TeamsPage'
import { UsersPage } from './UsersPage'
import { ApiKeysPage } from './ApiKeysPage'
import { SecretsPage } from './SecretsPage'
import { AgentProfilesPage } from './AgentProfilesPage'
import { ConnectorsPage } from './ConnectorsPage'
import { ForgesPage } from './ForgesPage'

// Audit des droits (epic 55308e93) : les écrans d'administration lisent les capacités
// **globales** du compte. Un compte qui n'a que `:read` voit les listes et les fiches ;
// les boutons qui créent, modifient ou suppriment n'y sont pas. Avec `:write`, ils y sont.

const PROFILE = {
  id: 'pr1', name: 'Lecture seule', slug: 'lecture', description: '', capabilities: ['users:read'],
  is_admin: false, is_default: false, user_count: 2,
}
const TEAM = { id: 't1', name: 'Librairie', slug: 'librairie', origin: 'manual', profile_id: 'pr1', profile_name: 'Lecture seule' }
const USER = {
  id: 'u1', email: 'lea@example.org', display_name: 'Léa', is_oidc: false, last_login_at: null,
  profile_id: 'pr1', profile_name: 'Lecture seule', profile_pinned: true,
  teams: [{ id: 't1', name: 'Librairie', origin: 'manual' }], space_rights: [], space_personal_rights: [],
}
const KEY = {
  id: 'k1', label: 'Robot du catalogue', prefix: 'osk_ab12', agent_profile: { id: 'ap1', name: 'Lecteur' },
  state: 'active', created_at: '2026-11-22T10:00:00Z', created_by: 'lea@example.org',
  revoked_at: null, revoked_by: null, last_used_at: null,
}
const SECRET = {
  slug: 'jeton-boutique', label: 'Jeton boutique', category: 'api_token', shared: false, used_by: 1,
}
const AGENT_PROFILE = {
  id: 'ap1', name: 'Lecteur', slug: 'lecteur', description: '', primitives: [], all_read: true, effective: [],
  is_builtin: false, used_by: { keys: [], connections: [] },
}
const CONNECTOR = {
  id: 'o1', label: 'Annuaire Acme', slug: 'acme', issuer: 'https://id.example.com', accounts: 3,
  client_secret_slug: 'acme-secret', roles_claim: 'roles',
  mappings: [{ id: 'm1', role_value: 'libraire', profile_id: 'pr1', profile_name: 'Lecture seule' }],
  team_claim: 'groups', teams: [], email_domains: [], login_prompt: '',
}
const FORGE = {
  id: 'c1', label: 'Forge Acme', slug: 'forge-acme', forge: 'github', url: 'https://forge.example.com',
  identity: 'lea', last_status: 'valid', last_error_code: null, last_checked_at: null,
  secret_slug: 's', secret_label: 'S', secret_used_by_others: 0, used_by_spaces: 0, used_by_sources: 0,
  owner: 'me', shared: false, can_manage: true,
}
const DATABASE = {
  id: 'd1', label: 'Base Globex', slug: 'base-globex', engine: 'postgresql', target: 'db.example.com/stock',
  identity: 'lea', server_version: '16', last_status: 'valid', last_error_code: null, last_checked_at: null,
  secret_slug: 's', secret_label: 'S', secret_used_by_others: 0, owner: 'me', shared: false, can_manage: true,
}

/** Les réponses GET de chaque écran ; tout le reste répond `{}`. */
function routes(path: string): unknown {
  if (path === '/api/spaces') {
    return { spaces: [{ id: 's1', name: 'Librairie', slug: 'librairie', connection_id: 'c1', repo_url: 'https://forge.example.com/a/b.git', last_probe_status: 'valid', last_probe_at: null, my_rights: [] }] }
  }
  if (path === '/api/profiles') return { profiles: [PROFILE], catalog: [] }
  if (path === '/api/teams') return { teams: [TEAM] }
  if (path.startsWith('/api/users?')) return { users: [USER], total: 1 }
  if (path === '/api/api-keys') return { keys: [KEY] }
  if (path === '/api/api-keys/options') {
    return { endpoint: 'https://ossie.example.org/mcp', endpoint_configured: true, agent_profiles: [{ id: 'ap1', name: 'Lecteur', description: '', primitives: [], grantable: true, beyond: [] }] }
  }
  if (path === '/api/secrets') return { secrets: [SECRET], categories: { api_token: 'Jeton' }, category_inputs: {} }
  if (path === '/api/agent-profiles') return { profiles: [AGENT_PROFILE], catalog: [] }
  if (path === '/api/oidc/connectors') return { connectors: [CONNECTOR], callback_url: 'https://ossie.example.org/cb', default_scopes: 'openid' }
  if (path === '/api/connections') return { connections: [FORGE] }
  if (path === '/api/connections/forges') return { forges: [{ forge: 'github', default_url: 'https://forge.example.com', url_required: false, secret_category: 'api_token' }] }
  if (path === '/api/db-connections') return { connections: [DATABASE] }
  if (path === '/api/db-connections/engines') return { engines: [] }
  return {}
}

function show(page: ReactElement, capabilities: string[], isAdmin = false) {
  stubSessionFetch(
    'fetch',
    (path) => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(routes(path))) }),
    capabilities,
    isAdmin,
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  )
}

/** Laisse la session et les listes se charger avant d'affirmer qu'un bouton est absent. */
const loaded = (text: string | RegExp) => screen.findByText(text)
const noButton = (name: string | RegExp) => expect(screen.queryByRole('button', { name })).toBeNull()

afterEach(() => vi.unstubAllGlobals())

describe('écrans d’administration : lecture seule', () => {
  it('Espaces : sans `spaces:create`, pas de « + Nouvel espace » ; avec, il y est', async () => {
    await i18n.changeLanguage('fr')
    show(<SpacesPage />, ['spaces:read'])
    await loaded('Librairie')
    noButton('+ Nouvel espace')
  })

  it('Espaces : `spaces:create` montre le bouton', async () => {
    await i18n.changeLanguage('fr')
    show(<SpacesPage />, ['spaces:read', 'spaces:create'])
    expect(await screen.findByRole('button', { name: '+ Nouvel espace' })).toBeInTheDocument()
  })

  it('Profils : la liste reste visible, aucun bouton qui écrit', async () => {
    await i18n.changeLanguage('fr')
    show(<ProfilesPage />, ['profiles:read'])
    await loaded('Lecture seule')
    noButton('+ Nouveau profil')
    noButton('Modifier')
    noButton('Dupliquer')
    noButton('Supprimer')
    noButton('Définir par défaut')
  })

  it('Profils : `profiles:write` montre créer, modifier, dupliquer, supprimer', async () => {
    await i18n.changeLanguage('fr')
    show(<ProfilesPage />, ['profiles:read', 'profiles:write'])
    expect(await screen.findByRole('button', { name: '+ Nouveau profil' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Dupliquer' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Supprimer' })).toBeInTheDocument()
  })

  it('Équipes : `users:read` seul liste les équipes et le profil en texte, sans bouton ni choix', async () => {
    await i18n.changeLanguage('fr')
    show(<TeamsPage />, ['users:read', 'profiles:read'])
    await loaded('Librairie')
    noButton('+ Nouvelle équipe')
    noButton('Renommer')
    noButton('Supprimer')
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.getByText('Lecture seule')).toBeInTheDocument()
  })

  it('Équipes : `users:write` sans `profiles:write` écrit l’équipe mais ne choisit pas le profil', async () => {
    await i18n.changeLanguage('fr')
    show(<TeamsPage />, ['users:read', 'users:write', 'profiles:read'])
    expect(await screen.findByRole('button', { name: '+ Nouvelle équipe' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Renommer' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('Équipes : `profiles:write` ouvre le choix du profil', async () => {
    await i18n.changeLanguage('fr')
    show(<TeamsPage />, ['users:read', 'users:write', 'profiles:read', 'profiles:write'])
    expect(await screen.findByRole('combobox', { name: 'Profil' })).toBeInTheDocument()
  })

  it('Utilisateurs : `users:read` seul liste les comptes, sans choix de profil, épingle ni équipes', async () => {
    await i18n.changeLanguage('fr')
    show(<UsersPage />, ['users:read'])
    await loaded(/lea@example.org/)
    expect(screen.queryByRole('button', { name: 'Retirer la marque' })).toBeNull()
    noButton('Retirer')
    // Seuls restent les filtres de la liste, aucun choix qui écrit.
    expect(screen.queryByLabelText(/Ajouter une équipe/i)).toBeNull()
    expect(screen.queryByRole('combobox', { name: /Profil de/ })).toBeNull()
  })

  it('Utilisateurs : `users:write` montre le choix de profil et le retrait de l’épingle', async () => {
    await i18n.changeLanguage('fr')
    show(<UsersPage />, ['users:read', 'users:write'])
    expect(await screen.findByRole('button', { name: 'Retirer la marque' })).toBeInTheDocument()
  })

  it('Clés d’API : `api_keys:read` seul voit les clés, sans émettre ni révoquer', async () => {
    await i18n.changeLanguage('fr')
    show(<ApiKeysPage />, ['api_keys:read'])
    await loaded('Robot du catalogue')
    noButton('+ Nouvelle clé')
    noButton('Révoquer')
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('Clés d’API : `api_keys:write` montre émettre et révoquer', async () => {
    await i18n.changeLanguage('fr')
    show(<ApiKeysPage />, ['api_keys:read', 'api_keys:write'])
    expect(await screen.findByRole('button', { name: '+ Nouvelle clé' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Révoquer' })).toBeInTheDocument()
  })

  it('Secrets : `secrets:read` seul voit les secrets, sans créer, renommer, remplacer ni supprimer', async () => {
    await i18n.changeLanguage('fr')
    show(<SecretsPage />, ['secrets:read'])
    await loaded('jeton-boutique')
    noButton('+ Nouveau secret')
    noButton('Renommer')
    noButton('Remplacer')
    noButton('Supprimer')
  })

  it('Secrets : `secrets:write` montre les gestes', async () => {
    await i18n.changeLanguage('fr')
    show(<SecretsPage />, ['secrets:read', 'secrets:write'])
    expect(await screen.findByRole('button', { name: '+ Nouveau secret' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remplacer' })).toBeInTheDocument()
  })

  it('Profils agent : `agent_profiles:read` seul ne crée, ne duplique ni ne supprime', async () => {
    await i18n.changeLanguage('fr')
    show(<AgentProfilesPage />, ['agent_profiles:read'])
    await loaded('Lecteur')
    noButton('+ Nouveau profil agent')
    noButton('Dupliquer')
    noButton('Supprimer')
  })

  it('Profils agent : `agent_profiles:write` montre créer, dupliquer, supprimer', async () => {
    await i18n.changeLanguage('fr')
    show(<AgentProfilesPage />, ['agent_profiles:read', 'agent_profiles:write'])
    expect(await screen.findByRole('button', { name: '+ Nouveau profil agent' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Dupliquer' })).toBeInTheDocument()
  })

  it('Connecteurs OIDC : `oidc:read` seul voit les connecteurs et leurs correspondances, sans écrire', async () => {
    await i18n.changeLanguage('fr')
    show(<ConnectorsPage />, ['oidc:read', 'profiles:read'])
    await loaded('libraire')
    noButton('+ Nouveau connecteur')
    noButton('Supprimer')
    noButton('Enregistrer')
    noButton('+ Ajouter une correspondance')
  })

  it('Connecteurs OIDC : `oidc:write` sans être administrateur gère les correspondances, pas le connecteur', async () => {
    // Déclarer un connecteur, ses domaines, sa phrase et ses revendications décide qui se
    // connecte et où part le secret : réservé à l'administrateur, et dit à l'écran.
    await i18n.changeLanguage('fr')
    show(<ConnectorsPage />, ['oidc:read', 'oidc:write', 'profiles:read'])
    expect(await screen.findByRole('button', { name: '+ Ajouter une correspondance' })).toBeInTheDocument()
    // Retirer une correspondance, retirer le connecteur.
    expect(screen.getAllByRole('button', { name: 'Supprimer' })).toHaveLength(2)
    noButton('+ Nouveau connecteur')
    noButton('Enregistrer')
    expect(screen.getByText(/est réservé à un administrateur/)).toBeInTheDocument()
    expect(screen.getAllByText('Réservé à un administrateur.')).toHaveLength(3)
    expect(screen.getByLabelText("Domaines d'email attendus")).toHaveAttribute('readonly')
  })

  it('Connecteurs OIDC : l’administrateur déclare et règle le connecteur', async () => {
    await i18n.changeLanguage('fr')
    show(<ConnectorsPage />, ['oidc:read', 'oidc:write', 'profiles:read'], true)
    expect(await screen.findByRole('button', { name: '+ Nouveau connecteur' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Enregistrer' })).toHaveLength(3)
    expect(screen.queryByText('Réservé à un administrateur.')).toBeNull()
  })

  it('Connexions : `connections:read` seul voit forges et bases, sans ajouter, tester, partager ni supprimer', async () => {
    await i18n.changeLanguage('fr')
    show(<ForgesPage />, ['connections:read'])
    await loaded('Forge Acme')
    await loaded('Base Globex')
    noButton('+ Ajouter une forge')
    noButton('+ Ajouter une base')
    noButton('Tester')
    noButton('Partager')
    noButton('Supprimer')
  })

  it('Connexions : `connections:write` montre les gestes sur ses propres connexions', async () => {
    await i18n.changeLanguage('fr')
    show(<ForgesPage />, ['connections:read', 'connections:write'])
    expect(await screen.findByRole('button', { name: '+ Ajouter une forge' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Ajouter une base' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Tester' })).toHaveLength(2))
  })
})
