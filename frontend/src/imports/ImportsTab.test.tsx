import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ImportsTab } from './ImportsTab'
import { cartoImports, referentielImports } from '../apiClient'
import type { ImportsApi } from '../apiClient'
import { UnsavedProvider, hasUnsavedChanges, useSaveDirty } from '../referentiels/unsaved'

// Le bouton « Enregistrer » du haut de l'écran (ticket 91ce0a65), tel que la page
// du référentiel ou du type le pose au-dessus de l'onglet.
function TopSave() {
  const all = useSaveDirty(['import'])
  return (
    <button type="button" disabled={!all.dirty} onClick={() => void all.save()}>
      Enregistrer en haut
    </button>
  )
}

// L'éditeur de template (Web Component servi par le serveur) est doublé par un champ :
// la gouttière et le composant ont leurs propres tests.
vi.mock('./TemplateEditor', () => ({
  TemplateEditor: ({
    value,
    onChange,
    onRun,
    readOnly,
    errorLine,
    paths,
    catalogUrl,
  }: {
    value: string
    onChange: (v: string) => void
    onRun?: () => void
    readOnly: boolean
    errorLine?: number | null
    paths?: { path: string }[]
    catalogUrl?: string
  }) => (
    <div>
      <textarea aria-label="Template JSLT" value={value} readOnly={readOnly} data-catalog={catalogUrl ?? ''} onChange={(e) => onChange(e.target.value)} />
      <span data-testid="error-line">{errorLine ?? ''}</span>
      <span data-testid="paths">{(paths ?? []).map((p) => p.path).join(',')}</span>
      <button type="button" onClick={() => onRun?.()}>
        Ctrl+F5
      </button>
    </div>
  ),
}))

const BASE = '/api/spaces/s1/branches/b1/referentiels/degressifs/imports'
const DETAIL = {
  slug: 'fournisseur',
  label: 'Fournisseur',
  format: 'csv',
  separator: ';',
  encoding: 'utf-8',
  header: true,
  deletion: 'keep',
  last_import: null,
  template: '{\n}\n',
  example_name: 'fournisseur.exemple.csv',
  example_size: 42,
  paths: [],
}
const TRIAL = {
  ok: false,
  template_problems: [],
  lines: 4,
  new: 1,
  modified: 1,
  unchanged: 1,
  errors: 1,
  error_details: [
    { where: 'ligne 4', code: 'template_conversion', message: '', path: '$.Reduction', expected: 'integer', field: '' },
  ],
  differences: [
    { key: 'FR+web', kind: 'modified', where: 'ligne 2', changes: [{ property: 'reduction', before: 1, after: 2 }] },
    { key: 'IT+web', kind: 'new', where: 'ligne 5', value: { pays: 'IT' } },
  ],
}

const DONE = {
  ...TRIAL,
  ok: true,
  errors: 0,
  error_details: [],
  deleted: 0,
  kept: 0,
  kept_in_use: 0,
  deletion: 'keep',
  file: 'fournisseur.exemple.csv',
  revision: 'draft:7',
  run_id: 41,
  last_import: '2026-11-24T10:00:00+00:00',
}

// Une valeur de plus de 50 caractères pour l'aperçu (ticket 49f41fa2).
const LONG_CANAL = 'commande en ligne avec paiement en trois fois et retrait en boutique'

