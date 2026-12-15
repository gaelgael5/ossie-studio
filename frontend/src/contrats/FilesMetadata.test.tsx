import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ContratColumnMetadataEntry, ContratReferenceChoices, ContratSpecification } from '../apiClient'
import { ContratPage } from './ContratPage'

// Métadonnées des colonnes d'un contrat de fichiers (ticket f48544d8). L'exemple est
// inventé : le contrat d'une librairie, un fichier LIVRES, et dans l'espace des auteurs, une
// application de caisse, une définition et un référentiel.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats/CTR-LIVRES'
const CHOICES_URL = '/api/spaces/s1/branches/b1/contrats/-/cibles-de-reference'

const AUTHOR = { type: 'reference', target: 'objet', ref: 'auteur/AUT-01' }
const TERM = { type: 'reference', target: 'definition', ref: 'isbn' }
const COUNTRIES = { type: 'reference', target: 'referentiel', ref: 'pays' }

const CHOICES: ContratReferenceChoices = {
  kinds: ['referentiel', 'definition', 'objet', 'dataset', 'modele'],
  types: [
    { slug: 'application', title: 'Application' },
    { slug: 'auteur', title: 'Auteur' },
    { slug: 'processus', title: 'Processus métier' },
  ],
  choices: [
    { kind: 'referentiel', ref: 'pays', label: 'Pays', key: 'pays' },
    { kind: 'definition', ref: 'isbn', label: 'ISBN', key: 'isbn' },
    { kind: 'objet', ref: 'auteur/AUT-01', label: 'Auteur invité', key: 'AUT-01', type: 'auteur' },
    { kind: 'objet', ref: 'auteur/AUT-02', label: 'Auteur invité', key: 'AUT-02', type: 'auteur' },
    { kind: 'objet', ref: 'application/APP-01', label: 'Caisse', key: 'APP-01', type: 'application' },
  ],
}

function column(name: string) {
  return { name, type: 'texte', length: null, format: '', example: '', description: '', obligation: 'facultative', list_key: '', multiple: null }
}

function specification(metadata: ContratColumnMetadataEntry[]): ContratSpecification {
  return {
    version: 'v1',
    frozen: false,
    note: '',
    updated_at: '2026-12-15T09:00:00Z',
    spec: {
      parties: [],
      files: [
        {
          key: 'livres',
          name: 'LIVRES',
          description: '',
          emitters: [],
          name_pattern: '',
          shape: { kind: 'separateur', separator: ';', encoding: 'utf-8', bom: false, header: false, quote: '', escape: '' },
          columns: [column('Isbn'), column('Auteur')],
          controlled_by: '',
          rules: [],
        },
      ],
      lists: [],
    },
    problems: [],
    metadata,
    metadata_problem: null,
    column_types: ['texte'],
    obligations: ['obligatoire', 'facultative', 'vide'],
    shapes: ['separateur'],
  }
}

function detail() {
  return {
    key: 'CTR-LIVRES',
    name: 'Échanges librairie',
    format: 'fichiers',
    domain: 'librairie',
    path: 'contrats/librairie.ctr-livres.contrat.yaml',
    versions_deposited: 0,
    versions_raw: 0,
    versions_written: 1,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    tags: [],
    tag_vocabulary: [],
    operations: [],
    flows: [],
    document_list: [],
    next_version: 'v2',
    versions: [{ name: 'v1', origin: 'written', file: '', source: '', path: '', note: '', updated_at: '', available: true, problems: [] }],
  }
}

type Call = { method: string; path: string; body: unknown }

