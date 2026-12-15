import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { cartoImports } from '../apiClient'
import type { ImportForceableLine, ImportTrial } from '../apiClient'
import { UnsavedProvider } from '../referentiels/unsaved'

// Forcer les relations encore utilisées dont le fichier change un bout (ticket 976a3dc3) :
// une case relance l'essai avec la relation forcée, et l'import part avec elle.

vi.mock('./TemplateEditor', () => ({
  TemplateEditor: ({ value, onChange }: { value: string; onChange: (v: string) => void }) => (
    <textarea aria-label="Template JSLT" value={value} onChange={(e) => onChange(e.target.value)} />
  ),
}))

const BASE = '/api/spaces/s1/branches/b1/cartographie/types/flux/imports'
const DETAIL = {
  slug: 'fichier',
  label: 'Fichier',
  format: 'csv',
  separator: ';',
  encoding: 'utf-8',
  header: true,
  deletion: 'keep',
  last_import: null,
  template: '{"cle": $.cle}\n',
  example_name: 'f.csv',
  example_size: 42,
  paths: [],
}

function line(where: string, key: string, forced: boolean): ImportForceableLine {
  return { where, key, field: 'cible', message: `Le fichier déplace la cible de ${key}.`, forced }
}

/** Le compte rendu d'un essai qui force `forced` parmi FLX-0102 et FLX-0103. */
function trialFor(forced: string[]): ImportTrial {
  const lines = [line('ligne 2', 'FLX-0102', forced.includes('FLX-0102')), line('ligne 3', 'FLX-0103', forced.includes('FLX-0103'))]
  const errors = lines.filter((l) => !l.forced)
  return {
    ok: errors.length === 0,
    template_problems: [],
    lines: 2,
    new: 0,
    modified: 0,
    replaced: forced.length,
    unchanged: 0,
    errors: errors.length,
    forced: forced.length,
    error_details: errors.map((l) => ({ where: l.where, code: 'import_relation_ends_in_use', message: l.message, path: null, expected: null, field: 'cible', key: l.key })),
    error_groups: [],
    forceable_lines: lines,
    differences: [],
  }
}

function setup() {
  const calls: { method: string; path: string; body?: BodyInit | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { imports: [DETAIL] }
      else if (path === `${BASE}/fichier/essai`) {
        const sent = JSON.parse(String(init?.body)) as { force?: string[] }
        body = trialFor(sent.force ?? [])
      } else if (path === `${BASE}/fichier/import`) body = { ...trialFor(['FLX-0102']), revision: 'draft:2', file: 'f.csv', run_id: 1, deletion: 'keep' }
      else if (path === `${BASE}/fichier/dedoublonnage`) body = { identifiers: [], fields: [] }
      else if (path === `${BASE}/fichier/apercu`) body = { columns: [], rows: [], count: 0, paths: [] }
      else if (path.startsWith(`${BASE}/fichier`)) body = DETAIL
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UnsavedProvider>
          <ImportsTab spaceId="s1" branchId="b1" name="flux" imports={cartoImports('s1', 'b1', 'flux')} readOnly={false} />
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const trials = () => calls.filter((c) => c.path.endsWith('/essai')).map((c) => JSON.parse(String(c.body)) as { force?: string[] })
  return { calls, trials }
}

afterEach(() => vi.unstubAllGlobals())

describe('forcer à l’import de la cartographie (ticket 976a3dc3)', () => {
  it('rien n’est forcé sans geste ; une case relance l’essai avec la relation forcée, et l’import part avec elle', async () => {
    const { calls, trials } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    const box = await screen.findByRole('checkbox', { name: 'Forcer le remplacement de FLX-0102 (ligne 2)' })
    expect(trials()[0]?.force).toBeUndefined()
    await user.click(box)
    await waitFor(() => expect(trials()).toHaveLength(2))
    expect(trials()[1]?.force).toEqual(['FLX-0102'])
    expect(await screen.findByText('1 forcée')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Importer le fichier d’exemple (f.csv)' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/import'))).toBe(true))
    const form = calls.find((c) => c.path.endsWith('/import'))!.body as FormData
    expect(form.getAll('force')).toEqual(['FLX-0102'])
    // Un choix de l'essai, pas un contenu non enregistré de la page.
    expect(screen.queryByText(/contenu affiché/)).not.toBeInTheDocument()
  })

  it('« Tout forcer » relance l’essai avec toutes les relations de la liste', async () => {
    const { trials } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    const block = await screen.findByRole('region', { name: /relations encore utilisées changent de source ou de cible/ })
    await user.click(within(block).getByRole('button', { name: 'Tout forcer' }))
    await waitFor(() => expect(trials()).toHaveLength(2))
    expect(trials()[1]?.force).toEqual(['FLX-0102', 'FLX-0103'])
  })
})
