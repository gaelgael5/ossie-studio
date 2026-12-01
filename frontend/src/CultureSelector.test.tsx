import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { SessionState } from './apiClient'
import { cultureOf, detectCulture } from './culture'
import i18n from './i18n'
import { CultureSelector } from './CultureSelector'

// Ticket 27392178 : on choisit une culture à la place de la langue.

beforeEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr-FR')
})

afterEach(async () => {
  vi.unstubAllGlobals()
  localStorage.clear()
  await i18n.changeLanguage('fr')
})

function renderSelector(session: Partial<SessionState>) {
  const calls: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      calls.push({ url: String(input), method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined })
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{"ok":true}') })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['session'], session)
  render(
    <QueryClientProvider client={client}>
      <CultureSelector />
    </QueryClientProvider>,
  )
  return calls
}

test('choisir une culture : la langue de l’interface en découle, le choix est mémorisé', async () => {
  const calls = renderSelector({ authenticated: false })
  const select = screen.getByRole('combobox', { name: 'Culture' }) as HTMLSelectElement
  expect(select.value).toBe('fr-FR')
  expect(screen.getByRole('option', { name: 'Français — Suisse' })).toBeInTheDocument()
  await userEvent.selectOptions(select, 'en-US')
  expect(i18n.language).toBe('en-US')
  expect(i18n.resolvedLanguage).toBe('en')
  expect(i18n.t('healthy')).toBe('Service healthy')
  expect(localStorage.getItem('ossie.culture')).toBe('en-US')
  expect(calls.some((c) => c.url.startsWith('/api/session'))).toBe(false)
  await userEvent.selectOptions(screen.getByRole('combobox'), 'fr-CH')
  expect(i18n.resolvedLanguage).toBe('fr')
})

test('connecté : la culture est aussi enregistrée sur le compte', async () => {
  const calls = renderSelector({ authenticated: true })
  await userEvent.selectOptions(screen.getByRole('combobox'), 'en-GB')
  await waitFor(() => {
    const put = calls.find((c) => c.url === '/api/session/culture')
    expect(put?.method).toBe('PUT')
    expect(put?.body).toEqual({ culture: 'en-GB' })
  })
})

test('culture de départ : mémorisée, ancienne langue relue, navigateur, puis fr-FR', () => {
  localStorage.clear()
  localStorage.setItem('ossie.lang', 'en')
  expect(detectCulture(['fr-CH'])).toBe('en-GB')
  localStorage.setItem('ossie.culture', 'fr-BE')
  expect(detectCulture(['en-US'])).toBe('fr-BE')
  localStorage.clear()
  expect(detectCulture(['en-US', 'fr-FR'])).toBe('en-US')
  expect(detectCulture(['fr-LU'])).toBe('fr-FR')
  expect(detectCulture(['de-DE'])).toBe('fr-FR')
  expect(cultureOf('fr')).toBe('fr-FR')
})

test('une culture dont la langue n’est pas traduite retombe sur l’anglais pour les textes', async () => {
  await i18n.changeLanguage('de-DE')
  expect(i18n.t('healthy')).toBe('Service healthy')
})
