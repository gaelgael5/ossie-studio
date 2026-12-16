import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { act } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { CartoModelPage } from './CartoModelPage'
import type { ArchimateDelegates } from './urbanArchimate'
import type { CartoDropResult } from '../apiClient'

// Éléments génériques (maquette) d'un modèle ArchiMate (ticket 4a43e2d2) : les liens dessinés
// permis, « Rattacher à un objet » et la fiche d'un générique dans l'inspecteur.
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))

const GENERIC = { type: 'application', archimate: 'ApplicationComponent', nom: 'Futur CRM' }
// Le dessin en cours : un objet, un générique, un lien dessiné entre eux.
const DRAWN = {
  vues: [
    {
      id: 'VUE-1',
      noeuds: [
        { id: 'N1', element: 'PRC-PRISE-COMMANDE' },
        { id: 'G1', generique: GENERIC },
        { id: 'N2', element: 'APP-A' },
      ],
      connexions: [
        { id: 'L1', generique: { type: 'flux', archimate: 'Flow', nom: 'alimente' }, de: 'G1', vers: 'N1' },
        { id: 'L2', generique: { type: 'flux', archimate: 'Flow' }, de: 'N2', vers: 'N1' },
      ],
    },
  ],
}

class FakeArchimate extends HTMLElement {
  static last: FakeArchimate | null = null
  delegates: ArchimateDelegates = {}
  readOnly = false
  loaded: Record<string, unknown> | null = null
  attachGeneric = vi.fn(() => Promise.resolve(true))
  associateLink = vi.fn(() => Promise.resolve())
  /** Le dessin de cet élément : un renommage le modifie. */
  drawn = structuredClone(DRAWN)
  /** Les `modeling.updateLabel` reçus : identifiant dans la vue, texte. */
  renamed: [string, string | null][] = []
  /** Le visualiseur diagram-js, réduit à ce que le renommage emploie : le registre (une forme
   *  par nœud ou connexion, plus l'étiquette d'une connexion, qui ne doit pas être prise) et
   *  `modeling.updateLabel`, qui renomme et émet `changed` comme le composant. */
  editor = {
    getDiagram: () => ({
      get: (service: string) => {
        const view = this.drawn.vues[0]
        type Shape = { labelTarget?: unknown; businessObject: Record<string, unknown> }
        const shapes: Shape[] = [
          ...view.noeuds.map((n) => ({ businessObject: { hostNodeId: n.id, ...(n.generique ? { hostGeneric: n.generique } : {}) } })),
          ...view.connexions.map((c) => ({ businessObject: { hostConnexionId: c.id, hostGeneric: c.generique } })),
          { labelTarget: {}, businessObject: { hostConnexionId: 'L1', hostGeneric: {} } },
        ]
        if (service === 'elementRegistry') return { filter: (fn: (s: Shape) => boolean) => shapes.filter(fn) }
        return {
          updateLabel: (shape: Shape, text: string | null) => {
            const id = String(shape.businessObject.hostNodeId ?? shape.businessObject.hostConnexionId)
            this.renamed.push([id, text])
            const drawn = [...view.noeuds, ...view.connexions].find((d) => d.id === id) as { generique: { nom?: string } }
            if (text) drawn.generique.nom = text
            else delete drawn.generique.nom
            this.dispatchEvent(new CustomEvent('changed', { detail: { scope: 'graphics' } }))
          },
        }
      },
    }),
  }
  connectedCallback() {
    FakeArchimate.last = this
  }
  loadModel(model: Record<string, unknown>) {
    this.loaded = model
    return Promise.resolve({ warnings: [] })
  }
  save() {
    return { modele: this.drawn, graphique: {}, nouvellesRelations: [] }
  }
}

beforeAll(() => {
  customElements.define('urban-archimate', FakeArchimate)
})

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const SUMMARY = {
  id: 'MOD', name: 'Modèle', description: '', path: 'p', graphic: 'g', rules: 'r', rules_name: 'standard', views: [],
  elements: 0, relationships: 0, keys: [], refs: [], unused_documents: 0, errors: 0, preview: { boxes: [], links: [] },
  dates: null, state: null, problems: [],
}
const ATTACHABLE = {
  objets: [
    { cle: 'APP-C', nom: 'CRM', type: 'application' },
    { cle: 'APP-X', nom: 'Partenaire', type: 'application-externe' },
  ],
  archimate: [{ name: 'ApplicationComponent', label: 'Composant applicatif' }],
  types: [
    { slug: 'application', title: 'Application', archimate: 'ApplicationComponent' },
    { slug: 'application-externe', title: 'Application externe', archimate: 'ApplicationComponent' },
  ],
}
const DROPPED: CartoDropResult = {
  objet: { chemin: 'cartographie/objets/application-externe/app-x.yaml', data: { cle: 'APP-X', type: 'application-externe', nom: 'Partenaire' } },
}

