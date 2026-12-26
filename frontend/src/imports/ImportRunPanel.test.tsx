import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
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

// Ticket 3 bis (epic 55308e93) : l'essai annonce ce que les droits par type refuseraient.
describe('Importer — droits par type annoncés par l’essai (ticket 3 bis)', () => {
  const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
  const trialOf = (extra: Partial<ImportTrial>): ImportTrial => ({ ok: true, template_problems: [], new: 12, modified: 3, ...extra })

  function show(trial: ImportTrial | null, run = vi.fn(), typeTitle?: string) {
    const imports = { base: '/x', invalidates: [], runPath: () => '/run', run } as unknown as ImportsApi
    return render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ImportRunPanel imports={imports} detail={detail} trial={trial} typeTitle={typeTitle} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }
  const doExample = () => screen.getByRole('button', { name: 'Importer le fichier d’exemple (exemple.csv)' })

  it('forbidden_actions create : bandeau avec le nombre, import réel désactivé avec la raison en infobulle', () => {
    show(trialOf({ forbidden_actions: ['create'] }))
    expect(screen.getByRole('status', { name: /serait refusé par vos droits/ })).toHaveTextContent(
      'Vous n’avez pas le droit de créer des objets de ce type : 12 créations seraient refusées.',
    )
    expect(doExample()).toBeDisabled()
    expect(doExample()).toHaveAttribute('title', expect.stringContaining('vos droits sur ce type'))
    expect(screen.getByRole('button', { name: 'Importer un fichier…' })).toBeDisabled()
  })

  it('plusieurs actions : une phrase par action, modifier compte aussi les remplacées', () => {
    show(trialOf({ forbidden_actions: ['update', 'delete'], replaced: 1, deleted: 1 }))
    const banner = screen.getByRole('status', { name: /serait refusé/ })
    expect(banner).toHaveTextContent('4 modifications seraient refusées')
    expect(banner).toHaveTextContent('1 suppression serait refusée')
  })

  it('liste vide, absente ou pas d’essai : rien ne s’affiche, l’import reste permis', () => {
    for (const trial of [trialOf({ forbidden_actions: [] }), trialOf({}), null]) {
      const { unmount } = show(trial)
      expect(screen.queryByRole('status', { name: /serait refusé/ })).not.toBeInTheDocument()
      expect(doExample()).toBeEnabled()
      unmount()
    }
  })

  it('un 403 kind_forbidden de l’import réel dit l’action et le titre du type, pas un code', async () => {
    const run = vi.fn().mockRejectedValueOnce(
      new ApiRequestError({ error: 'kind_forbidden', error_args: { kind: 'cartographie-objet:livre', action: 'create' } }, 403),
    )
    show(null, run, 'Livre')
    await userEvent.setup().click(doExample())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Import refusé : votre profil ne permet pas de créer sur le type « Livre ». Rien n’a été écrit.')
    expect(alert).not.toHaveTextContent('kind_forbidden')
    expect(alert).not.toHaveTextContent('cartographie-objet')
  })
})

describe('Importer — le CSV des erreurs suit ce que l’import a utilisé (ticket E7)', () => {
  const PARTIAL = {
    ok: false,
    partial: true,
    template_problems: [],
    lines: 3,
    new: 2,
    modified: 0,
    unchanged: 0,
    errors: 1,
    error_details: [{ where: 'ligne 3', code: 'carto_object_invalid', message: 'prix invalide', field: '$.prix' }],
    differences: [],
    deletion: 'keep',
    file: 'livres.csv',
    revision: 'draft:3',
    run_id: 8,
    last_import: null,
  }
  const DETAIL = { slug: 'livres', example_size: 10, example_name: 'livres.exemple.csv', deletion: 'keep', format: 'csv', template: '{}' } as unknown as ReferentielImportDetail

  function mount(run: ReturnType<typeof vi.fn>, shown: Parameters<typeof ImportRunPanel>[0]['shown']) {
    const errorsCsv = vi.fn().mockResolvedValue(new Blob(['ligne;message\r\n']))
    const imports = { base: '/x', invalidates: [], runPath: () => '/run', run, errorsCsv } as unknown as ImportsApi
    const view = render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ImportRunPanel imports={imports} detail={DETAIL} shown={shown} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const rerender = (next: typeof shown) =>
      view.rerender(
        <QueryClientProvider client={new QueryClient()}>
          <MemoryRouter>
            <ImportRunPanel imports={imports} detail={DETAIL} shown={next} />
          </MemoryRouter>
        </QueryClientProvider>,
      )
    return { errorsCsv, rerender }
  }

  it('import partiel avec template et exemple en attente : le CSV porte ce template et ce fichier', async () => {
    const pending = new File(['isbn;titre;prix\n1;A;x\n'], 'livres.csv', { type: 'text/csv' })
    const run = vi.fn().mockResolvedValueOnce(PARTIAL)
    const { errorsCsv, rerender } = mount(run, { template: '{"isbn": $.isbn}', example: pending })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (livres.csv)' }))
    expect(run).toHaveBeenCalledWith('livres', pending, undefined, { template: '{"isbn": $.isbn}', example: pending })
    // La page change après l'import : le CSV reste celui de l'import lancé.
    rerender({ template: '{"titre": $.titre}' })
    await user.click(await screen.findByRole('button', { name: 'Télécharger les erreurs (CSV)' }))
    await waitFor(() => expect(errorsCsv).toHaveBeenCalledTimes(1))
    expect(errorsCsv).toHaveBeenCalledWith('livres', expect.objectContaining({ template: '{"isbn": $.isbn}', file: pending }))
  })

  it('import refusé : le CSV porte le template et le fichier de l’import refusé', async () => {
    const pending = new File(['isbn;titre;prix\n'], 'livres.csv', { type: 'text/csv' })
    const run = vi.fn().mockRejectedValueOnce(
      new ApiRequestError({ error: 'import_refused', error_args: { report: { ...PARTIAL, partial: false } } }, 422),
    )
    const { errorsCsv } = mount(run, { template: '{"prix": $.prix}', example: pending })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (livres.csv)' }))
    await user.click(await screen.findByRole('button', { name: 'Télécharger les erreurs (CSV)' }))
    await waitFor(() => expect(errorsCsv).toHaveBeenCalledTimes(1))
    expect(errorsCsv).toHaveBeenCalledWith('livres', expect.objectContaining({ template: '{"prix": $.prix}', file: pending }))
  })

  it('rien de modifié à l’écran : ni template ni fichier ne partent', async () => {
    const run = vi.fn().mockResolvedValueOnce(PARTIAL)
    const { errorsCsv } = mount(run, undefined)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (livres.exemple.csv)' }))
    await user.click(await screen.findByRole('button', { name: 'Télécharger les erreurs (CSV)' }))
    await waitFor(() => expect(errorsCsv).toHaveBeenCalledTimes(1))
    const options = errorsCsv.mock.calls[0][1]
    expect(options.template).toBeUndefined()
    expect(options.file).toBeUndefined()
  })
})
