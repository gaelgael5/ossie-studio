import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { SnapshotGenre, SnapshotSyncItem, SnapshotSyncList } from '../apiClient'
import { SnapshotSyncSection } from './SnapshotSyncSection'
import type { At, DrawFn, Drawing } from './snapshotSources'

// Resynchroniser les clichés à la publication (ticket 417b9411) : la page de publication dit
// quelles images exposées sont à recalculer, les recalcule dans le navigateur avec les
// paramètres de l'index, propose de voir la nouvelle image, et liste les liens qui vont
// disparaître. Document abstrait et inventé (« vue-test »), GUID et empreintes factices.

const LIST_PATH = '/api/spaces/s1/branches/b1/draft/cliches'
const FP = 'a'.repeat(64)
const DRAWING: Drawing = {
  svg:
    '<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="460" height="295" viewBox="80 80 460 295">' +
    '<rect x="80" y="80" width="460" height="295" fill="#ffffff"/></svg>',
  view: 'VUE-A',
  views: [],
}

function item(id: string, state: SnapshotSyncItem['state'], extra: Partial<SnapshotSyncItem> = {}): SnapshotSyncItem {
  return {
    id,
    state,
    genre: 'modeles',
    key: 'vue-test',
    document: 'cartographie/modeles/vue-test.modele.yaml',
    view: 'VUE-A',
    format: 'png',
    frame: { cx: 200, cy: 150, zoom: 1, width: 300, height: 200 },
    path: `/public/cliches/${id}.png`,
    computed_at: '2026-12-10T08:00:00+00:00',
    fingerprint: state === 'removed' ? null : FP,
    ...extra,
  }
}

const GUID_1 = '00000000-0000-4000-8000-000000000001'
const GUID_2 = '00000000-0000-4000-8000-000000000002'
const GUID_3 = '00000000-0000-4000-8000-000000000003'

function stubFetch(lists: SnapshotSyncList[]) {
  const sent: { path: string; fields: Record<string, string>; image: Blob }[] = []
  let reads = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        const form = init.body as FormData
        const fields: Record<string, string> = {}
        form.forEach((value, key) => {
          if (typeof value === 'string') fields[key] = value
        })
        sent.push({ path, fields, image: form.get('image') as Blob })
        return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ state: 'synced' })) }
      }
      const body = path === LIST_PATH ? lists[Math.min(reads++, lists.length - 1)] : {}
      return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) }
    }),
  )
  return sent
}

function renderSection() {
  const drawingFor = vi.fn<(genre: SnapshotGenre, at: At) => DrawFn>(() => vi.fn(async (view?: string) => ({ ...DRAWING, view })))
  const rasterize = vi.fn(async (_svg: string, size: { width: number; height: number }) => new Blob([`png ${size.width}x${size.height}`]))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SnapshotSyncSection spaceId="s1" branchId="b1" drawingFor={drawingFor} rasterize={rasterize} />
    </QueryClientProvider>,
  )
  return { drawingFor, rasterize }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Clichés à resynchroniser sur la page de publication (ticket 417b9411)', () => {
  it('rien à dire : la section n’apparaît pas', async () => {
    stubFetch([{ items: [], stale: 0, scale: 2 }])
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <SnapshotSyncSection spaceId="s1" branchId="b1" />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('deux images à recalculer : signalées, recalculées avec les paramètres de l’index, puis la nouvelle image se montre', async () => {
    const before = { items: [item(GUID_1, 'stale'), item(GUID_2, 'stale', { format: 'svg', path: `/public/cliches/${GUID_2}.svg` })], stale: 2, scale: 2 }
    const after = { items: [item(GUID_1, 'synced'), item(GUID_2, 'synced', { format: 'svg' })], stale: 0, scale: 2 }
    const sent = stubFetch([before, after])
    const { drawingFor, rasterize } = renderSection()
    expect(await screen.findAllByText('À resynchroniser')).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: 'Resynchroniser les images (2)' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    // Un seul chargement du document pour ses deux clichés, dans le brouillon.
    expect(drawingFor).toHaveBeenCalledTimes(1)
    expect(drawingFor).toHaveBeenCalledWith('modeles', { spaceId: 's1', branchId: 'b1', key: 'vue-test' })
    // Le PNG au double du cadre de l'index ; le SVG découpé sur la même zone.
    expect(rasterize).toHaveBeenCalledTimes(1)
    expect(rasterize.mock.calls[0][1]).toEqual({ width: 600, height: 400 })
    expect(sent[0].path).toBe(`${LIST_PATH}/${GUID_1}/resync`)
    expect(sent[0].fields).toEqual({ empreinte: FP })
    const svg = await sent[1].image.text()
    expect(svg).toContain('viewBox="50 50 300 200"')
    expect(svg).toContain('width="600"')
    expect(await screen.findAllByText(/Resynchronisée/)).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /Resynchroniser les images/ })).toBeNull()
    const preview = screen.getAllByRole('img')[0]
    expect(preview.getAttribute('src')).toBe(`/api/spaces/s1/branches/b1/cliches/${GUID_1}/image?empreinte=${FP}`)
  })

  it('une image déjà resynchronisée se montre à la demande', async () => {
    stubFetch([{ items: [item(GUID_1, 'synced')], stale: 0, scale: 2 }])
    renderSection()
    await userEvent.click(await screen.findByRole('button', { name: 'Voir la nouvelle image' }))
    expect(screen.getByRole('img')).toHaveAttribute('src', `/api/spaces/s1/branches/b1/cliches/${GUID_1}/image?empreinte=${FP}`)
    await userEvent.click(screen.getByRole('button', { name: 'Masquer la nouvelle image' }))
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('document supprimé : le lien qui va disparaître est listé', async () => {
    stubFetch([{ items: [item(GUID_3, 'removed')], stale: 0, scale: 2 }])
    renderSection()
    expect(await screen.findByText('Le lien disparaîtra à la fusion')).toBeInTheDocument()
    expect(screen.getByText(`${window.location.origin}/public/cliches/${GUID_3}.png`)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Resynchroniser/ })).toBeNull()
  })
})
