import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ForgesPage } from './ForgesPage'

// Ticket 5f349b17 (Gael : « à la clôture il n'efface pas les derniers messages
// d'erreur ») : les erreurs de la popup s'affichent dans la page ; toute fermeture de la
// popup les efface.

const REFUSED = 'Jeton invalide ou expiré.'
const GITLAB = { forge: 'gitlab', default_url: 'https://gitlab.com', url_required: false, secret_category: 'gitlab' }
const EXISTING = {
  id: 'c1', label: 'GitLab interne', slug: 'gitlab-interne', forge: 'gitlab', url: 'https://gitlab.example',
  identity: 'gael', last_status: 'ok', last_error_code: null, last_checked_at: null, secret_slug: 'gl',
  secret_label: 'Jeton GitLab', secret_used_by_others: 0, used_by_spaces: 0, used_by_sources: 0,
}

function setup() {
  let attempts = 0
  vi.stubGlobal(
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
      } else if (path === '/api/connections') body = { connections: [EXISTING] }
      else if (path === '/api/connections/forges') body = { forges: [GITLAB] }
      else if (path.startsWith('/api/secrets')) body = { secrets: [{ slug: 'gl', label: 'Jeton GitLab', category: 'gitlab' }] }
      else if (path === '/api/db-connections') body = { connections: [] }
      else if (path === '/api/db-connections/engines') body = { engines: [] }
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

async function refuse(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole('button', { name: 'Vérifier et enregistrer' }))
  expect(await screen.findByText(REFUSED)).toBeInTheDocument()
  // Critère 6 : un refus laisse la popup ouverte.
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
