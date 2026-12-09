import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { BranchHistory } from './BranchHistory'

// Décision de Gael (ticket df547680) : au plafond de 5 000 commits, le serveur rend
// `has_more` faux ; l'écran dit alors que les commits plus anciens ne sont pas montrés.

const NODE = {
  sha: 'abcdef1234567890',
  row: 0,
  lane: 0,
  line: 'work-principale',
  kind: 'commit',
  number: null,
  label: null,
  subject: 'Premier',
  author: 'a@b.fr',
  date: '2026-12-01T10:00:00Z',
}
const LINE = { slug: 'work-principale', label: 'work/principale', kind: 'root', lane: 0, color: 0 }

function stubRailmap(page: { total: number; offset: number; limit: number; has_more: boolean }) {
  vi.stubGlobal('fetch', vi.fn(() => {
    const body = { lines: [LINE], nodes: [NODE], edges: [], ...page }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
}

function renderHistory() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BranchHistory spaceId="s1" />
    </QueryClientProvider>,
  )
}

const CAPPED = 'Les commits plus anciens ne sont pas montrés (au-delà de 5 000).'

afterEach(() => vi.unstubAllGlobals())

describe('BranchHistory : plafond de l’historique (ticket df547680)', () => {
  it('plafond atteint (has_more faux, total au-delà) : la phrase, pas de bouton', async () => {
    await i18n.changeLanguage('fr')
    stubRailmap({ total: 7200, offset: 0, limit: 5000, has_more: false })
    renderHistory()
    expect(await screen.findByText(CAPPED)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Plus ancien' })).toBeNull()
  })

  it('tout est affiché sous le plafond : ni phrase ni bouton', async () => {
    await i18n.changeLanguage('fr')
    stubRailmap({ total: 120, offset: 0, limit: 200, has_more: false })
    renderHistory()
    await screen.findAllByText('Premier', { exact: false })
    expect(screen.queryByText(CAPPED)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Plus ancien' })).toBeNull()
  })

  it('il en reste à charger : le bouton seul', async () => {
    await i18n.changeLanguage('fr')
    stubRailmap({ total: 900, offset: 0, limit: 200, has_more: true })
    renderHistory()
    expect(await screen.findByRole('button', { name: 'Plus ancien' })).toBeInTheDocument()
    expect(screen.queryByText(CAPPED)).toBeNull()
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    stubRailmap({ total: 7200, offset: 0, limit: 5000, has_more: false })
    renderHistory()
    expect(await screen.findByText('Older commits are not shown (beyond 5,000).')).toBeInTheDocument()
    await i18n.changeLanguage('fr')
  })
})
