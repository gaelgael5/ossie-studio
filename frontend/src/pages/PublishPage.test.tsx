import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { PublishPage } from './PublishPage'

const DRAFT = {
  count: 1,
  revision: 2,
  changed_upstream_count: 0,
  objects: [{ path: 'sources/s/raw/O.schema.yaml', state: 'modified', changed_upstream: false }],
  // Commentaire du commit gardé avec le brouillon (lu et écrit aussi par l'agent).
  commit_message: '',
  limits: { commit_message: 5000 },
}

const EMPTY_DRAFT = { ...DRAFT, count: 0, revision: 0, objects: [] }

const CHANGES = {
  count: 1,
  mode: 'origin',
  sources: [
    {
      slug: 's',
      label: 'Source S',
      // Raw vit en base (ticket 1e5b3664) : plus d'objets raw, un nombre de fichiers retirés.
      raw_removed: 2,
      assets: [{ file: 'O.schema.yaml', title: 'Commande', state: 'modified', folder: null, path: 'sources/s/assets/O.schema.yaml' }],
      orphans: [{ file: 'ghost.schema.yaml', title: 'ghost.schema.yaml', state: 'orphan', folder: null, path: null }],
      other: [
        { path: 'sources/s/manifest.yaml', state: 'created' },
        { path: 'sources/s/documents/b.md', state: 'created' },
        { path: 'sources/s/documents/a.md', state: 'modified' },
      ],
    },
  ],
  other: [],
}

const QUEUE_IDLE = { state: null, position: null, ahead: 0, done: 0, total: 0 }

export const STATE = {
  view: 'draft',
  counts: { all: 3, problems: 2, errors: 1, warnings: 1, to_validate: 0, mine: 1, valid: 1 },
  errors_outside_draft: 1,
  comparison: { compared: true, disk_files: 3, index_files: 3, detected: 0 },
  last_pass: { at: '2026-11-28T10:00:00+00:00', trigger: 'import', error: null },
  queue: QUEUE_IDLE,
  files: [
    {
      path: 'referentiels/pays/valeurs.json',
      document_type: 'referentiel_valeur',
      identity: { referentiel: 'pays' },
      name: 'pays',
      draft: null,
      status: 'error',
      detected: false,
      problems: [
        { level: 'error', rule: 'referentiel', message_code: 'value_invalid', args: {}, blocking: true, published: true },
      ],
    },
    {
      path: 'sources/s/assets/O.schema.yaml',
      document_type: 'schema_asset',
      identity: { source: 's', name: 'O.schema.yaml' },
      name: 'O',
      draft: 'modified',
      status: 'warning',
      detected: false,
      problems: [
        { level: 'warning', rule: 'orphan_asset', message_code: 'asset_orphan', args: {}, blocking: false, published: false },
      ],
    },
  ],
  total: 2,
  limit: 200,
}

const PUBLICATION = {
  id: 'p1',
  branch: 'ossie/gael-1a2b3c4d/work/principale',
  target: 'work/principale',
  outcome: 'pr',
  status: 'pending',
  pr_id: '7',
  pr_url: 'https://github.com/o/r/pull/7',
  comment: 'Ma modif',
  commit: 'abc',
  created_at: '2026-11-29T10:00:00Z',
}
const PUBLISHED_MERGED = {
  commit: 'abc',
  published: 1,
  outcome: 'merged',
  branch: PUBLICATION.branch,
  pull_request: { id: '7', number: 7, url: PUBLICATION.pr_url, state: 'merged' },
  publication: { ...PUBLICATION, outcome: 'merged', status: 'merged' },
  merge_refused: null,
}

type Readiness = { ok: boolean; reasons: string[]; conflicts: string[]; pending_publication?: unknown; queue?: number } & Record<string, unknown>

