import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDetail } from '../apiClient'
import { ContractDescriptionSection } from './ContractDescriptionSection'

// Description d'un contrat (Gael, 07/12/2026 : « il manque un champ pour la description »).

// BlockNote ne tourne pas sous jsdom : une zone de texte tient lieu d'éditeur (écriture) et
// de rendu (lecture seule).
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({
    initial,
    label,
    editable = true,
    onChange,
  }: {
    initial: string
    label: string
    editable?: boolean
    onChange?: (markdown: string) => void
  }) {
    return editable ? (
      <textarea aria-label={label} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
    ) : (
      <div aria-label={`lecture ${label}`}>{initial}</div>
    )
  },
}))

const BASE = '/api/spaces/s1/branches/b1'

function contract(description: string): ContratDetail {
  return {
    key: 'CTR-A', name: 'A', format: 'openapi', domain: 'ventes', path: 'contrats/ventes.ctr-a.contrat.yaml',
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
    tags: [], tag_vocabulary: [], owner: null, description,
    versions: [], document_list: [], operations: [], flows: [],
  }
}

function setup(description: string, editable = true) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === `${BASE}/contrats/CTR-A/description` && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { description: string }
        puts.push(sent)
        body = contract(sent.description)
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ContractDescriptionSection spaceId="s1" branchId="b1" contract={contract(description)} editable={editable} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Description d’un contrat', () => {
  it('sans description : « Ajouter une description », écrite puis enregistrée', async () => {
    const puts = setup('')
    const user = userEvent.setup()
    expect(screen.getByText('Aucune description.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ajouter une description' }))
    await user.type(await screen.findByRole('textbox', { name: 'Description' }), 'Les commandes en ligne.')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ description: 'Les commandes en ligne.' }]))
  })

  it('une description s’affiche en Markdown ; « Annuler » n’écrit rien', async () => {
    const puts = setup('## Pour qui\n\nLa logistique.')
    const user = userEvent.setup()
    expect(await screen.findByLabelText('lecture Description')).toHaveTextContent('Pour qui')
    await user.click(screen.getByRole('button', { name: 'Modifier la description' }))
    await user.click(await screen.findByRole('button', { name: 'Annuler' }))
    expect(puts).toEqual([])
    expect(await screen.findByLabelText('lecture Description')).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : lecture seule', () => {
    setup('', false)
    expect(screen.getByText('Aucune description.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter une description' })).toBeNull()
  })
})
