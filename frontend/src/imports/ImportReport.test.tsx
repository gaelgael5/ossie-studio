import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ImportReport } from './ImportReport'
import type { ImportTrial } from '../apiClient'

// Ticket a38d1278 : les erreurs d'un objet de cartographie importé disent la règle.
it('clé invalide et valeur refusée : expliquées, avec la valeur en cause', () => {
  render(
    <ImportReport
      report={{
        ok: false,
        template_problems: [],
        lines: 2,
        errors: 2,
        error_details: [
          { where: 'ligne 3', code: 'object_key_invalid', message: 'crm', path: null, expected: null, field: '' },
          {
            where: 'ligne 15',
            code: 'property_invalid',
            message: "'true' is not of type 'boolean'",
            path: null,
            expected: null,
            field: 'application_phare',
          },
        ],
      }}
    />,
  )
  expect(screen.getByText(/ligne 3/).closest('li')).toHaveTextContent(
    'ligne 3 — clé invalide : majuscules, chiffres et tirets simples (ex. CRM, APP-01) : crm',
  )
  expect(screen.getByText(/ligne 15/).closest('li')).toHaveTextContent(
    "ligne 15 — valeur refusée par le type de la propriété (application_phare) : 'true' is not of type 'boolean'",
  )
})

// Ticket 1612cce4 : un refus du document porte le message de l'écriture commune (le
// même que par MCP) ; une erreur du template garde son libellé.
const REPORT = {
  ok: false,
  template_problems: [],
  lines: 2,
  new: 0,
  modified: 0,
  unchanged: 0,
  errors: 2,
  error_details: [
    {
      where: 'ligne 2',
      code: 'carto_object_invalid',
      message: 'criticite doit être une valeur parmi haute, basse ; reçu "moyenne".',
      path: null,
      expected: null,
      field: '$.proprietes.criticite',
    },
    { where: 'ligne 3', code: 'template_conversion', message: '', path: '$.Reduction', expected: 'integer', field: '' },
  ],
  differences: [],
} as unknown as ImportTrial

describe('ImportReport', () => {
  it('affiche le message de l’écriture commune, et le libellé d’une erreur du template', () => {
    render(<ImportReport report={REPORT} />)
    const items = screen.getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('ligne 2 — criticite doit être une valeur parmi haute, basse ; reçu "moyenne".')
    expect(items[0]).not.toHaveTextContent('carto_object_invalid')
    expect(items[1]).toHaveTextContent('conversion impossible')
  })
})

describe('erreurs regroupées par cause et par valeur (ticket 6a8b5e78)', () => {
  const message = "La cible … n'existe ni dans l'espace ni dans la liste envoyée (désigner un objet par type/CLÉ, ex. application/APP-01)."
  const report: ImportTrial = {
    ok: false,
    template_problems: [],
    lines: 600,
    errors: 595,
    error_details: [
      { where: 'ligne 3', code: 'carto_object_invalid', message: message.replace('…', 'RELANCE-PANIER'), path: null, expected: null, field: '$.cible', value: 'RELANCE-PANIER' },
      { where: 'ligne 3', code: 'carto_object_invalid', message: 'La source MAGASIN…', path: null, expected: null, field: '$.source', value: 'MAGASIN' },
    ],
    error_groups: [
      { code: 'carto_object_invalid', field: '$.cible', message, lines: 450, count: 450, distinct: 38, values: [{ value: 'RELANCE-PANIER', count: 24, where: 'ligne 3' }, { value: 'MAGASIN', count: 19, where: 'ligne 4' }] },
      { code: 'carto_object_invalid', field: '$.source', message: "La source … n'existe ni dans l'espace", lines: 12, count: 12, distinct: 1, values: [{ value: 'MAGASIN', count: 12, where: 'ligne 3' }] },
    ],
  }

  it('un bloc par groupe, le plus grand d’abord : lignes, valeurs distinctes, valeurs fréquentes ; les lignes se déplient', async () => {
    render(<ImportReport report={report} />)
    const groups = screen.getByLabelText('Erreurs regroupées')
    const [first, second] = within(groups).getAllByRole('region')
    expect(first).toHaveTextContent(message)
    expect(first).toHaveTextContent('cible · 450 lignes · 38 valeurs distinctes')
    expect(first).toHaveTextContent('RELANCE-PANIER ×24')
    expect(first).toHaveTextContent('et 36 autre(s)')
    expect(second).toHaveTextContent('source · 12 lignes · 1 valeur distincte')
    expect(screen.queryByRole('list', { name: 'Erreurs du template' })).not.toBeInTheDocument()
    await userEvent.setup().click(within(first).getByRole('button', { name: 'Voir les lignes (1)' }))
    expect(within(first).getByRole('list', { name: 'Erreurs du template' })).toHaveTextContent('ligne 3')
  })
})

