import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { ImportReport } from './ImportReport'
import { cartoImports, referentielImports } from '../apiClient'
import type { ImportTrial } from '../apiClient'
import { UnsavedProvider, useSaveDirty } from '../referentiels/unsaved'

// Identifiants de dédoublonnage d'un import de la cartographie, et « Supprimer » dans
// l'erreur (ticket 468a71e0). Les numéros de critère sont ceux du ticket.

function TopSave() {
  const all = useSaveDirty(['import'])
  return (
    <button type="button" disabled={!all.dirty || !all.saveable} onClick={() => void all.save()}>
      Enregistrer en haut
    </button>
  )
}

vi.mock('./TemplateEditor', () => ({
  TemplateEditor: ({ value, onChange }: { value: string; onChange: (v: string) => void }) => (
    <textarea aria-label="Template JSLT" value={value} onChange={(e) => onChange(e.target.value)} />
  ),
}))

const CARTO = '/api/spaces/s1/branches/b1/cartographie/types/flux/imports'
const REFERENTIEL = '/api/spaces/s1/branches/b1/referentiels/degressifs/imports'
const OBJECT = '/api/spaces/s1/branches/b1/cartographie/objets/flux/FLX-5001'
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
const OBJECTS = [
  { key: 'FLX-5000', ref: 'flux/FLX-5000', type: 'flux', type_title: 'Flux', name: 'A', by: ['source-cible'], by_key: true },
  { key: 'FLX-5001', ref: 'flux/FLX-5001', type: 'flux', type_title: 'Flux', name: 'B', by: ['source-cible'], by_key: false },
]
const SEVERAL: ImportTrial = {
  ok: false,
  template_problems: [],
  lines: 1,
  new: 0,
  modified: 0,
  unchanged: 0,
  errors: 1,
  error_details: [
    {
      where: 'ligne 2',
      code: 'import_dedup_several',
      message: 'La ligne correspond à plusieurs objets existants : FLX-5000 (A) (par sa clé, identifiant « source-cible »), FLX-5001 (B).',
      path: null,
      expected: null,
      field: 'source-cible',
      key: 'FLX-5000',
      objects: OBJECTS,
    },
  ],
  error_groups: [
    {
      code: 'import_dedup_several',
      field: 'source-cible',
      message: 'La ligne correspond à plusieurs objets existants : FLX-5000 (A)…',
      lines: 1,
      count: 1,
      distinct: 0,
      values: [],
    },
  ],
  differences: [],
}
const PASSED: ImportTrial = { ...SEVERAL, ok: true, errors: 0, unchanged: 1, error_details: [], error_groups: [] }