function setup(
  options: {
    imports?: unknown[]
    unreadable?: string[]
    readOnly?: boolean
    trial?: unknown
    detail?: Record<string, unknown>
    run?: { status: number; body: unknown }
    previewFails?: boolean
    detection?: Record<string, unknown>
    sheets?: string[]
    notes?: unknown[]
    api?: ImportsApi
  } = {},
) {
  let detail: Record<string, unknown> = { ...DETAIL, ...options.detail }
  const calls: { method: string; path: string; body?: BodyInit | null }[] = []
  const imports = options.imports ?? [DETAIL]
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      let status = 200
      if (path === BASE && method === 'GET') body = { imports, ...(options.unreadable ? { unreadable: options.unreadable } : {}) }
      else if (path === BASE) body = { ...DETAIL, ...JSON.parse(String(init?.body)), example_size: 0 }
      else if (path.startsWith(`${BASE}/fournisseur/apercu?`)) {
        // Aperçu filtré (ticket 32e41ab7) : le serveur filtre tout le fichier.
        const params = new URLSearchParams(path.split('?')[1])
        if (params.get('lignes') === '5-2') {
          status = 400
          body = { error: 'import_lines_invalid' }
        } else
          body = {
            columns: ['Pays', 'Canal', 'Reduction'],
            rows: [{ Pays: 'DE', Canal: 'magasin', Reduction: 'x' }],
            numbers: [3],
            matched: 1,
            count: 4,
            paths: [],
          }
      } else if (path === `${BASE}/fournisseur/apercu` && options.previewFails) {
        status = 400
        body = { error: 'example_encoding', detail: "'utf-8' codec can't decode byte 0xa0" }
      } else if (path === `${BASE}/fournisseur/apercu`) {
        const reading = init?.body ? JSON.parse(String(init.body)) : { separator: ';' }
        body =
          reading.separator === ';'
            ? {
                columns: ['Pays', 'Canal', 'Reduction'],
                rows: [
                  { Pays: 'FR', Canal: 'web', Reduction: '2' },
                  { Pays: 'BE', Canal: LONG_CANAL, Reduction: '3' },
                ],
                count: 4,
                paths: [{ path: '$.Pays', kind: 'string', description: '' }, { path: '$.Reduction', kind: 'string', description: '' }],
                comparison: [
                  { column: 'Pays', property: 'pays', proposed: 'pays' },
                  { column: 'Canal', property: 'canal', proposed: 'canal' },
                  { column: 'Reduction', property: null, proposed: 'reduction' },
                ],
                properties: ['pays', 'canal', 'duree'],
                ...(options.sheets ? { sheets: options.sheets } : {}),
                ...(options.notes ? { notes: options.notes } : {}),
              }
            : { columns: ['Pays;Canal;Reduction'], rows: [{ 'Pays;Canal;Reduction': 'FR;web;2' }], count: 4, paths: [] }
      } else if (path === `${BASE}/fournisseur/resoudre`) body = { template: '{"pays": $.Pays}\n' }
      else if (path === `${BASE}/fournisseur/proprietes`) body = { property: 'reduction', type: 'integer', revision: 'draft:9' }
      else if (path === `${BASE}/fournisseur/essai`) body = options.trial ?? TRIAL
      else if (path === `${BASE}/fournisseur/exemple/detection`)
        body = options.detection ?? { separator: ';', encoding: 'utf-8', header: true, sheet: '' }
      else if (path === `${BASE}/fournisseur/lecture` && method === 'PUT') {
        // Comme le vrai serveur, la fiche relue porte la lecture enregistrée (ticket a226b6c0).
        detail = { ...detail, ...JSON.parse(String(init?.body)) }
        body = detail
      }
      else if (path === `${BASE}/fournisseur/suppression`) {
        detail = { ...detail, ...JSON.parse(String(init?.body)) }
        body = detail
      }
      else if (path === `${BASE}/fournisseur/import`) {
        status = options.run?.status ?? 200
        body = options.run?.body ?? DONE
        if (status === 200) detail = { ...detail, last_import: DONE.last_import }
      }
      else if (path === `${BASE}/fournisseur` && method === 'DELETE') status = 204
      else if (path === `${BASE}/fournisseur` && method === 'PATCH') {
        // La fiche relue après un renommage porte le nouveau libellé, comme sur le vrai
        // serveur : sans cela, la relecture est identique et le défaut a226b6c0 ne se voit pas.
        detail = { ...detail, ...JSON.parse(String(init?.body)) }
        body = detail
      }
      else if (path.startsWith(`${BASE}/fournisseur`)) body = detail
      else if (path.startsWith(`${BASE}/`)) body = { ...DETAIL, slug: path.slice(BASE.length + 1), example_size: 0 }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(status === 204 ? '' : JSON.stringify(body)),
        blob: () => Promise.resolve(new Blob([JSON.stringify(body)])),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <UnsavedProvider>
          <TopSave />
          <ImportsTab spaceId="s1" branchId="b1" name="degressifs" imports={options.api ?? referentielImports('s1', 'b1', 'degressifs')} readOnly={options.readOnly ?? false} />
        </UnsavedProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Référentiels — onglet Imports (ticket cda9c43a)', () => {
  it('ajouter un import par la popup (format dans la liste déroulante)', async () => {
    const calls = setup({ imports: [] })
    expect(await screen.findByText('Aucun import déclaré.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un import' })
    await user.type(within(dialog).getByLabelText('Libellé'), 'API fournisseur')
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'json')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === 'POST' && c.path === BASE)!.body))).toEqual({
      label: 'API fournisseur',
      slug: 'api-fournisseur',
      format: 'json',
    })
  })

  it('aperçu : filtre texte, colonne et numéros de ligne, appliqué par le serveur ; vrais numéros affichés (ticket 32e41ab7)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '2. Aperçu' }))
    await screen.findByText('Aperçu (4 ligne(s))')
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les lignes (texte)…' }), 'magasin')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Colonne filtrée' }), 'Canal')
    expect(await screen.findByText('1 ligne retenue sur 4 (affichée : 1)')).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Aperçu du fichier d’exemple' })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(2)
    expect(rows[1].firstChild).toHaveTextContent('3')
    const asked = calls.filter((c) => c.path.includes('/apercu?')).map((c) => c.path).pop() ?? ''
    expect(new URLSearchParams(asked.split('?')[1]).get('q')).toBe('magasin')
    expect(new URLSearchParams(asked.split('?')[1]).get('colonne')).toBe('Canal')
    await user.type(screen.getByRole('textbox', { name: 'Numéros de ligne' }), '5-2')
    expect(await screen.findByText(/Numéros de ligne non compris/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Effacer les filtres' }))
    expect(await screen.findByText('Aperçu (4 ligne(s))')).toBeInTheDocument()
    expect(within(screen.getByRole('table', { name: 'Aperçu du fichier d’exemple' })).getAllByRole('row')).toHaveLength(3)
  })

  it('fichier d’exemple : aperçu, chemins, et le séparateur met l’aperçu à jour', async () => {
    const calls = setup()
    expect(await screen.findByText('jamais importé', { exact: false })).toBeInTheDocument()
    // L'aperçu a son onglet (ticket c2e5078c) ; il n'est plus sous le fichier d'exemple.
    expect(screen.queryByText('Aperçu (4 ligne(s))')).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '2. Aperçu' }))
    expect(await screen.findByText('Aperçu (4 ligne(s))')).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Aperçu du fichier d’exemple' })
    expect(within(table).getByText('Reduction')).toBeInTheDocument()
    // Numéros de ligne (ticket 49f41fa2).
    expect(within(table).getByRole('columnheader', { name: '#' })).toBeInTheDocument()
    expect(within(table).getAllByRole('row')[1].firstChild).toHaveTextContent('1')
    // Plus de 50 caractères : le début et « … », tout au clic, replié au suivant.
    const long = within(table).getByRole('button', { expanded: false })
    expect(long).toHaveTextContent(`${LONG_CANAL.slice(0, 50)}…`)
    await user.click(long)
    expect(long).toHaveAttribute('aria-expanded', 'true')
    expect(long).toHaveTextContent(LONG_CANAL)
    await user.click(long)
    expect(long).toHaveTextContent(`${LONG_CANAL.slice(0, 50)}…`)
    expect(within(screen.getByRole('list', { name: 'Chemins détectés' })).getByText('$.Pays')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '1. Fichier d’exemple' }))
    await user.selectOptions(screen.getByLabelText('Séparateur'), ',')
    await user.click(screen.getByRole('tab', { name: '2. Aperçu' }))
    expect(await screen.findByRole('columnheader', { name: 'Pays;Canal;Reduction' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '1. Fichier d’exemple' }))
    expect(calls.some((c) => c.path.endsWith('/apercu') && String(c.body).includes('","'))).toBe(true)
    // Les réglages changés s'enregistrent sur demande.
    await user.click(screen.getByRole('button', { name: 'Enregistrer les réglages' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/lecture'))).toBe(true))
  })

  it('fichier d’exemple choisi : en attente, aperçu sur le nouveau fichier, enregistré par « Enregistrer » (ticket c7610715)', async () => {
    const calls = setup()
    await screen.findByRole('table', { name: /Colonnes du fichier/ })
    const user = userEvent.setup()
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled()
    const file = new File(['Pays;Canal\nFR;web\n'], 'fournisseur.csv', { type: 'text/csv' })
    await user.upload(screen.getByLabelText('Remplacer le fichier d’exemple'), file)
    expect(await screen.findByText(/Nouveau fichier d’exemple : fournisseur\.csv/)).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled())
    // Rien d'écrit ; l'aperçu lit le fichier en attente (base64).
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/exemple'))).toBe(false)
    await waitFor(() =>
      expect(calls.some((c) => c.path === `${BASE}/fournisseur/apercu` && String(c.body).includes(`"example":"${btoa('Pays;Canal\nFR;web\n')}"`))).toBe(true),
    )
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/exemple'))).toBe(true))
    expect(calls.find((c) => c.path.endsWith('/exemple'))!.body).toBeInstanceOf(FormData)
    // La lecture affichée est réécrite après le dépôt (qui la redevine).
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/lecture'))).toBe(true))
  })

  it('le catalogue de l’éditeur d’un référentiel reste celui des imports ; celui d’un type de la cartographie y ajoute sequence, object et type (ticket b2dbad17)', async () => {
    expect(referentielImports('s1', 'b1', 'degressifs').catalogUrl).toBeUndefined()
    expect(cartoImports('s1', 'b1', 'flux').catalogUrl).toBe('/api/jslt-functions/identifiants')
    const user = userEvent.setup()
    setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.getByLabelText('Template JSLT')).toHaveAttribute('data-catalog', '')
  })

  it('le template d’un import de la cartographie se complète avec sequence, object et type (ticket b2dbad17)', async () => {
    const user = userEvent.setup()
    // Mêmes réponses, adresse du référentiel : seul le catalogue de la cartographie change.
    setup({ api: { ...referentielImports('s1', 'b1', 'degressifs'), catalogUrl: cartoImports('s1', 'b1', 'flux').catalogUrl } })
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.getByLabelText('Template JSLT')).toHaveAttribute('data-catalog', '/api/jslt-functions/identifiants')
  })

  it('exécuter le template : compteurs, erreurs rattachées à la ligne, différences', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await waitFor(() => expect(screen.getByTestId('paths')).toHaveTextContent('$.Pays,$.Reduction'))
    const editor = screen.getByLabelText('Template JSLT')
    await user.clear(editor)
    await user.type(editor, '{{"pays": $.Pays}')
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(await screen.findByText('1 nouvelle(s)')).toBeInTheDocument()
    expect(screen.getByText('1 modifiée(s)')).toBeInTheDocument()
    expect(screen.getByText('1 inchangée(s)')).toBeInTheDocument()
    expect(screen.getByText('1 en erreur')).toBeInTheDocument()
    const errors = screen.getByRole('list', { name: 'Erreurs du template' })
    expect(errors).toHaveTextContent('ligne 4')
    expect(errors).toHaveTextContent('conversion impossible')
    const diffs = screen.getByRole('list', { name: 'Différences avec les valeurs actuelles' })
    expect(diffs).toHaveTextContent('reduction : 1 → 2')
    expect(diffs).toHaveTextContent('nouvelle valeur')
    // L'essai suit la stratégie de suppression enregistrée (ticket 6d36073b).
    expect(JSON.parse(String(calls.find((c) => c.path.endsWith('/essai'))!.body))).toEqual({
      template: '{"pays": $.Pays}',
    })
    // Plus de bouton « Enregistrer le template » : celui du haut (ticket 91ce0a65).
    expect(screen.queryByRole('button', { name: 'Enregistrer le template' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/template'))).toBe(true))
  })

  it('fichier illisible avec ces réglages : dit dans les deux sous-onglets (ticket 123631e5)', async () => {
    setup({ previewFails: true })
    expect(await screen.findByText('Le fichier ne se lit pas avec cet encodage.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.getByRole('note')).toHaveTextContent('Pas de complétion des colonnes')
    expect(screen.getByTestId('paths')).toHaveTextContent('')
  })

  it('template faux : message du moteur et ligne surlignée', async () => {
    setup({
      trial: {
        ok: false,
        template_problems: [
          { code: 'template_syntax', message: "mismatched input ''x'' expecting STRING (ligne 2, colonne 0)", line: 2, column: 0 },
        ],
      },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    expect(await screen.findByText(/Ligne 2 :/)).toHaveTextContent('mismatched input')
    expect(screen.getByTestId('error-line')).toHaveTextContent('2')
    // Ticket 79e85292 : la ligne essayée avec son repère, le message en clair, une piste.
    expect(screen.getByLabelText('Ligne en cause').textContent).toBe('}\n^')
    expect(screen.getByText('« \'x\' » n’est pas attendu à cet endroit.')).toBeInTheDocument()
    expect(screen.getByText(/les chaînes s’écrivent entre guillemets doubles/)).toBeInTheDocument()
  })

  it('renommer, puis supprimer après confirmation', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Renommer' }))
    const input = screen.getByLabelText('Libellé')
    await user.clear(input)
    await user.type(input, 'Globex Achats')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    const confirm = screen.getByRole('alertdialog')
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('lecture seule : ni ajout, ni dépôt, ni enregistrement', async () => {
    setup({ readOnly: true })
    await screen.findByRole('table', { name: /Colonnes du fichier/ })
    expect(screen.queryByRole('button', { name: '+ Ajouter' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Remplacer le fichier d’exemple')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.queryByRole('button', { name: 'Enregistrer le template' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Importer/ })).not.toBeInTheDocument()
    // Lecture seule : seule l'icône d'essai reste (ticket 91ce0a65).
    expect(screen.getByRole('toolbar', { name: 'Actions du template' }).querySelectorAll('button')).toHaveLength(1)
    // La documentation du langage reste accessible en lecture seule (ticket 35342e93).
    const doc = screen.getByRole('link', { name: 'https://github.com/gaelgael5/Jslt' })
    expect(doc).toHaveAttribute('target', '_blank')
    expect(doc).toHaveAttribute('rel', 'noopener noreferrer')
    expect(doc.closest('p')).toHaveTextContent('Documentation du langage JSLT :')
  })
})

const EXAMPLE = 'Importer le fichier d’exemple (fournisseur.exemple.csv)'

describe('Imports — déclaration illisible (ticket D20a)', () => {
  it('la liste montre les imports lisibles et nomme la déclaration illisible', async () => {
    setup({ unreadable: ['autre'] })
    expect(await screen.findByRole('button', { name: DETAIL.label as string })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Déclaration illisible, à réparer dans Git : autre.yaml')
  })

  it('seule une déclaration illisible : pas de « Aucun import déclaré »', async () => {
    setup({ imports: [], unreadable: ['autre', 'vieux'] })
    expect(await screen.findByRole('alert')).toHaveTextContent('Déclarations illisibles, à réparer dans Git : autre, vieux')
    expect(screen.queryByText('Aucun import déclaré.')).not.toBeInTheDocument()
  })
})

describe('Imports — l’essai suit les réglages de lecture affichés (ticket E7)', () => {
  const trialBody = (calls: { path: string; body?: BodyInit | null }[]) =>
    JSON.parse(String(calls.filter((c) => c.path.endsWith('/essai')).at(-1)!.body))

  it('séparateur changé sans fichier en attente : l’essai part avec le séparateur affiché', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Séparateur'), ',')
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/essai'))).toBe(true))
    const body = trialBody(calls)
    expect(body.reading).toEqual({ separator: ',', encoding: 'utf-8', header: true, sheet: '' })
    expect(body).not.toHaveProperty('example')
  })

  it('rien de changé : ni réglages ni fichier ne partent, le serveur prend l’enregistré', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(screen.getByRole('button', { name: 'Ctrl+F5' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/essai'))).toBe(true))
    const body = trialBody(calls)
    expect(body).not.toHaveProperty('reading')
    expect(body).not.toHaveProperty('example')
  })
})

describe('Référentiels — importer des valeurs (ticket a909dc66)', () => {
  const importCall = (calls: { method: string; path: string; body?: BodyInit | null }[]) =>
    calls.find((c) => c.method === 'POST' && c.path === `${BASE}/fournisseur/import`)

  async function openTemplate() {
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    return user
  }

  it('fusion sur le fichier d’exemple : compte rendu et changement enregistré', async () => {
    const calls = setup()
    const user = await openTemplate()
    const panel = screen.getByRole('region', { name: 'Importer' })
    // Fusion seulement : plus de choix de mode (ticket 6d36073b).
    expect(within(panel).queryByLabelText('Mode')).not.toBeInTheDocument()
    // Pas de « Web API » : les API des référentiels sont en lecture seule.
    expect(panel).not.toHaveTextContent('POST /api')
    await user.click(screen.getByRole('button', { name: EXAMPLE }))
    expect(await within(panel).findByText(/Import de fournisseur.exemple.csv enregistré/)).toBeInTheDocument()
    expect(within(panel).getByText('1 nouvelle(s)')).toBeInTheDocument()
    const form = importCall(calls)!.body as FormData
    expect(form.get('canal')).toBeNull()
    expect(form.get('file')).toBeNull()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('suppressions et absents gardés dans le compte rendu ; lien vers les éléments gardés car utilisés', async () => {
    const differences = [
      { key: 'NL+web', kind: 'deleted', where: '', value: {} },
      { key: 'DE+web', kind: 'kept', where: '', value: {}, reason: 'not_created' },
    ]
    const body = { ...DONE, deletion: 'created', deleted: 1, kept: 2, kept_in_use: 1, differences }
    setup({ run: { status: 200, body }, detail: { deletion: 'created' } })
    const user = await openTemplate()
    const panel = screen.getByRole('region', { name: 'Importer' })
    expect(panel).toHaveTextContent('Seuls les éléments venus de cet import')
    await user.click(screen.getByRole('button', { name: EXAMPLE }))
    expect(await within(panel).findByText('1 supprimée(s)')).toBeInTheDocument()
    expect(within(panel).getByText('2 absent(s) gardé(s)')).toBeInTheDocument()
    const diffs = within(panel).getByRole('list', { name: 'Différences avec les valeurs actuelles' })
    expect(diffs).toHaveTextContent('NL+web — supprimée')
    expect(diffs).toHaveTextContent('DE+web — absent, gardé (non créé par cet import)')
    expect(within(panel).getByRole('link', { name: 'voir le détail' })).toHaveAttribute(
      'href',
      '/referentiels/degressifs/imports/fournisseur/executions/41',
    )
  })

  it('stratégie de suppression : en haut du fichier d’exemple, aide à droite, en attente jusqu’à « Enregistrer » (ticket c7610715)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const select = await screen.findByLabelText('Stratégie de suppression')
    expect(select).toHaveValue('keep')
    expect(screen.getByText(/Le fichier ajoute et corrige, il ne supprime jamais/)).toBeInTheDocument()
    expect([...(select as HTMLSelectElement).options].map((o) => o.text)).toEqual([
      'On garde les éléments existants qui ne sont pas dans la liste',
      'On supprime les éléments absents que cet import a créés',
      'On supprime tous les éléments absents',
    ])
    await user.selectOptions(select, 'all')
    expect(await screen.findByText(/Le fichier fait foi pour tout le référentiel/)).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/suppression'))).toBe(false)
    const save = screen.getByRole('button', { name: 'Enregistrer en haut' })
    await waitFor(() => expect(save).toBeEnabled())
    await user.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/suppression'))).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path.endsWith('/suppression'))!.body))).toEqual({ deletion: 'all' })
    await waitFor(() => expect(save).toBeDisabled())
  })

  it('un autre fichier déposé part avec l’import', async () => {
    const calls = setup()
    const user = await openTemplate()
    // « Importer un fichier… » ouvre le choix ; l'import part dès le fichier choisi.
    expect(screen.getByRole('button', { name: 'Importer un fichier…' })).toBeEnabled()
    const file = new File(['Pays;Canal;Reduction\nFR;web;2\n'], 'novembre.csv', { type: 'text/csv' })
    await user.upload(screen.getByLabelText('Fichier à importer'), file)
    await waitFor(() => expect(importCall(calls)).toBeDefined())
    expect(((importCall(calls)!.body as FormData).get('file') as File).name).toBe('novembre.csv')
  })

  it('import refusé : rien d’écrit, erreurs listées avec leur ligne', async () => {
    setup({
      run: {
        status: 422,
        body: { error: 'import_refused', error_args: { errors: 1, report: TRIAL } },
      },
    })
    const user = await openTemplate()
    const panel = screen.getByRole('region', { name: 'Importer' })
    await user.click(screen.getByRole('button', { name: EXAMPLE }))
    expect(await within(panel).findByText(/Import refusé : 1 ligne\(s\) en erreur/)).toBeInTheDocument()
    expect(within(panel).getByRole('list', { name: 'Erreurs du template' })).toHaveTextContent('ligne 4')
  })

  it('aucun changement : rien n’est écrit', async () => {
    setup({ run: { status: 200, body: { ...DONE, revision: null, new: 0, modified: 0, unchanged: 4 } } })
    const user = await openTemplate()
    await user.click(screen.getByRole('button', { name: EXAMPLE }))
    expect(await screen.findByText(/Aucun changement/)).toBeInTheDocument()
  })

  it('template affiché non enregistré : l’import l’applique sans l’enregistrer (ticket c8cdafe4)', async () => {
    const calls = setup()
    const user = await openTemplate()
    await user.type(screen.getByLabelText('Template JSLT'), ' ')
    expect(screen.getByRole('button', { name: /^Importer un fichier…/ })).toBeEnabled()
    expect(screen.getAllByText(/L’import applique le contenu affiché/).length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: (n) => n.startsWith(EXAMPLE) }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/fournisseur/import`)).toBe(true))
    const form = calls.find((c) => c.path === `${BASE}/fournisseur/import`)!.body as FormData
    expect(String(form.get('template'))).toMatch(/ $/)
    expect(form.get('deletion')).toBeNull()
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/template'))).toBe(false)
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
  })

  it('date et auteur du dernier import', async () => {
    setup({
      imports: [{ ...DETAIL, last_import: '2026-11-24T10:00:00+00:00', last_import_by: 'Gael <g@x.fr>' }],
      detail: { last_import: '2026-11-24T10:00:00+00:00', last_import_by: 'Gael <g@x.fr>' },
    })
    expect(await screen.findByText(/dernier import le .* par Gael <g@x.fr>/)).toBeInTheDocument()
    expect(screen.getByText(/importé le/)).toBeInTheDocument()
  })
})

// Décision de Gael (ticket a05d54fb) : un en-tête en double est renommé ; l'aperçu le dit.
describe('Imports — en-tête en double renommé (ticket a05d54fb)', () => {
  it('l’aperçu montre la note de lecture de la colonne renommée', async () => {
    setup({ notes: [{ code: 'header_renamed', column: 'Reduction', renamed: 'Delai_2', position: 4 }] })
    const notes = await screen.findByRole('list', { name: 'Notes de lecture du fichier' })
    expect(notes).toHaveTextContent('Colonne 4 : l’en-tête « Reduction » est en double, la colonne est lue sous le nom « Delai_2 ».')
  })

  it('sans renommage, aucune note', async () => {
    setup()
    await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    expect(screen.queryByRole('list', { name: 'Notes de lecture du fichier' })).not.toBeInTheDocument()
  })
})

describe('Imports — colonnes et modèle (ticket 221d832b)', () => {
  it('liste les colonnes et propose « Ajouter au modèle » pour celle sans propriété', async () => {
    const calls = setup()
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    expect(within(table).getByLabelText('Propriété de la colonne Pays')).toHaveValue('pays')
    const add = within(table).getByRole('button', { name: 'Ajouter la colonne Reduction au modèle' })
    expect(within(table).getAllByRole('button')).toHaveLength(1)
    await userEvent.setup().click(add)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/fournisseur/proprietes`)).toBe(true))
    const post = calls.find((c) => c.path === `${BASE}/fournisseur/proprietes`)!
    expect(JSON.parse(String(post.body))).toEqual({ column: 'Reduction' })
  })

  it('« Ajouter au modèle » en file : un 2e clic sans attendre, envoyés un par un (ticket 1ad8c077)', async () => {
    const calls = setup()
    // Deux colonnes sans propriété, et un ajout qui ne répond qu'à la demande.
    const original = globalThis.fetch as unknown as (path: string, init?: RequestInit) => Promise<Response>
    const answers: (() => void)[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string, init?: RequestInit) => {
        const response = await original(path, init)
        if (path === `${BASE}/fournisseur/apercu`) {
          const body = JSON.parse(await response.text())
          body.comparison = body.comparison.map((c: { column: string }) => (c.column === 'Canal' ? { ...c, property: null } : c))
          body.properties = ['pays', 'duree']
          return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) } as unknown as Response
        }
        if (path === `${BASE}/fournisseur/proprietes`) await new Promise<void>((done) => answers.push(done))
        return response
      }),
    )
    const user = userEvent.setup()
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    const reduction = await within(table).findByRole('button', { name: 'Ajouter la colonne Reduction au modèle' })
    const canal = await within(table).findByRole('button', { name: 'Ajouter la colonne Canal au modèle' })
    await user.click(reduction)
    expect(reduction).toBeDisabled()
    expect(reduction).toHaveTextContent('Ajout en cours… (reduction)')
    expect(canal).toBeEnabled()
    await user.click(canal)
    const posts = () => calls.filter((c) => c.path === `${BASE}/fournisseur/proprietes`).map((c) => JSON.parse(String(c.body)).column)
    await waitFor(() => expect(answers).toHaveLength(1))
    expect(posts()).toEqual(['Reduction'])
    answers[0]()
    await waitFor(() => expect(answers).toHaveLength(2))
    expect(posts()).toEqual(['Reduction', 'Canal'])
    answers[1]()
  })

  it('sans le droit de modifier : la liste sans bouton', async () => {
    setup({ readOnly: true })
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    expect(within(table).queryByRole('button')).not.toBeInTheDocument()
    expect(within(table).getByLabelText('Propriété de la colonne Reduction')).toHaveValue('')
    expect(within(table).getByLabelText('Propriété de la colonne Reduction')).toBeDisabled()
  })

  it('choisir la propriété d’une colonne (ticket 47716786)', async () => {
    const calls = setup()
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    const user = userEvent.setup()
    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Reduction'), 'duree')
    expect(calls.some((c) => c.path.endsWith('/correspondances'))).toBe(false)
    // Ticket 2c181a9d : plus de bouton sous le tableau, l'en-tête enregistre.
    expect(screen.queryByRole('button', { name: 'Enregistrer les correspondances' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/fournisseur/correspondances`)).toBe(true))
    const put = calls.find((c) => c.path === `${BASE}/fournisseur/correspondances`)!
    expect(JSON.parse(String(put.body))).toEqual({ mapping: { Reduction: 'duree' } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeDisabled())
  })

  // Cause D de l'epic « Ne jamais perdre une saisie » (ticket 3ec1604d) : au retour d'un
  // enregistrement réussi, seuls les choix envoyés sont retirés.
  function holdMapping(refuse = false) {
    const inner = globalThis.fetch
    const held: (() => void)[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (init?.method === 'PUT' && path.endsWith('/correspondances')) {
          const answer = inner(path, init)
          return new Promise((resolve) =>
            held.push(() =>
              resolve(
                refuse
                  ? {
                      ok: false,
                      status: 409,
                      text: () => Promise.resolve(JSON.stringify({ error: 'conflict' })),
                      blob: () => Promise.resolve(new Blob([])),
                    }
                  : answer,
              ),
            ),
          )
        }
        return inner(path, init)
      }),
    )
    return held
  }

  it('un choix fait pendant l’enregistrement des correspondances reste, signalé non enregistré', async () => {
    const calls = setup()
    const held = holdMapping()
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    const user = userEvent.setup()
    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Reduction'), 'duree')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(held).toHaveLength(1))

    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Canal'), 'pays')
    held[0]()

    const puts = () => calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/correspondances')).map((c) => JSON.parse(String(c.body)))
    await waitFor(() => expect(puts()).toEqual([{ mapping: { Reduction: 'duree' } }]))
    await waitFor(() => expect(within(table).getByLabelText('Propriété de la colonne Reduction')).toHaveValue(''))
    expect(within(table).getByLabelText('Propriété de la colonne Canal')).toHaveValue('pays')
    expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled()
    expect(hasUnsavedChanges()).toBe(true)

    // Le second envoi ne porte que le choix fait pendant le premier.
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(held).toHaveLength(2))
    held[1]()
    await waitFor(() => expect(puts()).toEqual([{ mapping: { Reduction: 'duree' } }, { mapping: { Canal: 'pays' } }]))
    await waitFor(() => expect(hasUnsavedChanges()).toBe(false))
  })

  it('enregistrement des correspondances refusé : tous les choix restent', async () => {
    setup()
    const held = holdMapping(true)
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    const user = userEvent.setup()
    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Reduction'), 'duree')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(held).toHaveLength(1))
    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Canal'), 'pays')
    held[0]()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer en haut' })).toBeEnabled())
    // L'échec est dit au-dessus du tableau.
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(within(table).getByLabelText('Propriété de la colonne Reduction')).toHaveValue('duree')
    expect(within(table).getByLabelText('Propriété de la colonne Canal')).toHaveValue('pays')
    expect(hasUnsavedChanges()).toBe(true)
  })

  it('correspondance et stratégie de suppression : un seul « Enregistrer », écritures l’une après l’autre (ticket 2c181a9d)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const table = await screen.findByRole('table', { name: 'Colonnes du fichier et propriétés du modèle' })
    await user.selectOptions(within(table).getByLabelText('Propriété de la colonne Reduction'), 'duree')
    await user.selectOptions(screen.getByLabelText('Stratégie de suppression'), 'all')
    await user.click(screen.getByRole('button', { name: 'Enregistrer en haut' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/correspondances'))).toBe(true))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/suppression'))).toBe(true))
  })
})

describe('Imports — « Résoudre le template » (ticket 0598c41b)', () => {
  it('met le template résolu dans l’éditeur, sans l’enregistrer', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.click(screen.getByRole('button', { name: 'Résoudre le template' }))
    await waitFor(() => expect(screen.getByLabelText('Template JSLT')).toHaveValue('{"pays": $.Pays}\n'))
    expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/fournisseur/resoudre`)).toBe(true)
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/template'))).toBe(false)
  })

  it('sans le droit de modifier : pas de bouton', async () => {
    setup({ readOnly: true })
    await userEvent.setup().click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.queryByRole('button', { name: 'Résoudre le template' })).not.toBeInTheDocument()
  })

  it('« Nettoyer » l’aperçu retire le fichier d’exemple après confirmation (ticket 34fa9248)', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '2. Aperçu' }))
    await user.click(await screen.findByRole('button', { name: 'Nettoyer' }))
    const dialog = screen.getByRole('alertdialog')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: 'Nettoyer' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/fournisseur/exemple`)).toBe(true),
    )
  })

  it('sans fichier d’exemple : pas de « Nettoyer » ; le bouton d’essai s’appelle « Tester l’exécution » (ticket 55b21544)', async () => {
    setup({ detail: { example_size: 0 } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '2. Aperçu' }))
    expect(screen.queryByRole('button', { name: 'Nettoyer' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    expect(await screen.findByRole('button', { name: /^Tester l’exécution/ })).toBeInTheDocument()
  })

})

describe('Imports — ouvrir un autre import avec des modifications en attente (bug 9cf80cdb)', () => {
  const OTHER = { ...DETAIL, slug: 'autre', label: 'Autre', example_size: 0 }

  it('template modifié : la fenêtre le demande ; Rester garde le texte', async () => {
    setup({ imports: [DETAIL, OTHER] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.type(screen.getByLabelText('Template JSLT'), 'x')
    await user.click(screen.getByRole('button', { name: 'Autre' }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('heading', { name: 'Fournisseur' })).toBeInTheDocument()
    expect((screen.getByLabelText('Template JSLT') as HTMLTextAreaElement).value.endsWith('x')).toBe(true)
  })

  it('Continuer sans enregistrer : l’autre import s’ouvre, rien n’est envoyé', async () => {
    const calls = setup({ imports: [DETAIL, OTHER] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.type(screen.getByLabelText('Template JSLT'), 'x')
    await user.click(screen.getByRole('button', { name: 'Autre' }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    // La doublure rend le libellé de DETAIL : l'import ouvert se reconnaît à son slug.
    expect(await screen.findByText('autre')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/template'))).toBe(false)
  })

  it('Enregistrer et continuer : le template est enregistré, puis l’autre import s’ouvre', async () => {
    const calls = setup({ imports: [DETAIL, OTHER] })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    await user.type(screen.getByLabelText('Template JSLT'), 'x')
    await user.click(screen.getByRole('button', { name: 'Autre' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et continuer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/fournisseur/template`)).toBe(true))
    // La doublure rend le libellé de DETAIL : l'import ouvert se reconnaît à son slug.
    expect(await screen.findByText('autre')).toBeInTheDocument()
  })

  it('sans modification : l’autre import s’ouvre directement', async () => {
    setup({ imports: [DETAIL, OTHER] })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Autre' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    // La doublure rend le libellé de DETAIL : l'import ouvert se reconnaît à son slug.
    expect(await screen.findByText('autre')).toBeInTheDocument()
  })
})

