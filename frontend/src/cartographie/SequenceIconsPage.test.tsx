import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SequenceIconsPage } from './SequenceIconsPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// Écran « Personnalisation des séquences » : le catalogue d'icônes (feature 2299a04a) et
// l'écart entre participants de l'espace (feature 150a1bcb), contre une API simulée qui tient
// le catalogue et le réglage en mémoire. Exemples inventés (librairie, Acme).
const URL = '/api/spaces/s1/branches/b1/cartographie/icones-sequences'
const SETTINGS_URL = '/api/spaces/s1/branches/b1/cartographie/personnalisation/sequence'
const DRAWN = (shape: string) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${shape}</svg>`
const BASE_SET: Record<string, string> = {
  personne: DRAWN('<circle cx="12" cy="8" r="4" fill="currentColor"/>'),
  serveur: DRAWN('<rect x="4" y="4" width="16" height="16" fill="currentColor"/>'),
}
type Icon = { name: string; origin: 'ossie' | 'espace'; overrides: boolean; path: string | null; svg: string; types: string[]; state: string | null }
let space: Record<string, string>
let types: Record<string, string>
let spaceCaps: string[]
let gapSetting: number | null
const writes: { method: string; url: string; body?: unknown }[] = []

function catalog(extra: Record<string, unknown> = {}) {
  const icons: Record<string, Icon> = {}
  for (const [name, svg] of Object.entries(BASE_SET)) icons[name] = { name, origin: 'ossie', overrides: false, path: null, svg, types: [], state: null }
  for (const [name, svg] of Object.entries(space)) {
    icons[name] = { name, origin: 'espace', overrides: name in BASE_SET, path: `cartographie/sequences/icones/${name}.svg`, svg, types: [], state: 'created' }
  }
  for (const [slug, name] of Object.entries(types)) icons[name]?.types.push(slug)
  return { path: 'cartographie/sequences/icones', max_bytes: 51200, icons: Object.values(icons).sort((a, b) => a.name.localeCompare(b.name)), problems: [], ...extra }
}

function refusal(error: string, args: Record<string, unknown> = {}) {
  return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify({ error, error_args: args })) })
}

beforeEach(() => {
  space = {}
  types = {}
  writes.length = 0
  gapSetting = null
  spaceCaps = ['cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const json = (body: unknown) => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      const method = init?.method ?? 'GET'
      if (url === '/api/session') return json({ authenticated: true, capabilities: spaceCaps })
      if (url === '/api/spaces/s1/me') return json({ capabilities: spaceCaps })
      if (url === SETTINGS_URL) {
        const settings = () => ({ path: 'cartographie/personnalisation/sequence.yaml', participant_gap: gapSetting, default: 42, max: 400, problems: [] })
        if (method === 'PUT') {
          const sent = JSON.parse(String(init!.body)) as { participant_gap: number | null }
          writes.push({ method, url, body: sent })
          gapSetting = sent.participant_gap
          return json({ ...settings(), revision: 'r2' })
        }
        return json(settings())
      }
      if (!url.startsWith(URL)) return json({})
      const body = init?.body ? (JSON.parse(String(init.body)) as { name?: string; svg: string }) : undefined
      if (method !== 'GET') writes.push({ method, url, body })
      const name = method === 'POST' ? body!.name! : decodeURIComponent(url.slice(URL.length + 1))
      if (method === 'POST' || method === 'PUT') {
        // Ce que le service refuse (enabler 45ff9e2d) : rien n'est écrit.
        if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(name)) return refusal('carto_sequence_icon_name_invalid', { name })
        if (body!.svg.includes('<script')) return refusal('carto_sequence_icon_script', { detail: '<script>' })
        space[name] = body!.svg
        return json(catalog())
      }
      if (method === 'DELETE') {
        delete space[name]
        return json(catalog({ restored: name in BASE_SET }))
      }
      return json(catalog())
    }),
  )
})
afterEach(() => vi.unstubAllGlobals())

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SequenceIconsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const row = (name: string) => screen.getByRole('cell', { name }).closest('tr') as HTMLElement

async function addIcon(user: ReturnType<typeof userEvent.setup>, fileName: string, svg: string) {
  await user.click(await screen.findByRole('button', { name: '+ Nouvelle icône' }))
  const dialog = screen.getByRole('dialog', { name: 'Ajouter une icône' })
  await user.upload(within(dialog).getByLabelText('Fichier SVG'), new File([svg], fileName, { type: 'image/svg+xml' }))
  await waitFor(() => expect(within(dialog).getByLabelText('Ou collez le texte du SVG')).toHaveValue(svg))
  return dialog
}

describe('Icônes des séquences (feature 2299a04a)', () => {
  it('espace neuf : le jeu de base, d’origine Ossie, avec ses aperçus (critère 1)', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Personnalisation des séquences', level: 1 })
    await screen.findByRole('cell', { name: 'personne' })
    expect(screen.getByRole('heading', { name: 'Icônes' })).toBeInTheDocument()
    expect(within(row('personne')).getByText('Ossie')).toBeInTheDocument()
    expect(within(row('serveur')).getByText('Ossie')).toBeInTheDocument()
    // Une icône d'Ossie ne se remplace ni ne se retire.
    expect(within(row('personne')).queryByRole('button')).not.toBeInTheDocument()
  })

  it('l’aperçu est inséré dans la page, en currentColor : il suit la couleur du texte (critère 7)', async () => {
    setup()
    await screen.findByRole('cell', { name: 'personne' })
    const preview = row('personne').querySelector('.sequence-icon-preview')
    expect(preview?.querySelector('svg')).not.toBeNull()
    expect(preview?.querySelector('img')).toBeNull()
    expect(preview?.querySelector('circle')?.getAttribute('fill')).toBe('currentColor')
  })

  it('le filtre cherche par nom', async () => {
    setup()
    const user = userEvent.setup()
    await screen.findByRole('cell', { name: 'personne' })
    await user.type(screen.getByRole('searchbox', { name: 'Chercher une icône par son nom' }), 'serv')
    expect(screen.queryByRole('cell', { name: 'personne' })).not.toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'serveur' })).toBeInTheDocument()
  })

  it('déposer « serveur-acme.svg » : nom proposé depuis le fichier, icône d’origine Espace dans le brouillon (critère 2)', async () => {
    setup()
    const user = userEvent.setup()
    const dialog = await addIcon(user, 'Serveur Acme.svg', DRAWN('<path d="M2 12h20"/>'))
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('serveur-acme')
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(writes).toEqual([{ method: 'POST', url: URL, body: { name: 'serveur-acme', svg: DRAWN('<path d="M2 12h20"/>') } }])
    expect(within(row('serveur-acme')).getByText('Espace')).toBeInTheDocument()
  })

  it('un SVG avec <script> ou un nom invalide : le refus s’affiche, rien n’est écrit (critère 3)', async () => {
    setup()
    const user = userEvent.setup()
    const dialog = await addIcon(user, 'piege.svg', DRAWN('<script>alert(1)</script>'))
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    expect(await within(dialog).findByText('Le SVG contient un <script> : il est refusé, rien n’a été écrit.')).toBeInTheDocument()
    const name = within(dialog).getByLabelText('Nom')
    await user.clear(name)
    await user.type(name, 'Serveur Acme')
    await user.clear(within(dialog).getByLabelText('Ou collez le texte du SVG'))
    await user.click(within(dialog).getByLabelText('Ou collez le texte du SVG'))
    await user.paste(DRAWN('<path d="M2 12h20"/>'))
    await user.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    expect(await within(dialog).findByText('Nom d’icône invalide : minuscules, chiffres et tirets, 64 caractères au plus.')).toBeInTheDocument()
    expect(space).toEqual({})
  })

  it('remplacer une icône de l’espace, sous le même nom', async () => {
    space = { 'serveur-acme': DRAWN('<path d="M2 12h20"/>') }
    setup()
    const user = userEvent.setup()
    await screen.findByRole('cell', { name: 'serveur-acme' })
    await user.click(within(row('serveur-acme')).getByRole('button', { name: 'Remplacer' }))
    const dialog = screen.getByRole('dialog', { name: 'Remplacer l’icône « serveur-acme »' })
    expect(within(dialog).queryByLabelText('Nom')).not.toBeInTheDocument()
    await user.click(within(dialog).getByLabelText('Ou collez le texte du SVG'))
    await user.paste(DRAWN('<path d="M12 2v20"/>'))
    await user.click(within(dialog).getByRole('button', { name: 'Remplacer' }))
    await waitFor(() => expect(writes.map((w) => [w.method, w.url])).toEqual([['PUT', `${URL}/serveur-acme`]]))
  })

  it('une icône de l’espace au nom d’une icône d’Ossie la remplace ; la retirer, après confirmation, fait revenir celle d’Ossie (critère 4)', async () => {
    space = { serveur: DRAWN('<path d="M2 12h20"/>') }
    types = { application: 'serveur' }
    setup()
    const user = userEvent.setup()
    await screen.findByRole('cell', { name: 'serveur' })
    expect(within(row('serveur')).getByText('Espace, remplace l’icône d’Ossie')).toBeInTheDocument()
    await user.click(within(row('serveur')).getByRole('button', { name: 'Retirer' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Retirer l’icône « serveur » ?' })
    expect(within(confirm).getByText(/retrouvent l’icône d’Ossie du même nom/)).toBeInTheDocument()
    expect(within(confirm).getByText('Ces types la proposent encore : application.')).toBeInTheDocument()
    expect(writes).toEqual([])
    await user.click(within(confirm).getByRole('button', { name: 'Retirer l’icône' }))
    await waitFor(() => expect(within(row('serveur')).getByText('Ossie')).toBeInTheDocument())
    expect(writes.map((w) => [w.method, w.url])).toEqual([['DELETE', `${URL}/serveur`]])
  })

  it('retirer une icône propre à l’espace : la confirmation dit que les séquences n’auront plus d’icône', async () => {
    space = { 'serveur-acme': DRAWN('<path d="M2 12h20"/>') }
    setup()
    const user = userEvent.setup()
    await screen.findByRole('cell', { name: 'serveur-acme' })
    await user.click(within(row('serveur-acme')).getByRole('button', { name: 'Retirer' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Retirer l’icône « serveur-acme » ?' })
    expect(within(confirm).getByText(/n’auront plus d’icône/)).toBeInTheDocument()
    await user.click(within(confirm).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(writes).toEqual([])
  })

  it('sans « Cartographie : modifier » : la liste se lit, sans bouton d’ajout, de remplacement ni de retrait (critère 6)', async () => {
    space = { 'serveur-acme': DRAWN('<path d="M2 12h20"/>') }
    spaceCaps = ['cartographie:read']
    setup()
    await screen.findByRole('cell', { name: 'serveur-acme' })
    expect(screen.queryByRole('button', { name: '+ Nouvelle icône' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remplacer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retirer' })).not.toBeInTheDocument()
  })
})

describe('Écart entre participants de l’espace (feature 150a1bcb)', () => {
  const gapField = () => screen.findByRole('textbox', { name: 'Écart entre participants (px)' })

  it('sans réglage : le champ est vide et montre 42 en indication', async () => {
    setup()
    const field = await gapField()
    expect(field).toHaveValue('')
    expect(field).toHaveAttribute('placeholder', '42')
    expect(screen.getByText('Vide : 42 px. Une séquence qui a son propre écart le garde.')).toBeInTheDocument()
  })

  it('régler 60 : écrit dans le brouillon à la sortie du champ (critère 1)', async () => {
    setup()
    const user = userEvent.setup()
    const field = await gapField()
    await user.type(field, '60')
    expect(writes).toEqual([])
    await user.tab()
    await waitFor(() => expect(writes).toEqual([{ method: 'PUT', url: SETTINGS_URL, body: { participant_gap: 60 } }]))
    await waitFor(() => expect(field).toHaveValue('60'))
  })

  it('vider le champ retire le réglage : null est envoyé', async () => {
    gapSetting = 80
    setup()
    const user = userEvent.setup()
    const field = await gapField()
    await waitFor(() => expect(field).toHaveValue('80'))
    await user.clear(field)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(writes).toEqual([{ method: 'PUT', url: SETTINGS_URL, body: { participant_gap: null } }]))
  })

  it.each(['-5', '12px', '401', '3.5'])('« %s » est refusé avec un message, rien n’est écrit (critère 5)', async (typed) => {
    setup()
    const user = userEvent.setup()
    const field = await gapField()
    await user.type(field, typed)
    await user.tab()
    expect(await screen.findByRole('alert')).toHaveTextContent('Un nombre entier de 0 à 400 est attendu.')
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(writes).toEqual([])
  })

  it('0 est accepté : les boîtes se touchent', async () => {
    setup()
    const user = userEvent.setup()
    await user.type(await gapField(), '0{Enter}')
    await waitFor(() => expect(writes).toEqual([{ method: 'PUT', url: SETTINGS_URL, body: { participant_gap: 0 } }]))
  })

  it('sans « Cartographie : modifier » : le réglage se lit, le champ est désactivé', async () => {
    spaceCaps = ['cartographie:read']
    gapSetting = 70
    setup()
    const field = await gapField()
    await waitFor(() => expect(field).toHaveValue('70'))
    expect(field).toBeDisabled()
  })
})
