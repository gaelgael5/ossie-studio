import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SourceItem } from '../apiClient'
import { SourceDiagramsSearch, anyDiagramParserChosen } from './SourceDiagramsSearch'

function source(parsers?: string[]): SourceItem {
  return {
    slug: 'archi',
    ok: true,
    label: 'Architecture',
    type: 'git',
    connection: { slug: 'forge', label: 'Forge' },
    parameters: { repository: 'o/archi', branch: 'main', ...(parsers ? { parsers } : {}) },
  } as unknown as SourceItem
}

const FOUND = {
  diagrams: [
    {
      path: 'docs/archi/flux.puml',
      block: 1,
      line: 1,
      format: 'plantuml',
      kind: 'sequence',
      title: 'Passage de commande',
      elements: 3,
      status: 'supported',
      error: '',
      detail: '',
    },
    {
      path: 'docs/archi/flux.puml',
      block: 2,
      line: 11,
      format: 'plantuml',
      kind: 'class',
      title: '',
      elements: 2,
      status: 'supported',
      error: '',
      detail: '',
    },
    {
      path: 'docs/casse.mmd',
      block: 1,
      line: 1,
      format: 'mermaid',
      kind: 'sequence',
      title: '',
      elements: 0,
      status: 'invalid',
      error: 'syntax',
      detail: 'line 3: loop sans end',
    },
  ],
}

function setup(src: SourceItem, payload: unknown = FOUND) {
  const calls: { method: string; url: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push({ method: init?.method ?? 'GET', url })
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(payload)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SourceDiagramsSearch spaceId="s1" branchId="b1" source={src} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('SourceDiagramsSearch', () => {
  it('liste les diagrammes du dépôt, un par bloc, sans rien écrire', async () => {
    const user = userEvent.setup()
    const calls = setup(source(['plantuml', 'mermaid']))
    await user.click(screen.getByRole('button', { name: 'Rechercher les diagrammes' }))
    const rows = await screen.findAllByRole('row')
    expect(rows).toHaveLength(4) // en-tête + 3 diagrammes
    expect(calls).toEqual([
      { method: 'POST', url: '/api/spaces/s1/branches/b1/sources/archi/diagrams-search' },
    ])
    expect(within(rows[1]).getByText('Passage de commande')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Diagrammes PlantUML')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Séquence')).toBeInTheDocument()
    expect(within(rows[2]).getByText('diagramme n° 2, ligne 11')).toBeInTheDocument()
    expect(within(rows[2]).getByText('Classes')).toBeInTheDocument()
    expect(within(rows[3]).getByText('Mal formé')).toBeInTheDocument()
    expect(within(rows[3]).getByText('syntax')).toBeInTheDocument()
    expect(within(rows[3]).getByText('line 3: loop sans end')).toBeInTheDocument()
  })

  it('parseur non choisi : la source le dit, chaque diagramme aussi', async () => {
    const user = userEvent.setup()
    setup(source(['csharp']))
    expect(screen.getByText(/Aucun parseur de diagrammes/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rechercher les diagrammes' }))
    expect(await screen.findAllByText(/non collecté/)).toHaveLength(2)
  })

  it('aucun diagramme trouvé', async () => {
    const user = userEvent.setup()
    setup(source(), { diagrams: [] })
    await user.click(screen.getByRole('button', { name: 'Rechercher les diagrammes' }))
    expect(await screen.findByText('Aucun diagramme trouvé dans le dépôt.')).toBeInTheDocument()
  })

  it('sans liste de parseurs, les parseurs de diagrammes tournent', () => {
    expect(anyDiagramParserChosen(source())).toBe(true)
    expect(anyDiagramParserChosen(source(['mermaid']))).toBe(true)
    expect(anyDiagramParserChosen(source(['openapi']))).toBe(false)
  })
})
