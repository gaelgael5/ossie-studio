import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DatabasesSection } from './DatabasesSection'
import { stubSessionFetch } from '../sessionStub'

// Ticket 6bddc167 : un compte dbt Cloud est une connexion de base, ajoutée par la popup du
// moteur (service token choisi dans la liste des secrets).

const DBT = {
  engine: 'dbt-cloud',
  secret_category: 'dbt-cloud',
  secret_kind: 'masked',
  target_field: 'access_url',
  fields: [
    { name: 'account_id', kind: 'text', default: '', required: true, options: [] },
    { name: 'access_url', kind: 'text', default: 'https://cloud.getdbt.com', required: true, options: [] },
    {
      name: 'discovery_url',
      kind: 'text',
      default: 'https://metadata.cloud.getdbt.com/graphql',
      required: true,
      options: [],
    },
  ],
}

const ROW = {
  id: 'dbt-1',
  label: 'dbt Acme',
  slug: 'dbt-acme',
  engine: 'dbt-cloud',
  target: 'https://acme1.us1.dbt.com',
  identity: 'Acme Analytics (70403)',
  server_version: 'enterprise',
  last_status: 'valid',
  last_error_code: null,
  last_checked_at: '2026-12-24T09:30:00Z',
  secret_slug: 'dbt-jeton',
  secret_label: 'Jeton dbt',
  secret_used_by_others: 0,
  owner: 'me',
  details: { account_id: '70403', account_name: 'Acme Analytics', plan: 'enterprise', environments: '2' },
}

function setup(rows: unknown[], createReply?: { status: number; body: unknown }) {
  const posted: unknown[] = []
  stubSessionFetch(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let status = 200
      let body: unknown = {}
      if (method === 'POST' && path === '/api/db-connections') {
        posted.push(JSON.parse(String(init?.body)))
        status = createReply?.status ?? 201
        body = createReply?.body ?? ROW
      } else if (path === '/api/db-connections') body = { connections: rows }
      else if (path === '/api/db-connections/engines') body = { engines: [DBT] }
      else if (path.startsWith('/api/me/secrets/choices'))
        body = { secrets: [{ slug: 'dbt-jeton', label: 'Jeton dbt', category: 'dbt-cloud' }] }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <DatabasesSection />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return posted
}

afterEach(() => vi.unstubAllGlobals())

async function openPopup() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: '+ Ajouter une base' }))
  await user.click(screen.getByRole('button', { name: /dbt Cloud — Compte dbt Cloud/ }))
  return { user, popup: within(screen.getByRole('dialog', { name: /dbt Cloud/ })) }
}

describe('DatabasesSection — dbt Cloud (6bddc167)', () => {
  it('la liste montre le compte (nom et identifiant) et son adresse', async () => {
    setup([ROW])
    const line = within((await screen.findByText('dbt Acme')).closest('tr') as HTMLElement)
    expect(line.getByText('dbt Cloud')).toBeInTheDocument()
    expect(line.getByText('Acme Analytics')).toBeInTheDocument()
    expect(line.getByText('70403')).toBeInTheDocument()
    expect(line.getByText('https://acme1.us1.dbt.com')).toBeInTheDocument()
    expect(line.getByText('enterprise')).toBeInTheDocument()
  })

  it('la popup demande le compte et ses deux adresses, avec où les lire', async () => {
    const posted = setup([])
    const { user, popup } = await openPopup()
    expect(popup.getByLabelText('Adresse d’accès du compte (API d’administration)')).toHaveValue(
      'https://cloud.getdbt.com',
    )
    expect(popup.getByLabelText('Adresse de la Discovery API')).toHaveValue('https://metadata.cloud.getdbt.com/graphql')
    expect(popup.getByText(/Account settings › Access URLs/)).toBeInTheDocument()
    expect(popup.getByText(/« Metadata Only » ou « Read-only »/)).toBeInTheDocument()
    await user.type(popup.getByLabelText('Libellé'), 'dbt Acme')
    await user.type(popup.getByLabelText('Identifiant du compte dbt'), '70403')
    const access = popup.getByLabelText('Adresse d’accès du compte (API d’administration)')
    await user.clear(access)
    await user.type(access, 'https://acme1.us1.dbt.com')
    await user.selectOptions(popup.getByLabelText('Service token (jeton de compte dbt)'), 'dbt-jeton')
    await user.click(popup.getByRole('button', { name: 'Vérifier et enregistrer' }))
    await vi.waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({
      engine: 'dbt-cloud',
      secret_slug: 'dbt-jeton',
      params: {
        account_id: '70403',
        access_url: 'https://acme1.us1.dbt.com',
        discovery_url: 'https://metadata.cloud.getdbt.com/graphql',
      },
    })
  })

  it('dit pourquoi dbt refuse, dans la popup', async () => {
    setup([], { status: 400, body: { error: 'dbt_discovery_unavailable', error_args: {} } })
    const { user, popup } = await openPopup()
    await user.type(popup.getByLabelText('Libellé'), 'dbt Acme')
    await user.type(popup.getByLabelText('Identifiant du compte dbt'), '70403')
    await user.selectOptions(popup.getByLabelText('Service token (jeton de compte dbt)'), 'dbt-jeton')
    await user.click(popup.getByRole('button', { name: 'Vérifier et enregistrer' }))
    expect(await popup.findByText(/l’offre Developer ne la propose pas/)).toBeInTheDocument()
  })
})
