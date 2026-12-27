import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ApiRequestError } from '../errors'
import type { SnapshotList } from '../apiClient'
import { ExposeButton } from './ExposeButton'
import { ExposeDialog } from './ExposeDialog'
import type { Drawing } from './snapshotSources'

// Exposer un modèle sur un site tiers (ticket 713ea657) : le cadre, les tailles proposées, le
// format, le cliché et son lien. Modèle abstrait et inventé (« vue-test »), GUID factice.

const BASE = '/api/spaces/s1/branches/b1/cliches'
const GUID = '00000000-0000-4000-8000-000000000001'
const DRAWING: Drawing = {
  svg:
    '<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="460" height="295" viewBox="80 80 460 295">' +
    '<rect x="80" y="80" width="460" height="295" fill="#ffffff"/></svg>',
  view: 'VUE-A',
  views: [
    { id: 'VUE-A', name: 'Vue A' },
    { id: 'VUE-B', name: 'Vue B' },
  ],
}
const LIST: SnapshotList = {
  genre: 'modeles',
  key: 'vue-test',
  published: true,
  fingerprint: 'empreinte-publiee',
  draft_changed: false,
  can_expose: true,
  frame: {
    scale: 2,
    presets: [
      { width: 800, height: 600 },
      { width: 1200, height: 800 },
      { width: 1600, height: 900 },
    ],
    min: 100,
    max: 2400,
    zoom_min: 0.05,
    zoom_max: 20,
  },
  formats: ['png', 'svg'],
  items: [],
}

interface Sent {
  fields: Record<string, string>
  image: Blob
  method: string
  path: string
}

function stubFetch(list: SnapshotList, answer?: { status: number; body: unknown }) {
  const sent: Sent[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path.startsWith(BASE) && (init?.method === 'POST' || init?.method === 'PUT')) {
        const form = init.body as FormData
        const fields: Record<string, string> = {}
        form.forEach((value, key) => {
          if (typeof value === 'string') fields[key] = value
        })
        sent.push({ fields, image: form.get('image') as Blob, method: init.method, path })
        const reply = answer ?? { status: 201, body: { id: GUID, state: 'ok', path: `/public/cliches/${GUID}.png`, pointed: true } }
        return { ok: reply.status < 400, status: reply.status, text: () => Promise.resolve(JSON.stringify(reply.body)) }
      }
      const body = path.startsWith(BASE) ? list : {}
      return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) }
    }),
  )
  return sent
}

