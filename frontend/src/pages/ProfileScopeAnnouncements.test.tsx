import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { stubSessionFetch } from '../sessionStub'
import { SignupConfigsSection } from './SignupConfigsSection'
import { SignupSettingsPage } from './SignupSettingsPage'
import { ProfilesPage } from './ProfilesPage'
import { SpaceTeamsSection } from './SpaceTeamsSection'
import { TeamsPage } from './TeamsPage'
import { UsersPage } from './UsersPage'

// Epic droits 55308e93 : l'écran annonce qu'un profil personnel ou d'équipe vaut sur tous
// les espaces, qu'un profil d'inscription écrit partout, et qu'un profil étend par type.

const READER = { id: 'p-read', name: 'Lecture', slug: 'lecture', capabilities: ['cartographie:read'], space_writes: [], kind_rights: {}, is_admin: false }
const WRITER = {
  id: 'p-write', name: 'Rédaction', slug: 'redaction',
  capabilities: ['cartographie:read', 'cartographie:write'], space_writes: ['cartographie:write'], kind_rights: {}, is_admin: false,
}
// « Lecture » + un droit de création sur un seul type : étend par type.
const EXTENDER = {
  ...READER, id: 'p-ext', name: 'Lecture élargie', slug: 'lecture-elargie',
  kind_rights: { 'cartographie-objet:application': ['view', 'create'] },
}
// Même réglage, mais la capacité d'écriture est cochée : rien n'est étendu.
const COVERED = { ...WRITER, id: 'p-cov', name: 'Rédaction réglée', slug: 'redaction-reglee', kind_rights: { 'cartographie-objet:application': ['view', 'update'] } }

const GENRES = {
  genres: [
    {
      genre: 'cartographie-objet',
      actions: ['view', 'create', 'update', 'delete'],
      typed: true,
      fallback: { view: 'cartographie:read', create: 'cartographie:write', update: 'cartographie:write', delete: 'cartographie:write' },
      kinds: [{ kind: 'cartographie-objet:application', label: 'Application', spaces: ['s'] }],
    },
  ],
}

function stub(routes: Record<string, unknown>) {
  stubSessionFetch(
    'fetch',
    vi.fn((path: string) =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(routes[path] ?? {})) }),
    ),
  )
}

