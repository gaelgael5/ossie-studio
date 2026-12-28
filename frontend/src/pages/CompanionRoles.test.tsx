import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { App } from '../App'
import { CompanionsPage } from './CompanionsPage'

// Ticket 35bdf5ea : catalogue des rôles d'agent, section du back-office des compagnons.

const ROLES = '/api/admin/companion-roles'
const LIMITS = { label: 80, description: 300, instructions: 20000 }

type Role = {
  id: string
  label: string
  description: string
  instructions: string
  users: number
  created_at: string
  updated_at: string
}

function role(patch: Partial<Role> = {}): Role {
  return {
    id: 'r1',
    label: 'Rédacteur',
    description: 'Écrit la documentation',
    instructions: '# Rédacteur\n\nTu écris de façon **concise**.',
    users: 0,
    created_at: '2026-12-04T09:00:00+00:00',
    updated_at: '2026-12-04T09:00:00+00:00',
    ...patch,
  }
}

function reply(status: number, out: unknown) {
  return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(out)) })
}

/** Un faux serveur qui tient le catalogue : libellé vide ou en doublon refusé, comme le vrai. */
function setup(initial: Role[] = [], capabilities = ['companions:read', 'companions:write']) {
  // `hold` : retient la relecture d'un rôle tant que la promesse n'est pas résolue.
  const server: { roles: Role[]; hold?: Promise<void> } = { roles: [...initial] }
  const calls: { path: string; method: string; body?: Record<string, string> }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, string>) : undefined
      calls.push({ path, method, body })
      if (path === '/api/session') return reply(200, { user: { email: 'a@b.c', capabilities }, capabilities })
      if (path === '/api/admin/companions') return reply(200, { companions: [], secrets: [], secret_category: 'github_oauth' })
      if (!path.startsWith(ROLES)) return reply(200, {})
      const id = path.slice(ROLES.length + 1)
      const found = server.roles.find((r) => r.id === id)
      if (id && !found) return reply(404, { error: 'companion_role_not_found', error_args: {} })
      if (method === 'GET' && found && server.hold) return server.hold.then(() => reply(200, found))
      if (method === 'GET') return reply(200, found ?? { roles: server.roles, limits: LIMITS })
      if (method === 'DELETE') {
        server.roles = server.roles.filter((r) => r.id !== id)
        return reply(200, { ok: true, users: found?.users ?? 0 })
      }
      const label = (body?.label ?? '').trim()
      if (!label) return reply(400, { error: 'invalid_request', error_args: { fields: ['companion_role_label_required'] } })
      if (server.roles.some((r) => r.id !== id && r.label.toLowerCase() === label.toLowerCase()))
        return reply(409, { error: 'companion_role_label_taken', error_args: { label } })
      const saved = role({ ...found, id: found?.id ?? `r${server.roles.length + 1}`, ...body, label })
      server.roles = found ? server.roles.map((r) => (r.id === id ? saved : r)) : [...server.roles, saved]
      return reply(found ? 200 : 201, saved)
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, server }
}

const writes = (calls: { path: string; method: string }[]) => calls.filter((c) => c.path.startsWith(ROLES) && c.method !== 'GET')

afterEach(() => vi.unstubAllGlobals())

