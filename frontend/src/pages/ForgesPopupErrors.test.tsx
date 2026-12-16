import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ForgesPage } from './ForgesPage'
import { stubSessionFetch } from '../sessionStub'

// Ticket 5f349b17 (Gael : « à la clôture il n'efface pas les derniers messages
// d'erreur ») puis ticket fd8223ac : les erreurs d'une popup s'affichent dans la popup,
// jamais en haut de la page, et partent avec elle. Les erreurs de la page (suppression
// refusée) restent dans la page.

const REFUSED = 'Jeton invalide ou expiré.'
const GITLAB = { forge: 'gitlab', default_url: 'https://gitlab.com', url_required: false, secret_category: 'gitlab' }
const EXISTING = {
  id: 'c1', label: 'GitLab interne', slug: 'gitlab-interne', forge: 'gitlab', url: 'https://gitlab.example',
  identity: 'gael', last_status: 'ok', last_error_code: null, last_checked_at: null, secret_slug: 'gl',
  secret_label: 'Jeton GitLab', secret_used_by_others: 0, used_by_spaces: 0, used_by_sources: 0,
}

const ENGINE = {
  engine: 'postgres', secret_category: 'postgres', secret_kind: 'password', target_field: 'database',
  fields: [{ name: 'host', label: 'Hôte', default: 'localhost', required: true }],
}

function setup() {
  let attempts = 0
  let dbAttempts = 0
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let status = 200
      let body: unknown = {}
      if ((method === 'POST' && path === '/api/connections') || (method === 'PUT' && path === '/api/connections/c1')) {
        attempts += 1
        // Premier essai refusé par la forge (URL erronée), le second passe.
        if (attempts === 1) {
          status = 400
          body = { error: 'connection_token_invalid' }
        } else body = EXISTING
      } else if (method === 'POST' && path === '/api/db-connections') {
        dbAttempts += 1
        if (dbAttempts === 1) {
          status = 400
          body = { error: 'connection_token_invalid' }
        } else body = {}
      } else if (method === 'POST' && path.startsWith('/api/me/secrets')) {
        status = 409
        body = { error: 'secret_slug_taken', error_args: { slug: 'gl' } }
      } else if (method === 'DELETE' && path.startsWith('/api/connections/c1')) {
        status = 409
        body = { error: 'connection_in_use', error_args: { count: 2, spaces: 'Ossie' } }
      } else if (path === '/api/connections') body = { connections: [EXISTING] }
      else if (path === '/api/connections/forges') body = { forges: [GITLAB] }
      else if (path.startsWith('/api/me/secrets/choices')) body = { secrets: [{ slug: 'gl', label: 'Jeton GitLab', category: 'gitlab' }] }
      else if (path === '/api/db-connections') body = { connections: [] }
      else if (path === '/api/db-connections/engines') body = { engines: [ENGINE] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ForgesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

async function openCreate() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: '+ Ajouter une forge' }))
  await user.click(await screen.findByRole('button', { name: /^GitLab —/ }))
  const dialog = await screen.findByRole('dialog', { name: 'Nouvelle connexion GitLab' })
  await user.type(within(dialog).getByLabelText('Libellé'), 'GitLab test')
  await user.selectOptions(await within(dialog).findByLabelText("Jeton d'accès personnel"), 'gl')
  return { user, dialog }
}

async function refuse(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, button = 'Vérifier et enregistrer') {
  await user.click(within(dialog).getByRole('button', { name: button }))
  // Ticket fd8223ac : le message est dans la popup, et nulle part ailleurs.
  expect(await within(dialog).findByText(REFUSED)).toBeInTheDocument()
  expect(screen.getAllByText(REFUSED)).toHaveLength(1)
  // Un refus laisse la popup ouverte.
  expect(dialog).toBeInTheDocument()
}

describe('Forges et connexions : erreurs de la popup (ticket 5f349b17)', () => {
  it('critère 1 : « Annuler » après un refus efface le message', async () => {
    setup()
    const { user, dialog } = await openCreate()
    await refuse(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument()
  })

  it('critère 2 : un enregistrement réussi après un refus ne laisse aucun message', async () => {
    setup()
    const { user, dialog } = await openCreate()
    await refuse(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Vérifier et enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument()
  })

  it('critère 3 : popup de modification, même chose', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByText('GitLab interne'))
    const dialog = await screen.findByRole('dialog', { name: 'Modifier la connexion GitLab' })
    await refuse(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Vérifier et enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument()
  })

  it('critère 4 : « Ajouter une forge » ferme la popup et efface le message', async () => {
    setup()
    const { user, dialog } = await openCreate()
    await refuse(user, dialog)
    await user.click(screen.getByRole('button', { name: '+ Ajouter une forge' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument()
  })
})

describe('Forges et connexions : erreurs dans la popup (ticket fd8223ac)', () => {
  it('critère 2 : rouvrir une popup après « Annuler » n’affiche aucun ancien message', async () => {
    setup()
    const { user, dialog } = await openCreate()
    await refuse(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    const again = await openCreate()
    expect(within(again.dialog).queryByText(REFUSED)).not.toBeInTheDocument()
  })

  it('critère 4 : création d’un secret refusée, le message s’affiche dans la popup', async () => {
    setup()
    const { user, dialog } = await openCreate()
    await user.click(within(dialog).getByRole('button', { name: '+' }))
    const fieldset = within(dialog).getByRole('group', { name: 'Nouveau secret' })
    await user.type(within(fieldset).getByLabelText('Libellé'), 'gl')
    await user.type(within(fieldset).getByLabelText('Valeur'), 'jeton')
    await user.click(within(fieldset).getByRole('button', { name: 'Créer et sélectionner' }))
    expect(await within(dialog).findByText('Le slug « gl » est déjà pris.')).toBeInTheDocument()
  })

  it('critère 6 : popup d’un moteur de base de données, même chose', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '+ Ajouter une base' }))
    await user.click(await screen.findByRole('button', { name: /^PostgreSQL —/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Nouvelle connexion PostgreSQL' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'Base test')
    await refuse(user, dialog, 'Vérifier et enregistrer')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument()
  })

  it('critère 7 : une suppression refusée s’affiche toujours dans la page', async () => {
    setup()
    const user = userEvent.setup()
    const row = (await screen.findByText('GitLab interne')).closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    await user.click(within(row).getByRole('button', { name: 'Confirmer la suppression' }))
    // Ticket c0e44166 : le nombre d’espaces, et le nom de ceux que la personne voit.
    expect(await screen.findByText('Suppression refusée : 2 espace(s) Git utilisent cette connexion. Ossie')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
