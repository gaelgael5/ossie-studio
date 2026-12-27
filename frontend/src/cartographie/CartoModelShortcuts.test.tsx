import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'

// Page d'un modèle : boutons en icônes, plein écran de travail et un raccourci par bouton
// (ticket fe227f74). Un test par piège du ticket qui en demande un : 1 (navigateur et composant),
// 3 (saisie de texte), 5 (écouteur retiré), 6 (fenêtres), 7 (rien à enregistrer, sans droit),
// 8 (deux Ctrl+S), plus le plein écran (pièges 10 et 11) et les noms accessibles (piège 12).

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const resized = vi.fn()

class FakeDiagram extends HTMLElement {
  static instances: FakeDiagram[] = []
  delegates = {}
  readOnly = false
  noProperties = false
  toolboxAccordeon = false
  loaded: Record<string, unknown> | null = null
  connectedCallback() {
    FakeDiagram.instances.push(this)
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: { id: 'MOD-BOUTIQUE' }, graphique: { vues: {} }, nouvellesRelations: [] }
  }
  // Le dessin sait se recalculer : `canvas.resized()` (piège 10).
  get editor() {
    return {
      getDiagram: () => ({ get: (name: string) => (name === 'canvas' ? { resized } : undefined) }),
      currentVue: { id: 'VUE-PRINCIPALE' },
    }
  }
}
beforeAll(() => customElements.define('urban-archimate', FakeDiagram))
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  resized.mockClear()
  FakeDiagram.instances = []
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const HYDRATED = {
  id: 'MOD-BOUTIQUE',
  regles: { chemin: 'r', data: {} },
  graphique: { chemin: 'g', data: {} },
  elements: [],
  relationships: [],
  documents: [],
}
const SUMMARY = {
  slug: 'boutique', id: 'MOD-BOUTIQUE', name: 'Boutique', description: '', path: 'p', graphic: 'g', rules: 'r',
  rules_name: 'standard', views: [], elements: 0, relationships: 0, keys: [], unused_documents: 0, errors: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [],
}

function setup(options: { write?: boolean; entry?: string } = {}) {
  const write = options.write ?? true
  const server = { puts: 0, hold: false, release: () => undefined as void }
  const answer = (body: unknown, status = 200) => ({
    ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)),
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (init?.method === 'PUT') {
        server.puts += 1
        const written = () => answer({ ...SUMMARY, revision: 'draft:3', created_relations: [] })
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      } else if (path === '/api/session') {
        body = { authenticated: true, capabilities: write ? ['cartographie:read', 'cartographie:write'] : ['cartographie:read'] }
      } else if (path === `${BASE}/modeles/boutique`) body = SUMMARY
      else if (path === `${BASE}/modeles/boutique/hydrate`) body = { ...HYDRATED, revision: server.puts }
      else if (path.includes('genre=modeles')) {
        body = {
          genre: 'modeles', key: 'boutique', published: true, fingerprint: null, draft_changed: false, can_expose: true,
          frame: {}, items: [{ id: 'c1' }, { id: 'c2' }],
        }
      } else if (path.includes('/referentiels/valeurs')) body = { slug: 'x', links: [] }
      return Promise.resolve(answer(body))
    }),
  )
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.entry ?? '/cartographie/modeles/boutique']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
          <Route path="/cartographie/modeles" element={<p>Liste des modèles</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return Object.assign(server, view)
}

async function diagram(): Promise<FakeDiagram> {
  await waitFor(() => expect(FakeDiagram.instances.at(-1)?.loaded).toBeTruthy())
  return FakeDiagram.instances.at(-1)!
}
async function changeDrawing() {
  const d = await diagram()
  act(() => void d.dispatchEvent(new CustomEvent('changed')))
  await waitFor(() => expect(saveButton()).toBeEnabled())
}
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

/** Une frappe sur la fenêtre, telle que le navigateur la rend ; `defaultPrevented` dit si le
 *  navigateur est retenu. */
function press(init: KeyboardEventInit, target: EventTarget = document.body): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, composed: true, ...init })
  act(() => void target.dispatchEvent(event))
  return event
}
/** Alt + une lettre, comme sur un Mac : `key` est le caractère spécial, `code` la touche. */
const altKey = (code: string, key = '≈') => ({ altKey: true, code, key })

