import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from './ContratPage'

// Ticket 88b24cc4 : version d'un contrat par URL (lecture directe, ou « Ouvrir » puis
// dépôt quand un portail SSO protège le contrat).

const BASE = '/api/spaces/s1/branches/b1/contrats'
const URL = 'https://api.exemple.test/v3/api-docs'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const URL_VERSION = {
  name: '1.2.0', origin: 'deposited', file: 'versions/1.2.0.json', source: '', path: '',
  url: URL, fetched_at: '2026-12-04T10:00:00Z', available: true, problems: [],
}
const DETAIL = {
  key: 'CTR-A', name: 'API A', format: 'openapi', path: 'contrats/ctr-a/contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: [], flows: [], flow_count: 0, tags: [], tag_vocabulary: [], versions: [URL_VERSION],
  document_list: [],
}
const ANALYSIS = {
  valid: true, error: null, format: 'openapi', detected_format: 'openapi', suggested_name: '1.3.0',
  replaces: false, taken_by_raw: false, title: 'API A', url: URL,
}

type Reply = { status?: number; body: unknown }

function setup(replies: Record<string, Reply> = {}, capabilities = ['contrats:read', 'contrats:write']) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let reply: Reply = { body: DETAIL }
      if (path === '/api/session') reply = { body: { authenticated: true, capabilities } }
      else if (replies[`${method} ${path}`]) reply = replies[`${method} ${path}`]!
      else if (path.endsWith('/etat-url')) reply = { body: { state: 'current', code: null } }
      const status = reply.status ?? 200
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(reply.body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-A']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

async function openDialog(): Promise<HTMLElement> {
  await userEvent.click(await screen.findByRole('button', { name: 'Ajouter par URL' }))
  return screen.getByRole('dialog', { name: 'Ajouter une version par URL' })
}

async function readUrl(dialog: HTMLElement, url = URL) {
  await userEvent.type(within(dialog).getByLabelText('URL du contrat'), url)
  await userEvent.click(within(dialog).getByRole('button', { name: 'Lire' }))
}

describe('Version par URL (ticket 88b24cc4)', () => {
  it('lit l’URL, propose le nom, ajoute la version (copie lue par le serveur)', async () => {
    const calls = setup({ [`POST ${BASE}/CTR-A/versions/url/analyser`]: { body: ANALYSIS } })
    const dialog = await openDialog()
    await readUrl(dialog)
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('1.3.0'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter la version' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/CTR-A/versions/1.3.0/url`)).toBe(true))
    const put = calls.find((c) => c.path === `${BASE}/CTR-A/versions/1.3.0/url`)!
    expect(JSON.parse(put.body!)).toEqual({ url: URL, replace: false })
  })

  it('une page Swagger UI à deux contrats : les deux proposés, le choisi est lu', async () => {
    const calls = setup({
      [`POST ${BASE}/CTR-A/versions/url/analyser`]: {
        body: { choices: [{ url: `${URL}/a`, name: 'Commandes' }, { url: `${URL}/b`, name: 'Articles' }] },
      },
    })
    const dialog = await openDialog()
    await readUrl(dialog)
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Articles' }))
    expect(within(dialog).getByRole('button', { name: 'Commandes' })).toBeInTheDocument()
    const posts = calls.filter((c) => c.path.endsWith('/versions/url/analyser'))
    expect(JSON.parse(posts[posts.length - 1]!.body!)).toEqual({ url: `${URL}/b` })
  })

  it('contrat protégé : message, « Ouvrir » dans un nouvel onglet, puis dépôt qui garde l’URL', async () => {
    const calls = setup({
      [`POST ${BASE}/CTR-A/versions/url/analyser`]: {
        status: 422,
        body: { error: 'contract_url_protected', error_args: { detail: URL } },
      },
      [`POST ${BASE}/CTR-A/versions/analyser`]: { body: { ...ANALYSIS, suggested_name: 'v2' } },
    })
    const dialog = await openDialog()
    await readUrl(dialog)
    expect(await within(dialog).findByText(/Ce contrat est protégé/)).toBeInTheDocument()
    const open = within(dialog).getByRole('link', { name: 'Ouvrir' })
    expect(open).toHaveAttribute('href', URL)
    expect(open).toHaveAttribute('target', '_blank')
    expect(open.getAttribute('rel')).toContain('noopener')
    fireEvent.drop(within(dialog).getByRole('button', { name: /Déposez le fichier du contrat ici/ }), {
      dataTransfer: { files: [new File(['{"openapi": "3.0.0"}'], 'openapi.json')], items: [] },
    })
    const deposit = await screen.findByRole('dialog', { name: 'Déposer une version' })
    expect(within(deposit).getByText(`La version gardera l’URL ${URL}.`)).toBeInTheDocument()
    await waitFor(() => expect(within(deposit).getByLabelText('Nom de la version')).toHaveValue('v2'))
    await userEvent.click(within(deposit).getByRole('button', { name: 'Déposer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/CTR-A/versions/v2`)).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path === `${BASE}/CTR-A/versions/v2`)!
    expect(JSON.parse(put.body!)).toMatchObject({ filename: 'openapi.json', url: URL })
  })

  it('une version par URL : URL, date, « Changé sur le serveur », Rafraîchir sans changement', async () => {
    const calls = setup({
      [`GET ${BASE}/CTR-A/versions/1.2.0/etat-url`]: { body: { state: 'changed', code: null } },
      [`POST ${BASE}/CTR-A/versions/1.2.0/rafraichir`]: { body: { ...DETAIL, changed: false, revision: null } },
    })
    const link = await screen.findByRole('link', { name: URL })
    expect(link).toHaveAttribute('target', '_blank')
    expect(await screen.findByText('Changé sur le serveur')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Rafraîchir' }))
    expect(await screen.findByText('Aucun changement sur le serveur.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/rafraichir'))).toBe(true)
  })

  it('Rafraîchir un contrat protégé propose « Ouvrir » puis le dépôt sur la version', async () => {
    setup({
      [`POST ${BASE}/CTR-A/versions/1.2.0/rafraichir`]: {
        status: 422,
        body: { error: 'contract_url_protected', error_args: { detail: URL } },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Rafraîchir' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Déposer le fichier récupéré' }))
    expect(screen.getByRole('dialog', { name: 'Déposer une version' })).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : ni « Ajouter par URL », ni « Rafraîchir »', async () => {
    setup({}, ['contrats:read'])
    await screen.findByRole('link', { name: URL })
    expect(screen.queryByRole('button', { name: 'Ajouter par URL' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rafraîchir' })).not.toBeInTheDocument()
  })
})

describe('Swagger 2.0 converti (ticket 88b24cc4, Gael 05/12/2026)', () => {
  it('annonce la conversion à la lecture et montre le fichier reçu gardé sur la version', async () => {
    const converted = { ...URL_VERSION, original: 'versions/swagger2/1.2.0.json' }
    setup({
      [`GET ${BASE}/CTR-A`]: { body: { ...DETAIL, versions: [converted] } },
      [`POST ${BASE}/CTR-A/versions/url/analyser`]: { body: { ...ANALYSIS, converted_from: 'swagger-2.0' } },
    })
    expect(await screen.findByText('Converti depuis Swagger 2.0 (fichier reçu : versions/swagger2/1.2.0.json)')).toBeInTheDocument()
    const dialog = await openDialog()
    await readUrl(dialog)
    expect(await within(dialog).findByText(/il sera converti en OpenAPI 3/)).toBeInTheDocument()
  })

  it('ne dit rien de Swagger pour un OpenAPI 3 lu directement', async () => {
    setup({ [`POST ${BASE}/CTR-A/versions/url/analyser`]: { body: ANALYSIS } })
    const dialog = await openDialog()
    await readUrl(dialog)
    await waitFor(() => expect(within(dialog).getByLabelText('Nom de la version')).toHaveValue('1.3.0'))
    expect(screen.queryByText(/Swagger 2\.0/)).toBeNull()
  })
})
