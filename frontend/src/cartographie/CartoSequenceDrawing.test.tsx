import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoSequencePage } from './CartoSequencePage'
import type { SequenceItem, SequenceParticipant, SequencePatch } from './urbanSequence'

// Icônes des participants (feature 23c300db) et écart entre participants (feature 150a1bcb)
// dans l'éditeur d'une séquence. Le composant est remplacé par un élément qui imite
// urban-sequence 2.2.4 : les propriétés `icons` et `participantGap`, `setSource`, `getSource`,
// `update` (fusion clé à clé de l'entrée d'annexe, `null` retire la clé) et l'événement de
// sélection annulable avec `apply`. Exemples inventés (boutique en ligne).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

const MERMAID = 'sequenceDiagram\n  actor client as Client\n  participant boutique as Boutique\n'
const DRAWN = (shape: string) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${shape}</svg>`
const ICONS = {
  personne: DRAWN('<circle cx="12" cy="8" r="4" fill="currentColor"/>'),
  serveur: DRAWN('<rect x="4" y="4" width="16" height="16" fill="currentColor"/>'),
}
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T

class FakeSequence extends HTMLElement {
  static last: FakeSequence | null = null
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  icons: Record<string, string> = {}
  participantGap = 42
  /** Les icônes et l'écart lus au moment de `setSource` : posés avant le premier dessin. */
  atSource: { icons: Record<string, string>; participantGap: number } | null = null
  participants: SequenceParticipant[] = []
  selected: string[] = []
  calls: [string, ...unknown[]][] = []
  applied: [string, SequencePatch][] = []
  connectedCallback() {
    FakeSequence.last = this
  }
  setSource(source: { mermaid: string; extend?: { items?: Record<string, Record<string, unknown>> } }) {
    this.atSource = { icons: this.icons, participantGap: this.participantGap }
    const entry = (id: string) => clone(source.extend?.items?.[id] ?? {})
    this.participants = [
      { kind: 'participant', id: 'client', type: 'actor', label: 'Client', extend: entry('client') },
      { kind: 'participant', id: 'boutique', type: 'participant', label: 'Boutique', extend: entry('boutique') },
    ]
  }
  getSource() {
    const items = Object.fromEntries(this.participants.filter((p) => Object.keys(p.extend).length > 0).map((p) => [p.id, clone(p.extend)]))
    return { mermaid: MERMAID, extend: { version: 1 as const, nom: 'Passage de commande', items } }
  }
  getModel() {
    return { autonumber: false, participants: [...this.participants], items: [], extend: {} }
  }
  find(id: string) {
    return this.participants.find((p) => p.id === id)
  }
  getSelection(): SequenceItem[] {
    return this.selected.map((id) => this.find(id)).filter((i): i is SequenceParticipant => i !== undefined)
  }
  insertParticipant(options: { id: string; label?: string; type?: 'participant' | 'actor' }) {
    this.calls.push(['insertParticipant', options])
    this.participants.push({ kind: 'participant', id: options.id, label: options.label ?? options.id, type: options.type ?? 'participant', extend: {} })
    this.changed()
  }
  update(id: string, patch: SequencePatch) {
    this.calls.push(['update', id, patch])
    const item = this.find(id)
    if (!item) throw Object.assign(new Error('inconnu'), { code: 'UNKNOWN_ID' })
    const { extend, ...rest } = patch
    Object.assign(item, rest)
    for (const [k, v] of Object.entries(extend ?? {})) {
      if (v === null) delete item.extend[k]
      else item.extend[k] = v
    }
    this.changed()
  }
  emitSelect(ids: string[]) {
    this.selected = ids
    const event = new CustomEvent('urban-sequence-select', {
      cancelable: true,
      detail: {
        items: ids.map((id) => this.find(id)).filter(Boolean),
        apply: (id: string, patch: SequencePatch) => {
          this.applied.push([id, patch])
          this.update(id, patch)
        },
      },
    })
    this.dispatchEvent(event)
  }
  changed() {
    this.dispatchEvent(new CustomEvent('urban-sequence-change'))
  }
}
beforeAll(() => customElements.define('urban-sequence', FakeSequence))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const WRITER = ['cartographie:read', 'cartographie:write']
const BOUTIQUE = { cle: 'APP-BOUTIQUE', type: 'application', nom: 'Boutique' }
const summary = {
  key: 'SEQ-COMMANDE', name: 'Passage de commande', path: 'p.mmd', annex_path: 'p.extend.yaml', errors: 0, readable: true,
  detail_of: null, participants_linked: 0, messages_linked: 0, participants_count: 2, messages_count: 0,
  preview: null, dates: null, state: null, problems: [], content: MERMAID, annex: 'version: 1\n',
}
const tool = (key: string, name: string, type: string, sequenceIcon: string | null) => ({
  ref: `${type}/${key}`, key, name, type, type_label: type, archimate: 'ApplicationComponent', icon: null, sequence_icon: sequenceIcon,
})
const TOOLS = {
  objets: [tool('APP-BOUTIQUE', 'Boutique', 'application', 'serveur'), tool('APP-STOCK', 'Stock', 'application', 'serveur')],
  flux: [],
}
type Gap = { value: number; source: 'sequence' | 'espace' | 'defaut'; own: number | null; space: number | null; default: number; max: number }
const gapOf = (own: number | null, space: number | null): Gap => ({
  value: own ?? space ?? 42, source: own !== null ? 'sequence' : space !== null ? 'espace' : 'defaut', own, space, default: 42, max: 400,
})

function setup(options: { items?: Record<string, unknown>; gap?: Gap; capabilities?: string[] } = {}) {
  const puts: { mermaid: string; extend: Record<string, unknown> }[] = []
  FakeSequence.last = null
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: options.capabilities ?? WRITER }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/sequences/SEQ-COMMANDE` && method === 'PUT') {
        puts.push(JSON.parse(String(init?.body)) as (typeof puts)[number])
        body = { ...summary, revision: 'draft:2' }
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE`) body = summary
      else if (p === `${BASE}/sequences/SEQ-COMMANDE/contenu`) {
        body = {
          key: 'SEQ-COMMANDE',
          mermaid: MERMAID,
          extend: { version: 1, items: options.items ?? {} },
          references: [],
          item_references: [],
          icons: ICONS,
          participant_gap: options.gap ?? gapOf(null, null),
        }
      } else if (p === `${BASE}/sequences/SEQ-COMMANDE/outils`) body = TOOLS
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/sequences/SEQ-COMMANDE']}>
        <Routes>
          <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return puts
}

async function opened(): Promise<FakeSequence> {
  await waitFor(() => expect(FakeSequence.last?.atSource ?? null).not.toBeNull())
  await screen.findByRole('complementary', { name: 'Propriétés' })
  return FakeSequence.last!
}
const inspector = () => screen.getByRole('complementary', { name: 'Propriétés' })
const iconChoices = (id: string) =>
  within(within(inspector()).getByRole('region', { name: `Propriétés de ${id}` })).getByRole('radiogroup', { name: 'Icône' })
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

async function save(puts: unknown[]) {
  await userEvent.setup().click(saveButton())
  await waitFor(() => expect(puts).toHaveLength(1))
}

describe('séquence : icônes des participants dans l’éditeur (feature 23c300db)', () => {
  it('le composant reçoit le catalogue de l’espace avant le premier dessin', async () => {
    setup({ items: { client: { icon: 'personne' } } })
    const element = await opened()
    expect(element.atSource?.icons).toEqual(ICONS)
  })

  it('un participant montre la section « Icône » : Aucune et le catalogue, l’icône de l’annexe cochée', async () => {
    setup({ items: { client: { icon: 'personne' } } })
    const element = await opened()
    act(() => element.emitSelect(['client']))
    const choices = await waitFor(() => iconChoices('client'))
    expect(within(choices).getAllByRole('radio').map((r) => r.getAttribute('value'))).toEqual(['', 'personne', 'serveur'])
    expect(within(choices).getByRole('radio', { name: 'personne' })).toBeChecked()
  })

  it('choisir « serveur » : la clé `icon` de l’entrée part par apply, et à l’enregistrement', async () => {
    const puts = setup({ items: { client: { icon: 'personne' } } })
    const element = await opened()
    act(() => element.emitSelect(['client']))
    const user = userEvent.setup()
    await user.click(within(await waitFor(() => iconChoices('client'))).getByRole('radio', { name: 'serveur' }))
    expect(element.applied).toEqual([['client', { extend: { icon: 'serveur' } }]])
    await save(puts)
    expect(puts[0].extend.items).toEqual({ client: { icon: 'serveur' } })
  })

  it('« Aucune » retire l’icône : `icon: null`, la clé disparaît de l’annexe', async () => {
    const puts = setup({ items: { client: { icon: 'personne', description: 'Le client' } } })
    const element = await opened()
    act(() => element.emitSelect(['client']))
    await userEvent.setup().click(within(await waitFor(() => iconChoices('client'))).getByRole('radio', { name: 'Aucune' }))
    expect(element.applied).toEqual([['client', { extend: { icon: null } }]])
    await save(puts)
    expect(puts[0].extend.items).toEqual({ client: { description: 'Le client' } })
  })

  it('une icône écrite à la main et absente du catalogue est signalée, sans être retirée', async () => {
    const puts = setup({ items: { client: { icon: 'fusee' } } })
    const element = await opened()
    act(() => element.emitSelect(['client']))
    await waitFor(() => iconChoices('client'))
    expect(
      within(inspector()).getByText('L’icône « fusee » n’est pas au catalogue de l’espace : le participant est dessiné sans icône.'),
    ).toBeInTheDocument()
    act(() => element.changed())
    await save(puts)
    expect(puts[0].extend.items).toEqual({ client: { icon: 'fusee' } })
  })

  it('lier un participant sans icône à un objet dont le type en porte une : lien et icône dans le même patch', async () => {
    setup()
    const element = await opened()
    act(() => element.emitSelect(['boutique']))
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de boutique' })
    const user = userEvent.setup()
    await user.click(await waitFor(() => within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' })))
    await user.type(within(panel()).getByLabelText('Filtrer : Objet de la cartographie'), 'bout')
    await user.click(within(panel()).getByRole('option', { name: 'Boutique' }))
    expect(element.applied).toEqual([['boutique', { extend: { reference: BOUTIQUE, icon: 'serveur' } }]])
    expect(within(iconChoices('boutique')).getByRole('radio', { name: 'serveur' })).toBeChecked()
  })

  it('un participant qui a déjà une icône la garde quand on le lie', async () => {
    setup({ items: { boutique: { icon: 'personne' } } })
    const element = await opened()
    act(() => element.emitSelect(['boutique']))
    const panel = () => within(inspector()).getByRole('region', { name: 'Propriétés de boutique' })
    const user = userEvent.setup()
    await user.click(await waitFor(() => within(panel()).getByRole('button', { name: 'Modifier Objet de la cartographie' })))
    await user.type(within(panel()).getByLabelText('Filtrer : Objet de la cartographie'), 'bout')
    await user.click(within(panel()).getByRole('option', { name: 'Boutique' }))
    expect(element.applied).toEqual([['boutique', { extend: { reference: BOUTIQUE } }]])
  })

  it('placer un objet depuis la boîte à outils : le participant porte son lien et l’icône de son type', async () => {
    setup()
    const element = await opened()
    const user = userEvent.setup()
    const group = await screen.findByRole('button', { name: 'application : 2 objets' })
    if (group.getAttribute('aria-expanded') !== 'true') await user.click(group)
    const add = screen.getByRole('button', { name: 'Ajouter Stock comme participant' })
    await waitFor(() => expect(add).toBeEnabled())
    await user.click(add)
    const update = element.calls.find((c) => c[0] === 'update')
    expect(update).toEqual(['update', 'APP_STOCK', { extend: { reference: { cle: 'APP-STOCK', type: 'application', nom: 'Stock' }, icon: 'serveur' } }])
  })

  it('en lecture seule : les choix d’icône sont désactivés', async () => {
    setup({ items: { client: { icon: 'personne' } }, capabilities: ['cartographie:read'] })
    const element = await opened()
    act(() => element.emitSelect(['client']))
    const choices = await waitFor(() => iconChoices('client'))
    for (const radio of within(choices).getAllByRole('radio')) expect(radio).toBeDisabled()
  })
})

describe('séquence : écart entre participants (feature 150a1bcb)', () => {
  const gapField = () => within(inspector()).findByRole('textbox', { name: 'Écart entre participants (px)' })

  it('le composant reçoit l’écart effectif avant le premier dessin ; sans valeur propre, le champ montre celui de l’espace', async () => {
    setup({ gap: gapOf(null, 60) })
    const element = await opened()
    expect(element.atSource?.participantGap).toBe(60)
    const field = await gapField()
    expect(field).toHaveValue('')
    expect(field).toHaveAttribute('placeholder', '60')
    expect(within(inspector()).getByText('Vide : l’écart de l’espace, 60 px.')).toBeInTheDocument()
  })

  it('régler 100 : redessiné sans recharger, écrit à la racine de l’annexe à l’enregistrement (critère 3)', async () => {
    const puts = setup({ gap: gapOf(null, 60) })
    const element = await opened()
    const field = await gapField()
    await waitFor(() => expect(field).toBeEnabled())
    await userEvent.setup().type(field, '100{Enter}')
    await waitFor(() => expect(element.participantGap).toBe(100))
    expect(FakeSequence.last).toBe(element)
    expect(saveButton()).toBeEnabled()
    await save(puts)
    expect(puts[0].extend.participant_gap).toBe(100)
  })

  it('vider la valeur propre : l’écart de l’espace revient, la clé disparaît de l’annexe', async () => {
    const puts = setup({ gap: gapOf(80, 60) })
    const element = await opened()
    expect(element.atSource?.participantGap).toBe(80)
    const field = await gapField()
    await waitFor(() => expect(field).toHaveValue('80'))
    await waitFor(() => expect(field).toBeEnabled())
    const user = userEvent.setup()
    await user.clear(field)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(element.participantGap).toBe(60))
    await save(puts)
    expect('participant_gap' in puts[0].extend).toBe(false)
  })

  it('sans réglage de l’espace : 42 en indication', async () => {
    setup()
    await opened()
    const field = await gapField()
    expect(field).toHaveAttribute('placeholder', '42')
    expect(within(inspector()).getByText('Vide : l’écart par défaut, 42 px.')).toBeInTheDocument()
  })

  it.each(['-1', 'abc', '401'])('« %s » est refusé avec un message : rien n’est redessiné ni modifié', async (typed) => {
    setup({ gap: gapOf(null, 60) })
    const element = await opened()
    const field = await gapField()
    await waitFor(() => expect(field).toBeEnabled())
    await userEvent.setup().type(field, `${typed}{Enter}`)
    expect(within(inspector()).getByRole('alert')).toHaveTextContent('Un nombre entier de 0 à 400 est attendu.')
    expect(element.participantGap).toBe(60)
    expect(saveButton()).toBeDisabled()
  })

  it('une séquence qui n’a pas touché l’écart ne l’écrit pas à l’enregistrement', async () => {
    const puts = setup({ gap: gapOf(null, 60), items: { client: { icon: 'personne' } } })
    const element = await opened()
    await gapField()
    act(() => element.changed())
    await save(puts)
    expect('participant_gap' in puts[0].extend).toBe(false)
  })
})
