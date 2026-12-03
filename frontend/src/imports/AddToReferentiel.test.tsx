import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ImportsApi, ImportTrial, ReferentielImportDetail } from '../apiClient'
import { ApiRequestError } from '../errors'
import { ImportRunPanel } from './ImportRunPanel'
import { refusalOf, replay } from './AddToReferentiel'

// Ticket dbec182b : « Ajouter au référentiel » depuis les lignes taguées, puis rejeu.

const BASE = '/api/spaces/s1/branches/b1'
const tag = (referentiel: string, title: string, value: string) => ({
  code: 'property_referentiel_unknown', property: referentiel, properties: [referentiel], referentiel, title, value,
})
const SAMUEL = tag('product_owner', 'Product owner', 'Samuel Rizzo')
const RACHID = tag('referent_architecture', 'Référent architecture', 'Rachid Tadhak')
const REVIEW: ImportTrial = {
  ok: true, template_problems: [], lines: 120, new: 0, modified: 3, unchanged: 117, errors: 0, tagged: 3, refused: 0,
  tagged_lines: [
    { where: 'ligne 15', key: 'APP-15', kind: 'modified', tags: [SAMUEL], refused: false },
    { where: 'ligne 41', key: 'DATA-PLATFORM', kind: 'modified', tags: [RACHID], refused: false },
    { where: 'ligne 101', key: 'APP-101', kind: 'modified', tags: [SAMUEL], refused: false },
  ],
  differences: [],
}
const MODEL = (extra: Record<string, unknown> = {}) => ({
  name: 'x', title: 'x', model: { 'x-key': ['code'], properties: { code: { type: 'string' } }, ...extra },
  model_yaml: '', model_path: '', count: 0, unpublished: false, readonly: false,
})

