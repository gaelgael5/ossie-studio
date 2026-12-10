import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { RawClassDiagram } from './RawClassDiagram'
import type { RawClassDiagramClass } from '../apiClient'
import type { ClassSchemaResolver, ClassSource } from '../urbanClass'

// Explorateur raw, vue « Diagramme de classes » (ticket docflow 3e4c5040) : le texte et
// l'annexe donnés au composant, la lecture seule, le délégué qui demande le schéma d'un
// objet, le clic qui ouvre l'objet, la profondeur, la troncature, l'export. Le composant
// `<urban-class>` est remplacé par un élément qui note ce qu'on lui donne : son dessin se
// vérifie dans un navigateur, pas ici.

vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))
const downloads: { name: string; text: string; type?: string }[] = []
vi.mock('../components/downloadText', () => ({
  downloadText: (name: string, text: string, type?: string) => downloads.push({ name, text, type }),
}))

class FakeClass extends HTMLElement {
  readonly = false
  structure = 'component'
  schemaResolver: ClassSchemaResolver | null = null
  delegates = {}
  sources: ClassSource[] = []
  setSource(source: ClassSource) {
    this.sources.push(source)
  }
  exportSvg() {
    return Promise.resolve('<svg/>')
  }
  exportMermaid(options?: { withIds?: boolean }) {
    return options?.withIds === false ? 'classDiagram\n  class Element_A\n' : 'avec identifiants'
  }
}

beforeAll(() => {
  customElements.define('urban-class', FakeClass)
})

const BASE = '/api/spaces/s1/branches/b1/raw-explorer'
const cls = (id: string, title: string, file: string, external = false): RawClassDiagramClass => ({
  id,
  slug: external ? '' : 'app',
  file: external ? '' : file,
  title,
  external,
  folder: external ? '' : 'src/modele',
})
const reference = (file: string, nom: string) => ({ contenu: 'reference', reference: { cle: `app/${file}`, type: 'raw', nom } })
// Critère 1 : une classe et deux références vers des classes collectées, plus un type externe.
const DIAGRAM = {
  mermaid:
    'classDiagram\n  class Element_A["Element A"]\n  class Element_B["Element B"]\n  class Element_C["Element C"]\n  class Externe {\n    <<external>>\n  }\n' +
    '  Element_A --> "1" Element_B : b\n  Element_A --> "*" Element_C : c\n  Element_A --> "0..1" Externe : x\n',
  extend: {
    version: 1,
    items: {
      Element_A: reference('a.schema.yaml', 'Element A'),
      Element_B: reference('modele/b.schema.yaml', 'Element B'),
      Element_C: reference('c.schema.yaml', 'Element C'),
    },
  },
  center: 'Element_A',
  depth: 1,
  truncated: false,
  classes: [
    cls('Element_A', 'Element A', 'a.schema.yaml'),
    cls('Element_B', 'Element B', 'modele/b.schema.yaml'),
    cls('Element_C', 'Element C', 'c.schema.yaml'),
    cls('Externe', 'Externe', '', true),
  ],
}
const SCHEMA_B = { title: 'Element B', type: 'object', properties: { code: { type: 'string' }, total: { type: 'number' } } }

