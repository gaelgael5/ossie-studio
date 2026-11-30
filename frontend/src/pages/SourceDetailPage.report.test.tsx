import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { CollectReport } from '../apiClient'
import { ReportCard } from './SourceDetailPage'

// Compte rendu de collecte : les avertissements (import externe non suivi, type
// introuvable) s'affichent à part des erreurs, le fichier ayant été lu (e98c93a1).

const REPORT: CollectReport = {
  source_commit: 'abcdef0123',
  local_commit: '1234567abc',
  added: 3,
  modified: 0,
  deleted: 0,
  unchanged: 0,
  read: 3,
  retained: 3,
  duration_ms: 12,
  errors: [{ source: 'soap/v2.wsdl', cause: 'wsdl20_unsupported', detail: 'WSDL 2.0' }],
  notes: [
    { source: 'soap/commandes.wsdl', cause: 'external_import', detail: 'types/commun.xsd' },
    { source: 'api/schema.graphql', cause: 'unresolved_type', detail: 'Money' },
  ],
}

function renderReport(report: CollectReport) {
  return render(
    <MemoryRouter>
      <ReportCard report={report} publishHref="/publish" rawExplorerHref="/raw" />
    </MemoryRouter>,
  )
}

describe('ReportCard — avertissements', () => {
  it('liste les avertissements à part des erreurs, avec leur cause traduite', () => {
    renderReport(REPORT)
    const notes = screen.getByRole('region', { name: 'Avertissements' })
    expect(within(notes).getByText('soap/commandes.wsdl')).toBeInTheDocument()
    expect(within(notes).getByText('types/commun.xsd')).toBeInTheDocument()
    expect(within(notes).getByText(/Import externe non suivi/)).toBeInTheDocument()
    expect(within(notes).getByText(/Type introuvable dans le contrat/)).toBeInTheDocument()
    expect(within(notes).queryByText('soap/v2.wsdl')).not.toBeInTheDocument()
    expect(screen.getByText(/WSDL 2.0 n’est pas pris en charge/)).toBeInTheDocument()
  })

  it('n’affiche rien sans avertissement (ancien compte rendu sans « notes »)', () => {
    const old: CollectReport = { ...REPORT, errors: [] }
    delete old.notes
    renderReport(old)
    expect(screen.queryByRole('region', { name: 'Avertissements' })).not.toBeInTheDocument()
  })
})