function setup(metadata: ContratColumnMetadataEntry[] = []) {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
      if (method !== 'GET') calls.push({ method, path, body })
      let answer: unknown = {}
      if (path === '/api/session') answer = { authenticated: true, capabilities: ['contrats:read', 'contrats:write'] }
      else if (path === CHOICES_URL) answer = CHOICES
      else if (path === `${BASE}/versions/v1/specification`) answer = specification(metadata)
      else if (method !== 'GET') answer = { ...detail(), specification: specification(metadata) }
      else if (path === `${BASE}/diffusion`) answer = { published: true, can_share: false, link: null }
      else if (path === BASE) answer = detail()
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-LIVRES']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

async function openAuthorColumn(): Promise<HTMLElement> {
  const block = await screen.findByRole('article', { name: 'LIVRES' })
  await userEvent.click(within(block).getByRole('button', { name: 'Modifier Auteur' }))
  return screen.getByRole('dialog', { name: 'Colonne Auteur' })
}

async function addReference(dialog: HTMLElement, kind: string, target: string) {
  await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter une métadonnée' }))
  await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Type d’objet' }), kind)
  await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Objet' }), target)
  await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
}

describe('Métadonnées des colonnes d’un contrat de fichiers (ticket f48544d8)', () => {
  it('trois références posées dans la fenêtre de la colonne, envoyées avec la colonne', async () => {
    const calls = setup()
    const dialog = await openAuthorColumn()
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Ajouter une métadonnée' })).toBeInTheDocument())
    // Deux auteurs du même nom : la clé les distingue dans la liste des objets.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter une métadonnée' }))
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Type d’objet' }), 'Auteur')
    const targets = within(dialog).getByRole('combobox', { name: 'Objet' })
    expect(within(targets).getAllByRole('option').map((o) => o.textContent)).toEqual([
      '— Choisir un objet —',
      'Auteur invité (AUT-01)',
      'Auteur invité (AUT-02)',
    ])
    await userEvent.selectOptions(targets, 'Auteur invité (AUT-01)')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter' }))
    await addReference(dialog, 'Définition', 'ISBN')
    await addReference(dialog, 'Référentiel', 'Pays')
    expect(within(dialog).getByRole('list', { name: 'Métadonnées' })).toHaveTextContent('Auteur invité')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toMatchObject({
      method: 'PUT',
      path: `${BASE}/versions/v1/fichiers/livres/colonnes`,
      body: { previous: 'Auteur', column: { name: 'Auteur' }, metadata: [AUTHOR, TERM, COUNTRIES] },
    })
  })

  it('filtrer les types d’objet par « appli » ne laisse que les types correspondants', async () => {
    setup()
    const dialog = await openAuthorColumn()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Ajouter une métadonnée' }))
    const kinds = within(dialog).getByRole('combobox', { name: 'Type d’objet' })
    expect(within(kinds).getAllByRole('option')).toHaveLength(8)
    await userEvent.type(within(dialog).getByRole('searchbox', { name: 'Filtrer les types d’objet' }), 'appli')
    expect(within(kinds).getAllByRole('option').map((o) => o.textContent)).toEqual(['— Choisir un type d’objet —', 'Application'])
  })

  it('le tableau des colonnes montre les références, avec un lien vers la cible ; une cible absente est dite introuvable', async () => {
    setup([{ file: 'livres', column: 'Auteur', items: [AUTHOR, TERM, { type: 'reference', target: 'modele', ref: 'vue-disparue' }] }])
    const block = await screen.findByRole('article', { name: 'LIVRES' })
    const table = within(block).getByRole('table', { name: 'Colonnes de LIVRES' })
    expect(within(table).getByRole('columnheader', { name: 'Métadonnées' })).toBeInTheDocument()
    const cell = within(table).getByRole('list', { name: 'Métadonnées' })
    expect(await within(cell).findByRole('link', { name: 'Auteur invité' })).toHaveAttribute('href', '/cartographie/objets/auteur/AUT-01')
    expect(within(cell).getByRole('link', { name: 'ISBN' })).toHaveAttribute('href', '/definitions/isbn')
    expect(within(cell).getByText('vue-disparue')).toBeInTheDocument()
    expect(within(cell).getByText('introuvable')).toBeInTheDocument()
  })

  it('retirer une référence dans la fenêtre l’enlève de ce qui est enregistré', async () => {
    const calls = setup([{ file: 'livres', column: 'Auteur', items: [AUTHOR, TERM] }])
    const dialog = await openAuthorColumn()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer la métadonnée auteur/AUT-01' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toMatchObject({ body: { metadata: [TERM] } })
  })

  it('une colonne modifiée sans toucher à ses métadonnées ne les renvoie pas', async () => {
    const calls = setup([{ file: 'livres', column: 'Auteur', items: [AUTHOR] }])
    const dialog = await openAuthorColumn()
    await userEvent.type(within(dialog).getByLabelText('Exemple'), 'Auteur invité')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0].body).not.toHaveProperty('metadata')
  })
})