describe('page d’un modèle : boutons en icônes (ticket fe227f74, critère 1, piège 12)', () => {
  it('chaque bouton garde son nom accessible, et l’infobulle donne le raccourci', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Win32')
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    const named = (role: 'button' | 'link', name: string) => screen.getByRole(role, { name })
    expect(named('link', 'Aide')).toHaveAttribute('title', expect.stringContaining('Alt+I'))
    expect(named('button', 'Propriétés')).toHaveAttribute('title', 'Propriétés (Alt+P)')
    expect(named('button', 'Exporter…')).toHaveAttribute('title', 'Exporter… (Alt+X)')
    expect(named('link', '← Diagrammes')).toHaveAttribute('title', '← Diagrammes (Alt+L)')
    expect(named('button', 'Plein écran de travail')).toHaveAttribute('title', 'Plein écran de travail (Alt+↵)')
    expect(saveButton()).toHaveAttribute('title', 'Enregistrer (Ctrl+S)')
    expect(await screen.findByRole('button', { name: 'Exposer sur un site tiers' })).toHaveAttribute(
      'title',
      'Exposer sur un site tiers (Alt+O)',
    )
    // Le compteur des clichés reste visible, sur une pastille.
    const snapshots = await screen.findByRole('button', { name: 'Clichés exposés (2)' })
    expect(snapshots.parentElement).toHaveTextContent('2')
    // Aucun bouton texte : que des icônes.
    expect(screen.getByRole('button', { name: 'Propriétés' })).toHaveTextContent('')
  })

  it('sur Mac, l’infobulle montre ⌥ et ⌘', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    expect(screen.getByRole('button', { name: 'Exporter…' })).toHaveAttribute('title', 'Exporter… (⌥X)')
    expect(saveButton()).toHaveAttribute('title', 'Enregistrer (⌘S)')
  })
})

describe('page d’un modèle : raccourcis, navigateur et composant (piège 1)', () => {
  it('Alt + X ouvre « Exporter » même quand le Mac rend « ≈ » : la touche est lue par son code', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    const event = press(altKey('KeyX'))
    expect(event.defaultPrevented).toBe(true)
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('Ctrl+S est retenu (pas de « Enregistrer sous ») ; Ctrl+Z, Ctrl+A, Ctrl+C, Suppr restent au composant', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }).defaultPrevented).toBe(true)
    for (const [key, code] of [['z', 'KeyZ'], ['a', 'KeyA'], ['c', 'KeyC'], ['v', 'KeyV'], ['y', 'KeyY'], ['d', 'KeyD']] as const) {
      expect(press({ ctrlKey: true, key, code }).defaultPrevented, `Ctrl+${key}`).toBe(false)
      expect(press({ metaKey: true, key, code }).defaultPrevented, `⌘${key}`).toBe(false)
    }
    expect(press({ key: 'Delete', code: 'Delete' }).defaultPrevented).toBe(false)
    // AltGr (Ctrl + Alt) sert à taper un caractère : jamais un raccourci.
    expect(press({ ctrlKey: true, altKey: true, code: 'KeyX', key: 'x' }).defaultPrevented).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('page d’un modèle : saisie de texte (piège 3)', () => {
  it('aucun raccourci Alt ne se déclenche dans un champ, une zone de texte, un texte éditable ou une racine d’ombre', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    const input = document.body.appendChild(document.createElement('input'))
    const area = document.body.appendChild(document.createElement('textarea'))
    const editable = document.body.appendChild(document.createElement('div'))
    editable.setAttribute('contenteditable', 'true')
    // Le libellé édité dans le dessin vit dans la racine d'ombre du composant : la cible vue de
    // la fenêtre est l'élément hôte, la vraie cible est dans le chemin de l'événement.
    const host = document.body.appendChild(document.createElement('div'))
    const inner = host.attachShadow({ mode: 'open' }).appendChild(document.createElement('input'))
    for (const target of [input, area, editable, inner]) {
      const event = press(altKey('KeyX'), target)
      expect(event.defaultPrevented).toBe(false)
      expect(press(altKey('KeyP'), target).defaultPrevented).toBe(false)
      expect(press(altKey('Enter', 'Enter'), target).defaultPrevented).toBe(false)
    }
    expect(screen.queryByRole('dialog')).toBeNull()
    // Hors saisie, le même raccourci répond.
    expect(press(altKey('KeyX')).defaultPrevented).toBe(true)
  })

  it('Ctrl+S tapé dans un champ ne saisit rien (retenu) et n’enregistre pas ce qui n’a pas changé', async () => {
    const server = setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    const input = document.body.appendChild(document.createElement('input'))
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }, input).defaultPrevented).toBe(true)
    expect(input.value).toBe('')
    expect(server.puts).toBe(0)
  })

  it('« ? » et les lettres seules ne sont jamais des raccourcis', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    for (const key of ['?', 'f', 'e', 's', 'x', 'p']) expect(press({ key, code: `Key${key.toUpperCase()}` }).defaultPrevented).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('page d’un modèle : écouteurs retirés au démontage (piège 5)', () => {
  it('une fois la page quittée, Ctrl+S et Alt + X ne réagissent plus ; un seul écouteur répond tant qu’elle est là', async () => {
    const add = vi.spyOn(window, 'addEventListener')
    const server = setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    await changeDrawing()
    // Un appui : une seule fenêtre « Exporter » (pas d'écouteur doublé qui l'ouvrirait puis la fermerait).
    press(altKey('KeyX'))
    expect(await screen.findAllByRole('dialog')).toHaveLength(1)
    const keydowns = add.mock.calls.filter(([type]) => type === 'keydown').length
    expect(keydowns).toBeGreaterThan(0)
    server.unmount()
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }).defaultPrevented).toBe(false)
    expect(press(altKey('KeyP')).defaultPrevented).toBe(false)
    expect(server.puts).toBe(0)
  })
})

