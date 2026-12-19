import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { RawDiagramPage, diagramName, isDiagramSelection, withoutFrontMatter } from './RawDiagramPage'
import { renderMermaid } from '../components/mermaidRender'
import { convertPlantUml } from '../urbanClass'
import { renderPlantUml } from '../plantuml/render'
import type { ClassSource } from '../urbanClass'

// Mermaid ne se dessine pas sous jsdom : la doublure rend un SVG témoin, ou l'erreur
// de syntaxe que Mermaid lèverait.
vi.mock('../components/mermaidRender', () => ({
  renderMermaid: vi.fn(),
  renderErrorMessage: (err: unknown) => (err instanceof Error ? err.message : String(err)),
}))
// Le composant `<urban-class>` vient du serveur : ici, un élément qui note ce qu'on lui
// donne, et une conversion PlantUML doublée (celle du composant se vérifie dans un
// navigateur, comme son dessin).
vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
  convertPlantUml: vi.fn(),
}))

// Le moteur PlantUML tourne dans un Web Worker, absent de jsdom : doublé ici. Son rendu
// se vérifie par le banc des genres (`plantuml/engine.bench.test.ts`).
vi.mock('../plantuml/render', () => ({ renderPlantUml: vi.fn() }))

// La conversion PlantUML → Mermaid d'une séquence vient du composant urban-sequence (servi
// par le serveur) : doublée ici, elle se vérifie dans un navigateur.
const fromPlantUml = vi.fn()
vi.mock('../cartographie/urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: (text: string) => fromPlantUml(text) }),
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
  vi.mocked(convertPlantUml).mockReset()
  fromPlantUml.mockReset()
  vi.mocked(renderPlantUml).mockReset()
  vi.mocked(renderPlantUml).mockResolvedValue({ svg: '<svg data-testid="dessin-puml"></svg>', warnings: [] })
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
    // Un bloc d'un Markdown porte toujours son rang (945275bd).
    expect(diagramName({ origin: 'docs/archi.md', block: 1 })).toBe('archi.md #1')
    expect(diagramName({ origin: 'docs/Guide.Markdown', block: 2 })).toBe('Guide.Markdown #2')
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

  it('« Copier le texte source » copie le texte du diagramme', async () => {
    vi.mocked(renderMermaid).mockResolvedValue('<svg></svg>')
    const user = userEvent.setup()
    setup(MERMAID)
    await screen.findByRole('heading', { name: 'Commande' })
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    // Après `userEvent.setup()`, qui pose son propre presse-papiers.
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    vi.stubGlobal('isSecureContext', true)
    await user.click(screen.getByRole('button', { name: 'Copier le texte source' }))
    expect(writeText).toHaveBeenCalledWith(SEQUENCE)
    expect(await screen.findByRole('button', { name: /copié/ })).toBeInTheDocument()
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

  it('PlantUML d’un autre genre : dessiné par le moteur du navigateur, avec ses fichiers inclus (035c5fe0)', async () => {
    const includes = [{ path: 'docs/archi/macros.iuml', text: '!procedure X()\n!endprocedure\n' }]
    const { calls } = setup({ ...PLANTUML, kind: 'component', includes, missing_includes: ['docs/archi/perdu.iuml'] })
    expect(await screen.findByRole('heading', { name: 'flux.puml #2' })).toBeInTheDocument()
    expect(await screen.findByTestId('dessin-puml')).toBeInTheDocument()
    expect(renderPlantUml).toHaveBeenCalledWith({ text: PLANTUML.text, origin: 'docs/archi/flux.puml', includes })
    // Tant qu'un fichier inclus manque, un avertissement s'affiche.
    expect(screen.getByRole('status')).toHaveTextContent('fichier inclus absent de la collecte : docs/archi/perdu.iuml')
    expect(screen.getByText('diagramme n° 2 du fichier', { exact: false })).toBeInTheDocument()
    const elements = screen.getByRole('list', { name: 'Éléments nommés du diagramme' })
    expect(within(elements).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Commande', 'Payable'])
    expect(renderMermaid).not.toHaveBeenCalled()
    // Seul l'API de l'application est appelée : jamais plantuml.com, kroki…
    expect(calls.every((url) => url.startsWith('/api/'))).toBe(true)
    expect(convertPlantUml).not.toHaveBeenCalled()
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

describe('RawDiagramPage : diagrammes de classes PlantUML (ticket bdc64705)', () => {
  const CONVERTED = 'classDiagram\n  class Commande\n  class Payable {\n    <<interface>>\n  }\n'

  it('converti par le composant puis dessiné par <urban-class>, en lecture seule ; le texte source reste le PlantUML', async () => {
    vi.mocked(convertPlantUml).mockResolvedValue({ mermaid: CONVERTED, warnings: [] })
    const user = userEvent.setup()
    const { calls } = setup(PLANTUML)
    const element = await drawn()
    expect(convertPlantUml).toHaveBeenCalledWith(PLANTUML.text)
    expect(element.readonly).toBe(true)
    expect(element.sources).toEqual([{ mermaid: CONVERTED, extend: null }])
    expect(screen.getByRole('region', { name: 'Diagramme « flux.puml #2 »' })).toContainElement(element)
    expect(screen.queryByText(/Rendu à venir/)).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByText('Classes')).toBeInTheDocument()
    expect(calls.every((url) => url.startsWith('/api/'))).toBe(true)
    await user.click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/@startuml/)).toBeInTheDocument()
    expect(screen.queryByText(/classDiagram/)).not.toBeInTheDocument()
  })

  it('les avertissements de la conversion sont dits au-dessus du dessin, avec leur ligne', async () => {
    vi.mocked(convertPlantUml).mockResolvedValue({
      mermaid: CONVERTED,
      warnings: [
        { code: 'PLANTUML_UNSUPPORTED', message: 'ligne 2 non convertie (skinparam)', line: 2 },
        { code: 'PLANTUML_UNSUPPORTED', message: 'ligne 9 non convertie (initialiseur « = 0 » retiré)', line: 9 },
      ],
    })
    setup(PLANTUML)
    const element = await drawn()
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('La conversion a laissé de côté 2 constructions, absentes du dessin :')
    expect(within(status).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'ligne 2 : ligne 2 non convertie (skinparam)',
      'ligne 9 : ligne 9 non convertie (initialiseur « = 0 » retiré)',
    ])
    // Le dessin montre ce qui a été converti.
    expect(element.sources).toEqual([{ mermaid: CONVERTED, extend: null }])
    expect(status.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('une conversion impossible dit sa cause et montre le texte source, sans créer <urban-class>', async () => {
    const error = Object.assign(new Error('bloc de classe ouvert ligne 2 jamais fermé (« } » manquant)'), {
      code: 'PLANTUML_PARSE_ERROR',
      line: 2,
    })
    vi.mocked(convertPlantUml).mockRejectedValue(error)
    setup(PLANTUML)
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(/le composant n’a pas pu convertir ce PlantUML/)).toBeInTheDocument()
    expect(within(alert).getByText('line 2: bloc de classe ouvert ligne 2 jamais fermé (« } » manquant)')).toBeInTheDocument()
    expect(within(alert).getByText(/interface Payable/)).toBeInTheDocument()
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('les entités PlantUML sont dessinées par le moteur du navigateur (035c5fe0)', async () => {
    setup({ ...PLANTUML, kind: 'er', text: '@startuml\nentity Client {\n}\n@enduml\n' })
    expect(await screen.findByTestId('dessin-puml')).toBeInTheDocument()
    expect(convertPlantUml).not.toHaveBeenCalled()
    expect(document.querySelector('urban-class')).toBeNull()
  })

  it('un diagramme de classes dont le bloc ne se ferme pas passe au moteur : son refus, puis le texte source', async () => {
    vi.mocked(renderPlantUml).mockResolvedValue({
      error: { code: 'syntax', line: 3, params: { detail: 'fin de bloc attendue', kind: 'class' } },
      warnings: [],
    })
    setup({ ...PLANTUML, error: 'diagram_unclosed', error_detail: 'line 1: @startuml without @enduml' })
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Diagramme non dessiné : ligne 3 : PlantUML refuse ce texte : fin de bloc attendue. Voici son texte source.',
    )
    expect(screen.getByText(/interface Payable/)).toBeInTheDocument()
    expect(screen.getByText('line 1: @startuml without @enduml')).toBeInTheDocument()
    expect(convertPlantUml).not.toHaveBeenCalled()
    expect(document.querySelector('urban-class')).toBeNull()
  })
})

describe('RawDiagramPage : séquences PlantUML (Gael, 13/12/2026)', () => {
  const SEQUENCE_PUML = {
    ...PLANTUML,
    kind: 'sequence',
    elements: [],
    participants: ['ADMIN', 'Controller'],
    text: '@startuml\nactor ADMIN\nentity Controller\n== Traitement ==\nADMIN -> Controller : Traitement\n@enduml\n',
  }
  const MERMAID = 'sequenceDiagram\n  actor ADMIN\n  participant Controller\n  ADMIN->>Controller: Traitement\n'

  it('convertie en Mermaid puis dessinée ; ce qui n’est pas converti est dit au-dessus du dessin', async () => {
    fromPlantUml.mockReturnValue({
      mermaid: MERMAID,
      warnings: [
        { code: 'PLANTUML_UNSUPPORTED', message: 'ligne 3 non convertie (stéréotype « entity » sans équivalent → participant)', line: 3 },
        { code: 'PLANTUML_UNSUPPORTED', message: 'ligne 4 non convertie (séparateur ==)', line: 4 },
      ],
    })
    vi.mocked(renderMermaid).mockResolvedValue('<svg data-testid="rendu"></svg>')
    const { calls } = setup(SEQUENCE_PUML)
    expect(await screen.findByTestId('rendu')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith(SEQUENCE_PUML.text)
    expect(renderMermaid).toHaveBeenCalledWith(MERMAID, 'raw-mermaid')
    expect(screen.queryByText(/Rendu à venir/)).not.toBeInTheDocument()
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('La conversion a laissé de côté 2 constructions, absentes du dessin :')
    expect(within(status).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'ligne 3 : ligne 3 non convertie (stéréotype « entity » sans équivalent → participant)',
      'ligne 4 : ligne 4 non convertie (séparateur ==)',
    ])
    // Jamais un serveur de rendu PlantUML.
    expect(calls.every((url) => url.startsWith('/api/'))).toBe(true)
    // Le texte source reste le PlantUML.
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Texte source' }))
    expect(screen.getByText(/entity Controller/)).toBeInTheDocument()
  })

  it('une conversion impossible dit sa cause, sans dessin', async () => {
    fromPlantUml.mockImplementation(() => {
      throw Object.assign(new Error('ligne 2 : participant attendu'), { code: 'PLANTUML_PARSE_ERROR', line: 2 })
    })
    setup(SEQUENCE_PUML)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('le composant n’a pas pu convertir ce PlantUML')
    expect(alert).toHaveTextContent('ligne 2 : participant attendu')
    expect(renderMermaid).not.toHaveBeenCalled()
  })

  it('une séquence dont le bloc ne se ferme pas passe au moteur du navigateur, pas à la conversion (035c5fe0)', async () => {
    setup({ ...SEQUENCE_PUML, error: 'diagram_unclosed' })
    expect(await screen.findByTestId('dessin-puml')).toBeInTheDocument()
    expect(fromPlantUml).not.toHaveBeenCalled()
  })
})

describe('RawDiagramPage : genres sans dessin (Gael, 13/12/2026)', () => {
  it('ZenUML : dit qu’il n’est pas dessiné, montre le texte, sans tenter Mermaid', async () => {
    setup({ ...PLANTUML, format: 'mermaid', kind: 'zenuml', text: 'zenuml\n  A.method()\n' })
    expect(await screen.findByRole('note')).toHaveTextContent('ZenUML n’est pas dessiné')
    expect(screen.getByText('ZenUML')).toBeInTheDocument()
    expect(renderMermaid).not.toHaveBeenCalled()
  })

  it('un genre PlantUML récent a un libellé lisible, pas son code', async () => {
    setup({ ...PLANTUML, kind: 'salt' })
    expect(await screen.findByText('Maquette d’écran (Salt)')).toBeInTheDocument()
  })
})