describe('Type de cartographie — contenu de l’import collé à gauche (ticket f40f87f7)', () => {
  it('sans liste posée ailleurs : le contenu du sous-onglet est sous la liste, hors de la grille', async () => {
    setup()
    const select = await screen.findByLabelText('Stratégie de suppression')
    const list = screen.getByRole('complementary', { name: 'Imports' })
    const grid = list.parentElement!
    expect(grid).toHaveClass('ref-imports-layout')
    expect(grid).not.toContainElement(select)
    expect(grid).toContainElement(screen.getByRole('tab', { name: '1. Fichier d’exemple' }))
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    expect(screen.getByLabelText('Template JSLT').closest('.ref-template-layout')).toHaveClass('ref-template-layout-wide')
  })
})

describe('Import — icônes sur la ligne des sous-onglets (ticket 21e44635)', () => {
  it('les icônes du template sont à droite des sous-onglets, seulement sur Template JSLT ; « nouvelles » lisible', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: '3. Template JSLT' }))
    const toolbar = screen.getByRole('toolbar', { name: 'Actions du template' })
    expect(toolbar.closest('.ref-import-subtabs')).not.toBeNull()
    await user.click(screen.getByRole('tab', { name: '2. Aperçu' }))
    expect(screen.queryByRole('toolbar', { name: 'Actions du template' })).not.toBeInTheDocument()
  })
})

