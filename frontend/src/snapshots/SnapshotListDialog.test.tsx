import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { SnapshotItem, SnapshotList } from '../apiClient'
import { SnapshotListDialog } from './SnapshotListDialog'

// La liste des clichés d'un document (ticket 9ad67d49) : aperçu, format, dates (« jamais »),
// copier le lien, recadrer, supprimer avec confirmation ; lecture seule sans le droit
// d'exposer ; un pointeur sans entrée d'index « à recalculer ». Données inventées.

const BASE = '/api/spaces/s1/branches/b1/cliches'
const SEEN = '00000000-0000-4000-8000-000000000001'
const NEVER = '00000000-0000-4000-8000-000000000002'
const LOST = '00000000-0000-4000-8000-000000000003'
const FRAME = { cx: 10, cy: 10, zoom: 1, width: 300, height: 200 }

function item(id: string, extra: Partial<SnapshotItem> = {}): SnapshotItem {
  return {
    id,
    state: 'ok',
    path: `/public/cliches/${id}.png`,
    format: 'png',
    view: 'VUE-A',
    frame: FRAME,
    created_at: '2026-12-01T09:00:00+00:00',
    computed_at: '2026-12-02T10:00:00+00:00',
    last_loaded_at: null,
    pointed: true,
    ...extra,
  }
}

const LIST: SnapshotList = {
  genre: 'modeles',
  key: 'vue-test',
  published: true,
  fingerprint: 'empreinte-publiee',
  draft_changed: false,
  can_expose: true,
  frame: { scale: 2, presets: [{ width: 800, height: 600 }], min: 100, max: 2400, zoom_min: 0.05, zoom_max: 20 },
  formats: ['png', 'svg'],
  items: [
    item(SEEN, { format: 'svg', path: `/public/cliches/${SEEN}.svg`, last_loaded_at: '2026-12-09T14:30:00+00:00' }),
    item(NEVER),
    { id: LOST, state: 'lost', pointed: true },
  ],
}

function stubFetch() {
  const calls: { path: string; method: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      calls.push({ path, method: init?.method ?? 'GET' })
      const body = init?.method === 'DELETE' ? { id: NEVER, deleted: true, revision: 'r1' } : {}
      return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) }
    }),
  )
  return calls
}

function renderList(list: SnapshotList = LIST) {
  const onReframe = vi.fn()
  const onClose = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SnapshotListDialog
        spaceId="s1"
        branchId="b1"
        genre="modeles"
        docKey="vue-test"
        name="Vue de test"
        list={list}
        onReframe={onReframe}
        onClose={onClose}
      />
    </QueryClientProvider>,
  )
  return { onReframe, onClose }
}

function rowOf(text: string): HTMLElement {
  const row = screen.getAllByRole('listitem').find((li) => li.textContent?.includes(text))
  if (!row) throw new Error(`ligne introuvable : ${text}`)
  return row
}

afterEach(() => vi.unstubAllGlobals())

