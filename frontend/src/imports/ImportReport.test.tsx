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
          { where: 'ligne 3', code: 'object_key_invalid', message: 'smo', path: null, expected: null, field: '' },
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
    'ligne 3 — clé invalide : majuscules, chiffres et tirets simples (ex. SMO, APP-01) : smo',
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
    { where: 'ligne 3', code: 'template_conversion', message: '', path: '$.Delai', expected: 'integer', field: '' },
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
    lines: 807,
    errors: 802,
    error_details: [
      { where: 'ligne 3', code: 'carto_object_invalid', message: message.replace('…', 'PUDO-MESSENGER'), path: null, expected: null, field: '$.cible', value: 'PUDO-MESSENGER' },
      { where: 'ligne 3', code: 'carto_object_invalid', message: 'La source AMS-PUDO…', path: null, expected: null, field: '$.source', value: 'AMS-PUDO' },
    ],
    error_groups: [
      { code: 'carto_object_invalid', field: '$.cible', message, lines: 640, count: 640, distinct: 38, values: [{ value: 'PUDO-MESSENGER', count: 24, where: 'ligne 3' }, { value: 'AMS-PUDO', count: 19, where: 'ligne 4' }] },
      { code: 'carto_object_invalid', field: '$.source', message: "La source … n'existe ni dans l'espace", lines: 12, count: 12, distinct: 1, values: [{ value: 'AMS-PUDO', count: 12, where: 'ligne 3' }] },
    ],
  }

  it('un bloc par groupe, le plus grand d’abord : lignes, valeurs distinctes, valeurs fréquentes ; les lignes se déplient', async () => {
    render(<ImportReport report={report} />)
    const groups = screen.getByLabelText('Erreurs regroupées')
    const [first, second] = within(groups).getAllByRole('region')
    expect(first).toHaveTextContent(message)
    expect(first).toHaveTextContent('cible · 640 lignes · 38 valeurs distinctes')
    expect(first).toHaveTextContent('PUDO-MESSENGER ×24')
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
          lines: 807,
          errors: 802,
          diagnosis: {
            field: 'cible',
            lines: 640,
            produced: ['PUDO-MESSENGER', 'AMS-PUDO'],
            existing: [{ type: 'application', title: 'Application', count: 120, keys: ['APP-AMS-PUDO', 'APP-PUDO-MESSENGER'] }],
            near: [
              { value: 'PUDO-MESSENGER', match: 'application/APP-PUDO-MESSENGER', how: 'prefix', part: 'APP-' },
              { value: 'AMS-PUDO', match: 'application/APP-AMS-PUDO', how: 'prefix', part: 'APP-' },
            ],
            common: { how: 'prefix', count: 2, of: 2, part: 'APP-' },
          },
        }}
      />,
    )
    const box = screen.getByRole('region', { name: 'Diagnostic' })
    expect(box).toHaveTextContent('Diagnostic — cible introuvable sur 640 lignes')
    expect(box).toHaveTextContent('Les clés existantes ont le préfixe « APP- » en plus (2 rapprochements sur 2).')
    expect(box).toHaveTextContent('Application (120) : APP-AMS-PUDO, APP-PUDO-MESSENGER')
    expect(within(box).getByRole('list', { name: 'Rapprochements' })).toHaveTextContent('PUDO-MESSENGER → application/APP-PUDO-MESSENGER (préfixe « APP- » en plus)')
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
    'CR2-3752 : cible actuelle application/SAGE, le fichier donne application/CRM ; dessinée dans le modèle Paiements. Relation encore utilisée : elle n’est pas remplacée.'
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
      { where: 'ligne 3', code: 'import_relation_ends_in_use', message: inUse, path: null, expected: null, field: 'cible', key: 'CR2-3752' },
    ],
    error_groups: [
      { code: 'import_relation_ends_in_use', field: 'cible', message: inUse, lines: 1, count: 1, distinct: 1, values: [{ value: 'CRM', count: 1, where: 'ligne 3' }] },
    ],
    differences: [
      { key: 'CR2-3751', kind: 'replaced', where: 'ligne 2', changes: [{ property: 'cible', before: 'application/SAGE', after: 'application/CRM' }] },
      { key: 'CR2-3754', kind: 'modified', where: 'ligne 4', changes: [{ property: 'nom', before: 'A', after: 'B' }] },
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
    expect(replaced).toHaveTextContent('CR2-3751 (ligne 2) — remplacée cible : application/SAGE → application/CRM')
    expect(modified).not.toHaveTextContent('remplacée')
  })

  it('relation encore utilisée : le groupe a le libellé, la ligne dit le bout, d’où à où, et le modèle', async () => {
    render(<ImportReport report={report} />)
    const group = within(screen.getByLabelText('Erreurs regroupées')).getByRole('region')
    expect(group).toHaveTextContent('relation encore utilisée : sa source ou sa cible ne peut pas être remplacée')
    await userEvent.setup().click(within(group).getByRole('button', { name: 'Voir les lignes (1)' }))
    expect(within(group).getByText(/ligne 3/).closest('li')).toHaveTextContent(inUse)
  })

  it('aucune relation remplacée (référentiel, ou bouts inchangés) : pas de compteur', () => {
    render(<ImportReport report={{ ...report, replaced: 0 }} />)
    expect(screen.queryByText(/remplacée\(s\)/)).not.toBeInTheDocument()
  })
})