describe('diagnostic d’ensemble des extrémités introuvables (ticket 94ad0499)', () => {
  it('constat commun, clés produites face aux clés existantes, rapprochements', () => {
    render(
      <ImportReport
        report={{
          ok: false,
          template_problems: [],
          lines: 600,
          errors: 595,
          diagnosis: {
            field: 'cible',
            lines: 450,
            produced: ['RELANCE-PANIER', 'MAGASIN'],
            existing: [{ type: 'application', title: 'Application', count: 120, keys: ['APP-MAGASIN', 'APP-RELANCE-PANIER'] }],
            near: [
              { value: 'RELANCE-PANIER', match: 'application/APP-RELANCE-PANIER', how: 'prefix', part: 'APP-' },
              { value: 'MAGASIN', match: 'application/APP-MAGASIN', how: 'prefix', part: 'APP-' },
            ],
            common: { how: 'prefix', count: 2, of: 2, part: 'APP-' },
          },
        }}
      />,
    )
    const box = screen.getByRole('region', { name: 'Diagnostic' })
    expect(box).toHaveTextContent('Diagnostic — cible introuvable sur 450 lignes')
    expect(box).toHaveTextContent('Les clés existantes ont le préfixe « APP- » en plus (2 rapprochements sur 2).')
    expect(box).toHaveTextContent('Application (120) : APP-MAGASIN, APP-RELANCE-PANIER')
    expect(within(box).getByRole('list', { name: 'Rapprochements' })).toHaveTextContent('RELANCE-PANIER → application/APP-RELANCE-PANIER (préfixe « APP- » en plus)')
  })
})

