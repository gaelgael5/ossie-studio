import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoDecisionPage } from './CartoDecisionPage'
import type { DmnSelectedElement } from './urbanDmn'

// Ticket a4ca4e9f : un texte tapé dans la grille de propriétés est retenu 400 ms avant
// d'être écrit au composant. Un enregistrement lancé pendant cette retenue (Ctrl+S, bouton)
// doit partir avec la saisie, jamais avec le modèle d'avant la dernière frappe.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanDmn')>()),
  loadUrbanDmn: () => Promise.resolve(),
}))

class FakeDmn extends HTMLElement {
  static last: FakeDmn | null = null
  delegates = {}
  readOnly = false
  lastError: string | undefined = undefined
  openedDecisionId: string | undefined = undefined
  selection: DmnSelectedElement[] = []
  name = 'Remise'
  question = 'Quel tarif ?'
  /** Chaque écriture de la grille au composant : un pas d'annulation chacune. */
  writes: unknown[] = []
  connectedCallback() {
    FakeDmn.last = this
  }
  setXml() {}
  getXml() {
    return `<definitions name="${this.name}" question="${this.question}"/>`
  }
  references() {
    return []
  }
  decisions() {
    return [{ elementId: 'Decision_1', nom: 'Tarif', aTable: false }]
  }
  getModelProperties() {
    return { nom: this.name, description: '', langageExpressionLibelle: 'FEEL', espaceDeNoms: 'urn:x' }
  }
  getPropertyChoices() {
    return { typesDeDonnee: [], langagesExpression: [] }
  }
  setModelProperties(patch: { nom?: string }) {
    this.writes.push(['model', patch])
    if (patch.nom !== undefined) this.name = patch.nom
    this.dispatchEvent(new Event('urban-dmn-change'))
    return true
  }
  getElementProperties(elementId: string) {
    return { elementId, nature: 'decision', champs: ['nom', 'question'], nom: 'Tarif', question: this.question }
  }
  setElementProperties(_id: string, patch: { nom?: string; question?: string }) {
    // Comme le vrai composant : un nom vide est refusé sans rien écrire.
    if (patch.nom === '') throw Object.assign(new Error('le nom ne peut pas être vide'), { code: 'valeur_invalide' })
    this.writes.push(['element', patch])
    if (patch.question !== undefined) this.question = patch.question
    this.dispatchEvent(new Event('urban-dmn-change'))
    return true
  }
  closeDecisionTable() {}
  /** Un geste dans le schéma (une forme déplacée) : la décision devient « modifiée ». */
  move() {
    this.dispatchEvent(new Event('urban-dmn-change'))
  }
  select(selection: DmnSelectedElement[]) {
    this.selection = selection
    this.dispatchEvent(new CustomEvent('urban-dmn-selection', { detail: { selection } }))
  }
}
beforeAll(() => customElements.define('urban-dmn', FakeDmn))
afterEach(() => vi.unstubAllGlobals())

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const summary = {
  key: 'DMN-REMISE', name: 'Remise', path: 'p', errors: 0, readable: true, version: '1.6',
  detail_of: { key: 'DEC-REMISE', ref: 'decision/DEC-REMISE', name: 'Remise accordée', exists: true },
  decisions: 1, inputs: 0, sources: 0, knowledge_models: 0, tables: 0, unattached_inputs: 0,
  preview: { boxes: [], links: [] }, dates: null, state: null, problems: [], content: '<definitions/>',
}

