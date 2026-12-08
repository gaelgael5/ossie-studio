import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ParametersPage } from './ParametersPage'

vi.mock('../hooks', () => ({
  useSession: () => ({ data: { authenticated: true, capabilities: mockCaps.current } }),
}))

const mockCaps: { current: string[] } = { current: ['settings:read', 'settings:write'] }

const DEFAULT = {
  key: 'document_max_bytes',
  value: 204800,
  default: 204800,
  minimum: 1024,
  maximum: 10485760,
  source: 'config',
  updated_at: null,
  updated_by: null,
}

const PUBLIC_URL = {
  public_url: '',
  public_url_configured: '',
  public_url_effective: 'http://192.168.10.243:8083',
  public_url_source: 'relevee',
}
const publicUrl: { answer: unknown } = { answer: null }

function setup(answers: unknown[]) {
  const calls: { path: string; init?: RequestInit }[] = []
  let i = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ path, init })
      // L'adresse publique (rangée ici le 03/12/2026) a sa propre route.
      const body = path === '/api/public-url' ? (publicUrl.answer ?? PUBLIC_URL) : answers[Math.min(i++, answers.length - 1)]
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ParametersPage />
      </QueryClientProvider>
    </MemoryRouter>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  publicUrl.answer = null
  mockCaps.current = ['settings:read', 'settings:write']
})

describe('ParametersPage (ticket ae8fc4b6)', () => {
  it('affiche la taille en Ko, la valeur par défaut, et enregistre en octets', async () => {
    const page = { ...DEFAULT, value: 6144, source: 'page', updated_by: 'admin@example.org' }
    const calls = setup([{ settings: [DEFAULT] }, page, { settings: [page] }])
    const input = await screen.findByLabelText('Taille maximale d’un document écrit par un agent')
    expect(input).toHaveValue('200')
    expect(screen.getByText(/Par défaut : 200 Ko/)).toBeInTheDocument()
    expect(screen.getByText(/valeur de la configuration/)).toBeInTheDocument()
    await userEvent.clear(input)
    await userEvent.type(input, '6')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.init?.method === 'PUT')
    expect(put?.path).toBe('/api/settings/document_max_bytes')
    expect(JSON.parse(String(put?.init?.body))).toEqual({ value: 6144 })
    expect(await screen.findByText('Paramètre enregistré.')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Valeur par défaut' })).toBeInTheDocument()
  })

  it('refuse une valeur hors bornes avant tout envoi', async () => {
    setup([{ settings: [DEFAULT] }])
    const input = await screen.findByLabelText('Taille maximale d’un document écrit par un agent')
    await userEvent.clear(input)
    await userEvent.type(input, '0')
    expect(screen.getByText('Un nombre entier entre 1 et 10240 Ko.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('sans settings:write, la valeur se lit sans se modifier', async () => {
    mockCaps.current = ['settings:read']
    setup([{ settings: [DEFAULT] }])
    const input = await screen.findByLabelText('Taille maximale d’un document écrit par un agent')
    expect(input).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })
})

describe('ParametersPage — intervalle de la file de validation (ticket 6b171b74)', () => {
  const INTERVAL = {
    key: 'validation_interval_minutes',
    value: 10,
    default: 10,
    minimum: 1,
    maximum: 1440,
    source: 'config',
    updated_at: null,
    updated_by: null,
    unit: 'minutes',
  }

  it('affiche et enregistre des minutes, telles quelles', async () => {
    const page = { ...INTERVAL, value: 5, source: 'page', updated_by: 'admin@example.org' }
    const calls = setup([{ settings: [INTERVAL] }, page, { settings: [page] }])
    const input = await screen.findByLabelText('Intervalle de la passe de validation')
    expect(input).toHaveValue('10')
    expect(screen.getByText('minutes')).toBeInTheDocument()
    await userEvent.clear(input)
    await userEvent.type(input, '2000')
    expect(screen.getByText('Un nombre entier entre 1 et 1440 minutes.')).toBeInTheDocument()
    await userEvent.clear(input)
    await userEvent.type(input, '5')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.init?.method === 'PUT')
    expect(put?.path).toBe('/api/settings/validation_interval_minutes')
    expect(JSON.parse(String(put?.init?.body))).toEqual({ value: 5 })
  })
})

describe('ParametersPage — copie des journaux en base (08/12/2026)', () => {
  it('un interrupteur : coché, il enregistre 1', async () => {
    const SWITCH = { ...DEFAULT, key: 'logs_to_database', value: 0, default: 0, minimum: 0, maximum: 1, unit: 'switch' }
    const on = { ...SWITCH, value: 1, source: 'page', updated_by: 'admin@example.org' }
    const calls = setup([{ settings: [SWITCH] }, on, { settings: [on] }])
    const box = await screen.findByRole('checkbox', { name: 'Copie des journaux en base' })
    expect(box).not.toBeChecked()
    expect(screen.getByText('coupé')).toBeInTheDocument()
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.init?.method === 'PUT')
    expect(put?.path).toBe('/api/settings/logs_to_database')
    expect(JSON.parse(String(put?.init?.body))).toEqual({ value: 1 })
  })
})

describe('ParametersPage — adresse publique (déplacée depuis Inscriptions le 03/12/2026)', () => {
  it('montre l’adresse utilisée, enregistre la saisie sur sa propre route, puis permet d’y revenir', async () => {
    const calls = setup([{ settings: [DEFAULT] }])
    const input = await screen.findByLabelText('Adresse publique de l’application')
    expect(await screen.findByText(/relevée chez l’administrateur : http:\/\/192.168.10.243:8083/)).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Enregistrer l’adresse publique' })
    expect(save).toBeDisabled()
    publicUrl.answer = { ...PUBLIC_URL, public_url: 'https://studio.exemple.fr', public_url_effective: 'https://studio.exemple.fr', public_url_source: 'page' }
    await userEvent.type(input, ' https://studio.exemple.fr ')
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.path === '/api/public-url' && c.init?.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.path === '/api/public-url' && c.init?.method === 'PUT')
    expect(JSON.parse(String(put?.init?.body))).toEqual({ public_url: 'https://studio.exemple.fr' })
    expect(await screen.findByText('Paramètre enregistré.')).toBeInTheDocument()
    const row = input.closest('tr') as HTMLElement
    expect(within(row).getByText(/https:\/\/studio.exemple.fr \(réglée dans les Paramètres\)/)).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Revenir à l’adresse de la configuration' })).toBeInTheDocument()
  })

  it('sans settings:write : l’adresse se lit sans se modifier', async () => {
    mockCaps.current = ['settings:read']
    setup([{ settings: [DEFAULT] }])
    expect(await screen.findByLabelText('Adresse publique de l’application')).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer l’adresse publique' })).not.toBeInTheDocument()
  })
})
