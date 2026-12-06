import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { RawDiagramPage, diagramName, isDiagramSelection, withoutFrontMatter } from './RawDiagramPage'
import { renderMermaid } from '../components/mermaidRender'
import type { ClassSource } from '../urbanClass'

// Mermaid ne se dessine pas sous jsdom : la doublure rend un SVG témoin, ou l'erreur
// de syntaxe que Mermaid lèverait.
vi.mock('../components/mermaidRender', () => ({
  renderMermaid: vi.fn(),
  renderErrorMessage: (err: unknown) => (err instanceof Error ? err.message : String(err)),
}))
// Le composant `<urban-class>` vient du serveur : ici, un élément qui note ce qu'on lui
// donne. Son dessin se vérifie dans un navigateur.
vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))

class FakeClass extends HTMLElement {
  readonly = false
  schemaResolver: unknown = null
  sources: ClassSource[] = []
  setSource(source: ClassSource) {
    this.sources.push(source)
  }
}

beforeAll(() => {
  customElements.define('urban-class', FakeClass)
})

/** L'élément `<urban-class>` une fois qu'il a reçu son diagramme. */
async function drawn(): Promise<FakeClass> {
  let element: FakeClass | null = null
  await waitFor(() => {
    element = document.querySelector<FakeClass>('urban-class')
    expect(element?.sources.length).toBeGreaterThan(0)
  })
  return element as unknown as FakeClass
}

const CLASSES = `---
title: Modèle de commande
---
classDiagram
  class Commande {
    +int numero
  }
  Commande --> Client
`
const ENTITIES = 'erDiagram\n  CLIENT ||--o{ COMMANDE : passe\n'

const CLASS_DIAGRAM = {
  path: 'docs/modele.mmd/1.mmd',
  origin: 'docs/modele.mmd',
  block: 1,
  format: 'mermaid',
  kind: 'class',
  title: 'Modèle de commande',
  elements: ['Commande', 'Client'],
  participants: [],
  error: '',
  error_detail: '',
  text: CLASSES,
}

const SEQUENCE = `---
title: Commande
---
sequenceDiagram
  participant C as Client
  participant API as API Commandes
  C->>API: POST /commandes
`

const MERMAID = {
  path: 'docs/commande.mmd/1.mmd',
  origin: 'docs/commande.mmd',
  block: 1,
  format: 'mermaid',
  kind: 'sequence',
  title: 'Commande',
  elements: ['Client', 'API Commandes'],
  participants: [
    { id: 'C', label: 'Client', type: 'participant' },
    { id: 'API', label: 'API Commandes', type: 'participant' },
  ],
  error: '',
  error_detail: '',
  text: SEQUENCE,
}

const PLANTUML = {
  path: 'docs/archi/flux.puml/2.puml',
  origin: 'docs/archi/flux.puml',
  block: 2,
  format: 'plantuml',
  kind: 'class',
  title: '',
  elements: ['Commande', 'Payable'],
  participants: [],
  error: '',
  error_detail: '',
  text: '@startuml\nclass Commande\ninterface Payable\n@enduml\n',
}

function setup(payload: unknown) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      calls.push(url)
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(payload)) })
    }),
  )
  const onBack = vi.fn()
  const path = (payload as { path: string }).path
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RawDiagramPage spaceId="s1" branchId="b1" slug="app" path={path} onBack={onBack} />
    </QueryClientProvider>,
  )
  return { calls, onBack }
}

// Accolades : une fonction rendue par beforeEach serait appelée comme nettoyage.
beforeEach(() => {
  vi.mocked(renderMermaid).mockReset()
})
afterEach(() => vi.unstubAllGlobals())

