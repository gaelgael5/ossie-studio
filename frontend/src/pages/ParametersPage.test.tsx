import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { ParametersPage } from './ParametersPage'

vi.mock('../hooks', () => ({
  useSession: () => ({ data: { authenticated: true, capabilities: mockCaps.current, is_admin: mockAdmin.current } }),
}))

const mockCaps: { current: string[] } = { current: ['settings:read', 'settings:write'] }
// L'adresse publique ne se modifie que par un administrateur (le serveur refuse les autres).
const mockAdmin: { current: boolean } = { current: false }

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
  public_url_configured: 'http://192.0.2.20:8083',
  public_url_effective: 'http://192.0.2.20:8083',
  public_url_source: 'config',
}
const publicUrl: { answer: unknown } = { answer: null }
const appTitle: { title: string } = { title: '' }
// Les adresses internes des imports par API (ticket 5172f09c) : leur propre route, qui
// renvoie ce qu'on lui envoie, ou le refus posé par le test.
const importHosts: { hosts: string[]; refusal: unknown } = { hosts: [], refusal: null }

function setup(answers: unknown[]) {
  const calls: { path: string; init?: RequestInit }[] = []
  let i = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ path, init })
      // L'adresse publique (rangée ici le 03/12/2026) a sa propre route.
      // Le nom de l'application (10/12/2026) aussi : il renvoie ce qu'on lui envoie.
      if (path === '/api/app-title') {
        if (init?.method === 'PUT') appTitle.title = (JSON.parse(String(init.body)) as { title: string }).title.trim()
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(appTitle)) })
      }
      if (path === '/api/import-api-hosts') {
        if (init?.method === 'PUT' && importHosts.refusal)
          return Promise.resolve({ ok: false, status: 422, text: () => Promise.resolve(JSON.stringify(importHosts.refusal)) })
        if (init?.method === 'PUT') importHosts.hosts = (JSON.parse(String(init.body)) as { hosts: string[] }).hosts
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ hosts: importHosts.hosts })) })
      }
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
  appTitle.title = ''
  importHosts.hosts = []
  importHosts.refusal = null
  mockCaps.current = ['settings:read', 'settings:write']
  mockAdmin.current = false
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

