import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../../i18n'
import { CompanionPersonalizationPage } from '../../pages/CompanionPersonalizationPage'
import { publicSkillIds, sameSkillIds } from './SkillsSection'

// Ticket e79a0079 : section « Skills » de la page « Personnalisation du compagnon » —
// cocher les skills publiques, proposer une skill à l'administrateur, suivre ses
// propositions (en attente, validée, refusée) et reprendre une proposition refusée.

const ME = '/api/me/companion-personalization'
const MINE = '/api/me/companion-skill-proposals'
const NAME = /^[a-z0-9]+(-[a-z0-9]+)*$/

type Choice = { id: string; name: string; description: string }
type Proposal = {
  id: string
  name: string
  description: string
  instructions: string
  status: 'pending' | 'validated' | 'refused'
  refusal_reason: string
  updated_at: string
}
type Body = { skill_ids?: string[]; name?: string; description?: string; instructions?: string } & Record<string, unknown>
type Call = { path: string; method: string; body?: Body }
type Server = { skills: Choice[]; skill_ids: string[]; proposals: Proposal[]; max: number }

const REVUE: Choice = { id: 's1', name: 'revue', description: 'Relit un contrat.' }
const AUDIT: Choice = { id: 's2', name: 'audit', description: 'Audite un domaine.' }

function proposal(patch: Partial<Proposal> = {}): Proposal {
  return {
    id: 'p1',
    name: 'resume',
    description: 'Résume un document.',
    instructions: '# Résumé\n\nRésume en cinq lignes.',
    status: 'pending',
    refusal_reason: '',
    updated_at: '2026-12-04T09:00:00+00:00',
    ...patch,
  }
}

function reply(status: number, out?: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(out === undefined ? '' : JSON.stringify(out)) })
}

function refusal(status: number, error: string, args: Record<string, unknown> = {}) {
  return reply(status, { error, error_args: args })
}

/** Un faux serveur qui tient mes skills cochées et mes propositions, comme le vrai : une
 *  skill qui n'est pas publique ne se coche pas ; une proposition sans nom, sans
 *  description ou sans instructions est refusée, comme un nom déjà pris au catalogue. */
function fakeServer(initial: Partial<Server> = {}) {
  const server: Server = { skills: [AUDIT, REVUE], skill_ids: [], proposals: [], max: 20, ...initial }
  const calls: Call[] = []
  const payload = () => ({
    role_id: null,
    personal_instructions: '',
    roles: [],
    limits: { personal_instructions: 5000 },
    skill_ids: server.skill_ids.filter((id) => server.skills.some((s) => s.id === id)),
    skills: server.skills,
  })
  const invalid = (body?: Body) => {
    const fields = [
      ...(!body?.name?.trim() ? ['companion_skill_name_required'] : NAME.test(body.name) ? [] : ['companion_skill_name_invalid']),
      ...(body?.description?.trim() ? [] : ['companion_skill_description_required']),
      ...(body?.instructions?.trim() ? [] : ['companion_skill_instructions_required']),
    ]
    if (fields.length > 0) return refusal(400, 'invalid_request', { fields })
    if (server.skills.some((s) => s.name === body?.name)) return refusal(409, 'companion_skill_name_taken', { name: body?.name })
    return undefined
  }
  const handle = (path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const body = init?.body ? (JSON.parse(String(init.body)) as Body) : undefined
    calls.push({ path, method, body })
    if (path === ME) {
      if (method === 'GET') return reply(200, payload())
      if (body?.skill_ids) {
        if (body.skill_ids.some((id) => !server.skills.some((s) => s.id === id))) return refusal(409, 'companion_skill_not_found')
        server.skill_ids = [...new Set(body.skill_ids)]
      }
      return reply(200, payload())
    }
    if (!path.startsWith(MINE)) return reply(200, {})
    const limits = { name: 64, description: 1024, instructions: 20000, proposals: server.max }
    if (path === MINE && method === 'GET') return reply(200, { proposals: server.proposals, limits })
    if (path === MINE) {
      const open = server.proposals.filter((p) => p.status !== 'validated').length
      if (open >= server.max) return refusal(409, 'companion_skill_proposals_limit', { max: server.max })
      const refused = invalid(body)
      if (refused) return refused
      const created = proposal({ ...(body as Partial<Proposal>), id: `p${server.proposals.length + 1}`, status: 'pending' })
      server.proposals = [...server.proposals, created]
      return reply(201, created)
    }
    const id = path.slice(MINE.length + 1)
    const found = server.proposals.find((p) => p.id === id)
    if (!found) return refusal(404, 'companion_skill_not_found')
    if (found.status === 'validated') return refusal(409, 'companion_skill_already_public')
    if (method === 'DELETE') {
      server.proposals = server.proposals.filter((p) => p.id !== id)
      return reply(204)
    }
    const refused = invalid(body)
    if (refused) return refused
    const saved: Proposal = { ...found, ...(body as Partial<Proposal>), status: 'pending', refusal_reason: '' }
    server.proposals = server.proposals.map((p) => (p.id === id ? saved : p))
    return reply(200, saved)
  }
  return { server, calls, handle }
}