function setup(served: unknown = DIAGRAM, status = 200) {
  const calls: string[] = []
  const writes: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(path)
      if ((init?.method ?? 'GET') !== 'GET') writes.push(path)
      const url = new URL(path, 'http://test')
      let body: unknown = served
      let code = status
      if (url.pathname === `${BASE}/app/class-diagram/schema`) {
        body = SCHEMA_B
        code = 200
      }
      return Promise.resolve({ ok: code < 400, status: code, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onOpen = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RawClassDiagram spaceId="s1" branchId="b1" mode="origin" center={{ slug: 'app', file: 'a.schema.yaml' }} onOpen={onOpen} />
    </QueryClientProvider>,
  )
  return { calls, writes, onOpen }
}

async function drawn(): Promise<FakeClass> {
  await waitFor(() => expect((document.querySelector('urban-class') as FakeClass | null)?.sources.length).toBe(1))
  return document.querySelector('urban-class') as FakeClass
}

function clickBox(element: FakeClass, id: string, kind = 'class') {
  act(() => {
    element.dispatchEvent(new CustomEvent('urban-class-select', { detail: { items: [{ kind, id }] }, cancelable: true }))
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  downloads.length = 0
  document.body.innerHTML = ''
})

describe('Explorateur raw — diagramme de classes', () => {
  it('critère 1 : le texte et l’annexe du serveur vont au composant ; le délégué demande le schéma de l’objet', async () => {
    const { calls } = setup()
    const element = await drawn()
    // Ticket 2edcc93e, critère 7 : les boîtes se déplacent (mode « host », rien n'est rangé).
    expect(element.readonly).toBe(false)
    expect(element.structure).toBe('host')
    expect(element.sources[0]).toEqual({ mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    expect(calls[0]).toBe(`${BASE}/app/class-diagram?mode=origin&depth=1&file=a.schema.yaml`)
    expect(screen.getByRole('region', { name: 'Diagramme de classes de Element A' })).toBeInTheDocument()
    // Le fichier d'un objet peut contenir des « / » : la clé se coupe au premier.
    const schema = await element.schemaResolver?.({ cle: 'app/modele/b.schema.yaml', type: 'raw', nom: 'Element B' })
    expect(schema).toEqual(SCHEMA_B)
    expect(calls).toContain(`${BASE}/app/class-diagram/schema?file=modele%2Fb.schema.yaml`)
    await expect(element.schemaResolver?.({ cle: 'sans-fichier', type: 'raw' })).rejects.toThrow()
  })

  it('clic sur une classe : ouvre l’objet ; un type externe n’a rien à ouvrir', async () => {
    const { onOpen } = setup()
    const element = await drawn()
    clickBox(element, 'Element_B')
    expect(onOpen).toHaveBeenCalledWith(DIAGRAM.classes[1])
    // Un clic sur une ligne d'attribut sélectionne le membre : l'objet de sa boîte s'ouvre.
    clickBox(element, 'Element_C#1', 'attribute')
    expect(onOpen).toHaveBeenLastCalledWith(DIAGRAM.classes[2])
    // Une relation n'ouvre rien.
    clickBox(element, 'r-1', 'relation')
    expect(onOpen).toHaveBeenCalledTimes(2)
    clickBox(element, 'Externe')
    expect(onOpen).toHaveBeenCalledTimes(2)
    expect(screen.getByText('Externe est un type externe non collecté : il n’y a pas d’objet à ouvrir.')).toBeInTheDocument()
  })

  it('2edcc93e, critère 7 : glisser une boîte n’écrit rien et n’ouvre pas l’objet', async () => {
    const { writes, onOpen } = setup()
    const element = await drawn()
    // Le composant sélectionne la boîte qu'on vient de glisser, dans la même tâche.
    act(() => {
      element.dispatchEvent(new CustomEvent('urban-class-change', { detail: {} }))
      element.dispatchEvent(new CustomEvent('urban-class-select', { detail: { items: [{ kind: 'class', id: 'Element_B' }] }, cancelable: true }))
    })
    expect(onOpen).not.toHaveBeenCalled()
    expect(writes).toEqual([])
    expect(screen.queryByRole('button', { name: 'Enregistrer la mise en page' })).toBeNull()
    // Un clic, ensuite, ouvre l'objet comme avant.
    await act(() => Promise.resolve())
    clickBox(element, 'Element_B')
    expect(onOpen).toHaveBeenCalledWith(DIAGRAM.classes[1])
  })

  it('profondeur : de 1 à 3, le diagramme est redemandé', async () => {
    const { calls } = setup()
    await drawn()
    const user = userEvent.setup()
    const depth = screen.getByRole('combobox', { name: 'Profondeur' })
    expect([...depth.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['1', '2', '3'])
    await user.selectOptions(depth, '2')
    await waitFor(() => expect(calls).toContain(`${BASE}/app/class-diagram?mode=origin&depth=2&file=a.schema.yaml`))
  })

  it('critère 3 : au-delà du plafond, la troncature est annoncée et le diagramme s’affiche', async () => {
    const many = Array.from({ length: 40 }, (_, i) => cls(`S${i}`, `S${i}`, `s${i}.schema.yaml`))
    setup({ ...DIAGRAM, truncated: true, depth: 2, classes: many })
    await drawn()
    expect(
      screen.getByText(
        'Diagramme limité à 40 classes : réduisez la profondeur, ou filtrez les catégories de liens dans le graphe des références.',
      ),
    ).toBeInTheDocument()
  })

  it('critère 4 : un objet seul donne une boîte seule, sans annonce', async () => {
    const solo = {
      mermaid: 'classDiagram\n  class Solo\n',
      extend: { version: 1, items: { Solo: reference('solo.schema.yaml', 'Solo') } },
      center: 'Solo',
      depth: 1,
      truncated: false,
      classes: [cls('Solo', 'Solo', 'solo.schema.yaml')],
    }
    setup(solo)
    const element = await drawn()
    expect(element.sources[0].mermaid).toBe('classDiagram\n  class Solo\n')
    expect(screen.queryByText(/Diagramme limité/)).not.toBeInTheDocument()
  })

  it('critère 5 : sans le droit de lire les sources, l’erreur du serveur est dite et rien n’est dessiné', async () => {
    setup({ error: 'forbidden' }, 403)
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('exporter : Mermaid sans identifiants et SVG, par les méthodes du composant', async () => {
    setup()
    await drawn()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Mermaid' }))
    await user.click(screen.getByRole('button', { name: 'SVG' }))
    expect(downloads).toEqual([
      { name: 'element-a.mmd', text: 'classDiagram\n  class Element_A\n', type: undefined },
      { name: 'element-a.svg', text: '<svg/>', type: 'image/svg+xml' },
    ])
  })
})
