import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { DomainDiagrams } from './AddedDiagrams'
import type { ClassSchemaResolver, ClassSource } from '../urbanClass'

// Diagrammes ajoutés à un domaine (ticket docflow 579e0064) : la liste, la création, le
// choix des datasets du domaine et des autres domaines, les liens propres ajoutés par un
// formulaire, le retrait d'un objet, la boîte introuvable, le renommage, la suppression et
// la lecture seule sans le droit de modifier les diagrammes de classes. Le composant
// `<urban-class>` est remplacé par un élément qui note ce qu'on lui donne.

vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  loadUrbanClass: () => Promise.resolve(),
}))

class FakeClass extends HTMLElement {
  readonly = false
  schemaResolver: ClassSchemaResolver | null = null
  sources: ClassSource[] = []
  setSource(source: ClassSource) {
    this.sources.push(source)
  }
  getModel() {
    return { genre: 'er', boxes: [] }
  }
}

beforeAll(() => {
  if (!customElements.get('urban-class')) customElements.define('urban-class', FakeClass)
})

const BASE = '/api/spaces/s1/branches/b1/domains/modele-a'
const entity = (domain: string, dataset: string, found = true) => ({
  id: dataset.replace(' ', '_'),
  domain,
  dataset,
  consultable: false,
  key: `${domain}/${dataset}`,
  found,
})
const ref = (domain: string, dataset: string) => ({ domain, dataset })

interface Doc {
  name: string
  objects: { domain: string; dataset: string; position?: { x: number; y: number } | null }[]
  links: { from: { domain: string; dataset: string }; to: { domain: string; dataset: string }; label: string }[]
}

/** Ce que le serveur rend pour un document : le diagramme est reconstruit ici simplement
 * (une boîte par dataset, un lien propre par lien). */
function served(slug: string, doc: Doc, missing: string[] = []) {
  return {
    slug,
    name: doc.name,
    objects: doc.objects.map((o) => ({ ...o, position: o.position ?? null })),
    links: doc.links,
    diagram: {
      mermaid: `erDiagram\n${doc.objects.map((o) => `  ${o.dataset.replace(' ', '_')}\n`).join('')}`,
      extend: { version: 1, items: {} },
      entities: doc.objects.map((o) => entity(o.domain, o.dataset, !missing.includes(o.dataset))),
      relations: doc.links.map((l, i) => ({ id: `l-${i}`, kind: 'link', name: l.label, domain: '', from: `${l.from.domain}/${l.from.dataset}`, to: `${l.to.domain}/${l.to.dataset}` })),
      skipped: [],
      revision: JSON.stringify(doc),
    },
  }
}

const VUE_A: Doc = { name: 'Vue A', objects: [{ ...ref('modele-a', 'Element A'), position: { x: 10, y: 20 } }], links: [] }
const LIST = {
  diagrams: [{ slug: 'vue-a', name: 'Vue A', objects: 1, links: 0, error: null }],
  datasets: [
    { domain: 'modele-a', domain_label: 'Modèle A', dataset: 'Element A', consultable: false },
    { domain: 'modele-a', domain_label: 'Modèle A', dataset: 'Element B', consultable: true },
    { domain: 'modele-b', domain_label: 'Modèle B', dataset: 'Element D', consultable: false },
  ],
}

function Address() {
  const location = useLocation()
  return <output data-testid="address">{location.pathname + location.search}</output>
}

