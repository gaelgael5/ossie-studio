import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import { EnrichPanel } from './EnrichPanel'

const scope = (name: string, readonly: Record<string, unknown>, description = '') => ({
  name,
  business_name: '',
  description,
  concept: '',
  tags: [],
  readonly,
})

afterEach(() => vi.restoreAllMocks())

describe('Enrichissement — description de la source (bug f578d601)', () => {
  it('montre la valeur lue dans la source, marquée « de la source », sans la recopier dans le champ', async () => {
    vi.spyOn(api, 'getEnrichment').mockResolvedValue({
      path: 'DIM_CUSTOMER',
      title: 'DIM_CUSTOMER',
      object: scope('', { description: 'Comptes clients (commentaire Snowflake)', type: 'table' }),
      fields: [scope('ID', { type: 'NUMBER' }, 'Rédigée')],
    })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EnrichPanel spaceId="s" branchId="b" slug="snow" path="DIM_CUSTOMER" onClose={() => undefined} onSaved={() => undefined} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/Description de la source : Comptes clients \(commentaire Snowflake\)/)).toBeInTheDocument()
    expect(screen.getByText('de la source')).toBeInTheDocument()
    const [objectDescription] = screen.getAllByLabelText('Description métier')
    expect(objectDescription).toHaveValue('')
    // La clé reste listée en lecture seule seulement quand elle n'a pas de valeur montrée.
    expect(screen.getAllByText(/Lecture seule: type$/)).toHaveLength(2)
  })
})
