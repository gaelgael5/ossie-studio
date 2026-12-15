import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartographiePage } from '../pages/CartographiePage'
import { CartoSequencePage } from './CartoSequencePage'

// Import d'une séquence collée (ticket 03a34bd2) : le format détecté et corrigeable, le
// presse-papiers refusé, puis le chemin d'un fichier (conversion PlantUML, vérification,
// import). La détection elle-même est couverte par sequenceFormat.test.ts. Exemples
// inventés : une boutique en ligne.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
const { fromPlantUml } = vi.hoisted(() => ({ fromPlantUml: vi.fn() }))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml }),
}))

class FakeSequence extends HTMLElement {
  readonly = false
  toolbox = 'default'
  view = 'diagram'
  delegates = {}
  setSource() {}
  getSource() {
    return { mermaid: '', extend: { version: 1, items: {} } }
  }
  getModel() {
    return { autonumber: false, participants: [], items: [] }
  }
  getSelection() {
    return []
  }
}

beforeAll(() => {
  customElements.define('urban-sequence', FakeSequence)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const IMPORT_BUTTON = '⇪ Importer un fichier Mermaid ou PlantUML'
const IMPORT_TITLE = 'Importer un fichier Mermaid ou PlantUML'
const MERMAID = 'sequenceDiagram\n  participant client as Client\n  client->>boutique: commande\n'

function setup() {
  const calls: { method: string; path: string; body?: string }[] = []
  const written: Record<string, Record<string, unknown>> = {}
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: [] }
      else if (path === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (path === `${BASE}/sequences` && method === 'GET') body = { sequences: [] }
      else if (path === `${BASE}/sequences/verifier`) {
        // Comme le serveur : le nom donné, sinon « Séquence » (un texte collé n'a pas de
        // nom de fichier).
        const req = JSON.parse(String(init?.body)) as { name?: string }
        const name = req.name || 'Séquence'
        body = { valid: true, error: null, name, suggested_key: `SEQ-${name.toUpperCase().replace(/[^A-Z0-9]+/g, '-')}` }
      } else if (path === `${BASE}/sequences/importer`) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string; content: string }
        written[req.key] = {
          key: req.key,
          name: req.name,
          path: `cartographie/sequences/${req.key.toLowerCase()}.mmd`,
          annex_path: `cartographie/sequences/${req.key.toLowerCase()}.extend.yaml`,
          errors: 0,
          readable: true,
          detail_of: null,
          participants_linked: 0,
          messages_linked: 0,
          participants_count: 2,
          messages_count: 1,
          preview: null,
          dates: null,
          state: 'created',
          problems: [],
          content: req.content,
          annex: 'version: 1\n',
        }
        body = { ...written[req.key], revision: 'draft:1' }
      } else if (path.endsWith('/contenu')) {
        const key = decodeURIComponent(path.split('/').slice(-2)[0])
        body = { key, mermaid: written[key]?.content ?? '', extend: null, references: [] }
      } else if (path.endsWith('/outils')) {
        body = { objets: [], flux: [] }
      } else if (path.startsWith(`${BASE}/sequences/`)) {
        body = written[decodeURIComponent(path.split('/').pop() ?? '')]
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/sequences']}>
        <Routes>
          <Route path="/cartographie/sequences" element={<CartographiePage />} />
          <Route path="/cartographie/sequences/:key" element={<CartoSequencePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

/** Ouvre l'import et choisit « Coller ». */
async function openPaste(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
  await screen.findByRole('heading', { level: 1, name: 'Séquences' })
  await user.click(await screen.findByRole('button', { name: IMPORT_BUTTON }))
  const dialog = screen.getByRole('dialog', { name: IMPORT_TITLE })
  await user.click(within(dialog).getByRole('button', { name: 'Coller' }))
  return dialog
}

async function paste(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, text: string) {
  const area = within(dialog).getByLabelText('Diagramme collé')
  await user.clear(area)
  await user.click(area)
  await user.paste(text)
}

function bodies(calls: { path: string; body?: string }[], path: string): unknown[] {
  return calls.filter((c) => c.path === `${BASE}/sequences/${path}`).map((c) => JSON.parse(String(c.body)))
}

describe('Séquences — importer un diagramme collé (ticket 03a34bd2)', () => {
  it('un PlantUML avec @startuml : détecté, converti, avertissements montrés, nom repris du titre, importé', async () => {
    const mermaid = 'sequenceDiagram\n  title Passage de commande\n  Client->>Boutique: commande\n'
    fromPlantUml.mockReset()
    fromPlantUml.mockReturnValue({ mermaid, warnings: [{ code: 'PLANTUML_UNSUPPORTED', message: 'skinparam ignoré', line: 2 }] })
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    const plantuml = '@startuml\nskinparam monochrome true\ntitle Passage de commande\nClient -> Boutique : commande\n@enduml'
    await paste(user, dialog, plantuml)
    expect(await within(dialog).findByText('Détecté : PlantUML')).toBeInTheDocument()
    expect(await within(dialog).findByText('Diagramme de séquence PlantUML converti en Mermaid')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith(plantuml)
    expect(within(within(dialog).getByRole('list', { name: 'Constructions PlantUML non converties' })).getByText('ligne 2 : skinparam ignoré')).toBeInTheDocument()
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(bodies(calls, 'verifier')).toEqual([{ content: mermaid, filename: '', name: 'Passage de commande' }])
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('Passage de commande')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-PASSAGE-DE-COMMANDE')
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Passage de commande' })
    expect(bodies(calls, 'importer')).toEqual([{ key: 'SEQ-PASSAGE-DE-COMMANDE', name: 'Passage de commande', detail_of: null, content: mermaid }])
  })

  it('un PlantUML sans @startuml ni titre : converti, puis la personne saisit le nom et la clé', async () => {
    const mermaid = 'sequenceDiagram\n  Client->>Boutique: commande\n'
    fromPlantUml.mockReset()
    fromPlantUml.mockReturnValue({ mermaid, warnings: [] })
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, 'participant Client\nClient -> Boutique : commande')
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(within(dialog).getByText('Détecté : PlantUML')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith('participant Client\nClient -> Boutique : commande')
    expect(bodies(calls, 'verifier')).toEqual([{ content: mermaid, filename: '' }])
    // Pas de « Séquence » / SEQ-SEQUENCE proposés à défaut de titre.
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('')
    expect(within(dialog).getByText('Le diagramme n’a pas de titre : saisissez le nom et la clé.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Nom'), 'Commande')
    await user.type(within(dialog).getByLabelText('Clé'), 'SEQ-COMMANDE')
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Commande' })
    expect(bodies(calls, 'importer')).toEqual([{ key: 'SEQ-COMMANDE', name: 'Commande', detail_of: null, content: mermaid }])
  })

  it('un titre puis un texte sans titre : rien ne reste du premier ; ce que la personne saisit survit à une retouche', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, 'sequenceDiagram\n  title Retour produit\n  a->>b: retour')
    await waitFor(() => expect(within(dialog).getByLabelText('Nom')).toHaveValue('Retour produit'))
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-RETOUR-PRODUIT')
    // Tout sélectionner puis coller : le texte passe de l'un à l'autre sans être vide.
    const area = within(dialog).getByLabelText('Diagramme collé') as HTMLTextAreaElement
    area.setSelectionRange(0, area.value.length)
    await user.paste('sequenceDiagram\n  a->>b: retour')
    expect(area).toHaveValue('sequenceDiagram\n  a->>b: retour')
    await waitFor(() => expect(bodies(calls, 'verifier')).toHaveLength(2))
    expect(await within(dialog).findByLabelText('Nom')).toHaveValue('')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('')
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Nom'), 'Échange')
    await user.type(within(dialog).getByLabelText('Clé'), 'SEQ-ECHANGE')
    // Une retouche du texte : l'import attend la nouvelle vérification, le nom saisi reste.
    await user.type(within(dialog).getByLabelText('Diagramme collé'), '\n  b-->>a: accord')
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    await waitFor(() => expect(bodies(calls, 'verifier')).toHaveLength(3))
    expect(await within(dialog).findByLabelText('Nom')).toHaveValue('Échange')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-ECHANGE')
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Échange' })
    expect(bodies(calls, 'importer')).toEqual([
      { key: 'SEQ-ECHANGE', name: 'Échange', detail_of: null, content: 'sequenceDiagram\n  a->>b: retour\n  b-->>a: accord' },
    ])
  })

  it('un Mermaid avec front matter : le front matter est retiré avant la vérification, son titre fait le nom', async () => {
    fromPlantUml.mockReset()
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, `---\ntitle: Retour produit\n---\n${MERMAID}`)
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(within(dialog).getByText('Détecté : Mermaid')).toBeInTheDocument()
    expect(bodies(calls, 'verifier')).toEqual([{ content: MERMAID.trimEnd(), filename: '', name: 'Retour produit' }])
    expect(fromPlantUml).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Importer et ouvrir' }))
    await screen.findByRole('heading', { level: 1, name: 'Retour produit' })
    expect(bodies(calls, 'importer')).toEqual([{ key: 'SEQ-RETOUR-PRODUIT', name: 'Retour produit', detail_of: null, content: MERMAID.trimEnd() }])
  })

  it('un bloc Markdown ```mermaid : l’enveloppe est retirée', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, '```mermaid\n' + MERMAID + '```\n')
    expect(await within(dialog).findByText('Détecté : Mermaid (enveloppe Markdown retirée)')).toBeInTheDocument()
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(bodies(calls, 'verifier')).toEqual([{ content: MERMAID.trimEnd(), filename: '' }])
  })

  it('un classDiagram : refusé clairement, rien n’est vérifié ; forcer PlantUML le soumet au convertisseur', async () => {
    fromPlantUml.mockReset()
    fromPlantUml.mockImplementation(() => {
      throw Object.assign(new Error('pas un diagramme de séquence'), { code: 'PLANTUML_PARSE_ERROR', line: 1 })
    })
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    const classes = 'classDiagram\n  Commande --> Client'
    await paste(user, dialog, classes)
    expect(await within(dialog).findByText(/Ce texte n’est pas un diagramme de séquence/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
    // Le délai de saisie passé, toujours rien n'est parti.
    await new Promise((resolve) => setTimeout(resolve, 400))
    expect(bodies(calls, 'verifier')).toEqual([])
    expect(fromPlantUml).not.toHaveBeenCalled()
    // La personne corrige le format : il est pris en compte.
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'PlantUML')
    expect(await within(dialog).findByText('PlantUML illisible (ligne 1) : pas un diagramme de séquence')).toBeInTheDocument()
    expect(fromPlantUml).toHaveBeenCalledWith(classes)
    expect(within(dialog).queryByText(/Ce texte n’est pas un diagramme de séquence/)).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Importer et ouvrir' })).toBeDisabled()
  })

  it('corriger un PlantUML détecté en Mermaid : vérifié comme Mermaid ; un autre texte reprend la détection', async () => {
    fromPlantUml.mockReset()
    fromPlantUml.mockReturnValue({ mermaid: MERMAID, warnings: [] })
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, 'Client -> Boutique : commande')
    expect(await within(dialog).findByText('Diagramme de séquence PlantUML converti en Mermaid')).toBeInTheDocument()
    fromPlantUml.mockClear()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'Mermaid')
    await waitFor(() => expect(bodies(calls, 'verifier')).toContainEqual({ content: 'Client -> Boutique : commande', filename: '' }))
    expect(within(dialog).queryByText('Diagramme de séquence PlantUML converti en Mermaid')).not.toBeInTheDocument()
    expect(fromPlantUml).not.toHaveBeenCalled()
    // Un texte détecté autrement : la correction ne vaut plus, la détection reprend.
    await paste(user, dialog, '@startmindmap\n* Boutique\n@endmindmap')
    expect(await within(dialog).findByText(/Ce texte n’est pas un diagramme de séquence/)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Format')).toHaveValue('')
  })

  it('du vide : ni format, ni message, ni vérification', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    await paste(user, dialog, '   \n\t\n')
    await new Promise((resolve) => setTimeout(resolve, 400))
    expect(within(dialog).queryByLabelText('Format')).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/Ce texte n’est pas/)).not.toBeInTheDocument()
    expect(bodies(calls, 'verifier')).toEqual([])
  })

  it('« Coller depuis le presse-papiers » remplit la zone et lance la détection', async () => {
    const calls = setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    vi.spyOn(navigator.clipboard, 'readText').mockResolvedValue(MERMAID)
    await user.click(within(dialog).getByRole('button', { name: 'Coller depuis le presse-papiers' }))
    expect(within(dialog).getByLabelText('Diagramme collé')).toHaveValue(MERMAID)
    expect(await within(dialog).findByText('Diagramme de séquence Mermaid (sequenceDiagram)')).toBeInTheDocument()
    expect(bodies(calls, 'verifier')).toEqual([{ content: MERMAID.trimEnd(), filename: '' }])
  })

  it('presse-papiers refusé par le navigateur : un message, la zone reste utilisable', async () => {
    setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    vi.spyOn(navigator.clipboard, 'readText').mockRejectedValue(new DOMException('refusé', 'NotAllowedError'))
    await user.click(within(dialog).getByRole('button', { name: 'Coller depuis le presse-papiers' }))
    expect(await within(dialog).findByRole('status')).toHaveTextContent('collez avec Ctrl+V (Cmd+V sur Mac)')
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
    await paste(user, dialog, MERMAID)
    expect(await within(dialog).findByText('Détecté : Mermaid')).toBeInTheDocument()
  })

  it('presse-papiers absent (page hors HTTPS) : le même message', async () => {
    setup()
    const user = userEvent.setup()
    const dialog = await openPaste(user)
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
    await user.click(within(dialog).getByRole('button', { name: 'Coller depuis le presse-papiers' }))
    expect(await within(dialog).findByRole('status')).toHaveTextContent('collez avec Ctrl+V (Cmd+V sur Mac)')
  })
})