function setup(options: { capabilities?: string[]; failSave?: boolean; models?: Record<string, unknown>; review?: ImportTrial } = {}) {
  const puts: { path: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: options.capabilities ?? ['referentiels:write'] }
      else if (init?.method === 'PUT' && path.endsWith('/valeurs')) {
        if (options.failSave) {
          status = 409
          body = { error: 'forbidden' }
        } else {
          puts.push({ path, body: JSON.parse(String(init.body)) })
          body = { values: [], count: 0, revision: null }
        }
      } else if (path.endsWith('/valeurs')) body = { values: [{ code: 'Déjà là' }], count: 1 }
      else if (path.startsWith(`${BASE}/referentiels/`)) {
        const name = decodeURIComponent(path.split('/').pop() ?? '')
        body = options.models?.[name] ?? MODEL()
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const run = vi.fn().mockRejectedValueOnce(
    new ApiRequestError({ error: 'import_review_required', error_args: { tagged: 3, report: options.review ?? REVIEW } }, 409),
  )
  const imports = { base: `${BASE}/cartographie/types/application/imports`, invalidates: [], runPath: () => '/run', run } as unknown as ImportsApi
  const detail = { slug: 'fichier', example_size: 10, example_name: 'exemple.csv', deletion: 'keep', format: 'csv', template: '' } as unknown as ReferentielImportDetail
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ImportRunPanel imports={imports} detail={detail} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { puts, run }
}

afterEach(() => vi.unstubAllGlobals())

async function openReview() {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (exemple.csv)' }))
  return { user, review: await screen.findByRole('region', { name: 'Lignes taguées à vérifier' }) }
}

const keys = (review: HTMLElement) => within(review).getAllByRole('listitem').map((li) => li.querySelector('strong')?.textContent).filter(Boolean)

describe('Ajouter au référentiel depuis les lignes taguées (ticket dbec182b)', () => {
  it('Samuel Rizzo ajouté : les lignes 15 et 101 disparaissent, la 41 reste ; puis plus rien', async () => {
    const { puts } = setup()
    const { user, review } = await openReview()
    await user.click((await within(review).findAllByRole('button', { name: 'Ajouter « Samuel Rizzo » au référentiel Product owner' }))[0] as HTMLElement)
    await waitFor(() => expect(keys(review)).toEqual(['DATA-PLATFORM']))
    expect(puts[0]).toEqual({
      path: `${BASE}/referentiels/product_owner/valeurs`,
      body: { values: [{ code: 'Déjà là' }, { code: 'Samuel Rizzo' }] },
    })
    expect(review).toHaveTextContent('1 ligne(s) ont une valeur absente')
    await user.click(within(review).getByRole('button', { name: 'Ajouter « Rachid Tadhak » au référentiel Référent architecture' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Lignes taguées à vérifier' })).not.toBeInTheDocument())
    expect(screen.getByText('Plus aucune ligne taguée : l’import peut être relancé sans avertissement.')).toBeInTheDocument()
  })

  it('une case « Refuser » cochée part avec sa ligne ; les autres gardent leur état', async () => {
    const { run } = setup()
    const { user, review } = await openReview()
    await user.click(within(review).getByRole('checkbox', { name: 'Refuser la ligne 15 (APP-15)' }))
    await user.click(within(review).getByRole('checkbox', { name: 'Refuser la ligne 41 (DATA-PLATFORM)' }))
    await user.click((await within(review).findAllByRole('button', { name: /Ajouter « Samuel Rizzo »/ }))[0] as HTMLElement)
    await waitFor(() => expect(keys(review)).toEqual(['DATA-PLATFORM']))
    expect(within(review).getByRole('checkbox', { name: 'Refuser la ligne 41 (DATA-PLATFORM)' })).toBeChecked()
    run.mockResolvedValueOnce({ ...REVIEW, deletion: 'keep', file: 'exemple.csv', revision: null, run_id: 1, last_import: null })
    await user.click(within(review).getByRole('button', { name: 'Importer (1 ligne refusée)' }))
    await waitFor(() => expect(run).toHaveBeenLastCalledWith('fichier', undefined, { refuse: ['ligne 41'] }, undefined))
  })

  it('valeur déjà présente dans le référentiel : rien n’est réécrit, la ligne disparaît quand même', async () => {
    const deja = tag('product_owner', 'Product owner', 'Déjà là')
    const { puts } = setup({ review: { ...REVIEW, tagged: 1, tagged_lines: [{ where: 'ligne 2', key: 'APP-2', kind: 'modified', tags: [deja], refused: false }] } })
    const { user, review } = await openReview()
    await user.click(await within(review).findByRole('button', { name: /Ajouter « Déjà là »/ }))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Lignes taguées à vérifier' })).not.toBeInTheDocument())
    expect(puts).toEqual([])
  })

  it('échec de l’écriture : message, les lignes restent', async () => {
    setup({ failSave: true })
    const { user, review } = await openReview()
    await user.click((await within(review).findAllByRole('button', { name: /Ajouter « Samuel Rizzo »/ }))[0] as HTMLElement)
    expect(await within(review).findByRole('alert')).toBeInTheDocument()
    expect(keys(review)).toEqual(['APP-15', 'DATA-PLATFORM', 'APP-101'])
  })

  it('référentiel à clé composée : pas de bouton, la raison est dite', async () => {
    setup({ models: { product_owner: MODEL({ 'x-key': ['nom', 'prenom'] }) } })
    const { review } = await openReview()
    await within(review).findByRole('button', { name: /Ajouter « Rachid Tadhak »/ })
    expect(within(review).queryByRole('button', { name: /Ajouter « Samuel Rizzo »/ })).not.toBeInTheDocument()
    expect(within(review).getAllByTitle(/clé composée/)).toHaveLength(2)
  })

  it('sans le droit de modifier les référentiels : pas de bouton', async () => {
    setup({ capabilities: [] })
    const { review } = await openReview()
    await waitFor(() => expect(within(review).getAllByRole('listitem')).toHaveLength(3))
    expect(within(review).queryByRole('button', { name: /Ajouter « / })).not.toBeInTheDocument()
  })
})

describe('règles', () => {
  it('rejeu : une ligne qui manque encore une valeur reste', () => {
    const lines = [{ where: 'l1', key: 'A', kind: 'new' as const, tags: [SAMUEL, RACHID], refused: false }]
    expect(replay(lines, new Map([['product_owner', new Set(['Samuel Rizzo'])]]))[0]?.tags).toEqual([RACHID])
  })

  it('inéligible : interne, obligatoires sans défaut', () => {
    expect(refusalOf({ ...MODEL(), internal: true } as never)).toBe('internal')
    expect(refusalOf(MODEL({ required: ['code', 'resp'], properties: { code: {}, resp: {} } }) as never)).toBe('required')
    expect(refusalOf(MODEL({ required: ['code', 'resp'], properties: { code: {}, resp: { default: 'x' } } }) as never)).toBeNull()
  })
})
