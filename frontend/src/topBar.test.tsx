import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from './i18n'
import { App } from './App'
import { initials } from './components/Layout'

// La barre du haut tient sur une ligne en se réduisant selon la place (epic « Démarrer et
// publier sans aide », ticket 4). L'application entière est montée. Les tests n'ont pas de mise
// en page : la largeur que demande la barre est simulée, palier par palier.

const CAPS = [
  'spaces:read', 'sources:read', 'curation:read', 'referentiels:read', 'cartographie:read',
  'contrats:read', 'definitions:read', 'documentation:read', 'governance:read', 'remarks:use',
]
const MAIL = 'lea.martin@example.org'
const LONG = 'Librairie en ligne et boutique de jeux'

/** Largeur demandée par la barre selon le nombre de réductions, et celle de « Publier ». */
const NEEDS = [2000, 1840, 1640, 1500, 1450, 1330]
const PUBLISH = 70
const ALL = ['mail', 'view', 'space', 'search', 'brand']

let screenWidth = 1440
const rect = (top: number, bottom: number) => ({ top, bottom }) as DOMRect

function layOut(this: HTMLElement): DOMRect {
  const bar = this.closest<HTMLElement>('.topnav')
  if (!bar) return rect(0, 0)
  const applied = (bar.dataset.fit ?? '').split(' ').filter(Boolean).length
  const need = NEEDS[applied] + (bar.querySelector('.topnav-publish') ? PUBLISH : 0)
  // Trop large : le bloc de droite passe à la ligne, comme dans le navigateur.
  return need > screenWidth && this.closest('.topnav-right') ? rect(66, 106) : rect(10, 48)
}

function open(path: string, { width = 1440, count = 12, space = 'Boutique' }: { width?: number; count?: number | (() => number); space?: string } = {}) {
  screenWidth = width
  const spaceOf = (id: string, name: string) => ({
    id, name, slug: id, connection_id: 'c1', repo_url: `https://git.example.com/acme/${id}.git`,
    last_probe_status: 'valid', last_probe_at: null, created_at: '2026-01-01T00:00:00Z', my_rights: [],
  })
  const branches = () => ({
    branches: [{ id: 'b1', label: 'Principale', slug: 'principale', kind: 'base', git_ref: 'work/principale' }],
    viewed_branch_id: 'b1',
  })
  const routes: Partial<Record<string, () => unknown>> = {
    '/api/session': () => ({
      bootstrap_required: false, authenticated: true, user: { email: MAIL, role: 'user' },
      capabilities: CAPS, space_capabilities: [], is_admin: false,
    }),
    '/api/spaces': () => ({ spaces: [spaceOf('s1', space), spaceOf('s2', 'Jeux')] }),
    '/api/spaces/s1/branches': branches,
    '/api/spaces/s2/branches': branches,
    '/api/spaces/s1/branches/b1/draft': () => ({
      count: typeof count === 'number' ? count : count(), revision: 1, changed_upstream_count: 0, objects: [],
    }),
    '/api/spaces/s1/me': () => ({ capabilities: CAPS }),
    '/api/me/secrets': () => ({ secrets: [] }),
    '/api/me/bienvenue': () => ({ show: false, domain: null, spaces: [] }),
  }
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const route = routes[String(input).split('?')[0]]
    const body = route ? route() : { error: 'not_found' }
    return { ok: !!route, status: route ? 200 : 404, text: () => Promise.resolve(JSON.stringify(body)) }
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}

const bar = () => screen.findByRole('navigation', { name: 'Ossie Studio' })
const reductions = async () => ((await bar()).dataset.fit ?? '').split(' ').filter(Boolean)
const publish = () => screen.findByRole('link', { name: /^Publ/ })
const view = () => screen.findByRole('combobox', { name: 'Vue de la branche' })
const face = (select: HTMLElement) => select.parentElement?.querySelector('.bar-select-face') as HTMLElement

beforeEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr')
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(layOut)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('la barre du haut se réduit selon la place', () => {
  it.each([
    [2100, []],
    [1920, ['mail']],
    [1720, ['mail', 'view']],
    [1600, ['mail', 'view', 'space']],
    [1530, ['mail', 'view', 'space', 'search']],
    [1440, ALL],
    // Trop étroite même réduite : elle garde ses réductions, et deux lignes.
    [1280, ALL],
  ])('à %i px : %j', async (width, expected) => {
    open('/definitions', { width })
    await publish()
    await waitFor(async () => expect(await reductions()).toEqual(expected))
  })

  it('la fenêtre change de largeur : la barre suit, dans les deux sens', async () => {
    open('/definitions', { width: 2100 })
    await publish()
    expect(await reductions()).toEqual([])
    const resize = (width: number) =>
      act(() => {
        screenWidth = width
        window.dispatchEvent(new Event('resize'))
      })
    resize(1440)
    expect(await reductions()).toEqual(ALL)
    resize(2100)
    expect(await reductions()).toEqual([])
  })

  it('« Publier » apparaît : la barre se réduit pour lui faire sa place', async () => {
    let count = 0
    const client = open('/definitions', { width: 1850, count: () => count })
    await screen.findByRole('combobox', { name: 'Espace' })
    await waitFor(async () => expect(await reductions()).toEqual(['mail']))
    count = 12
    await act(() => client.invalidateQueries({ queryKey: ['draft'] }))
    await publish()
    expect(await reductions()).toEqual(['mail', 'view'])
  })
})

describe('chaque élément réduit garde son nom, son infobulle et ses gestes', () => {
  it('les huit entrées du menu ne changent ni de nom ni d’ordre', async () => {
    open('/definitions')
    await publish()
    const menu = (await bar()).querySelector('.topnav-menu') as HTMLElement
    expect([...menu.children].map((entry) => entry.textContent)).toEqual([
      'Référentiels', 'Définitions', 'Cartographie ▾', 'Collecte ▾', 'Modèles', 'Contrats', 'Documentation', 'Gouvernance',
    ])
  })

  it('la pastille : les initiales, l’adresse en nom et en infobulle, et en entier en haut du menu', async () => {
    open('/definitions')
    const user = within(await bar()).getByRole('button', { name: /lea\.martin@example\.org/ })
    expect(within(user).getByText('LM')).toHaveAttribute('title', MAIL)
    await userEvent.click(user)
    expect(screen.getByRole('menu').firstElementChild).toHaveTextContent(MAIL)
  })

  it('le logo : le nom de l’application reste lu, et un clic ouvre l’accueil', async () => {
    open('/definitions')
    const logo = within(await bar()).getByRole('link', { name: 'Ossie Studio' })
    expect(logo).toHaveAttribute('title', 'Accueil')
    await userEvent.click(logo)
    expect(await screen.findByRole('heading', { level: 1, name: 'Ossie Studio' })).toBeInTheDocument()
  })

  it('la recherche : la loupe dit son raccourci', async () => {
    open('/definitions')
    expect(within(await bar()).getByRole('button', { name: /Ctrl K/ })).toHaveAttribute('title', expect.stringContaining('Ctrl K'))
  })

  it('un nom d’espace long : entier au survol et dans la liste ; en choisir un autre', async () => {
    open('/definitions', { space: LONG })
    const select = await screen.findByRole('combobox', { name: 'Espace' })
    expect(select.parentElement).toHaveAttribute('title', `Espace : ${LONG}`)
    expect(within(select).getByRole('option', { name: `Espace : ${LONG}` })).toBeInTheDocument()
    await userEvent.selectOptions(select, 's2')
    expect(within(face(select)).getByText('Jeux')).toBeInTheDocument()
    expect(select.parentElement).toHaveAttribute('title', 'Espace : Jeux')
  })

  it('la vue : seule celle par défaut se réduit à une icône, une autre garde son nom', async () => {
    open('/definitions')
    const select = await view()
    const reducible = () => face(select).querySelector('.bar-view-default')
    expect(reducible()).toHaveTextContent('Vue : Avec mes modifications')
    expect(face(select).querySelector('svg')).toBeInTheDocument()
    expect(select.parentElement).toHaveAttribute('title', 'Vue : Avec mes modifications')
    for (const [mode, name] of [['published', 'Version publiée'], ['draft', 'Mes modifications seules']]) {
      await userEvent.selectOptions(select, mode)
      expect(reducible()).toBeNull()
      expect(face(select).querySelector('svg')).toBeNull()
      expect(face(select)).toHaveTextContent(`Vue : ${name}`)
    }
  })

  it('en anglais', async () => {
    await i18n.changeLanguage('en')
    open('/definitions')
    expect(await screen.findByRole('link', { name: 'Publish (12)' })).toBeInTheDocument()
    const select = await screen.findByRole('combobox', { name: 'Space' })
    expect(select.parentElement).toHaveAttribute('title', 'Space : Boutique')
    expect(await reductions()).toEqual(ALL)
  })
})

it.each([
  ['lea.martin@example.org', 'LM'],
  ['lea@example.org', 'LE'],
  ['l@example.org', 'L'],
  ['lea-marie.martin@example.org', 'LM'],
  ['.lea@example.org', '.L'],
])('initiales de %s : %s', (email, expected) => expect(initials(email)).toBe(expected))
