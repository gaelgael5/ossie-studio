import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { SignupConfigsSection } from './SignupConfigsSection'

// Ticket 572f1c2e (epic 0b93ce3a) : configurations d'inscription sur la page Inscriptions.

const READERS = { id: 't1', name: 'Équipe Lecteurs', spaces: [{ space_id: 's1', space: 'Espace X', profile: 'Lecteur' }] }
const GUEST = { id: 'p1', name: 'Invité' }
const TEAM_CONFIG = {
  id: 'c1',
  domains: ['exemple.fr'],
  team_id: 't1',
  team_name: 'Équipe Lecteurs',
  profile_id: null,
  profile_name: null,
  spaces: READERS.spaces,
}

type Sent = { configs: { domains: string[]; team_id: string | null; profile_id: string | null }[] }

function setup({
  configs = [] as object[],
  readOnly = false,
  refuse = null as null | { error: string; error_args: object },
} = {}) {
  const puts: Sent[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((_path: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as Sent
        puts.push(sent)
        if (refuse) return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(refuse)) })
        const saved = sent.configs.map((c, i) => ({
          id: `n${i}`,
          ...c,
          team_name: c.team_id ? READERS.name : null,
          profile_name: c.profile_id ? GUEST.name : null,
          spaces: c.team_id ? READERS.spaces : [],
        }))
        const body = { configs: saved, teams: [READERS], profiles: [GUEST] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }
      const body = { configs, teams: [READERS], profiles: [GUEST] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SignupConfigsSection readOnly={readOnly} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Configurations d’inscription', () => {
  it('ajoute une configuration à domaines et équipe, montre ce que donne l’équipe et enregistre', async () => {
    const puts = setup()
    const user = userEvent.setup()
    expect(await screen.findByText(/Aucune configuration : aucune restriction/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une configuration' }))
    const save = screen.getByRole('button', { name: 'Enregistrer les configurations' })
    // Ni équipe ni profil : permis (Gael, 05/12/2026), la page dit ce que ça donne.
    expect(save).toBeEnabled()
    expect(screen.getByText('Sans équipe : le nouveau compte ne voit rien tant qu’on ne lui donne pas accès.')).toBeInTheDocument()
    expect(screen.getByText(/Aucun domaine : tous ceux/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Domaines'), 'Exemple.fr, filiale.fr')
    await user.selectOptions(screen.getByLabelText('Équipe d’arrivée (facultatif)'), 't1')
    expect(screen.getByText('Donne : Espace X (Lecteur)')).toBeInTheDocument()
    // Avec une équipe, pas de profil à choisir.
    expect(screen.queryByLabelText('Profil appliqué (facultatif)')).not.toBeInTheDocument()
    await user.click(save)
    await waitFor(() =>
      expect(puts).toEqual([{ configs: [{ domains: ['Exemple.fr', 'filiale.fr'], team_id: 't1', profile_id: null }] }]),
    )
    expect(await screen.findByText('Configurations enregistrées.')).toBeInTheDocument()
    // Seulement des configurations à domaine : la page dit que les autres sont refusés.
    expect(screen.getByText(/seuls les domaines listés peuvent arriver/)).toBeInTheDocument()
  })

  it('sans équipe, un profil : configuration sans domaine pour tous les autres', async () => {
    const puts = setup({ configs: [TEAM_CONFIG] })
    const user = userEvent.setup()
    expect(await screen.findByText(/seuls les domaines listés/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une configuration' }))
    const [, second] = screen.getAllByTestId('signup-config')
    const profile = second.querySelector('select[id^="signup-config-profile"]') as HTMLSelectElement
    await user.selectOptions(profile, 'p1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0].configs[1]).toEqual({ domains: [], team_id: null, profile_id: 'p1' })
    expect(await screen.findByText('Configurations enregistrées.')).toBeInTheDocument()
    expect(screen.queryByText(/seuls les domaines listés/)).not.toBeInTheDocument()
  })

  it('sans équipe ni profil : enregistrée telle quelle, l’arrivant ne voit rien', async () => {
    const puts = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    await user.type(screen.getByLabelText('Domaines'), 'exemple.fr')
    // Choisir un profil retire l'avertissement : le profil donne alors ses accès.
    await user.selectOptions(screen.getByLabelText('Profil appliqué (facultatif)'), 'p1')
    expect(screen.queryByText('Sans équipe : le nouveau compte ne voit rien tant qu’on ne lui donne pas accès.')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Profil appliqué (facultatif)'), '')
    expect(screen.getByText('Sans équipe : le nouveau compte ne voit rien tant qu’on ne lui donne pas accès.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    await waitFor(() =>
      expect(puts).toEqual([{ configs: [{ domains: ['exemple.fr'], team_id: null, profile_id: null }] }]),
    )
  })

  it('le profil choisi avant de prendre une équipe n’est pas envoyé', async () => {
    const puts = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    await user.selectOptions(screen.getByLabelText('Profil appliqué (facultatif)'), 'p1')
    await user.selectOptions(screen.getByLabelText('Équipe d’arrivée (facultatif)'), 't1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    await waitFor(() => expect(puts[0]?.configs[0]).toEqual({ domains: [], team_id: 't1', profile_id: null }))
  })

  it('retire une configuration puis annule', async () => {
    setup({ configs: [TEAM_CONFIG] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer la configuration exemple.fr' }))
    expect(screen.queryByTestId('signup-config')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.getByTestId('signup-config')).toBeInTheDocument()
  })

  it('affiche le refus du serveur, traduit, avec la valeur fautive', async () => {
    setup({ configs: [TEAM_CONFIG], refuse: { error: 'signup_config_domain_duplicate', error_args: { domain: 'exemple.fr' } } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    const [, second] = screen.getAllByTestId('signup-config')
    await user.type(second.querySelector('input') as HTMLInputElement, 'exemple.fr')
    await user.selectOptions(second.querySelector('select') as HTMLSelectElement, 't1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    expect(await screen.findByText(/« exemple.fr » figure dans deux configurations/)).toBeInTheDocument()
  })

  // Ticket ffdb14e7 : le serveur refuse une équipe qui porte le profil administrateur.
  it('équipe au profil administrateur : affiche le refus du serveur, qui la nomme', async () => {
    setup({ refuse: { error: 'signup_config_team_admin', error_args: { team: 'Direction' } } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
    await user.selectOptions(screen.getByLabelText('Équipe d’arrivée (facultatif)'), 't1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    expect(await screen.findByText(/L’équipe « Direction » porte le profil administrateur/)).toBeInTheDocument()
    expect(screen.queryByText('Configurations enregistrées.')).not.toBeInTheDocument()
  })

  // Ticket A2-bis (epic 0dcc66bc) : retirer une configuration peut être refusé à un
  // non-administrateur ; l'écran dit pourquoi et renvoie à un administrateur.
  it('retrait refusé au-delà de ses droits : affiche le texte de la page Inscriptions', async () => {
    setup({ configs: [TEAM_CONFIG], refuse: { error: 'grant_exceeds_own_rights', error_args: {} } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer la configuration exemple.fr' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
    expect(await screen.findByText(/Sur la page Inscriptions, la règle vaut aussi pour ce que recevront les nouveaux comptes/)).toBeInTheDocument()
    expect(screen.getByText(/Demandez à un administrateur de faire ce changement/)).toBeInTheDocument()
    expect(screen.queryByText('Configurations enregistrées.')).not.toBeInTheDocument()
  })

  it('sans droit de modifier : lecture seule', async () => {
    setup({ configs: [TEAM_CONFIG], readOnly: true })
    expect(await screen.findByDisplayValue('exemple.fr')).toBeDisabled()
    expect(screen.queryByRole('button', { name: '+ Ajouter une configuration' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer les configurations' })).not.toBeInTheDocument()
  })

  // Ticket C14 (epic 0dcc66bc) : une relecture (retour sur la fenêtre) rafraîchit les équipes
  // proposées sans effacer la saisie non enregistrée.
  describe('relecture pendant la saisie', () => {
    function mount(state: { configs: object[]; teams: object[]; fail?: boolean }) {
      vi.stubGlobal(
        'fetch',
        vi.fn(() => {
          if (state.fail) {
            return Promise.resolve({ ok: false, status: 500, text: () => Promise.resolve(JSON.stringify({ error: 'internal_error' })) })
          }
          const body = { configs: state.configs, teams: state.teams, profiles: [] }
          return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
        }),
      )
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      render(
        <QueryClientProvider client={client}>
          <SignupConfigsSection readOnly={false} />
        </QueryClientProvider>,
      )
      return client
    }
    const CONFIG = { id: 'c1', domains: ['example.com'], team_id: null, profile_id: null, spaces: [] }
    const SUPPORT = { id: 't1', name: 'support', spaces: [] }
    const NEWCOMERS = { id: 't2', name: 'arrivants', spaces: [] }
    const domains = (i: number) => (document.getElementById(`signup-config-domains-${i}`) as HTMLInputElement).value

    it('une équipe créée ailleurs apparaît, la saisie reste', async () => {
      const state = { configs: [CONFIG], teams: [SUPPORT] }
      const client = mount(state)
      fireEvent.change(await screen.findByDisplayValue('example.com'), { target: { value: 'example.com, example.org' } })
      state.teams = [SUPPORT, NEWCOMERS]
      await client.invalidateQueries({ queryKey: ['signup-configs'] })
      await waitFor(() => expect(screen.getAllByRole('option').some((o) => o.textContent === 'arrivants')).toBe(true))
      expect(domains(0)).toBe('example.com, example.org')
    })

    it('une configuration ajoutée et non enregistrée survit à la relecture', async () => {
      const state = { configs: [] as object[], teams: [SUPPORT] }
      const client = mount(state)
      fireEvent.click(await screen.findByRole('button', { name: '+ Ajouter une configuration' }))
      fireEvent.change(document.getElementById('signup-config-domains-0') as HTMLInputElement, { target: { value: 'example.net' } })
      state.teams = [SUPPORT, NEWCOMERS]
      await client.invalidateQueries({ queryKey: ['signup-configs'] })
      await waitFor(() => expect(screen.getAllByRole('option').some((o) => o.textContent === 'arrivants')).toBe(true))
      expect(screen.getAllByTestId('signup-config')).toHaveLength(1)
      expect(domains(0)).toBe('example.net')
    })

    it('sans saisie en cours, une configuration enregistrée ailleurs s’affiche', async () => {
      const state = { configs: [CONFIG], teams: [SUPPORT] }
      const client = mount(state)
      await screen.findByDisplayValue('example.com')
      state.configs = [{ ...CONFIG, domains: ['example.org'] }]
      await client.invalidateQueries({ queryKey: ['signup-configs'] })
      expect(await screen.findByDisplayValue('example.org')).toBeInTheDocument()
    })

    it('après « Enregistrer », le champ montre la valeur rangée par le serveur', async () => {
      let configs: object[] = [CONFIG]
      vi.stubGlobal(
        'fetch',
        vi.fn((_path: string, init?: RequestInit) => {
          if (init?.method === 'PUT') {
            const sent = JSON.parse(String(init.body)) as Sent
            configs = sent.configs.map((c, i) => ({ id: `n${i}`, ...c, domains: c.domains.map((d) => d.replace('@', '').toLowerCase()), spaces: [] }))
          }
          const body = { configs, teams: [SUPPORT], profiles: [] }
          return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
        }),
      )
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <SignupConfigsSection readOnly={false} />
        </QueryClientProvider>,
      )
      fireEvent.change(await screen.findByDisplayValue('example.com'), { target: { value: '@Example.ORG' } })
      fireEvent.click(screen.getByRole('button', { name: 'Enregistrer les configurations' }))
      expect(await screen.findByDisplayValue('example.org')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Enregistrer les configurations' })).toBeDisabled()
    })

    it('une relecture en erreur garde la saisie', async () => {
      const state = { configs: [CONFIG], teams: [SUPPORT], fail: false }
      const client = mount(state)
      fireEvent.change(await screen.findByDisplayValue('example.com'), { target: { value: 'example.com, example.org' } })
      state.fail = true
      await client.invalidateQueries({ queryKey: ['signup-configs'] })
      expect(domains(0)).toBe('example.com, example.org')
    })
  })
})