function setup() {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
      else if (path === `${BASE}/modeles/boutique`) body = SUMMARY
      else if (path === `${BASE}/catalogue`) {
        body = {
          archimate: '3.2', layers: [], base: [], viewpoints: [],
          types: [{ name: 'ApplicationComponent', kind: 'element', layer: 'application', label: 'Composant applicatif', definition: '', icon: '', attributes: [], relations: [] }],
        }
      } else if (path === `${BASE}/types`) {
        body = { readonly: false, types: [{ slug: 'application', title: 'Application', archimate: 'ApplicationComponent', path: '', properties: 0, objects: 1, state: null }] }
      } else if (path === `${BASE}/modeles/boutique/hydrate`) {
        body = {
          id: 'MOD',
          regles: { chemin: 'r', data: {} },
          graphique: { chemin: 'g', data: {} },
          documents: [
            { chemin: 'c', data: { cle: 'PRC-PRISE-COMMANDE', type: 'processus-metier', nom: 'Prise de commande' } },
            { chemin: 'c', data: { cle: 'APP-A', type: 'application', nom: 'Boutique' } },
          ],
        }
      } else if (path.startsWith(`${BASE}/modeles/boutique/liens-dessines`)) {
        body = { types: [{ type: 'flux', archimate: 'Flow', libelle: 'Flux', schema: { title: 'Flux' } }] }
      } else if (path.startsWith(`${BASE}/modeles/boutique/rattachables`)) body = ATTACHABLE
      else if (path.startsWith(`${BASE}/modeles/boutique/pose/`)) body = DROPPED
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/cartographie/modeles/boutique']}>
        <Routes>
          <Route path="/cartographie/modeles/:slug" element={<CartoModelPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls }
}

afterEach(() => {
  vi.unstubAllGlobals()
  FakeArchimate.last = null
})

async function element(): Promise<FakeArchimate> {
  await waitFor(() => expect(FakeArchimate.last?.loaded).toBeTruthy())
  return FakeArchimate.last as FakeArchimate
}

function select(diagram: FakeArchimate, detail: Record<string, unknown>) {
  act(() => {
    diagram.dispatchEvent(new CustomEvent('selection', { detail: { ...detail, elements: [detail], count: 1 } }))
  })
}