describe('ParametersPage — chaque réglage dit son unité dans « Par défaut »', () => {
  const RETENTION = { ...DEFAULT, key: 'remarks_resolved_days', value: 30, default: 30, minimum: 1, maximum: 3650, unit: 'days' }
  const JOURNAL = { ...RETENTION, key: 'companion_journal_days', value: 90, default: 90 }
  const INTERVAL = { ...DEFAULT, key: 'validation_interval_minutes', value: 10, default: 10, minimum: 1, maximum: 1440, unit: 'minutes' }
  const SWITCH = { ...DEFAULT, key: 'logs_to_database', value: 0, default: 0, minimum: 0, maximum: 1, unit: 'switch' }
  const ALL = [DEFAULT, RETENTION, JOURNAL, INTERVAL, SWITCH]

  afterEach(async () => {
    await i18n.changeLanguage('fr')
  })

  it('en français : Ko, jours, minutes, état de l’interrupteur', async () => {
    setup([{ settings: ALL }])
    await screen.findByLabelText('Conservation des remarques résolues')
    expect(screen.getByText(/Par défaut : 200 Ko/)).toBeInTheDocument()
    expect(screen.getByText(/Par défaut : 30 jours/)).toBeInTheDocument()
    expect(screen.getByText(/Par défaut : 90 jours/)).toBeInTheDocument()
    expect(screen.getByText(/Par défaut : 10 minutes/)).toBeInTheDocument()
    expect(screen.getByText(/Par défaut : coupé/)).toBeInTheDocument()
    expect(screen.queryByText(/Par défaut : (30|90|10) Ko/)).not.toBeInTheDocument()
  })

  it('en anglais : KB, days, minutes, on / off', async () => {
    await i18n.changeLanguage('en')
    setup([{ settings: ALL }])
    await screen.findByLabelText('Retention of resolved remarks')
    expect(screen.getByText(/Default: 200 KB/)).toBeInTheDocument()
    expect(screen.getByText(/Default: 30 days/)).toBeInTheDocument()
    expect(screen.getByText(/Default: 90 days/)).toBeInTheDocument()
    expect(screen.getByText(/Default: 10 minutes/)).toBeInTheDocument()
    expect(screen.getByText(/Default: off/)).toBeInTheDocument()
    expect(screen.queryByText(/Default: (30|90|10) KB/)).not.toBeInTheDocument()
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
    mockAdmin.current = true
    const calls = setup([{ settings: [DEFAULT] }])
    const input = await screen.findByLabelText('Adresse publique de l’application')
    expect(await screen.findByText(/http:\/\/192\.0\.2\.20:8083 \(configuration du serveur\)/)).toBeInTheDocument()
    expect(screen.queryByText(/Modifiable par un administrateur seulement/)).not.toBeInTheDocument()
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

  it('avec settings:write sans être administrateur : l’adresse se lit, la page dit pourquoi, le reste se modifie', async () => {
    setup([{ settings: [DEFAULT] }])
    expect(await screen.findByLabelText('Adresse publique de l’application')).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer l’adresse publique' })).not.toBeInTheDocument()
    expect(screen.getByText(/Modifiable par un administrateur seulement/)).toBeInTheDocument()
    expect(await screen.findByLabelText('Taille maximale d’un document écrit par un agent')).not.toHaveAttribute('readonly')
  })

  it('change le nom de l’application, puis revient au nom par défaut', async () => {
    const calls = setup([{ settings: [DEFAULT] }])
    const user = userEvent.setup()
    const input = await screen.findByRole('textbox', { name: 'Nom de l’application' })
    expect(input).toHaveAttribute('placeholder', 'Ossie Studio')
    await user.type(input, 'Carto Acme')
    await user.click(screen.getByRole('button', { name: 'Enregistrer le nom de l’application' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/app-title' && c.init?.method === 'PUT' && c.init.body === JSON.stringify({ title: 'Carto Acme' }))).toBe(true),
    )
    await user.click(await screen.findByRole('button', { name: 'Revenir au nom par défaut' }))
    await waitFor(() => expect(appTitle.title).toBe(''))
  })

  it('sans le droit de modifier : le nom se lit, sans bouton', async () => {
    mockCaps.current = ['settings:read']
    appTitle.title = 'Carto Acme'
    setup([{ settings: [DEFAULT] }])
    const input = await screen.findByRole('textbox', { name: 'Nom de l’application' })
    await waitFor(() => expect(input).toHaveValue('Carto Acme'))
    expect(input).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer le nom de l’application' })).toBeNull()
  })
})

describe('ParametersPage — adresses internes des imports par API (ticket 5172f09c)', () => {
  const label = 'Adresses internes des imports par API'

  it('vide par défaut ; une entrée par ligne, lignes vides retirées, puis la liste se vide', async () => {
    const calls = setup([{ settings: [DEFAULT] }])
    const user = userEvent.setup()
    const area = await screen.findByRole('textbox', { name: label })
    expect(area).toHaveValue('')
    expect(screen.queryByRole('button', { name: 'Vider la liste des adresses internes' })).toBeNull()
    await user.type(area, ' api.interne.exemple {Enter}{Enter}10.20.0.0/16')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les adresses internes des imports par API' }))
    await waitFor(() => expect(importHosts.hosts).toEqual(['api.interne.exemple', '10.20.0.0/16']))
    const put = calls.find((c) => c.path === '/api/import-api-hosts' && c.init?.method === 'PUT')
    expect(JSON.parse(String(put?.init?.body))).toEqual({ hosts: ['api.interne.exemple', '10.20.0.0/16'] })
    expect(await screen.findByText('Paramètre enregistré.')).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Vider la liste des adresses internes' }))
    await waitFor(() => expect(importHosts.hosts).toEqual([]))
  })

  it('une entrée refusée par le serveur est nommée', async () => {
    importHosts.refusal = { error: 'import_api_hosts_invalid', error_args: { entries: '127.0.0.1' } }
    setup([{ settings: [DEFAULT] }])
    const user = userEvent.setup()
    await user.type(await screen.findByRole('textbox', { name: label }), '127.0.0.1')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les adresses internes des imports par API' }))
    expect(await screen.findByText(/Entrées refusées : 127\.0\.0\.1\./)).toBeInTheDocument()
  })

  it('sans settings:write : la liste se lit, sans bouton', async () => {
    mockCaps.current = ['settings:read']
    importHosts.hosts = ['api.interne.exemple']
    setup([{ settings: [DEFAULT] }])
    const area = await screen.findByRole('textbox', { name: label })
    await waitFor(() => expect(area).toHaveValue('api.interne.exemple'))
    expect(area).toHaveAttribute('readonly')
    expect(screen.queryByRole('button', { name: 'Enregistrer les adresses internes des imports par API' })).toBeNull()
  })
})
