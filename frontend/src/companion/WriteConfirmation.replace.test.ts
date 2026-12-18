import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import type { WriteRequest } from './CompanionProvider'
import { replacesContractDescription } from './WriteConfirmation'

// Ticket 17e78b64 : la confirmation d'une écriture de la description signale qu'elle remplace
// celle déjà renseignée, d'après la fiche du contrat chargée par l'écran.

function request(args: Record<string, unknown>, tool = 'patch_document'): WriteRequest {
  return { id: 'c1', tool, arguments: args, destructive: false }
}

const PATCH = {
  document_type: 'contrat',
  identity: { key: 'CTR-A' },
  operations: [{ op: 'set', path: '$.description', value: 'Nouvelle.' }],
}

function client(description: string | null): QueryClient {
  const queries = new QueryClient()
  queries.setQueryData(['contrat', 's1', 'b1', 'CTR-A'], { key: 'CTR-A', description })
  return queries
}

describe('remplacement de la description', () => {
  it('description déjà renseignée : signalé', () => {
    expect(replacesContractDescription(request(PATCH), client('Ancienne.'))).toBe(true)
  })

  it('description vide, autre champ, autre outil ou autre contrat : rien', () => {
    expect(replacesContractDescription(request(PATCH), client(''))).toBe(false)
    const other = { ...PATCH, operations: [{ op: 'set', path: '$.nom', value: 'x' }] }
    expect(replacesContractDescription(request(other), client('Ancienne.'))).toBe(false)
    expect(replacesContractDescription(request(PATCH, 'write_documents'), client('Ancienne.'))).toBe(false)
    const elsewhere = { ...PATCH, identity: { key: 'CTR-B' } }
    expect(replacesContractDescription(request(elsewhere), client('Ancienne.'))).toBe(false)
  })
})