describe('Imports — réglages de lecture en attente gardés quand la fiche est relue (ticket a226b6c0)', () => {
  const separator = () => (screen.getByLabelText('Séparateur') as HTMLSelectElement).value
  const encoding = () => (screen.getByLabelText('Encodage') as HTMLSelectElement).value
  const topSave = () => screen.getByRole('button', { name: 'Enregistrer en haut' })
  const readingWrites = (calls: { method: string; path: string; body?: BodyInit | null }[]) =>
    calls.filter((c) => c.method === 'PUT' && c.path === `${BASE}/fournisseur/lecture`)

  async function rename(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'Renommer' }))
    const input = screen.getByLabelText('Libellé')
    await user.clear(input)
    await user.type(input, 'Globex Achats')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await screen.findByRole('heading', { name: 'Globex Achats' })
  }

  it('séparateur changé puis renommage : le séparateur reste, « Enregistrer » du haut reste actif', async () => {
    setup()
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Séparateur'), ',')
    await waitFor(() => expect(topSave()).toBeEnabled())
    await rename(user)
    expect(separator()).toBe(',')
    expect(topSave()).toBeEnabled()
  })

  it('fichier choisi (« , » cp1252) puis renommage : la lecture devinée reste et part après le dépôt', async () => {
    const calls = setup({ detection: { separator: ',', encoding: 'cp1252', header: true, sheet: '' } })
    const user = userEvent.setup()
    await screen.findByLabelText('Séparateur')
    const file = new File(['Pays,Canal\nFR,web\n'], 'nouveau.csv', { type: 'text/csv' })
    await user.upload(screen.getByLabelText('Remplacer le fichier d’exemple'), file)
    await screen.findByText(/Nouveau fichier d’exemple : nouveau\.csv/)
    expect([separator(), encoding()]).toEqual([',', 'cp1252'])
    await rename(user)
    expect([separator(), encoding()]).toEqual([',', 'cp1252'])
    await user.click(topSave())
    await waitFor(() => expect(readingWrites(calls)).toHaveLength(1))
    expect(JSON.parse(String(readingWrites(calls)[0].body))).toMatchObject({ separator: ',', encoding: 'cp1252' })
    // Enregistré : l'écran suit de nouveau la fiche, rien n'est plus en attente.
    await waitFor(() => expect(topSave()).toBeDisabled())
    expect([separator(), encoding()]).toEqual([',', 'cp1252'])
  })

  it('séparateur changé puis import lancé (fiche relue, dernier import changé) : le séparateur reste', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Séparateur'), ',')
    await user.click(screen.getByRole('tab', { name: '3. Template JSLT' }))
    await user.click(screen.getByRole('button', { name: (n) => n.startsWith(EXAMPLE) }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/fournisseur/import`)).toBe(true))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'GET' && c.path === `${BASE}/fournisseur`).length).toBeGreaterThan(1),
    )
    await user.click(screen.getByRole('tab', { name: '1. Fichier d’exemple' }))
    expect(separator()).toBe(',')
    expect(topSave()).toBeEnabled()
  })

  it('« Enregistrer les réglages » : la lecture enregistrée est affichée, plus rien en attente', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Séparateur'), ',')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les réglages' }))
    await waitFor(() => expect(readingWrites(calls)).toHaveLength(1))
    await waitFor(() => expect(topSave()).toBeDisabled())
    expect(separator()).toBe(',')
  })

  it('classeur Excel : la feuille choisie et non enregistrée reste après un renommage', async () => {
    setup({ detail: { format: 'xlsx', sheet: '' }, sheets: ['Dégressifs', 'Archives'] })
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Feuille'), 'Archives')
    await waitFor(() => expect(topSave()).toBeEnabled())
    await rename(user)
    expect((screen.getByLabelText('Feuille') as HTMLSelectElement).value).toBe('Archives')
    expect(topSave()).toBeEnabled()
  })
})
