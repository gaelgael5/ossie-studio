import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RawContractDetail, RawContractOperation } from '../apiClient'
import { ContractReadableView } from './RawContractPage'

// Ticket 59235e4e : une opération placée par un attribut de route maison montre une
// pastille avec son nom, et la description de sa classe en infobulle.

function op(path: string, mark?: RawContractOperation['route_attribute']): RawContractOperation {
  return {
    method: 'GET', path, summary: '', description: '', operation_id: '', tags: [], deprecated: false,
    parameters: [], body: null, responses: [], ...(mark ? { route_attribute: mark } : {}),
  }
}

function view(operations: RawContractOperation[]): NonNullable<RawContractDetail['readable']> {
  return {
    openapi: '3.1.0', title: 'Books', version: '0.0.0', description: '', servers: [],
    operations, objects: [], schemas: {},
  }
}

describe('Pastille de l’attribut de route maison', () => {
  it('nom dans la liste et dans l’action ouverte, description en infobulle', () => {
    const mark = { name: 'CatalogRoute', description: 'Listed in the public catalog.', inferred: false }
    render(<ContractReadableView view={view([op('/books/{id}', mark), op('/health')])} onOpenObject={vi.fn()} />)
    const pills = screen.getAllByText('CatalogRoute')
    // Une dans la liste des actions, une dans l'en-tête de l'action ouverte.
    expect(pills).toHaveLength(2)
    for (const pill of pills) expect(pill).toHaveAttribute('title', 'Listed in the public catalog.')
    const other = screen.getByRole('button', { name: /\/health/ })
    expect(within(other).queryByText('CatalogRoute')).not.toBeInTheDocument()
  })

  it('sans description : l’infobulle le dit ; retenu sur son nom : l’infobulle le dit aussi', () => {
    const mark = { name: 'ArchiveRoute', description: '', inferred: true }
    render(<ContractReadableView view={view([op('/archive', mark)])} onOpenObject={vi.fn()} />)
    const [pill] = screen.getAllByText('ArchiveRoute')
    expect(pill).toHaveAttribute(
      'title',
      'Adresse placée par l’attribut ArchiveRoute du code. '
        + 'Attribut retenu sur son seul nom : sa classe n’est pas dans la source.',
    )
  })

  it('sans attribut maison : aucune pastille', () => {
    render(<ContractReadableView view={view([op('/plain')])} onOpenObject={vi.fn()} />)
    expect(screen.queryByTitle(/attribut/i)).not.toBeInTheDocument()
  })
})