describe('Catalogue des rôles d’agent', () => {
  it('catalogue vide : on crée un rôle, il apparaît dans la liste', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    const section = await screen.findByRole('region', { name: 'Rôles d’agent' })
    expect(await within(section).findByText('Aucun rôle pour l’instant.')).toBeInTheDocument()

    await user.click(await within(section).findByRole('button', { name: 'Nouveau rôle' }))
    await user.type(screen.getByLabelText('Libellé'), 'Analyste')
    await user.type(screen.getByLabelText('Description courte'), 'Analyse les modèles')
    await user.type(screen.getByLabelText('Consignes'), 'Tu analyses.')
    await user.click(screen.getByRole('button', { name: 'Créer le rôle' }))

    expect(await screen.findByText('Rôle « Analyste » créé.')).toBeInTheDocument()
    const row = await within(section).findByRole('row', { name: /Analyste/ })
    expect(within(row).getByText('Analyse les modèles')).toBeInTheDocument()
    expect(within(row).getByText('Aucun utilisateur')).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      { path: ROLES, method: 'POST', body: { label: 'Analyste', description: 'Analyse les modèles', instructions: 'Tu analyses.' } },
    ])
    // Le formulaire s'est refermé.
    expect(screen.queryByLabelText('Consignes')).not.toBeInTheDocument()
  })

  it('un libellé vide est refusé avec un message, rien n’est créé', async () => {
    const { server } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouveau rôle' }))
    await user.type(screen.getByLabelText('Consignes'), 'Tu analyses.')
    await user.click(screen.getByRole('button', { name: 'Créer le rôle' }))
    expect(await screen.findByText('Le libellé du rôle est obligatoire.')).toBeInTheDocument()
    // La saisie est gardée, le formulaire reste ouvert.
    expect(screen.getByLabelText('Consignes')).toHaveValue('Tu analyses.')
    expect(server.roles).toEqual([])
  })

  it('un libellé en doublon est refusé avec un message, à la création comme à la modification', async () => {
    const { server } = setup([role(), role({ id: 'r2', label: 'Analyste' })])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Nouveau rôle' }))
    await user.type(screen.getByLabelText('Libellé'), 'rédacteur')
    await user.click(screen.getByRole('button', { name: 'Créer le rôle' }))
    expect(await screen.findByText('Un rôle « rédacteur » existe déjà : choisissez un autre libellé.')).toBeInTheDocument()

    await user.click(within(screen.getByRole('row', { name: /Analyste/ })).getByRole('button', { name: 'Modifier' }))
    // La création refusée n'est pas enregistrée : la garde demande (ticket 2 de l'epic « Ne
    // jamais perdre une saisie »).
    await user.click(await screen.findByRole('button', { name: 'Continuer sans enregistrer' }))
    const label = screen.getByLabelText('Libellé')
    expect(label).toHaveValue('Analyste')
    await user.clear(label)
    await user.type(label, 'Rédacteur')
    await user.click(screen.getByRole('button', { name: 'Enregistrer le rôle' }))
    expect(await screen.findByText('Un rôle « Rédacteur » existe déjà : choisissez un autre libellé.')).toBeInTheDocument()
    expect(server.roles.map((r) => r.label)).toEqual(['Rédacteur', 'Analyste'])
  })

  it('on modifie un rôle : valeurs préremplies, message qui dit quand les consignes s’appliquent', async () => {
    const { calls } = setup([role({ users: 2 })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    expect(within(row).getByText('2 utilisateurs')).toBeInTheDocument()
    await user.click(within(row).getByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText('Libellé')).toHaveValue('Rédacteur')
    expect(screen.getByLabelText('Description courte')).toHaveValue('Écrit la documentation')
    const instructions = screen.getByLabelText('Consignes')
    expect(instructions).toHaveValue('# Rédacteur\n\nTu écris de façon **concise**.')
    expect(screen.getByText(/pas pour les sessions en cours/)).toBeInTheDocument()

    await user.clear(instructions)
    await user.type(instructions, 'Tu écris court.')
    await user.click(screen.getByRole('button', { name: 'Enregistrer le rôle' }))
    expect(
      await screen.findByText('Rôle « Rédacteur » enregistré. Il vaut pour les prochaines sessions, pas pour les sessions en cours.'),
    ).toBeInTheDocument()
    expect(writes(calls)).toEqual([
      {
        path: `${ROLES}/r1`,
        method: 'PUT',
        body: { label: 'Rédacteur', description: 'Écrit la documentation', instructions: 'Tu écris court.' },
      },
    ])
  })

  it('supprimer : la confirmation dit combien d’utilisateurs ont choisi le rôle, relu à l’ouverture', async () => {
    const { calls, server } = setup([role({ users: 2 }), role({ id: 'r2', label: 'Analyste' })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    // Depuis l'affichage de la liste, une troisième personne a choisi ce rôle.
    server.roles = server.roles.map((r) => (r.id === 'r1' ? { ...r, users: 3 } : r))

    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Supprimer le rôle' })
    expect(within(dialog).getByText('Supprimer le rôle « Rédacteur » ?')).toBeInTheDocument()
    expect(
      await within(dialog).findByText(
        '3 utilisateurs ont choisi ce rôle : leur compagnon démarrera sans consignes de rôle, et leur page de personnalisation leur demandera d’en choisir un.',
      ),
    ).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(writes(calls)).toEqual([])

    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    const again = screen.getByRole('alertdialog')
    await within(again).findByText(/3 utilisateurs ont choisi ce rôle/)
    await user.click(within(again).getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByText('Rôle « Rédacteur » supprimé. 3 utilisateurs devront en choisir un autre.')).toBeInTheDocument()
    expect(writes(calls)).toEqual([{ path: `${ROLES}/r1`, method: 'DELETE', body: undefined }])
    await waitFor(() => expect(screen.queryByRole('row', { name: /Rédacteur/ })).not.toBeInTheDocument())
    expect(screen.getByRole('row', { name: /Analyste/ })).toBeInTheDocument()
  })

  it('la confirmation le dit aussi quand un seul utilisateur, ou aucun, a choisi le rôle', async () => {
    setup([role({ users: 1 }), role({ id: 'r2', label: 'Analyste', users: 0 })])
    const user = userEvent.setup()
    await user.click(within(await screen.findByRole('row', { name: /Rédacteur/ })).getByRole('button', { name: 'Supprimer' }))
    expect(
      await within(screen.getByRole('alertdialog')).findByText(
        '1 utilisateur a choisi ce rôle : son compagnon démarrera sans consignes de rôle, et sa page de personnalisation lui demandera d’en choisir un.',
      ),
    ).toBeInTheDocument()

    await user.click(within(screen.getByRole('row', { name: /Analyste/ })).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog')
    expect(within(dialog).getByText('Supprimer le rôle « Analyste » ?')).toBeInTheDocument()
    expect(await within(dialog).findByText('Aucun utilisateur n’a choisi ce rôle.')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByText('Rôle « Analyste » supprimé.')).toBeInTheDocument()
  })

  it('pas de suppression avant d’avoir lu et montré le nombre d’utilisateurs', async () => {
    const { server } = setup([role({ users: 2 })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    let answer = () => {}
    server.hold = new Promise<void>((resolve) => {
      answer = resolve
    })
    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog')
    const confirm = within(dialog).getByRole('button', { name: 'Supprimer' })
    expect(confirm).toBeDisabled()
    expect(within(dialog).queryByText(/ont choisi ce rôle/)).not.toBeInTheDocument()
    answer()
    expect(await within(dialog).findByText(/2 utilisateurs ont choisi ce rôle/)).toBeInTheDocument()
    expect(confirm).toBeEnabled()
  })

  it('un rôle supprimé entre-temps : la confirmation le dit et ne supprime rien', async () => {
    const { calls, server } = setup([role()])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    server.roles = []
    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    const dialog = screen.getByRole('alertdialog')
    expect(await within(dialog).findByText('Ce rôle n’existe plus.')).toBeInTheDocument()
    // Pas de suppression tant que le nombre d'utilisateurs n'a pas été lu.
    expect(within(dialog).getByRole('button', { name: 'Supprimer' })).toBeDisabled()
    expect(writes(calls)).toEqual([])
  })

  it('les consignes sont du texte : jamais rendues en HTML, la saisie est bornée par le serveur', async () => {
    const hostile = '<img src="x" onerror="alert(1)">\n\n**gras** <script>alert(2)</script>'
    setup([role({ instructions: hostile }), role({ id: 'r2', label: 'Vide', description: '', instructions: '' })])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    expect(within(screen.getByRole('row', { name: /Vide/ })).getByText('Sans consignes')).toBeInTheDocument()
    expect(within(row).queryByText('Sans consignes')).not.toBeInTheDocument()
    await user.click(within(row).getByRole('button', { name: 'Modifier' }))
    const instructions = screen.getByLabelText('Consignes')
    expect(instructions.tagName).toBe('TEXTAREA')
    expect(instructions).toHaveValue(hostile)
    expect(document.querySelector('img, script')).toBeNull()
    expect(screen.queryByText('gras')).not.toBeInTheDocument()
    expect(instructions).toHaveAttribute('maxlength', '20000')
    expect(screen.getByLabelText('Libellé')).toHaveAttribute('maxlength', '80')
    expect(screen.getByLabelText('Description courte')).toHaveAttribute('maxlength', '300')
    expect(screen.getByText(new RegExp(`${hostile.length} / 20000 caractères`))).toBeInTheDocument()
  })

  it('en lecture seule : on consulte un rôle, aucune action d’écriture', async () => {
    const { calls } = setup([role({ users: 4 })], ['companions:read'])
    const user = userEvent.setup()
    const row = await screen.findByRole('row', { name: /Rédacteur/ })
    expect(within(row).getByText('4 utilisateurs')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau rôle' })).not.toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: 'Consulter' }))
    const panel = screen.getByRole('region', { name: 'Rôle « Rédacteur »' })
    expect(within(panel).getByLabelText('Libellé')).toBeDisabled()
    expect(within(panel).getByLabelText('Description courte')).toBeDisabled()
    expect(within(panel).getByLabelText('Consignes')).toHaveAttribute('readonly')
    expect(within(panel).getByLabelText('Consignes')).toHaveValue('# Rédacteur\n\nTu écris de façon **concise**.')
    expect(within(panel).queryByRole('button', { name: 'Enregistrer le rôle' })).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByLabelText('Consignes')).not.toBeInTheDocument()
    expect(writes(calls)).toEqual([])
  })

  it('une erreur de lecture du catalogue est affichée dans la section', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        if (path === '/api/session') return reply(200, { user: { email: 'a@b.c' }, capabilities: ['companions:read'] })
        if (path === ROLES) return reply(403, { error: 'forbidden', error_args: {} })
        return reply(200, { companions: [], secrets: [], secret_category: 'github_oauth' })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <CompanionsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const section = await screen.findByRole('region', { name: 'Rôles d’agent' })
    expect(await within(section).findByRole('alert')).toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: 'Nouveau rôle' })).not.toBeInTheDocument()
  })
})

describe('Accès à l’écran', () => {
  function renderApp(capabilities: string[]) {
    const paths: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        paths.push(path)
        if (path === '/api/session')
          return reply(200, {
            bootstrap_required: false,
            authenticated: true,
            user: { email: 'ana@example.org', role: 'user' },
            capabilities,
          })
        if (path === ROLES) return reply(200, { roles: [role()], limits: LIMITS })
        if (path === '/api/admin/companions') return reply(200, { companions: [], secrets: [], secret_category: 'github_oauth' })
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('') })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/compagnons']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return paths
  }

  it('sans companions:read : renvoyé à l’accueil, le catalogue des rôles n’est ni affiché ni lu', async () => {
    const paths = renderApp(['spaces:read', 'settings:read'])
    await screen.findByRole('region', { name: 'Bugs et demandes d’évolution' })
    expect(screen.queryByRole('region', { name: 'Rôles d’agent' })).not.toBeInTheDocument()
    expect(paths.filter((p) => p.startsWith('/api/admin/'))).toEqual([])
  })

  it('avec companions:read : l’écran montre le catalogue des rôles', async () => {
    renderApp(['companions:read'])
    const section = await screen.findByRole('region', { name: 'Rôles d’agent' })
    expect(await within(section).findByRole('row', { name: /Rédacteur/ })).toBeInTheDocument()
  })
})