function mockApi(
  readiness: Readiness,
  options: {
    changesFail?: boolean
    state?: unknown
    publish?: Record<string, unknown>
    shelve?: unknown
    recall?: unknown
    withdraw?: unknown
    merge?: unknown
    branches?: unknown
    queue?: unknown
    draft?: unknown
    leftover?: unknown
    labels?: unknown
    restore?: unknown
    restoreError?: { status: number; body: unknown }
    publishError?: { status: number; body: unknown }
    acceptError?: { status: number; body: unknown }
    /** La réponse de « Publier » attend cette promesse (calcul des fiches en cours). */
    publishGate?: Promise<void>
    progress?: unknown
    impacts?: unknown
    snapshots?: unknown
    /** Mon jeton, selon la demande : lu, enregistré, testé. */
    credential?: (method: string, path: string) => unknown
    /** La lecture de ce qui bloque attend cette promesse, ou échoue. */
    readinessGate?: Promise<void>
    readinessError?: { status: number; body: unknown }
  } = {},
) {
  const calls: { method: string; path: string; body?: BodyInit | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body })
      let body: unknown = {}
      if (method === 'POST' && path.endsWith('/draft/archive') && options.restoreError) {
        const { status, body: error } = options.restoreError
        return Promise.resolve({ ok: false, status, text: () => Promise.resolve(JSON.stringify(error)) })
      }
      if (method === 'POST' && path.endsWith('/review/accept') && options.acceptError) {
        const { status, body: error } = options.acceptError
        return Promise.resolve({ ok: false, status, text: () => Promise.resolve(JSON.stringify(error)) })
      }
      if (method === 'POST' && path.endsWith('/draft/publish') && options.publishError) {
        const { status, body: error } = options.publishError
        return Promise.resolve({ ok: false, status, text: () => Promise.resolve(JSON.stringify(error)) })
      }
      if (method === 'POST' && path.endsWith('/draft/publish') && options.publishGate) {
        const answer = { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(options.publish ?? PUBLISHED_MERGED)) }
        return options.publishGate.then(() => answer)
      }
      if (path.endsWith('/readiness') && options.readinessError) {
        const { status, body: error } = options.readinessError
        return Promise.resolve({ ok: false, status, text: () => Promise.resolve(JSON.stringify(error)) })
      }
      if (path.endsWith('/readiness') && options.readinessGate) {
        const answer = { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(readiness)) }
        return options.readinessGate.then(() => answer)
      }
      if (path.endsWith('/raw-explorer/changes') && options.changesFail)
        return Promise.resolve({ ok: false, status: 403, text: () => Promise.resolve(JSON.stringify({ error: 'forbidden' })) })
      if (method === 'PUT' && path.endsWith('/draft/commit-message'))
        body = { commit_message: (JSON.parse(String(init?.body)) as { message: string }).message }
      else if (path.endsWith('/raw-explorer/changes')) body = CHANGES
      else if (path.includes('/draft/merge'))
        body = {
          path: 'sources/s/raw/O.schema.yaml', state: 'modified', changed_upstream: true, readonly: true, collected: true,
          kind: 'conflict', structured: true, base: { a: 1 }, theirs: { a: 3 }, mine: { a: 2 }, theirs_absent: false,
          mine_absent: false, proposed: null, conflicts: [{ pointer: '/a', base: 1, theirs: 3, mine: 2 }],
          marker: '⟨ à choisir ⟩', auto: 0, texts: { base: 'a: 1\n', theirs: 'a: 3\n', mine: 'a: 2\n', proposed: null },
        }
      else if (path.endsWith('/draft')) body = options.draft ?? DRAFT
      else if (path.endsWith('/draft/labels')) body = { labels: options.labels ?? {} }
      else if (path.endsWith('/draft/leftover-raw')) body = options.leftover ?? { files: 0, sources: [] }
      else if (path.endsWith('/readiness'))
        body = { validation: { errors: 1, errors_outside_draft: 1, to_validate: 0, queue: QUEUE_IDLE }, ...readiness }
      else if (path.includes('/draft/validation/state')) body = options.state ?? STATE
      else if (path.endsWith('/draft/validation/passes')) body = { queued: true }
      else if (path.endsWith('/publish')) body = options.publish ?? PUBLISHED_MERGED
      else if (path.endsWith('/draft/publish/progress')) body = options.progress ?? { step: null, done: 0, total: 0 }
      else if (path.endsWith('/impacts')) body = options.impacts ?? { impacts: [], pending: 0 }
      else if (path.endsWith('/draft/cliches')) body = options.snapshots ?? {}
      else if (path.startsWith('/api/me/credentials') && options.credential) body = options.credential(method, path)
      else if (path.endsWith('/draft/shelve')) body = options.shelve
      else if (path.endsWith('/draft/publications'))
        body = options.queue ?? { base: 'work/principale', items: [], review_blocked: [], review: null }
      else if (path.includes('/review/diff')) body = { path: 'x', base: 'a: 1\n', mine: 'a: 2\n' }
      else if (path.endsWith('/review/commit')) body = { corrected: 1 }
      else if (path.endsWith('/review/accept') || path.endsWith('/review/refuse'))
        body = { publication: { ...PUBLICATION, status: 'merged' } }
      else if (path.endsWith('/review')) body = options.queue
      else if (path.endsWith('/draft/recall')) body = options.recall
      else if (method === 'POST' && path.endsWith('/draft/archive')) body = options.restore
      else if (path.endsWith('/draft/publication/withdraw')) body = options.withdraw
      else if (path.endsWith('/draft/publication/merge')) body = options.merge
      else if (path.endsWith('/api/spaces/s1/branches'))
        body = options.branches ?? {
          branches: [{ id: 'b1', label: 'Principale', slug: 'principale', kind: 'base', git_ref: 'work/principale' }],
          viewed_branch_id: 'b1',
        }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/spaces/s1/branches/b1/publish']}>
        <Routes>
          <Route path="/spaces/:spaceId/branches/:branchId/publish" element={<PublishPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('PublishPage', () => {
  it('chaque ligne du tableau : nom, type et état, chemin ; le lien mène au document (ticket 7027bd01)', async () => {
    const path = 'cartographie/objets/application/app-boutique.yaml'
    const broken = 'sources/caisse/manifest.yaml'
    const file = { document_type: null, identity: null, name: null, status: 'valid', detected: false, problems: [] }
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        state: {
          ...STATE,
          files: [
            {
              ...file,
              path,
              document_type: 'carto_objet',
              identity: { type: 'application', key: 'APP-BOUTIQUE' },
              label: { name: 'Boutique en ligne', kind: 'carto_objet', type_name: 'Application' },
              draft: 'modified',
            },
            { ...file, path: broken, label: { name: null, kind: 'source', type_name: null }, draft: null },
          ],
        },
      },
    )
    renderPage()
    const link = await screen.findByRole('link', { name: 'Boutique en ligne' })
    expect(link).toHaveAttribute('href', '/cartographie/objets/application/APP-BOUTIQUE')
    const parts = (row: Element) => [...row.querySelectorAll('.file-identity > *')].map((p) => p.textContent)
    expect(parts(link.closest('tr')!)).toEqual(['Boutique en ligne', 'Application·modifié', path])
    expect(parts(screen.getByText(broken).closest('tr')!)).toEqual([broken, 'Source·hors brouillon'])
    expect(screen.getByRole('searchbox', { name: 'Rechercher un nom, un chemin…' })).toBeInTheDocument()
  })

  it('l’arbre du brouillon porte les noms, y compris dans une source (ticket 7027bd01)', async () => {
    const guide = 'sources/s/documents/a.md'
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { labels: { [guide]: { name: 'Guide de la caisse', kind: 'documentation', type_name: null } } },
    )
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Déplier Sources' }))
    expect(await screen.findByRole('button', { name: 'Guide de la caisse' })).toHaveAttribute('title', guide)
    expect(calls.some((c) => c.path === '/api/spaces/s1/branches/b1/draft/labels')).toBe(true)
  })

  it('historique de la branche : il porte sur la branche de la page (ticket 37b89b0f)', async () => {
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Voir l’historique' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/spaces/s1/railmap?limit=200&branch_id=b1')).toBe(true),
    )
  })

  it('bouton inactif tant qu’une raison bloque, raisons affichées', async () => {
    mockApi({ ok: false, reasons: ['impacts_pending', 'credential_missing'], conflicts: [] })
    renderPage()
    await waitFor(() =>
      expect(screen.getByText('Des impacts restent à corriger ou à marquer « vérifié ».')).toBeInTheDocument(),
    )
    expect(screen.getByText('Votre jeton personnel n’est pas saisi.')).toBeInTheDocument()
    expect(screen.getByText('Pour publier, saisissez puis testez votre jeton personnel.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
  })

  it('brouillon vide : une note neutre, pas l’encadré des blocages (Gael, 20/12/2026)', async () => {
    mockApi({ ok: false, reasons: ['empty_draft', 'validation_errors'], conflicts: [] })
    renderPage()
    expect(await screen.findByText('Rien à publier : vous n’avez aucune modification en cours.')).toBeInTheDocument()
    expect(screen.queryByText('Ce qui bloque la publication')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
  })

  it('source en attente de publication : la raison nomme chaque source et dit d’attendre (ticket 15183a72)', async () => {
    mockApi({ ok: false, reasons: ['source_pending_publication'], conflicts: [], pending_sources: ['crm', 'erp'] })
    renderPage()
    expect(
      await screen.findByText(
        'Votre brouillon s’appuie sur les sources « crm », « erp », en attente de publication : elles ne sont déclarées que dans le brouillon d’une autre personne. Attendez leur publication pour publier.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
  })

  it('refus de « Publier » pour une source en attente : le message la nomme (ticket 15183a72)', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        publishError: {
          status: 409,
          body: {
            error: 'publish_not_ready',
            error_args: { reasons: ['source_pending_publication'], pending_sources: ['crm'] },
          },
        },
      },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    expect(
      await screen.findByText(
        'Votre brouillon s’appuie sur la source « crm », en attente de publication : elle n’est déclarée que dans le brouillon d’une autre personne. Attendez sa publication pour publier.',
      ),
    ).toBeInTheDocument()
  })

  it('sauvegarder mon brouillon : un lien qui télécharge l’archive du brouillon', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] })
    renderPage()
    const link = await screen.findByRole('link', { name: 'Sauvegarder mon brouillon (.zip)' })
    expect(link).toHaveAttribute('href', '/api/spaces/s1/branches/b1/draft/archive')
    expect(link).toHaveAttribute('download')
  })

  it('brouillon vide : pas de sauvegarde proposée, la restauration oui', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] }, { draft: EMPTY_DRAFT })
    renderPage()
    await screen.findByText('Aucune modification en cours sur cette branche.')
    expect(screen.queryByRole('link', { name: 'Sauvegarder mon brouillon (.zip)' })).not.toBeInTheDocument()
    // Restaurer reste possible : c'est le cas d'usage d'un brouillon vide.
    expect(screen.getByRole('button', { name: 'Restaurer une sauvegarde (.zip)' })).toBeEnabled()
  })

  it('restaurer une sauvegarde : confirmée, envoyée, le résultat dit et la fusion ouverte', async () => {
    const O = 'sources/s/raw/O.schema.yaml'
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { restore: { restored: [O, 'b'], identical: ['c'], replaced: [O], changed_upstream: [O] } },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Restaurer une sauvegarde (.zip)' })
    const file = new File(['zip'], 'brouillon-x.zip', { type: 'application/zip' })
    await user.upload(screen.getByLabelText('Restaurer une sauvegarde (.zip)'), file)
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('« brouillon-x.zip »'))
    expect(await screen.findByText('2 modifications restaurées dans votre brouillon.')).toBeInTheDocument()
    expect(screen.getByText('1 a remplacé la version de votre brouillon.')).toBeInTheDocument()
    expect(screen.getByText('1 était déjà publiée telle quelle : rien à restaurer.')).toBeInTheDocument()
    expect(screen.getByText('1 a changé sur la base depuis la sauvegarde : à fusionner.')).toBeInTheDocument()
    expect(await screen.findByText(/Objet collecté : sa fusion se consulte sans se modifier/)).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/draft/archive'))
    expect((post?.body as FormData).get('file')).toBe(file)
    confirm.mockRestore()
  })

  it('restaurer : annulé à la confirmation, rien n’est envoyé ; refus du serveur dit', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { restoreError: { status: 400, body: { error: 'draft_archive_invalid' } } },
    )
    const user = userEvent.setup()
    renderPage()
    const input = await screen.findByLabelText('Restaurer une sauvegarde (.zip)')
    const file = new File(['zip'], 'b.zip', { type: 'application/zip' })
    await user.upload(input, file)
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/draft/archive'))).toBe(false)
    confirm.mockReturnValue(true)
    await user.upload(input, file)
    expect(await screen.findByText(/Ce fichier n’est pas une sauvegarde de brouillon valide/)).toBeInTheDocument()
    confirm.mockRestore()
  })

  it('publie avec le commentaire quand rien ne bloque', async () => {
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] })
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    const button = screen.getByRole('button', { name: 'Publier' })
    expect(button).toBeDisabled() // commentaire vide
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(button)
    await waitFor(() => expect(screen.getByText('Publié et fusionné sur la base : 1 objet.')).toBeInTheDocument())
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/publish'))
    expect(JSON.parse((post?.body as string | undefined) ?? '{}')).toEqual({ comment: 'Ma modif' })
  })

  it('brouillon changé pendant « Publier » : le message dédié est affiché (décision de Gael, ticket db72c656)', async () => {
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { publishError: { status: 409, body: { error: 'publish_not_ready', error_args: { reasons: ['draft_changed'] } } } },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    expect(
      await screen.findByText('Votre brouillon a changé pendant la publication, vérifiez puis republiez.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('La publication n’est pas possible pour l’instant (voir ce qui bloque).')).toBeNull()
    // Ce qui bloque est relu, comme pour tout refus de publication.
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith('/readiness')).length).toBeGreaterThan(1))
  })

  it('autre motif de refus (validation) : le message général reste (ticket db72c656)', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { publishError: { status: 409, body: { error: 'publish_not_ready', error_args: { reasons: ['validation_errors'] } } } },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    expect(
      await screen.findByText('La publication n’est pas possible pour l’instant (voir ce qui bloque).'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Votre brouillon a changé pendant la publication/)).toBeNull()
  })

  it('commentaire du commit : celui gardé avec le brouillon remplit le champ (écrit par l’agent)', async () => {
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { draft: { ...DRAFT, commit_message: 'Titre du commit\n\nLe détail' } },
    )
    const user = userEvent.setup()
    renderPage()
    const field = screen.getByLabelText('Commentaire du commit')
    await waitFor(() => expect(field).toHaveValue('Titre du commit\n\nLe détail'))
    expect(field).toHaveAttribute('maxlength', '5000')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    await waitFor(() => expect(screen.getByText('Publié et fusionné sur la base : 1 objet.')).toBeInTheDocument())
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/publish'))
    expect(JSON.parse((post?.body as string | undefined) ?? '{}')).toEqual({ comment: 'Titre du commit\n\nLe détail' })
    // Publié : la publication garde le commentaire, le champ repart à vide.
    expect(field).toHaveValue('')
  })

  it('commentaire du commit : la saisie s’enregistre avec le brouillon, peu après la dernière frappe', async () => {
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] })
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Mon titre')
    await waitFor(
      () => expect(calls.some((c) => c.method === 'PUT' && c.path.endsWith('/draft/commit-message'))).toBe(true),
      { timeout: 2000 },
    )
    const puts = calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/draft/commit-message'))
    expect(puts).toHaveLength(1) // une seule écriture pour toute la frappe
    expect(puts[0].path).toBe('/api/spaces/s1/branches/b1/draft/commit-message')
    expect(JSON.parse(String(puts[0].body))).toEqual({ message: 'Mon titre' })
  })

  it('commentaire du commit : sans brouillon, rien ne s’enregistre', async () => {
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] }, { draft: EMPTY_DRAFT })
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Aucune modification en cours sur cette branche.')
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Rien')
    // Au-delà du délai d'enregistrement (600 ms) : toujours aucune écriture.
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })

  it('publication : l’avancement du calcul des fiches est montré pendant l’attente, puis ce qui a été produit (ticket cae6084d)', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        publishGate: gate,
        progress: { step: 'fiches', done: 2, total: 5 },
        publish: {
          ...PUBLISHED_MERGED,
          fiches: {
            written: ['cartographie/generated/application/a.indexation.gab.md', 'cartographie/generated/application/b.indexation.gab.md'],
            removed: ['cartographie/generated/application/c.indexation.gab.md'],
            computed: 5,
          },
        },
      },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    expect(await screen.findByText('Calcul des fiches produites : 2 / 5')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
    expect(calls.some((c) => c.method === 'GET' && c.path.endsWith('/draft/publish/progress'))).toBe(true)
    release()
    const status = await screen.findByText('Publié et fusionné sur la base : 1 objet.')
    expect(status.closest('[role="status"]')).toHaveTextContent('Fiches produites : 2 écrites, 1 supprimée.')
    expect(screen.queryByText('Calcul des fiches produites : 2 / 5')).toBeNull()
  })

  it('publication sans fiche produite : rien n’est dit des fiches (ticket cae6084d)', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] }, { publish: { ...PUBLISHED_MERGED, fiches: { written: [], removed: [], computed: 0 } } })
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    const status = await screen.findByText('Publié et fusionné sur la base : 1 objet.')
    expect(status.closest('[role="status"]')).not.toHaveTextContent('Fiches produites')
  })

  it('une fiche qui ne se calcule pas : le refus nomme l’objet et le gabarit (ticket cae6084d)', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        publishError: {
          status: 409,
          body: {
            error: 'publish_fiche_failed',
            error_args: { objet: 'Paiement', ref: 'application/PAIEMENT', gabarit: 'indexation', cause: 'titre introuvable' },
          },
        },
      },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    expect(
      await screen.findByText(
        'La fiche « indexation » de l’objet « Paiement » (application/PAIEMENT) n’a pas pu être calculée : titre introuvable. Rien n’a été publié.',
      ),
    ).toBeInTheDocument()
  })

  it('PR ouverte : le résultat donne le lien de la PR (ticket ee6b9813)', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        publish: {
          ...PUBLISHED_MERGED,
          outcome: 'pr',
          pull_request: { id: '7', number: 7, url: PUBLICATION.pr_url, state: 'open' },
          publication: PUBLICATION,
          merge_refused: 'At least 1 approving review is required.',
        },
      },
    )
    const user = userEvent.setup()
    renderPage()
    await screen.findByRole('button', { name: 'Déplier Sources' })
    await user.type(screen.getByLabelText('Commentaire du commit'), 'Ma modif')
    await user.click(screen.getByRole('button', { name: 'Publier' }))
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent(`Publié sur votre branche ${PUBLICATION.branch} : 1 objet, en attente de relecture`)
    expect(status).toHaveTextContent('La forge n’a pas fusionné tout de suite : At least 1 approving review is required.')
    expect(screen.getByRole('link', { name: 'Voir la pull request #7 sur la forge' })).toHaveAttribute('href', PUBLICATION.pr_url)
  })

  it('publication en attente : montrée, « Publier » désactivé avec la raison (ticket ee6b9813)', async () => {
    mockApi({ ok: false, reasons: ['publication_pending'], conflicts: [], pending_publication: PUBLICATION, queue: 1 })
    renderPage()
    const panel = await screen.findByRole('region', { name: 'Publication en attente' })
    expect(panel).toHaveTextContent(`Pull request ouverte depuis ${PUBLICATION.branch} vers work/principale`)
    expect(within(panel).getByRole('link', { name: 'Voir la pull request #7 sur la forge' })).toBeInTheDocument()
    expect(screen.getByText(/Vous avez déjà une publication en attente/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
  })

  it('droit de fusion et file non vide : la raison donne le nombre (ticket ee6b9813)', async () => {
    mockApi({ ok: false, reasons: ['publication_queue'], conflicts: [], queue: 2 })
    renderPage()
    expect(await screen.findByText('2 publications attendent d’être traitées sur cette branche : traitez-les d’abord, dans l’ordre.')).toBeInTheDocument()
  })

  it('mettre de côté : actif avec une publication en attente, le rappel attend (ticket e1825225)', async () => {
    const calls = mockApi(
      {
        ok: false,
        reasons: ['publication_pending'],
        conflicts: [],
        pending_publication: PUBLICATION,
        queue: 1,
        shelf: { count: 2, updated_at: '2026-11-29T11:00:00Z' },
        shelve_allowed: true,
        shelvable: 3,
        recall_blocked: ['publication_pending'],
      },
      { shelve: { shelved: 3, shelf: { count: 3, updated_at: '2026-11-29T12:00:00Z' } } },
    )
    const user = userEvent.setup()
    renderPage()
    const panel = await screen.findByRole('region', { name: 'Mise de côté' })
    expect(panel).toHaveTextContent('Mise de côté : 2 fichiers, depuis le')
    expect(within(panel).getByRole('button', { name: 'Rappeler mes modifications' })).toBeDisabled()
    expect(panel).toHaveTextContent('Le rappel sera possible une fois votre publication fusionnée, refusée ou retirée.')
    await user.click(within(panel).getByRole('button', { name: 'Mettre de côté (3)' }))
    expect(await screen.findByText('3 modifications mises de côté.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/draft/shelve'))).toBe(true)
  })

  it('rappeler : le résultat est dit, un objet changé sur la base ouvre la fusion (ticket e1825225)', async () => {
    const O = 'sources/s/raw/O.schema.yaml'
    mockApi(
      {
        ok: true,
        reasons: [],
        conflicts: [],
        shelf: { count: 3, updated_at: '2026-11-29T11:00:00Z' },
        shelve_allowed: false,
        shelvable: 0,
        recall_blocked: [],
      },
      { recall: { recalled: [O, 'b'], identical: ['c'], kept_newer: [], changed_upstream: [O] } },
    )
    const user = userEvent.setup()
    renderPage()
    const panel = await screen.findByRole('region', { name: 'Mise de côté' })
    expect(within(panel).queryByRole('button', { name: /Mettre de côté/ })).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Rappeler mes modifications' }))
    expect(await screen.findByText('2 modifications rappelées dans votre brouillon.')).toBeInTheDocument()
    expect(screen.getByText('1 était déjà identique à la base : elle n’est pas revenue.')).toBeInTheDocument()
    expect(screen.getByText('1 a changé sur la base entre-temps : à fusionner.')).toBeInTheDocument()
    expect(await screen.findByText(/Objet collecté : sa fusion se consulte sans se modifier/)).toBeInTheDocument()
  })

  it('retirer ma publication : confirmé, puis dit (ticket e1825225)', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const calls = mockApi(
      {
        ok: false,
        reasons: ['publication_pending'],
        conflicts: [],
        pending_publication: PUBLICATION,
        queue: 1,
        shelf: null,
        shelve_allowed: true,
        shelvable: 0,
        recall_blocked: ['shelf_empty', 'publication_pending'],
      },
      { withdraw: { publication: { ...PUBLICATION, status: 'withdrawn' } } },
    )
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByRole('button', { name: 'Mettre de côté (0)' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Retirer ma publication' }))
    expect(confirm).toHaveBeenCalled()
    expect(await screen.findByText('Publication retirée : son contenu est revenu dans votre brouillon.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/draft/publication/withdraw'))).toBe(true)
    confirm.mockRestore()
  })

  it('fusionner maintenant : la fusion de ma PR est reproposée, refus de la forge dit (07/12/2026)', async () => {
    const readiness = {
      ok: false,
      reasons: ['publication_pending'],
      conflicts: [],
      pending_publication: PUBLICATION,
      queue: 1,
      shelf: null,
      shelve_allowed: true,
      shelvable: 0,
      recall_blocked: ['shelf_empty', 'publication_pending'],
    }
    const calls = mockApi(readiness, { merge: { result: 'refused', reason: 'deux relecteurs exigés' } })
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Fusionner maintenant' }))
    expect(
      await screen.findByText('La forge refuse encore la fusion : deux relecteurs exigés. La publication reste en attente.'),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/draft/publication/merge'))).toBe(true)
  })

  it('fusionner maintenant : absent pour une publication « prête » sans PR', async () => {
    mockApi({
      ok: false,
      reasons: ['publication_pending'],
      conflicts: [],
      pending_publication: { ...PUBLICATION, outcome: 'ready', pr_id: null, pr_url: null },
      queue: 1,
    })
    renderPage()
    expect(await screen.findByRole('button', { name: 'Retirer ma publication' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fusionner maintenant' })).not.toBeInTheDocument()
  })

  it('file des publications : dans l’ordre, seule la première se traite (ticket 64a91c1c)', async () => {
    const item = (position: number, extra: Record<string, unknown> = {}) => ({
      ...PUBLICATION,
      id: `p${position}`,
      comment: `Publication ${position}`,
      position,
      author: `auteur${position}@x.org`,
      files: position,
      reviewer: null,
      processable: false,
      ...extra,
    })
    const queue = {
      base: 'work/principale',
      items: [item(1, { processable: true }), item(2, { outcome: 'ready', pr_url: null }), item(3)],
      review_blocked: [],
      review: null,
    }
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] }, { queue })
    const user = userEvent.setup()
    renderPage()
    const section = await screen.findByRole('region', { name: 'Publications en attente sur work/principale' })
    const rows = within(section).getAllByRole('listitem')
    expect(rows.map((r) => within(r).getByText(/^\d\. /).textContent)).toEqual([
      '1. Publication 1',
      '2. Publication 2',
      '3. Publication 3',
    ])
    expect(within(section).getAllByRole('button', { name: 'Traiter' })).toHaveLength(1)
    expect(rows[1]).toHaveTextContent('après la n° 1')
    expect(rows[1]).toHaveTextContent('prête pour la fusion')
    expect(rows[0]).toHaveTextContent('auteur1@x.org')
    expect(within(rows[0]).getByRole('link', { name: 'PR #7' })).toHaveAttribute('href', PUBLICATION.pr_url)
    await user.click(within(section).getByRole('button', { name: 'Traiter' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/draft/publications/p1/review'))).toBe(true),
    )
  })

  it('file : sans le droit, on voit sans pouvoir traiter, avec la raison (ticket 64a91c1c)', async () => {
    const queue = {
      base: 'work/principale',
      items: [{ ...PUBLICATION, position: 1, author: 'a@x.org', files: 1, reviewer: 'b@x.org', processable: false }],
      review_blocked: ['no_merge_right', 'review_in_progress'],
      review: null,
    }
    mockApi({ ok: true, reasons: [], conflicts: [] }, { queue })
    renderPage()
    const section = await screen.findByRole('region', { name: 'Publications en attente sur work/principale' })
    expect(within(section).getByRole('button', { name: 'Traiter' })).toBeDisabled()
    expect(section).toHaveTextContent('en cours de traitement par b@x.org')
    expect(section).toHaveTextContent('Traiter une publication demande le droit « Relire et fusionner ».')
  })

  it('traitement : fichiers, différence, éditer, enregistrer, accepter, refuser (ticket 64a91c1c)', async () => {
    const first = { ...PUBLICATION, position: 1, author: 'a@x.org', files: 1, reviewer: 'moi', processable: false }
    const review = {
      publication: first,
      started_at: '2026-11-29T12:00:00Z',
      files: [
        {
          path: 'referentiels/pays/valeurs.json',
          state: 'modified',
          document_type: 'referentiel_valeur',
          identity: { referentiel: 'pays' },
          corrected: true,
        },
      ],
      corrections: 1,
      golden: { ok: false, reasons: ['validation_errors'], conflicts: [] },
    }
    const queue = { base: 'work/principale', items: [first], review_blocked: [], review }
    const calls = mockApi({ ok: false, reasons: ['publication_queue'], conflicts: [], queue: 1 }, { queue })
    const user = userEvent.setup()
    renderPage()
    const panel = await screen.findByRole('region', { name: 'Traitement de la publication' })
    expect(panel).toHaveTextContent('a@x.org · ossie/gael-1a2b3c4d/work/principale → work/principale')
    expect(panel).toHaveTextContent('La vue « base + branche » a des erreurs')
    expect(within(panel).getByRole('button', { name: 'Accepter et fusionner sur work/principale' })).toBeDisabled()
    expect(within(panel).getByRole('link', { name: 'Éditer' })).toHaveAttribute('href', '/referentiels/pays')
    await user.click(within(panel).getByRole('button', { name: 'Voir' }))
    const diff = await within(panel).findByLabelText('Différence avec la base : referentiels/pays/valeurs.json')
    expect(diff).toHaveTextContent('- a: 1')
    expect(diff).toHaveTextContent('+ a: 2')
    await user.click(within(panel).getByRole('button', { name: 'Enregistrer mes corrections sur la branche (1)' }))
    expect(await screen.findByText('1 correction enregistrée sur la branche.')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Refuser' }))
    await user.type(within(panel).getByLabelText('Commentaire pour l’auteur (facultatif)'), 'Pas encore')
    await user.click(within(panel).getByRole('button', { name: 'Refuser la publication' }))
    await waitFor(() => {
      const refuse = calls.find((c) => c.path.endsWith('/review/refuse'))
      expect(refuse?.body).toBe(JSON.stringify({ comment: 'Pas encore' }))
    })
  })

  it('traitement : la règle d’or satisfaite, accepter fusionne (ticket 64a91c1c)', async () => {
    const first = { ...PUBLICATION, position: 1, author: 'a@x.org', files: 1, reviewer: 'moi', processable: false }
    const review = {
      publication: first,
      started_at: '2026-11-29T12:00:00Z',
      files: [],
      corrections: 0,
      golden: { ok: true, reasons: [], conflicts: [] },
    }
    const calls = mockApi(
      { ok: false, reasons: ['publication_queue'], conflicts: [], queue: 1 },
      { queue: { base: 'work/principale', items: [first], review_blocked: [], review } },
    )
    const user = userEvent.setup()
    renderPage()
    const panel = await screen.findByRole('region', { name: 'Traitement de la publication' })
    expect(panel).toHaveTextContent('Règle d’or satisfaite sur la vue « base + branche ».')
    expect(within(panel).getByRole('button', { name: 'Enregistrer mes corrections sur la branche (0)' })).toBeDisabled()
    await user.click(within(panel).getByRole('button', { name: 'Accepter et fusionner sur work/principale' }))
    expect(await screen.findByText('Publication fusionnée sur work/principale.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/review/accept'))).toBe(true)
  })

  it.each([
    [['draft_changed'], 'Le brouillon de traitement a changé pendant l’acceptation : vérifiez puis acceptez de nouveau.'],
    [['validation_errors'], 'La publication n’est pas possible pour l’instant (voir ce qui bloque).'],
  ])(
    'traitement : « Accepter » refusé (%s), le message dit pourquoi (décision de Gael, ticket 74096333)',
    async (reasons, message) => {
      const first = { ...PUBLICATION, position: 1, author: 'a@x.org', files: 1, reviewer: 'moi', processable: false }
      const review = {
        publication: first,
        started_at: '2026-11-29T12:00:00Z',
        files: [],
        corrections: 0,
        golden: { ok: true, reasons: [], conflicts: [] },
      }
      mockApi(
        { ok: false, reasons: ['publication_queue'], conflicts: [], queue: 1 },
        {
          queue: { base: 'work/principale', items: [first], review_blocked: [], review },
          acceptError: { status: 409, body: { error: 'publish_not_ready', error_args: { reasons } } },
        },
      )
      const user = userEvent.setup()
      renderPage()
      const panel = await screen.findByRole('region', { name: 'Traitement de la publication' })
      await user.click(within(panel).getByRole('button', { name: 'Accepter et fusionner sur work/principale' }))
      expect(await within(panel).findByText(message)).toBeInTheDocument()
      expect(screen.queryByText('Publication fusionnée sur work/principale.')).toBeNull()
    },
  )

  it('bloc Sources : la vue par source, chargée à l’ouverture ; le titre ouvre la fusion, que le serveur dit en lecture seule ou non (tickets 173c6ed6, 1e5b3664)', async () => {
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] })
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Déplier Sources' }))
    expect(calls.filter((c) => c.path.endsWith('/raw-explorer/changes'))).toHaveLength(1)
    expect(await screen.findByRole('region', { name: 'Source S' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'O.schema.yaml' })).toHaveAttribute('href', expect.stringContaining('/curation?'))
    // Plus d'objets raw (ticket 1e5b3664) : le retrait d'un raw/ resté, en un nombre, annulable.
    expect(screen.queryByRole('list', { name: /Objets raw/ })).not.toBeInTheDocument()
    expect(screen.getByText('Raw retiré du dépôt : 2 fichiers sous raw/')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Annuler la modification : retrait de raw/ (Source S)' })).toBeInTheDocument()
    // Orphelin : hors du brouillon, pas de fusion à ouvrir.
    expect(screen.queryByRole('button', { name: 'ghost.schema.yaml' })).not.toBeInTheDocument()
    // Autres fichiers en arbre, sans répéter sources/s/ (bug 7cfa1921).
    const others = screen.getByRole('list', { name: 'Autres fichiers (3)' })
    expect(within(others).getByRole('button', { name: 'Replier documents' })).toHaveTextContent('2 fichiers · 1 créé · 1 modifié')
    expect(within(others).getByText('manifest.yaml')).toBeInTheDocument()
    expect(within(others).queryByText('sources/s/manifest.yaml')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Commande' }))
    expect(await screen.findByText(/Objet collecté : sa fusion se consulte sans se modifier/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Valider la fusion' })).not.toBeInTheDocument()
  })

  it('ouvrir la page demande une passe ; progression, filtre et lignes à problème (ticket 48618517)', async () => {
    const calls = mockApi({ ok: false, reasons: ['validation_errors'], conflicts: [] })
    const user = userEvent.setup()
    renderPage()
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/validation/passes'))).toBe(true))
    expect(await screen.findByText('1 fichier en erreur')).toBeInTheDocument()
    expect(screen.getByText(/dernière passe complète : .* \(après un import\)/)).toBeInTheDocument()
    // Filtre « À problème » par défaut, avec ses comptes.
    expect(screen.getByRole('button', { name: 'À problème 2' })).toHaveAttribute('aria-pressed', 'true')
    expect(calls.some((c) => c.path.includes('/validation/state?filter=problems'))).toBe(true)
    // Une erreur hors brouillon, déjà publiée : mentionnée, et elle bloque.
    expect(screen.getAllByText('déjà en erreur dans la version publiée').length).toBeGreaterThan(0)
    expect(screen.getByText('hors brouillon')).toBeInTheDocument()
    expect(
      screen.getByText('1 fichier en erreur, dont 1 hors de votre brouillon : il faut le corriger pour publier.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publier' })).toBeDisabled()
    // Déplier une ligne : le message et le lien vers le document.
    await user.click(screen.getByRole('button', { name: 'Détail des problèmes de referentiels/pays/valeurs.json' }))
    expect(screen.getByRole('link', { name: 'Ouvrir le document' })).toHaveAttribute('href', '/referentiels/pays')
    // Changer de filtre relit la liste.
    await user.click(screen.getByRole('button', { name: 'En erreur 1' }))
    await waitFor(() => expect(calls.some((c) => c.path.includes('/validation/state?filter=errors'))).toBe(true))
  })

  it('ligne d’un contrat en erreur : « Ouvrir le contrat » mène à la page du contrat (bug 52d18d33)', async () => {
    // L'index ne rattache pas le manifeste d'un contrat à un type de document : la page
    // du contrat se lit dans le chemin, la clé y étant en minuscules.
    const contract = {
      path: 'contrats/librairie.ctr-livres.contrat.yaml',
      document_type: null,
      identity: null,
      name: null,
      draft: 'modified',
      status: 'error',
      detected: false,
      problems: [
        {
          level: 'error',
          rule: 'contract_sources',
          message_code: 'contract_version_source_missing',
          args: { contract: 'CTR-LIVRES', version: 'v1', source: 'catalogue' },
          blocking: true,
          published: false,
        },
      ],
    }
    mockApi({ ok: false, reasons: ['validation_errors'], conflicts: [] }, { state: { ...STATE, files: [contract], total: 1 } })
    const user = userEvent.setup()
    renderPage()
    expect(await screen.findByRole('link', { name: contract.path })).toHaveAttribute('href', '/contrats/CTR-LIVRES')
    await user.click(screen.getByRole('button', { name: `Détail des problèmes de ${contract.path}` }))
    expect(screen.getByRole('link', { name: 'Ouvrir le contrat' })).toHaveAttribute('href', '/contrats/CTR-LIVRES')
    expect(screen.queryByRole('link', { name: 'Ouvrir le document' })).not.toBeInTheDocument()
  })

  it('raw resté dans le dépôt : l’avis « Retirer sources/*/raw/ du dépôt » (ticket 1e5b3664)', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] }, { leftover: { files: 3, sources: [{ source: 's', files: 3 }] } })
    renderPage()
    expect(
      await screen.findByText(
        'Votre dépôt garde 3 fichiers sous sources/*/raw/ : raw vit désormais en base, plus rien ne les lit.',
      ),
    ).toBeInTheDocument()
  })

  it('bloc Sources : sans la vue par source (droit absent), l’arbre des fichiers', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] }, { changesFail: true })
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Déplier Sources' }))
    expect(await screen.findByText('O.schema.yaml')).toBeInTheDocument()
    expect(screen.getByText('s/')).toBeInTheDocument()
    expect(screen.getByText('raw/')).toBeInTheDocument()
  })
})