function setup(initial: Partial<Server> = {}) {
  const fake = fakeServer(initial)
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => fake.handle(path, init)),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionPersonalizationPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fake
}

const writes = (calls: Call[], prefix: string) =>
  calls.filter((c) => c.path.startsWith(prefix) && c.method !== 'GET').map(({ path, method, body }) => ({ path, method, body }))

const section = () => screen.findByRole('region', { name: 'Skills' })
const mine = () => screen.findByRole('group', { name: 'Mes propositions' })
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })
const SAVED = /^Personnalisation enregistrée\./

async function fill(user: ReturnType<typeof userEvent.setup>, name: string, description: string, instructions: string) {
  const dialog = await screen.findByRole('dialog')
  for (const [label, text] of [
    ['Nom', name],
    ['Description', description],
    ['Instructions', instructions],
  ]) {
    const field = within(dialog).getByLabelText(label)
    await user.clear(field)
    if (text) await user.type(field, text)
  }
  return dialog
}

afterEach(() => vi.unstubAllGlobals())

describe('Skills cochées', () => {
  it('le catalogue des skills publiques : nom et description, cochées ou non', async () => {
    setup({ skill_ids: ['s1'] })
    const skills = await section()
    expect(await within(skills).findByRole('checkbox', { name: 'revue — Relit un contrat.' })).toBeChecked()
    expect(within(skills).getByRole('checkbox', { name: 'audit — Audite un domaine.' })).not.toBeChecked()
    expect(within(skills).getAllByRole('checkbox')).toHaveLength(2)
    expect(saveButton()).toBeDisabled()
  })

  it('cocher une skill : enregistrée par « Enregistrer », seule la liste des skills part', async () => {
    const { calls, server } = setup({ skill_ids: ['s1'] })
    const user = userEvent.setup()
    const skills = await section()

    await user.click(await within(skills).findByRole('checkbox', { name: /^audit/ }))
    // Rien n'est enregistré avant « Enregistrer ».
    expect(writes(calls, ME)).toEqual([])
    expect(saveButton()).toBeEnabled()
    await user.click(saveButton())

    expect(await screen.findByText(SAVED)).toBeInTheDocument()
    // La liste complète des skills cochées, et rien d'autre : ni rôle, ni consignes.
    expect(writes(calls, ME)).toEqual([{ path: ME, method: 'PATCH', body: { skill_ids: ['s1', 's2'] } }])
    expect(server.skill_ids).toEqual(['s1', 's2'])
    expect(within(skills).getByRole('checkbox', { name: /^audit/ })).toBeChecked()
    expect(saveButton()).toBeDisabled()
  })

  it('décocher une skill : enregistré de même ; tout décocher envoie une liste vide', async () => {
    const { calls, server } = setup({ skill_ids: ['s1'] })
    const user = userEvent.setup()
    const skills = await section()

    await user.click(await within(skills).findByRole('checkbox', { name: /^revue/ }))
    await user.click(saveButton())

    expect(await screen.findByText(SAVED)).toBeInTheDocument()
    expect(writes(calls, ME)).toEqual([{ path: ME, method: 'PATCH', body: { skill_ids: [] } }])
    expect(server.skill_ids).toEqual([])
    expect(within(skills).getByRole('checkbox', { name: /^revue/ })).not.toBeChecked()
  })

  it('cocher puis décocher la même skill : rien à enregistrer', async () => {
    const { calls } = setup({ skill_ids: ['s1'] })
    const user = userEvent.setup()
    const skills = await section()
    await user.click(await within(skills).findByRole('checkbox', { name: /^audit/ }))
    expect(saveButton()).toBeEnabled()
    await user.click(within(skills).getByRole('checkbox', { name: /^audit/ }))
    expect(saveButton()).toBeDisabled()
    expect(writes(calls, ME)).toEqual([])
  })

  it('changer ses consignes ne renvoie pas les skills', async () => {
    const { calls } = setup({ skill_ids: ['s1'] })
    const user = userEvent.setup()
    await section()
    await user.type(screen.getByLabelText('Consignes personnelles'), 'Tutoie-moi.')
    await user.click(saveButton())
    expect(await screen.findByText(SAVED)).toBeInTheDocument()
    expect(writes(calls, ME)).toEqual([{ path: ME, method: 'PATCH', body: { personal_instructions: 'Tutoie-moi.' } }])
  })

  it('aucune skill publique : la section le dit, et l’on peut toujours en proposer une', async () => {
    setup({ skills: [] })
    const skills = await section()
    expect(await within(skills).findByText('Aucune skill publique n’est proposée pour l’instant.')).toBeInTheDocument()
    expect(within(skills).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(skills).getByRole('button', { name: 'Proposer une skill' })).toBeInTheDocument()
  })

  it('skill retirée du catalogue pendant que la page est ouverte : refus dit, elle disparaît, le reste est gardé', async () => {
    const { calls, server } = setup({ skill_ids: [] })
    const user = userEvent.setup()
    const skills = await section()
    await user.click(await within(skills).findByRole('checkbox', { name: /^audit/ }))
    await user.click(within(skills).getByRole('checkbox', { name: /^revue/ }))
    // Un administrateur retire « audit » du catalogue.
    server.skills = [REVUE]

    await user.click(saveButton())

    expect(await screen.findByText('Cette skill n’existe plus ou n’est plus au catalogue.')).toBeInTheDocument()
    expect(server.skill_ids).toEqual([])
    // Le catalogue est relu : la skill retirée n'est plus proposée ; l'autre reste cochée.
    await waitFor(() => expect(within(skills).queryByRole('checkbox', { name: /^audit/ })).not.toBeInTheDocument())
    expect(within(skills).getByRole('checkbox', { name: /^revue/ })).toBeChecked()

    await user.click(saveButton())
    expect(await screen.findByText(SAVED)).toBeInTheDocument()
    expect(writes(calls, ME).map((w) => w.body)).toEqual([{ skill_ids: ['s2', 's1'] }, { skill_ids: ['s1'] }])
    expect(server.skill_ids).toEqual(['s1'])
  })

  it('une skill cochée qui n’est plus au catalogue n’est ni montrée ni renvoyée', () => {
    const data = { role_id: null, personal_instructions: '', roles: [], limits: { personal_instructions: 1 }, skill_ids: [], skills: [REVUE] }
    expect(publicSkillIds(data, ['s1', 'retiree'])).toEqual(['s1'])
    expect(publicSkillIds(data, [])).toEqual([])
    // L'ordre ne compte pas : ce sont les mêmes choix.
    expect(sameSkillIds(['s1', 's2'], ['s2', 's1'])).toBe(true)
    expect(sameSkillIds(['s1'], ['s1', 's2'])).toBe(false)
    expect(sameSkillIds(['s1'], ['s2'])).toBe(false)
    expect(sameSkillIds([], [])).toBe(true)
  })
})