async function opened() {
  const puts: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const p = path.split('?')[0]
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (p === `${BASE}/catalogue`) body = { archimate: '3.2', layers: [], base: [], types: [] }
      else if (p === `${BASE}/objets`) body = { readonly: false, objects: [] }
      else if (p === `${BASE}/decisions/DMN-REMISE` && method === 'PUT') {
        puts.push((JSON.parse(String(init?.body)) as { content: string }).content)
        body = { ...summary, revision: 'draft:2' }
      } else if (p === `${BASE}/decisions/DMN-REMISE`) body = summary
      else if (p === `${BASE}/decisions/DMN-REMISE/contenu`) body = { key: 'DMN-REMISE', content: '<definitions/>', references: [] }
      else if (p === `${BASE}/decisions/DMN-REMISE/outils`) body = { detail_of: 'DEC-REMISE', groupes: [] }
      else if (p.endsWith('/rattachables/decision')) body = { element: 'decision', objets: [], types: [], archimate: [], tous: true }
      return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) }
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/decisions/DMN-REMISE']}>
        <Routes>
          <Route path="/cartographie/decisions/:key" element={<CartoDecisionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByRole('region', { name: 'Propriétés du modèle' })
  const fake = FakeDmn.last!
  // La décision est déjà modifiée (une forme déplacée) : sans quoi Ctrl+S n'a rien à faire.
  act(() => fake.move())
  await waitFor(() => expect(saveButton()).toBeEnabled())
  return { fake, puts, user: userEvent.setup() }
}

const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })

/** Ouvre un champ texte de la grille et y tape `typed` à la place de sa valeur. */
async function type(user: ReturnType<typeof userEvent.setup>, region: string | RegExp, field: string, typed: string) {
  await user.click(within(screen.getByRole('region', { name: region })).getByRole('button', { name: `Modifier ${field}` }))
  const box = within(screen.getByRole('region', { name: region })).getByRole('textbox', { name: field })
  await user.tripleClick(box)
  if (typed === '') await user.keyboard('{Backspace}')
  else await user.keyboard(typed)
}

describe('décision : saisie dans la grille puis enregistrement aussitôt (ticket a4ca4e9f)', () => {
  it('nom du modèle tapé puis Ctrl+S dans les 400 ms : envoyé, puis « Enregistrer » grisé (critères 1 et 5)', async () => {
    const { fake, puts, user } = await opened()
    await type(user, 'Propriétés du modèle', 'Nom', 'Remise X')
    await user.keyboard('{Control>}s{/Control}')
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toBe('<definitions name="Remise X" question="Quel tarif ?"/>')
    expect(fake.getXml()).toBe(puts[0])
    await waitFor(() => expect(saveButton()).toBeDisabled())
    // La retenue reste : toute la saisie fait une seule écriture au composant.
    expect(fake.writes).toEqual([['model', { nom: 'Remise X' }]])
  })

  it('question d’un élément tapée puis bouton « Enregistrer » aussitôt : envoyée (critères 2 et 3)', async () => {
    const { fake, puts, user } = await opened()
    act(() => fake.select([{ elementId: 'Decision_1', nature: 'decision', nom: 'Tarif' }]))
    await screen.findByRole('region', { name: 'Propriétés de Tarif' })
    await type(user, 'Propriétés de Tarif', 'Question', 'Combien ?')
    await user.click(saveButton())
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toBe('<definitions name="Remise" question="Combien ?"/>')
    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(fake.writes).toEqual([['element', { question: 'Combien ?' }]])
  })

  it('saisie en attente refusée par le composant : rien n’est envoyé, le refus est montré, l’écran reste « modifié » (critère 4)', async () => {
    const { puts, user } = await opened()
    act(() => FakeDmn.last!.select([{ elementId: 'Decision_1', nature: 'decision', nom: 'Tarif' }]))
    await screen.findByRole('region', { name: 'Propriétés de Tarif' })
    await type(user, 'Propriétés de Tarif', 'Nom', '')
    await user.keyboard('{Control>}s{/Control}')
    expect(await screen.findByText(/le nom ne peut pas être vide/)).toBeInTheDocument()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 100))
    })
    expect(puts).toEqual([])
    expect(saveButton()).toBeEnabled()
    expect(screen.getByText('modifié, non enregistré')).toBeInTheDocument()
  })
})