describe('compte rendu des erreurs en CSV (ticket 941de5c4)', () => {
  it('« Télécharger les erreurs (CSV) » récupère le fichier et le propose sous son nom', async () => {
    const fetchCsv = vi.fn(() => Promise.resolve(new Blob(['ligne;message\n'], { type: 'text/csv' })))
    const created = vi.fn(() => 'blob:x')
    URL.createObjectURL = created
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    render(<ImportReport report={{ ok: false, template_problems: [], lines: 3, errors: 2 }} download={{ fetch: fetchCsv, name: 'erreurs-fichier.csv' }} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Télécharger les erreurs (CSV)' }))
    expect(fetchCsv).toHaveBeenCalled()
    expect(created).toHaveBeenCalled()
    expect(click).toHaveBeenCalled()
    click.mockRestore()
  })

  it('aucune erreur : pas de bouton', () => {
    render(<ImportReport report={{ ok: true, template_problems: [], lines: 3, errors: 0 }} download={{ fetch: vi.fn(), name: 'x.csv' }} />)
    expect(screen.queryByRole('button', { name: 'Télécharger les erreurs (CSV)' })).not.toBeInTheDocument()
  })
})

// Décision de Gael (ticket a05d54fb) : un en-tête en double est renommé, le compte rendu le dit.
describe('notes de lecture du fichier (ticket a05d54fb)', () => {
  it('colonne renommée : la note nomme l’en-tête, le nouveau nom et le rang', () => {
    const note = { code: 'header_renamed' as const, column: 'date', renamed: 'date_2', position: 4 }
    render(<ImportReport report={{ ok: true, template_problems: [], lines: 1, reading_notes: [note] }} />)
    const notes = screen.getByRole('list', { name: 'Notes de lecture du fichier' })
    expect(notes).toHaveTextContent('Colonne 4 : l’en-tête « date » est en double, la colonne est lue sous le nom « date_2 ».')
  })

  it.each([
    [[3], 1, 'Ligne 3 : des cellules après la colonne 2, la dernière de l’en-tête, ne sont pas lues.'],
    [[3, 7], 2, 'Lignes 3, 7 : des cellules après la colonne 2, la dernière de l’en-tête, ne sont pas lues.'],
    [[2, 3, 4, 5, 6], 6, 'Lignes 2, 3, 4, 5, 6 et 1 autre : des cellules après la colonne 2, la dernière de l’en-tête, ne sont pas lues.'],
    [[2, 3, 4, 5, 6], 8, 'Lignes 2, 3, 4, 5, 6 et 3 autres : des cellules après la colonne 2, la dernière de l’en-tête, ne sont pas lues.'],
  ])('cellules en trop (lignes %j) : la note dit les lignes (décision de Gael, ticket bc637374)', (lines, count, text) => {
    const note = { code: 'extra_cells' as const, lines, count, columns: 2 }
    render(<ImportReport report={{ ok: true, template_problems: [], lines: 1, reading_notes: [note] }} />)
    const notes = screen.getByRole('list', { name: 'Notes de lecture du fichier' })
    expect(notes).toHaveTextContent(text)
  })

  it('aucun renommage : pas de note', () => {
    render(<ImportReport report={{ ok: true, template_problems: [], lines: 1, reading_notes: [] }} />)
    expect(screen.queryByRole('list', { name: 'Notes de lecture du fichier' })).not.toBeInTheDocument()
  })
})

// Ticket 91d9830f : à l'import, une relation dont la source ou la cible change est
// remplacée ; l'essai la compte à part, « pour que la personne les voie avant d'importer ».
describe('relations remplacées (ticket 91d9830f)', () => {
  const inUse =
    'Le fichier déplace la cible de FLX-0102 de application/TRESO vers application/CRM. L’import ne la remplace pas : elle est dessinée dans le modèle Virements, dont le trait relie encore l’ancienne cible. Cochez « forcer » pour la remplacer quand même : les modèles garderont l’ancien trait, à corriger à la main.'
  const report: ImportTrial = {
    ok: false,
    partial: true,
    template_problems: [],
    lines: 3,
    new: 0,
    modified: 1,
    replaced: 1,
    unchanged: 0,
    errors: 1,
    error_details: [
      { where: 'ligne 3', code: 'import_relation_ends_in_use', message: inUse, path: null, expected: null, field: 'cible', key: 'FLX-0102' },
    ],
    error_groups: [
      { code: 'import_relation_ends_in_use', field: 'cible', message: inUse, lines: 1, count: 1, distinct: 1, values: [{ value: 'CRM', count: 1, where: 'ligne 3' }] },
    ],
    differences: [
      { key: 'FLX-0101', kind: 'replaced', where: 'ligne 2', changes: [{ property: 'cible', before: 'application/TRESO', after: 'application/CRM' }] },
      { key: 'FLX-0104', kind: 'modified', where: 'ligne 4', changes: [{ property: 'nom', before: 'A', after: 'B' }] },
    ],
  }

  it('compteur « remplacée(s) » à part des modifiées, et la différence marquée « remplacée »', () => {
    render(<ImportReport report={report} />)
    expect(screen.getByText('1 remplacée(s)')).toHaveAttribute(
      'title',
      'Relations dont la source ou la cible change : remplacées sous la même clé.',
    )
    expect(screen.getByText('1 modifiée(s)')).toBeInTheDocument()
    const differences = screen.getByRole('list', { name: 'Différences avec les valeurs actuelles' })
    const [replaced, modified] = within(differences).getAllByRole('listitem')
    expect(replaced).toHaveTextContent('FLX-0101 (ligne 2) — remplacée cible : application/TRESO → application/CRM')
    expect(modified).not.toHaveTextContent('remplacée')
  })

  it('compte rendu sans liste des forçables (journal d’avant 976a3dc3) : le groupe a le libellé, la ligne dit le bout, d’où à où, et le modèle', async () => {
    render(<ImportReport report={report} />)
    const group = within(screen.getByLabelText('Erreurs regroupées')).getByRole('region')
    expect(group).toHaveTextContent('relation encore utilisée dont le fichier change la source ou la cible : remplaçable en la forçant')
    await userEvent.setup().click(within(group).getByRole('button', { name: 'Voir les lignes (1)' }))
    expect(within(group).getByText(/ligne 3/).closest('li')).toHaveTextContent(inUse)
  })

  it('aucune relation remplacée (référentiel, ou bouts inchangés) : pas de compteur', () => {
    render(<ImportReport report={{ ...report, replaced: 0 }} />)
    expect(screen.queryByText(/remplacée\(s\)/)).not.toBeInTheDocument()
  })
})

describe('forcer les relations encore utilisées (ticket 976a3dc3)', () => {
  const message = (key: string) =>
    `Le fichier déplace la cible de ${key} de application/TRESO vers application/CRM. L’import ne la remplace pas : elle est dessinée dans le modèle Virements.`
  const report: ImportTrial = {
    ok: false,
    partial: true,
    template_problems: [],
    lines: 3,
    new: 0,
    modified: 0,
    replaced: 1,
    unchanged: 0,
    errors: 1,
    forced: 1,
    error_details: [
      { where: 'ligne 3', code: 'import_relation_ends_in_use', message: message('FLX-0103'), path: null, expected: null, field: 'cible', key: 'FLX-0103' },
    ],
    error_groups: [
      { code: 'import_relation_ends_in_use', field: 'cible', message: message('…'), lines: 1, count: 1, distinct: 1, values: [] },
    ],
    forceable_lines: [
      { where: 'ligne 2', key: 'FLX-0102', field: 'cible', message: message('FLX-0102'), forced: true },
      { where: 'ligne 3', key: 'FLX-0103', field: 'cible', message: message('FLX-0103'), forced: false },
    ],
  }

  it('une case par relation, visible sans rien déplier, et le message ; pas de second bloc parmi les erreurs', async () => {
    const onToggle = vi.fn()
    render(<ImportReport report={report} force={{ forced: new Set(['FLX-0102']), onToggle, onAll: vi.fn() }} />)
    const block = screen.getByRole('region', { name: '2 relations encore utilisées changent de source ou de cible : vous pouvez les remplacer quand même' })
    expect(within(block).getByRole('checkbox', { name: 'Forcer le remplacement de FLX-0102 (ligne 2)' })).toBeChecked()
    const second = within(block).getByRole('checkbox', { name: 'Forcer le remplacement de FLX-0103 (ligne 3)' })
    expect(second).not.toBeChecked()
    expect(second.closest('li')).toHaveTextContent(message('FLX-0103'))
    expect(screen.queryByLabelText('Erreurs regroupées')).not.toBeInTheDocument()
    expect(screen.getByText('1 forcée')).toBeInTheDocument()
    await userEvent.setup().click(second)
    expect(onToggle).toHaveBeenCalledWith('FLX-0103')
  })

  it('« Tout forcer » envoie toutes les clés de la liste, puis se grise quand tout est coché', async () => {
    const onAll = vi.fn()
    const { rerender } = render(<ImportReport report={report} force={{ forced: new Set(['FLX-0102']), onToggle: vi.fn(), onAll }} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Tout forcer' }))
    expect(onAll).toHaveBeenCalledWith(['FLX-0102', 'FLX-0103'])
    rerender(<ImportReport report={report} force={{ forced: new Set(['FLX-0102', 'FLX-0103']), onToggle: vi.fn(), onAll }} />)
    expect(screen.getByRole('button', { name: 'Tout forcer' })).toBeDisabled()
  })

  it('sans choix possible (import fait) : les relations forcées sont marquées, pas de case', () => {
    render(<ImportReport report={report} after />)
    const block = screen.getByRole('region', { name: '2 relations encore utilisées dont le fichier change la source ou la cible' })
    expect(within(block).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(block).getByText('forcée').closest('li')).toHaveTextContent('ligne 2')
  })
})