describe('RawDiagramPage', () => {
  it('reconnaît le chemin d’une copie et nomme le diagramme', () => {
    expect(isDiagramSelection('docs/flux.mmd/1.mmd')).toBe(true)
    expect(isDiagramSelection('docs/archi/flux.puml/2.puml')).toBe(true)
    expect(isDiagramSelection('docs/guide.md')).toBe(false)
    expect(isDiagramSelection('order.schema.yaml')).toBe(false)
    expect(isDiagramSelection('docs/flux.mmd')).toBe(false)
    expect(diagramName({ origin: 'docs/archi/flux.puml', block: 2 })).toBe('flux.puml #2')
    expect(diagramName({ origin: 'docs/flux.mmd', block: 1 })).toBe('flux.mmd')
  })

  it('Mermaid : le rendu, les participants d’une séquence, le texte dans un onglet', async () => {
    vi.mocked(renderMermaid).mockResolvedValue('<svg data-testid="rendu"><text>Client</text></svg>')
    const user = userEvent.setup()
    const { calls, onBack } = setup(MERMAID)
    expect(await screen.findByRole('heading', { name: 'Commande' })).toBeInTheDocument()
    expect(calls[0]).toContain('/raw-explorer/app/diagram?path=docs%2Fcommande.mmd%2F1.mmd')
    expect(await screen.findByTestId('rendu')).toBeInTheDocument()
    expect(renderMermaid).toHaveBeenCalledWith(SEQUENCE, 'raw-mermaid')
    const participants = screen.getByRole('list', { name: 'Participants de la séquence' })
    expect(within(participants).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Client (C)',
      'API Commandes (API)',
    ])
    expect(screen.getByText('Séquence')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/participant API as API Commandes/)).toBeInTheDocument()
    expect(screen.queryByTestId('rendu')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Retour aux vignettes/ }))
    expect(onBack).toHaveBeenCalled()
  })

  it('Mermaid mal formé : la cause est dite, le rendu montre l’erreur, le texte reste lisible', async () => {
    vi.mocked(renderMermaid).mockImplementation(() => Promise.reject(new Error('Parse error on line 3')))
    const user = userEvent.setup()
    setup({ ...MERMAID, error: 'syntax', error_detail: 'line 3: loop sans end', participants: [] })
    expect(await screen.findByText(/Diagramme mal formé/)).toBeInTheDocument()
    expect(screen.getByText('line 3: loop sans end')).toBeInTheDocument()
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(/Le diagramme ne se dessine pas/)).toBeInTheDocument()
    expect(within(alert).getByText('Parse error on line 3')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/sequenceDiagram/)).toBeInTheDocument()
  })

  it('PlantUML : texte source et « rendu à venir », aucun rendu ni appel extérieur', async () => {
    const { calls } = setup(PLANTUML)
    expect(await screen.findByRole('heading', { name: 'flux.puml #2' })).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent(/Rendu à venir/)
    expect(screen.getByText(/interface Payable/)).toBeInTheDocument()
    expect(screen.getByText('diagramme n° 2 du fichier', { exact: false })).toBeInTheDocument()
    const elements = screen.getByRole('list', { name: 'Éléments nommés du diagramme' })
    expect(within(elements).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Commande', 'Payable'])
    expect(renderMermaid).not.toHaveBeenCalled()
    // Seul l'API de l'application est appelée : jamais plantuml.com, kroki…
    expect(calls.every((url) => url.startsWith('/api/'))).toBe(true)
    // Un diagramme de classes PlantUML n'est pas donné au composant : il ne le convertit pas.
    expect(document.querySelector('urban-class')).toBeNull()
  })
})

describe('RawDiagramPage : diagrammes de classes et entité-relation (ticket 9cd9eff0)', () => {
  it('le bloc `---` de configuration est blanchi, les numéros de ligne gardés', () => {
    expect(withoutFrontMatter(CLASSES)).toBe('\n\n\nclassDiagram\n  class Commande {\n    +int numero\n  }\n  Commande --> Client\n')
    expect(withoutFrontMatter('\n---\ntitle: X\n---\nerDiagram\n')).toBe('\n\n\n\nerDiagram\n')
    // Sans bloc, ou avec un bloc jamais fermé : le texte tel quel.
    expect(withoutFrontMatter(ENTITIES)).toBe(ENTITIES)
    expect(withoutFrontMatter('---\ntitle: X\nclassDiagram\n')).toBe('---\ntitle: X\nclassDiagram\n')
  })

  it('un classDiagram Mermaid est dessiné par <urban-class>, en lecture seule, sans annexe', async () => {
    const user = userEvent.setup()
    setup(CLASS_DIAGRAM)
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(element.sources).toEqual([{ mermaid: withoutFrontMatter(CLASSES), extend: null }])
    expect(screen.getByRole('region', { name: 'Diagramme « Modèle de commande »' })).toContainElement(element)
    expect(renderMermaid).not.toHaveBeenCalled()
    expect(screen.getByText('Classes')).toBeInTheDocument()
    const elements = screen.getByRole('list', { name: 'Éléments nommés du diagramme' })
    expect(within(elements).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Commande', 'Client'])
    // Le texte source reste entier, bloc `---` compris.
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/title: Modèle de commande/)).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('un erDiagram Mermaid est dessiné par le même composant', async () => {
    setup({ ...CLASS_DIAGRAM, path: 'docs/donnees.mmd/1.mmd', origin: 'docs/donnees.mmd', kind: 'er', title: '', elements: ['CLIENT', 'COMMANDE'], text: ENTITIES })
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(element.sources).toEqual([{ mermaid: ENTITIES, extend: null }])
    expect(screen.getByRole('region', { name: 'Diagramme « donnees.mmd »' })).toContainElement(element)
    expect(screen.getByText('Entités-relations')).toBeInTheDocument()
    expect(renderMermaid).not.toHaveBeenCalled()
  })

  it('un diagramme de classes mal formé garde son erreur et le chemin d’avant, sans le composant', async () => {
    vi.mocked(renderMermaid).mockImplementation(() => Promise.reject(new Error('Parse error on line 4')))
    const user = userEvent.setup()
    const broken = 'classDiagram\n  class Cassee {\n    +int x\n'
    setup({ ...CLASS_DIAGRAM, title: '', elements: [], error: 'syntax', error_detail: 'line 2: unclosed "{"', text: broken })
    expect(await screen.findByText(/Diagramme mal formé/)).toBeInTheDocument()
    expect(screen.getByText('line 2: unclosed "{"')).toBeInTheDocument()
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('Parse error on line 4')).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/class Cassee/)).toBeInTheDocument()
  })

  it('une séquence ou un autre genre Mermaid garde le rendu Mermaid', async () => {
    vi.mocked(renderMermaid).mockResolvedValue('<svg data-testid="rendu"></svg>')
    setup({ ...CLASS_DIAGRAM, kind: 'flowchart', text: 'flowchart TD\n  A --> B\n' })
    expect(await screen.findByTestId('rendu')).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
  })
})
