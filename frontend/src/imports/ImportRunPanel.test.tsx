import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { ImportsApi, ImportTrial, ReferentielImportDetail } from '../apiClient'
import { ApiRequestError } from '../errors'
import { ImportRunPanel } from './ImportRunPanel'

const TAG = { code: 'property_referentiel_unknown', property: 'pays', properties: ['pays'], referentiel: 'pays', title: 'Pays', value: 'XX' }
const REVIEW: ImportTrial = {
  ok: true,
  template_problems: [],
  lines: 4,
  new: 2,
  modified: 1,
  unchanged: 1,
  errors: 0,
  tagged: 2,
  refused: 0,
  tagged_lines: [
    { where: 'ligne 3', key: 'APP-02', kind: 'modified', tags: [{ ...TAG, value: 'ES' }], refused: false },
    { where: 'ligne 4', key: 'APP-03', kind: 'new', tags: [TAG], refused: false },
  ],
  differences: [],
}

function setup() {
  const run = vi.fn()
  run.mockRejectedValueOnce(
    new ApiRequestError({ error: 'import_review_required', error_args: { tagged: 2, report: REVIEW } }, 409),
  )
  run.mockResolvedValueOnce({
    ...REVIEW,
    refused: 1,
    tagged_lines: REVIEW.tagged_lines!.map((l) => ({ ...l, refused: l.where === 'ligne 3' })),
    deletion: 'keep',
    file: 'exemple.csv',
    revision: 'draft:2',
    run_id: 7,
    last_import: null,
  })
  const imports = { base: '/x', invalidates: [], runPath: () => '/run', run } as unknown as ImportsApi
  const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ImportRunPanel imports={imports} detail={detail} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return run
}

describe('Importer — lignes taguées (ticket 43478978)', () => {
  it('l’import s’arrête sur les lignes taguées ; la personne en refuse une, puis importe', async () => {
    const run = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (exemple.csv)' }))
    const review = await screen.findByRole('region', { name: 'Lignes taguées à vérifier' })
    expect(review).toHaveTextContent('pays : XX absente du référentiel Pays')
    expect(review).toHaveTextContent('APP-02')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(within(review).getByRole('button', { name: 'Importer toutes les lignes' })).toBeInTheDocument()
    await user.click(within(review).getByRole('checkbox', { name: 'Refuser la ligne 3 (APP-02)' }))
    await user.click(within(review).getByRole('button', { name: 'Importer (1 ligne refusée)' }))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(2))
    expect(run).toHaveBeenLastCalledWith('fichier', undefined, { refuse: ['ligne 3'] }, undefined)
    expect(await screen.findByText('1 refusée(s)')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Lignes taguées à vérifier' })).not.toBeInTheDocument()
  })
})

describe('Importer — import partiel (ticket e55c6b19)', () => {
  it('les lignes correctes sont écrites : l’écran dit combien sont en erreur et propose le CSV', async () => {
    const run = vi.fn().mockResolvedValueOnce({
      ok: false,
      partial: true,
      template_problems: [],
      lines: 3,
      new: 2,
      modified: 0,
      unchanged: 0,
      errors: 1,
      error_details: [{ where: 'ligne 3', code: 'carto_object_invalid', message: 'criticite invalide', field: '$.proprietes.criticite' }],
      differences: [],
      deletion: 'keep',
      file: 'f.csv',
      revision: 'draft:3',
      run_id: 8,
      last_import: null,
    })
    const errorsCsv = vi.fn().mockResolvedValue(new Blob(['ligne;message\r\n']))
    const imports = { base: '/x', invalidates: [], runPath: () => '/run', run, errorsCsv } as unknown as ImportsApi
    const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ImportRunPanel imports={imports} detail={detail} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (exemple.csv)' }))
    expect(await screen.findByText(/1 ligne en erreur n’a pas été importée|1 ligne en erreur n'a pas été importée/)).toBeInTheDocument()
    expect(screen.getByText(/Import de f\.csv enregistré/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Télécharger les erreurs/ })).toBeInTheDocument()
  })
})

describe('Supprimer les éléments créés par cet import (ticket e962319e)', () => {
  it('confirmé sur place, appelle le serveur, compte rendu « n supprimés » et gardés', async () => {
    const deleteCreated = vi.fn().mockResolvedValue({
      ...REVIEW,
      tagged: 0,
      tagged_lines: [],
      new: 0,
      modified: 0,
      unchanged: 0,
      lines: 0,
      deleted: 2,
      kept: 1,
      kept_in_use: 1,
      deletion: 'created',
      file: '',
      revision: 'draft:3',
      run_id: 9,
      last_import: null,
    })
    const imports = { base: '/x', invalidates: [], runPath: () => '/run', run: vi.fn(), deleteCreated } as unknown as ImportsApi
    const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ImportRunPanel imports={imports} detail={detail} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer les éléments créés par cet import' }))
    expect(deleteCreated).not.toHaveBeenCalled()
    const confirm = screen.getByRole('group', { name: 'Supprimer les éléments créés par cet import' })
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(deleteCreated).toHaveBeenCalledWith('fichier'))
    expect(await screen.findByText(/2 éléments créés par cet import supprimés/)).toBeInTheDocument()
    expect(screen.getAllByText(/gardé/).length).toBeGreaterThan(0)
  })

  it('sans le droit de modifier : pas d’icône', () => {
    const imports = { base: '/x', invalidates: [], runPath: () => '/run' } as unknown as ImportsApi
    const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ImportRunPanel imports={imports} detail={detail} readOnly />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.queryByRole('button', { name: 'Supprimer les éléments créés par cet import' })).not.toBeInTheDocument()
  })
})