describe('Les clichés d’un document (ticket 9ad67d49)', () => {
  it('un document sans cliché : une liste vide, sans erreur', () => {
    stubFetch()
    renderList({ ...LIST, items: [] })
    expect(screen.getByText(/Aucun cliché/)).toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('aperçu, format, création et dernier chargement, « jamais » s’il n’a pas été chargé', () => {
    stubFetch()
    renderList()
    const seen = rowOf('SVG')
    const preview = within(seen).getByRole('img', { name: 'Aperçu du cliché (SVG)' })
    expect(preview).toHaveAttribute('src', `${BASE}/${SEEN}/image?v=2026-12-02T10%3A00%3A00%2B00%3A00`)
    expect(seen).toHaveTextContent('Créé le')
    expect(seen).not.toHaveTextContent('jamais')
    expect(seen).toHaveTextContent('vue VUE-A')
    const never = screen.getAllByRole('listitem')[1]!
    expect(never).toHaveTextContent('Dernier chargement : jamais')
    // Ticket f77ca91b : « Copier le lien » est un bouton comme « Ouvrir », pas un petit lien.
    expect(within(never).getByRole('button', { name: 'Copier le lien' })).toHaveClass('btn', 'btn-sm')
    expect(within(never).getByRole('link', { name: 'Ouvrir' })).toHaveAttribute('href', `${window.location.origin}/public/cliches/${NEVER}.png`)
  })

  it('la vue par son nom, la clé à défaut ; une pastille de format qui se voit (ticket f77ca91b)', () => {
    stubFetch()
    renderList({
      ...LIST,
      items: [item(SEEN, { view_name: 'Vue applicative' }), item(NEVER, { view_name: null }), item(LOST, { view: null })],
    })
    const [named, unnamed, none] = screen.getAllByRole('listitem')
    expect(named).toHaveTextContent('vue Vue applicative')
    expect(named).not.toHaveTextContent('VUE-A')
    expect(unnamed).toHaveTextContent('vue VUE-A')
    expect(none).not.toHaveTextContent('vue ')
    // `.badge` seul a un texte blanc sans fond : la pastille prend une teinte qui en a un.
    expect(within(named!).getByText('PNG')).toHaveClass('badge', 'badge-ok')
  })

  it('un pointeur sans entrée d’index : « à recalculer », sans erreur', () => {
    stubFetch()
    renderList()
    const lost = rowOf(LOST)
    expect(lost).toHaveTextContent('À recalculer')
    expect(within(lost).queryByRole('img')).toBeNull()
    expect(within(lost).queryByRole('button', { name: 'Copier le lien' })).toBeNull()
  })

  it('recadrer rouvre le cadre sur le cliché', async () => {
    stubFetch()
    const { onReframe } = renderList()
    const user = userEvent.setup()
    await user.click(within(screen.getAllByRole('listitem')[1]!).getByRole('button', { name: 'Recadrer' }))
    expect(onReframe).toHaveBeenCalledWith(LIST.items[1])
  })

  it('supprimer demande confirmation, dit que le lien cessera de fonctionner, puis supprime', async () => {
    const calls = stubFetch()
    renderList()
    const user = userEvent.setup()
    await user.click(within(screen.getAllByRole('listitem')[1]!).getByRole('button', { name: 'Supprimer' }))
    const confirm = await screen.findByRole('dialog', { name: 'Supprimer ce cliché ?' })
    expect(confirm).toHaveTextContent('cessera de fonctionner sur tous les sites qui l’affichent')
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0)
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Supprimer ce cliché ?' })).toBeNull())
    expect(calls.filter((c) => c.method === 'DELETE')).toEqual([
      { path: `${BASE}/${NEVER}?genre=modeles&cle=vue-test`, method: 'DELETE' },
    ])
  })

  it('un pointeur perdu se supprime aussi', async () => {
    const calls = stubFetch()
    renderList()
    const user = userEvent.setup()
    await user.click(within(rowOf(LOST)).getByRole('button', { name: 'Supprimer' }))
    const confirm = await screen.findByRole('dialog', { name: 'Supprimer ce cliché ?' })
    expect(confirm).toHaveTextContent('ne fonctionnait déjà plus')
    await user.click(within(confirm).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path.startsWith(`${BASE}/${LOST}?`))).toBe(true))
  })

  it('sans le droit d’exposer : lecture seule, « copier le lien » reste', () => {
    stubFetch()
    renderList({ ...LIST, can_expose: false })
    expect(screen.queryByRole('button', { name: 'Recadrer' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).toBeNull()
    expect(screen.getAllByRole('button', { name: 'Copier le lien' })).toHaveLength(2)
  })

  it('document sans version publiée : recadrer est inactif et dit pourquoi', () => {
    stubFetch()
    renderList({ ...LIST, published: false, fingerprint: null })
    const reframe = within(screen.getAllByRole('listitem')[1]!).getByRole('button', { name: 'Recadrer' })
    expect(reframe).toBeDisabled()
    expect(reframe).toHaveAttribute('title', expect.stringMatching(/publiez/i))
  })
})
