import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDetail } from '../apiClient'
import { ContractTagsSection } from './ContractTagsSection'

// Ticket c4377242 (epic 7eb448d6) : tags gouvernés d'un contrat, et tags hérités du raw.

const BASE = '/api/spaces/s1/branches/b1/contrats/CTR-A'

function contract(tags: { tag: string; known: boolean }[]): ContratDetail {
  return {
    key: 'CTR-A', name: 'A', format: 'openapi', domain: 'ventes', path: 'contrats/ventes.ctr-a.contrat.yaml',
    versions_deposited: 0, versions_raw: 1, versions_signaled: 0, documents: 0, problems: [], state: null,
    tags, tag_vocabulary: ['donnees/personnelles', 'technique/api'],
    versions: [], document_list: [], operations: [], flows: [],
  }
}

function setup({
  tags = [] as { tag: string; known: boolean }[],
  editable = true,
  inherited = [] as { tag: string; versions: string[] }[],
  refuse = null as null | object,
} = {}) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      if (path === `${BASE}/tags-herites`) return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ tags: inherited })) })
      if (path === `${BASE}/tags` && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { tags: string[] }
        puts.push(sent)
        if (refuse) return Promise.resolve({ ok: false, status: 422, text: () => Promise.resolve(JSON.stringify(refuse)) })
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(contract(sent.tags.map((tag) => ({ tag, known: true }))))) })
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ContractTagsSection spaceId="s1" branchId="b1" contract={contract(tags)} editable={editable} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Tags d’un contrat', () => {
  it('ajoute un tag du vocabulaire', async () => {
    const puts = setup()
    const user = userEvent.setup()
    expect(screen.getByText('Aucun tag posé sur ce contrat.')).toBeInTheDocument()
    const add = screen.getByRole('button', { name: 'Ajouter le tag' })
    expect(add).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'technique/api')
    await user.click(add)
    await waitFor(() => expect(puts).toEqual([{ tags: ['technique/api'] }]))
  })

  it('retire un tag ; un tag sorti du vocabulaire est signalé', async () => {
    const puts = setup({ tags: [{ tag: 'technique/api', known: true }, { tag: 'ancien/tag', known: false }] })
    const user = userEvent.setup()
    expect(screen.getByTitle(/plus dans le vocabulaire/)).toHaveTextContent('ancien/tag')
    // Le vocabulaire ne propose que ce qui n'est pas encore posé.
    expect(screen.queryByRole('option', { name: 'technique/api' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer le tag technique/api' }))
    await waitFor(() => expect(puts).toEqual([{ tags: ['ancien/tag'] }]))
  })

  it('hérités des versions : en lecture, avec leurs versions', async () => {
    setup({ inherited: [{ tag: 'technique/service', versions: ['v1', 'v2'] }] })
    expect(await screen.findByText('technique/service')).toBeInTheDocument()
    expect(screen.getByText('(versions : v1, v2)')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer le tag technique/service' })).not.toBeInTheDocument()
  })

  it('refus du serveur : message traduit', async () => {
    setup({ refuse: { error: 'contract_tag_unknown', error_args: { detail: 'technique/api' } } })
    const user = userEvent.setup()
    await user.selectOptions(screen.getByLabelText('Tag à ajouter'), 'technique/api')
    await user.click(screen.getByRole('button', { name: 'Ajouter le tag' }))
    expect(await screen.findByText('Le tag « technique/api » n’est pas dans le vocabulaire de la Gouvernance.')).toBeInTheDocument()
  })

  it('sans contrats:write : lecture seule', () => {
    setup({ editable: false, tags: [{ tag: 'technique/api', known: true }] })
    expect(screen.getByText('technique/api')).toBeInTheDocument()
    expect(screen.queryByLabelText('Tag à ajouter')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Retirer le tag/ })).not.toBeInTheDocument()
  })
})