describe('page d’un modèle : fenêtres ouvertes (piège 6)', () => {
  it('une fenêtre ouverte : les autres raccourcis et Ctrl+S n’agissent pas, Échap ferme la fenêtre et pas le plein écran', async () => {
    const server = setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    await changeDrawing()
    const page = document.querySelector('.carto-model-page')!
    press(altKey('Enter', 'Enter'))
    expect(page).toHaveClass('carto-model-page-stretched')
    press(altKey('KeyP'))
    const dialog = await screen.findByRole('dialog', { name: 'Propriétés du modèle' })
    // Les raccourcis de la page se taisent : pas de seconde fenêtre, pas de sortie du mode.
    expect(press(altKey('KeyX')).defaultPrevented).toBe(false)
    press(altKey('Enter', 'Enter'))
    expect(page).toHaveClass('carto-model-page-stretched')
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    // Ctrl+S : retenu, mais n'enregistre pas pendant qu'une fenêtre a le clavier.
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }).defaultPrevented).toBe(true)
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(server.puts).toBe(0)
    // Échap ferme la fenêtre, le plein écran reste.
    press({ key: 'Escape', code: 'Escape' })
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    expect(page).toHaveClass('carto-model-page-stretched')
    // Sans fenêtre, Échap sort du mode.
    press({ key: 'Escape', code: 'Escape' })
    expect(page).not.toHaveClass('carto-model-page-stretched')
  })
})

describe('page d’un modèle : rien à enregistrer, ou sans droit (piège 7)', () => {
  it('Ctrl+S sans modification : retenu, aucun enregistrement', async () => {
    const server = setup()
    await diagram()
    expect(saveButton()).toBeDisabled()
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }).defaultPrevented).toBe(true)
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(server.puts).toBe(0)
  })

  it('sans le droit d’écrire : pas de bouton « Enregistrer », Ctrl+S ne fait rien mais est retenu', async () => {
    const server = setup({ write: false })
    await diagram()
    await screen.findByRole('heading', { name: 'Boutique' })
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
    expect(press({ ctrlKey: true, key: 's', code: 'KeyS' }).defaultPrevented).toBe(true)
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(server.puts).toBe(0)
    // Les raccourcis des boutons qui restent répondent.
    press(altKey('KeyX'))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })
})

describe('page d’un modèle : enregistrer pendant un enregistrement (piège 8)', () => {
  it('deux Ctrl+S rapprochés n’envoient qu’un enregistrement', async () => {
    const server = setup()
    await changeDrawing()
    server.hold = true
    press({ ctrlKey: true, key: 's', code: 'KeyS' })
    await waitFor(() => expect(server.puts).toBe(1))
    press({ ctrlKey: true, key: 's', code: 'KeyS' })
    // Le bouton, grisé pendant l'attente, ne relance rien non plus.
    expect(saveButton()).toBeDisabled()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(server.puts).toBe(1)
    await act(async () => server.release())
  })
})

