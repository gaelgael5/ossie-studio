import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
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
}

function stubFetch(list: SnapshotList, answer?: { status: number; body: unknown }) {
  const sent: Sent[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path.startsWith(BASE) && init?.method === 'POST') {
        const form = init.body as FormData
        const fields: Record<string, string> = {}
        form.forEach((value, key) => {
          if (typeof value === 'string') fields[key] = value
        })
        sent.push({ fields, image: form.get('image') as Blob })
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
    // Le lien, à copier.
    expect(await screen.findByDisplayValue(`${window.location.origin}/public/cliches/${GUID}.png`)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'copier' })).toBeInTheDocument()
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

  it('avec le droit : le bouton ouvre le cadre', async () => {
    renderButton(LIST)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Exposer sur un site tiers' }))
    expect(await screen.findByRole('dialog', { name: /Exposer « Vue de test »/ })).toBeInTheDocument()
  })
})
