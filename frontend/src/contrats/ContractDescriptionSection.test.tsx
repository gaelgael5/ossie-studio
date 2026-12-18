import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDetail, ContratVersionItem } from '../apiClient'
import { ContractDescriptionSection } from './ContractDescriptionSection'

// Description d'un contrat (Gael, 07/12/2026 : « il manque un champ pour la description »).

// BlockNote ne tourne pas sous jsdom : une zone de texte tient lieu d'éditeur (écriture) et
// de rendu (lecture seule).
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({
    initial,
    label,
    editable = true,
    onChange,
  }: {
    initial: string
    label: string
    editable?: boolean
    onChange?: (markdown: string) => void
  }) {
    return editable ? (
      <textarea aria-label={label} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
    ) : (
      <div aria-label={`lecture ${label}`}>{initial}</div>
    )
  },
}))

// Le compagnon de la personne (ticket 17e78b64) : son état est réglé par chaque test.
const companionState: { value: unknown } = { value: null }
vi.mock('../companion/CompanionProvider', () => ({ useCompanion: () => companionState.value }))

function fakeCompanion(over: Record<string, unknown> = {}, companion: Record<string, unknown> = {}) {
  const value = {
    companion: { id: 'claude', label: 'Claude', linked: true, max_chars: 10000, ...companion },
    needsChoice: false,
    setOpen: vi.fn(),
    send: vi.fn(() => Promise.resolve(true)),
    ...over,
  }
  companionState.value = value
  return value
}

function version(name: string, fromCode: boolean): ContratVersionItem {
  return {
    name, origin: fromCode ? 'raw' : 'deposited', file: '', source: 'boutique', path: '',
    available: true, from_code: fromCode, problems: [],
  }
}

const BASE = '/api/spaces/s1/branches/b1'

function contract(description: string): ContratDetail {
  return {
    key: 'CTR-A', name: 'A', format: 'openapi', domain: 'ventes', path: 'contrats/ventes.ctr-a.contrat.yaml',
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
    tags: [], tag_vocabulary: [], owner: null, description,
    versions: [], document_list: [], operations: [], flows: [],
  }
}

function setup(description: string, editable = true, versions: ContratVersionItem[] = []) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === `${BASE}/contrats/CTR-A/description` && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { description: string }
        puts.push(sent)
        body = contract(sent.description)
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ContractDescriptionSection spaceId="s1" branchId="b1" contract={{ ...contract(description), versions }}
        editable={editable}
      />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => {
  companionState.value = null
  cleanup()
  vi.unstubAllGlobals()
})

describe('Description d’un contrat', () => {
  it('sans description : « Ajouter une description », écrite puis enregistrée', async () => {
    const puts = setup('')
    const user = userEvent.setup()
    expect(screen.getByText('Aucune description.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ajouter une description' }))
    await user.type(await screen.findByRole('textbox', { name: 'Description' }), 'Les commandes en ligne.')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ description: 'Les commandes en ligne.' }]))
  })

  it('une description s’affiche en Markdown ; « Annuler » n’écrit rien', async () => {
    const puts = setup('## Pour qui\n\nLe catalogue.')
    const user = userEvent.setup()
    expect(await screen.findByLabelText('lecture Description')).toHaveTextContent('Pour qui')
    await user.click(screen.getByRole('button', { name: 'Modifier la description' }))
    await user.click(await screen.findByRole('button', { name: 'Annuler' }))
    expect(puts).toEqual([])
    expect(await screen.findByLabelText('lecture Description')).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : lecture seule', () => {
    setup('', false)
    expect(screen.getByText('Aucune description.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter une description' })).toBeNull()
  })

  it('contrat déposé (aucune version reconstruite) : pas de « Générer »', () => {
    fakeCompanion()
    setup('', true, [version('v1', false)])
    expect(screen.queryByRole('button', { name: 'Générer' })).toBeNull()
  })

  it('« Générer » ouvre le volet et demande la version reconstruite la plus récente', async () => {
    const companion = fakeCompanion()
    setup('', true, [version('v1', true), version('v2', true), version('v3', false)])
    await userEvent.setup().click(screen.getByRole('button', { name: 'Générer' }))
    expect(companion.setOpen).toHaveBeenCalledWith(true)
    const [[prompt]] = companion.send.mock.calls as unknown as [[string]]
    expect(prompt).toContain('CTR-A')
    expect(prompt).toContain('v2')
    expect(prompt).not.toContain('v3')
  })

  it.each([
    ['aucun compagnon accepté', () => fakeCompanion({ companion: null }), 'Aucun compagnon'],
    ['compagnon non relié', () => fakeCompanion({}, { linked: false }), 'Reliez d’abord'],
    ['moteur à choisir', () => fakeCompanion({ needsChoice: true }), 'Choisissez d’abord'],
  ])('%s : bouton désactivé, l’infobulle dit quoi faire', (_name, make, hint) => {
    make()
    setup('', true, [version('v1', true)])
    const button = screen.getByRole('button', { name: 'Générer' })
    expect(button).toBeDisabled()
    expect(button.getAttribute('title')).toContain(hint)
  })

  it('écriture non enregistrée : la question vient avant, rien n’est perdu sans réponse', async () => {
    const companion = fakeCompanion()
    const puts = setup('Ancienne.', true, [version('v1', true)])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier la description' }))
    await user.type(await screen.findByRole('textbox', { name: 'Description' }), ' Ajout.')
    await user.click(screen.getByRole('button', { name: 'Générer' }))
    expect(companion.send).not.toHaveBeenCalled()
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer puis générer' }))
    await waitFor(() => expect(puts).toEqual([{ description: 'Ancienne. Ajout.' }]))
    await waitFor(() => expect(companion.send).toHaveBeenCalledTimes(1))
  })

  it('écriture non enregistrée : « Abandonner et générer » n’enregistre rien', async () => {
    const companion = fakeCompanion()
    const puts = setup('', true, [version('v1', true)])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ajouter une description' }))
    await user.type(await screen.findByRole('textbox', { name: 'Description' }), 'Brouillon')
    await user.click(screen.getByRole('button', { name: 'Générer' }))
    await user.click(screen.getByRole('button', { name: 'Abandonner et générer' }))
    expect(puts).toEqual([])
    expect(companion.send).toHaveBeenCalledTimes(1)
  })
})