describe('Mes propositions de skills', () => {
  it('chaque état est visible : en attente, refusée avec son motif, validée', async () => {
    setup({
      proposals: [
        proposal(),
        proposal({ id: 'p2', name: 'refusee', status: 'refused', refusal_reason: 'Trop vague.' }),
        proposal({ id: 'p3', name: 'sans-motif', status: 'refused' }),
        proposal({ id: 'p4', name: 'validee', status: 'validated' }),
      ],
    })
    const group = await mine()
    const items = await within(group).findAllByRole('listitem')
    expect(items).toHaveLength(4)
    const [pending, refused, noReason, validated] = items

    expect(within(pending).getByText('resume')).toBeInTheDocument()
    expect(within(pending).getByText('Résume un document.')).toBeInTheDocument()
    expect(within(pending).getByText('En attente de validation')).toBeInTheDocument()
    expect(within(pending).getByRole('button', { name: 'Modifier' })).toBeInTheDocument()
    expect(within(pending).getByRole('button', { name: 'Retirer' })).toBeInTheDocument()

    expect(within(refused).getByText('Validation refusée')).toBeInTheDocument()
    expect(within(refused).getByText('Motif du refus : Trop vague.')).toBeInTheDocument()
    expect(within(refused).getByRole('button', { name: 'Reprendre' })).toBeInTheDocument()
    expect(within(noReason).getByText('Refusée sans motif indiqué.')).toBeInTheDocument()

    // Validée : elle est au catalogue ; son auteur ne la modifie plus ni ne la retire.
    expect(within(validated).getByText(/^Validée : elle est au catalogue\./)).toBeInTheDocument()
    expect(within(validated).queryByText('En attente de validation')).not.toBeInTheDocument()
    expect(within(validated).queryByRole('button')).not.toBeInTheDocument()
  })

  it('aucune proposition : la section le dit', async () => {
    setup()
    expect(await within(await mine()).findByText('Vous n’avez proposé aucune skill.')).toBeInTheDocument()
  })

  it('proposer une skill : envoyée tout de suite, en attente, et cochable par personne', async () => {
    const { calls, server } = setup()
    const user = userEvent.setup()
    const group = await mine()

    await user.click(within(group).getByRole('button', { name: 'Proposer une skill' }))
    const dialog = await fill(user, 'resume', 'Résume un document.', 'Résume en cinq lignes.')
    expect(dialog).toHaveAccessibleName('Proposer une skill')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))

    expect(await screen.findByText('Skill « resume » proposée : elle attend la validation d’un administrateur.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(writes(calls, MINE)).toEqual([
      { path: MINE, method: 'POST', body: { name: 'resume', description: 'Résume un document.', instructions: 'Résume en cinq lignes.' } },
    ])
    const item = await within(group).findByRole('listitem')
    expect(within(item).getByText('En attente de validation')).toBeInTheDocument()
    // Sans passer par « Enregistrer » : la page n'a rien à enregistrer, et rien n'est coché.
    expect(saveButton()).toBeDisabled()
    expect(writes(calls, ME)).toEqual([])
    expect(screen.queryByRole('checkbox', { name: /^resume/ })).not.toBeInTheDocument()
    expect(server.skill_ids).toEqual([])
  })

  it('une skill sans nom ou sans description est refusée avec un message', async () => {
    const { server } = setup()
    const user = userEvent.setup()
    await user.click(within(await mine()).getByRole('button', { name: 'Proposer une skill' }))

    const dialog = await fill(user, '', '', 'Résume en cinq lignes.')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))
    expect(await within(dialog).findByText('Le nom de la skill est obligatoire.')).toBeInTheDocument()
    expect(within(dialog).getByText('La description de la skill est obligatoire.')).toBeInTheDocument()

    await fill(user, 'resume', '', '')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))
    expect(await within(dialog).findByText('Les instructions de la skill sont obligatoires.')).toBeInTheDocument()
    expect(within(dialog).queryByText('Le nom de la skill est obligatoire.')).not.toBeInTheDocument()

    // La saisie est gardée, la fenêtre reste ouverte, rien n'est proposé.
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('resume')
    expect(server.proposals).toEqual([])
  })

  it('un nom non recevable, ou déjà pris par une skill publique, est refusé avec un message', async () => {
    const { server } = setup()
    const user = userEvent.setup()
    await user.click(within(await mine()).getByRole('button', { name: 'Proposer une skill' }))

    const dialog = await fill(user, 'Mon Résumé', 'Résume.', 'Résume.')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))
    expect(await within(dialog).findByText(/^Le nom de la skill n’accepte que des minuscules sans accent/)).toBeInTheDocument()

    await fill(user, 'revue', 'Résume.', 'Résume.')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))
    expect(
      await within(dialog).findByText('Une skill publique « revue » existe déjà : deux skills publiques ne peuvent pas porter le même nom.'),
    ).toBeInTheDocument()
    expect(server.proposals).toEqual([])
  })

  it('trop de propositions non validées : refus dit', async () => {
    const { server } = setup({ max: 2, proposals: [proposal(), proposal({ id: 'p2', name: 'refusee', status: 'refused' })] })
    const user = userEvent.setup()
    await user.click(within(await mine()).getByRole('button', { name: 'Proposer une skill' }))
    const dialog = await fill(user, 'autre', 'Autre.', 'Autre.')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer' }))
    expect(
      await within(dialog).findByText('Vous avez déjà 2 propositions non validées : retirez-en une avant d’en proposer une autre.'),
    ).toBeInTheDocument()
    expect(server.proposals).toHaveLength(2)
  })

  it('reprendre une proposition refusée : le motif est rappelé, elle repart en attente', async () => {
    const { calls, server } = setup({ proposals: [proposal({ status: 'refused', refusal_reason: 'Trop vague.' })] })
    const user = userEvent.setup()
    const group = await mine()

    await user.click(await within(group).findByRole('button', { name: 'Reprendre' }))
    const dialog = await screen.findByRole('dialog', { name: 'Reprendre ma proposition' })
    expect(within(dialog).getByText('Motif du refus : Trop vague.')).toBeInTheDocument()
    // Préremplie avec ce qui avait été proposé.
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('resume')
    expect(within(dialog).getByLabelText('Instructions')).toHaveValue('# Résumé\n\nRésume en cinq lignes.')
    const description = within(dialog).getByLabelText('Description')
    await user.clear(description)
    await user.type(description, 'À utiliser pour résumer un contrat.')
    await user.click(within(dialog).getByRole('button', { name: 'Proposer à nouveau' }))

    expect(await screen.findByText('Skill « resume » proposée : elle attend la validation d’un administrateur.')).toBeInTheDocument()
    expect(writes(calls, MINE)).toEqual([
      {
        path: `${MINE}/p1`,
        method: 'PUT',
        body: { name: 'resume', description: 'À utiliser pour résumer un contrat.', instructions: '# Résumé\n\nRésume en cinq lignes.' },
      },
    ])
    const item = await within(group).findByRole('listitem')
    await waitFor(() => expect(within(item).getByText('En attente de validation')).toBeInTheDocument())
    expect(within(item).queryByText('Validation refusée')).not.toBeInTheDocument()
    expect(within(item).queryByText(/Motif du refus/)).not.toBeInTheDocument()
    expect(server.proposals[0]).toMatchObject({ status: 'pending', refusal_reason: '' })
  })

  it('retirer une proposition : confirmation, puis elle disparaît', async () => {
    const { calls, server } = setup({ proposals: [proposal()] })
    const user = userEvent.setup()
    const group = await mine()

    await user.click(await within(group).findByRole('button', { name: 'Retirer' }))
    const confirm = within(group).getByRole('alertdialog', { name: 'Retirer la proposition' })
    expect(within(confirm).getByText('Retirer votre proposition « resume » ? Elle sera supprimée.')).toBeInTheDocument()
    // Annuler ne retire rien.
    await user.click(within(confirm).getByRole('button', { name: 'Annuler' }))
    expect(writes(calls, MINE)).toEqual([])

    await user.click(within(group).getByRole('button', { name: 'Retirer' }))
    await user.click(within(group).getByRole('button', { name: 'Retirer la proposition' }))

    expect(await within(group).findByText('Proposition « resume » retirée.')).toBeInTheDocument()
    expect(writes(calls, MINE)).toEqual([{ path: `${MINE}/p1`, method: 'DELETE', body: undefined }])
    await waitFor(() => expect(within(group).queryByRole('listitem')).not.toBeInTheDocument())
    expect(server.proposals).toEqual([])
  })

  it('la fenêtre de proposition n’enregistre jamais la page : ni par Entrée, ni en la fermant', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    const skills = await section()
    // Une modification de la page attend « Enregistrer ».
    await user.click(await within(skills).findByRole('checkbox', { name: /^audit/ }))
    await user.click(within(await mine()).getByRole('button', { name: 'Proposer une skill' }))
    const dialog = await screen.findByRole('dialog')

    await user.type(within(dialog).getByLabelText('Nom'), 'resume{Enter}')
    await user.type(within(dialog).getByLabelText('Description'), 'Résume.{Enter}')
    expect(calls.filter((c) => c.method !== 'GET')).toEqual([])

    // Échap ferme la fenêtre, après la question de la garde (ticket 2 de l'epic « Ne jamais
    // perdre une saisie ») ; la page garde sa modification, toujours à enregistrer.
    await user.keyboard('{Escape}')
    await user.click(await screen.findByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(within(skills).getByRole('checkbox', { name: /^audit/ })).toBeChecked()
    expect(saveButton()).toBeEnabled()
    expect(calls.filter((c) => c.method !== 'GET')).toEqual([])
  })

  it('« Annuler » ferme la fenêtre sans rien proposer', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    await user.click(within(await mine()).getByRole('button', { name: 'Proposer une skill' }))
    const dialog = await fill(user, 'resume', 'Résume.', 'Résume.')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    // Une saisie en cours : la garde demande d'abord (ticket 2 de l'epic « Ne jamais perdre
    // une saisie »).
    await user.click(await screen.findByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(writes(calls, MINE)).toEqual([])
  })

  it('mes propositions illisibles : l’erreur est dite, les skills publiques restent cochables', async () => {
    const fake = fakeServer({ skill_ids: [] })
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) =>
        path === MINE ? refusal(500, 'internal_error') : fake.handle(path, init),
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <CompanionPersonalizationPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const skills = await section()
    expect(await within(skills).findByRole('alert')).toBeInTheDocument()
    expect(within(skills).getByRole('checkbox', { name: /^revue/ })).toBeEnabled()
  })
})