function wrap(ui: React.ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('annonces de portée des profils', () => {
  it('page Équipes : le profil de l’équipe est annoncé « sur tous les espaces »', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/teams': { teams: [{ id: 't1', name: 'librairie', slug: 'librairie', origin: 'manual', profile_id: 'p-read', profile_name: 'Lecture' }] },
      '/api/profiles': { profiles: [READER], catalog: [] },
    })
    wrap(<TeamsPage />)
    expect(await screen.findByText(/vaut sur tous les espaces, pas seulement/)).toBeInTheDocument()
    expect(await screen.findByTitle('Vaut sur tous les espaces')).toBeInTheDocument()
  })

  it('page Équipes en anglais', async () => {
    await i18n.changeLanguage('en')
    stub({ '/api/teams': { teams: [] }, '/api/profiles': { profiles: [], catalog: [] } })
    wrap(<TeamsPage />)
    expect(await screen.findByText(/applies in every space, not only/)).toBeInTheDocument()
    await i18n.changeLanguage('fr')
  })

  it('page Utilisateurs : le profil personnel est annoncé « dans tous les espaces »', async () => {
    await i18n.changeLanguage('fr')
    stub({ '/api/profiles': { profiles: [READER], catalog: [] }, '/api/teams': { teams: [] }, '/api/users': { users: [], total: 0 } })
    wrap(<UsersPage />)
    expect(await screen.findByText(/Le profil personnel vaut dans tous les espaces/)).toBeInTheDocument()
  })

  it('Inscriptions : un « Profil attribué » qui écrit dans les espaces avertit, un profil en lecture non', async () => {
    await i18n.changeLanguage('fr')
    const settings = (profile_id: string | null) => ({
      signup_enabled: true, profile_id, reset_enabled: false, link_minutes: 60,
      public_url: '', public_url_configured: '', public_url_effective: 'https://example.org', public_url_source: 'config',
      profiles: [
        { id: 'p-read', name: 'Lecture', space_writes: [] },
        { id: 'p-write', name: 'Rédaction', space_writes: ['cartographie:write'] },
      ],
      offered: { signup: true, reset: false, suspended: null },
    })
    stub({ '/api/signup/settings': settings('p-write'), '/api/signup/configs': { configs: [], teams: [], profiles: [] } })
    wrap(<SignupSettingsPage />)
    expect(await screen.findByText(/s’applique sur tous les espaces, en plus de l’équipe/)).toBeInTheDocument()
    expect(await screen.findByText(/écrit dans les espaces \(cartographie:write\)/)).toBeInTheDocument()
  })

  it('Inscriptions : un profil en lecture ne déclenche pas l’avertissement', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/signup/settings': {
        signup_enabled: true, profile_id: 'p-read', reset_enabled: false, link_minutes: 60,
        public_url: '', public_url_configured: '', public_url_effective: 'https://example.org', public_url_source: 'config',
        profiles: [{ id: 'p-read', name: 'Lecture', space_writes: [] }],
        offered: { signup: true, reset: false, suspended: null },
      },
      '/api/signup/configs': { configs: [], teams: [], profiles: [] },
    })
    wrap(<SignupSettingsPage />)
    expect(await screen.findByText(/s’applique sur tous les espaces, en plus de l’équipe/)).toBeInTheDocument()
    expect(screen.queryByText(/écrit dans les espaces/)).not.toBeInTheDocument()
  })

  it('Arrivée par domaine : le profil sans équipe est annoncé et avertit s’il écrit ; l’équipe est annoncée', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/signup/configs': {
        configs: [
          { id: 'c1', domains: ['example.com'], team_id: null, team_name: null, profile_id: 'p-write', profile_name: 'Rédaction', spaces: [] },
          { id: 'c2', domains: ['example.org'], team_id: 't1', team_name: 'Équipe', profile_id: null, profile_name: null, spaces: [] },
        ],
        teams: [{ id: 't1', name: 'Équipe', spaces: [] }],
        profiles: [{ id: 'p-write', name: 'Rédaction', space_writes: ['cartographie:write'] }],
      },
    })
    wrap(<SignupConfigsSection readOnly={false} />)
    expect(await screen.findByText(/écrit dans les espaces \(cartographie:write\)/)).toBeInTheDocument()
    expect(screen.getAllByText(/s’applique sur tous les espaces, en plus de l’équipe/)).toHaveLength(1)
    expect(screen.getByText(/vaut sur tous les espaces, pas seulement/)).toBeInTheDocument()
  })

  it('Rattachement : l’équipe dont le profil propre écrit déjà, rattachée en lecture, est annoncée', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/spaces/s1/teams': { teams: [{ team_id: 't1', team_name: 'Librairie', profile_id: 'p-read', profile_name: 'Lecture' }] },
      '/api/teams': { teams: [{ id: 't1', name: 'Librairie', profile_id: 'p-write' }] },
      '/api/profiles': { profiles: [READER, WRITER], catalog: [] },
    })
    wrap(<SpaceTeamsSection spaceId="s1" canManage />)
    expect(await screen.findByText(/Écrit aussi, sur tous les espaces, par le profil de l’équipe \(Rédaction\) : cartographie:write/)).toBeInTheDocument()
    expect(screen.getByText(/profil personnel de chaque membre valent aussi sur cet espace/)).toBeInTheDocument()
  })

  it('Rattachement : rien d’annoncé quand le profil propre de l’équipe ne donne pas plus', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/spaces/s1/teams': { teams: [{ team_id: 't1', team_name: 'Librairie', profile_id: 'p-write', profile_name: 'Rédaction' }] },
      '/api/teams': { teams: [{ id: 't1', name: 'Librairie', profile_id: 'p-write' }] },
      '/api/profiles': { profiles: [READER, WRITER], catalog: [] },
    })
    wrap(<SpaceTeamsSection spaceId="s1" canManage />)
    await screen.findByText('Rédaction', { selector: 'td' })
    await waitFor(() => expect(screen.queryByText(/Écrit aussi/)).not.toBeInTheDocument())
  })

  it('Profils : « Lecture » avec application = [view, create] porte « étend par type : application »', async () => {
    await i18n.changeLanguage('fr')
    stub({
      '/api/profiles': { profiles: [EXTENDER, COVERED, READER], catalog: [] },
      '/api/profiles/kinds': GENRES,
    })
    wrap(<ProfilesPage />)
    expect(await screen.findByText('étend par type : application')).toBeInTheDocument()
    // Un seul profil porte la marque : celui dont la capacité d'écriture est cochée ne l'a pas.
    expect(screen.getAllByText(/étend par type/)).toHaveLength(1)
  })
})