function setup(
  options: {
    kind?: 'carto' | 'referentiel'
    saved?: unknown[]
    deleteRefused?: boolean
    readOnly?: boolean
    saveRefused?: boolean
  } = {},
) {
  const kind = options.kind ?? 'carto'
  const base = kind === 'carto' ? CARTO : REFERENTIEL
  let saved = options.saved ?? []
  let trials = 0
  const calls: { method: string; path: string; body?: BodyInit | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      let status = 200
      if (path === base && method === 'GET') body = { imports: [DETAIL] }
      else if (path === `${base}/fichier/dedoublonnage` && method === 'PUT' && options.saveRefused) {
        status = 422
        body = { error: 'import_dedup_field_unknown', error_args: { identifier: 'sc', field: 'code' } }
      } else if (path === `${base}/fichier/dedoublonnage` && method === 'PUT') {
        saved = (JSON.parse(String(init?.body)) as { identifiers: unknown[] }).identifiers
        body = { identifiers: saved, fields: ['nom', 'source', 'cible', 'code'] }
      } else if (path === `${base}/fichier/import`) {
        // Toutes les lignes en erreur : import refusé, compte rendu joint.
        status = 422
        body = { error: 'import_refused', error_args: { errors: 1, report: SEVERAL } }
      } else if (path === `${base}/fichier/dedoublonnage`) body = { identifiers: saved, fields: ['nom', 'source', 'cible', 'code'] }
      else if (path === `${base}/fichier/essai`) {
        trials += 1
        body = trials === 1 ? SEVERAL : PASSED
      } else if (path === `${base}/fichier/apercu`) body = { columns: [], rows: [], count: 0, paths: [] }
      else if (path === OBJECT && method === 'DELETE') {
        if (options.deleteRefused) {
          status = 409
          body = {
            error: 'carto_object_in_model',
            error_args: { key: 'flux/FLX-5001', models: 'Paiements', slugs: ['paiements'] },
          }
        } else body = { deleted: 'flux/FLX-5001', revision: 'draft:3' }
      } else if (path.startsWith(`${base}/fichier`)) body = DETAIL
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(JSON.stringify(body)),
        blob: () => Promise.resolve(new Blob([JSON.stringify(body)])),
      })
    }),
  )
  const imports = kind === 'carto' ? cartoImports('s1', 'b1', 'flux') : referentielImports('s1', 'b1', 'degressifs')
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UnsavedProvider>
          <TopSave />
          <ImportsTab spaceId="s1" branchId="b1" name={kind === 'carto' ? 'flux' : 'degressifs'} imports={imports} readOnly={options.readOnly ?? false} />
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Import d’un type de la cartographie — dédoublonnage (ticket 468a71e0)', () => {
  it('critère 1 : ajouter « source-cible » (source, cible), enregistré avec l’import par « Enregistrer »', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    expect(await screen.findByText(/Aucun identifiant/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '+ Ajouter un identifiant' }))
    const name = screen.getByLabelText('Nom')
    await user.clear(name)
    // Sans nom ni champ : signalé, et « Enregistrer » ne part pas.
    expect(screen.getByText('Donnez un nom à cet identifiant.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    await user.type(name, 'source-cible')
    expect(screen.getByText('Choisissez au moins un champ.')).toBeInTheDocument()
    const fields = screen.getByRole('group', { name: 'Champs de l’identifiant source-cible' })
    // Cochés dans le désordre : rangés dans l'ordre de la liste proposée.
    await user.click(within(fields).getByRole('checkbox', { name: 'cible' }))
    await user.click(within(fields).getByRole('checkbox', { name: 'source' }))
    expect(within(fields).getByRole('checkbox', { name: 'nom' })).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/dedoublonnage'))).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/dedoublonnage'))!
    expect(JSON.parse(String(put.body))).toEqual({ identifiers: [{ name: 'source-cible', fields: ['source', 'cible'] }] })
    // Relu du serveur : il réapparaît, et la page n'a plus rien en attente.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
    expect(screen.getByLabelText('Nom')).toHaveValue('source-cible')
  })

  it('deux identifiants de même nom : signalé, rien ne s’enregistre', async () => {
    setup({ saved: [{ name: 'sc', fields: ['source'] }] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    await screen.findByDisplayValue('sc')
    await user.click(screen.getByRole('button', { name: '+ Ajouter un identifiant' }))
    const names = screen.getAllByLabelText('Nom')
    await user.clear(names[1])
    await user.type(names[1], 'sc')
    expect(screen.getByText('Un autre identifiant s’appelle déjà « sc ».')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
  })

  it('l’essai applique les identifiants affichés, non enregistrés (ticket c8cdafe4)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    await user.click(await screen.findByRole('button', { name: '+ Ajouter un identifiant' }))
    const fields = screen.getByRole('group', { name: 'Champs de l’identifiant identifiant-1' })
    await user.click(within(fields).getByRole('checkbox', { name: 'code' }))
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/essai'))).toBe(true))
    const trial = JSON.parse(String(calls.find((c) => c.path.endsWith('/essai'))!.body))
    expect(trial.dedup).toEqual([{ name: 'identifiant-1', fields: ['code'] }])
  })

  it('critère 5 : l’erreur liste les deux flux avec « Supprimer » ; supprimer l’un (confirmé) relance l’essai', async () => {
    const calls = setup({ saved: [{ name: 'source-cible', fields: ['source', 'cible'] }] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    // Le titre du groupe est le libellé, pas le message propre à la première ligne.
    const group = await screen.findByRole('region', { name: 'correspond à plusieurs objets existants' })
    await user.click(within(group).getByRole('button', { name: 'Voir les lignes (1)' }))
    const list = within(group).getByRole('list', { name: 'Objets existants en cause' })
    expect(within(list).getByRole('link', { name: 'FLX-5000' })).toHaveAttribute('href', '/cartographie/objets/flux/FLX-5000')
    expect(within(list).getByRole('link', { name: 'FLX-5001' })).toHaveAttribute('href', '/cartographie/objets/flux/FLX-5001')
    expect(list).toHaveTextContent('par sa clé, identifiant « source-cible »')
    await user.click(within(list).getByRole('button', { name: 'Supprimer FLX-5001' }))
    // Une suppression se confirme : rien n'est parti avant.
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    const confirm = screen.getByRole('alertdialog', { name: 'Supprimer l’objet FLX-5001 (Flux) du brouillon ?' })
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith('/essai'))).toHaveLength(2))
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([OBJECT])
    expect(await screen.findByText('1 inchangée(s)')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Objets existants en cause' })).not.toBeInTheDocument()
  })

  it('critère 6 : suppression refusée (flux dans un modèle) : la raison est dite, l’essai ne se relance pas', async () => {
    const calls = setup({ saved: [{ name: 'source-cible', fields: ['source', 'cible'] }], deleteRefused: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    await user.click(await screen.findByRole('button', { name: 'Voir les lignes (1)' }))
    await user.click(screen.getByRole('button', { name: 'Supprimer FLX-5001' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Cet objet est retenu par un modèle : Paiements.')
    expect(calls.filter((c) => c.path.endsWith('/essai'))).toHaveLength(1)
  })

  it('« Supprimer » aussi dans le compte rendu de l’import refusé ; l’essai se relance ensuite', async () => {
    const calls = setup({ saved: [{ name: 'source-cible', fields: ['source', 'cible'] }] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: 'Importer le fichier d’exemple (f.csv)' }))
    const panel = await screen.findByRole('region', { name: 'Importer' })
    await user.click(await within(panel).findByRole('button', { name: 'Voir les lignes (1)' }))
    await user.click(within(panel).getByRole('button', { name: 'Supprimer FLX-5001' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith('/essai'))).toHaveLength(1))
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([OBJECT])
  })

  it('un champ supprimé du type depuis : montré pour être retiré, et signalé', async () => {
    const calls = setup({ saved: [{ name: 'ancien', fields: ['nom', 'gone'] }] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    const fields = await screen.findByRole('group', { name: 'Champs de l’identifiant ancien' })
    expect(within(fields).getByRole('checkbox', { name: /gone/ })).toBeChecked()
    expect(within(fields).getByText('(supprimé du type)')).toBeInTheDocument()
    expect(screen.getByText(/Un champ n’existe plus dans le type/)).toBeInTheDocument()
    await user.click(within(fields).getByRole('checkbox', { name: /gone/ }))
    expect(screen.queryByText(/Un champ n’existe plus dans le type/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/dedoublonnage'))).toBe(true))
    const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/dedoublonnage'))!
    expect(JSON.parse(String(put.body))).toEqual({ identifiers: [{ name: 'ancien', fields: ['nom'] }] })
  })

  it('un refus du serveur à l’enregistrement est dit sur l’écran', async () => {
    setup({ saveRefused: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    await user.click(await screen.findByRole('button', { name: '+ Ajouter un identifiant' }))
    const fields = screen.getByRole('group', { name: 'Champs de l’identifiant identifiant-1' })
    await user.click(within(fields).getByRole('checkbox', { name: 'code' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    expect(
      await screen.findByText('L’identifiant « sc » retient le champ « code », que le type ne connaît pas.'),
    ).toBeInTheDocument()
  })

  it('lecture seule : réglage visible, ni ajout ni « Supprimer »', async () => {
    setup({ saved: [{ name: 'source-cible', fields: ['source', 'cible'] }], readOnly: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '4. Dédoublonnage' }))
    expect(await screen.findByDisplayValue('source-cible')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Ajouter un identifiant' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    await user.click(await screen.findByRole('button', { name: /^Tester l’exécution/ }))
    await user.click(await screen.findByRole('button', { name: 'Voir les lignes (1)' }))
    expect(screen.getByRole('list', { name: 'Objets existants en cause' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer FLX-5001' })).not.toBeInTheDocument()
  })

  it('référentiel : pas d’onglet « Dédoublonnage » (hors du ticket)', async () => {
    const calls = setup({ kind: 'referentiel' })
    expect(await screen.findByRole('tab', { name: '3. Template JSLT' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: '4. Dédoublonnage' })).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/dedoublonnage'))).toBe(false)
  })
})

describe('Compte rendu sans suppression possible (page d’une exécution passée)', () => {
  it('les objets sont listés avec leur fiche, sans bouton', async () => {
    render(
      <MemoryRouter>
        <ImportReport report={SEVERAL} itemPath={(ref) => `/cartographie/objets/${ref}`} />
      </MemoryRouter>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Voir les lignes (1)' }))
    expect(screen.getByRole('link', { name: 'FLX-5001' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Supprimer/ })).not.toBeInTheDocument()
  })
})