describe('Modèle ArchiMate — éléments génériques (ticket 4a43e2d2)', () => {
  it('un lien dessiné : les types permis entre les types des deux bouts, un objet lu par sa clé (critère 2)', async () => {
    const { calls } = setup()
    const diagram = await element()
    const types = await diagram.delegates.allowedGenericRelations!(
      { type: 'application', archimate: 'ApplicationComponent' },
      { type: 'inconnu', archimate: 'BusinessProcess', cle: 'PRC-PRISE-COMMANDE' },
    )
    expect(types).toEqual([{ type: 'flux', archimate: 'Flow', libelle: 'Flux', schema: { title: 'Flux' } }])
    expect(calls).toContain(`${BASE}/modeles/boutique/liens-dessines?source=application&cible=processus-metier`)
  })

  it('« Rattacher à un objet » : la fenêtre des objets du même type ArchiMate, l’objet choisi revient comme une pose (critère 3)', async () => {
    const { calls } = setup()
    const diagram = await element()
    let answer: Promise<CartoDropResult | null> | undefined
    act(() => {
      answer = diagram.delegates.attach!(GENERIC, { vueId: 'VUE-1' })
    })
    const dialog = await screen.findByRole('dialog')
    expect(calls).toContain(`${BASE}/modeles/boutique/rattachables?archimate=ApplicationComponent&type=application`)
    expect(within(dialog).getByText('Application externe')).toBeTruthy()
    // Pas de création d'objet depuis la maquette : il se crée par sa fiche.
    expect(within(dialog).queryByRole('button', { name: /Nouveau|Nouvel/ })).toBeNull()
    fireEvent.click(within(dialog).getByRole('option', { name: /Partenaire/ }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rattacher' }))
    await expect(answer).resolves.toEqual(DROPPED)
    expect(calls).toContain(`${BASE}/modeles/boutique/pose/application-externe/APP-X`)
    // L'objet rattaché est ensuite connu par son type, comme après une pose.
    await diagram.delegates.allowedGenericRelations!({ type: 'x', archimate: 'ApplicationComponent', cle: 'APP-X' }, { type: 'application', archimate: 'ApplicationComponent' })
    expect(calls).toContain(`${BASE}/modeles/boutique/liens-dessines?source=application-externe&cible=application`)
  })

  it('« Rattacher à un objet » annulé : rien ne revient au composant', async () => {
    setup()
    const diagram = await element()
    let answer: Promise<CartoDropResult | null> | undefined
    act(() => {
      answer = diagram.delegates.attach!(GENERIC, {})
    })
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await expect(answer).resolves.toBeNull()
  })

  it('la fiche d’un élément générique : reconnaissable, avec « Rattacher à un objet » (critères 1 et 3)', async () => {
    setup()
    const diagram = await element()
    select(diagram, { kind: 'node', viewElementId: 'G1', generique: true })
    const panel = await screen.findByRole('region', { name: 'Élément générique (maquette)' })
    expect(within(panel).getByRole('textbox', { name: 'Nom' })).toHaveValue('Futur CRM')
    await waitFor(() => expect(within(panel).getByText('Application')).toBeTruthy())
    fireEvent.click(within(panel).getByRole('button', { name: 'Rattacher à un objet…' }))
    expect(diagram.attachGeneric).toHaveBeenCalledWith('G1')
  })

  it('un lien dessiné : « Associer à une relation » attend deux objets (critère 4)', async () => {
    setup()
    const diagram = await element()
    select(diagram, { kind: 'connection', viewElementId: 'L1', generique: true })
    let panel = await screen.findByRole('region', { name: 'Lien dessiné seulement' })
    expect(within(panel).getByText('Futur CRM')).toBeTruthy()
    expect(within(panel).getByText('Prise de commande')).toBeTruthy()
    const blocked = within(panel).getByRole('button', { name: 'Associer à une relation…' })
    expect((blocked as HTMLButtonElement).disabled).toBe(true)
    select(diagram, { kind: 'connection', viewElementId: 'L2', generique: true })
    panel = await screen.findByRole('region', { name: 'Lien dessiné seulement' })
    const button = within(panel).getByRole('button', { name: 'Associer à une relation…' })
    expect((button as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(button)
    expect(diagram.associateLink).toHaveBeenCalledWith('L2')
  })

  it('un objet sélectionné garde sa fiche ordinaire', async () => {
    setup()
    const diagram = await element()
    select(diagram, { kind: 'node', viewElementId: 'N2', cle: 'APP-A' })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Élément générique (maquette)' })).toBeNull())
  })

  it('renommer un générique dans la property grid (Gael, 15/12/2026) : Entrée applique, le dessin et la fiche suivent', async () => {
    setup()
    const diagram = await element()
    select(diagram, { kind: 'node', viewElementId: 'G1', generique: true })
    const panel = await screen.findByRole('region', { name: 'Élément générique (maquette)' })
    const name = within(panel).getByRole('textbox', { name: 'Nom' })
    fireEvent.change(name, { target: { value: '  Futur ERP  ' } })
    // Rien n'est appliqué pendant la saisie.
    expect(diagram.renamed).toEqual([])
    fireEvent.keyDown(name, { key: 'Enter' })
    expect(diagram.renamed).toEqual([['G1', 'Futur ERP']])
    await waitFor(() => expect(within(panel).getByRole('textbox', { name: 'Nom' })).toHaveValue('Futur ERP'))
    // Le modèle est modifié : « Enregistrer » est proposé.
    expect(screen.getByRole('button', { name: 'Enregistrer' })).not.toBeDisabled()
  })

  it('renommer un lien dessiné : la connexion est renommée, pas son étiquette ; vide retire le nom ; Échap annule', async () => {
    setup()
    const diagram = await element()
    select(diagram, { kind: 'connection', viewElementId: 'L1', generique: true })
    const panel = await screen.findByRole('region', { name: 'Lien dessiné seulement' })
    const name = within(panel).getByRole('textbox', { name: 'Nom' })
    expect(name).toHaveValue('alimente')
    fireEvent.change(name, { target: { value: 'autre' } })
    fireEvent.keyDown(name, { key: 'Escape' })
    expect(name).toHaveValue('alimente')
    fireEvent.blur(name)
    expect(diagram.renamed).toEqual([])
    fireEvent.change(name, { target: { value: '   ' } })
    fireEvent.blur(name)
    expect(diagram.renamed).toEqual([['L1', null]])
  })
})