function setup(url: string, capabilities = ['curation:read', 'curation:write'], options: { missing?: string[]; doc?: Doc } = {}) {
  const state = { doc: options.doc ?? VUE_A, slug: 'vue-a' }
  const writes: { method: string; path: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const sent: unknown = init?.body ? JSON.parse(String(init.body)) : undefined
      if (method !== 'GET') writes.push({ method, path, body: sent })
      let body: unknown = {}
      let status = 200
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/class-diagrams` && method === 'GET') body = LIST
      else if (path === `${BASE}/diagram`) body = { mermaid: 'erDiagram\n', extend: { version: 1, items: {} }, entities: [], relations: [], skipped: [], revision: 'vide' }
      else if (path === `${BASE}/class-diagrams` && method === 'POST') {
        status = 201
        state.slug = 'vue-b'
        state.doc = { name: (sent as Doc).name, objects: [], links: [] }
        body = served('vue-b', state.doc)
      } else if (path === `${BASE}/class-diagrams/${state.slug}` && method === 'GET') body = served(state.slug, state.doc, options.missing)
      else if (path === `${BASE}/class-diagrams/${state.slug}` && method === 'PUT') {
        const doc = sent as Doc
        state.doc = doc
        if (doc.name !== 'Vue A') state.slug = doc.name.toLowerCase().replace(' ', '-')
        body = served(state.slug, doc, options.missing)
      } else if (path === `${BASE}/class-diagrams/${state.slug}` && method === 'DELETE') status = 204
      else if (path.endsWith('/class-diagrams/absent')) {
        status = 404
        body = { error: 'class_diagram_not_found', error_args: { detail: 'absent' } }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(status === 204 ? '' : JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route
            path="/domaines/:name"
            element={
              <>
                <DomainDiagrams spaceId="s1" branchId="b1" name="modele-a" />
                <Address />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { state, writes }
}

async function drawn(): Promise<FakeClass> {
  let element: FakeClass | null = null
  await waitFor(() => {
    element = document.querySelector<FakeClass>('urban-class')
    expect(element?.sources.length).toBeGreaterThan(0)
  })
  return element as unknown as FakeClass
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Diagrammes ajoutés à un domaine', () => {
  it('critère 1 : la liste des diagrammes, et « Nouveau diagramme » crée puis ouvre', async () => {
    const { writes } = setup('/domaines/modele-a?vue=diagramme')
    const nav = await screen.findByRole('navigation', { name: 'Diagrammes' })
    expect(await within(nav).findByRole('button', { name: 'Vue A' })).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'Domaine entier' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByText('1 dataset')).toBeInTheDocument()
    await userEvent.type(within(nav).getByRole('textbox', { name: 'Nom du diagramme' }), 'Vue B')
    await userEvent.click(within(nav).getByRole('button', { name: 'Nouveau diagramme' }))
    await waitFor(() => expect(writes).toEqual([{ method: 'POST', path: `${BASE}/class-diagrams`, body: { name: 'Vue B' } }]))
    await waitFor(() => expect(screen.getByTestId('address')).toHaveTextContent('/domaines/modele-a?vue=diagramme&diagramme=vue-b'))
  })

  it('critères 2 et 3 : ajouter un dataset d’un autre domaine range le document entier ; sa boîte porte son domaine', async () => {
    const { writes } = setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a')
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(screen.getByRole('region', { name: 'Diagramme Vue A' })).toContainElement(element)
    const offer = await screen.findByRole('list', { name: 'Datasets à ajouter' })
    // Element A est déjà choisi : il n'est plus proposé.
    expect(within(offer).queryByRole('button', { name: 'Ajouter Element A (modele-a)' })).toBeNull()
    expect(within(offer).getByText('modele-b')).toHaveClass('pill-domain')
    await userEvent.type(screen.getByRole('searchbox'), 'modele-b')
    expect(within(offer).queryByRole('button', { name: 'Ajouter Element B (modele-a)' })).toBeNull()
    await userEvent.click(within(offer).getByRole('button', { name: 'Ajouter Element D (modele-b)' }))
    await waitFor(() =>
      expect(writes).toEqual([
        {
          method: 'PUT',
          path: `${BASE}/class-diagrams/vue-a`,
          body: {
            name: 'Vue A',
            // La position rangée du premier objet est renvoyée telle quelle.
            objects: [{ ...ref('modele-a', 'Element A'), position: { x: 10, y: 20 } }, { ...ref('modele-b', 'Element D'), position: null }],
            links: [],
          },
        },
      ]),
    )
    // Le dessin repart du diagramme rendu par le serveur, sans bandeau « le modèle a changé ».
    await waitFor(() => expect(element.sources.at(-1)?.mermaid).toContain('Element_D'))
    expect(screen.queryByText('Le modèle a changé depuis l’ouverture du diagramme.')).toBeNull()
  })

  it('critère 4 : un lien propre s’ajoute par un formulaire, avec un libellé facultatif', async () => {
    const doc = { ...VUE_A, objects: [...VUE_A.objects, { ...ref('modele-b', 'Element D'), position: null }] }
    const { writes } = setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a', undefined, { doc })
    await drawn()
    const form = await screen.findByRole('form', { name: 'Ajouter un lien propre au diagramme' })
    const [from, to] = within(form).getAllByRole('combobox')
    expect(within(form).getByRole('button', { name: 'Ajouter le lien' })).toBeDisabled()
    await userEvent.selectOptions(from, 'modele-a/Element A')
    await userEvent.selectOptions(to, 'modele-b/Element D')
    expect(within(to).getByRole('option', { name: 'Element D (modele-b)' })).toBeInTheDocument()
    await userEvent.type(within(form).getByRole('textbox'), 'voir')
    await userEvent.click(within(form).getByRole('button', { name: 'Ajouter le lien' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect((writes[0].body as Doc).links).toEqual([{ from: ref('modele-a', 'Element A'), to: ref('modele-b', 'Element D'), label: 'voir' }])
    // Le lien est listé, et se dit graphique.
    expect(await screen.findByText('« voir »')).toBeInTheDocument()
    expect(screen.getByText('Un lien propre au diagramme est graphique : il n’écrit rien dans les domaines.')).toBeInTheDocument()
  })

  it('critère 5 : retirer un objet retire aussi ses liens propres, sans toucher au dataset', async () => {
    const doc = {
      name: 'Vue A',
      objects: [ref('modele-a', 'Element A'), ref('modele-b', 'Element D')],
      links: [{ from: ref('modele-a', 'Element A'), to: ref('modele-b', 'Element D'), label: '' }],
    }
    const { writes } = setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a', undefined, { doc })
    await drawn()
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer Element D du diagramme' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toMatchObject({ method: 'PUT', body: { objects: [{ ...ref('modele-a', 'Element A'), position: null }], links: [] } })
  })

  it('critère 7 : un dataset retiré de son domaine est marqué « introuvable »', async () => {
    setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a', undefined, { missing: ['Element A'] })
    await drawn()
    expect(await screen.findByText('introuvable')).toHaveClass('badge-warn')
    const element = document.querySelector<FakeClass>('urban-class') as FakeClass
    act(() => {
      element.dispatchEvent(new CustomEvent('urban-class-select', { detail: { items: [{ id: 'Element_A', kind: 'box' }] }, cancelable: true }))
    })
    expect(screen.getByRole('complementary', { name: 'Propriétés' })).toHaveTextContent('Dataset introuvable : « Element A » n’est plus dans le domaine modele-a.')
  })

  it('renommer change l’adresse du diagramme ; supprimer revient au domaine entier', async () => {
    const { writes } = setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a')
    await drawn()
    await userEvent.click(screen.getByRole('button', { name: 'Renommer' }))
    const input = screen.getByRole('textbox', { name: 'Nouveau nom du diagramme' })
    await userEvent.clear(input)
    await userEvent.type(input, 'Vue C')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.getByTestId('address')).toHaveTextContent('diagramme=vue-c'))
    expect(writes[0]).toMatchObject({ method: 'PUT', path: `${BASE}/class-diagrams/vue-a`, body: { name: 'Vue C' } })
    await drawn()
    await userEvent.click(await screen.findByRole('button', { name: 'Supprimer le diagramme' }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent('Supprimer le diagramme « Vue C » ? Les datasets ne sont pas touchés.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer le diagramme' }))
    await waitFor(() => expect(writes.at(-1)).toMatchObject({ method: 'DELETE', path: `${BASE}/class-diagrams/vue-c` }))
    await waitFor(() => expect(screen.getByTestId('address')).toHaveTextContent(/\?vue=diagramme$/))
  })

  it('critère 8 : sans le droit de modifier les diagrammes de classes, lecture seule', async () => {
    const { writes } = setup('/domaines/modele-a?vue=diagramme&diagramme=vue-a', ['curation:read'])
    const element = await drawn()
    expect(element.readonly).toBe(true)
    expect(screen.getByText('Lecture seule : vous n’avez pas le droit de modifier les diagrammes de classes.')).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Nouveau diagramme' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Renommer' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Supprimer le diagramme' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Retirer/ })).toBeNull()
    expect(screen.queryByRole('list', { name: 'Datasets à ajouter' })).toBeNull()
    expect(screen.queryByRole('form', { name: 'Ajouter un lien propre au diagramme' })).toBeNull()
    expect(writes).toEqual([])
  })

  it('un diagramme qui n’existe plus : le refus est dit', async () => {
    setup('/domaines/modele-a?vue=diagramme&diagramme=absent')
    expect(await screen.findByText('Diagramme introuvable : absent.')).toBeInTheDocument()
  })
})
