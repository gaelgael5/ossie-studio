import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { CollectReport } from '../apiClient'
import { ReportCard } from './SourceDetailPage'

// Compte rendu de collecte : les avertissements (import externe non suivi, type
// introuvable) s'affichent à part des erreurs, le fichier ayant été lu (e98c93a1).

const REPORT: CollectReport = {
  source_commit: 'abcdef0123',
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
      <ReportCard report={report} rawExplorerHref="/raw" />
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

// Org Salesforce (ticket 8ee7db0e) : le compte rendu dit les appels d'API consommés,
// le quota restant, et l'arrêt quand la collecte a dû ménager le quota.
const ORG_REPORT: CollectReport = {
  source_commit: '',
  added: 50,
  modified: 0,
  deleted: 0,
  unchanged: 0,
  read: 50,
  retained: 50,
  duration_ms: 12,
  errors: [{ source: 'Secret__c', cause: 'sf_describe_refused', detail: '404 NOT_FOUND' }],
  notes: [{ source: 'Facture__c', cause: 'sf_record_type_values_unread', detail: 'Avoir : 404 NOT_FOUND' }],
  api_usage: { calls: 6, used: 900, limit: 1000, remaining: 100, reserve_percent: 10, stopped: false, refused: false, pending: 0 },
}

describe('ReportCard — org Salesforce', () => {
  it('dit les appels consommés et le quota restant, à la place du commit', () => {
    renderReport(ORG_REPORT)
    expect(screen.getByText(/Org lue/)).toBeInTheDocument()
    expect(
      screen.getByText('6 appels à l’API Salesforce · quota de l’org sur 24 heures : 100 restants sur 1000.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Code source au commit/)).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    // Objet non descriptible et valeurs non lues : causes dites en clair.
    expect(screen.getByText(/ne peut pas décrire cet objet/)).toBeInTheDocument()
    expect(screen.getByText(/Valeurs de picklist par record type non lues/)).toBeInTheDocument()
  })

  it('dit l’arrêt sur quota et le nombre d’objets en attente', () => {
    renderReport({ ...ORG_REPORT, api_usage: { ...ORG_REPORT.api_usage!, stopped: true, pending: 10 } })
    const stop = screen.getByRole('status')
    expect(within(stop).getByText(/Collecte arrêtée pour ménager le quota d’API de l’org \(réserve : 10 %\)/)).toBeInTheDocument()
    expect(within(stop).getByText(/10 objets sont en attente/)).toBeInTheDocument()
  })

  it('dit le refus de Salesforce quand c’est lui qui arrête la collecte', () => {
    renderReport({
      ...ORG_REPORT,
      api_usage: { ...ORG_REPORT.api_usage!, stopped: true, refused: true, pending: 1 },
    })
    const stop = screen.getByRole('status')
    expect(within(stop).getByText(/Salesforce a refusé un appel/)).toBeInTheDocument()
    expect(within(stop).getByText(/1 objet est en attente/)).toBeInTheDocument()
  })

  it('dit quand l’org n’a pas communiqué son quota', () => {
    renderReport({
      ...ORG_REPORT,
      api_usage: { ...ORG_REPORT.api_usage!, calls: 1, used: null, limit: null, remaining: null },
    })
    expect(screen.getByText('1 appel à l’API Salesforce · quota restant non communiqué par l’org.')).toBeInTheDocument()
  })

  it('garde le commit pour une source sans usage d’API', () => {
    renderReport(REPORT)
    expect(screen.getByText('Code source au commit abcdef0.')).toBeInTheDocument()
    expect(screen.queryByText(/Org lue/)).not.toBeInTheDocument()
  })
})

// Décision de Gael du 11/12/2026 (ticket 80ff1256) : une collecte dont un parseur ou une
// étape s'est arrêté sur une erreur imprévue est « réussie avec erreurs », badge sur la
// dernière collecte ; le code de retour de l'API ne change pas.
describe('ReportCard — réussie avec erreurs', () => {
  it.each(['plugin_crashed', 'step_crashed'])('badge quand le compte rendu porte %s', (cause) => {
    renderReport({ ...REPORT, errors: [...REPORT.errors, { source: 'csharp-modules', cause, detail: 'boum' }] })
    const badge = screen.getByText('Réussie avec erreurs')
    expect(badge).toHaveAttribute(
      'title',
      'Une partie de la collecte s’est arrêtée sur une erreur imprévue : le reste est inscrit. Voir les lignes en erreur.',
    )
  })

  it('pas de badge pour des fichiers en erreur ordinaires, ni sans erreur', () => {
    renderReport(REPORT)
    expect(screen.queryByText('Réussie avec erreurs')).not.toBeInTheDocument()
  })
})