// La branche n'est plus dans l'en-tête (Gael, 07/12/2026) : la page Publier la dit, et
// propose d'en changer (fiche de l'espace) seulement s'il y en a plusieurs.
describe('PublishPage : branche', () => {
  it('dit la branche publiée, sans lien de changement quand elle est seule', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] })
    renderPage()
    expect(await screen.findByText('Principale')).toBeInTheDocument()
    expect(screen.getByText('Branche :')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'changer de branche' })).not.toBeInTheDocument()
  })

  it('plusieurs branches : le lien mène à la fiche de l’espace', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      {
        branches: {
          branches: [
            { id: 'b1', label: 'Principale', slug: 'principale', kind: 'base', git_ref: 'work/principale' },
            { id: 'b2', label: 'Fille', slug: 'fille', kind: 'child', git_ref: 'work/fille' },
          ],
          viewed_branch_id: 'b1',
        },
      },
    )
    renderPage()
    expect(await screen.findByRole('link', { name: 'changer de branche' })).toHaveAttribute('href', '/spaces/s1')
  })
})

// Le bloc du haut (epic « Démarrer et publier sans aide », ticket 3) : ce qui bloque, le
// commentaire et le bouton, avant tout le reste.
describe('PublishPage : bloc du haut', () => {
  const twelve = {
    ...DRAFT,
    count: 12,
    objects: Array.from({ length: 12 }, (_, i) => ({
      path: `definitions/livre-${i}.yaml`,
      state: 'modified',
      changed_upstream: false,
    })),
  }
  const HINT = 'Écrivez un commentaire pour publier.'
  const block = () => screen.findByRole('region', { name: 'Publier' })
  const button = (within_: HTMLElement) => within(within_).getByRole('button', { name: 'Publier' })
  /** Le lien d'une raison ; la flèche est pour l'œil seulement. */
  const target = (name: string) => screen.getByRole('link', { name }).getAttribute('href')

  it('réunit le nombre, les raisons, le commentaire et le bouton, avant la validation et les modifications', async () => {
    mockApi({ ok: false, reasons: ['validation_errors'], conflicts: [] }, { draft: twelve })
    renderPage()
    const top = await block()
    expect(await within(top).findByRole('heading', { name: 'Publier 12 modifications' })).toBeInTheDocument()
    expect(await within(top).findByRole('list', { name: 'Ce qui bloque la publication' })).toBeInTheDocument()
    expect(within(top).getByLabelText('Commentaire du commit')).toBeInTheDocument()
    expect(button(top)).toBeDisabled()
    for (const after of [
      await screen.findByRole('region', { name: 'Progression de la validation' }),
      screen.getByRole('heading', { name: 'Mes modifications' }),
    ])
      expect(top.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('une seule modification : au singulier', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] })
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Publier 1 modification' })).toBeInTheDocument()
  })

  it('sans commentaire : la raison est dite à côté du bouton, sans encadré ; au premier caractère, il s’active', async () => {
    mockApi({ ok: true, reasons: [], conflicts: [] })
    renderPage()
    const top = await block()
    expect(await within(top).findByText(HINT)).toBeInTheDocument()
    expect(button(top)).toBeDisabled()
    expect(screen.queryByText('Ce qui bloque la publication')).not.toBeInTheDocument()
    expect(within(top).queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.type(within(top).getByLabelText('Commentaire du commit'), 'M')
    expect(within(top).queryByText(HINT)).not.toBeInTheDocument()
    expect(button(top)).toBeEnabled()
  })

  it('un commentaire fait d’espaces ne compte pas ; avec une autre raison, le bouton reste inactif', async () => {
    mockApi({ ok: false, reasons: ['conflicts'], conflicts: [] })
    renderPage()
    const top = await block()
    const field = within(top).getByLabelText('Commentaire du commit')
    await within(top).findByText(HINT)
    await userEvent.type(field, '  ')
    expect(within(top).getByText(HINT)).toBeInTheDocument()
    await userEvent.type(field, 'Ma modif')
    expect(within(top).queryByText(HINT)).not.toBeInTheDocument()
    expect(button(top)).toBeDisabled()
  })

  it('chaque raison qui se règle ici mène à sa partie de la page', async () => {
    mockApi(
      {
        ok: false,
        reasons: ['publication_pending', 'conflicts', 'impacts_pending', 'snapshots_stale', 'validation_errors'],
        conflicts: ['definitions/livre-1.yaml'],
        pending_publication: PUBLICATION,
      },
      {
        draft: twelve,
        impacts: {
          impacts: [
            { path: 'definitions/auteur.yaml', reads: ['definitions/livre-1.yaml'], rules: [], verified: false },
            { path: 'definitions/editeur.yaml', reads: ['definitions/livre-1.yaml'], rules: [], verified: true },
          ],
          pending: 1,
        },
        snapshots: {
          items: [
            {
              id: 'i1', state: 'stale', genre: 'carto_modele', key: 'VUE', document: 'cartographie/modeles/vue.yaml',
              view: null, format: 'png', frame: {}, path: '/x', computed_at: '2026-12-01T00:00:00Z', fingerprint: 'f',
            },
          ],
          stale: 1,
          scale: 2,
        },
      },
    )
    renderPage()
    await screen.findByRole('link', { name: 'Voir les erreurs' })
    await screen.findByRole('link', { name: 'Impacts à traiter : 1' })
    await screen.findByRole('region', { name: 'Clichés exposés sur des sites tiers' })
    const inside = (href: string | null) => document.getElementById(String(href).slice(1))
    expect(inside(target('Publication en attente'))).toHaveTextContent('Pull request ouverte')
    expect(inside(target('Mes modifications'))).toHaveTextContent('Mes modifications')
    expect(inside(target('Impacts à traiter : 1'))).toHaveTextContent('definitions/auteur.yaml')
    expect(inside(target('Clichés exposés sur des sites tiers'))).toHaveTextContent('cartographie/modeles/vue.yaml')
    expect(inside(target('Voir les erreurs'))).toHaveTextContent('Afficher')
  })

  it('« Voir les erreurs » : le filtre « En erreur », sans la recherche en cours', async () => {
    const calls = mockApi({ ok: false, reasons: ['validation_errors'], conflicts: [] })
    renderPage()
    const search = await screen.findByRole('searchbox')
    await userEvent.type(search, 'zzz')
    await userEvent.click(await screen.findByRole('link', { name: 'Voir les erreurs' }))
    expect(screen.getByRole('button', { name: /^En erreur/ })).toHaveAttribute('aria-pressed', 'true')
    expect(search).toHaveValue('')
    await waitFor(() => {
      const last = calls.filter((c) => c.path.includes('/draft/validation/state')).at(-1)
      expect(last?.path).toContain('filter=errors')
      expect(last?.path).not.toContain('zzz')
    })
  })

  it('une raison qui ne dépend pas de la personne reste sans lien ; sans le droit, écrire un commentaire n’est pas proposé', async () => {
    mockApi({
      ok: false,
      reasons: ['no_publish_right', 'publication_queue', 'source_pending_publication', 'publish_in_progress'],
      conflicts: [],
      queue: 2,
      pending_sources: ['ventes'],
    })
    renderPage()
    const top = await block()
    expect(await within(top).findByText('Vous n’avez pas le droit de publier sur cet espace.')).toBeInTheDocument()
    expect(within(top).queryByRole('link')).not.toBeInTheDocument()
    expect(within(top).queryByText(HINT)).not.toBeInTheDocument()
    expect(button(top)).toBeDisabled()
  })

  it('jeton manquant : son champ est dans le bloc ; validé, la raison et le champ partent', async () => {
    const readiness: Readiness = { ok: false, reasons: ['credential_missing'], conflicts: [] }
    const token = { id: 'k1', connection_id: 'c1', forge: 'github', url: 'https://git.example.com', forge_login: null, error_code: null, checked_at: null }
    let status = 'a_saisir'
    const calls = mockApi(readiness, {
      credential: (method, path) => {
        if (method === 'PUT') status = 'jamais_teste'
        if (path.endsWith('/test')) {
          status = 'valide'
          readiness.reasons = []
        }
        return { ...token, status }
      },
    })
    renderPage()
    const top = await block()
    await userEvent.type(within(top).getByLabelText('Commentaire du commit'), 'Ma modif')
    await userEvent.type(await within(top).findByLabelText('Jeton personnel'), 'jeton-invente')
    await userEvent.click(within(top).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(button(top)).toBeEnabled())
    expect(within(top).queryByText('Votre jeton personnel n’est pas saisi.')).not.toBeInTheDocument()
    expect(within(top).queryByLabelText('Jeton personnel')).not.toBeInTheDocument()
    expect(calls.filter((c) => c.method !== 'GET' && c.path.startsWith('/api/me/credentials')).map((c) => c.path)).toEqual([
      '/api/me/credentials/k1',
      '/api/me/credentials/k1/test',
    ])
  })

  it('jeton refusé : le champ est ouvert, avec la raison du refus et « Tester »', async () => {
    mockApi(
      { ok: false, reasons: ['credential_not_valid'], conflicts: [] },
      {
        credential: () => ({
          id: 'k1', connection_id: 'c1', forge: 'github', url: 'https://git.example.com', forge_login: 'lea',
          error_code: 'credential_no_write', checked_at: null, status: 'refuse',
        }),
      },
    )
    renderPage()
    const top = await block()
    expect(await within(top).findByLabelText('Jeton personnel')).toBeInTheDocument()
    expect(within(top).getByText('Ce jeton n’a pas le droit d’écrire sur le dépôt de l’espace.')).toBeInTheDocument()
    expect(within(top).getByRole('button', { name: 'Tester le secret' })).toBeEnabled()
  })

  it('validation en cours : la raison avance seule, puis le bouton s’active', async () => {
    const running = (left: number) => ({
      ...STATE,
      counts: { ...STATE.counts, errors: 0, to_validate: left },
      queue: left ? { state: 'running', position: 0, ahead: 0, done: 0, total: left } : QUEUE_IDLE,
    })
    const readiness: Readiness = {
      ok: false,
      reasons: ['validation_pending'],
      conflicts: [],
      validation: { errors: 0, errors_outside_draft: 0, to_validate: 8, queue: running(8).queue },
    }
    const options: { state: unknown; draft: unknown } = {
      state: running(8),
      draft: { ...DRAFT, commit_message: 'Ma modif' },
    }
    mockApi(readiness, options)
    renderPage()
    const top = await block()
    expect(await within(top).findByText('Validation en cours : 8 fichiers restent à valider.')).toBeInTheDocument()
    expect(button(top)).toBeDisabled()
    options.state = running(3)
    readiness.validation = { errors: 0, errors_outside_draft: 0, to_validate: 3, queue: running(3).queue }
    expect(
      await within(top).findByText('Validation en cours : 3 fichiers restent à valider.', undefined, { timeout: 4000 }),
    ).toBeInTheDocument()
    options.state = running(0)
    readiness.reasons = []
    await waitFor(() => expect(button(top)).toBeEnabled(), { timeout: 4000 })
  }, 15_000)

  it('deux clics de suite : une seule publication, et l’avancement à côté du bouton', async () => {
    let finish = () => undefined as void
    const publishGate = new Promise<void>((resolve) => (finish = resolve))
    const calls = mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { publishGate, draft: { ...DRAFT, commit_message: 'Ma modif' }, progress: { step: 'fiches', done: 3, total: 9 } },
    )
    renderPage()
    const top = await block()
    await waitFor(() => expect(button(top)).toBeEnabled())
    // Le second arrive avant que React n'ait grisé le bouton.
    fireEvent.click(button(top))
    fireEvent.click(button(top))
    expect(await within(top).findByText('Calcul des fiches produites : 3 / 9')).toBeInTheDocument()
    expect(button(top)).toBeDisabled()
    finish()
    expect(await screen.findByText('Publié et fusionné sur la base : 1 objet.')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/draft/publish'))).toHaveLength(1)
  })

  it('publication refusée : l’erreur est dans le bloc, le commentaire reste, et l’on peut réessayer', async () => {
    const options: { publishError?: { status: number; body: unknown }; draft: unknown } = {
      publishError: { status: 409, body: { error: 'branch_changed_conflict' } },
      draft: { ...DRAFT, commit_message: 'Ma modif' },
    }
    const calls = mockApi({ ok: true, reasons: [], conflicts: [] }, options)
    renderPage()
    const top = await block()
    await waitFor(() => expect(button(top)).toBeEnabled())
    await userEvent.click(button(top))
    expect(await within(top).findByRole('alert')).toBeInTheDocument()
    expect(within(top).getByLabelText('Commentaire du commit')).toHaveValue('Ma modif')
    await waitFor(() => expect(button(top)).toBeEnabled())
    options.publishError = undefined
    await userEvent.click(button(top))
    expect(await screen.findByText('Publié et fusionné sur la base : 1 objet.')).toBeInTheDocument()
    expect(within(top).queryByRole('alert')).not.toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/draft/publish'))).toHaveLength(2)
  })

  it('brouillon vide : ni nombre, ni invitation à commenter', async () => {
    mockApi({ ok: false, reasons: ['empty_draft'], conflicts: [] }, { draft: EMPTY_DRAFT })
    renderPage()
    const top = await block()
    expect(await within(top).findByText('Rien à publier : vous n’avez aucune modification en cours.')).toBeInTheDocument()
    expect(within(top).queryByRole('heading')).not.toBeInTheDocument()
    expect(within(top).queryByText(HINT)).not.toBeInTheDocument()
    expect(button(top)).toBeDisabled()
  })

  it('tant que le serveur n’a pas dit ce qui bloque, le bouton attend', async () => {
    let answer = () => undefined as void
    const readinessGate = new Promise<void>((resolve) => (answer = resolve))
    mockApi({ ok: true, reasons: [], conflicts: [] }, { readinessGate, draft: { ...DRAFT, commit_message: 'Ma modif' } })
    renderPage()
    const top = await block()
    expect(await within(top).findByDisplayValue('Ma modif')).toBeInTheDocument()
    expect(within(top).getByText('Chargement…')).toBeInTheDocument()
    expect(button(top)).toBeDisabled()
    answer()
    await waitFor(() => expect(button(top)).toBeEnabled())
    expect(within(top).queryByText('Chargement…')).not.toBeInTheDocument()
  })

  it('ce qui bloque ne se lit pas : l’erreur est dite, et le serveur reste juge', async () => {
    mockApi(
      { ok: true, reasons: [], conflicts: [] },
      { readinessError: { status: 503, body: { error: 'repo_access_lost' } }, draft: { ...DRAFT, commit_message: 'Ma modif' } },
    )
    renderPage()
    const top = await block()
    expect(await within(top).findByRole('alert')).toBeInTheDocument()
    await waitFor(() => expect(button(top)).toBeEnabled())
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    try {
      mockApi({ ok: false, reasons: ['validation_errors'], conflicts: [] }, { draft: twelve })
      renderPage()
      expect(await screen.findByRole('heading', { name: 'Publish 12 changes' })).toBeInTheDocument()
      expect(await screen.findByText('Write a comment to publish.')).toBeInTheDocument()
      expect(await screen.findByRole('link', { name: 'See the errors' })).toBeInTheDocument()
    } finally {
      await i18n.changeLanguage('fr')
    }
  })
})
