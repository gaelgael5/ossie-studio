import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoObjectLinks } from '../apiClient'
import { CitingCartoObjects, ObjectLinksSection } from './ObjectLinks'

// Liens d'un objet vers un contrat, un dataset ou une page de documentation, rangés hors
// du fichier de l'objet (ticket 0318d40d) : modifiables même verrouillé.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const LINKS = '/api/spaces/s1/branches/b1/cartographie/objets/flux/REL-COMMANDES/liens'
const NONE = { contrat: false, dataset: false, documentation: false }

function links(patch: Partial<CartoObjectLinks>): CartoObjectLinks {
  return { allowed: NONE, contrats: [], datasets: [], documentation: [], ...patch }
}

function setup(read: CartoObjectLinks, { readOnly = false, locked = false } = {}) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'cartographie:read', 'cartographie:write'] }
      else if (url === LINKS && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as Record<string, unknown>
        puts.push(sent)
        body = { ...read, ...sent, revision: 'draft:1' }
      } else if (url === LINKS) body = read
      else if (url === '/api/spaces/s1/branches/b1/documentation') {
        body = {
          directories: [],
          problems: [],
          documents: [{ id: 'architecture/guide', directory: 'architecture', slug: 'guide', nature: 'local', title: 'Guide', path: 'p', files: [], readonly: false, problems: [] }],
        }
      } else if (url === '/api/spaces/s1/branches/b1/contrats/CTR-COMMANDES') {
        body = { key: 'CTR-COMMANDES', name: 'API Commandes', format: 'openapi', versions: [], document_list: [], flows: [], operations: ['POST /commandes'], files: [] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ObjectLinksSection spaceId="s1" branchId="b1" objectRef="flux/REL-COMMANDES" readOnly={readOnly} locked={locked} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => vi.unstubAllGlobals())

describe('Liens d’un objet de la cartographie', () => {
  it('un type sans case cochée ni lien posé : aucune section', async () => {
    setup(links({}))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(LINKS, expect.anything()))
    // La réponse lue, la fiche n'a toujours rien à montrer.
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.queryByRole('region', { name: 'Liens' })).toBeNull()
  })

  it('un objet verrouillé : les contrats se retirent quand même', async () => {
    const puts = setup(
      links({
        allowed: { ...NONE, contrat: true },
        contrats: [{ contrat: 'CTR-COMMANDES', operation: 'POST /commandes', broken: '' }],
      }),
      { locked: true },
    )
    const section = await screen.findByRole('region', { name: 'Liens' })
    expect(within(section).getByText(/L’objet est verrouillé, ses liens restent modifiables/)).toBeInTheDocument()
    expect(within(section).queryByRole('group', { name: 'Datasets' })).toBeNull()
    await userEvent.click(within(section).getByRole('button', { name: 'Retirer le contrat CTR-COMMANDES' }))
    await waitFor(() => expect(puts).toEqual([{ contrats: [], datasets: [], documentation: [] }]))
  })

  it('une sorte décochée : le lien reste affiché et retirable, sans ajout possible', async () => {
    const puts = setup(links({ datasets: [{ domaine: 'ventes', dataset: 'Order', broken: '' }] }))
    const group = await screen.findByRole('group', { name: 'Datasets' })
    expect(within(group).getByText(/ne permet plus cette sorte de lien/)).toBeInTheDocument()
    expect(within(group).queryByRole('combobox')).toBeNull()
    await userEvent.click(within(group).getByRole('button', { name: 'Retirer le lien vers ventes · Order' }))
    await waitFor(() => expect(puts).toEqual([{ contrats: [], datasets: [], documentation: [] }]))
  })

  it('lier une page de documentation ; une page disparue est signalée', async () => {
    const puts = setup(
      links({
        allowed: { ...NONE, documentation: true },
        documentation: [{ document: 'architecture/ancien', title: '', broken: 'object_link_document_unknown' }],
      }),
    )
    const group = await screen.findByRole('group', { name: 'Documentation' })
    expect(within(group).getByText(/n’est plus dans l’espace Documentation/)).toBeInTheDocument()
    const select = within(group).getByRole('combobox', { name: 'Page de documentation' })
    await within(select).findByRole('option', { name: 'Guide (architecture/guide)' })
    await userEvent.selectOptions(select, 'architecture/guide')
    await userEvent.click(within(group).getByRole('button', { name: 'Lier' }))
    await waitFor(() =>
      expect(puts).toEqual([
        { contrats: [], datasets: [], documentation: [{ document: 'architecture/ancien' }, { document: 'architecture/guide' }] },
      ]),
    )
  })

  it('sans le droit d’écrire : ni retrait ni ajout', async () => {
    setup(links({ allowed: { ...NONE, dataset: true }, datasets: [{ domaine: 'ventes', dataset: 'Order', broken: '' }] }), { readOnly: true })
    const group = await screen.findByRole('group', { name: 'Datasets' })
    expect(within(group).getByRole('link', { name: 'ventes · Order' })).toBeInTheDocument()
    expect(within(group).queryByRole('button')).toBeNull()
    expect(within(group).queryByRole('combobox')).toBeNull()
  })
})

describe('Objets qui citent une cible', () => {
  it('liste les objets, chacun lié à sa fiche', () => {
    render(
      <MemoryRouter>
        <CitingCartoObjects objects={[{ ref: 'application/APP-BOUTIQUE', type: 'application', type_title: 'Application', key: 'APP-BOUTIQUE', name: 'Boutique' }]} />
      </MemoryRouter>,
    )
    expect(screen.getByText(/Objet de la cartographie :/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Boutique' })).toHaveAttribute('href', expect.stringContaining('APP-BOUTIQUE'))
  })
})