function renderDialog(list: SnapshotList = LIST, extra: Partial<Parameters<typeof ExposeDialog>[0]> = {}) {
  const draw = vi.fn(async (view?: string) => ({ ...DRAWING, view: view ?? DRAWING.view }))
  const rasterize = vi.fn(async (_svg: string, size: { width: number; height: number }) => new Blob([`png ${size.width}x${size.height}`]))
  const onClose = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ExposeDialog
        spaceId="s1"
        branchId="b1"
        genre="modeles"
        docKey="vue-test"
        name="Vue de test"
        list={list}
        initialView="VUE-A"
        draw={draw}
        rasterize={rasterize}
        onClose={onClose}
        {...extra}
      />
    </QueryClientProvider>,
  )
  return { draw, rasterize, onClose }
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer sur un site tiers (ticket 713ea657)', () => {
  it('ouvre le cadre sur la première taille, centrée sur le dessin, et dit la taille de l’image', async () => {
    stubFetch(LIST)
    const { draw } = renderDialog()
    expect(await screen.findByText('Cadre 800 × 600 — image 1600 × 1200')).toBeInTheDocument()
    expect(draw).toHaveBeenCalledWith('VUE-A')
    expect(screen.getByRole('button', { name: '800 × 600' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '1600 × 900' })).toBeInTheDocument()
  })

  it('une taille proposée donne sa taille au cadre ; le SVG pris est exactement la zone, au double', async () => {
    const sent = stubFetch(LIST)
    renderDialog()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '1200 × 800' }))
    expect(screen.getByText('Cadre 1200 × 800 — image 2400 × 1600')).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'SVG' }))
    await user.click(screen.getByRole('button', { name: 'Prendre le cliché' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    const { fields, image } = sent[0]!
    expect(fields).toMatchObject({ genre: 'modeles', cle: 'vue-test', vue: 'VUE-A', format: 'svg', empreinte: 'empreinte-publiee' })
    // Centre de gravité du dessin (310 ; 227,5), zoom qui montre tout (jamais agrandi : 1).
    expect(JSON.parse(fields.cadre!)).toEqual({ cx: 310, cy: 227.5, zoom: 1, width: 1200, height: 800 })
    const svg = new DOMParser().parseFromString(await image.text(), 'image/svg+xml').documentElement
    expect([svg.getAttribute('viewBox'), svg.getAttribute('width'), svg.getAttribute('height')]).toEqual(['-290 -172.5 1200 800', '2400', '1600'])
    // Le lien, à copier : un bouton comme « Ouvrir » (ticket f77ca91b).
    expect(await screen.findByDisplayValue(`${window.location.origin}/public/cliches/${GUID}.png`)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copier le lien' })).toHaveClass('btn', 'btn-sm')
  })

  it('le PNG fait deux fois le cadre', async () => {
    const sent = stubFetch(LIST)
    const { rasterize } = renderDialog()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Prendre le cliché' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(rasterize).toHaveBeenCalledWith(expect.stringContaining('width="1600"'), { width: 1600, height: 1200 })
    expect(sent[0]!.fields.format).toBe('png')
  })

  it('un modèle à plusieurs vues : la vue choisie est redessinée et envoyée', async () => {
    const sent = stubFetch(LIST)
    const { draw } = renderDialog()
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vue' }), 'VUE-B')
    await waitFor(() => expect(draw).toHaveBeenCalledWith('VUE-B'))
    await user.click(screen.getByRole('button', { name: 'Prendre le cliché' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.fields.vue).toBe('VUE-B')
  })

  it('dit que le cliché montre la version publiée quand le brouillon la modifie', async () => {
    stubFetch(LIST)
    renderDialog({ ...LIST, draft_changed: true })
    expect(await screen.findByText(/montre la version publiée/)).toBeInTheDocument()
  })

  it('un refus du serveur est montré, sans lien', async () => {
    stubFetch(LIST, { status: 409, body: { error: 'snapshot_document_changed', error_args: { genre: 'modeles', key: 'vue-test' } } })
    renderDialog()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Prendre le cliché' }))
    expect(await screen.findByText(/a changé pendant le cadrage/)).toBeInTheDocument()
    expect(screen.queryByDisplayValue(/public\/cliches/)).toBeNull()
  })
})

describe('Recadrer un cliché (ticket 9ad67d49)', () => {
  const EXISTING = {
    id: GUID,
    state: 'ok' as const,
    path: `/public/cliches/${GUID}.svg`,
    format: 'svg' as const,
    view: 'VUE-B',
    frame: { cx: 200, cy: 150, zoom: 1.5, width: 300, height: 150 },
    created_at: '2026-12-01T09:00:00+00:00',
    computed_at: '2026-12-01T09:00:00+00:00',
    last_loaded_at: null,
    pointed: true,
  }

  it('rouvre le cadre sur ses paramètres ; le format du lien ne change pas ; même GUID', async () => {
    const sent = stubFetch(LIST)
    const { draw } = renderDialog(LIST, { existing: EXISTING })
    expect(await screen.findByRole('dialog', { name: /Recadrer le cliché de « Vue de test »/ })).toBeInTheDocument()
    expect(await screen.findByText('Cadre 300 × 150 — image 600 × 300')).toBeInTheDocument()
    expect(draw).toHaveBeenCalledWith('VUE-B')
    expect(screen.getByRole('radio', { name: 'SVG' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'PNG' })).toBeDisabled()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Reprendre le cliché' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.method).toBe('PUT')
    expect(sent[0]!.path).toBe(`${BASE}/${GUID}`)
    expect(sent[0]!.fields).toMatchObject({ vue: 'VUE-B', empreinte: 'empreinte-publiee' })
    expect(sent[0]!.fields.genre).toBeUndefined()
    expect(JSON.parse(sent[0]!.fields.cadre!)).toEqual(EXISTING.frame)
    expect(await screen.findByText(/Le lien n’a pas changé/)).toBeInTheDocument()
  })

  it('une autre vue repart de la première taille', async () => {
    stubFetch(LIST)
    renderDialog(LIST, { existing: EXISTING })
    expect(await screen.findByText('Cadre 300 × 150 — image 600 × 300')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Vue' }), 'VUE-A')
    expect(await screen.findByText('Cadre 800 × 600 — image 1600 × 1200')).toBeInTheDocument()
  })
})

// Ticket G7 (epic 0dcc66bc) : la vue demandée n'est pas dans la version publiée (ajoutée dans
// le brouillon, ou retirée depuis le cliché). La fenêtre montre une vue publiée et laisse en
// choisir une autre ; jamais la vue du brouillon.
describe('Exposer une vue qui n’est pas publiée (ticket G7)', () => {
  const unknownView = (view: string) =>
    new ApiRequestError({ error: 'export_view_unknown', error_args: { detail: view } }, 0)

  /** Un composant qui ne connaît que les vues publiées `views` (la première par défaut). */
  function publishedOnly(views: Drawing['views']) {
    return vi.fn(async (view?: string) => {
      if (view && !views.some((v) => v.id === view)) throw unknownView(view)
      return { ...DRAWING, view: view ?? views[0]!.id, views }
    })
  }

  it('plusieurs vues publiées : une vue publiée est dessinée, la liste « Vue » propose les autres, le cliché se prend', async () => {
    const sent = stubFetch(LIST)
    const draw = publishedOnly(DRAWING.views)
    renderDialog(LIST, { initialView: 'VUE-BROUILLON', draw })
    expect(await screen.findByText('Cadre 800 × 600 — image 1600 × 1200')).toBeInTheDocument()
    expect(screen.getByText(/La vue « VUE-BROUILLON » n’est pas dans la version publiée/)).toBeInTheDocument()
    expect(screen.queryByText(/Vue introuvable/)).toBeNull()
    const select = screen.getByRole('combobox', { name: 'Vue' })
    expect(select).toHaveValue('VUE-A')
    expect(Array.from((select as HTMLSelectElement).options).map((o) => o.value)).toEqual(['VUE-A', 'VUE-B'])
    expect(draw).toHaveBeenCalledWith('VUE-BROUILLON')
    expect(draw).toHaveBeenCalledWith(undefined)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Prendre le cliché' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.fields.vue).toBe('VUE-A')
  })

  it('choisir une autre vue publiée : elle est dessinée, le message disparaît', async () => {
    stubFetch(LIST)
    const draw = publishedOnly(DRAWING.views)
    renderDialog(LIST, { initialView: 'VUE-BROUILLON', draw })
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vue' }), 'VUE-B')
    await waitFor(() => expect(draw).toHaveBeenCalledWith('VUE-B'))
    await waitFor(() => expect(screen.queryByText(/n’est pas dans la version publiée/)).toBeNull())
  })

  it('une seule vue publiée : elle est dessinée, un texte dit que la vue demandée n’est pas publiée', async () => {
    stubFetch(LIST)
    renderDialog(LIST, { initialView: 'VUE-BROUILLON', draw: publishedOnly([{ id: 'VUE-A', name: 'Vue A' }]) })
    expect(await screen.findByText('Cadre 800 × 600 — image 1600 × 1200')).toBeInTheDocument()
    expect(screen.getByText(/La vue « VUE-BROUILLON » n’est pas dans la version publiée/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Prendre le cliché' })).toBeEnabled()
  })

  it('recadrer un cliché dont la vue a été retirée de la version publiée : même repli, cadre de départ', async () => {
    stubFetch(LIST)
    const existing = {
      id: GUID, state: 'ok' as const, path: `/public/cliches/${GUID}.svg`, format: 'svg' as const, view: 'VUE-RETIREE',
      frame: { cx: 200, cy: 150, zoom: 1.5, width: 300, height: 150 },
      created_at: '2026-12-01T09:00:00+00:00', computed_at: '2026-12-01T09:00:00+00:00', last_loaded_at: null, pointed: true,
    }
    renderDialog(LIST, { existing, draw: publishedOnly(DRAWING.views) })
    expect(await screen.findByText('Cadre 800 × 600 — image 1600 × 1200')).toBeInTheDocument()
    expect(screen.getByText(/La vue « VUE-RETIREE » n’est pas dans la version publiée/)).toBeInTheDocument()
  })

  it('un autre refus du dessin est montré comme avant, sans repli', async () => {
    stubFetch(LIST)
    const draw = vi.fn(async () => {
      throw new ApiRequestError({ error: 'export_failed', error_args: { detail: 'panne du composant' } }, 0)
    })
    renderDialog(LIST, { initialView: 'VUE-BROUILLON', draw })
    expect(await screen.findByText(/panne du composant/)).toBeInTheDocument()
    expect(draw).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(/n’est pas dans la version publiée/)).toBeNull()
  })

  it('une vue publiée demandée : comportement inchangé, aucun message', async () => {
    stubFetch(LIST)
    const draw = publishedOnly(DRAWING.views)
    renderDialog(LIST, { initialView: 'VUE-B', draw })
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Vue' })).toHaveValue('VUE-B'))
    expect(draw).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(/n’est pas dans la version publiée/)).toBeNull()
  })
})

describe('Le bouton « Exposer sur un site tiers »', () => {
  function renderButton(list: SnapshotList) {
    stubFetch(list)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ExposeButton spaceId="s1" branchId="b1" genre="modeles" docKey="vue-test" name="Vue de test" />
      </QueryClientProvider>,
    )
  }

  it('sans le droit d’exposer : aucun bouton', async () => {
    renderButton({ ...LIST, can_expose: false })
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).toBeNull()
  })

  it('document sans version publiée : bouton inactif, qui dit pourquoi', async () => {
    renderButton({ ...LIST, published: false, fingerprint: null })
    const button = await screen.findByRole('button', { name: 'Exposer sur un site tiers' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('title', expect.stringMatching(/publiez/i))
  })

  it('lecture seule (ticket 9ad67d49) : la liste des clichés, sans le bouton d’exposer', async () => {
    const item = { id: GUID, state: 'ok' as const, path: `/public/cliches/${GUID}.png`, format: 'png' as const, pointed: true }
    renderButton({ ...LIST, can_expose: false, items: [item] })
    expect(await screen.findByRole('button', { name: 'Clichés exposés (1)' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Exposer sur un site tiers' })).toBeNull()
  })

  it('avec le droit, sans cliché : la liste s’ouvre, vide, sans erreur', async () => {
    renderButton(LIST)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Clichés exposés (0)' }))
    const dialog = await screen.findByRole('dialog', { name: /Clichés exposés de « Vue de test »/ })
    expect(dialog).toHaveTextContent('Aucun cliché')
  })

  it('avec le droit : le bouton ouvre le cadre', async () => {
    renderButton(LIST)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Exposer sur un site tiers' }))
    expect(await screen.findByRole('dialog', { name: /Exposer « Vue de test »/ })).toBeInTheDocument()
  })
})