describe('page d’un modèle : plein écran de travail (critère 2, pièges 9, 10 et 11)', () => {
  it('le bouton et Alt + ↵ entrent et sortent, Échap sort ; le dessin se recalcule à chaque changement', async () => {
    const user = userEvent.setup()
    setup()
    await diagram()
    const page = document.querySelector('.carto-model-page')!
    expect(page).not.toHaveClass('carto-model-page-stretched')
    resized.mockClear()
    await user.click(screen.getByRole('button', { name: 'Plein écran de travail' }))
    expect(page).toHaveClass('carto-model-page-stretched')
    expect(document.documentElement).toHaveClass('work-stretched')
    const leave = screen.getByRole('button', { name: 'Quitter le plein écran de travail' })
    expect(leave).toHaveAttribute('aria-pressed', 'true')
    // Piège 10 : `canvas.resized()` appelé à l'entrée.
    await waitFor(() => expect(resized).toHaveBeenCalled())
    // L'icône d'enregistrement reste là dans le mode.
    expect(saveButton()).toBeInTheDocument()
    resized.mockClear()
    await user.click(leave)
    expect(page).not.toHaveClass('carto-model-page-stretched')
    expect(document.documentElement).not.toHaveClass('work-stretched')
    await waitFor(() => expect(resized).toHaveBeenCalled())
    press(altKey('Enter', 'Enter'))
    expect(page).toHaveClass('carto-model-page-stretched')
    press({ key: 'Escape', code: 'Escape' })
    expect(page).not.toHaveClass('carto-model-page-stretched')
  })

  it('Échap tapé dans un libellé édité ne sort pas du mode ; une fenêtre ouverte reste visible dans le mode', async () => {
    setup()
    await diagram()
    press(altKey('Enter', 'Enter'))
    const editable = document.body.appendChild(document.createElement('div'))
    editable.setAttribute('contenteditable', 'true')
    press({ key: 'Escape', code: 'Escape' }, editable)
    expect(document.querySelector('.carto-model-page')).toHaveClass('carto-model-page-stretched')
    // Mise en page CSS, pas l'API Fullscreen : les fenêtres sont dans la page, donc visibles.
    press(altKey('KeyK'))
    const dialog = await screen.findByRole('dialog', { name: 'Raccourcis clavier' })
    expect(document.querySelector('.carto-model-page')).toContainElement(dialog)
  })

  it('quitter la page dans ce mode rend le défilement de la page', async () => {
    const server = setup()
    await diagram()
    press(altKey('Enter', 'Enter'))
    expect(document.documentElement).toHaveClass('work-stretched')
    server.unmount()
    expect(document.documentElement).not.toHaveClass('work-stretched')
  })
})

describe('page d’un modèle : liste des raccourcis et retour (critère 3)', () => {
  it('Alt + K ouvre la liste, qui nomme chaque bouton avec sa touche', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Win32')
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    press(altKey('KeyK'))
    const dialog = await screen.findByRole('dialog', { name: 'Raccourcis clavier' })
    const rows = within(dialog).getAllByRole('row').map((row) => row.textContent)
    expect(rows).toEqual(
      expect.arrayContaining([
        'EnregistrerCtrl+S',
        'RechercherCtrl+F',
        'RecentrerAlt+R',
        'LégendeAlt+G',
        'PropriétésAlt+P',
        'Exporter…Alt+X',
        'Plein écran de travailAlt+↵',
        '← DiagrammesAlt+L',
      ]),
    )
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('Alt + L revient à la liste des modèles', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Boutique' })
    press(altKey('KeyL'))
    expect(await screen.findByText('Liste des modèles')).toBeInTheDocument()
  })
})

// Gael, 17/12/2026 : « touche F3 pour afficher cacher la boite à outils de gauche et F4 pour
// afficher / cacher la propertygrid de droite ».
describe('page d’un modèle : F3 et F4', () => {
  /** La boîte à outils du composant, dans sa racine d'ombre : « Masquer » replie, « Afficher »
   *  rouvre (comme urban-archimate 0.17.1). */
  function fakeToolbox(d: FakeDiagram) {
    const root = d.shadowRoot ?? d.attachShadow({ mode: 'open' })
    const box = root.appendChild(document.createElement('div'))
    box.className = 'ua-toolbox'
    const hide = box.appendChild(document.createElement('button'))
    hide.className = 'ua-toolbox-replier'
    hide.addEventListener('click', () => box.classList.add('ua-toolbox-repliee'))
    const show = root.appendChild(document.createElement('button'))
    show.className = 'ua-toolbox-rouvrir'
    show.addEventListener('click', () => box.classList.remove('ua-toolbox-repliee'))
    return box
  }

  it('F3 replie puis rouvre la boîte à outils, même depuis un champ', async () => {
    setup()
    const box = fakeToolbox(await diagram())
    expect(press({ key: 'F3', code: 'F3' }).defaultPrevented).toBe(true)
    expect(box).toHaveClass('ua-toolbox-repliee')
    const field = document.body.appendChild(document.createElement('input'))
    press({ key: 'F3', code: 'F3' }, field)
    expect(box).not.toHaveClass('ua-toolbox-repliee')
    field.remove()
  })

  it('F4 replie puis rouvre le panneau des propriétés ; Alt+F4 n’est pas retenu', async () => {
    setup()
    await diagram()
    expect(screen.getByRole('complementary', { name: 'Inspecteur du diagramme' })).toBeInTheDocument()
    press({ key: 'F4', code: 'F4' })
    expect(await screen.findByRole('button', { name: /Propriétés/, expanded: false })).toBeInTheDocument()
    press({ key: 'F4', code: 'F4' })
    await waitFor(() => expect(screen.queryByRole('button', { expanded: false, name: /Propriétés/ })).toBeNull())
    expect(press({ altKey: true, key: 'F4', code: 'F4' }).defaultPrevented).toBe(false)
  })
})
