import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RawDiagramPage, diagramName, isDiagramSelection } from './RawDiagramPage'
import { renderMermaid } from '../components/mermaidRender'

// Mermaid ne se dessine pas sous jsdom : la doublure rend un SVG témoin, ou l'erreur
// de syntaxe que Mermaid lèverait.
vi.mock('../components/mermaidRender', () => ({
  renderMermaid: vi.fn(),
  renderErrorMessage: (err: unknown) => (err instanceof Error ? err.message : String(err)),
}))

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
  })
})
