import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { DomainRulesSection } from './DomainRulesSection'

// Ticket 462a6bf1 (epic 0b93ce3a) : règles « domaine → équipe » sur la page Inscriptions.

const READERS = { id: 't1', name: 'Équipe Lecteurs', spaces: [{ space_id: 's1', space: 'Espace X', profile: 'Lecteur' }] }
const EMPTY_TEAM = { id: 't2', name: 'Équipe vide', spaces: [] }

function setup({
  rules = [] as object[],
  readOnly = false,
  allowed = [] as string[],
  refuse = null as null | { error: string; error_args: object },
} = {}) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((_path: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { rules: { domain: string; team_id: string }[] }
        puts.push(sent)
        if (refuse) return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(refuse)) })
        const saved = sent.rules.map((r) => ({ ...r, team_name: 'Équipe Lecteurs', spaces: READERS.spaces }))
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ rules: saved, teams: [READERS, EMPTY_TEAM] })) })
      }
      const body = { rules, teams: [READERS, EMPTY_TEAM] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DomainRulesSection readOnly={readOnly} allowedDomains={allowed} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Arrivée des nouveaux comptes', () => {
  it('ajoute une règle, montre ce que donne l’équipe et enregistre la liste', async () => {
    const puts = setup()
    const user = userEvent.setup()
    expect(await screen.findByText(/Aucune règle/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '+ Ajouter une règle' }))
    const save = screen.getByRole('button', { name: 'Enregistrer les règles' })
    await user.type(screen.getByLabelText('Domaine'), 'exemple.fr')
    // Domaine sans équipe : pas d'envoi possible.
    expect(save).toBeDisabled()
    expect(screen.getByText('Chaque règle a besoin d’un domaine et d’une équipe.')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Équipe'), 't1')
    expect(screen.getByText('Donne : Espace X (Lecteur)')).toBeInTheDocument()
    await user.click(save)
    await waitFor(() => expect(puts).toEqual([{ rules: [{ domain: 'exemple.fr', team_id: 't1' }] }]))
    expect(await screen.findByText('Règles enregistrées.')).toBeInTheDocument()
  })

  it('équipe sans espace et domaine hors des domaines permis : la section le signale', async () => {
    setup({ rules: [{ domain: 'autre.fr', team_id: 't2', team_name: 'Équipe vide', spaces: [] }], allowed: ['exemple.fr'] })
    expect(await screen.findByText('Cette équipe n’a accès à aucun espace.')).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('autre.fr n’est pas dans les domaines permis')
  })

  it('retire une règle', async () => {
    const puts = setup({ rules: [{ domain: 'exemple.fr', team_id: 't1', team_name: 'Équipe Lecteurs', spaces: READERS.spaces }] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Retirer la règle exemple.fr' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les règles' }))
    await waitFor(() => expect(puts).toEqual([{ rules: [] }]))
  })

  it('refus du serveur : message traduit avec la valeur fautive', async () => {
    setup({ refuse: { error: 'signup_rule_domain_duplicate', error_args: { domain: 'exemple.fr' } } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une règle' }))
    await user.type(screen.getByLabelText('Domaine'), 'exemple.fr')
    await user.selectOptions(screen.getByLabelText('Équipe'), 't1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les règles' }))
    expect(await screen.findByText('Domaine en double dans les règles : « exemple.fr ».')).toBeInTheDocument()
  })

  it('sans settings:write : lecture seule', async () => {
    setup({ readOnly: true, rules: [{ domain: 'exemple.fr', team_id: 't1', team_name: 'Équipe Lecteurs', spaces: READERS.spaces }] })
    expect(await screen.findByDisplayValue('exemple.fr')).toBeDisabled()
    expect(screen.getByLabelText('Équipe')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Enregistrer les règles' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Retirer/ })).not.toBeInTheDocument()
  })
})
